import json
import sqlite3

import pytest
from openpyxl import Workbook

from plc_manager.adapters import make_adapter
from plc_manager.service import validate_device
from plc_manager.storage import Store


def test_device_persistence_and_unique_ip(store, service, device):
    assert Store(store.root).one("SELECT code FROM devices WHERE id=?", (device,))["code"] == "OHT-001"
    row = store.one("SELECT * FROM devices WHERE id=?", (device,))
    with pytest.raises(sqlite3.IntegrityError):
        service.save_device({**row, "code": "另一台车"})
    service.save_device({**row, "workshop": "车间二"}, device)
    assert store.one("SELECT workshop FROM devices")["workshop"] == "车间二"
    service.delete_devices([device])
    assert not store.rows("SELECT * FROM devices")


@pytest.mark.parametrize(
    "patch",
    [
        {"ip": "999.0.0.1"},
        {"ip": "0.0.0.0"},
        {"ip": "224.0.0.1"},
        {"model": "AM600"},
        {"model": "AM522"},
        {"parameters": "[]"},
        {"code": ""},
    ],
)
def test_device_validation(patch):
    with pytest.raises((ValueError, TypeError)):
        validate_device(
            {"code": "车1", "ip": "192.0.2.1", "model": "AM521", "project": "P", "workshop": "W", **patch}
        )


def test_excel_import_is_atomic(service, store, tmp_path):
    path = tmp_path / "devices.xlsx"
    workbook = Workbook()
    sheet = workbook.active
    sheet.append(["设备编号", "IP地址", "PLC型号", "项目", "车间", "独立参数JSON"])
    sheet.append(["车1", "192.0.2.1", "AM521", "P", "W", '{"编号":1}'])
    sheet.append(["车2", "192.0.2.1", "AM521", "P", "W", "{}"])
    workbook.save(path)
    with pytest.raises(sqlite3.IntegrityError):
        service.import_devices(path)
    assert not store.rows("SELECT * FROM devices")
    sheet.cell(3, 2, "192.0.2.2")
    workbook.save(path)
    assert service.import_devices(path) == 2
    assert json.loads(store.one("SELECT parameters FROM devices WHERE code='车1'")["parameters"]) == {
        "编号": 1
    }


def test_archive_hash_git_and_am521_artifact(service, store, version):
    row = store.one("SELECT * FROM versions WHERE id=?", (version,))
    assert len(row["git_commit"]) == 40
    service.verify_version(version)
    artifacts = store.rows("SELECT * FROM artifacts")
    assert len(artifacts) == 1
    assert artifacts[0]["model"] == "AM521"
    (store.root / artifacts[0]["path"]).write_bytes(b"changed")
    with pytest.raises(ValueError, match="SHA256"):
        service.verify_version(version)


def test_model_compatibility(service, store, version, device):
    with store.connect() as db:
        db.execute("DELETE FROM artifacts WHERE model='AM521'")
    with pytest.raises(ValueError):
        service.preview([device], version)


def test_plan_freezes_parameters_and_blocks_edit(service, store, version, device):
    batch = service.create_batch([device], version, "工程师")
    task = store.one("SELECT * FROM tasks WHERE batch_id=?", (batch,))
    assert json.loads(task["expected_parameters"])["定位偏移"] == 12
    row = store.one("SELECT * FROM devices WHERE id=?", (device,))
    with pytest.raises(ValueError, match="未结束"):
        service.save_device(row, device)
    with pytest.raises(ValueError):
        service.create_batch([device], version, "工程师")


def test_production_is_unconditionally_disabled(store, device):
    row = store.one("SELECT * FROM devices WHERE id=?", (device,))
    with pytest.raises(RuntimeError, match="禁止"):
        make_adapter("production", store, row)


def test_source_corruption_blocks_plan(service, store, version, device):
    row = store.one("SELECT * FROM versions WHERE id=?", (version,))
    (store.root / row["source_path"]).write_bytes(b"tampered")
    with pytest.raises(ValueError, match="SHA256"):
        service.create_batch([device], version, "工程师")
