from PySide6.QtWidgets import QDialog, QMenu, QMessageBox

from plc_manager.backups import create_upload
from plc_manager.ui.backups import BackupHistoryDialog, UploadDialog
from plc_manager.ui.dialogs import DeviceDialog, QueryDialog
from plc_manager.ui.window import MainWindow, selected_ids


def test_actions_selection_filter_and_cancel(qtbot, store, device, service, monkeypatch):
    row = store.one("SELECT * FROM devices")
    other = service.save_device({**row, "code": "OHT-002", "ip": "192.0.2.2"})
    with store.connect() as db:
        db.execute("UPDATE devices SET current_version='V2' WHERE id=?", (other,))
    monkeypatch.setattr(QMessageBox, "warning", lambda *args: None)
    window = MainWindow(store)
    qtbot.addWidget(window)
    window.nav.setCurrentRow(1)
    window.show()
    assert len(window.add_button.menu().actions()) == 3
    assert window.cancel_button.isHidden() and not window.upload_button.isEnabled()
    assert not window.download_button.isEnabled()
    window.filters["current_version"].setCurrentText("V2")
    assert window.devices.rowCount() == 1
    window.devices.selectRow(0)
    assert selected_ids(window.devices) == [other]
    assert window.upload_button.isEnabled() and window.download_button.isEnabled()
    calls = []

    class Process:
        returncode = None

        def poll(self):
            return self.returncode

    def launch(args, input_data):
        assert input_data["targets"] and "--query" in args
        calls.append(args)
        window.processes.append(Process())

    store.set_setting("inopro_gateway_template", "test.project")
    monkeypatch.setattr(QueryDialog, "exec", lambda self: QDialog.DialogCode.Accepted)
    monkeypatch.setattr(window, "start_worker", launch)
    assert window.refresh_button.text() == "刷新版本"
    window.refresh_button.click()
    assert calls[-1][3:] == [str(other)]
    assert window.cancel_button.isVisible() and not window.refresh_button.isEnabled()
    window.cancel_button.click()
    assert store.setting("cancel_query") == calls[-1][1]
    window.processes[0].returncode = 0
    window.tick()
    assert window.cancel_button.isHidden() and window.refresh_button.isEnabled()
    window.devices.clearSelection()
    window.refresh_button.click()
    assert set(calls[-1][3:]) == {str(other), str(device)}
    window.processes[0].returncode = 0
    window.tick()
    window.filters["current_version"].setCurrentIndex(0)
    window.devices.selectAll()
    assert not window.upload_button.isEnabled() and window.download_button.isEnabled()
    labels = []

    class Menu(QMenu):
        def exec(self, *args):
            labels.extend(a.text() for a in self.actions())

    monkeypatch.setattr("plc_manager.ui.window.QMenu", Menu)
    window.device_menu(window.devices.visualItemRect(window.devices.item(0, 0)).center())
    assert "删除所选设备" in labels and "查看发布历史" not in labels
    window.devices.clearSelection()
    window.device_menu(window.devices.visualItemRect(window.devices.item(0, 0)).center())
    assert "查看发布历史" in labels and "查看程序备份" in labels


def test_upload_settings_and_credentials(qtbot, store, device, monkeypatch):
    win = MainWindow(store)
    qtbot.addWidget(win)
    errors = []
    monkeypatch.setattr(QMessageBox, "warning", lambda p, t, message: errors.append(message))
    win.upload_mode.setCurrentIndex(1)
    win.save_settings()
    assert errors and store.setting("upload_environment", "mock") == "mock"
    win.operator.setText("测试人员")
    win.template.setText("连接用.project")
    win.save_settings()
    assert "实机只读" in win.upload_button.text()
    assert store.setting("inopro_gateway_template") == "连接用.project"
    calls = []
    dialog = UploadDialog(store, store.one("SELECT * FROM devices"), lambda *args: calls.append(args))
    qtbot.addWidget(dialog)
    dialog.show()
    assert dialog.real and dialog.operator.isHidden()
    assert not hasattr(dialog, "template") and not hasattr(dialog, "tool")
    assert not dialog.username.isVisible()
    dialog.auth.setChecked(True)
    assert dialog.username.isVisible()
    dialog.password.setText("临时口令")
    dialog.auth.setChecked(False)
    assert not dialog.password.text()
    dialog.accept()
    assert not calls
    dialog.confirm.setChecked(True)
    dialog.accept()
    assert calls == [("production_readonly", "current", "测试人员", {"username": "", "password": ""})]
    assert dialog.result() == QDialog.DialogCode.Accepted


def test_debug_hidden_and_backup_scope(qtbot, store, service, device):
    first = store.one("SELECT * FROM devices")
    second = service.save_device({**first, "code": "OHT-002", "ip": "192.0.2.2"})
    for debug in (False, True):
        form = DeviceDialog(first, debug=debug)
        qtbot.addWidget(form)
        form.show()
        assert form.fault.isVisible() == debug and form.parameters.isVisible() == debug
        assert form.values()["mock_fault"] == first["mock_fault"]
    create_upload(store, device, "mock", "current", "测试")
    view = BackupHistoryDialog(store, device=store.one("SELECT * FROM devices WHERE id=?", (second,)))
    qtbot.addWidget(view)
    assert view.table.rowCount() == 0
    view.device = first
    view.refresh()
    assert view.table.rowCount() == 1


def test_choose_release_does_not_publish_before_preview(qtbot, store, device, version, monkeypatch):
    win = MainWindow(store)
    qtbot.addWidget(win)
    win.devices.selectRow(0)
    plans = []
    monkeypatch.setattr(win, "plan", lambda *args: plans.append(args))
    monkeypatch.setattr(QDialog, "exec", lambda self: QDialog.DialogCode.Accepted)
    win.download_button.click()
    assert plans == [("deploy", [device], version)]
    assert not store.rows("SELECT * FROM batches")
