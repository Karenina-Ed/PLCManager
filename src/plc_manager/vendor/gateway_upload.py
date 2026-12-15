# -*- coding: utf-8 -*-
"""仅供已核对的 InoProShop V1.9.1.6 IronPython 2.7 执行。"""
import hashlib
import io
import json
import os
import uuid

import clr
clr.AddReference("System.Windows.Forms")
from System import Environment, String, Guid, Array, Object
from System.Diagnostics import Stopwatch
from System.IO import FileStream, FileMode, FileAccess
from System.Reflection import BindingFlags
from System.Windows.Forms import Application

with io.open(os.environ.pop("PLC_MANAGER_GATEWAY_REQUEST"), encoding="utf-8") as stream:
    request = json.load(stream)
username = os.environ.pop("PLC_MANAGER_USERNAME", "")
password = os.environ.pop("PLC_MANAGER_PASSWORD", "")
event_sequence = 0


def emit(kind, **values):
    global event_sequence
    values["type"] = kind
    target = os.path.join(request["events"], "%06d.json" % event_sequence)
    with io.open(target + ".tmp", "w", encoding="utf-8") as stream:
        stream.write(unicode(json.dumps(values, ensure_ascii=False)))
    os.rename(target + ".tmp", target)
    event_sequence += 1


def await_result(result, end, cancel):
    # 厂商包装提前释放句柄；必须在 End 调用之后释放，并处理 Windows 消息。
    wait = result.AsyncWaitHandle
    try:
        clock = Stopwatch.StartNew()
        while not wait.WaitOne(10):
            Application.DoEvents()
            if clock.ElapsedMilliseconds > 60000:
                cancel(result)
                raise ValueError("网关只读操作超时")
        return end(result)
    finally:
        wait.Close()


def listing(path):
    service = raw.CreateDirFunctionService()
    result = service.BeginGetDirectoryInfos(None, None, path, True)
    entries = await_result(result, service.EndGetDirectoryInfo, service.CancelGetDirectoryInfo)
    return sorted([(unicode(x.Name), int(x.Size), int(x.Flag), str(x.LastModification)) for x in entries])


def collect(path, depth=0):
    if depth > 8:
        raise ValueError("备份目录层级超过限制")
    entries = listing(path)
    snapshots[path] = entries
    for name, size, flag, modified in entries:
        if name in (".", ".."):
            continue
        if not name or any(c in name for c in ('/', '\\', ':', '\x00')):
            raise ValueError("备份文件名无效")
        remote = path + "/" + name
        if flag == 2:
            collect(remote, depth + 1)
        elif flag == 0:
            if size < 0:
                raise ValueError("备份文件长度无效")
            files.append((remote, size))
            if len(files) > 256 or sum(x[1] for x in files) > 512 * 1024 * 1024:
                raise ValueError("备份大小超过上载限制")
        else:
            raise ValueError("备份目录包含不支持的文件类型")


def upload(remote, local):
    stream = FileStream(local, FileMode.CreateNew, FileAccess.ReadWrite)
    try:
        transfer = raw.CreateFileUpload(stream, remote)
        result = transfer.BeginUpload(True, None, None)
        await_result(result, transfer.EndUpload, transfer.CancelUpload)
    finally:
        stream.Dispose()


def digest(path):
    value = hashlib.sha256()
    with open(path, "rb") as stream:
        while True:
            chunk = stream.read(1024 * 1024)
            if not chunk:
                break
            value.update(chunk)
    return value.hexdigest()


def runtime_snapshot():
    methods = [m for m in raw.GetType().GetMethods() if m.Name == 'ReadApplicationList'
               and len(m.GetParameters()) == 2 and all(p.IsOut for p in m.GetParameters())]
    args = Array[Object]([None, None])
    methods[0].Invoke(raw, args)
    if list(args[0]) != ['Application']:
        raise ValueError('当前仅支持已验证的单个 Application 应用，未登记版本')
    code, data = clr.Reference[Guid](), clr.Reference[Guid]()
    if not raw.ReadApplicationCheckSum('Application', code, data) or code.Value == Guid.Empty or data.Value == Guid.Empty:
        raise ValueError('无法读取当前运行程序校验标识，未登记版本')
    return {'application': 'Application', 'state': str(args[1][0]),
            'code_guid': str(code.Value), 'data_guid': str(data.Value)}


