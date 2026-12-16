"""六页桌面工作台；PLC 操作始终在独立进程中执行。"""

import json
import os
import subprocess
import sys
import uuid
from collections import Counter
from datetime import datetime

from PySide6.QtCore import Qt, QThread, QTimer, Signal
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QComboBox,
    QDialog,
    QFileDialog,
    QFormLayout,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QListWidget,
    QMainWindow,
    QMenu,
    QMessageBox,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QSpinBox,
    QStackedWidget,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from .. import __version__
from ..backups import create_upload
from ..current_program import version_status
from ..demo import seed
from ..gateway import DEFAULT_IDE, VersionHost, build_project
from ..project_parser import ProjectParser
from ..service import Service
from ..worker import query_targets, recover, refresh_versions
from .backups import BackupHistoryDialog, UploadDialog
from .batch_devices import BatchDeviceDialog
from .dialogs import DeviceDialog, FileField, PlanDialog, QueryDialog, ReasonDialog, VersionDialog
from .theme import STYLE

STATES = {
    "waiting": "等待",
    "preflight": "预检查",
    "backing_up": "备份参数",
    "downloading": "下载中",
    "verifying": "回读校验",
    "succeeded": "成功",
    "failed": "失败 / 隔离",
    "unknown": "结果未知 / 隔离",
    "reconciled": "已人工核实",
    "cancelled": "已取消",
    "queued": "就绪",
    "running": "执行中",
    "pausing": "等待当前任务结束",
    "paused": "已暂停",
    "completed": "全部成功",
    "completed_errors": "已结束 / 有异常",
}


def local_time(value):
    return datetime.fromisoformat(value).astimezone().strftime("%Y-%m-%d %H:%M:%S") if value else "—"


class VersionQuery(QThread):
    """沿用窗口的任务轮询和取消机制，厂商进程由窗口单独持有。"""

    def __init__(self, store, ids, token, credentials, host):
        super().__init__()
        self.store, self.ids, self.token = store, ids, token
        self.credentials, self.host = credentials, host
        self.returncode = 0
        self.error_message = ""

    def run(self):
        try:
            refresh_versions(self.store, self.ids, self.token, self.credentials, reader=self.host.read)
        except Exception as exc:
            self.error_message = str(exc)
            self.returncode = 1
        finally:
            self.credentials.clear()

    def poll(self):
        return self.returncode if self.isFinished() else None


class Job(QThread):
    done = Signal(object)
    failed = Signal(str)

    def __init__(self, function, parent):
        super().__init__(parent)
        self.function = function

    def run(self):
        try:
            self.done.emit(self.function())
        except Exception as exc:
            self.failed.emit(str(exc))


def label(text, name=None):
    widget = QLabel(text)
    if name:
        widget.setObjectName(name)
    return widget


def button(text, slot, primary=False):
    widget = QPushButton(text)
    if primary:
        widget.setObjectName("primary")
    widget.clicked.connect(slot)
    return widget


def table(headers):
    widget = QTableWidget(0, len(headers))
    widget.setHorizontalHeaderLabels(headers)
    widget.setAlternatingRowColors(True)
    widget.setShowGrid(False)
    widget.verticalHeader().hide()
    widget.verticalHeader().setDefaultSectionSize(44)
    widget.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
    widget.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
    widget.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
    widget.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
    widget.horizontalHeader().setStretchLastSection(True)
    widget.setSortingEnabled(True)
    return widget


def fill(widget, rows):
    selected = {
        widget.item(index.row(), 0).data(Qt.ItemDataRole.UserRole)
        for index in widget.selectionModel().selectedRows()
    }
    widget.setSortingEnabled(False)
    widget.setRowCount(len(rows))
    for row, (identity, values) in enumerate(rows):
        for col, value in enumerate(values):
            item = QTableWidgetItem(str(value))
            item.setData(Qt.ItemDataRole.UserRole, identity)
            item.setToolTip(str(value))
            if value in ("成功", "实机在线", "全部成功"):
                item.setForeground(QColor("#13825f"))
            elif "隔离" in str(value) or value in ("实机离线", "查询失败"):
                item.setForeground(QColor("#c5503f"))
            widget.setItem(row, col, item)
    widget.setSortingEnabled(True)
    widget.clearSelection()
    for row in range(widget.rowCount()):
        if widget.item(row, 0).data(Qt.ItemDataRole.UserRole) in selected:
            for col in range(widget.columnCount()):
                widget.item(row, col).setSelected(True)


def selected_ids(widget):
    return [
        widget.item(index.row(), 0).data(Qt.ItemDataRole.UserRole)
        for index in widget.selectionModel().selectedRows()
    ]


def cards(layout, titles):
    row = QHBoxLayout()
    result = []
    for title in titles:
        card = QFrame()
        card.setObjectName("card")
        inner = QVBoxLayout(card)
        inner.setContentsMargins(20, 15, 20, 15)
        inner.addWidget(label(title, "muted"))
        metric = label("0", "metric")
        inner.addWidget(metric)
        row.addWidget(card)
        result.append(metric)
    layout.addLayout(row)
    return result


