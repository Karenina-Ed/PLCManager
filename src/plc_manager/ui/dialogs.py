"""面向电气工程师的设备、版本和受控发布对话框。"""

import json

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QFormLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from ..service import FAULTS, MODELS, validate_device


def buttons(dialog, layout):
    box = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
    box.button(QDialogButtonBox.StandardButton.Ok).setText("确认")
    box.button(QDialogButtonBox.StandardButton.Cancel).setText("取消")
    box.accepted.connect(dialog.accept)
    box.rejected.connect(dialog.reject)
    layout.addWidget(box)
    return box


class DeviceDialog(QDialog):
    def __init__(self, device=None, parent=None, *, on_save=None):
        super().__init__(parent)
        self._on_save = on_save
        self._saved = False
        device = device or {}
        self.setWindowTitle("编辑设备" if device else "添加设备")
        self.resize(510, 550)
        layout = QVBoxLayout(self)
        layout.addWidget(QLabel("AM521 · CPE 网关 1217 → 节点 0000 · 保存时不连接 PLC"))
        form = QFormLayout()
        self.fields = {}
        for key, label in (
            ("code", "设备编号"),
            ("ip", "CPE IP 地址"),
            ("project", "项目"),
            ("workshop", "车间"),
        ):
            field = QLineEdit(str(device.get(key, "")))
            field.setObjectName(key)
            form.addRow(label, field)
            self.fields[key] = field
        self.model = QComboBox()
        self.model.addItems(MODELS)
        self.model.setCurrentText(device.get("model", "AM521"))
        form.addRow("PLC 型号", self.model)
        self.parameters = QTextEdit()
        self.parameters.setPlainText(
            json.dumps(json.loads(device.get("parameters", "{}")), ensure_ascii=False, indent=2)
        )
        self.parameters.setMaximumHeight(140)
        form.addRow("车辆独立参数 JSON", self.parameters)
        self.online = QCheckBox("模拟设备可访问")
        self.online.setChecked(bool(device.get("mock_online", True)))
        form.addRow("模拟连接", self.online)
        self.fault = QComboBox()
        for value, label in zip(
            FAULTS, ("无故障", "预检查失败", "备份失败", "下载失败", "回读失败", "参数被改变")
        ):
            self.fault.addItem(label, value)
        self.fault.setCurrentIndex(FAULTS.index(device.get("mock_fault", "")))
        form.addRow("故障注入", self.fault)
        layout.addLayout(form)
        buttons(self, layout)

    def accept(self):
        if self._saved:
            return
        try:
            values = self.values()
            validate_device(values)
            if self._on_save is not None:
                self._on_save(values)
        except Exception as exc:
            # 校验及数据库保存都在关闭前完成；失败只关闭提示框，保留整个表单。
            QMessageBox.warning(self, "操作未完成", str(exc))
            for field in self.fields.values():
                if not field.text().strip():
                    field.setFocus()
                    break
            return
        self._saved = True
        super().accept()

    def values(self):
        return {
            **{key: field.text() for key, field in self.fields.items()},
            "model": self.model.currentText(),
            "parameters": self.parameters.toPlainText(),
            "mock_online": self.online.isChecked(),
            "mock_fault": self.fault.currentData(),
        }


class FileField(QWidget):
    def __init__(self, title, file_filter):
        super().__init__()
        self.title, self.file_filter = title, file_filter
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        self.path = QLineEdit()
        choose = QPushButton("选择文件")
        choose.clicked.connect(self.choose)
        layout.addWidget(self.path, 1)
        layout.addWidget(choose)

    def choose(self):
        path, _ = QFileDialog.getOpenFileName(self, self.title, "", self.file_filter)
        if path:
            self.path.setText(path)


