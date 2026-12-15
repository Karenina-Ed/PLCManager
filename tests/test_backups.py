import json
import os
import sqlite3
import subprocess
import sys
import zipfile
import zlib
from pathlib import Path

import pytest
from PySide6.QtWidgets import QDialog, QMessageBox

from plc_manager import backups
from plc_manager.backups import create_upload, export_backup, run_upload, verified_backup
from plc_manager.service import Service, sha256
from plc_manager.storage import SCHEMA, Store
from plc_manager.ui.backups import BackupHistoryDialog, UploadDialog
from plc_manager.worker import query_devices, recover, worker_lock


def test_mock_upload_preserves_device_and_exports_valid_archive(store, service, device, tmp_path):
    before = store.one("SELECT * FROM devices")
    runtime = store.one("SELECT * FROM mock_runtime")
    task = create_upload(store, device, "mock", "download", "测试工程师")
    assert run_upload(store, task)
    assert store.one("SELECT * FROM devices") == before
    assert store.one("SELECT * FROM mock_runtime") == runtime
    source = verified_backup(store, task)
    with zipfile.ZipFile(source) as archive:
        manifest = json.loads(archive.read("manifest.json"))
        assert manifest["environment"] == "mock"
        assert manifest["files"][0]["sha256"] == sha256_bytes(archive.read("000.bin"))
    target = tmp_path / "导出备份.zip"
    export_backup(store, task, target)
    assert sha256(source) == sha256(target)
    source.write_bytes(b"changed")
    with pytest.raises(ValueError, match="SHA256"):
        export_backup(store, task, target)
    assert zipfile.is_zipfile(target)


def sha256_bytes(content):
    import hashlib

    return hashlib.sha256(content).hexdigest()


def fake_vendor(*, bad_crc=False, missing_file=False, model="AM521-0808TP/TN", empty=False):
    def run(root, tool, request, receive):
        assert request["mode"] == "upload"
        assert request["ip"] == "192.0.2.1"
        receive({"type": "identity", "model": model})
        receive({"type": "backups", "flags": 1})
        receive({"type": "files", "count": 1})
        if not missing_file:
            content = b"" if empty else b"PLC backup fixture"
            (Path(request["output"]) / "000.bin").write_bytes(content)
            receive(
                {
                    "type": "file",
                    "index": 0,
                    "remote": "/appbackup/test.bin",
                    "size": len(content),
                    "crc32": 123 if bad_crc else zlib.crc32(content),
                }
            )
        receive({"type": "complete"})

    return run


def test_vendor_events_archive_identity_and_crc(store, device):
    task = create_upload(store, device, "production_readonly", "download", "工程师")
    assert run_upload(store, task, vendor_runner=fake_vendor())
    row = store.one("SELECT * FROM program_backups WHERE id=?", (task,))
    manifest = json.loads(row["metadata"])
    assert manifest["metadata"]["identity"]["model"] == "AM521-0808TP/TN"
    assert manifest["gateway_plugin_sha256"] == backups.PLUGIN_SHA
    assert manifest["route"] == backups.ROUTE
    assert store.one("SELECT current_version,online FROM devices") == {"current_version": "", "online": None}


@pytest.mark.parametrize(
    "options,reason",
    [
        ({"bad_crc": True}, "CRC32"),
        ({"missing_file": True}, "不完整"),
        ({"model": "AM522"}, "不是 AM521"),
        ({"empty": True}, "均为空"),
    ],
)
def test_failed_upload_never_becomes_exportable(store, device, options, reason):
    task = create_upload(store, device, "production_readonly", "manual", "工程师")
    assert not run_upload(store, task, vendor_runner=fake_vendor(**options))
    row = store.one("SELECT * FROM program_backups")
    assert row["status"] == "failed" and reason in row["error"]
    assert not row["path"]
    with pytest.raises(ValueError, match="没有已完成"):
        verified_backup(store, task)


def test_credentials_not_persisted_in_failure(store, device):
    def fail(*args):
        raise RuntimeError("认证失败：secret-password")

    task = create_upload(store, device, "production_readonly", "download", "工程师")
    assert not run_upload(store, task, {"password": "secret-password"}, vendor_runner=fail)
    assert "secret-password" not in json.dumps(store.one("SELECT * FROM program_backups"))


def test_active_upload_blocks_edit_delete_and_publish(store, service, device, version):
    task = create_upload(store, device, "mock", "download", "工程师")
    row = store.one("SELECT * FROM devices")
    for action in (
        lambda: service.save_device(row, device),
        lambda: service.delete_devices([device]),
        lambda: service.create_batch([device], version, "工程师"),
        lambda: create_upload(store, device, "mock", "online", "工程师"),
    ):
        with pytest.raises(ValueError, match="上载任务"):
            action()
    assert run_upload(store, task)
    service.save_device(row, device)
    service.delete_devices([device])
    assert store.one("SELECT device_id,device_code FROM program_backups") == {
        "device_id": None,
        "device_code": "OHT-001",
    }
    assert verified_backup(store, task).is_file()


def test_pending_deployment_blocks_upload(store, service, device, version):
    service.create_batch([device], version, "工程师")
    with pytest.raises(ValueError, match="发布任务"):
        create_upload(store, device, "mock", "download", "工程师")


def test_upload_recovery_respects_process_lock(store, device):
    task = create_upload(store, device, "mock", "download", "工程师")
    with worker_lock(store.root):
        assert not recover(store)
    assert store.one("SELECT status FROM program_backups")["status"] == "queued"
    assert recover(store)
    assert store.one("SELECT status FROM program_backups")["status"] == "interrupted"
    with pytest.raises(ValueError, match="状态"):
        run_upload(store, task)


