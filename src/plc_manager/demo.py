"""显式装载演示数据；所有设备均为模拟设备。"""

import tempfile
from pathlib import Path

from .service import Service


def seed(store, count=120):
    if store.rows("SELECT id FROM devices LIMIT 1") or store.rows("SELECT id FROM versions LIMIT 1"):
        raise ValueError("仅允许向空数据库装载演示数据")
    service = Service(store)
    with tempfile.TemporaryDirectory(prefix="plc-demo-") as directory:
        root = Path(directory)
        source = root / "demo.project"
        source.write_text("仅用于模拟演示，不是有效的汇川工程。", "utf-8")
        for release in ("1.0.0", "1.1.0"):
            artifacts = {}
            for model in ("AM521", "AM522"):
                path = root / (model + ".userprg")
                path.write_text(f"MOCK ONLY / {model} / {release}", "utf-8")
                artifacts[model] = path
            service.archive_version(
                release, "演示工程师", "模拟构建与独立参数保护演示", source, artifacts, True
            )
    for index in range(1, count + 1):
        service.save_device(
            {
                "code": f"OHT-{index:03}",
                "ip": f"192.0.2.{index}",
                "model": "AM522" if index % 3 == 0 else "AM521",
                "project": "OHT 演示项目",
                "workshop": "一车间" if index <= count // 2 else "二车间",
                "parameters": {"车辆编号": index, "定位偏移毫米": index % 7},
                "mock_online": index % 17 != 0,
            }
        )
