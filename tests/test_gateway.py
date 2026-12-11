import hashlib
import json
from pathlib import Path

import pytest
from openpyxl import Workbook

from plc_manager import gateway as gateway_module
from plc_manager.backups import create_upload, run_upload
from plc_manager.gateway import DEFAULT_IDE, ROUTE, run_gateway, validate_install


def test_unverified_installation_rejected(tmp_path):
    with pytest.raises(ValueError, match="组件"):
        validate_install(tmp_path / "InoProShop.exe")


@pytest.mark.parametrize("payload", [{"mode": "download"}, {"mode": "upload", "route": {"port": 10855}}])
def test_only_gateway_read_requests_allowed(tmp_path, payload):
    with pytest.raises(ValueError, match="只读"):
        run_gateway(tmp_path, DEFAULT_IDE, payload, lambda event: None)


def test_gateway_backup_uses_frozen_cpe_and_double_read_hash(store, service, device):
    row = store.one("SELECT * FROM devices")
    service.save_device({**row, "ip": "10.10.70.144"}, device)
    task = create_upload(store, device, "production_readonly", "download", "工程师")
    assert json.loads(store.one("SELECT metadata FROM program_backups")["metadata"])["route"] == ROUTE

    def gateway(root, executable, request, receive):
        assert request["ip"] == "10.10.70.144"
        assert request["route"] == ROUTE
        data = b"test existing PLC backup"
        (Path(request["output"]) / "000.bin").write_bytes(data)
        receive({"type": "identity", "model": "AM521-0808TP/TN"})
        receive({"type": "files", "count": 1})
        receive(
            {
                "type": "file",
                "index": 0,
                "size": len(data),
                "remote": "Application_bak_download/test",
                "sha256": hashlib.sha256(data).hexdigest(),
                "verification": "double-read-sha256",
            }
        )
        receive({"type": "complete"})

    assert run_upload(store, task, vendor_runner=gateway)
    saved = store.one("SELECT * FROM program_backups")
    assert saved["status"] == "succeeded"
    assert json.loads(saved["metadata"])["route"] == ROUTE


def test_gateway_bad_hash_fails_archive(store, device):
    task = create_upload(store, device, "production_readonly", "download", "工程师")

    def gateway(root, executable, request, receive):
        (Path(request["output"]) / "000.bin").write_bytes(b"different")
        receive(
            {"type": "file", "index": 0, "size": 9, "sha256": "0" * 64, "verification": "double-read-sha256"}
        )

    assert not run_upload(store, task, vendor_runner=gateway)
    assert "SHA256" in store.one("SELECT error FROM program_backups")["error"]


def test_legacy_pending_task_cannot_silently_switch_transport(store, device):
    task = create_upload(store, device, "production_readonly", "download", "工程师")
    with store.connect() as db:
        db.execute("UPDATE program_backups SET metadata='{}'")
    assert not run_upload(store, task, vendor_runner=lambda *args: pytest.fail("不应连接网络"))
    assert "旧任务" in store.one("SELECT error FROM program_backups")["error"]


def test_cpe_excel_header_import(service, store, tmp_path):
    workbook = Workbook()
    workbook.active.append(["设备编号", "CPE IP地址", "PLC型号", "项目", "车间", "独立参数JSON"])
    workbook.active.append(["CPE-144", "10.10.70.144", "AM521", "项目", "车间", "{}"])
    path = tmp_path / "cpe.xlsx"
    workbook.save(path)
    assert service.import_devices(path) == 1
    assert store.one("SELECT ip FROM devices")["ip"] == "10.10.70.144"


@pytest.mark.parametrize("outcome", ["complete", "error", "timeout"])
def test_gateway_process_events_credentials_and_cleanup(tmp_path, monkeypatch, outcome):
    template = tmp_path / "用户原工程.project"
    template.write_bytes(b"unchanged original project")
    folder = tmp_path / "program-backups" / "job"
    folder.mkdir(parents=True)
    monkeypatch.setattr(gateway_module, "validate_install", lambda value: Path(value))
    processes = []

    class Process:
        def __init__(self, command, **kwargs):
            assert '--profile="InoProShop(V1.9.1.6)"' in command
            assert "--noUI" not in command and "secret-password" not in command
            env = kwargs["env"]
            assert env["PLC_MANAGER_PASSWORD"] == "secret-password"
            request_text = Path(env["PLC_MANAGER_GATEWAY_REQUEST"]).read_text("utf-8")
            assert "secret-password" not in request_text
            payload = json.loads(request_text)
            assert payload["ip"] == "10.10.70.144" and payload["route"] == ROUTE
            assert Path(payload["template"]).read_bytes() == template.read_bytes()
            Path(payload["template"] + "backup").write_bytes(b"local temporary backup")
            self.returncode = None if outcome == "timeout" else (1 if outcome == "error" else 0)
            self.killed = False
            if outcome != "timeout":
                (Path(payload["events"]) / "000000.json").write_text(
                    json.dumps({"type": outcome, "message": "测试读取失败"}), encoding="utf-8"
                )
            processes.append(self)

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def poll(self):
            return self.returncode

        def kill(self):
            self.killed = True
            self.returncode = -1

        def wait(self):
            return self.returncode

    monkeypatch.setattr(gateway_module.subprocess, "Popen", Process)
    payload = {
        "mode": "upload",
        "route": ROUTE,
        "ip": "10.10.70.144",
        "kind": "download",
        "output": str(folder),
        "template": str(template),
        "password": "secret-password",
    }
    events = []
    if outcome == "complete":
        run_gateway(tmp_path, DEFAULT_IDE, payload, events.append, timeout=0)
        assert any(e["type"] == "complete" for e in events)
    else:
        with pytest.raises((RuntimeError, TimeoutError)):
            run_gateway(tmp_path, DEFAULT_IDE, payload, events.append, timeout=0)
    assert template.read_bytes() == b"unchanged original project"
    assert not list((folder / "gateway").glob("connection.project*"))
    assert processes[0].killed == (outcome == "timeout")
