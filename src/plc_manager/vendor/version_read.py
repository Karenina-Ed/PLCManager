# -*- coding: utf-8 -*-
"""在厂商只读设备连接内核对当前运行工程，不登录应用或编译本地工程。"""


def stable_project_name(snapshot, read_name, stage):
    stage(u"读取运行工程编号")
    before = snapshot()
    name = read_name()
    if not name or not name.strip():
        raise ValueError(u"PLC 未返回运行工程名")
    if read_name() != name:
        raise ValueError(u"两次读取的运行工程名不一致")
    stage(u"复核应用状态")
    if snapshot() != before:
        raise ValueError(u"读取期间运行程序或应用状态发生变化")
    return name
