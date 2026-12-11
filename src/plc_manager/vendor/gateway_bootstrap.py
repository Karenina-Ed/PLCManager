# -*- coding: utf-8 -*-
"""捕获 IronPython 加载失败，防止异常对话框让后台任务无限等待。"""
import io
import json
import os
import traceback
from System import Environment

secrets = [os.environ.get(key, "") for key in ("PLC_MANAGER_USERNAME", "PLC_MANAGER_PASSWORD")]
try:
    execfile(os.path.join(os.path.dirname(__file__), "gateway_upload.py"))
except Exception:
    message = traceback.format_exc()
    for value in secrets:
        if value:
            message = message.replace(value, "***")
    path = os.path.join(os.environ["PLC_MANAGER_GATEWAY_EVENTS"], "fatal.json")
    with io.open(path + ".tmp", "w", encoding="utf-8") as stream:
        stream.write(unicode(json.dumps({"type": "error", "message": message}, ensure_ascii=False)))
    os.rename(path + ".tmp", path)
    Environment.Exit(1)
