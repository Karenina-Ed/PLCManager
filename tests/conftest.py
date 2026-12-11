import pytest

from plc_manager.service import Service
from plc_manager.storage import Store


@pytest.fixture
def store(tmp_path):
    return Store(tmp_path / "data")


@pytest.fixture
def service(store):
    return Service(store)


@pytest.fixture
def device(service):
    return service.save_device(
        {
            "code": "OHT-001",
            "ip": "192.0.2.1",
            "model": "AM521",
            "project": "项目一",
            "workshop": "车间一",
            "parameters": {"车辆编号": 1, "定位偏移": 12},
        }
    )


@pytest.fixture
def version(service, tmp_path):
    source = tmp_path / "source.project"
    source.write_text("模拟工程", "utf-8")
    artifacts = {}
    for model in ("AM521", "AM522"):
        path = tmp_path / (model + ".userprg")
        path.write_text("模拟产物 " + model, "utf-8")
        artifacts[model] = path
    return service.archive_version("1.0.0", "测试工程师", "验证受控发布", source, artifacts, True)
