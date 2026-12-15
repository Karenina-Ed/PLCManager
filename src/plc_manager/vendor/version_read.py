# -*- coding: utf-8 -*-
"""仅供已校验的 InoProShop V1.9.1.6 在临时工程副本中使用。"""
import os
import clr
from System import Array, Boolean, Object, Type
from System.Reflection import BindingFlags

VERSION_SYMBOL = u"GVL_\u7cfb\u7edf.PLC\u7248\u672c"


def prepare_version_reader(project, online, directory):
    application = project.active_application
    if application.get_name() != "Application":
        raise ValueError(u"连接模板的活动应用不是 Application")
    # 此重载只输出本机文件并生成变量解析所需的编译上下文，必须在建立设备连接前执行。
    application.create_boot_application(os.path.join(directory, "local.app"), True, False)
    if not os.path.isfile(os.path.join(directory, "local.app")):
        raise ValueError(u"临时工程未生成编译信息")
    reader = online.create_online_application(application)
    flags = BindingFlags.NonPublic | BindingFlags.Instance
    wrapper = reader.GetType()
    session = wrapper.GetProperty("Application", flags).GetValue(reader, None)
    if str(session.GetType()) != "Inovance.InoPro.InoOnlineManager.OnlineApplication" or reader.is_logged_in:
        raise ValueError(u"应用会话类型或初始状态异常")
    # 脚本 login 和无参 Login 都会进入 IDE 命令调度，禁止调用。只绑定本机核对的布尔重载。
    login_method = session.GetType().GetMethod("Login", Array[Type]([clr.GetClrType(Boolean)]))
    if login_method is None or str(login_method) != "Boolean Login(Boolean)":
        raise ValueError(u"当前组件缺少已核对的应用连接重载")
    reference = wrapper.GetMethod("GetOnlineVarRef", flags).Invoke(reader, Array[Object]([VERSION_SYMBOL]))
    if str(reference.Expression.Type.Class) != "String":
        raise ValueError(u"GVL_系统.PLC版本 不是 STRING")
    return reader, session, login_method


def read_version(reader, session, login_method):
    try:
        if not login_method.Invoke(session, Array[Object]([False])) or not reader.is_logged_in:
            raise ValueError(u"无法建立应用只读会话，未执行下载")
        value = reader.read_value(VERSION_SYMBOL)
        if value is None or not reader.is_logged_in:
            raise ValueError(u"无法回读 PLC版本，请核对连接模板、权限及设备程序")
        return unicode(value)
    finally:
        if reader.is_logged_in:
            session.Logout()
