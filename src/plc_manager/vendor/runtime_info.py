# -*- coding: utf-8 -*-
"""两种设备连接方式共用的只读应用信息接口。"""
import clr
from System import Array, Object, Guid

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


def read_project_name():
    # 仅使用设备返回的 Application 工程名，编号由主进程提取。
    method = [m for m in raw.GetType().GetMethods() if m.Name == "ReadApplicationList2"
              and len(m.GetParameters()) == 2 and all(p.IsOut for p in m.GetParameters())]
    args = Array[Object]([None, None])
    method[0].Invoke(raw, args)
    if list(args[0]) != ["Application"] or len(args[1]) != 1:
        return u""
    return unicode(args[1][0].ProjectName or "")
