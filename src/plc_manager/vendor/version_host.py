# -*- coding: utf-8 -*-
"""只接受父进程标准输入中的单个 IPv4 地址，固定读取 AM521 的运行工程。"""
import os
import json
import uuid
import clr
from System import Console, Environment, String
from System.IO import File, StreamReader
from System.Threading import Thread
clr.AddReference("System.Windows.Forms")
from System.Windows.Forms import Application

folder = os.environ.pop("PLC_MANAGER_RESULTS")
execfile(os.path.join(os.path.dirname(__file__), "runtime_info.py"))
execfile(os.path.join(os.path.dirname(__file__), "version_read.py"))


def manager():
    assembly = online.GetType().Assembly
    if assembly.GetName().Name != "ScriptDriverOnline.plugin":
        raise ValueError(u"厂商脚本组件不匹配")
    t = assembly.GetType("Inovance.InoPro.InoScriptDrivers.APEnvironment")
    return t.GetProperty("OnlineMgr").GetValue(None, None)


def read_one(ip):
    global raw
    raw = None
    parts = ip.split(".")
    if len(parts) != 4 or any(not x.isdigit() or not 0 <= int(x) <= 255 for x in parts):
        raise ValueError(u"无效的 CPE IP")
    mgr = manager()
    existing = [g for g in online.gateways if str(g.config_params.get(0, "")) == ip
                and str(g.config_params.get(1, "")) == "1217"]
    g = existing[0] if existing else online.gateways.add_new_gateway(
        "PLCManager-" + uuid.uuid4().hex, {0: ip, 1: 1217})
    try:
        gw = mgr.GetGateway(g.guid)
        addr = gw.Driver.CreateDeviceAddress("0000")
        if (str(addr) != "0000" or str(g.config_params[0]) != ip or str(g.config_params[1]) != "1217"
                or mgr.GetGateway(g.name).GatewayGuid != gw.GatewayGuid):
            raise ValueError(u"网关地址与目标不符")
        raw = mgr.CreateOnlineDevice(g.name, addr)
        raw.Connect()
        if not raw.IsConnected:
            raise ValueError(u"网关设备未连接")
        x, y, z = clr.Reference[String](), clr.Reference[String](), clr.Reference[String]()
        ident = raw.GetTargetIdent(x, y, z)
        if ident is None or ident.Type != 4102 or str(ident.Id).lower() != "10f4 0051":
            raise ValueError(u"实机型号与 AM521 不符")
        return stable_project_name(runtime_snapshot, read_project_name, lambda stage: None)
    finally:
        try:
            if raw is not None and raw.IsConnected:
                raw.Disconnect()
        finally:
            raw = None
            if not existing:
                online.gateways.remove_gateway(g)


def serve():
    reader = StreamReader(Console.OpenStandardInput())
    while True:
        pending = reader.ReadLineAsync()
        while not pending.IsCompleted:
            Application.DoEvents()
            Thread.Sleep(40)
        line = pending.Result
        if not line:
            return
        key, ip = line.split(" ")
        if uuid.UUID(key).hex != key:
            return
        result = {"ip": ip, "key": key}
        try:
            result["name"] = read_one(ip)
        except Exception as exc:
            result["error"] = unicode(exc) or u"只读网关查询失败"
        path = os.path.join(folder, key + ".json")
        File.WriteAllText(path + ".tmp", unicode(json.dumps(result)))
        File.Move(path + ".tmp", path)
        if "error" in result:
            return


try:
    serve()
except Exception as exc:
    File.WriteAllText(os.path.join(folder, "fatal.txt"), unicode(exc))
finally:
    Environment.Exit(0)