connection, created_gateway = None, None
success = False
try:
    emit("message", message=u"只读网关脚本已启动")
    if request.get("mode") not in ("upload","read_version") or request.get("route") != {"transport": "inopro_gateway", "port": 1217, "node": "0000"}:
        raise ValueError("只读网关请求无效")
    roots = {"current": "PlcLogic/Application", "download": "Application_bak_download", "online": "Application_bak_online"}
    reading_version = request["mode"] == "read_version"
    if reading_version and request["kind"] != "version":
        raise ValueError(u"变量查询请求无效")
    if not reading_version:
        backup_root = roots[request["kind"]]
    project = projects.open(request["template"])
    emit("message", message=u"已打开临时连接模板")
    devices = [x for x in project.get_children() if getattr(x, "is_device", False)]
    if len(devices) != 1:
        raise ValueError("连接模板必须只有一个根 PLC 设备")
    device = devices[0]
    ident = device.get_device_identification()
    if ident.type != 4102 or str(ident.id).lower() != "10f4 0051" or str(ident.version) != "3.5.11.50" or device.get_simulation_mode():
        raise ValueError("模板必须是已验证的 AM521-0808TP/TN 3.5.11.50 非模拟设备")
    gateways = [g for g in online.gateways if str(g.config_params.get(0, "")) == request["ip"] and str(g.config_params.get(1, "")) == "1217"]
    if gateways:
        gateway = gateways[0]
    else:
        gateway = online.gateways.add_new_gateway("PLCManager-" + uuid.uuid4().hex, {0: request["ip"], 1: 1217})
        created_gateway = gateway
    device.set_gateway_and_address(gateway, "0000")
    emit("message", message=u"已更新临时工程的 CPE 网关地址")
    config = device.get_device_communication_settings()
    if config.device_address != "0000" or config.gateway_guid != gateway.guid:
        raise ValueError("临时工程连接参数未生效")
    if reading_version:
        execfile(os.path.join(os.path.dirname(__file__), "version_read.py"))
        prepared = prepare_version_reader(project, online, os.path.dirname(request["template"]))
    if username:
        online.set_specific_credentials(device, username, password)
    emit("message", message=u"通过 CPE %s:1217 连接节点 0000" % request["ip"])
    connection = online.create_online_device(device)
    connection.connect()
    if not connection.connected:
        emit("offline")
        raise ValueError("网关设备连接未完成")
    raw = connection.GetType().GetField("OnlineDevice", BindingFlags.Instance | BindingFlags.NonPublic).GetValue(connection)
    device_name, vendor_name, node_name = clr.Reference[String](), clr.Reference[String](), clr.Reference[String]()
    target_id = raw.GetTargetIdent(device_name, vendor_name, node_name)
    emit("target", device_name=str(device_name.Value), vendor=str(vendor_name.Value), node_name=str(node_name.Value),
         device_type=int(target_id.Type) if target_id is not None else None,
         device_id=str(target_id.Id) if target_id is not None else None,
         version=str(target_id.Version) if target_id is not None else None)
    if target_id is None or target_id.Type != 4102 or str(target_id.Id).lower() != "10f4 0051":
        raise ValueError("PLC 实际身份不是已验证的 AM521，拒绝读取备份")
    # 实机 device_name 是平台名 Inovance-ARM-Linux；型号由实际类型和设备 ID 映射。
    emit("identity", model="AM521-0808TP/TN", source="plc_GetTargetIdent", platform=str(device_name.Value),
         cpe_ip=request["ip"], node="0000", device_id=str(target_id.Id), version=str(target_id.Version),
         vendor=str(vendor_name.Value), node_name=str(node_name.Value))
    if reading_version:
        before = runtime_snapshot()
        value = read_version(*prepared)
        after = runtime_snapshot()
        if before != after:
            raise ValueError(u"读取期间应用或运行状态发生变化，丢弃本次结果")
        emit("version", symbol=VERSION_SYMBOL, value=value)
    else:
        emit("backups", root=backup_root, verification="double-read-sha256")
        snapshots, files = {}, []
        if request['kind'] == 'current':
            runtime_before = runtime_snapshot()
            emit('message', message=u'已读取当前应用标识，读取程序文件后将再次核对')
            selected = [x for x in listing(backup_root) if x[0] in ('Application.app', 'Application.crc')]
            if len(selected) != 2 or any(x[2] != 0 or x[1] <= 0 for x in selected) or sum(x[1] for x in selected) > 512 * 1024 * 1024:
                raise ValueError('当前程序文件缺失、类型错误或超过大小限制')
            snapshots[backup_root] = selected
            files = [(backup_root+'/'+x[0], x[1]) for x in selected]
        else:
            collect(backup_root)
        if not files:
            raise ValueError("PLC 中所选备份目录没有文件")
        emit("files", count=len(files))
        for index, (remote, size) in enumerate(files):
            emit("message", message=u"正在上载并二次读取校验文件 %d/%d" % (index + 1, len(files)))
            local = os.path.join(request["output"], "%03d.bin" % index)
            check = local + ".verify"
            upload(remote, local)
            upload(remote, check)
            checksum = digest(local)
            if os.path.getsize(local) != size or os.path.getsize(check) != size or digest(check) != checksum:
                raise ValueError("两次读取的文件内容或目录长度不一致，拒绝归档")
            os.remove(check)
            emit("file", index=index, remote=remote, size=size, sha256=checksum, verification="double-read-sha256")
        for path, entries in snapshots.items():
            observed = listing(path)
            if request['kind'] == 'current':
                observed = [x for x in observed if x[0] in ('Application.app', 'Application.crc')]
            if observed != entries:
                raise ValueError("读取期间备份目录发生变化，拒绝归档")
        if request['kind'] == 'current':
            runtime_after = runtime_snapshot()
            if any(runtime_before[key] != runtime_after[key] for key in ('application', 'code_guid', 'data_guid')):
                raise ValueError('上载期间当前运行程序发生变化，未登记版本')
            emit('runtime', before=runtime_before, after=runtime_after)
    success = True
except Exception as exc:
    message = unicode(exc)
    for secret in (username, password):
        if secret:
            message = message.replace(secret, "***")
    emit("error", message=message)
finally:
    if connection is not None:
        try:
            connection.disconnect()
        except Exception:
            success = False
            emit("error", message=u"只读连接释放失败")
    if created_gateway is not None:
        try:
            online.gateways.remove_gateway(created_gateway)
        except Exception:
            emit("message", message=u"本机临时网关条目清理失败，可在 IDE 中删除 PLCManager 前缀条目")
if success:
    emit("complete")
Environment.Exit(0 if success else 1)