class MainWindow(QMainWindow):
    def __init__(self, store):
        super().__init__()
        self.store, self.service = store, Service(store)
        self.jobs, self.processes = [], []
        self.version_host = VersionHost()
        self.active_batch = None
        self.setWindowTitle("PLC Manager · AM521")
        self.resize(1440, 900)
        self.setMinimumSize(1180, 740)
        self.setStyleSheet(STYLE)
        root = QWidget()
        self.setCentralWidget(root)
        shell = QHBoxLayout(root)
        shell.setContentsMargins(0, 0, 0, 0)
        shell.setSpacing(0)
        sidebar = QWidget()
        sidebar.setObjectName("sidebar")
        sidebar.setFixedWidth(218)
        side = QVBoxLayout(sidebar)
        side.setContentsMargins(18, 28, 18, 22)
        side.addWidget(label("PLC Manager", "brand"))
        side.addWidget(label("OHT 程序管理工作台", "muted"))
        side.addSpacing(30)
        self.nav = QListWidget()
        self.nav.setObjectName("nav")
        self.nav.addItems(["概览", "设备管理", "版本仓库", "批量发布", "发布历史", "系统设置"])
        side.addWidget(self.nav, 1)
        side.addWidget(label("●  发布：模拟环境", "badge"))
        self.upload_badge = label("", "muted")
        side.addWidget(self.upload_badge)
        side.addWidget(label(f"v{__version__}   /   独立桌面应用", "muted"))
        shell.addWidget(sidebar)
        self.stack = QStackedWidget()
        shell.addWidget(self.stack, 1)
        self.build_overview()
        self.build_devices()
        self.build_versions()
        self.build_publish()
        self.build_history()
        self.build_settings()
        self.nav.currentRowChanged.connect(self.stack.setCurrentIndex)
        self.nav.setCurrentRow(0)
        self.timer = QTimer(self)
        self.timer.setInterval(700)
        self.timer.timeout.connect(self.tick)
        self.timer.start()
        self.refresh()
        self.statusBar().showMessage("就绪 · 当前程序支持实机只读采集；发布使用模拟器")

    def page(self, title, subtitle):
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(28, 25, 28, 20)
        layout.setSpacing(17)
        layout.addWidget(label(title, "title"))
        layout.addWidget(label(subtitle, "muted"))
        self.stack.addWidget(page)
        return layout

    def build_overview(self):
        layout = self.page(
            "设备与程序，一目了然", "集中管理 OHT PLC 工程，按型号归档，在受控流程中验证每一次发布。"
        )
        self.overview_cards = cards(layout, ["设备总数", "实机在线", "待更新设备", "维护隔离", "现场已采集"])
        panel = QFrame()
        panel.setObjectName("card")
        body = QVBoxLayout(panel)
        body.setContentsMargins(24, 22, 24, 22)
        body.addWidget(label("从一个经过核对的发布计划开始", "sectionTitle"))
        body.addWidget(
            label(
                "01  录入设备     →     02  归档 AM521 工程     →     03  预览并执行模拟发布",
                "muted",
            )
        )
        actions = QHBoxLayout()
        actions.addWidget(button("管理设备", lambda: self.nav.setCurrentRow(1), True))
        actions.addWidget(button("归档新版本", self.add_version))
        actions.addStretch()
        body.addLayout(actions)
        self.distribution = label("")
        self.distribution.setWordWrap(True)
        body.addWidget(self.distribution)
        layout.addWidget(panel)
        layout.addWidget(label("最近发布", "sectionTitle"))
        self.recent = table(["创建时间", "版本", "操作人", "设备数", "批次状态"])
        self.recent.setColumnWidth(0, 190)
        layout.addWidget(self.recent, 1)
        self.recent.doubleClicked.connect(lambda: self.nav.setCurrentRow(4))

    def build_devices(self):
        layout = self.page("设备管理", "刷新版本将读取所选 PLC 的运行工程编号作为当前版本，未选择时查询全部。批量下载仍为模拟。")
        self.device_cards = cards(layout, ["设备总数", "实机在线", "实机离线", "版本不一致"])
        actions = QHBoxLayout()
        self.add_button = QPushButton("添加设备")
        self.add_button.setObjectName("addDevice")
        self.add_button.setMinimumWidth(174)
        menu = QMenu(self.add_button)
        menu.setMinimumWidth(174)
        menu.addAction("单台添加", self.add_device)
        menu.addAction("按 CPE IP 批量添加", self.add_devices_by_ip)
        menu.addAction("从 Excel 导入…", self.import_devices)
        self.add_button.setMenu(menu)
        self.refresh_button = button("刷新版本", self.query_devices)
        self.cancel_button = button("取消查询", self.cancel_query)
        self.cancel_button.hide()
        self.upload_button = button("上载程序", self.upload_program)
        self.download_button = button("批量下载（模拟）", lambda: self.choose_release("deploy"))
        for item in (
            self.add_button,
            self.refresh_button,
            self.cancel_button,
            self.upload_button,
            self.download_button,
        ):
            actions.addWidget(item)
        actions.addStretch()
        self.selection_label = label("已选 0 台", "muted")
        actions.addWidget(self.selection_label)
        layout.addLayout(actions)
        filters = QHBoxLayout()
        self.search = QLineEdit()
        self.search.setPlaceholderText("搜索设备编号 / CPE IP / 版本")
        filters.addWidget(self.search, 2)
        self.filters = {}
        for key, title in (
            ("current_version", "全部版本"),
            ("status", "全部状态"),
        ):
            combo = QComboBox()
            combo.addItem(title, "")
            if key == "status":
                combo.addItems(
                    [
                        "实机在线",
                        "实机离线",
                        "模拟在线",
                        "模拟离线",
                        "现场已备份",
                        "未查询",
                        "维护隔离",
                        "待更新",
                        "版本未知",
                        "查询失败",
                        "已是目标版本",
                        "与目标版本不同",
                        "未归档版本",
                    ]
                )
            combo.currentIndexChanged.connect(self.refresh_devices)
            self.filters[key] = combo
            filters.addWidget(combo)
        self.search.textChanged.connect(self.refresh_devices)
        layout.addLayout(filters)
        self.devices = table(
            [
                "设备编号",
                "CPE IP 地址",
                "PLC 型号",
                "项目 / 车间",
                "当前版本",
                "目标版本",
                "在线状态",
                "维护状态",
                "最后成功查询",
                "版本状态",
                "最近发布",
                "名称",
                "备注",
            ]
        )
        for column, width in enumerate([105, 125, 90, 150, 190, 130, 110, 95, 180]):
            self.devices.setColumnWidth(column, width)
        for col in (2, 3, 5, 10, 11, 12):
            self.devices.hideColumn(col)
        self.devices.setColumnWidth(4, 290)
        self.devices.setColumnWidth(9, 155)
        self.devices.itemDoubleClicked.connect(self.edit_device)
        self.devices.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.devices.customContextMenuRequested.connect(self.device_menu)
        self.devices.itemSelectionChanged.connect(self.selection_changed)
        layout.addWidget(self.devices, 1)
        footer = QHBoxLayout()
        footer.addWidget(label("Ctrl / Shift 多选，双击编辑，右键查看历史、备份或删除。", "muted"))
        footer.addStretch()
        footer.addWidget(label("对比版本"))
        self.target = QComboBox()
        self.target.currentIndexChanged.connect(self.refresh_devices)
        self.target.setMinimumWidth(210)
        footer.addWidget(self.target)
        layout.addLayout(footer)
        self.selection_changed()

    def selection_changed(self):
        count = len(self.devices.selectionModel().selectedRows())
        self.selection_label.setText(f"已选 {count} 台")
        self.upload_button.setEnabled(count == 1)
        self.upload_button.setToolTip("选择一台设备后上载程序")
        self.download_button.setEnabled(count > 0)
        self.refresh_button.setToolTip(
            f"只读连接选中的 {count} 台设备" if count else "只读连接全部设备，含筛选范围外的车辆"
        )

    def device_menu(self, point):
        item = self.devices.itemAt(point)
        if not item:
            return
        if not item.isSelected():
            self.devices.clearSelection()
            self.devices.selectRow(item.row())
        single = len(selected_ids(self.devices)) == 1
        menu = QMenu(self)
        if single:
            menu.addAction("编辑设备", self.edit_device)
            menu.addAction("查看发布历史", self.device_history)
            menu.addAction("查看程序备份", self.device_backups)
            menu.addSeparator()
        menu.addAction("选择待更新车辆", self.select_outdated)
        menu.addAction("历史回滚（模拟）", lambda: self.choose_release("rollback"))
        if single:
            menu.addAction("核实隔离（模拟）", self.reconcile)
        menu.addSeparator()
        menu.addAction("删除所选设备", self.delete_devices)
        menu.exec(self.devices.viewport().mapToGlobal(point))
        menu.deleteLater()

    def device_backups(self):
        device = self.guarded(self.one_device)
        if device:
            BackupHistoryDialog(self.store, self, device=device).exec()

    def device_history(self):
        device = self.one_device()
        rows = self.store.rows(
            "SELECT t.*,v.name FROM tasks t JOIN batches b ON b.id=t.batch_id JOIN versions v ON v.id=b.version_id WHERE t.device_id=? ORDER BY t.id DESC",
            (device["id"],),
        )
        dialog = QDialog(self)
        dialog.setWindowTitle(device["code"] + " · 发布历史")
        dialog.resize(960, 430)
        layout = QVBoxLayout(dialog)
        view = table(["执行时间", "原版本", "目标版本", "回读版本", "结果", "说明"])
        view.setColumnWidth(0, 180)
        fill(
            view,
            [
                (
                    r["batch_id"],
                    (
                        local_time(r["started_at"]),
                        r["previous_version"] or "未知",
                        r["name"],
                        r["actual_version"] or "—",
                        STATES[r["status"]],
                        r["error"],
                    ),
                )
                for r in rows
            ],
        )
        layout.addWidget(label("双击记录查看完整批次" if rows else "该设备暂无发布记录", "muted"))
        layout.addWidget(view)
        view.itemDoubleClicked.connect(dialog.accept)
        if dialog.exec() == QDialog.DialogCode.Accepted and selected_ids(view):
            self.active_batch = selected_ids(view)[0]
            self.refresh_batch()
            self.nav.setCurrentRow(3)

    def choose_release(self, kind):
        ids = selected_ids(self.devices)
        if not ids or not self.target.count():
            return self.error("请先归档工程并选择车辆")
        dialog = QDialog(self)
        dialog.setWindowTitle("历史回滚（模拟）" if kind == "rollback" else "批量下载（模拟）")
        layout = QVBoxLayout(dialog)
        layout.addWidget(label(f"已选择 {len(ids)} 台设备，请选择目标工程版本。"))
        target = QComboBox()
        for i in range(self.target.count()):
            target.addItem(self.target.itemText(i), self.target.itemData(i))
        target.setCurrentIndex(self.target.currentIndex())
        layout.addWidget(target)
        layout.addWidget(button("预览发布计划", dialog.accept, True))
        if dialog.exec() == QDialog.DialogCode.Accepted:
            self.target.setCurrentIndex(target.currentIndex())
            self.plan(kind, ids, target.currentData())

    def build_versions(self):
        layout = self.page("版本仓库", "工程构建版本与程序镜像均可追溯；现场程序镜像不能直接作为发布包。")
        actions = QHBoxLayout()
        actions.addWidget(button("归档新版本", self.add_version, True))
        actions.addWidget(button("验证完整性", self.verify_version))
        actions.addWidget(button("离线构建检查", self.build_project_copy))
        actions.addWidget(button("镜像标识 / 历史备份", self.show_backups))
        actions.addStretch()
        layout.addLayout(actions)
        self.versions = table(["版本", "工程型号", "修改人员", "归档时间", "修改说明", "用途"])
        for col, width in enumerate([110, 160, 100, 180, 280, 100]):
            self.versions.setColumnWidth(col, width)
        self.versions.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.versions.itemSelectionChanged.connect(self.version_details)
        layout.addWidget(self.versions, 1)
        self.version_detail = QPlainTextEdit()
        self.version_detail.setReadOnly(True)
        self.version_detail.setMaximumHeight(200)
        self.version_detail.setPlaceholderText("选择版本查看工程哈希、Git 提交及发布记录。")
        layout.addWidget(self.version_detail)
        layout.addWidget(label("程序镜像 · 双击查看标识、日志并导出", "sectionTitle"))
        self.observed_versions = table(["镜像标识", "来源", "采集设备 / CPE", "采集时间", "操作人"])
        for column, width in enumerate((200, 100, 260, 180)):
            self.observed_versions.setColumnWidth(column, width)
        self.observed_versions.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.observed_versions.setMinimumHeight(145)
        self.observed_versions.itemDoubleClicked.connect(self.open_observed_version)
        layout.addWidget(self.observed_versions, 1)

    def open_observed_version(self):
        ids = selected_ids(self.observed_versions)
        if ids:
            BackupHistoryDialog(self.store, self, selected=ids[0]).exec()

    def build_publish(self):
        layout = self.page("批量发布", "独立工作进程执行 · 失败保持维护隔离 · 暂停只影响后续任务")
        self.batch_title = label("尚未创建发布计划", "sectionTitle")
        layout.addWidget(self.batch_title)
        self.publish_cards = cards(layout, ["任务总数", "成功", "失败 / 未知", "等待"])
        self.progress = QProgressBar()
        layout.addWidget(self.progress)
        actions = QHBoxLayout()
        for text, slot in (
            ("暂停后续任务", self.pause),
            ("继续等待任务", self.resume),
            ("取消等待任务", self.cancel_waiting),
            ("人工失败重试", self.retry),
        ):
            actions.addWidget(button(text, slot))
        actions.addStretch()
        layout.addLayout(actions)
        self.tasks = table(
            [
                "设备",
                "型号",
                "执行状态",
                "执行前版本",
                "回读版本",
                "运行状态",
                "开始",
                "结束",
                "失败阶段",
                "错误 / 隔离原因",
            ]
        )
        for col, width in enumerate([120, 100, 170, 130]):
            self.tasks.setColumnWidth(col, width)
        layout.addWidget(self.tasks, 1)
        layout.addWidget(label("实时执行日志", "sectionTitle"))
        self.logs = QPlainTextEdit()
        self.logs.setReadOnly(True)
        self.logs.setMaximumHeight(190)
        layout.addWidget(self.logs)

    def build_history(self):
        layout = self.page("发布历史", "每次发布、重试与回滚独立留痕。双击批次查看任务与持久化日志。")
        actions = QHBoxLayout()
        actions.addWidget(button("查看所选批次", self.view_history))
        actions.addWidget(button("导出批次审计 JSON", self.export_history))
        actions.addStretch()
        layout.addLayout(actions)
        self.history = table(["创建时间", "版本", "类型", "操作人", "任务数", "状态", "操作原因"])
        for col, width in enumerate([180, 100, 100, 100, 80, 170]):
            self.history.setColumnWidth(col, width)
        self.history.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.history.itemDoubleClicked.connect(self.view_history)
        layout.addWidget(self.history, 1)

    def build_settings(self):
        layout = self.page("系统设置", "数据保存在本机；当前程序可经网关只读采集，真实发布与恢复保持锁定。")
        panel = QFrame()
        panel.setObjectName("card")
        form = QFormLayout(panel)
        form.setContentsMargins(24, 24, 24, 24)
        form.setSpacing(12)
        self.operator = QLineEdit(self.store.setting("operator", ""))
        form.addRow("默认操作人", self.operator)
        self.upload_mode = QComboBox()
        self.upload_mode.addItem("模拟上载（不连接 PLC）", "mock")
        self.upload_mode.addItem("实机只读上载（每次核对目标）", "production_readonly")
        self.upload_mode.setCurrentIndex(
            int(self.store.setting("upload_environment") == "production_readonly")
        )
        form.addRow("程序上载", self.upload_mode)
        ide = FileField("选择 InoProShop.exe", "InoProShop (InoProShop.exe)")
        self.ide = ide.path
        self.ide.setText(self.store.setting("inopro_ide_path", DEFAULT_IDE))
        form.addRow("InoProShop 路径", ide)
        form.addRow("AM521 连接", label("普通刷新直接读取运行工程编号，账号认证和上载使用工程副本"))
        form.addRow("只读网关", label("使用设备 CPE IP，固定端口 1217、节点 0000"))
        self.update_upload_mode()
        path = QLineEdit(str(self.store.root))
        path.setReadOnly(True)
        form.addRow("数据目录", path)
        self.debug = QCheckBox("显示模拟故障注入及演示工具")
        self.debug.setChecked(self.store.setting("debug") == "1")
        form.addRow("开发调试", self.debug)
        self.timeout = QSpinBox()
        self.timeout.setRange(15, 900)
        self.timeout.setValue(int(self.store.setting("plc_query_timeout", "240")))
        form.addRow("单台实机查询超时（秒）", self.timeout)
        tools = QHBoxLayout()
        tools.addWidget(button("装载 120 台演示设备", self.load_demo))
        tools.addWidget(button("模拟参数恢复", self.restore_parameters))
        tools.addStretch()
        form.addRow("模拟工具", tools)

        def toggle_debug(enabled):
            form.setRowVisible(tools, enabled)

        self.debug.toggled.connect(toggle_debug)
        toggle_debug(self.debug.isChecked())
        form.addRow(button("保存设置", self.save_settings, True))
        layout.addWidget(panel)
        layout.addStretch()

    def update_upload_mode(self):
        real = self.store.setting("upload_environment") == "production_readonly"
        self.upload_badge.setText("上载：实机只读" if real else "上载：模拟")
        self.upload_button.setText("上载程序（实机只读）" if real else "上载程序（模拟）")

    def error(self, message):
        QMessageBox.warning(self, "操作未完成", str(message))

    def guarded(self, function):
        try:
            return function()
        except Exception as exc:
            self.error(exc)
            return None

    def background(self, title, function, callback=None):
        self.statusBar().showMessage(title + "…")
        job = Job(function, self)
        self.jobs.append(job)

        def done(result):
            self.refresh()
            self.statusBar().showMessage(title + "完成")
            if callback:
                callback(result)

        job.done.connect(done)

        def failed(message):
            self.refresh()
            self.error(message)

        job.failed.connect(failed)
        job.finished.connect(lambda: self.jobs.remove(job))
        job.finished.connect(job.deleteLater)
        job.start()

    def refresh(self):
        self.refresh_devices()
        observed = []
        seen = set()
        for row in self.store.rows(
            "SELECT * FROM program_backups WHERE kind='current' AND status='succeeded' ORDER BY created_at DESC"
        ):
            current = json.loads(row["metadata"]).get("current_program")
            if not current:
                continue
            key = (current["source"], current["fingerprint"])
            if key in seen:
                continue
            seen.add(key)
            observed.append(
                (
                    row["id"],
                    (
                        current.get("backup_label", current.get("version_name", "")),
                        "实机只读" if current["source"] == "plc" else "模拟",
                        row["device_code"] + " / " + row["ip"],
                        local_time(row["created_at"]),
                        row["operator"],
                    ),
                )
            )
        fill(self.observed_versions, observed)
        versions = self.store.rows("SELECT * FROM versions ORDER BY created_at DESC,rowid DESC")
        chosen = self.target.currentData()
        self.target.clear()
        for version in versions:
            if version["review"] == "已解析" or (version["mock_only"] and not version["review"]):
                self.target.addItem(version["name"], version["id"])
        index = self.target.findData(chosen)
        if index >= 0:
            self.target.setCurrentIndex(index)
        fill(
            self.versions,
            [
                (
                    v["id"],
                    (
                        v["name"],
                        v["plc_model"]
                        or " / ".join(
                            a["model"]
                            for a in self.store.rows(
                                "SELECT model FROM artifacts WHERE version_id=? ORDER BY model", (v["id"],)
                            )
                        ),
                        v["author"],
                        local_time(v["created_at"]),
                        v["notes"],
                        v["review"] or ("仅模拟示例" if v["mock_only"] else "旧归档"),
                    ),
                )
                for v in versions
            ],
        )
        batches = self.store.rows(
            "SELECT b.*,v.name AS version_name,(SELECT count(*) FROM tasks t WHERE t.batch_id=b.id) "
            "AS total FROM batches b JOIN versions v ON b.version_id=v.id ORDER BY b.rowid DESC"
        )
        fill(
            self.history,
            [
                (
                    b["id"],
                    (
                        local_time(b["created_at"]),
                        b["version_name"],
                        {"deploy": "发布", "retry": "失败重试", "rollback": "回滚"}[b["kind"]],
                        b["operator"],
                        b["total"],
                        STATES[b["status"]],
                        b["reason"],
                    ),
                )
                for b in batches
            ],
        )
        fill(
            self.recent,
            [
                (
                    b["id"],
                    (
                        local_time(b["created_at"]),
                        b["version_name"],
                        b["operator"],
                        b["total"],
                        STATES[b["status"]],
                    ),
                )
                for b in batches[:8]
            ],
        )
        if not self.active_batch and batches:
            self.active_batch = batches[0]["id"]
        self.refresh_batch()

    def refresh_devices(self):
        if not hasattr(self, "devices"):
            return
        devices = self.store.rows(
            "SELECT d.*, (SELECT status FROM tasks t WHERE t.device_id=d.id ORDER BY t.id DESC LIMIT 1) AS latest FROM devices d ORDER BY code"
        )
        archived = {
            v["name"]
            for v in self.store.rows(
                "SELECT name FROM versions WHERE review='已解析' OR (mock_only=1 AND review='')"
            )
        }
        target = self.target.currentText() if hasattr(self, "target") else ""
        distribution = Counter(
            d["current_version"] or "未知"
            for d in devices
            if d["current_source"] == "plc" and d["online"] and d["last_query_at"]
        )
        covered = distribution.get(target, 0)
        self.distribution.setText(
            f"实机目标覆盖 {covered}/{len(devices)}   ·   "
            + "   /   ".join(f"{v} × {n}" for v, n in distribution.most_common(8))
        )
        numbers = (
            len(devices),
            sum(d["online"] == 1 and d["current_source"] == "plc" for d in devices),
            sum(
                bool(
                    target
                    and d["current_source"] == "plc"
                    and d["online"]
                    and d["current_version"]
                    and target != d["current_version"]
                )
                for d in devices
            ),
            sum(d["maintenance"] for d in devices),
            sum(bool(d["current_source"] == "plc" and d["last_query_at"]) for d in devices),
        )
        for field, value in zip(self.overview_cards, numbers):
            field.setText(str(value))
        offline = sum(d["current_source"] == "plc" and d["online"] == 0 for d in devices)
        different = numbers[2]
        for field, value in zip(self.device_cards, (len(devices), numbers[1], offline, different)):
            field.setText(str(value))
        combo = self.filters["current_version"]
        values = sorted({d["current_version"] for d in devices if d["current_version"]})
        if [combo.itemText(i) for i in range(1, combo.count())] != values:
            chosen = combo.currentText()
            combo.blockSignals(True)
            combo.clear()
            combo.addItem("全部版本")
            combo.addItems(values)
            combo.setCurrentIndex(max(0, combo.findText(chosen)))
            combo.blockSignals(False)
        rows = []
        query = self.search.text().lower()
        for d in devices:
            if query and query not in " ".join(str(v).lower() for v in d.values()):
                continue
            if any(
                combo.currentIndex() and d[key] != combo.currentText()
                for key, combo in self.filters.items()
                if key != "status"
            ):
                continue
            status = "未查询" if d["online"] is None else ("模拟在线" if d["online"] else "模拟离线")
            if d["current_source"] == "plc":
                status = "现场已备份" if d["online"] is None else ("实机在线" if d["online"] else "实机离线")
            if d["query_error"] and d["online"] is None:
                status = "查询失败"
            state = self.filters["status"].currentText()
            if state in (
                "设备离线",
                "版本未知",
                "查询失败",
                "已是目标版本",
                "与目标版本不同",
                "未归档版本",
            ) and state != version_status(d, archived, target):
                continue
            if (
                state in ("实机在线", "实机离线", "模拟在线", "模拟离线", "未查询", "现场已备份")
                and status != state
            ):
                continue
            if state == "维护隔离" and not d["maintenance"]:
                continue
            if state == "待更新" and (not target or target == d["current_version"]):
                continue
            rows.append(
                (
                    d["id"],
                    (
                        d["code"],
                        d["ip"],
                        d["model"],
                        d["project"] + " / " + d["workshop"],
                        (d["current_version"] + ("" if d["online"] else "（历史）"))
                        if d["current_version"]
                        else "未知",
                        target or d["target_version"] or "—",
                        status,
                        "维护隔离" if d["maintenance"] else "正常",
                        local_time(d["last_query_at"]) if d["last_query_at"] else "—",
                        version_status(d, archived, target),
                        STATES.get(d["latest"], "—"),
                        d["name"],
                        d["remarks"],
                    ),
                )
            )
        errors = {d["id"]: d["query_error"] for d in devices if d["query_error"]}
        self.devices.blockSignals(True)
        try:
            fill(self.devices, rows)
            for row in range(self.devices.rowCount()):
                key = self.devices.item(row, 0).data(Qt.ItemDataRole.UserRole)
                if key in errors:
                    for column in (4, 6, 9):
                        self.devices.item(row, column).setToolTip(errors[key])
        finally:
            self.devices.blockSignals(False)
        self.selection_changed()

    def refresh_batch(self):
        if not self.active_batch:
            return
        batch = self.store.one(
            "SELECT b.*,v.name AS version_name FROM batches b JOIN versions v ON b.version_id=v.id "
            "WHERE b.id=?",
            (self.active_batch,),
        )
        tasks = self.store.rows("SELECT * FROM tasks WHERE batch_id=? ORDER BY id", (self.active_batch,))
        counts = [
            len(tasks),
            sum(t["status"] == "succeeded" for t in tasks),
            sum(t["status"] in ("failed", "unknown") for t in tasks),
            sum(t["status"] == "waiting" for t in tasks),
        ]
        self.batch_title.setText(
            f"{batch['version_name']}  ·  {STATES[batch['status']]}  ·  模拟批次 {batch['id'][:8]}"
        )
        for metric, count in zip(self.publish_cards, counts):
            metric.setText(str(count))
        finished = sum(
            t["status"] in ("succeeded", "failed", "unknown", "cancelled", "reconciled") for t in tasks
        )
        self.progress.setValue(round(100 * finished / len(tasks)) if tasks else 0)
        fill(
            self.tasks,
            [
                (
                    t["id"],
                    (
                        t["device_code"],
                        t["model"],
                        STATES[t["status"]],
                        t["previous_version"] or "未知",
                        t["actual_version"] or "—",
                        t["run_state"] or "—",
                        local_time(t["started_at"]) if t["started_at"] else "—",
                        local_time(t["finished_at"]) if t["finished_at"] else "—",
                        STATES.get(t["failure_stage"], "—"),
                        t["error"],
                    ),
                )
                for t in tasks
            ],
        )
        events = self.store.rows(
            "SELECT * FROM (SELECT * FROM events WHERE batch_id=? ORDER BY id DESC LIMIT 400) ORDER BY id",
            (self.active_batch,),
        )
        text = "\n".join(f"{local_time(e['created_at'])}  [{e['level']}]  {e['message']}" for e in events)
        if text != self.logs.toPlainText():
            scrollbar = self.logs.verticalScrollBar()
            bottom = scrollbar.value() >= scrollbar.maximum() - 5
            old = scrollbar.value()
            self.logs.setPlainText(text)
            scrollbar.setValue(scrollbar.maximum() if bottom else old)

    def tick(self):
        if getattr(self, "query_token", None):
            progress = self.store.setting("query_progress")
            if progress.startswith(self.query_token + "|") and progress != getattr(self, "last_progress", ""):
                self.last_progress = progress
                self.refresh_devices()
                self.statusBar().showMessage("已处理 " + progress.split("|", 1)[1] + "，正在逐台查询")
        completed = [process for process in self.processes if process.poll() is not None]
        for process in completed:
            was_query = process is getattr(self, "query_process", None)
            if was_query:
                self.query_process = self.query_token = None
                self.cancel_button.hide()
                self.refresh_button.setEnabled(True)
                self.statusBar().showMessage("实机查询已结束，失败详情可悬停查看")
            self.processes.remove(process)
            if process.returncode:
                recover(self.store)
                self.statusBar().showMessage(
                    "版本查询未完成，" + getattr(process, "error_message", "请检查设备清单和工作进程状态")
                    if was_query
                    else "工作进程异常结束，已保留隔离；请检查批次日志与 worker-output.log"
                )
        if (
            not self.jobs
            and not self.processes
            and self.store.rows(
                "SELECT 1 FROM batches WHERE status IN ('queued','running','pausing') LIMIT 1"
            )
        ):
            if recover(self.store):
                self.refresh()
        # 外部遗留工作进程也可通过数据库观察，避免界面崩溃后重复执行。
        self.refresh_batch()
        if completed:
            self.refresh()

    def start_worker(self, args, input_data=None):
        if any(process.poll() is None for process in self.processes):
            raise ValueError("已有工作进程正在执行，请等待其完成")
        if args[:1] == ["--token"] and args[2:3] == ["--query"]:
            task = VersionQuery(self.store, list(map(int, args[3:])), args[1], input_data, self.version_host)
            task.start()
            self.processes.append(task)
            return
        command = (
            [sys.executable, "--worker"]
            if getattr(sys, "frozen", False)
            else [sys.executable, "-m", "plc_manager.worker"]
        )
        command += ["--data-dir", str(self.store.root), *args]
        try:
            with (self.store.root / "worker-output.log").open("ab") as output:
                process = subprocess.Popen(
                    command,
                    stdout=output,
                    stderr=output,
                    stdin=subprocess.PIPE if input_data is not None else subprocess.DEVNULL,
                    creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
                )
                if input_data is not None:
                    try:
                        process.stdin.write(
                            (json.dumps(input_data, ensure_ascii=False) + "\n").encode("utf-8")
                        )
                        process.stdin.close()
                    except OSError:
                        self.processes.append(process)
                        raise
        except OSError:
            recover(self.store)
            raise
        self.processes.append(process)

    def upload_program(self):
        device = self.guarded(self.one_device)
        if not device:
            return
        if device["model"] != "AM521":
            self.error("仅支持 AM521；旧型号记录仅供历史追溯")
            return
        created = []

        def start(environment, kind, operator, credentials):
            if any(process.poll() is None for process in self.processes):
                raise ValueError("已有工作进程正在执行，请等待其完成")
            identity = create_upload(self.store, device["id"], environment, kind, operator)
            try:
                self.start_worker(["--upload", identity], credentials)
            except Exception:
                recover(self.store)
                raise
            created.append(identity)

        dialog = UploadDialog(self.store, device, start, self)
        if dialog.exec() == QDialog.DialogCode.Accepted:
            BackupHistoryDialog(self.store, self, selected=created[0]).exec()
            self.refresh()

    def show_backups(self):
        BackupHistoryDialog(self.store, self).exec()

    def one_device(self):
        ids = selected_ids(self.devices)
        if len(ids) != 1:
            raise ValueError("请在设备管理中选择一台设备")
        return self.store.one("SELECT * FROM devices WHERE id=?", (ids[0],))

    def add_device(self):
        dialog = DeviceDialog(
            parent=self, debug=self.store.setting("debug") == "1", on_save=self.service.save_device
        )
        if dialog.exec() == QDialog.DialogCode.Accepted:
            self.refresh_devices()

    def add_devices_by_ip(self):
        dialog = BatchDeviceDialog(self.service, self)
        if dialog.exec() == QDialog.DialogCode.Accepted:
            self.refresh_devices()
            self.statusBar().showMessage(f"已按 CPE IP 添加 {len(dialog.added_ids)} 台设备；初始状态为未查询")

    def edit_device(self, *_):
        device = self.guarded(self.one_device)
        if device:
            if device["model"] != "AM521":
                self.error("旧型号记录仅供历史追溯，不能转换为 AM521")
                return
            dialog = DeviceDialog(
                device,
                self,
                debug=self.store.setting("debug") == "1",
                on_save=lambda values: self.service.save_device(values, device["id"]),
            )
            if dialog.exec() == QDialog.DialogCode.Accepted:
                self.refresh_devices()

    def delete_devices(self):
        ids = selected_ids(self.devices)
        if (
            ids
            and QMessageBox.question(
                self, "删除设备", f"确认删除选中的 {len(ids)} 台设备？已有发布历史的设备会保留。"
            )
            == QMessageBox.StandardButton.Yes
        ):
            self.guarded(lambda: self.service.delete_devices(ids))
            self.refresh_devices()

    def import_devices(self):
        dialog = QDialog(self)
        dialog.setWindowTitle("从 Excel 导入设备")
        layout = QVBoxLayout(dialog)
        layout.addWidget(label("使用 .xlsx 文件导入设备，编号和 CPE IP 不能重复。"))
        layout.addWidget(button("下载导入模板", self.export_template))
        layout.addWidget(button("选择 Excel 文件", dialog.accept, True))
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        path, _ = QFileDialog.getOpenFileName(self, "批量导入设备", "", "Excel 工作簿 (*.xlsx)")
        if path:
            self.background(
                "导入设备",
                lambda: self.service.import_devices(path),
                lambda count: QMessageBox.information(
                    self, "导入完成", f"已导入 {count} 台设备；未查询实际 PLC。"
                ),
            )

    def export_template(self):
        path, _ = QFileDialog.getSaveFileName(
            self, "保存导入模板", "设备导入模板.xlsx", "Excel 工作簿 (*.xlsx)"
        )
        if path:

            def save():
                from openpyxl import Workbook

                workbook = Workbook()
                sheet = workbook.active
                sheet.title = "设备导入"
                sheet.append(["设备编号", "CPE IP地址", "PLC型号", "项目", "车间", "独立参数JSON"])
                sheet.append(["OHT-001", "192.0.2.1", "AM521", "示例项目", "一车间", '{"车辆编号":1}'])
                for column in "ABCDEF":
                    sheet.column_dimensions[column].width = 24
                sheet.freeze_panes = "A2"
                workbook.save(path)

            self.guarded(save)

    def cancel_query(self):
        if getattr(self, "query_token", None):
            self.store.set_setting("cancel_query", self.query_token)
            self.statusBar().showMessage("已请求取消尚未开始的查询")

    def query_devices(self):
        selected = selected_ids(self.devices)
        ids = selected or [d["id"] for d in self.store.rows("SELECT id FROM devices")]
        if not ids:
            self.error("请先添加设备")
            return

        targets, digest = query_targets(self.store, ids)
        dialog = QueryDialog(targets, not selected, self)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return

        def launch():
            token = uuid.uuid4().hex
            self.start_worker(
                ["--token", token, "--query", *map(str, ids)], {"targets": digest, **dialog.credentials()}
            )
            self.query_token = token
            self.query_process = self.processes[-1]
            self.refresh_button.setEnabled(False)
            self.cancel_button.show()
            self.statusBar().showMessage(f"正在只读查询 {len(ids)} 台设备")

        self.guarded(launch)

    def add_version(self):
        path, _ = QFileDialog.getOpenFileName(self, "选择 AM521 工程", "", "工程文件 (*.project)")
        if not path:
            return

        def show(info):
            dialog = VersionDialog(info, self)
            if dialog.exec() == QDialog.DialogCode.Accepted:
                author, notes = dialog.author.text(), dialog.notes.toPlainText()
                self.background(
                    "归档原始工程",
                    lambda: self.service.archive_project(path, author, notes, confirmed_sha=info.sha256),
                )

        self.background("解析工程", lambda: ProjectParser().parse(path), show)

    def version_details(self):
        ids = selected_ids(self.versions)
        if not ids:
            return
        version = self.store.one("SELECT * FROM versions WHERE id=?", (ids[0],))
        artifacts = self.store.rows("SELECT * FROM artifacts WHERE version_id=?", (ids[0],))
        lines = [
            "原始文件  " + version["filename"] + "  " + version["warnings"],
            "Git 提交  " + version["git_commit"],
            "工程 SHA256  " + version["source_sha"],
            "归档目录  " + str(self.store.root / "versions" / version["id"]),
        ]
        lines += [f"{a['model']}  {a['size']} 字节  SHA256 {a['sha256']}" for a in artifacts]
        lines.extend(
            f"{b['created_at']}  {b['operator']}  {STATES.get(b['status'], b['status'])}"
            for b in self.store.rows(
                "SELECT * FROM batches WHERE version_id=? ORDER BY created_at DESC", (ids[0],)
            )
        )
        self.version_detail.setPlainText("\n".join(lines))

    def build_project_copy(self):
        ids = selected_ids(self.versions)
        if not ids:
            return self.error("请选择已解析的 AM521 工程")

        def build():
            version = self.store.one("SELECT * FROM versions WHERE id=?", (ids[0],))
            if version["review"] != "已解析":
                raise ValueError("只允许构建已解析且无冲突的 AM521 工程")
            self.service.verify_version(ids[0])
            return build_project(
                self.store.root,
                self.store.setting("inopro_ide_path", DEFAULT_IDE),
                self.store.root / version["source_path"],
                version["source_sha"],
            )

        def show(report):
            warnings = report["diagnostics"].get("Warning", 0)
            QMessageBox.information(
                self, "离线构建", f"未报告编译错误，警告 {warnings} 条。未连接 PLC，未下载。"
            )

        self.background("使用工程副本离线构建", build, show)

    def verify_version(self):
        ids = selected_ids(self.versions)
        if ids:
            self.background(
                "校验版本完整性",
                lambda: self.service.verify_version(ids[0]),
                lambda _: QMessageBox.information(self, "校验完成", "工程和所有型号产物 SHA256 均匹配。"),
            )
        else:
            self.error("请选择一个版本")

    def select_outdated(self):
        if not self.target.currentData():
            self.error("请先归档并选择目标版本")
            return
        self.devices.clearSelection()
        target = self.target.currentText()
        for row in range(self.devices.rowCount()):
            if (
                self.devices.item(row, 4).text() != target
                and self.devices.item(row, 7).text() == "正常"
                and self.devices.item(row, 6).text() in ("模拟在线", "模拟离线", "未查询")
            ):
                for col in range(self.devices.columnCount()):
                    self.devices.item(row, col).setSelected(True)

    def plan(self, kind, ids=None, version_id=None, retries=None):
        ids = ids or selected_ids(self.devices)
        version_id = version_id or self.target.currentData()
        if not version_id:
            self.error("请先归档并选择目标版本")
            return

        # 归档校验可能读取大文件，计划预览在后台线程完成。
        def show(plan):
            version = self.store.one("SELECT name FROM versions WHERE id=?", (version_id,))
            dialog = PlanDialog(plan, version["name"], self.store.setting("operator"), kind, self)
            if dialog.exec() == QDialog.DialogCode.Accepted:
                operator, reason = dialog.operator.text(), dialog.reason.text()

                def launch(batch_id):
                    self.active_batch = batch_id
                    self.nav.setCurrentRow(3)
                    self.guarded(lambda: self.start_worker(["--batch", batch_id]))
                    self.refresh()

                self.background(
                    "创建发布计划",
                    lambda: self.service.create_batch(ids, version_id, operator, reason, kind, retries),
                    launch,
                )

        self.background(
            "校验发布计划", lambda: self.service.preview(ids, version_id, kind, kind != "deploy"), show
        )

    def pause(self):
        if self.active_batch:
            self.guarded(lambda: self.service.pause(self.active_batch))
            self.refresh_batch()

    def resume(self):
        if self.active_batch:

            def run():
                if any(process.poll() is None for process in self.processes):
                    raise ValueError("当前工作进程正在退出，请稍后再继续")
                self.service.resume(self.active_batch)
                self.start_worker(["--batch", self.active_batch])

            self.guarded(run)

    def cancel_waiting(self):
        if (
            self.active_batch
            and QMessageBox.question(self, "取消等待任务", "确认取消本批次尚未开始的任务？")
            == QMessageBox.StandardButton.Yes
        ):
            self.guarded(lambda: self.service.cancel_waiting(self.active_batch))
            self.refresh()

    def retry(self):
        if not self.active_batch:
            return
        batch = self.store.one("SELECT * FROM batches WHERE id=?", (self.active_batch,))
        tasks = self.store.rows(
            "SELECT * FROM tasks WHERE batch_id=? AND status='failed'", (self.active_batch,)
        )
        if not tasks:
            self.error("此批次没有可重试的失败任务；未知结果不能直接重试")
            return
        selected = set(selected_ids(self.tasks))
        if selected:
            tasks = [task for task in tasks if task["id"] in selected]
        if not tasks:
            self.error("所选任务不是失败任务")
            return
        retries = {task["device_id"]: task["id"] for task in tasks}
        self.plan("retry", list(retries), batch["version_id"], retries)

    def reconcile(self):
        device = self.guarded(self.one_device)
        if device:
            dialog = ReasonDialog("模拟状态核实并解除隔离", self.store.setting("operator"), self)
            if dialog.exec() == QDialog.DialogCode.Accepted:
                self.guarded(
                    lambda: self.service.reconcile(
                        device["id"], dialog.operator.text(), dialog.reason.toPlainText()
                    )
                )
                self.refresh()

    def restore_parameters(self):
        device = self.guarded(self.one_device)
        if device:
            dialog = ReasonDialog("仅恢复模拟器参数基线", self.store.setting("operator"), self)
            if dialog.exec() == QDialog.DialogCode.Accepted:
                self.guarded(
                    lambda: self.service.restore_mock_parameters(
                        device["id"], dialog.operator.text(), dialog.reason.toPlainText()
                    )
                )

    def view_history(self, *_):
        ids = selected_ids(self.history)
        if ids:
            self.active_batch = ids[0]
            self.refresh_batch()
            self.nav.setCurrentRow(3)

    def export_history(self):
        ids = selected_ids(self.history)
        if not ids:
            self.error("请选择一个历史批次")
            return
        path, _ = QFileDialog.getSaveFileName(self, "导出审计记录", "发布审计.json", "JSON (*.json)")
        if path:

            def save():
                from pathlib import Path

                batch_id = ids[0]
                payload = {
                    "environment": "mock",
                    "batch": self.store.one("SELECT * FROM batches WHERE id=?", (batch_id,)),
                    "tasks": self.store.rows("SELECT * FROM tasks WHERE batch_id=?", (batch_id,)),
                    "events": self.store.rows(
                        "SELECT * FROM events WHERE batch_id=? ORDER BY id", (batch_id,)
                    ),
                    "parameter_backups": self.store.rows(
                        "SELECT p.* FROM parameter_backups p JOIN tasks t ON t.id=p.task_id WHERE t.batch_id=?",
                        (batch_id,),
                    ),
                }
                Path(path).write_text(json.dumps(payload, ensure_ascii=False, indent=2), "utf-8")

            self.guarded(save)

    def save_settings(self):
        if self.upload_mode.currentIndex() and not self.ide.text().strip():
            return self.error("实机只读上载需要 InoProShop 路径")
        self.store.set_setting("inopro_ide_path", self.ide.text().strip() or DEFAULT_IDE)
        self.store.set_setting("upload_environment", self.upload_mode.currentData())
        self.store.set_setting("debug", str(int(self.debug.isChecked())))
        self.update_upload_mode()
        self.store.set_setting("plc_query_timeout", str(self.timeout.value()))
        self.store.set_setting("operator", self.operator.text().strip())
        self.statusBar().showMessage("设置已保存")

    def load_demo(self):
        if (
            QMessageBox.question(self, "装载模拟示例", "将创建 120 台模拟设备和 2 个示例版本，确认继续？")
            == QMessageBox.StandardButton.Yes
        ):
            self.background("装载演示数据", lambda: seed(self.store))

    def closeEvent(self, event):
        active = self.store.rows("SELECT 1 FROM batches WHERE status IN ('queued','running','pausing')")
        if self.jobs or any(p.poll() is None for p in self.processes) or active:
            event.ignore()
            self.error("工作尚未结束。请暂停后续任务并等待当前任务安全结束，再关闭窗口。")
        else:
            self.timer.stop()
            self.version_host.close()
            event.accept()
