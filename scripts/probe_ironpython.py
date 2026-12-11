# -*- coding: utf-8 -*-
"""供 InoProShop 内置 IronPython 手工运行的只读名称探测脚本。

不打开工程、不登录、不创建在线应用、不下载、不调用被探测对象的方法。
执行前在脚本环境中设置 PLC_MANAGER_PROBE_OUTPUT 为报告完整路径。
"""

import io
import json
import os
import sys


def collect(namespace):
    result = {
        "mode": "offline-name-enumeration",
        "python_version": sys.version,
        "production_ready": False,
        "objects": {},
        "network_operations": [],
    }
    for name in ("projects", "system", "online", "application", "scriptengine"):
        if name in namespace:
            obj = namespace[name]
            result["objects"][name] = {"type": str(type(obj)), "members": sorted(dir(obj))}
        else:
            result["objects"][name] = {"present": False}
    return result


if __name__ == "__main__":
    output = os.environ.get("PLC_MANAGER_PROBE_OUTPUT")
    if not output:
        raise RuntimeError("请先明确设置 PLC_MANAGER_PROBE_OUTPUT，脚本不会自行选择输出位置")
    report = collect(globals())
    with io.open(output, "w", encoding="utf-8") as stream:
        stream.write(json.dumps(report, ensure_ascii=False, indent=2))
