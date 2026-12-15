"""模拟发布与台账独立保存；真实发布硬性封锁，上载由独立只读模块处理。"""

import json
import time

from .storage import canonical


class ProductionAdapter:
    def __init__(self, *args, **kwargs):
        raise RuntimeError("生产接口尚未验证，禁止连接、查询或写入真实 PLC")


class MockAdapter:
    def __init__(self, store, device, delay=0.12):
        self.store = store
        self.device = device
        self.delay = delay

    def check(self, stage):
        time.sleep(self.delay)
        if not self.device["mock_online"]:
            raise RuntimeError("模拟设备离线")
        if self.device["mock_fault"] == stage:
            raise RuntimeError("模拟故障：" + stage)

    def query(self):
        self.check("preflight")
        return self.store.one("SELECT * FROM mock_runtime WHERE device_id=?", (self.device["id"],))

    def backup_parameters(self):
        self.check("backing_up")
        return json.loads(self.query()["parameters"])

    def download(self, version_name, artifact_path):
        self.check("downloading")
        # 只修改模拟运行表，不调用网络、厂商软件或实际 PLC。
        with self.store.connect() as db:
            db.execute(
                "UPDATE mock_runtime SET version=? WHERE device_id=?", (version_name, self.device["id"])
            )
            if self.device["mock_fault"] == "parameters":
                db.execute(
                    "UPDATE mock_runtime SET parameters=? WHERE device_id=?",
                    (canonical({"模拟参数被改变": True}), self.device["id"]),
                )

        if self.device["mock_fault"] == "disconnect":
            raise ConnectionError("模拟下载期间连接中断")
        return True

    def verify(self):
        self.check("verifying")
        result = self.query()
        if self.device["mock_fault"] == "mismatch":
            result["version"] = "模拟异常版本"
        return {**result, "run_state": "RUN" if self.device["mock_fault"] != "stopped" else "STOP"}


def make_adapter(environment, store, device, delay=0.12):
    if environment != "mock":
        return ProductionAdapter()
    if device["model"] != "AM521":
        raise ValueError("仅支持 AM521；旧型号记录仅供追溯")
    return MockAdapter(store, device, delay)
