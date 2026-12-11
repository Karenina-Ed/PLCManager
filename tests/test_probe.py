import importlib.util
from pathlib import Path


def load_script(name):
    spec = importlib.util.spec_from_file_location(
        name, Path(__file__).parents[1] / "scripts" / (name + ".py")
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_install_probe_only_reads_files(tmp_path):
    module = load_script("probe_installation")
    report = module.inspect(tmp_path)
    assert report["plc_network_access"] is False
    assert report["vendor_executable_started"] is False
    assert not any(record["exists"] for record in report["files"])
    assert not list(tmp_path.iterdir())


def test_ironpython_probe_does_not_invoke_methods():
    module = load_script("probe_ironpython")

    class Trap:
        def login(self):
            raise AssertionError("禁止调用登录方法")

        def download(self):
            raise AssertionError("禁止调用下载方法")

    report = module.collect({"online": Trap()})
    assert "download" in report["objects"]["online"]["members"]
    assert report["network_operations"] == []