class VersionDialog(QDialog):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("归档 PLC 工程版本")
        self.resize(720, 500)
        layout = QVBoxLayout(self)
        note = QLabel("选择 AM521 已构建的 Application.userprg。兼容性为人工声明，尚未通过真实 PLC 验证。")
        note.setWordWrap(True)
        layout.addWidget(note)
        form = QFormLayout()
        self.name, self.author = QLineEdit(), QLineEdit()
        self.notes = QTextEdit()
        self.notes.setMaximumHeight(110)
        self.source = FileField("选择工程归档", "工程文件 (*.project *.projectarchive *.zip);;所有文件 (*)")
        self.artifacts = {
            model: FileField(f"选择 {model} 独立产物", "用户程序 (*.userprg)") for model in MODELS
        }
        for label, field in (
            ("版本名称", self.name),
            ("修改人员", self.author),
            ("修改说明", self.notes),
            ("工程归档", self.source),
        ):
            form.addRow(label, field)
        for model, field in self.artifacts.items():
            form.addRow(model + " 产物", field)
        self.mock_only = QCheckBox("这些文件仅为模拟示例，不是实际构建产物")
        form.addRow(self.mock_only)
        layout.addLayout(form)
        buttons(self, layout)

    def values(self):
        return (
            self.name.text(),
            self.author.text(),
            self.notes.toPlainText(),
            self.source.path.text(),
            {model: field.path.text() for model, field in self.artifacts.items() if field.path.text()},
            self.mock_only.isChecked(),
        )


class ReasonDialog(QDialog):
    def __init__(self, title, operator="", parent=None):
        super().__init__(parent)
        self.setWindowTitle(title)
        self.resize(480, 220)
        layout = QVBoxLayout(self)
        form = QFormLayout()
        self.operator = QLineEdit(operator)
        self.reason = QTextEdit()
        form.addRow("操作人", self.operator)
        form.addRow("核实说明 / 原因", self.reason)
        layout.addLayout(form)
        buttons(self, layout)


class PlanDialog(QDialog):
    def __init__(self, plan, version_name, operator, kind, parent=None):
        super().__init__(parent)
        self.setWindowTitle("确认模拟发布计划")
        self.resize(960, 580)
        layout = QVBoxLayout(self)
        title = QLabel(
            f"{version_name}  ·  {len(plan)} 台设备  ·  "
            + {"deploy": "发布", "rollback": "历史回滚", "retry": "失败重试"}[kind]
        )
        title.setObjectName("sectionTitle")
        layout.addWidget(title)
        note = QLabel("仅执行模拟操作。发布前备份车辆参数；回读一致才解除隔离；失败自动暂停后续任务。")
        note.setWordWrap(True)
        layout.addWidget(note)
        table = QTableWidget(len(plan), 5)
        table.setHorizontalHeaderLabels(["设备", "型号", "IP 地址", "当前 → 目标", "产物 SHA256"])
        table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        for row, device in enumerate(plan):
            for col, value in enumerate(
                (
                    device["code"],
                    device["model"],
                    device["ip"],
                    f"{device['current_version'] or '未知'} → {version_name}",
                    device["artifact_sha"],
                )
            ):
                item = QTableWidgetItem(str(value))
                item.setToolTip(str(value))
                table.setItem(row, col, item)
        layout.addWidget(table)
        form = QFormLayout()
        self.operator = QLineEdit(operator)
        self.reason = QLineEdit()
        form.addRow("操作人（必填）", self.operator)
        form.addRow("原因（重试 / 回滚必填）", self.reason)
        layout.addLayout(form)
        self.confirm = QCheckBox("已核对型号、目标版本及车辆参数；确认执行模拟任务")
        layout.addWidget(self.confirm)
        box = buttons(self, layout)
        ok = box.button(QDialogButtonBox.StandardButton.Ok)
        ok.setText("开始模拟发布")
        ok.setEnabled(False)

        def validate():
            ok.setEnabled(
                self.confirm.isChecked()
                and bool(self.operator.text().strip())
                and (kind == "deploy" or bool(self.reason.text().strip()))
            )

        self.confirm.toggled.connect(validate)
        self.operator.textChanged.connect(validate)
        self.reason.textChanged.connect(validate)
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose, False)