def test_mock_upload_worker_process(store, device):
    task = create_upload(store, device, "mock", "download", "工程师")
    result = subprocess.run(
        [sys.executable, "-m", "plc_manager.worker", "--data-dir", str(store.root), "--upload", task],
        input=b"{}\n",
        capture_output=True,
        timeout=30,
    )
    assert result.returncode == 0, result.stderr.decode("utf-8", errors="replace")
    assert verified_backup(store, task).is_file()


def test_upload_dialog_defaults_to_mock_and_preserves_failed_input(qtbot, store, device, monkeypatch):
    def fail(*args):
        raise ValueError("测试保存失败")

    dialog = UploadDialog(store, store.one("SELECT * FROM devices"), fail)
    qtbot.addWidget(dialog)
    dialog.show()
    dialog.operator.setText("测试工程师")
    monkeypatch.setattr(QMessageBox, "warning", lambda *args: QMessageBox.StandardButton.Ok)
    assert dialog.environment == "mock"
    dialog.accept()
    assert dialog.isVisible()
    assert dialog.operator.text() == "测试工程师"
    assert dialog.result() != QDialog.DialogCode.Accepted


def test_real_upload_requires_target_confirmation(qtbot, store, device, monkeypatch):
    calls = []
    store.set_setting("upload_environment", "production_readonly")
    store.set_setting("inopro_gateway_template", "test.project")
    dialog = UploadDialog(store, store.one("SELECT * FROM devices"), lambda *args: calls.append(args))
    qtbot.addWidget(dialog)
    monkeypatch.setattr(QMessageBox, "warning", lambda *args: QMessageBox.StandardButton.Ok)
    dialog.operator.setText("工程师")
    assert dialog.real and not dialog.auth.isChecked()
    dialog.accept()
    assert not calls
    dialog.confirm.setChecked(True)
    dialog.auth.setChecked(True)
    dialog.username.setText("测试用户")
    dialog.password.setText("临时密码")
    dialog.accept()
    assert calls[0][0] == "production_readonly"
    assert calls[0][3] == {"username": "测试用户", "password": "临时密码"}
    assert not dialog.password.text()
    assert "临时密码" not in str(store.rows("SELECT * FROM settings"))


def test_history_distinguishes_mock_and_failed_jobs(qtbot, store, device):
    task = create_upload(store, device, "mock", "download", "工程师")
    assert run_upload(store, task)
    dialog = BackupHistoryDialog(store, selected=task)
    qtbot.addWidget(dialog)
    assert dialog.table.item(0, 1).text() == "模拟"
    assert dialog.export_button.isEnabled()
    assert "SHA256" in dialog.details.toPlainText()


def test_legacy_am522_retained_but_new_operations_rejected(tmp_path):
    root = tmp_path / "legacy"
    root.mkdir()
    with sqlite3.connect(root / "manager.sqlite3") as db:
        old_devices = SCHEMA.split("CREATE TABLE IF NOT EXISTS mock_runtime")[0]
        db.executescript(old_devices.replace("CHECK(model='AM521')", "CHECK(model IN ('AM521','AM522'))"))
        db.execute("PRAGMA user_version=1")
        db.execute(
            "INSERT INTO devices(code,ip,model,project,workshop,updated_at,parameters) "
            "VALUES ('旧设备','192.0.2.2','AM522','项目','车间','2026-12-11','{}')"
        )
    store = Store(root)
    row = store.one("SELECT * FROM devices")
    assert row["model"] == "AM522"
    query_devices(store, [row["id"]], delay=0)
    assert store.one("SELECT * FROM devices") == row
    with pytest.raises(ValueError, match="AM521"):
        create_upload(store, row["id"], "mock", "download", "工程师")
    with pytest.raises(ValueError, match="历史追溯"):
        Service(store).save_device({**row, "model": "AM521"}, row["id"])
    with pytest.raises(sqlite3.IntegrityError, match="AM521"):
        with store.connect() as db:
            db.execute(
                "INSERT INTO devices(code,ip,model,project,workshop,updated_at,parameters) "
                "VALUES ('新设备','192.0.2.3','AM522','项目','车间','2026-12-11','{}')"
            )


def test_unrecognized_vendor_component_rejected(tmp_path):
    (tmp_path / "Communication.dll").write_bytes(b"wrong")
    with pytest.raises(ValueError, match="未匹配"):
        backups.validate_tool(tmp_path)


@pytest.mark.skipif(os.name != "nt" or not Path(backups.DEFAULT_TOOL).is_dir(), reason="需要本机已安装的工具")
def test_installed_readonly_bridge_compiles_and_rejects_unknown_action_without_network(tmp_path):
    with pytest.raises(RuntimeError, match="仅支持读取和上载"):
        backups.run_vendor(
            tmp_path, backups.DEFAULT_TOOL, {"mode": "download"}, lambda data: None, timeout=30
        )


def test_am522_artifact_rejected(service, tmp_path):
    path = tmp_path / "AM522.userprg"
    path.write_bytes(b"unsupported")
    with pytest.raises(ValueError, match="受支持"):
        service.archive_version("1", "工程师", "测试", path, {"AM522": path})


def test_export_detects_source_changed_during_copy(store, device, tmp_path, monkeypatch):
    task = create_upload(store, device, "mock", "download", "工程师")
    assert run_upload(store, task)
    target = tmp_path / "已有备份.zip"
    target.write_bytes(b"keep-existing")
    original_copy = backups.shutil.copyfile

    def tamper(source, destination):
        source.write_bytes(b"tampered-during-export")
        return original_copy(source, destination)

    monkeypatch.setattr(backups.shutil, "copyfile", tamper)
    with pytest.raises(ValueError, match="导出备份校验失败"):
        export_backup(store, task, target)
    assert target.read_bytes() == b"keep-existing"
