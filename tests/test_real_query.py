import pytest
from PySide6.QtWidgets import QDialog, QMessageBox

from plc_manager import gateway, worker
from plc_manager.current_program import VERSION_SYMBOL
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
        receive({"type": "version", "symbol": VERSION_SYMBOL, "value": "'FTOHT-C-V1.01-MLCR-[20261209]'"})
        receive({"type": "complete"})

    monkeypatch.setattr(gateway, "run_gateway", vendor)
    run(store, device)
    d = store.one("SELECT * FROM devices")
    assert d["current_version"] == "FTOHT-C-V1.01-MLCR-[20261209]" and d["current_source"] == "plc"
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


@pytest.mark.parametrize("raw", ["V1.2", "123", "'异常$FF'", "'断裂", "'x\n'"])
def test_reject_non_iec_string(raw):
    with pytest.raises(ValueError):
        gateway.parse_version_literal(raw)


def test_query_needs_confirmation_and_template(qtbot, store, device, monkeypatch):
    w = MainWindow(store)
    qtbot.addWidget(w)
    monkeypatch.setattr(QMessageBox, "warning", lambda *a: None)
    monkeypatch.setattr(w, "start_worker", lambda *a: pytest.fail("取消时禁止连接"))
    w.query_devices()
    assert w.nav.currentRow() == 5
    store.set_setting("inopro_gateway_template", "demo.project")
    monkeypatch.setattr(QueryDialog, "exec", lambda self: QDialog.DialogCode.Rejected)
    w.query_devices()
    assert w.add_button.objectName() == "addDevice"
    assert "QMenu::item:selected" in w.styleSheet()
