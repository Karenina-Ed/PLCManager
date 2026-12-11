import hashlib
import uuid
import zipfile
from pathlib import Path

import pytest

from plc_manager.backups import create_upload, run_upload, verified_backup
from plc_manager.current_program import application_header_guids
from plc_manager.storage import Store
from plc_manager.ui.backups import BackupHistoryDialog, UploadDialog
from plc_manager.ui.window import MainWindow
from plc_manager.worker import query_devices

CODE = uuid.UUID("f24b50d3-0000-0000-0000-000000000000")
DATA = uuid.UUID("6d70690a-0000-0000-0000-000000000000")


def current_runner(*, changed=False, mismatched_file=False, missing_runtime=False, missing_file=False):
    def runner(root, executable, request, receive):
        assert request["kind"] == "current"
        code = uuid.uuid4() if mismatched_file else CODE
        app = (
            b"\x81\x01\xd4\x00\x70\x8c\x80\x00Application\x00\x71\xa0\x80\x00"
            + code.bytes_le
            + DATA.bytes_le
            + b"TEST"
        )
        receive({"type": "identity", "model": "AM521-0808TP/TN"})
        receive({"type": "files", "count": 1 if missing_file else 2})
        for index, (remote, content) in enumerate(
            (("Application.app", app), ("Application.crc", b"TEST CRC"))
        ):
            if index == 1 and missing_file:
                continue
            (Path(request["output"]) / f"{index:03}.bin").write_bytes(content)
            receive(
                {
                    "type": "file",
                    "index": index,
                    "remote": "PlcLogic/Application/" + remote,
                    "size": len(content),
                    "sha256": hashlib.sha256(content).hexdigest(),
                    "verification": "double-read-sha256",
                }
            )
        before = {
            "application": "Application",
            "state": "run",
            "code_guid": str(CODE),
            "data_guid": str(DATA),
        }
        after = dict(before)
        if changed:
            after["code_guid"] = str(uuid.uuid4())
        if not missing_runtime:
            receive({"type": "runtime", "before": before, "after": after})
        receive({"type": "complete"})

    return runner


def test_current_program_registered_with_stable_identity_and_archive(store, device):
    before = store.one("SELECT * FROM devices")
    versions = []
    for _ in range(2):
        task = create_upload(store, device, "production_readonly", "current", "工程师")
        assert run_upload(store, task, vendor_runner=current_runner())
        saved = store.one("SELECT * FROM devices")
        assert saved["current_source"] == "plc" and saved["current_observation"] == task
        assert saved["parameters"] == before["parameters"]
        assert len(saved["current_fingerprint"]) == 64
        with zipfile.ZipFile(verified_backup(store, task)) as archive:
            assert set(archive.namelist()) == {"manifest.json", "Application.app", "Application.crc"}
        versions.append(saved["current_version"])
    assert versions[0] == versions[1]
    assert versions[0].startswith("现场-")


@pytest.mark.parametrize(
    "options,reason",
    [
        ({"changed": True}, "发生变化"),
        ({"mismatched_file": True}, "不一致"),
        ({"missing_runtime": True}, "没有实机"),
        ({"missing_file": True}, "不完整"),
    ],
)
def test_unproven_current_program_never_updates_vehicle(store, device, options, reason):
    before = store.one("SELECT * FROM devices")
    task = create_upload(store, device, "production_readonly", "current", "工程师")
    assert not run_upload(store, task, vendor_runner=current_runner(**options))
    assert store.one("SELECT * FROM devices") == before
    row = store.one("SELECT * FROM program_backups")
    assert row["status"] == "failed" and reason in row["error"] and not row["path"]


def test_archive_failure_does_not_update_vehicle(store, device, monkeypatch):
    before = store.one("SELECT * FROM devices")
    task = create_upload(store, device, "production_readonly", "current", "工程师")

    def fail(*args):
        raise OSError("模拟磁盘归档失败")

    monkeypatch.setattr("plc_manager.backups.zipfile.ZipFile", fail)
    assert not run_upload(store, task, vendor_runner=current_runner())
    assert store.one("SELECT * FROM devices") == before


def test_unknown_application_header_rejected():
    with pytest.raises(ValueError, match="文件头"):
        application_header_guids(b"OTHER FORMAT" + bytes(128))


def test_real_current_version_protected_from_mock_operations(store, service, device, version):
    task = create_upload(store, device, "production_readonly", "current", "工程师")
    assert run_upload(store, task, vendor_runner=current_runner())
    before = store.one("SELECT * FROM devices")
    query_devices(store, [device], delay=0)
    assert store.one("SELECT * FROM devices") == before
    with pytest.raises(ValueError, match="现场"):
        service.create_batch([device], version, "工程师")
    with pytest.raises(ValueError, match="现场"):
        service.reconcile(device, "工程师", "模拟核实")
    with pytest.raises(ValueError, match="现场"):
        create_upload(store, device, "mock", "current", "工程师")
    service.save_device({**before, "ip": "192.0.2.2"}, device)
    changed = store.one("SELECT * FROM devices")
    assert (
        changed["current_version"] == ""
        and changed["current_observation"] == ""
        and changed["online"] is None
    )
    assert store.one("SELECT status FROM program_backups")["status"] == "succeeded"


def test_mock_current_program_remains_explicitly_simulated(store, device):
    task = create_upload(store, device, "mock", "current", "测试")
    assert run_upload(store, task)
    row = store.one("SELECT * FROM devices")
    assert row["current_source"] == "mock" and row["current_version"].startswith("模拟-")


def test_version_two_migration_preserves_existing_device(store, device):
    before = store.one("SELECT code,ip,current_version,parameters FROM devices")
    with store.connect() as db:
        for column in ("current_source", "current_observation", "current_fingerprint"):
            db.execute("ALTER TABLE devices DROP COLUMN " + column)
        db.execute("PRAGMA user_version=2")
    reopened = Store(store.root)
    assert reopened.one("SELECT code,ip,current_version,parameters FROM devices") == before
    assert reopened.one("SELECT current_source FROM devices")["current_source"] == "mock"


def test_current_program_default_and_history_are_clear(qtbot, store, device):
    dialog = UploadDialog(store, store.one("SELECT * FROM devices"), lambda *args: None)
    qtbot.addWidget(dialog)
    assert dialog.kind.currentData() == "current"
    assert "更新这辆车的当前版本" in dialog.note.text()
    dialog.kind.setCurrentIndex(1)
    assert "不会更新" in dialog.note.text()
    task = create_upload(store, device, "production_readonly", "current", "工程师")
    assert run_upload(store, task, vendor_runner=current_runner())
    history = BackupHistoryDialog(store, selected=task)
    qtbot.addWidget(history)
    assert history.table.item(0, 6).text().startswith("现场-")
    assert "代码标识" in history.details.toPlainText()
    window = MainWindow(store)
    qtbot.addWidget(window)
    assert window.observed_versions.rowCount() == 1
    assert window.observed_versions.item(0, 0).text().startswith("现场-")
    assert window.devices.item(0, 6).text() == "现场已读取"
