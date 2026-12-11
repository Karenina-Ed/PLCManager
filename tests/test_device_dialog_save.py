import sqlite3

import pytest
from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import QApplication, QDialog, QDialogButtonBox, QMessageBox

from plc_manager.ui.dialogs import DeviceDialog
from plc_manager.ui.window import MainWindow


def fill(dialog):
    for name, value in {
        "code": "OHT-002",
        "ip": "192.0.2.2",
        "project": "项目二",
        "workshop": "车间二",
    }.items():
        dialog.fields[name].setText(value)
    dialog.model.setCurrentText("AM522")
    dialog.parameters.setPlainText('{"车辆编号":2,"定位偏移":15}')
    dialog.online.setChecked(False)
    dialog.fault.setCurrentIndex(2)


def confirm(dialog, qtbot):
    box = dialog.findChild(QDialogButtonBox)
    qtbot.mouseClick(box.button(QDialogButtonBox.StandardButton.Ok), Qt.MouseButton.LeftButton)


def test_real_warning_preserves_visible_form_and_retry_saves(qtbot, service, store):
    dialog = DeviceDialog(on_save=service.save_device)
    qtbot.addWidget(dialog)
    fill(dialog)
    dialog.fields["workshop"].clear()
    snapshot = dialog.values()
    dialog.show()
    observed = []

    def dismiss_warning():
        message = QApplication.activeModalWidget()
        if isinstance(message, QMessageBox):
            observed.append((message.parent() is dialog, dialog.isVisible(), dialog.values()))
            message.accept()

    QTimer.singleShot(50, dismiss_warning)
    confirm(dialog, qtbot)
    assert observed == [(True, True, snapshot)]
    assert dialog.isVisible()
    assert dialog.values() == snapshot
    assert dialog.result() != QDialog.DialogCode.Accepted
    assert not store.rows("SELECT * FROM devices")
    dialog.fields["workshop"].setText("车间二")
    confirm(dialog, qtbot)
    assert not dialog.isVisible()
    assert dialog.result() == QDialog.DialogCode.Accepted
    assert len(store.rows("SELECT * FROM devices")) == 1
    dialog.accept()
    assert len(store.rows("SELECT * FROM devices")) == 1


@pytest.mark.parametrize("invalid", ["ip", "json", "json_type"])
def test_format_errors_keep_all_inputs(qtbot, service, store, monkeypatch, invalid):
    dialog = DeviceDialog(on_save=service.save_device)
    qtbot.addWidget(dialog)
    fill(dialog)
    if invalid == "ip":
        dialog.fields["ip"].setText("192.0.2.999")
    else:
        dialog.parameters.setPlainText("{" if invalid == "json" else "[]")
    snapshot = dialog.values()
    errors = []
    monkeypatch.setattr(QMessageBox, "warning", lambda parent, title, text: errors.append(text))
    dialog.show()
    confirm(dialog, qtbot)
    assert errors and dialog.isVisible()
    assert dialog.values() == snapshot
    assert not store.rows("SELECT * FROM devices")
    dialog.reject()
    assert not store.rows("SELECT * FROM devices")


@pytest.mark.parametrize("key,value", [("code", "OHT-001"), ("ip", "192.0.2.1")])
def test_duplicate_error_can_be_corrected_in_same_dialog(
    qtbot, service, store, device, monkeypatch, key, value
):
    dialog = DeviceDialog(on_save=service.save_device)
    qtbot.addWidget(dialog)
    fill(dialog)
    dialog.fields[key].setText(value)
    snapshot = dialog.values()
    errors = []
    monkeypatch.setattr(QMessageBox, "warning", lambda parent, title, text: errors.append(text))
    dialog.show()
    confirm(dialog, qtbot)
    assert errors and dialog.isVisible()
    assert dialog.values() == snapshot
    assert len(store.rows("SELECT * FROM devices")) == 1
    dialog.fields[key].setText("OHT-002" if key == "code" else "192.0.2.2")
    confirm(dialog, qtbot)
    assert dialog.result() == QDialog.DialogCode.Accepted
    assert len(store.rows("SELECT * FROM devices")) == 2


def test_save_failure_preserves_form_until_success(qtbot, service, store, monkeypatch):
    attempts = []

    def save(values):
        attempts.append(values)
        if len(attempts) == 1:
            raise sqlite3.OperationalError("模拟数据库繁忙")
        service.save_device(values)

    dialog = DeviceDialog(on_save=save)
    qtbot.addWidget(dialog)
    fill(dialog)
    snapshot = dialog.values()
    errors = []
    monkeypatch.setattr(QMessageBox, "warning", lambda parent, title, text: errors.append(text))
    dialog.show()
    confirm(dialog, qtbot)
    assert errors == ["模拟数据库繁忙"]
    assert dialog.isVisible() and dialog.values() == snapshot
    confirm(dialog, qtbot)
    assert attempts == [snapshot, snapshot]
    assert dialog.result() == QDialog.DialogCode.Accepted
    assert len(store.rows("SELECT * FROM devices")) == 1


def test_add_entry_saves_before_closing_and_refreshes_once(qtbot, store, monkeypatch):
    window = MainWindow(store)
    qtbot.addWidget(window)
    errors = []
    monkeypatch.setattr(QMessageBox, "warning", lambda parent, title, text: errors.append(text))

    def execute(dialog):
        fill(dialog)
        dialog.fields["project"].clear()
        dialog.show()
        dialog.accept()
        assert dialog.isVisible() and dialog.fields["code"].text() == "OHT-002"
        dialog.fields["project"].setText("项目二")
        dialog.accept()
        assert len(store.rows("SELECT * FROM devices")) == 1
        return dialog.result()

    monkeypatch.setattr(DeviceDialog, "exec", execute)
    window.add_device()
    assert len(errors) == 1
    assert window.devices.rowCount() == 1
    assert len(store.rows("SELECT * FROM devices")) == 1


def test_edit_entry_keeps_changes_after_conflict(qtbot, service, store, device, monkeypatch):
    service.save_device(
        {"code": "OHT-002", "ip": "192.0.2.2", "model": "AM522", "project": "项目二", "workshop": "车间二"}
    )
    window = MainWindow(store)
    qtbot.addWidget(window)
    for index in range(window.devices.rowCount()):
        if window.devices.item(index, 0).data(Qt.ItemDataRole.UserRole) == device:
            window.devices.selectRow(index)
    errors = []
    monkeypatch.setattr(QMessageBox, "warning", lambda parent, title, text: errors.append(text))

    def execute(dialog):
        dialog.fields["code"].setText("OHT-002")
        dialog.fields["workshop"].setText("修改后的车间")
        dialog.show()
        dialog.accept()
        assert dialog.isVisible()
        assert dialog.fields["workshop"].text() == "修改后的车间"
        assert store.one("SELECT workshop FROM devices WHERE id=?", (device,))["workshop"] == "车间一"
        dialog.fields["code"].setText("OHT-003")
        dialog.accept()
        return dialog.result()

    monkeypatch.setattr(DeviceDialog, "exec", execute)
    window.edit_device()
    assert len(errors) == 1
    assert len(store.rows("SELECT * FROM devices")) == 2
    assert store.one("SELECT code,workshop FROM devices WHERE id=?", (device,)) == {
        "code": "OHT-003",
        "workshop": "修改后的车间",
    }
