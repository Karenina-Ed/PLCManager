import sqlite3

import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QDialog, QPushButton

from plc_manager.service import generate_ip_devices
from plc_manager.ui.batch_devices import BatchDeviceDialog
from plc_manager.ui.window import MainWindow


def generate(**overrides):
    values = {
        "model": "AM521",
        "project": "项目一",
        "workshop": "车间一",
        "start_ip": "192.0.2.101",
        "end_ip": "192.0.2.220",
    }
    return generate_ip_devices(**{**values, **overrides})


def configure(dialog):
    dialog.start_ip.setText("192.0.2.101")
    dialog.end_ip.setText("192.0.2.103")
    dialog.project.setEditText("项目一")
    dialog.workshop.setEditText("车间一")


def test_range_adds_120_devices_atomically(service, store):
    values = generate(start_number=101, model="AM521")
    assert len(values) == 120
    assert values[0]["code"] == "OHT-101"
    assert values[-1]["ip"] == "192.0.2.220"
    assert values[-1]["code"] == "OHT-220"
    ids = service.add_devices(values)
    assert len(ids) == 120
    rows = store.rows("SELECT * FROM devices")
    assert all(
        row["model"] == "AM521" and row["online"] is None and row["parameters"] == "{}" for row in rows
    )
    assert len(store.rows("SELECT * FROM mock_runtime")) == 120


def test_list_preserves_order_and_supports_chinese_separators():
    rows = generate(
        ip_list="192.0.2.8，192.0.2.3;192.0.2.9\n192.0.2.4\t192.0.2.5；192.0.2.7", prefix="车-", digits=4
    )
    assert [row["ip"].rsplit(".", 1)[1] for row in rows] == ["8", "3", "9", "4", "5", "7"]
    assert rows[0]["code"] == "车-0001"
    assert rows[-1]["code"] == "车-0006"


def test_last_octet_numbering_and_cross_subnet_duplicates(service):
    rows = generate(ip_list="192.0.2.101 192.0.3.101", numbering="last_octet")
    assert rows[0]["code"] == "OHT-101"
    preview = service.preview_device_additions(rows)
    assert all("本批次编号重复" in row["conflicts"] for row in preview)


@pytest.mark.parametrize(
    "overrides",
    [
        {"end_ip": "192.0.2.100"},
        {"end_ip": "192.0.2.999"},
        {"start_ip": "192.0.0.1", "end_ip": "192.0.255.255"},
        {"ip_list": ""},
        {"ip_list": "192.0.2.1 192.0.2.300"},
        {"ip_list": "::1"},
        {"ip_list": "224.0.0.1"},
        {"ip_list": "0.0.0.0"},
        {"ip_list": "255.255.255.255"},
        {"project": ""},
        {"prefix": "x" * 64},
        {"digits": 0},
    ],
)
def test_invalid_inputs_are_rejected(overrides):
    with pytest.raises(ValueError):
        generate(**overrides)


def test_single_address_and_batch_limit():
    assert len(generate(end_ip="192.0.2.101")) == 1
    assert len(generate(start_ip="10.0.0.1", end_ip="10.0.3.232")) == 1000
    with pytest.raises(ValueError, match="1000"):
        generate(ip_list=" ".join(["192.0.2.1"] * 1001))


def test_preview_conflicts_do_not_write_or_overwrite(service, store, device):
    values = generate(ip_list="192.0.2.1 192.0.2.3 192.0.2.3")
    rows = service.preview_device_additions(values)
    assert set(rows[0]["conflicts"]) == {"IP 已存在", "编号已存在"}
    assert "本批次 IP 重复" in rows[1]["conflicts"]
    with pytest.raises(ValueError, match="未添加任何设备"):
        service.add_devices(values)
    assert len(store.rows("SELECT * FROM devices")) == 1
    assert store.one("SELECT parameters FROM devices")["parameters"] != "{}"


