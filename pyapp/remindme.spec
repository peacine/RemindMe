# -*- mode: python ; coding: utf-8 -*-
from PyInstaller.utils.hooks import collect_submodules

block_cipher = None

# 把这些资源打包进 exe 内的 _MEIPASS 目录
datas = [
    ('web/index.html', 'web'),
    ('web/app.js', 'web'),
    ('web/reminder.html', 'web'),
    ('web/tray.html', 'web'),
    ('icon.ico', '.'),
]

hiddenimports = []
hiddenimports += collect_submodules('webview')
hiddenimports += collect_submodules('webview.platforms')
hiddenimports += ['clr', 'pythonnet']

a = Analysis(
    ['remindme_web.py'],
    pathex=[],
    binaries=[],
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=['tkinter', 'matplotlib', 'numpy', 'pandas'],
    win_no_prefer_redirects=False,
    win_private_assemblies=False,
    cipher=block_cipher,
    noarchive=False,
)
pyz = PYZ(a.pure, a.zipped_data, cipher=block_cipher)

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.zipfiles,
    a.datas,
    [],
    name='RemindMe',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    upx_exclude=[],
    runtime_tmpdir=None,
    console=False,          # 无控制台窗口
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon='icon.ico',
)
