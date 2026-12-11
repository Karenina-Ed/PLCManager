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
QPushButton#danger { color: #b84242; }
QLineEdit, QComboBox, QTextEdit, QPlainTextEdit { padding: 8px; background: white; border: 1px solid #dce4ef; border-radius: 6px; color: #243654; selection-background-color: #dbe9ff; }
QComboBox { min-width: 90px; }
QTableWidget { background: white; alternate-background-color: #f8faff; border: 1px solid #e3e9f1; border-radius: 7px; gridline-color: #edf1f7; selection-background-color: #e6efff; selection-color: #154ba7; }
QTableWidget::item { padding: 8px; }
QHeaderView::section { background: #f7f9fc; color: #687a94; padding: 11px 8px; border: none; border-bottom: 1px solid #e3e9f1; font-weight: 600; }
QProgressBar { border: none; background: #e5edf9; border-radius: 6px; height: 18px; text-align: center; }
QProgressBar::chunk { background: #3478f6; border-radius: 6px; }
QCheckBox { spacing: 8px; }
QStatusBar { background: white; color: #687a94; }
QScrollBar:vertical { width: 10px; background: #f3f6fa; }
QScrollBar::handle:vertical { background: #cbd5e4; border-radius: 4px; min-height: 25px; }
"""
