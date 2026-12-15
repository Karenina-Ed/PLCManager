# -*- coding: utf-8 -*-
"""仅在离线副本上检查厂商脚本能力，不创建在线连接。"""

import io
import os
import json
import traceback
import System

report = {"online_operations": [], "opened": False}
try:
    project = projects.open(os.environ["PLC_OFFLINE_COPY"])
    report["opened"] = True
    app = project.active_application
    report["online_factory"] = str(online.create_online_application.__doc__)
    report["build_doc"] = str(getattr(app, "build", None).__doc__)
    for assembly in System.AppDomain.CurrentDomain.GetAssemblies():
        if "Script" in assembly.GetName().Name:
            try:
                for t in assembly.GetExportedTypes():
                    if t.Name == "IScriptOnlineApplication":
                        report["online_methods"] = sorted(str(m) for m in t.GetMethods())
            except Exception:
                continue
    report["messages_doc"] = str(system.get_messages.__doc__)
    if os.environ.get("PLC_OFFLINE_BUILD") == "1":
        report["build_return"] = str(app.build())
        report["categories"] = [str(x) for x in system.get_message_categories()]
        report["message_counts"] = [len(system.get_messages(x)) for x in system.get_message_categories()]
        report["diagnostics"] = {}
        for category in system.get_message_categories():
            for msg in system.get_message_objects(category):
                level = str(msg.severity)
                report["diagnostics"][level] = report["diagnostics"].get(level, 0) + 1
except Exception:
    report["error"] = traceback.format_exc()
finally:
    with io.open(os.environ["PLC_OFFLINE_REPORT"], "w", encoding="utf-8") as stream:
        stream.write(unicode(json.dumps(report, indent=2)))

    System.Environment.Exit(0 if "error" not in report else 1)
