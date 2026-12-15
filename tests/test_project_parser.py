import zipfile

import pytest

from plc_manager.current_program import version_status
from plc_manager.gateway import check_build
from plc_manager.project_parser import SCHEMA, TABLE, ProjectParser, sha256
from plc_manager.storage import Store
from plc_manager.ui.dialogs import VersionDialog
from plc_manager.worker import query_devices, run_batch


def num(n):
    return bytes([n]) if n < 128 else bytes([128 | (n & 127)]) + num(n >> 7)


def project(path, version="V1.00", model="AM521", extra="", content=b"abc"):
    lines = [model + "-0808TN", "PLC版本 : STRING;", "// PLC版本:='旧值';", "说明" * 50, extra]
    if version:
        lines.append(f"GVL_系统.PLC版本 := '{version}';")
    data = num(len(lines))
    for i, line in enumerate(lines):
        encoded = line.encode()
        data += num(i) + num(len(encoded)) + encoded
    with zipfile.ZipFile(path, "w") as z:
        z.writestr(TABLE, data)
        z.writestr(SCHEMA, b"schema")
        z.writestr("test.object", content)
        z.writestr("test.meta", b"data")
        z.writestr("symbols.xml", '<Symbols><Node name="PLC版本"/></Symbols>')
    return path


def test_parse_compare_and_confirm(tmp_path, qtbot, service, store, device):
    parser = ProjectParser()
    a = project(tmp_path / "V2.00.project")
    b = project(tmp_path / "b.project", content=b"diff")
    info = parser.parse(a)
    assert info.mismatch and info.version == "V1.00" and info.plc_model == "AM521"
    assert info.sha256 == sha256(a) and info.file_size == a.stat().st_size
    assert info.symbols == ("PLC版本",)
    assert parser.compare(a, b)["changed"] == ["test.object"]
    dialog = VersionDialog(info)
    qtbot.addWidget(dialog)
    assert dialog.mismatch and not hasattr(dialog, "artifacts")
    with pytest.raises(ValueError, match="文件名"):
        service.archive_project(a, "工程师", "验证")
    vid = service.archive_project(a, "工程师", "验证", confirmed_sha=info.sha256)
    row = store.one("SELECT * FROM versions")
    assert row["filename"] == a.name and row["git_commit"]
    assert (store.root / row["source_path"]).read_bytes() == a.read_bytes()
    assert not store.rows("SELECT * FROM artifacts")
    run_batch(store, service.create_batch([device], vid, "操作员"), 0)
    task = store.one("SELECT * FROM tasks")
    assert task["status"] == "succeeded" and task["actual_version"] == "V1.00"
    assert task["started_at"] and task["finished_at"] and task["run_state"] == "RUN"
    with pytest.raises(ValueError, match="重复"):
        service.archive_project(a, "工程师", "重复", confirmed_sha=info.sha256)
    with pytest.raises(ValueError, match="冲突"):
        service.archive_project(b, "工程师", "冲突")
    with pytest.raises(ValueError, match="冲突"):
        service.preview([device], vid)
    assert sha256(store.root / row["source_path"]) == info.sha256


@pytest.mark.parametrize(
    "kwargs",
    [{"version": ""}, {"model": "AM522"}, {"extra": "PLC版本:='另一个值';"}, {"extra": "PLC版本:=变量;"}],
)
def test_uncertain_blocked(tmp_path, service, store, device, kwargs):
    path = project(tmp_path / "p.project", **kwargs)
    vid = service.archive_project(path, "工程师", "待核对")
    assert store.one("SELECT review FROM versions")["review"] == "待确认"
    with pytest.raises(ValueError, match="待确认"):
        service.preview([device], vid)


def test_invalid_archive(tmp_path):
    p = tmp_path / "bad.project"
    p.write_bytes(b"invalid")
    with pytest.raises(ValueError):
        ProjectParser().parse(p)
    with zipfile.ZipFile(p, "w") as z:
        z.writestr(TABLE, b"broken")
    with pytest.raises(ValueError):
        ProjectParser().parse(p)


def test_migration(store, device):
    with store.connect() as db:
        db.execute(
            "UPDATE devices SET current_source='plc',current_version='现场-123',current_fingerprint='123'"
        )
        db.execute("ALTER TABLE devices DROP COLUMN last_query_at")
        db.execute("PRAGMA user_version=3")
    reopened = Store(store.root)
    d = reopened.one("SELECT * FROM devices")
    assert not d["current_version"] and not d["last_query_at"] and d["current_fingerprint"] == "123"
    assert reopened.one("PRAGMA user_version")["user_version"] == 4


def test_query_history_cancel_timeout(store, device, service):
    d = store.one("SELECT * FROM devices")
    other = service.save_device({**d, "ip": "192.0.2.8", "code": "另一台"})
    with store.connect() as db:
        db.execute("UPDATE mock_runtime SET version='V1.0'")
    store.set_setting("cancel_query", "A")
    query_devices(store, [device], 0, "A")
    assert not store.one("SELECT * FROM devices")["last_query_at"]
    query_devices(store, [device], 20)
    assert version_status(store.one("SELECT * FROM devices"), set()) == "查询失败"
    query_devices(store, [device], 0)
    before = store.one("SELECT * FROM devices")
    assert version_status(before, set()) == "未归档版本"
    assert version_status(before, {"V1.0"}, "V1.0") == "已是目标版本"
    assert version_status(before, {"V1.0"}, "V2.0") == "与目标版本不同"
    service.save_device({**d, "mock_online": False}, device)
    query_devices(store, [device, other], 0)
    after = store.one("SELECT * FROM devices WHERE id=?", (device,))
    assert version_status(after, set()) == "设备离线"
    assert after["last_query_at"] == before["last_query_at"] and after["current_version"] == "V1.0"
    assert store.one("SELECT * FROM devices WHERE id=?", (other,))["online"] == 1


@pytest.mark.parametrize(
    "fault,status", [("disconnect", "unknown"), ("mismatch", "failed"), ("stopped", "failed")]
)
def test_failed_confirmation(service, store, device, version, fault, status):
    d = store.one("SELECT * FROM devices")
    service.save_device({**d, "mock_fault": fault}, device)
    run_batch(store, service.create_batch([device], version, "测试"), 0)
    task = store.one("SELECT * FROM tasks")
    assert task["status"] == status and task["finished_at"] and task["failure_stage"]
    if fault == "disconnect":
        with pytest.raises(ValueError, match="未知"):
            service.create_batch([device], version, "测试", "未知结果", "retry", {device: task["id"]})
    else:
        assert task["actual_version"] and task["run_state"]


def test_build_requires_diagnostics():
    report = {"opened": True, "build_return": "None", "message_counts": [2], "diagnostics": {"Warning": 2}}
    check_build(report, 0)
    for levels in ({"Error": 2}, {}, {"Text": 1}):
        with pytest.raises(RuntimeError):
            check_build({**report, "diagnostics": levels}, 0)


def test_reconnect_before_next_release(service, store, device, version):
    row = store.one("SELECT * FROM devices")
    service.save_device({**row, "mock_fault": "verifying"}, device)
    run_batch(store, service.create_batch([device], version, "测试"), 0)
    assert store.one("SELECT status FROM tasks")["status"] == "unknown"
    service.save_device(row, device)
    service.reconcile(device, "测试", "重新连接并回读")
    task = store.one("SELECT * FROM tasks")
    assert task["status"] == "reconciled" and task["actual_version"] == "1.0.0"
