# -*- mode: python ; coding: utf-8 -*-
import os
import sys

from PyInstaller.utils.hooks import collect_data_files, collect_submodules
from PyInstaller.utils.win32.versioninfo import (
    VSVersionInfo, FixedFileInfo, StringFileInfo, StringTable, StringStruct,
    VarFileInfo, VarStruct,
)

sys.path.insert(0, globals().get('SPECPATH') or os.path.dirname(globals().get('SPEC', 'remindme.spec')))
import version as appver      # 版本号唯一来源：pyapp/version.py

block_cipher = None

# 把这些资源打包进 exe 内的 _MEIPASS 目录
datas = [
    ('web/index.html', 'web'),
    ('web/app.js', 'web'),
    ('web/i18n.js', 'web'),
    ('web/reminder.html', 'web'),
    ('web/tray.html', 'web'),
    ('icon.ico', '.'),
]
# pywebview 的官方 hook 只收 webview/lib，不收 webview/js；缺了注入脚本
# window.pywebview 就永远不会出现（页面只剩静态骨架、按钮全部失效）。
datas += collect_data_files('webview', subdir='js')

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

# exe 的文件属性（右键 → 属性 → 详细信息）：版本号跟 version.py 走
_ver = appver.version_tuple()
exe_version = VSVersionInfo(
    ffi=FixedFileInfo(
        filevers=_ver, prodvers=_ver,
        mask=0x3f, flags=0x0, OS=0x40004, fileType=0x1, subtype=0x0, date=(0, 0),
    ),
    kids=[
        StringFileInfo([StringTable('080404b0', [
            StringStruct('CompanyName', 'RemindMe'),
            StringStruct('FileDescription', 'RemindMe 桌面待办提醒'),
            StringStruct('FileVersion', appver.version_text()),
            StringStruct('InternalName', 'RemindMe'),
            StringStruct('OriginalFilename', 'RemindMe.exe'),
            StringStruct('ProductName', 'RemindMe'),
            StringStruct('ProductVersion', appver.version_text()),
        ])]),
        VarFileInfo([VarStruct('Translation', [2052, 1200])]),   # 简体中文
    ],
)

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
    version=exe_version,
)
