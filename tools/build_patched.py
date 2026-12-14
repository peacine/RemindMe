"""打包入口：给 Python 3.10.0rc2 的 dis 模块打内存补丁后再跑 PyInstaller。

rc2 的 dis._get_const_info 对 const_index 越界没有保护，PyInstaller 扫描
某些模块的字节码时会 IndexError。这里只做边界保护，不修改系统文件。
"""
import sys
import dis

_orig = dis._get_const_info


def _safe(const_index, const_list):
    try:
        return _orig(const_index, const_list)
    except IndexError:
        return const_index, repr(const_index)


dis._get_const_info = _safe

from PyInstaller.__main__ import run

run()
