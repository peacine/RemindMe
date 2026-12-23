# -*- coding: utf-8 -*-
"""全局版本号：唯一来源。

改版本只改这里 —— 打包时 remindme.spec 会把同一个值写进 exe 的文件版本
（资源管理器属性里的「产品版本」），界面「关于」也读它，两处不会再对不上。
"""
__version__ = "0.1.10"

# 主版本.次版本.修订号，供 PyInstaller 的资源段使用（不足四位时自动补 0）
def version_tuple():
    parts = []
    for piece in __version__.split("."):
        num = "".join(ch for ch in piece if ch.isdigit())
        parts.append(int(num) if num else 0)
    while len(parts) < 4:
        parts.append(0)
    return tuple(parts[:4])


def version_text():
    return ".".join(str(v) for v in version_tuple())
