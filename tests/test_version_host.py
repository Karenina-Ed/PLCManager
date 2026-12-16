"""后台查询进程复用、响应隔离和退出。"""

import json
import tempfile
from pathlib import Path

import pytest

from plc_manager import gateway


class HostProcess:
    def __init__(self, folder):
        self.folder = Path(folder)
        self.stdin = self
        self.closed = False
        self.requests = []
        self.wrong_device = False

    def write(self, line):
        key, ip = line.decode().split()
        self.requests.append((key, ip))
        result = {
            "key": key,
            "ip": "192.0.2.9" if self.wrong_device else ip,
            "name": f"OHT-{len(self.requests)}-[20261209]",
        }
        (self.folder / (key + ".json")).write_text(json.dumps(result), "utf8")

    def flush(self):
        pass

    def poll(self):
        return 0 if self.closed else None

    def close(self):
        self.closed = True

    def wait(self, timeout):
        assert self.closed


@pytest.fixture
def host(monkeypatch, tmp_path):
    client = gateway.VersionHost()

    def start(executable):
        client.close()
        client.executable = executable
        client.folder = tempfile.TemporaryDirectory(dir=tmp_path)
        client.process = HostProcess(client.folder.name)

    monkeypatch.setattr(client, "_start", start)
    yield client
    client.close()


def test_host_reuses_process_but_reads_each_device(host, store):
    first = {"model": "AM521", "ip": "192.0.2.1"}
    assert host.read(store, first, {}, 2) == "OHT-1-[20261209]"
    proc = host.process
    assert host.read(store, dict(first, ip="192.0.2.2"), {}, 2) == "OHT-2-[20261209]"
    assert host.process is proc and proc.requests[0][0] != proc.requests[1][0]
    proc.wrong_device = True
    with pytest.raises(ValueError, match="目标不符"):
        host.read(store, first, {}, 2)
    assert proc.closed and not proc.folder.exists()
    assert host.read(store, first, {}, 2) == "OHT-1-[20261209]"
    assert host.process is not proc


def test_authenticated_read_never_sends_password_to_host(host, store, monkeypatch):
    device = {"model": "AM521", "ip": "192.0.2.1"}
    host.read(store, device, {}, 2)
    proc = host.process
    monkeypatch.setattr(gateway, "query_plc_version", lambda *args: "单次查询")
    assert host.read(store, device, {"username": "用户", "password": "仅本次"}, 2) == "单次查询"
    assert proc.closed and len(proc.requests) == 1