def test_concurrent_add_after_preview_is_rechecked(service, store):
    values = generate(end_ip="192.0.2.102")
    assert all(not row["conflicts"] for row in service.preview_device_additions(values))
    service.save_device({**values[1], "code": "其他编号"})
    with pytest.raises(ValueError, match="IP 已存在"):
        service.add_devices(values)
    assert len(store.rows("SELECT * FROM devices")) == 1
    assert len(store.rows("SELECT * FROM mock_runtime")) == 1


def test_runtime_insert_failure_rolls_back_entire_batch(service, store):
    with store.connect() as db:
        db.execute(
            "CREATE TRIGGER fail_runtime BEFORE INSERT ON mock_runtime WHEN NEW.device_id=2 "
            "BEGIN SELECT RAISE(ABORT,'模拟记录创建失败'); END"
        )
    with pytest.raises(sqlite3.IntegrityError):
        service.add_devices(generate(end_ip="192.0.2.103"))
    assert store.rows("SELECT * FROM devices") == []
    assert store.rows("SELECT * FROM mock_runtime") == []


def test_dialog_requires_fresh_preview_and_saves(qtbot, service, store):
    dialog = BatchDeviceDialog(service)
    qtbot.addWidget(dialog)
    configure(dialog)
    assert not dialog.save_button.isEnabled()
    qtbot.mouseClick(dialog.preview_button, Qt.MouseButton.LeftButton)
    assert dialog.table.rowCount() == 3
    assert dialog.save_button.isEnabled()
    dialog.prefix.setText("NEW-")
    assert not dialog.save_button.isEnabled()
    assert not dialog.pending
    dialog.preview()
    qtbot.mouseClick(dialog.save_button, Qt.MouseButton.LeftButton)
    assert dialog.result() == QDialog.DialogCode.Accepted
    assert len(dialog.added_ids) == 3
    assert store.one("SELECT code FROM devices ORDER BY id")["code"] == "NEW-001"


def test_dialog_conflict_can_be_corrected_without_reopening(qtbot, service, device):
    dialog = BatchDeviceDialog(service)
    qtbot.addWidget(dialog)
    configure(dialog)
    dialog.preview()
    assert not dialog.save_button.isEnabled()
    assert "编号已存在" in dialog.table.item(0, 5).text()
    dialog.start_number.setValue(101)
    dialog.preview()
    assert dialog.save_button.isEnabled()
    dialog.address_tabs.setCurrentIndex(1)
    assert not dialog.save_button.isEnabled()
    dialog.ip_list.setPlainText("192.0.2.105,192.0.2.108")
    dialog.preview()
    assert dialog.table.rowCount() == 2
    dialog.reject()
    assert len(service.store.rows("SELECT * FROM devices")) == 1


def test_dialog_stays_open_if_preview_becomes_stale(qtbot, service, store):
    dialog = BatchDeviceDialog(service)
    qtbot.addWidget(dialog)
    configure(dialog)
    dialog.preview()
    service.save_device(dialog.pending[-1])
    dialog.accept()
    assert dialog.result() != QDialog.DialogCode.Accepted
    assert not dialog.save_button.isEnabled()
    assert "未添加任何设备" in dialog.status.text()
    assert len(store.rows("SELECT * FROM devices")) == 1


def test_device_page_batch_button_refreshes_table(qtbot, store, monkeypatch):
    window = MainWindow(store)
    qtbot.addWidget(window)

    def submit(dialog):
        configure(dialog)
        dialog.preview()
        dialog.accept()
        return dialog.result()

    monkeypatch.setattr(BatchDeviceDialog, "exec", submit)
    entry = next(button for button in window.findChildren(QPushButton) if button.text() == "按 CPE IP 批量添加")
    qtbot.mouseClick(entry, Qt.MouseButton.LeftButton)
    assert window.devices.rowCount() == 3
    assert "3 台" in window.statusBar().currentMessage()
