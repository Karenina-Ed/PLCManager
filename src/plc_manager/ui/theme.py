from pathlib import Path

_ASSETS = (Path(__file__).parent / "assets").as_posix()

STYLE = """
* { font-family: 'Microsoft YaHei UI', 'Segoe UI'; font-size: 13px; }
QMainWindow, QDialog { background: #f3f6fa; color: #172b4d; }
QWidget#sidebar { background: #ffffff; border-right: 1px solid #e3e9f1; }
QLabel { color: #243654; background: transparent; }
QLabel#brand { font-size: 23px; font-weight: 700; color: #115ad6; }
QLabel#title { font-size: 27px; font-weight: 700; }
QLabel#sectionTitle { font-size: 18px; font-weight: 600; }
QLabel#muted { color: #74839b; }
QLabel#badge { color: #a55a00; background: #fff3db; border: 1px solid #f0d49c; border-radius: 6px; padding: 8px; }
QListWidget#nav { background: white; border: none; outline: 0; padding: 8px; }
QListWidget#nav::item { padding: 15px 18px; margin: 4px 0; border-radius: 7px; color: #52627b; }
QListWidget#nav::item:selected { background: #eaf1ff; color: #175bd3; font-weight: 600; }
QFrame#card { background: white; border: 1px solid #e3e9f1; border-radius: 10px; }
QLabel#metric { font-size: 30px; font-weight: 700; color: #172b4d; }
QPushButton { padding: 9px 14px; background: white; color: #344967; border: 1px solid #d9e1ee; border-radius: 6px; }
QPushButton:hover { background: #edf3ff; border-color: #91b7fc; }
QPushButton:disabled { background: #edf0f5; color: #a3adbc; }
QPushButton#primary { background: #2563eb; color: white; border: 1px solid #2563eb; font-weight: 600; }
QPushButton#primary:hover { background: #174fd0; }
QPushButton#addDevice { min-height: 20px; padding: 8px 36px 8px 12px; border-radius: 8px; }
QPushButton#addDevice::menu-indicator { image: url("__ASSETS__/chevron-down.svg"); subcontrol-origin: padding; subcontrol-position: center right; right: 8px; width: 16px; height: 16px; }
QPushButton#addDevice:pressed { border-color: #4f87ee; background: white; }
QPushButton#addDevice::menu-indicator:pressed { image: url("__ASSETS__/chevron-up.svg"); }
QMenu { background: #ffffff; color: #344967; border: 1px solid #dce4ef; border-radius: 8px; padding: 5px; }
QMenu::item { padding: 9px 12px; border-radius: 5px; }
QMenu::item:selected { background: #eaf1ff; color: #175bd3; }
QMenu::separator { height: 1px; background: #e3e9f1; margin: 5px 8px; }
QPushButton#danger { color: #b84242; }
QLineEdit, QComboBox, QTextEdit, QPlainTextEdit { padding: 8px; background: white; border: 1px solid #dce4ef; border-radius: 6px; color: #243654; selection-background-color: #dbe9ff; }
QComboBox { min-width: 90px; min-height: 20px; padding: 8px 36px 8px 12px; background: #ffffff; border: 1px solid #dce4ef; border-radius: 8px; }
QComboBox:hover { border-color: #9ebcf2; background: #fbfdff; }
QComboBox:focus, QComboBox:on { border: 1px solid #4f87ee; background: #ffffff; }
QComboBox:disabled { color: #9ba8ba; background: #f0f3f8; border-color: #e2e8f0; }
QComboBox::drop-down { subcontrol-origin: padding; subcontrol-position: top right; width: 32px; border: none; border-top-right-radius: 8px; border-bottom-right-radius: 8px; background: transparent; }
QComboBox::down-arrow { image: url("__ASSETS__/chevron-down.svg"); width: 16px; height: 16px; }
QComboBox::down-arrow:on { image: url("__ASSETS__/chevron-up.svg"); }
QComboBox::down-arrow:disabled { image: url("__ASSETS__/chevron-disabled.svg"); }
QComboBox QLineEdit { border: none; border-radius: 0; padding: 0; background: transparent; selection-background-color: #dbe9ff; }
QComboBox QAbstractItemView { border: 1px solid #dce4ef; border-radius: 8px; padding: 5px; background: #ffffff; color: #344967; outline: 0; selection-background-color: #eaf1ff; selection-color: #175bd3; }
QComboBox QAbstractItemView::item { min-height: 28px; padding: 5px 10px; border: none; border-radius: 5px; }
QComboBox QAbstractItemView::item:hover, QComboBox QAbstractItemView::item:selected { background: #eaf1ff; color: #175bd3; }
QTableWidget { background: white; alternate-background-color: #f8faff; border: 1px solid #e3e9f1; border-radius: 7px; gridline-color: #edf1f7; selection-background-color: #e6efff; selection-color: #154ba7; }
QTableWidget::item { padding: 8px; }
QHeaderView::section { background: #f7f9fc; color: #687a94; padding: 11px 8px; border: none; border-bottom: 1px solid #e3e9f1; font-weight: 600; }
QProgressBar { border: none; background: #e5edf9; border-radius: 6px; height: 18px; text-align: center; }
QProgressBar::chunk { background: #3478f6; border-radius: 6px; }
QCheckBox { spacing: 8px; }
QStatusBar { background: white; color: #687a94; }
QScrollBar:vertical { width: 10px; background: #f3f6fa; }
QScrollBar::handle:vertical { background: #cbd5e4; border-radius: 4px; min-height: 25px; }
""".replace("__ASSETS__", _ASSETS)
