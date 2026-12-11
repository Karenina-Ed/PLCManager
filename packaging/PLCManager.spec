# -*- mode: python ; coding: utf-8 -*-
from pathlib import Path

root = Path(SPECPATH).parent
a = Analysis([str(root / 'packaging' / 'launcher.py')], pathex=[str(root / 'src')],
             binaries=[], datas=[(str(root / 'src' / 'plc_manager' / 'ui' / 'assets'), 'plc_manager/ui/assets'),
                                  (str(root / 'src' / 'plc_manager' / 'vendor'), 'plc_manager/vendor')], hiddenimports=['plc_manager.worker'],
             hookspath=[], hooksconfig={}, runtime_hooks=[],
             excludes=['PySide6.QtWebEngineCore', 'PySide6.QtWebEngineWidgets', 'PySide6.QtPdf',
                       'pytest', 'ruff', 'pypdf'], noarchive=False)
pyz = PYZ(a.pure)
exe = EXE(pyz, a.scripts, [], exclude_binaries=True, name='PLCManager',
          debug=False, bootloader_ignore_signals=False, strip=False, upx=False, console=False)
coll = COLLECT(exe, a.binaries, a.datas, strip=False, upx=False, name='PLCManager')
