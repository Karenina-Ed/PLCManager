import pytest
from PySide6.QtWidgets import QDialog, QMessageBox

from plc_manager import gateway, worker
from plc_manager.ui.dialogs import QueryDialog
from plc_manager.ui.window import MainWindow


def run(store, device, token="abc"):
    ids = [device]
    worker.refresh_versions(store, ids, token, {"targets": worker.query_targets(store, ids)[1]})


def test_real_gateway_and_history(monkeypatch, store, device):
    def vendor(root, exe, request, receive, timeout):
        assert request["mode"] == "read_version" and request["kind"] == "version"
        assert request["ip"] == "192.0.2.1" and timeout == 240
        receive(
            {
                "type": "identity",
                "source": "plc_GetTargetIdent",
                "cpe_ip": request["ip"],
                "node": "0000",
                "model": "AM521-0808TP/TN",
            }
        )
        receive({"type": "runtime_project", "name": "FTOHT-C-V1.00-MLCR-[20261209]说明"})
        receive({"type": "complete"})

    monkeypatch.setattr(gateway, "run_gateway", vendor)
    run(store, device)
    d = store.one("SELECT * FROM devices")
    assert d["current_version"] == "FTOHT-C-V1.00-MLCR-[20261209]" and d["current_source"] == "plc"
    assert d["runtime_project"] == "FTOHT-C-V1.00-MLCR-[20261209]"
    assert d["online"] == 1 and d["last_query_at"]

    def unavailable(*args, **kwargs):
        raise TimeoutError("网关超时")

    monkeypatch.setattr(gateway, "run_gateway", unavailable)
    run(store, device)
    failed = store.one("SELECT * FROM devices")
    assert failed["current_version"] == d["current_version"] and failed["last_query_at"] == d["last_query_at"]
    assert failed["online"] is None and "超时" in failed["query_error"]
    assert not store.rows("SELECT * FROM program_backups")


def test_failure_never_reuses_simulation(monkeypatch, store, service, device):
    d = store.one("SELECT * FROM devices")
    other = service.save_device({**d, "ip": "192.0.2.2", "code": "第二台"})
    with store.connect() as db:
        db.execute("UPDATE devices SET current_version='模拟旧值',online=1")

    def read(store, d, creds, timeout):
        if d["id"] == device:
            raise ConnectionError("连接失败")
        return "V2.3"

    monkeypatch.setattr(worker, "query_plc_version", read)
    ids = [device, other]
    credentials = {"targets": worker.query_targets(store, ids)[1]}
    worker.refresh_versions(store, ids, "A", credentials)
    first, second = store.rows("SELECT * FROM devices ORDER BY id")
    assert first["online"] == 0 and not first["current_version"]
    assert second["current_version"] == "V2.3"
    store.set_setting("cancel_query", "B")
    monkeypatch.setattr(worker, "query_plc_version", lambda *a: pytest.fail("取消后不应连接"))
    run(store, device, "B")
    with pytest.raises(ValueError, match="变化"):
        worker.refresh_versions(store, ids, "C", {"targets": "changed"})


@pytest.mark.parametrize("raw", ["", "说明", "文件名.project", "V1-[123]", "错误 FTOHT-[20261209]"])
def test_reject_missing_project_number(raw):
    with pytest.raises(ValueError):
        gateway.project_number(raw)


def test_query_confirms_without_template_selection(qtbot, store, device, monkeypatch):
    w = MainWindow(store)
    qtbot.addWidget(w)
    monkeypatch.setattr(QMessageBox, "warning", lambda *a: None)
    monkeypatch.setattr(w, "start_worker", lambda *a: pytest.fail("取消时禁止连接"))
    assert not hasattr(w, "template")
    monkeypatch.setattr(QueryDialog, "exec", lambda self: QDialog.DialogCode.Rejected)
    w.query_devices()
    assert w.add_button.objectName() == "addDevice"
    assert "QMenu::item:selected" in w.styleSheet()


def test_auto_connection_only_uses_verified_repository_project(store):
    path = store.root / "versions" / "sample" / "source.project"
    path.parent.mkdir(parents=True)
    path.write_bytes(b"sample")
    with store.connect() as db:
        db.execute(
            "INSERT INTO versions(id,name,notes,author,created_at,source_path,source_sha,git_commit,"
            "mock_only,plc_model) VALUES ('a','v','说明','作者','2026',?,?,'',0,'AM521')",
            (str(path.relative_to(store.root)), gateway.sha256(path)),
        )
    assert gateway.connection_project(store) == str(path)
    path.write_bytes(b"changed")
    assert not gateway.connection_project(store)
