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
    # 这些库应用完全不用，是 webview 依赖链(pkg_resources/setuptools)间接带进来的：
    # lxml 的 etree/objectify 两个 pyd 就占 ~3MB，bs4/html5lib 也白白进 PYZ。
    # 另外：setuptools 的运行时 hook 会把自带的 distutils tests / pygments / _pytest /
    # packaging / more_itertools 全拖进来（约 3MB 未压缩）；bottle 只在模板功能里
    # 懒导入 jinja2；pefile / PyInstaller 只在构建期用。运行期都不需要，统一排掉。
    # 注意：openpyxl 是导出 Excel 真正要用的，不能排；cffi 被 clr_loader/pythonnet 用，保留。
    excludes=['tkinter', 'matplotlib', 'numpy', 'pandas',
              'lxml', 'bs4', 'html5lib',
              'setuptools', 'pkg_resources', 'distutils', '_distutils_hack',
              'pygments', '_pytest', 'pytest', 'py', 'pluggy', 'iniconfig',
              'packaging', 'more_itertools', 'jaraco', 'backports',
              'jinja2', 'doctest', 'pydoc', 'pydoc_data',
              'unittest', 'test', 'pefile', 'PyInstaller'],
    win_no_prefer_redirects=False,
    win_private_assemblies=False,
    cipher=block_cipher,
    noarchive=False,
)
# Pillow 12 默认把 AVIF / WebP / FreeType / LCMS / Tk 等原生扩展全打进来，
# 光 _avif 一个就 4MB（压缩后）。本应用只用 Image.new / ImageDraw / ICO 读取 /
# LANCZOS 缩放，这些扩展一个都用不到。只保留核心 _imaging（和极小的 _imagingmath）。
_drop_pil_exts = ('_avif', '_webp', '_imagingft', '_imagingcms',
                  '_imagingtk', '_imagingmorph')
a.binaries = [
    b for b in a.binaries
    if not (b[0].replace('/', '\\').lower().startswith('pil\\')
            and any(b[0].lower().startswith('pil\\' + ext + '.')
                    for ext in _drop_pil_exts))
]
# 注意：不能删 pywebview/lib/runtimes 下的 win-arm64、win-x86 目录。
# platforms/edgechromium.py 导入时会循环检查 win-arm64 / win-x64 / win-x86 三份
# 加载器，缺任何一个都会在启动时抛 FileNotFoundError（Cannot find win-arm64）。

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
