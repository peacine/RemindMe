# -*- coding: utf-8 -*-
"""
RemindMe - Windows 待办提醒工具（Web 界面版）
pywebview(WebView2) + SQLite + pystray 托盘 + PyInstaller 单文件打包
数据目录: %LOCALAPPDATA%\\RemindMe
"""
import os
import re
import sys
import csv
import json
import time
import sqlite3
import threading
import ctypes
import ctypes.wintypes
import calendar
import shutil
import traceback
import webbrowser
import hashlib
import glob
import subprocess
import urllib.error
import urllib.request
from datetime import datetime, timedelta, date
from pathlib import Path

import webview
import pystray
from PIL import Image, ImageDraw

from version import __version__ as APP_VERSION

# ---------------- 图标 ----------------
def draw_bell_icon(size=64):
    """橙红圆角底 + 白色铃铛；以 4x 分辨率绘制后缩小，保证小尺寸也平滑。"""
    hi = size * 4
    s = hi / 120.0
    def box(a, b, c, d): return [int(round(v * s)) for v in (a, b, c, d)]
    def pts(*xy): return [(int(round(x * s)), int(round(y * s))) for x, y in xy]
    img = Image.new("RGBA", (hi, hi), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    # 圆角背景
    d.rounded_rectangle(box(12, 12, 108, 108), radius=int(24 * s), fill="#D85A30")
    # 两侧响铃线
    lw = max(2, int(4 * s))
    d.line(pts((27, 40), (20, 35)), fill="#F5C4B3", width=lw)
    d.line(pts((93, 40), (100, 35)), fill="#F5C4B3", width=lw)
    # 铃身：顶部半圆 + 中段矩形 + 底部梯形
    d.pieslice(box(41, 32, 79, 70), 180, 360, fill="white")
    d.rectangle(box(41, 51, 79, 64), fill="white")
    d.polygon(pts((41, 64), (79, 64), (86, 75), (34, 75)), fill="white")
    # 顶部把手 + 底部铃舌 + 铃身橙点
    d.ellipse(box(55, 25, 65, 35), fill="white")
    d.ellipse(box(55, 76, 65, 86), fill="white")
    d.ellipse(box(55, 58, 65, 68), fill="#D85A30")
    return img.resize((size, size), Image.LANCZOS)

# ---------------- 路径 ----------------
APP_NAME = "RemindMe"

def app_dir():
    base = os.environ.get("LOCALAPPDATA") or os.path.expanduser("~")
    d = os.path.join(base, APP_NAME)
    os.makedirs(d, exist_ok=True)
    return d

DB_PATH = os.path.join(app_dir(), "remindme.db")
SETTINGS_PATH = os.path.join(app_dir(), "settings.json")
# settings.json 会被界面线程、备份线程和提醒线程同时读写；所有读写都在此锁内完成，
# 避免 load → 改 → save 互相覆盖，或写到一半被另一个线程读到半截 JSON。
_SETTINGS_LOCK = threading.RLock()
LOG_PATH = os.path.join(app_dir(), "runtime.log")
NOSANDBOX_FLAG = os.path.join(app_dir(), "webview2_nosandbox.flag")
# 兼容旧开关：存在这个文件也会关掉 GPU 硬件加速（现在默认就关，等同默认）
NOGPU_FLAG = os.path.join(app_dir(), "webview2_nogpu.flag")
# 默认用软件渲染（--disable-gpu）：部分显卡 / 驱动 / 远程桌面下 WebView2 硬件合成会白屏
# （提醒浮窗尤其容易在从隐藏变可见后停在白屏），软件渲染也更省内存。确实需要硬件加速时
# 在数据目录新建这个文件即可重新打开（存在 webview2_nogpu.flag 时仍以关闭为准）。
ENABLE_GPU_FLAG = os.path.join(app_dir(), "webview2_gpu.flag")
# 手动更新：只认 GitHub Releases 里同名 exe 资源，下载到数据目录后再交给
# 独立的 PowerShell 更新器替换（运行中的 exe 不能直接覆盖）。
UPDATE_REPO = "peacine/RemindMe"
UPDATE_API = os.environ.get(
    "REMINDME_UPDATE_API",
    "https://api.github.com/repos/%s/releases/latest" % UPDATE_REPO)
# 检查新版优先走 jsDelivr 上的静态清单：GitHub 匿名 API 每小时仅 60 次/出口 IP，
# 代理共享出口很容易 403 限流；静态清单不占配额，国内直连也稳定。
# 清单由发布流程随版本一起提交到仓库根目录 update.json，并在发布后通知 jsDelivr 刷新缓存。
UPDATE_MANIFEST_URL = os.environ.get(
    "REMINDME_UPDATE_MANIFEST_URL",
    "https://cdn.jsdelivr.net/gh/%s@master/update.json" % UPDATE_REPO)
# 参考 Tools3000 的多源更新检测：清单也走多个镜像，主源被墙/超时自动换下一个；
# 都拿不到清单再回退 GitHub Releases API。设置环境变量时只用指定地址（测试用）。
UPDATE_MANIFEST_MIRRORS = (
    "https://cdn.jsdelivr.net/gh/%s@master/update.json" % UPDATE_REPO,
    "https://fastly.jsdelivr.net/gh/%s@master/update.json" % UPDATE_REPO,
    "https://raw.githubusercontent.com/%s/master/update.json" % UPDATE_REPO,
)
UPDATE_RELEASE_PAGE = "https://github.com/%s/releases" % UPDATE_REPO
UPDATE_ASSET = "RemindMe.exe"
UPDATE_DIR = os.path.join(app_dir(), "updates")
UPDATE_STATUS = os.path.join(app_dir(), "update_status.json")
# 上次成功检查的结果持久化到磁盘：GitHub 匿名 API 每小时仅 60 次/出口 IP，
# 一旦限流，内存缓存又因重启丢失，用户就会反复看到「请求太频繁」。
UPDATE_CACHE = os.path.join(app_dir(), "update_cache.json")
UPDATE_UA = "RemindMe/%s (manual updater)" % APP_VERSION


def patch_webview2_args():
    """给 WebView2 追加启动参数（必须在 create_window 之前调用）。

    pywebview 在 EdgeChrome.__init__ 里写死了 AdditionalBrowserArguments，环境变量
    WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS 会被它覆盖，所以只能从
    CoreWebView2CreationProperties 这层拦截：子类化后重写 __setattr__，赋值时拼上去。

    开关文件（都在 %LOCALAPPDATA%\\RemindMe 下，删掉即恢复默认）：
    - 默认追加 --disable-gpu：关掉硬件加速，避免部分显卡 / 驱动 / 远程桌面下
      WebView2 白屏，GPU 进程也从 ~290MB 降到 ~110MB，代价是滚动和动画走软件光栅化。
      需要硬件加速时新建 webview2_gpu.flag（存在 webview2_nogpu.flag 时仍关闭）。
    - webview2_nosandbox.flag → --no-sandbox：这台机器上渲染进程沙箱起不来，不放行
      就没有 renderer 进程，窗口一片空白（页面和 pywebview 桥接都不可用）
    - webview2_nogpu.flag → --disable-gpu（旧开关，保留兼容）
    """
    if sys.platform != "win32":
        return
    extra = []
    if os.path.exists(NOSANDBOX_FLAG):
        extra.append("--no-sandbox")
    if os.path.exists(NOGPU_FLAG) or not os.path.exists(ENABLE_GPU_FLAG):
        extra.append("--disable-gpu")
    # 调试用：临时追加参数，例如 REMINDME_WV_ARGS="--disable-gpu"
    extra += os.environ.get("REMINDME_WV_ARGS", "").split()
    # 内存优化（2026-12-26 实测，任务管理器口径私有内存 272MB → 202MB）：
    # - 三个 WebView2 窗口（主界面 / 提醒浮窗 / 托盘菜单）默认各起一个 renderer，
    #   限制为 1 个后三个页面共用同一渲染进程，少两个 renderer（~70MB → ~45MB）；
    # - 软件渲染模式下再把 GPU 进程并入浏览器进程（--in-process-gpu），少一个
    #   ~28MB 的 gpu-process；开硬件加速（webview2_gpu.flag）时不加，保持独立 GPU 进程。
    extra.append("--renderer-process-limit=1")
    if "--disable-gpu" in extra:
        extra.append("--in-process-gpu")
    if not extra:
        return
    try:
        import webview.platforms.edgechromium as ec
        base = ec.CoreWebView2CreationProperties

        class _Props(base):
            def __setattr__(self, name, value):
                if name == "AdditionalBrowserArguments" and isinstance(value, str):
                    value = (value + " " + " ".join(extra)).strip()
                base.__setattr__(self, name, value)

        ec.CoreWebView2CreationProperties = _Props
        _log("WebView2 追加启动参数：" + " ".join(extra))
    except Exception as e:
        _log(f"追加 WebView2 启动参数失败：{e}")

def _log(msg):
    try:
        print(f"[{datetime.now():%Y-%m-%d %H:%M:%S}] {msg}")
    except Exception:
        pass


def setup_logging():
    """无控制台 exe：把 stdout/stderr 和未捕获异常落到本地日志，便于事后定位。"""
    try:
        if os.path.exists(LOG_PATH) and os.path.getsize(LOG_PATH) > 1024 * 1024:
            os.replace(LOG_PATH, LOG_PATH + ".1")
        f = open(LOG_PATH, "a", encoding="utf-8", buffering=1)
        sys.stdout = f
        sys.stderr = f
        # pywebview 的 logger 在 import 时就绑定了 stderr，这里改指向日志文件
        import logging
        for h in logging.getLogger("pywebview").handlers:
            if isinstance(h, logging.StreamHandler):
                h.setStream(f)
        _log(f"===== RemindMe 启动 pid={os.getpid()} =====")
    except Exception:
        pass

    def handle_exception(exc_type, exc, tb):
        _log("未捕获异常：\n" + "".join(traceback.format_exception(exc_type, exc, tb)))

    sys.excepthook = handle_exception
    try:
        threading.excepthook = lambda args: handle_exception(
            args.exc_type, args.exc_value, args.exc_traceback)
    except Exception:
        pass

def acquire_instance_lock():
    """命名互斥量防止重复双击启动多个托盘/WebView2 实例。"""
    try:
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        mutex = kernel32.CreateMutexW(None, True, "Local\\RemindMe_SingleInstance")
        if ctypes.get_last_error() == 183:  # ERROR_ALREADY_EXISTS
            user32 = ctypes.windll.user32
            text = L("RemindMe 已在运行，请查看屏幕右下角的系统托盘图标。")
            try:
                user32.MessageBoxTimeoutW.argtypes = [
                    ctypes.c_void_p, ctypes.c_wchar_p, ctypes.c_wchar_p,
                    ctypes.c_uint, ctypes.c_ushort, ctypes.c_uint]
                user32.MessageBoxTimeoutW(0, text, "RemindMe", 0x40, 0, 3000)
            except Exception:
                user32.MessageBoxW(0, text, "RemindMe", 0x40)
            return None
        return mutex
    except Exception:
        return True  # 非 Windows 或 API 不可用时降级为不拦截

def screen_size():
    """返回主显示器逻辑宽高（与 pywebview 窗口坐标同一单位：DPI 未感知的逻辑像素）。
    切勿在此调用 SetProcessDPIAware，否则 GetSystemMetrics 返回物理像素（如 3840），
    与窗口逻辑坐标单位不一致，会把提醒窗定位到屏幕外。"""
    try:
        u = ctypes.windll.user32
        return u.GetSystemMetrics(0), u.GetSystemMetrics(1)
    except Exception:
        return 1707, 960

def work_area():
    """返回主显示器工作区 (x, y, w, h)，已去掉任务栏。
    单位与 screen_size() 一致：DPI 未感知的逻辑像素，可直接喂给 create_window。"""
    try:
        u = ctypes.windll.user32
        r = ctypes.wintypes.RECT()
        if u.SystemParametersInfoW(0x0030, 0, ctypes.byref(r), 0):  # SPI_GETWORKAREA
            return (r.left, r.top, r.right - r.left, r.bottom - r.top)
    except Exception:
        pass
    w, h = screen_size()
    return (0, 0, w, h)

def system_prefers_dark():
    """Windows 当前是否为深色模式（AppsUseLightTheme=0）。读不到就按浅色处理。"""
    try:
        import winreg
        key = winreg.OpenKey(
            winreg.HKEY_CURRENT_USER,
            r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize")
        value, _ = winreg.QueryValueEx(key, "AppsUseLightTheme")
        winreg.CloseKey(key)
        return int(value) == 0
    except Exception:
        return False

def resolved_theme():
    """把设置里的 system/light/dark 解析成实际生效的 light/dark。"""
    pref = load_settings().get("theme", "system")
    if pref in ("light", "dark"):
        return pref
    return "dark" if system_prefers_dark() else "light"

def resolved_backdrop():
    """设置里的背景风格：雾面 acrylic / 素面 solid（提醒浮窗据此同步外观）。"""
    return "acrylic" if load_settings().get("backdrop") == "acrylic" else "solid"

def res_path(rel):
    if getattr(sys, "frozen", False):
        root = getattr(sys, "_MEIPASS", os.path.dirname(sys.executable))
    else:
        root = os.path.dirname(os.path.abspath(__file__))
    return os.path.join(root, rel)

def load_settings():
    with _SETTINGS_LOCK:
        try:
            with open(SETTINGS_PATH, "r", encoding="utf-8") as f:
                data = json.load(f)
            return data if isinstance(data, dict) else {}
        except FileNotFoundError:
            return {}
        except Exception as e:
            # 文件损坏时留一份副本再回落空设置：否则下一次任意写设置都会以 {}
            # 为基底落盘，把损坏放大成「全部设置被抹掉」且无从找回
            try:
                bad = SETTINGS_PATH + ".corrupt"
                if os.path.exists(SETTINGS_PATH) and not os.path.exists(bad):
                    shutil.copyfile(SETTINGS_PATH, bad)
                _log("settings.json 读取失败（已留存 .corrupt 副本）：%s" % e)
            except Exception:
                pass
            return {}

def save_settings(s):
    """原子写盘：先写同目录临时文件，再 os.replace 覆盖，避免写坏或读到半截。"""
    if not isinstance(s, dict):
        s = {}
    tmp = SETTINGS_PATH + ".tmp"
    with _SETTINGS_LOCK:
        try:
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(s, f, ensure_ascii=False, indent=2)
                f.flush()
                try:
                    os.fsync(f.fileno())
                except OSError:
                    pass
            os.replace(tmp, SETTINGS_PATH)
        except Exception as e:
            # 写盘失败（磁盘满/权限/文件被占用）必须留下日志，否则界面报成功
            # 而设置实际没持久化，重启后「设置丢回旧值」无从排查
            _log("写 settings.json 失败：%s" % e)
            try:
                if os.path.exists(tmp):
                    os.remove(tmp)
            except Exception:
                pass

def update_settings(mutator):
    """在同一把锁里完成一次 load → 修改 → save，避免并发写互相覆盖。"""
    with _SETTINGS_LOCK:
        s = load_settings()
        result = mutator(s)
        save_settings(s)
        return result


# ---------------- 多语言（后端可见文案） ----------------
# 前端文案由 web/i18n.js 在 DOM 层统一翻译；这里只处理不经过页面的文案：
# 系统通知、托盘摘要、文件对话框、以及作为 API 返回值弹到界面上的提示。
_BACKEND_EN = {
    "RemindMe 已在运行，请查看屏幕右下角的系统托盘图标。":
        "RemindMe is already running. Look for the tray icon near the clock.",
    "新建待办": "New to-do", "显示 / 隐藏窗口": "Show / hide window",
    "快捷键不能为空": "Hotkey cannot be empty",
    "只能包含一个主键（字母、数字或 F1~F24 等）": "Only one main key is allowed (letter, digit, F1–F24, etc.)",
    "还差一个主键（字母、数字或 F1~F24 等）": "A main key is still required (letter, digit, F1–F24, etc.)",
    "至少需要一个 Ctrl / Shift / Alt / Win 修饰键": "Include at least one Ctrl / Shift / Alt / Win modifier",
    "不支持的按键：": "Unsupported key: ",
    "未知的快捷键项": "Unknown hotkey action",
    "与「": "Conflicts with \"", "」的快捷键重复": "\" hotkey",
    "该组合可能被其他程序占用": "This combination may be used by another app",
    "该组合已被其他程序占用，或系统不允许": "This combination is in use or not allowed by the system",
    "以下快捷键未能注册：": "Could not register: ",
    "全局热键线程未运行": "Global hotkey thread is not running",
    "无法重新注册快捷键": "Could not re-register hotkeys",
    "数据库文件 (*.db)": "Database files (*.db)",
    "所有文件 (*.*)": "All files (*.*)",
    "Excel 文件 (*.xlsx)": "Excel files (*.xlsx)",
    "CSV 文件 (*.csv)": "CSV files (*.csv)",
    "TXT 文件 (*.txt)": "Text files (*.txt)",
    "Markdown 文件 (*.md)": "Markdown files (*.md)",
    "JSON 文件 (*.json)": "JSON files (*.json)",
    "PDF 文件 (*.pdf)": "PDF files (*.pdf)",
    "标题": "Title", "备注": "Notes", "完成情况": "Completion note",
    "开始时间": "Start time", "结束时间": "End time",
    "完成时间": "Completed at", "创建时间": "Created at",
    "归档": "Archive", "全部": "All", "本周": "This week", "本月": "This month",
    "当前版本未内置 PDF 导出组件，请改用 Excel 或 TXT 导出":
        "PDF export is not bundled in this build. Use Excel or TXT instead.",
    "已取消": "Cancelled",
    "已备份到 ": "Backed up to ",
    "备份目录还不存在，先开启自动备份或选择目录": "Backup folder does not exist yet. Enable auto backup or choose a folder.",
    "打开目录失败：": "Could not open folder: ",
    "所选文件不是有效的 RemindMe 数据库": "Selected file is not a valid RemindMe database",
    "备份已恢复，界面将重新加载": "Backup restored. The interface will reload.",
    "已导出 ": "Exported ", " 的 ": " of ", " 条记录（": " items (",
    "当前筛选范围内没有归档记录": "No archived items in the current filter",
    "没有选中的归档记录": "No archived items selected",
    "待办提醒": "To-do reminder",
    "有 ": "You have ", " 条提醒需要处理": " reminders to handle",
    "开始时间格式无效，应为 年-月-日 时:分": "Invalid start time. Expected YYYY-MM-DD HH:MM",
    "结束时间格式无效，应为 年-月-日 时:分": "Invalid end time. Expected YYYY-MM-DD HH:MM",
    "结束时间不能早于开始时间": "End time cannot be earlier than start time",
    "完成失败：": "Could not complete: ",
}


def current_lang():
    """界面语言：settings.json 的 language，缺省中文。"""
    return "en" if load_settings().get("language") == "en" else "zh"

def L(text):
    """把后端用户可见文案翻成当前界面语言。"""
    if current_lang() == "en":
        return _BACKEND_EN.get(text, text)
    return text


def export_headers(count=7):
    """导出文件的表头，跟随界面语言。"""
    heads = [L(x) for x in ("标题", "备注", "完成情况", "开始时间", "结束时间", "完成时间", "创建时间")]
    return heads[:count]


def export_done_msg(label, n, fmt):
    """导出完成提示：整句按语言生成，避免拼接括号half-width/full-width 不一致。"""
    if current_lang() == "en":
        return "Exported %s: %d items (%s)" % (label, n, fmt.upper())
    return "已导出 %s 的 %d 条记录（%s）" % (label, n, fmt.upper())


def reminder_summary_msg(n):
    if current_lang() == "en":
        return "You have %d reminders to handle" % n
    return "有 %d 条提醒需要处理" % n


def update_msg(kind):
    """更新流程里由 API 返回给界面的一句话提示。"""
    en = {
        "dev_only": "Updates are available only in the installed .exe build",
        "connect": "Could not reach the update server. Check your network and try again.",
        "rate_limited": "Too many update checks. GitHub limits requests per hour; please try again in a few minutes.",
        "not_found": "The update repository or release was not found",
        "bad_release": "The release data is incomplete",
        "no_asset": "No RemindMe.exe was found in the latest release",
        "no_update": "Already up to date",
        "download": "Could not download the update: ",
        "updater": "Could not start the updater. Please try again.",
        "incomplete": "The downloaded file is incomplete",
        "corrupt": "The downloaded file is not a valid executable",
        "checksum": "The downloaded file failed checksum verification",
        "started": "Update is ready. The app will restart to finish installing.",
        "no_backup": "No previous version is available to roll back to",
        "rollback_started": "Rollback started. The app will restart shortly.",
        "quitting": "Update started",
        "success": "Update installed successfully",
        "rolled_back": "Update failed. Restored the previous version.",
        "rollback_ok": "Rolled back to the previous version",
        "failed": "Update failed: ",
        "rollback_failed": "Rollback failed: ",
    }
    if current_lang() == "en":
        return en[kind]
    zh = {
        "dev_only": "只有打包后的 exe 才能自动更新",
        "connect": "连不上更新服务器，请检查网络后重试",
        "rate_limited": "更新服务繁忙（请求太频繁），请稍后再试",
        "not_found": "更新源不存在或已被移除",
        "bad_release": "更新信息不完整",
        "no_asset": "最新版本里没有找到 RemindMe.exe",
        "no_update": "已经是最新版本",
        "download": "下载更新失败：",
        "updater": "更新器启动失败，请重试",
        "incomplete": "下载的文件不完整",
        "corrupt": "下载的文件不是有效的程序",
        "checksum": "下载的文件校验失败",
        "started": "更新已准备好，应用将重启并完成安装",
        "no_backup": "没有可回退的旧版本",
        "rollback_started": "回退已开始，应用即将重启",
        "quitting": "更新已开始",
        "success": "已更新到新版本",
        "rolled_back": "更新失败，已自动回退到旧版本",
        "rollback_ok": "已回退到旧版本",
        "failed": "更新失败：",
        "rollback_failed": "回退失败：",
    }
    return zh[kind]


def update_available_notice(ver, cur):
    """后台自动检查发现新版本时的系统通知文案（跟随界面语言）。"""
    if current_lang() == "en":
        return ("Update available",
                "RemindMe v%s is available (current v%s). Open Settings to update." % (ver, cur))
    return ("发现新版本", "RemindMe v%s 已发布（当前 v%s），打开设置页即可更新" % (ver, cur))


# ---------------- 手动更新 ----------------
# 流程：检查 GitHub Releases → 下载 exe → 校验 → 启动独立 PowerShell 更新器。
# 更新器等本程序退出后替换文件、重新启动；新进程活不下来就自动把备份换回去。
_UPDATE_PROGRESS = {"percent": -1, "downloaded": 0, "total": 0}
# GitHub 匿名 API 每小时仅 60 次/出口 IP，短时间反复点「检查更新」很容易触发
# 403 rate limit，再被界面笼统报成「网络失败」。缓存一小段时间，避免自伤额度。
_UPDATE_CHECK_CACHE = {"ts": 0.0, "data": None}
_UPDATE_CHECK_TTL = 180  # 秒：3 分钟内重复检查直接复用上次结果
# 版本检测状态（界面/托盘通知/后台自动检查共享）。status: idle / checking / done / error
_UPDATE_STATE_LOCK = threading.RLock()
_UPDATE_STATE = {"status": "idle", "result": None, "error": "", "at": 0.0}
_UPDATE_CHECK_LOCK = threading.Lock()
_UPDATE_NOTIFIED = set()   # 本次运行已提醒过的版本，避免反复打扰


def _update_state_snapshot():
    with _UPDATE_STATE_LOCK:
        return {"status": _UPDATE_STATE["status"],
                "result": dict(_UPDATE_STATE["result"]) if isinstance(_UPDATE_STATE["result"], dict) else None,
                "error": _UPDATE_STATE["error"], "at": _UPDATE_STATE["at"]}


def _set_update_state(status, result=None, error=""):
    with _UPDATE_STATE_LOCK:
        _UPDATE_STATE.update(status=status, result=result, error=error, at=time.time())


def _ver_tuple(text):
    # 支持第 4 段版本号（与 version.py 的 version_tuple 同口径）：
    # 只取前 3 段时 1.2.3.4 的递增永远检测不到
    m = re.search(r"(\d+)\.(\d+)(?:\.(\d+))?(?:\.(\d+))?", str(text or ""))
    if not m:
        return None
    groups = list(m.groups())
    while groups and groups[-1] is None:
        groups.pop()
    return tuple(int(x or 0) for x in groups)


def _ver_newer(a, b):
    ta, tb = _ver_tuple(a), _ver_tuple(b)
    if not ta or not tb:
        return False
    # 段数不同时补零对齐：(1,2,3,0) 与 (1,2,3) 是同一版本，不能按元组长度判新旧
    n = max(len(ta), len(tb))
    return ta + (0,) * (n - len(ta)) > tb + (0,) * (n - len(tb))


def _update_exe_path():
    """当前程序文件路径。开发环境默认不可用（可用 REMINDME_EXE_PATH 覆盖做测试）。"""
    override = os.environ.get("REMINDME_EXE_PATH")
    if override:
        return os.path.abspath(override)
    return os.path.abspath(sys.executable) if getattr(sys, "frozen", False) else ""


def _exe_backups(exe):
    """旧版备份列表（新的在前）。

    新版更新时旧 exe 会改名为带版本号的副本（如 RemindMe_v0.1.6.exe），
    同时兼容早期遗留的 RemindMe.exe.bak_* 命名。
    """
    if not exe:
        return []
    folder = os.path.dirname(exe)
    base = os.path.basename(exe)
    stem, ext = os.path.splitext(base)
    # glob.escape：目录或 exe 名含 [ ] 等字符时不被当作字符类，否则匹配不到
    found = set(glob.glob(os.path.join(glob.escape(folder), glob.escape(base + ".bak_") + "*")))
    # 与 _versioned_backup_path 的清洗规则同口径：版本号允许字母/连字符（如 0.2.0-beta），
    # 只认纯数字会让带后缀版本的备份永远找不到、无法回退
    name_re = re.compile(r"^%s_v[0-9A-Za-z._-]+%s$" % (re.escape(stem), re.escape(ext)), re.IGNORECASE)
    try:
        for name in os.listdir(folder):
            if name_re.match(name):
                found.add(os.path.join(folder, name))
    except OSError:
        pass
    return sorted((p for p in found if os.path.isfile(p)),
                  key=os.path.getmtime, reverse=True)


def _versioned_backup_path(exe, version):
    """旧版 exe 的版本化备份路径，例如 RemindMe_v0.1.6.exe。"""
    folder = os.path.dirname(exe)
    stem, ext = os.path.splitext(os.path.basename(exe))
    v = str(version or "").strip()
    if v[:1].lower() == "v":
        v = v[1:]
    v = re.sub(r"[^0-9A-Za-z._-]", "", v) or "old"
    return os.path.join(folder, "%s_v%s%s" % (stem, v, ext))


def update_info():
    exe = _update_exe_path()
    backups = _exe_backups(exe)
    snap = _update_state_snapshot()
    # 进程刚启动还没自动检查时，先用磁盘上上次成功的检查结果填充界面（不显示「暂时无法在线检查」）
    if snap["status"] == "idle":
        c = _load_update_cache()
        if c and str(c.get("result", {}).get("current", "")) == str(APP_VERSION):
            r = dict(c["result"])
            r["checked_at"] = c.get("at", 0)
            snap = {"status": "done", "result": r, "error": "", "at": c.get("at", 0)}
    try:
        settings = load_settings()
    except Exception:
        settings = {}
    return {"ok": bool(exe), "current": APP_VERSION, "exe": exe,
            "has_backup": bool(backups), "backup": backups[0] if backups else "",
            "auto_check": bool(settings.get("auto_check_update", True)),
            "dismissed": str(settings.get("update_dismissed_version") or ""),
            "state": snap}


def _release_json():
    req = urllib.request.Request(UPDATE_API, headers={
        "User-Agent": UPDATE_UA, "Accept": "application/vnd.github+json"})
    with urllib.request.urlopen(req, timeout=20) as resp:
        return json.loads(resp.read().decode("utf-8", "replace"))


def _manifest_json(url=None):
    req = urllib.request.Request(url or UPDATE_MANIFEST_URL, headers={
        "User-Agent": UPDATE_UA, "Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=15) as resp:
        return json.loads(resp.read().decode("utf-8", "replace"))


def _manifest_urls():
    if os.environ.get("REMINDME_UPDATE_MANIFEST_URL"):
        return [UPDATE_MANIFEST_URL]
    urls = [UPDATE_MANIFEST_URL]
    for u in UPDATE_MANIFEST_MIRRORS:
        if u not in urls:
            urls.append(u)
    return urls


def _build_update_result(info, tag, ver, url, asset_url, size, sha256, notes):
    latest = ".".join(str(v) for v in ver)
    return {
        "ok": True,
        "current": APP_VERSION,
        "latest": latest,
        "available": _ver_newer(latest, APP_VERSION),
        "tag": tag,
        "url": url,
        "asset_url": asset_url,
        "size": size,
        "sha256": sha256,
        "notes": notes,
        "release_url": "https://github.com/%s/releases/tag/%s" % (UPDATE_REPO, tag),
        "has_backup": info["has_backup"],
        # 清单 / 缓存 / GitHub API 三条来源的结构保持一致，前端读 backup 不会时有时无
        "backup": info["backup"],
    }


def _check_update_manifest(info):
    """读静态清单（jsDelivr 主源 + 备用镜像）；全部失败时返回 None 交给 GitHub API 兜底。"""
    last_err = None
    for manifest_url in _manifest_urls():
        try:
            data = _manifest_json(manifest_url)
            if not isinstance(data, dict):
                raise ValueError("bad manifest")
            tag = str(data.get("tag") or "").strip()
            ver = _ver_tuple(data.get("version") or tag)
            if not ver:
                raise ValueError("bad version")
            if not tag:
                tag = "v" + ".".join(str(v) for v in ver)
            url = str(data.get("url") or "").strip()
            if not url:
                url = "https://github.com/%s/releases/download/%s/%s" % (UPDATE_REPO, tag, UPDATE_ASSET)
            size = int(data.get("size") or 0)
            sha = str(data.get("sha256") or "").strip().lower()
            notes = str(data.get("notes") or "").strip()[:600]
            return _build_update_result(
                info, tag, ver, url, str(data.get("asset_url") or "").strip(),
                size, sha, notes)
        except Exception as e:
            last_err = e
            _log("清单检查更新失败（%s）：%s" % (manifest_url, e))
    if last_err is not None:
        _log("所有更新清单源均失败，回退 GitHub API")
    return None


def _load_update_cache():
    """读取上次成功的检查结果；结构异常一律当作无缓存。"""
    try:
        with open(UPDATE_CACHE, "r", encoding="utf-8") as f:
            data = json.load(f)
        if isinstance(data, dict) and data.get("result", {}).get("ok"):
            return data
    except Exception:
        pass
    return None


def _save_update_cache(result):
    """持久化成功结果，重启后仍可在限流时兜底。只保留必要字段。"""
    try:
        keep = {k: result.get(k) for k in (
            "ok", "current", "latest", "available", "tag", "url", "asset_url",
            "release_url", "size", "sha256", "notes")}
        # 与 settings 相同的原子写：写一半崩溃不能毁掉限流时的兜底缓存
        tmp = UPDATE_CACHE + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump({"at": time.time(), "result": keep}, f, ensure_ascii=False)
        os.replace(tmp, UPDATE_CACHE)
    except Exception as e:
        _log("写更新缓存失败：%s" % e)


def _cached_result(info):
    """限流/断网时用磁盘缓存兜底，附 cached 标记让界面说明结果来源。"""
    c = _load_update_cache()
    if not c:
        return None
    r = dict(c["result"])
    # 缓存是上次版本下查的，程序已升级就别再拿旧结果误导用户
    if str(r.get("current", "")) != str(info["current"]):
        return None
    r.update(ok=True, cached=True, checked_at=c.get("at", 0),
             has_backup=info["has_backup"], backup=info["backup"])
    return r


def _check_update_impl():
    """查询最新 Release；返回结构固定，界面据此决定是否显示「下载并重启」。"""
    info = update_info()
    if not info["ok"]:
        return {"ok": False, "error": update_msg("dev_only")}
    # 短时间内重复检查直接复用结果，避免把 GitHub 匿名额度耗到触发 403 限流
    now = time.time()
    cached = _UPDATE_CHECK_CACHE["data"]
    if cached and now - _UPDATE_CHECK_CACHE["ts"] < _UPDATE_CHECK_TTL:
        return dict(cached, has_backup=info["has_backup"], backup=info["backup"])
    # 优先读 jsDelivr 静态清单（不消耗 GitHub API 配额，避开 403 限流）；
    # 清单不可用时再回退到 GitHub Releases API。
    result = _check_update_manifest(info)
    if result is not None:
        _UPDATE_CHECK_CACHE.update(ts=time.time(), data=result)
        _save_update_cache(result)
        return dict(result, has_backup=info["has_backup"], backup=info["backup"])
    try:
        data = _release_json()
    except urllib.error.HTTPError as e:
        # 按 HTTP 状态码区分，别把「请求太频繁/仓库不存在」误报成「网络故障」
        code = getattr(e, "code", 0)
        _log("检查更新失败：HTTP %s" % code)
        cached = _cached_result(info)
        if cached:
            return cached
        if code in (403, 429):
            return {"ok": False, "error": update_msg("rate_limited")}
        if code == 404:
            return {"ok": False, "error": update_msg("not_found")}
        return {"ok": False, "error": update_msg("connect") + " (HTTP %s)" % code}
    except Exception as e:
        _log("检查更新失败：%s" % e)
        cached = _cached_result(info)
        if cached:
            return cached
        return {"ok": False, "error": update_msg("connect")}
    if not isinstance(data, dict) or not data.get("tag_name"):
        cached = _cached_result(info)
        if cached:
            return cached
        return {"ok": False, "error": update_msg("bad_release")}
    tag = str(data["tag_name"])
    ver = _ver_tuple(tag)
    if not ver:
        cached = _cached_result(info)
        if cached:
            return cached
        return {"ok": False, "error": update_msg("bad_release")}
    assets = data.get("assets") or []
    asset = next((a for a in assets
                  if str(a.get("name", "")).lower() == UPDATE_ASSET.lower()), None)
    if asset is None:
        asset = next((a for a in assets
                      if str(a.get("name", "")).lower().startswith("remindme")
                      and str(a.get("name", "")).lower().endswith(".exe")), None)
    if asset is None or not asset.get("browser_download_url"):
        cached = _cached_result(info)
        if cached:
            return cached
        return {"ok": False, "error": update_msg("no_asset")}
    digest = str(asset.get("digest") or "")
    sha = digest.split(":", 1)[1] if digest.lower().startswith("sha256:") else ""
    result = _build_update_result(
        info, tag, ver, asset["browser_download_url"], asset.get("url") or "",
        int(asset.get("size") or 0), sha, str(data.get("body") or "").strip()[:600])
    _UPDATE_CHECK_CACHE.update(ts=time.time(), data=result)
    _save_update_cache(result)
    return result


def check_update():
    """带状态记录的检查入口：同时供手动点击、后台自动检查和测试调用。"""
    with _UPDATE_CHECK_LOCK:
        _set_update_state("checking")
        try:
            r = _check_update_impl()
        except Exception as e:
            _log("检查更新异常：%s" % e)
            r = {"ok": False, "error": update_msg("connect")}
        if r.get("ok"):
            _set_update_state("done", result=r)
        else:
            _set_update_state("error", result=None, error=r.get("error") or update_msg("connect"))
        return r


def dismiss_update(version):
    """忽略某个版本的更新提醒（自动检查不再通知；手动检查仍可更新）。"""
    ver = str(version or "").strip()
    if ver:
        update_settings(lambda s: s.__setitem__("update_dismissed_version", ver))
    return True


def restore_update_notice():
    """恢复被忽略版本的更新提醒。"""
    update_settings(lambda s: s.pop("update_dismissed_version", None))
    return True


def consume_whats_new():
    """升级到新版本后首次启动：取出更新器安装前记下的更新内容，展示一次后清掉。"""
    s = load_settings()
    pending = s.get("pending_whats_new")
    if not isinstance(pending, dict):
        return {"ok": False}
    ver = str(pending.get("version") or "")
    notes = str(pending.get("notes") or "")
    if not ver or ver != str(APP_VERSION):
        update_settings(lambda x: x.pop("pending_whats_new", None))
        return {"ok": False}
    update_settings(lambda x: x.pop("pending_whats_new", None))
    return {"ok": True, "version": ver, "notes": notes, "current": APP_VERSION}


def _download_update(info):
    """下载到数据目录，校验大小 / PE 头 / GitHub 提供的 sha256。"""
    os.makedirs(UPDATE_DIR, exist_ok=True)
    target = os.path.join(UPDATE_DIR, "RemindMe-%s.exe" % info["latest"])
    part = target + ".part"
    urls = [info["url"]]
    for extra in (info.get("asset_url"),
                  ("https://github.com/%s/releases/download/%s/%s" % (
                      UPDATE_REPO, info["tag"], UPDATE_ASSET)) if info.get("tag") else ""):
        if extra and extra not in urls:
            urls.append(extra)
    last = None
    for url in urls:
        _UPDATE_PROGRESS.update(percent=0, downloaded=0, total=info.get("size") or 0)
        try:
            req = urllib.request.Request(url, headers={
                "User-Agent": UPDATE_UA, "Accept": "application/octet-stream"})
            with urllib.request.urlopen(req, timeout=90) as resp, open(part, "wb") as f:
                sha = hashlib.sha256()
                total = int(resp.headers.get("Content-Length") or info.get("size") or 0)
                _UPDATE_PROGRESS["total"] = total
                done = 0
                while True:
                    chunk = resp.read(256 * 1024)
                    if not chunk:
                        break
                    f.write(chunk)
                    sha.update(chunk)
                    done += len(chunk)
                    _UPDATE_PROGRESS.update(
                        downloaded=done,
                        percent=int(done * 100 / total) if total else -1)
            if info.get("size") and os.path.getsize(part) != int(info["size"]):
                raise ValueError("incomplete")
            # 响应带 Content-Length 时核对实际读取字节数：chunked 截断不会抛
            # IncompleteRead，只靠 MZ 头会把半截 exe 当成功
            if total and done != total:
                raise ValueError("incomplete")
            # 清单 size / sha256 / Content-Length 至少要有一个可校验来源，
            # 三者全缺时无法确认文件完整，拒绝安装
            if not (info.get("size") or info.get("sha256") or total):
                raise ValueError("incomplete")
            with open(part, "rb") as f:
                if f.read(2) != b"MZ":
                    raise ValueError("corrupt")
            if info.get("sha256") and sha.hexdigest().lower() != info["sha256"].lower():
                raise ValueError("checksum")
            os.replace(part, target)
            _UPDATE_PROGRESS["percent"] = 100
            return target
        except Exception as e:
            last = e
            _log("下载更新失败（%s）：%s" % (url, e))
            try:
                if os.path.exists(part):
                    os.remove(part)
            except Exception:
                pass
    raise last if last else ValueError("download")


def _write_update_status(kind, state, message="", version="", backup=""):
    data = {"kind": kind, "state": state, "message": message,
            "version": version, "backup": backup,
            "at": datetime.now().strftime("%Y-%m-%dT%H:%M:%S")}
    try:
        with open(UPDATE_STATUS, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False)
    except Exception as e:
        _log("写更新状态失败：%s" % e)


def _ps_quote(value):
    return "'" + str(value).replace("'", "''") + "'"


def _make_update_script(mode, exe, new_file, backup, version):
    """生成全 ASCII 的 PowerShell 脚本（UTF-16LE + BOM，兼容中文路径和 PS 5.1）。"""
    template = r"""
$ErrorActionPreference = 'Stop'
$exe = __EXE__
$newFile = __NEW__
$backup = __BACKUP__
$statusFile = __STATUS__
$mode = '__MODE__'
$version = __VERSION__

function Write-Status([string]$state, [string]$message) {
  $obj = [ordered]@{
    kind = $mode
    state = $state
    message = $message
    version = $version
    backup = $backup
    at = (Get-Date).ToString('s')
  }
  $json = $obj | ConvertTo-Json -Compress
  [System.IO.File]::WriteAllText($statusFile, $json, (New-Object System.Text.UTF8Encoding($false)))
}
function Get-Targets {
  $name = [System.IO.Path]::GetFileName($exe).Replace("'", "''")
  $all = @(Get-CimInstance Win32_Process -Filter "Name = '$name'" -ErrorAction SilentlyContinue)
  $full = [System.IO.Path]::GetFullPath($exe).TrimEnd('\')
  return @($all | Where-Object {
    (-not $_.ExecutablePath) -or
    ([System.IO.Path]::GetFullPath($_.ExecutablePath).TrimEnd('\') -eq $full)
  })
}
function Stop-Targets {
  foreach ($p in (Get-Targets)) {
    try { Stop-Process -Id $p.ProcessId -Force -ErrorAction Stop } catch {}
  }
}
function Wait-Exit {
  for ($i = 0; $i -lt 120; $i++) {
    if (@(Get-Targets).Count -eq 0) { return $true }
    Start-Sleep -Milliseconds 500
  }
  return $false
}
try {
  Write-Status 'running' ''
  if (-not (Wait-Exit)) { Stop-Targets; Start-Sleep -Seconds 2 }
  if ($mode -eq 'install') {
    if (-not (Test-Path -LiteralPath $newFile)) { throw 'Downloaded update file not found' }
    if (Test-Path -LiteralPath $exe) { Move-Item -LiteralPath $exe -Destination $backup -Force }
    Copy-Item -LiteralPath $newFile -Destination $exe -Force
    try { Unblock-File -LiteralPath $exe -ErrorAction Stop } catch {}
  } else {
    if (-not (Test-Path -LiteralPath $backup)) { throw 'Backup file not found' }
    if (Test-Path -LiteralPath $exe) { Move-Item -LiteralPath $exe -Destination ($exe + '.failed') -Force }
    Copy-Item -LiteralPath $backup -Destination $exe -Force
  }
  Start-Process -FilePath $exe -WorkingDirectory (Split-Path -Parent $exe)
  Start-Sleep -Seconds 12
  if (@(Get-Targets).Count -eq 0) { throw 'Restarted app did not stay running' }
  if ($mode -eq 'install') {
    Remove-Item -LiteralPath $newFile -Force -ErrorAction SilentlyContinue
  }
  Write-Status 'success' ''
} catch {
  $msg = $_.Exception.Message
  if ($mode -eq 'install') {
    try {
      Stop-Targets
      Start-Sleep -Milliseconds 800
      if (Test-Path -LiteralPath $backup) {
        if (Test-Path -LiteralPath $exe) { Move-Item -LiteralPath $exe -Destination ($exe + '.failed') -Force }
        Copy-Item -LiteralPath $backup -Destination $exe -Force
        Start-Process -FilePath $exe -WorkingDirectory (Split-Path -Parent $exe)
        Write-Status 'failed' ('Rolled back. ' + $msg)
      } else {
        Write-Status 'failed' $msg
      }
    } catch {
      Write-Status 'failed' ($msg + ' | rollback error: ' + $_.Exception.Message)
    }
  } else {
    try {
      Stop-Targets
      Start-Sleep -Milliseconds 800
      if (-not (Test-Path -LiteralPath $exe)) {
        if (Test-Path -LiteralPath ($exe + '.failed')) {
          Move-Item -LiteralPath ($exe + '.failed') -Destination $exe -Force
        } elseif (Test-Path -LiteralPath $backup) {
          Copy-Item -LiteralPath $backup -Destination $exe -Force
        }
      }
      if (Test-Path -LiteralPath $exe) {
        Start-Process -FilePath $exe -WorkingDirectory (Split-Path -Parent $exe)
      }
      Write-Status 'failed' $msg
    } catch {
      Write-Status 'failed' ($msg + ' | recovery error: ' + $_.Exception.Message)
    }
  }
}
"""
    script = (template.replace("__EXE__", _ps_quote(exe))
                      .replace("__NEW__", _ps_quote(new_file))
                      .replace("__BACKUP__", _ps_quote(backup))
                      .replace("__STATUS__", _ps_quote(UPDATE_STATUS))
                      .replace("__MODE__", mode)
                      .replace("__VERSION__", _ps_quote(version)))
    os.makedirs(UPDATE_DIR, exist_ok=True)
    path = os.path.join(UPDATE_DIR, "updater_%s.ps1" % mode)
    with open(path, "w", encoding="utf-16") as f:
        f.write(script)
    return path


def _ps_exe_path():
    """Windows 自带 PowerShell 的绝对路径（不依赖 PATH 查找）。"""
    root = os.environ.get("SystemRoot") or os.environ.get("WINDIR") or r"C:\Windows"
    cand = os.path.join(root, "System32", "WindowsPowerShell", "v1.0", "powershell.exe")
    return cand if os.path.isfile(cand) else "powershell.exe"


def _start_updater(script):
    _log("启动更新器：%s" % script)
    return _start_updater_impl(script)


def _start_updater_impl(script):
    # 不能用 DETACHED_PROCESS：在没有控制台的 detached 进程里，powershell.exe
    # 会直接以退出码 0 结束，脚本一行也不执行（更新停在 pending、程序也不重启）。
    # 用 CREATE_NO_WINDOW 不弹控制台窗口，脚本在后台正常执行。
    try:
        os.makedirs(UPDATE_DIR, exist_ok=True)
    except Exception:
        pass
    log_path = os.path.join(UPDATE_DIR, "updater.log")
    ps = _ps_exe_path()
    log_f = open(log_path, "wb")
    try:
        p = subprocess.Popen(
            [ps, "-NoProfile", "-NonInteractive", "-ExecutionPolicy",
             "Bypass", "-WindowStyle", "Hidden", "-File", script],
            stdin=subprocess.DEVNULL, stdout=log_f, stderr=log_f,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000),
            close_fds=True)
    finally:
        log_f.close()
    _log("更新器进程已启动：pid=%s exe=%s" % (p.pid, ps))
    return p


def _peek_update_status():
    """读取更新状态文件但不消费它（用于确认更新器是否已经真正跑起来）。"""
    try:
        with open(UPDATE_STATUS, "r", encoding="utf-8-sig") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def _wait_updater_running(proc, timeout=8.0):
    """等更新器写下 running 状态；没起来就返回 False，避免客户端误以为在更新。"""
    if proc is None:
        return False
    deadline = time.time() + timeout
    while time.time() < deadline:
        if _peek_update_status().get("state") == "running":
            return True
        code = proc.poll()
        if code is not None:
            _log("更新器提前退出：code=%s" % code)
            return False
        time.sleep(0.1)
    return False


def install_update():
    """手动更新入口：检查 → 下载 → 启动替换程序，成功与否写回状态文件。"""
    r = check_update()
    if not r.get("ok"):
        return r
    if not r.get("available"):
        return {"ok": False, "error": update_msg("no_update")}
    exe = _update_exe_path()
    try:
        new_file = _download_update(r)
    except Exception as e:
        _log("下载更新异常：%s" % e)
        key = str(e) if str(e) in ("incomplete", "corrupt", "checksum") else "download"
        return {"ok": False, "error": update_msg(key)}
    # 旧版保留为带版本号的文件（如 RemindMe_v0.1.6.exe），新版仍叫 RemindMe.exe
    backup = _versioned_backup_path(exe, APP_VERSION)
    # 备份最多留 5 份（含即将生成的这一份），避免 exe 旁边无限堆积
    others = [p for p in _exe_backups(exe)
              if os.path.abspath(p) != os.path.abspath(backup)]
    for old in others[4:]:
        try:
            os.remove(old)
        except Exception:
            pass
    script = _make_update_script("install", exe, new_file, backup, r["latest"])
    _write_update_status("install", "pending", "", r["latest"], backup)
    try:
        proc = _start_updater(script)
    except Exception as e:
        _log("启动更新器失败：%s" % e)
        return {"ok": False, "error": update_msg("updater") + str(e)}
    if not _wait_updater_running(proc):
        _log("更新器未能启动：8 秒内没有进入 running 状态")
        return {"ok": False, "error": update_msg("updater")}
    # 新版本起来后弹一次「更新内容」；版本号对不上时自动忽略（例如回退到旧版）
    try:
        update_settings(lambda s: s.__setitem__(
            "pending_whats_new", {"version": str(r["latest"]), "notes": str(r.get("notes") or "")}))
    except Exception as e:
        _log("保存更新内容失败：%s" % e)
    return {"ok": True, "started": True, "version": r["latest"],
            "msg": update_msg("started")}


def rollback_update():
    """回退到最近一份旧版备份（RemindMe_v旧版本.exe）；完成后自动重启。"""
    exe = _update_exe_path()
    if not exe:
        return {"ok": False, "error": update_msg("dev_only")}
    backups = _exe_backups(exe)
    if not backups:
        return {"ok": False, "error": update_msg("no_backup")}
    backup = backups[0]
    script = _make_update_script("rollback", exe, "", backup, "")
    _write_update_status("rollback", "pending", "", "", backup)
    try:
        proc = _start_updater(script)
    except Exception as e:
        _log("启动回退器失败：%s" % e)
        return {"ok": False, "error": update_msg("rollback_failed") + str(e)}
    if not _wait_updater_running(proc):
        _log("回退器未能启动：8 秒内没有进入 running 状态")
        return {"ok": False, "error": update_msg("rollback_failed") + update_msg("updater")}
    return {"ok": True, "started": True, "msg": update_msg("rollback_started")}


def consume_update_status():
    """读取更新结果。

    pending / running 是更新器还没干完的中间态：不能读一次就删掉状态文件，
    否则新进程启动时只看到 running，真正的 success / failed 要等下一次启动才弹。
    中间态原样保留给前端轮询；只有终态（success / failed）或明显过期的残留才删除。
    """
    try:
        with open(UPDATE_STATUS, "r", encoding="utf-8-sig") as f:
            data = json.load(f)
        if not isinstance(data, dict):
            os.remove(UPDATE_STATUS)
            return {"state": ""}
        state = str(data.get("state") or "")
        if state in ("pending", "running"):
            # 更新器异常退出/被杀时文件会一直停在中间态，超过 60 秒视为过期清掉
            try:
                age = time.time() - os.path.getmtime(UPDATE_STATUS)
            except OSError:
                age = 0
            if age > 60:
                os.remove(UPDATE_STATUS)
                return {"state": ""}
            return data
        os.remove(UPDATE_STATUS)
        return data
    except FileNotFoundError:
        return {"state": ""}
    except Exception as e:
        _log("读取更新状态失败：%s" % e)
        return {"state": ""}


# ---------------- 免打扰时段 ----------------
# settings.json:
#   dnd_enabled     是否开启（默认关）
#   dnd_start/end   "HH:MM"，支持跨零点（如 22:00 → 08:00）
# 到期提醒落在时段内时不弹窗、不通知，直接把 fire_at 挪到时段结束时刻；
# 时段一结束，这些提醒就按正常流程弹出（唤醒合并也会把它们收进摘要）。
DND_DEFAULT_START = "22:00"
DND_DEFAULT_END = "08:00"

def _norm_hhmm(value, default):
    m = re.match(r"^(\d{1,2}):(\d{2})$", str(value or "").strip())
    if not m:
        return default
    h, minute = int(m.group(1)), int(m.group(2))
    if h > 23 or minute > 59:
        return default
    return "%02d:%02d" % (h, minute)

def dnd_config(s=None):
    s = s if s is not None else load_settings()
    if not s.get("dnd_enabled"):
        return None
    start = _norm_hhmm(s.get("dnd_start"), DND_DEFAULT_START)
    end = _norm_hhmm(s.get("dnd_end"), DND_DEFAULT_END)
    if start == end:                      # 起止相同视为未配置，避免死循环推迟
        return None
    return (start, end)

def in_dnd(now=None, s=None):
    cfg = dnd_config(s)
    if not cfg:
        return False
    cur = (now or datetime.now()).strftime("%H:%M")
    start, end = cfg
    return (start <= cur < end) if start < end else (cur >= start or cur < end)

def dnd_end_datetime(now=None, s=None):
    """下一次免打扰结束的绝对时间；未开启返回 None。"""
    cfg = dnd_config(s)
    if not cfg:
        return None
    now = now or datetime.now()
    h, m = [int(x) for x in cfg[1].split(":")]
    end = now.replace(hour=h, minute=m, second=0, microsecond=0)
    if end <= now:
        end += timedelta(days=1)
    return end

# ---------------- 提醒提示音 ----------------
# 用内存里合成的短促双音（不依赖任何音频文件），默认开启，可在设置里关掉。
_CHIME_WAV = None

def _chime_wav():
    global _CHIME_WAV
    if _CHIME_WAV is not None:
        return _CHIME_WAV
    try:
        import io, math, struct, wave
        rate = 22050
        buf = io.BytesIO()
        with wave.open(buf, "wb") as w:
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(rate)
            frames = bytearray()
            # 两个短音，带淡入淡出，避免"嗒"的爆音
            for freq, dur in ((784.0, 0.11), (1046.5, 0.18)):
                for i in range(int(rate * dur)):
                    t = i / rate
                    env = min(1.0, i / (rate * 0.012), (rate * dur - i) / (rate * 0.045))
                    v = int(9000 * env * math.sin(2 * math.pi * freq * t))
                    frames += struct.pack("<h", v)
            w.writeframes(bytes(frames))
        _CHIME_WAV = buf.getvalue()
    except Exception as e:
        _log("合成提示音失败: %s" % e)
        _CHIME_WAV = b""
    return _CHIME_WAV

def play_chime():
    if sys.platform != "win32":
        return
    data = _chime_wav()
    if not data:
        return
    # 这台机器上 winsound 的 SND_MEMORY + SND_ASYNC 会报「Cannot play asynchronously
    # from memory」，改用同步内存播放并放到短线程里，既不阻塞提醒流程也不落临时文件。
    def _play():
        try:
            import winsound
            winsound.PlaySound(data, winsound.SND_MEMORY)
        except Exception as e:
            _log("播放提示音失败: %s" % e)
    threading.Thread(target=_play, daemon=True).start()

# ---------------- 自动备份 ----------------
# 频率固定：每小时备份一次（同一小时只留一份），不提供配置。
# 可配置的是**备份保留时长**，存 settings.json 的 backup_keep_days（单位：天）：
# 超过这个时长的自动备份文件会被删除。最少 7 天，最多 6 个月（按 30 天/月折算 180 天），默认 1 个月。
BACKUP_KEEP_MIN = 7
BACKUP_KEEP_MAX = 180
BACKUP_KEEP_DEFAULT = 30
# 自动备份文件名，形如 RemindMe备份_20261203_2100.db；只清理匹配这个格式的文件
BACKUP_NAME_RE = re.compile(r"^RemindMe备份_(\d{8})_(\d{4})\.db$")

def clamp_backup_keep_days(value):
    """把任意输入收敛到 7 ~ 180 天；非法值回落到默认 30 天。"""
    try:
        days = int(round(float(value)))
    except (TypeError, ValueError, OverflowError):
        return BACKUP_KEEP_DEFAULT
    return max(BACKUP_KEEP_MIN, min(BACKUP_KEEP_MAX, days))

def parse_backup_stamp(value):
    """解析上次备份时间。旧版本存的是小时戳 '20261203_21'，一并兼容。"""
    if not value or not isinstance(value, str):
        return None
    for fmt in ("%Y-%m-%d %H:%M", "%Y-%m-%d %H:%M:%S", "%Y%m%d_%H", "%Y%m%d_%H%M"):
        try:
            return datetime.strptime(value.strip(), fmt)
        except ValueError:
            continue
    return None

def backup_file_time(name):
    """从自动备份文件名里取出时间；不是自动备份文件则返回 None。"""
    m = BACKUP_NAME_RE.match(name)
    if not m:
        return None
    try:
        return datetime.strptime(m.group(1) + m.group(2), "%Y%m%d%H%M")
    except ValueError:
        return None


def backup_db_to_file(dst_path):
    """用 SQLite 在线备份 API 把当前库安全复制到 dst_path。

    不能直接 shutil.copy2：其他线程可能正在写库，拷出来的文件可能处于不一致状态。
    SQLite backup API 会自动处理并发写锁；先写同目录临时文件再原子替换，
    即使中途失败也不会留下半截备份文件。
    """
    dst_path = os.path.abspath(dst_path)
    parent = os.path.dirname(dst_path)
    if parent:
        os.makedirs(parent, exist_ok=True)
    tmp = dst_path + ".tmp_%d_%d" % (os.getpid(), int(time.time() * 1000))
    src = dst = None
    try:
        src = sqlite3.connect(DB_PATH, timeout=30)
        dst = sqlite3.connect(tmp, timeout=30)
        with dst:
            src.backup(dst)
        dst.close(); dst = None
        src.close(); src = None
        os.replace(tmp, dst_path)
    except Exception:
        try:
            if dst is not None:
                dst.close()
        except Exception:
            pass
        try:
            if src is not None:
                src.close()
        except Exception:
            pass
        try:
            if os.path.exists(tmp):
                os.remove(tmp)
        except Exception:
            pass
        raise


def restore_db_from_file(src_path):
    """校验用户选择的 .db 后，用 SQLite backup API 恢复进当前库。

    返回 (ok, error_message_key)；error_message_key 为中文原文，由调用方按语言翻译。
    """
    src = None
    dst = None
    try:
        # 选中的就是当前正在使用的库文件时直接拒绝：backup API 源/目的同文件
        # 会互锁到 30 秒超时，界面冻结后还误报「不是有效数据库」
        try:
            if os.path.samefile(src_path, DB_PATH):
                return False, "不能恢复当前正在使用的数据库文件"
        except OSError:
            pass
        src = sqlite3.connect(src_path, timeout=30)
        cols = {r[1] for r in src.execute("PRAGMA table_info(todos)")}
        if "title" not in cols:
            return False, "所选文件不是有效的 RemindMe 数据库"
        try:
            chk = src.execute("PRAGMA quick_check").fetchone()
            if not chk or str(chk[0]).lower() != "ok":
                return False, "所选文件不是有效的 RemindMe 数据库"
        except sqlite3.DatabaseError:
            return False, "所选文件不是有效的 RemindMe 数据库"
        dst = sqlite3.connect(DB_PATH, timeout=30)
        with dst:
            src.backup(dst)
        return True, ""
    except Exception as e:
        _log("恢复数据库失败：%s" % e)
        return False, "所选文件不是有效的 RemindMe 数据库"
    finally:
        try:
            if dst is not None:
                dst.close()
        except Exception:
            pass
        try:
            if src is not None:
                src.close()
        except Exception:
            pass

# ---------------- 全局快捷键（可自定义） ----------------
# 存 settings.json 里的 hotkey_new / hotkey_toggle，值形如 "ctrl+alt+n"（规范化后的字符串）
DEFAULT_HOTKEYS = {"new": "ctrl+alt+n", "toggle": "ctrl+alt+r"}
HOTKEY_LABELS = {"new": "新建待办", "toggle": "显示 / 隐藏窗口"}

_MOD_KEYS = ("ctrl", "shift", "alt", "win")
_MOD_VALUES = {"ctrl": 0x0002, "shift": 0x0004, "alt": 0x0001, "win": 0x0008}
_MOD_NOREPEAT = 0x4000  # 按住不放不重复触发

# 主键名 → 虚拟键码。字母/数字/F1~F24 由 _vk_of 现算，其余查表。
_VK_SPECIAL = {
    "space": 0x20, "enter": 0x0D, "tab": 0x09, "esc": 0x1B, "backspace": 0x08,
    "insert": 0x2D, "delete": 0x2E, "home": 0x24, "end": 0x23,
    "pageup": 0x21, "pagedown": 0x22,
    "left": 0x25, "up": 0x26, "right": 0x27, "down": 0x28,
    "`": 0xC0, "-": 0xBD, "=": 0xBB, "[": 0xDB, "]": 0xDD, "\\": 0xDC,
    ";": 0xBA, "'": 0xDE, ",": 0xBC, ".": 0xBE, "/": 0xBF,
    "num0": 0x60, "num1": 0x61, "num2": 0x62, "num3": 0x63, "num4": 0x64,
    "num5": 0x65, "num6": 0x66, "num7": 0x67, "num8": 0x68, "num9": 0x69,
    "nummul": 0x6A, "numadd": 0x6B, "numsub": 0x6D, "numdot": 0x6E, "numdiv": 0x6F,
}


def vk_of(key):
    """主键名 → Windows 虚拟键码；不支持返回 None。"""
    key = (key or "").strip().lower()
    if len(key) == 1:
        ch = key
        if "a" <= ch <= "z":
            return ord(ch.upper())
        if "0" <= ch <= "9":
            return ord(ch)
    if key.startswith("f") and key[1:].isdigit() and 1 <= int(key[1:]) <= 24:
        return 0x70 + int(key[1:]) - 1
    return _VK_SPECIAL.get(key)


def normalize_hotkey(combo):
    """把 'Ctrl + Alt + N' 这类写法规范化成 'ctrl+alt+n'。

    返回 (combo, err)：合法时 err 为空串；不合法时 combo 为 None。
    """
    if not isinstance(combo, str) or not combo.strip():
        return None, L("快捷键不能为空")
    parts = [p.strip().lower() for p in combo.split("+") if p.strip()]
    mods, key = [], None
    for p in parts:
        if p in _MOD_KEYS:
            if p not in mods:
                mods.append(p)
        elif key is None:
            key = p
        else:
            return None, L("只能包含一个主键（字母、数字或 F1~F24 等）")
    if key is None:
        return None, L("还差一个主键（字母、数字或 F1~F24 等）")
    if not mods:
        return None, L("至少需要一个 Ctrl / Shift / Alt / Win 修饰键")
    if vk_of(key) is None:
        return None, L("不支持的按键：") + str(key)
    order = [m for m in _MOD_KEYS if m in mods]   # 固定顺序，避免同一组合出现两种写法
    return "+".join(order + [key]), ""


def hotkey_mods_vk(combo):
    """规范化后的 combo → (修饰键掩码, 虚拟键码)。"""
    norm, err = normalize_hotkey(combo)
    if err:
        return 0, 0
    parts = norm.split("+")
    mods = 0
    for p in parts[:-1]:
        mods |= _MOD_VALUES.get(p, 0)
    return mods, vk_of(parts[-1]) or 0

# ---------------- 开机自启 ----------------
def is_autostart():
    try:
        import winreg
        k = winreg.OpenKey(winreg.HKEY_CURRENT_USER,
            r"Software\Microsoft\Windows\CurrentVersion\Run")
        winreg.QueryValueEx(k, APP_NAME)
        winreg.CloseKey(k)
        return True
    except Exception:
        return False

def set_autostart(enabled):
    try:
        import winreg
        key = winreg.OpenKey(winreg.HKEY_CURRENT_USER,
            r"Software\Microsoft\Windows\CurrentVersion\Run", 0, winreg.KEY_SET_VALUE)
        if enabled:
            exe = sys.executable if getattr(sys, "frozen", False) else os.path.abspath(__file__)
            winreg.SetValueEx(key, APP_NAME, 0, winreg.REG_SZ, f'"{exe}"')
        else:
            try:
                winreg.DeleteValue(key, APP_NAME)
            except FileNotFoundError:
                pass
        winreg.CloseKey(key)
        return True
    except Exception:
        return False

# ---------------- 数据库 ----------------
class Database:
    def __init__(self, path=DB_PATH):
        self.path = path
        with self.conn() as c:
            # WAL：读写不再互斥。提醒轮询、JS 桥接、备份线程各开连接并发访问，
            # 默认回滚日志模式下备份持读锁时所有写操作都要排队等锁。
            try:
                c.execute("PRAGMA journal_mode=WAL")
            except sqlite3.DatabaseError:
                pass  # 个别文件系统不支持 WAL 时退回默认模式
            c.executescript("""
            CREATE TABLE IF NOT EXISTS todos(
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                title TEXT NOT NULL, notes TEXT DEFAULT '',
                start_at TEXT, due_at TEXT, priority INTEGER DEFAULT 1, status INTEGER DEFAULT 0,
                remind_before INTEGER DEFAULT 0, created_at TEXT NOT NULL,
                completed_at TEXT, is_archived INTEGER DEFAULT 0,
                complete_notes TEXT DEFAULT '', in_progress INTEGER DEFAULT 0,
                repeat_rule TEXT DEFAULT 'none', sort_order INTEGER DEFAULT 0,
                repeat_config TEXT DEFAULT ''
            );
            CREATE TABLE IF NOT EXISTS reminders(
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                todo_id INTEGER NOT NULL, fire_at TEXT NOT NULL,
                is_triggered INTEGER DEFAULT 0, snooze_count INTEGER DEFAULT 0,
                kind TEXT DEFAULT 'due',
                FOREIGN KEY(todo_id) REFERENCES todos(id) ON DELETE CASCADE
            );
            CREATE INDEX IF NOT EXISTS ix_rem ON reminders(is_triggered, fire_at);
            CREATE INDEX IF NOT EXISTS ix_rem_todo_kind ON reminders(todo_id, kind);
            CREATE INDEX IF NOT EXISTS ix_todos ON todos(is_archived, completed_at);
            """)
            # 兼容旧库：1.0 版没有 start_at 列
            cols = {row[1] for row in c.execute("PRAGMA table_info(todos)")}
            if "start_at" not in cols:
                c.execute("ALTER TABLE todos ADD COLUMN start_at TEXT")
            if "complete_notes" not in cols:
                c.execute("ALTER TABLE todos ADD COLUMN complete_notes TEXT DEFAULT ''")
            if "in_progress" not in cols:
                c.execute("ALTER TABLE todos ADD COLUMN in_progress INTEGER DEFAULT 0")
            if "repeat_rule" not in cols:
                c.execute("ALTER TABLE todos ADD COLUMN repeat_rule TEXT DEFAULT 'none'")
            if "sort_order" not in cols:
                c.execute("ALTER TABLE todos ADD COLUMN sort_order INTEGER DEFAULT 0")
            if "repeat_config" not in cols:
                c.execute("ALTER TABLE todos ADD COLUMN repeat_config TEXT DEFAULT ''")
            rcols = {row[1] for row in c.execute("PRAGMA table_info(reminders)")}
            if "kind" not in rcols:
                c.execute("ALTER TABLE reminders ADD COLUMN kind TEXT DEFAULT 'due'")
            # 催办次数：每弹一次 +1，提醒窗里显示「已催办 N 次」
            if "nag_count" not in rcols:
                c.execute("ALTER TABLE reminders ADD COLUMN nag_count INTEGER DEFAULT 0")
            # 清理历史重复：同一条重复待办只允许一份未完成项（同标题+规则+配置+结束时间）。
            # 旧版 complete 没有幂等保护，连点多下就会多生成一条，之后每天只消化一条、越积越多。
            if "repeat_rule" in cols:
                dups = c.execute("""SELECT t.id FROM todos t
                    WHERE t.is_archived=0 AND t.status=0 AND COALESCE(t.repeat_rule,'none')<>'none'
                      AND EXISTS (SELECT 1 FROM todos o
                          WHERE o.id<t.id AND o.is_archived=0 AND o.status=0
                            AND o.repeat_rule=t.repeat_rule AND o.title=t.title
                            AND COALESCE(o.repeat_config,'')=COALESCE(t.repeat_config,'')
                            AND COALESCE(o.due_at,'')=COALESCE(t.due_at,''))""").fetchall()
                for r in dups:
                    c.execute("DELETE FROM reminders WHERE todo_id=?", (r["id"],))
                    c.execute("DELETE FROM todos WHERE id=?", (r["id"],))
                if dups:
                    _log("清理重复待办 %d 条（同标题/规则/结束时间只保留一条）" % len(dups))

    def conn(self):
        # timeout=30：每小时自动备份 / 恢复持锁期间，界面线程的保存、完成操作
        # 默认只等 5 秒就抛 "database is locked" 直接报给用户；放宽到 30 秒。
        c = sqlite3.connect(self.path, timeout=30, check_same_thread=False)
        c.row_factory = sqlite3.Row
        c.execute("PRAGMA foreign_keys=ON")
        return c

    @staticmethod
    def _ts(dt):
        return dt.strftime("%Y-%m-%d %H:%M:%S") if dt else None

    @staticmethod
    def _dt(s):
        return datetime.strptime(s, "%Y-%m-%d %H:%M:%S") if s else None

    @classmethod
    def _ensure_dt(cls, v):
        """把 due_at 统一规范为 datetime：兼容字符串、datetime 与空值。"""
        if v is None or v == "":
            return None
        if isinstance(v, datetime):
            return v
        if isinstance(v, str):
            for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M"):
                try:
                    return datetime.strptime(v, fmt)
                except ValueError:
                    pass
        return None

    def active(self):
        with self.conn() as c:
            rows = c.execute("""SELECT * FROM todos WHERE is_archived=0
                ORDER BY sort_order ASC, (due_at IS NULL), due_at, created_at DESC""").fetchall()
        return [dict(r) for r in rows]

    def reorder(self, ids):
        """按传入的 id 顺序保存手动排序。"""
        ids = [int(i) for i in ids]
        with self.conn() as c:
            for order, tid in enumerate(ids):
                c.execute("UPDATE todos SET sort_order=? WHERE id=?", (order, tid))

    @staticmethod
    def _hm_to_dt(base_date, hm):
        """把 'HH:MM' 与日期组合成 datetime。"""
        try:
            hh, mm = [int(x) for x in str(hm).split(':')[:2]]
            return datetime(base_date.year, base_date.month, base_date.day, hh, mm)
        except Exception:
            return None

    @staticmethod
    def _cfg_int(cfg, key, default, lo, hi):
        """从重复配置里取一个整数并夹到 [lo, hi]。

        前端的「每月几号」是自由输入框，空值 / 0 / 99 / 非数字都可能传进来；
        不夹住的话 date(y, m, 0) 会直接抛 ValueError，新建和「完成」都会失败。
        """
        try:
            v = int(cfg.get(key, default))
        except (TypeError, ValueError):
            v = default
        return max(lo, min(hi, v))

    @staticmethod
    def _cfg_hm(cfg, key, default):
        """取 'HH:MM'，非法或越界时回落到默认值（避免 _hm_to_dt 返回 None）。"""
        v = str(cfg.get(key, default) or default).strip()
        try:
            hh, mm = [int(x) for x in v.split(':')[:2]]
        except (TypeError, ValueError):
            return default
        if not (0 <= hh <= 23 and 0 <= mm <= 59):
            return default
        return "%02d:%02d" % (hh, mm)

    @classmethod
    def first_occurrence(cls, rule, cfg, base=None):
        """按重复配置推算首条（落在当前周期）的 (start_at, due_at)。

        重复待办在界面上隐藏了具体开始/结束日期，首条由配置决定：
          daily:   今天 st → et
          weekly:  本周一+sw 天 st → 本周一+ew 天 et（ew<sw 视为跨周）
          monthly: 本月 sd 日 st → 本月 ed 日 et（ed<sd 视为跨月）
        """
        base = base or datetime.now()
        cfg = cfg or {}
        if rule == 'daily':
            st = cls._cfg_hm(cfg, 'st', '09:00'); et = cls._cfg_hm(cfg, 'et', '10:00')
            sd = cls._hm_to_dt(base.date(), st)
            ed = cls._hm_to_dt(base.date(), et)
            if ed and sd and ed <= sd:
                ed += timedelta(days=1)
            return sd, ed
        if rule == 'weekly':
            sw = cls._cfg_int(cfg, 'sw', 0, 0, 6); ew = cls._cfg_int(cfg, 'ew', sw, 0, 6)
            st = cls._cfg_hm(cfg, 'st', '09:00'); et = cls._cfg_hm(cfg, 'et', '18:00')
            monday = base.date() - timedelta(days=base.weekday())
            sd = cls._hm_to_dt(monday + timedelta(days=sw), st)
            off = (ew - sw) % 7
            ed = cls._hm_to_dt(monday + timedelta(days=sw + off), et)
            if ed and sd and ed <= sd:
                ed += timedelta(weeks=1)
            return sd, ed
        if rule == 'monthly':
            sd = cls._cfg_int(cfg, 'sd', 1, 1, 31); ed = cls._cfg_int(cfg, 'ed', sd, 1, 31)
            st = cls._cfg_hm(cfg, 'st', '09:00'); et = cls._cfg_hm(cfg, 'et', '18:00')
            y, m = base.year, base.month
            last = calendar.monthrange(y, m)[1]
            sdt = cls._hm_to_dt(date(y, m, min(sd, last)), st)
            if ed >= sd:
                edt = cls._hm_to_dt(date(y, m, min(ed, last)), et)
            else:
                y2 = y + (m // 12); m2 = m % 12 + 1
                edt = cls._hm_to_dt(date(y2, m2, min(ed, calendar.monthrange(y2, m2)[1])), et)
            if edt and sdt and edt <= sdt:
                edt = sdt + timedelta(hours=1)
            return sdt, edt
        return None, None

    @staticmethod
    def _fallback_next(rule, dt):
        """无重复配置（旧数据）时按规则推进一期。

        「每月」按日历月推进并夹取月末：以前用 4 周（28 天）平移，
        1月31日 → 2月28日 → 3月28日 → 4月25日……日期逐月漂移。
        """
        if rule == 'weekly':
            return dt + timedelta(weeks=1)
        if rule == 'monthly':
            y = dt.year + (dt.month // 12)
            m = dt.month % 12 + 1
            return dt.replace(year=y, month=m, day=min(dt.day, calendar.monthrange(y, m)[1]))
        return dt + timedelta(days=1)

    @classmethod
    def _next_occurrence(cls, rule, cfg, base=None):
        """按重复规则与配置推算下一次的 (start_at, due_at)。
        cfg 结构（周几 0=周一 … 6=周日）：
          daily:   {}
          weekly:  {sw:开始周几, st:'HH:MM', ew:结束周几, et:'HH:MM'}
          monthly: {sd:开始日, st:'HH:MM', ed:结束日, et:'HH:MM'}

        base 应当是「本条的开始时间」（complete 里就是这么传的）：跨天/跨周的
        重复待办 due_at 会落在第二天甚至下一周，用 due_at 推下一条会整整跳过一个周期。
        """
        base = base or datetime.now()
        cfg = cfg or {}
        if rule == 'daily':
            # 每天：用配置的起止时分，日期为 base 次日
            st = cls._cfg_hm(cfg, 'st', '09:00'); et = cls._cfg_hm(cfg, 'et', '10:00')
            nd = base.date() + timedelta(days=1)
            sd = cls._hm_to_dt(nd, st)
            ed = cls._hm_to_dt(nd, et)
            if ed and sd and ed <= sd:
                ed += timedelta(days=1)
            return sd, ed
        if rule == 'weekly':
            sw = cls._cfg_int(cfg, 'sw', 0, 0, 6); ew = cls._cfg_int(cfg, 'ew', sw, 0, 6)
            st = cls._cfg_hm(cfg, 'st', '09:00'); et = cls._cfg_hm(cfg, 'et', '18:00')
            # 找 base 之后下一个开始周几（当天且开始时刻还没过才算今天）
            cur = base.weekday()
            delta = (sw - cur) % 7
            if delta == 0:
                today_st = cls._hm_to_dt(base.date(), st)
                delta = 0 if (today_st and today_st > base) else 7
            start_date = base.date() + timedelta(days=delta)
            sd = cls._hm_to_dt(start_date, st)
            # 结束周几相对开始周几的偏移；sw==ew 且 et<=st 视为跨到下周（与首条口径一致）
            off = (ew - sw) % 7
            ed = cls._hm_to_dt(start_date + timedelta(days=off), et)
            if ed and sd and ed <= sd:
                ed += timedelta(weeks=1)
            return sd, ed
        if rule == 'monthly':
            sd = cls._cfg_int(cfg, 'sd', 1, 1, 31); ed = cls._cfg_int(cfg, 'ed', sd, 1, 31)
            st = cls._cfg_hm(cfg, 'st', '09:00'); et = cls._cfg_hm(cfg, 'et', '18:00')
            # 下个月
            y = base.year + (base.month // 12)
            m = base.month % 12 + 1
            last = calendar.monthrange(y, m)[1]
            sday = min(sd, last)
            start_dt = cls._hm_to_dt(date(y, m, sday), st)
            if ed >= sd:
                eday = min(ed, last)
                end_dt = cls._hm_to_dt(date(y, m, eday), et)
            else:
                # 结束日小于开始日视作跨月
                y2 = y + (m // 12); m2 = m % 12 + 1
                end_dt = cls._hm_to_dt(date(y2, m2, min(ed, calendar.monthrange(y2, m2)[1])), et)
            # ed==sd 且 et<=st：结束时刻落在开始之前，顺延一小时（与首条口径一致）
            if end_dt and start_dt and end_dt <= start_dt:
                end_dt = start_dt + timedelta(hours=1)
            return start_dt, end_dt
        return None, None

    @staticmethod
    def _filter_range(flt, now=None):
        """把筛选条件解析为 [start, end) 时间区间。

        兼容旧字符串 week/month/all（本周/本月/全部），也支持 dict：
          {"kind":"all"|"this_week"|"this_month"|"this_year"|"year"|"month"|"week",
           "year":2022, "month":5, "week":20}
        week 使用 ISO 周（周一为一周起点，第 1 周含 1 月 4 日）。
        """
        now = now or datetime.now()
        if isinstance(flt, str):
            flt = {"kind": {"week": "this_week", "month": "this_month"}.get(flt, flt)}
        flt = flt or {}
        kind = flt.get("kind", "all")
        if kind == "all":
            return datetime(2000, 1, 1), now + timedelta(days=1)
        if kind == "this_week":
            start = (now - timedelta(days=now.weekday())).replace(hour=0, minute=0, second=0, microsecond=0)
            return start, start + timedelta(days=7)
        if kind == "this_month":
            start = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
            return start, (start + timedelta(days=32)).replace(day=1)
        if kind == "this_year":
            return datetime(now.year, 1, 1), datetime(now.year + 1, 1, 1)
        year = int(flt.get("year") or now.year)
        if kind == "year":
            return datetime(year, 1, 1), datetime(year + 1, 1, 1)
        if kind == "month":
            month = max(1, min(12, int(flt.get("month") or 1)))
            start = datetime(year, month, 1)
            end = datetime(year + 1, 1, 1) if month == 12 else datetime(year, month + 1, 1)
            return start, end
        if kind == "week":
            # year 按 ISO 周年解释（与 archive_items 的 iy/iw 同口径）；
            # 周号夹到该 ISO 年的实际最大周数：不存在的第 53 周以前会静默
            # 回落到 1 月 1 日那一周，过滤出完全无关的记录。
            try:
                max_week = date(year, 12, 28).isocalendar()[1]
                week = max(1, min(max_week, int(flt.get("week") or 1)))
                start = datetime.fromisocalendar(year, week, 1)
            except (ValueError, OverflowError):
                start = datetime(year, 1, 1)
            return start, start + timedelta(days=7)
        return datetime(2000, 1, 1), now + timedelta(days=1)

    def archived(self, flt=None):
        start, end = self._filter_range(flt)
        with self.conn() as c:
            rows = c.execute("""SELECT * FROM todos WHERE is_archived=1
                AND completed_at>=? AND completed_at<? ORDER BY completed_at DESC""",
                (self._ts(start), self._ts(end))).fetchall()
        return [dict(r) for r in rows]

    def archive_items(self):
        """全部归档记录 + 分组字段：cy/cm=日历年/月，iy/iw=ISO 周年/周号。"""
        with self.conn() as c:
            rows = c.execute("""SELECT * FROM todos WHERE is_archived=1
                AND completed_at IS NOT NULL ORDER BY completed_at DESC""").fetchall()
        out = []
        for r in rows:
            d = dict(r)
            try:
                dt = datetime.strptime(d["completed_at"][:16], "%Y-%m-%d %H:%M")
                iso = dt.isocalendar()
                d["cy"], d["cm"] = dt.year, dt.month
                d["iy"], d["iw"] = int(iso[0]), int(iso[1])
            except Exception:
                d["cy"] = d["cm"] = d["iy"] = d["iw"] = None
            out.append(d)
        return out

    def by_ids(self, ids):
        ids = [int(i) for i in ids]
        if not ids:
            return []
        marks = ",".join("?" for _ in ids)
        with self.conn() as c:
            rows = c.execute(f"SELECT * FROM todos WHERE id IN ({marks})", ids).fetchall()
        found = {r["id"]: dict(r) for r in rows}
        return [found[i] for i in ids if i in found]

    def archive_years(self):
        with self.conn() as c:
            rows = c.execute("""SELECT DISTINCT substr(completed_at,1,4) AS y
                FROM todos WHERE is_archived=1 AND completed_at IS NOT NULL
                ORDER BY y DESC""").fetchall()
        return [int(r["y"]) for r in rows if r["y"] and str(r["y"]).isdigit()]

    def get(self, tid):
        with self.conn() as c:
            r = c.execute("SELECT * FROM todos WHERE id=?", (tid,)).fetchone()
        return dict(r) if r else None

    @staticmethod
    def _cfg_str(v):
        """把重复配置规范为 JSON 字符串。"""
        if v is None or v == '':
            return ''
        if isinstance(v, str):
            return v
        try:
            return json.dumps(v, ensure_ascii=False)
        except Exception:
            return ''

    def add(self, t):
        now = self._ts(datetime.now())
        start = self._ensure_dt(t.get("start_at"))
        due = self._ensure_dt(t.get("due_at"))
        before = t.get("remind_before", 0)
        rule = t.get("repeat_rule") or 'none'
        cfg = self._cfg_str(t.get("repeat_config"))
        # 重复待办不显示起止日期，首条时间由配置推算（覆盖前端默认日期）
        if rule != 'none' and cfg:
            try:
                c_obj = json.loads(cfg)
            except Exception:
                c_obj = {}
            fs, fd = self.first_occurrence(rule, c_obj)
            if fs and fd:
                start, due = fs, fd
        with self.conn() as c:
            # 新待办置顶：取当前最小顺序再减 1
            row = c.execute("SELECT MIN(sort_order) m FROM todos").fetchone()
            first = (row["m"] if row and row["m"] is not None else 0) - 1
            cur = c.execute("""INSERT INTO todos
                (title,notes,start_at,due_at,priority,remind_before,created_at,repeat_rule,sort_order,repeat_config)
                VALUES(?,?,?,?,?,?,?,?,?,?)""",
                (t["title"], t.get("notes",""), self._ts(start), self._ts(due),
                 t.get("priority",1), before, now, rule, first, cfg))
            tid = cur.lastrowid
            self._rebuild(c, tid, start, due, before)
        return tid

    def update(self, t):
        start = self._ensure_dt(t.get("start_at"))
        due = self._ensure_dt(t.get("due_at"))
        before = t.get("remind_before", 0)
        rule = t.get("repeat_rule") or 'none'
        cfg = self._cfg_str(t.get("repeat_config"))
        if rule != 'none' and cfg:
            try:
                c_obj = json.loads(cfg)
            except Exception:
                c_obj = {}
            fs, fd = self.first_occurrence(rule, c_obj)
            if fs and fd:
                start, due = fs, fd
        with self.conn() as c:
            c.execute("""UPDATE todos SET title=?,notes=?,start_at=?,due_at=?,priority=?,remind_before=?,repeat_rule=?,repeat_config=?
                WHERE id=?""", (t["title"], t.get("notes",""), self._ts(start), self._ts(due),
                 t.get("priority",1), before, rule, cfg, t["id"]))
            self._rebuild(c, t["id"], start, due, before)

    def _rebuild(self, c, tid, start, due, before):
        """每个待办默认两条提醒：开始时间(start) + 结束时间(due，应用提前提醒)。

        「进行中」的待办不再安排任何提醒：编辑、推迟等路径都会走到这里重建提醒，
        若照常重建，点了「进行中」之后又会重新弹出来。
        """
        # 重建前先记住催办次数，避免编辑 / 取消进行中时计数被清零
        prev_nag = c.execute(
            "SELECT fire_at,nag_count,is_triggered FROM reminders WHERE todo_id=? AND kind='nag'",
            (tid,)).fetchone()
        row = c.execute("SELECT in_progress FROM todos WHERE id=?", (tid,)).fetchone()
        if row and (row["in_progress"] or 0):
            # 进行中：开始/结束提醒作废，但催办行要保留（标记已触发）。
            # 以前连催办一起删掉，之后取消「进行中」时查不到历史行，
            # 「已催办 N 次」计数被清零。
            c.execute("DELETE FROM reminders WHERE todo_id=? AND kind<>'nag'", (tid,))
            c.execute("UPDATE reminders SET is_triggered=1 WHERE todo_id=? AND kind='nag'", (tid,))
            return
        c.execute("DELETE FROM reminders WHERE todo_id=?", (tid,))
        now = datetime.now()
        # 开始提醒：仅在开始时间尚未到时安排，避免与到期提醒同时立刻弹出
        if start and start > now:
            c.execute("INSERT INTO reminders(todo_id,fire_at,kind) VALUES(?,?,?)",
                      (tid, self._ts(start), 'start'))
        # 结束提醒（应用提前提醒）：已过期则立即触发一次
        if due:
            fire = due - timedelta(minutes=before or 0)
            if fire < now:
                fire = now
            c.execute("INSERT INTO reminders(todo_id,fire_at,kind) VALUES(?,?,?)",
                      (tid, self._ts(fire), 'due'))
        if prev_nag:
            # 未触发的催办保留原计划时间；已经弹过的按今天重新排，取消进行中后当天就能恢复催办
            fire = prev_nag["fire_at"] if not prev_nag["is_triggered"] else self._ts(self._nag_fire_at(now))
            c.execute("INSERT INTO reminders(todo_id,fire_at,kind,nag_count) VALUES(?,?,'nag',?)",
                      (tid, fire, prev_nag["nag_count"] or 0))

    def delete(self, tid):
        with self.conn() as c:
            c.execute("DELETE FROM todos WHERE id=?", (tid,))

    def delete_many(self, ids):
        ids = [int(i) for i in ids]
        if not ids:
            return 0
        marks = ",".join("?" for _ in ids)
        with self.conn() as c:
            cur = c.execute(f"DELETE FROM todos WHERE id IN ({marks})", ids)
        return cur.rowcount

    def complete(self, tid, notes=""):
        now_dt = datetime.now()
        now = self._ts(now_dt)
        with self.conn() as c:
            row = c.execute("SELECT * FROM todos WHERE id=?", (tid,)).fetchone()
            if not row:
                return
            t = dict(row)
            # 幂等保护：已归档/已完成的事项再次调用 complete（连点、弹窗与列表同时触发）
            # 直接用 return，绝不能再生成一条下一条重复待办，否则重复项会成倍堆积
            if t.get("is_archived") or (t.get("status") or 0) == 1:
                _log("完成跳过：待办 %s 已经是已完成/已归档状态" % tid)
                return
            c.execute("UPDATE todos SET status=1,completed_at=?,is_archived=1,complete_notes=?,in_progress=0 WHERE id=?",
                      (now, notes or "", tid))
            _log("完成待办 %s：%s" % (tid, t.get("title")))
            c.execute("UPDATE reminders SET is_triggered=1 WHERE todo_id=? AND is_triggered=0", (tid,))
            # 重复待办：归档当前条后，按规则+配置生成下一条未完成待办
            rule = t.get("repeat_rule") or 'none'
            if rule != 'none':
                cfg_raw = t.get("repeat_config") or ''
                try:
                    cfg = json.loads(cfg_raw) if cfg_raw else {}
                except Exception:
                    cfg = {}
                # 推下一条要用「本条的开始时间」做基准：跨天/跨周的重复待办 due_at 会落在
                # 第二天甚至下一周，用 due_at 推算会整整跳过一个周期（每天 22:00→次日 02:00
                # 的夜班，下一条会变成后天而不是明天）。
                s_dt = self._dt(t.get("start_at"))
                d_dt = self._dt(t.get("due_at"))
                base = s_dt or d_dt or now_dt
                if s_dt and d_dt and base > d_dt:
                    base = d_dt   # 脏数据（开始晚于结束）按结束时间推，避免越推越远
                try:
                    next_start, next_due = self._next_occurrence(rule, cfg, base)
                except Exception as e:
                    # 推算失败绝不能让「完成」本身失败：这条已经归档了，只是没有下一条
                    _log("推算下一条重复待办失败（%s）：%s" % (t.get("title"), e))
                    next_start = next_due = None
                if not next_due:
                    # 无配置（旧数据）回退：按规则平移，时分沿用当前待办
                    next_due = self._fallback_next(rule, base)
                    if t.get("start_at") and t.get("due_at"):
                        next_start = next_due - (self._dt(t["due_at"]) - self._dt(t["start_at"]))
                # 逾期很久的重复待办（例如三天前的「每天」到今天才完成）：
                # 只推进一期的话新待办仍然落在过去，会立刻显示逾期并连续弹提醒。
                # 持续推进，直到下一次结束时间晚于当前时间（上限 1000 期防止异常配置死循环）。
                guard = 0
                while next_due and next_due <= now_dt and guard < 1000:
                    step_base = next_start or next_due
                    ns, nd = self._next_occurrence(rule, cfg, step_base)
                    if not nd:
                        # 无配置回退时按规则继续推进（每月按日历月，不是固定 28 天）
                        nd = self._fallback_next(rule, next_due)
                        ns = (next_start + (nd - next_due)) if next_start else None
                    if nd <= next_due:
                        break  # 防御：规则异常没有前进，避免死循环
                    next_start, next_due = ns, nd
                    guard += 1
                if next_due:
                    # 同一条重复待办的下一条只允许存在一份：若已有「同标题+同规则+同配置+
                    # 同结束时间」的未完成项，就不再插入，避免历史重复数据继续翻倍
                    dup = c.execute("""SELECT id FROM todos
                        WHERE is_archived=0 AND status=0 AND title=? AND repeat_rule=?
                          AND COALESCE(repeat_config,'')=? AND due_at=?""",
                        (t["title"], rule, cfg_raw, self._ts(next_due))).fetchone()
                    if dup:
                        _log("重复待办已存在下一条(id=%s)，跳过创建：%s" % (dup["id"], t["title"]))
                        return
                    row2 = c.execute("SELECT MIN(sort_order) m FROM todos").fetchone()
                    first = (row2["m"] if row2 and row2["m"] is not None else 0) - 1
                    cur = c.execute("""INSERT INTO todos
                        (title,notes,start_at,due_at,priority,remind_before,created_at,repeat_rule,sort_order,repeat_config)
                        VALUES(?,?,?,?,?,?,?,?,?,?)""",
                        (t["title"], t.get("notes",""), self._ts(next_start), self._ts(next_due),
                         t.get("priority",1), t.get("remind_before",0), now, rule, first, cfg_raw))
                    self._rebuild(c, cur.lastrowid, next_start, next_due, t.get("remind_before",0))

    def restore(self, tid):
        """恢复归档为待办。返回 None 表示成功，返回字符串表示拒绝原因。

        重复待办完成时已经生成了「下一条」；此时再把旧条恢复成待办，会出现
        两条同标题/同规则但结束时间不同的未完成项，历史去重和完成防重都拦不住
        （它们按相同 due_at 匹配），两条各自完成又各自分叉，提醒逐日翻倍。
        所以系列里已有未完成项时拒绝恢复，提示用户直接处理现有那条。
        """
        with self.conn() as c:
            row = c.execute("SELECT * FROM todos WHERE id=?", (tid,)).fetchone()
            if not row:
                return None
            t = dict(row)
            rule = t.get("repeat_rule") or 'none'
            if rule != 'none':
                dup = c.execute("""SELECT id FROM todos
                    WHERE is_archived=0 AND status=0 AND id<>? AND title=? AND repeat_rule=?
                      AND COALESCE(repeat_config,'')=COALESCE(?,'')""",
                    (tid, t["title"], rule, t.get("repeat_config") or '')).fetchone()
                if dup:
                    return L("该重复待办已有未完成的一期，无需恢复；请在待办列表中处理现有那条。")
            c.execute("UPDATE todos SET status=0,completed_at=NULL,is_archived=0,complete_notes='',in_progress=0 WHERE id=?", (tid,))
            # 恢复为待办后重建提醒，否则该待办不会再提醒
            self._rebuild(c, tid, self._dt(t.get("start_at")), self._dt(t.get("due_at")), t.get("remind_before", 0))
        return None

    def update_complete_notes(self, tid, notes):
        with self.conn() as c:
            c.execute("UPDATE todos SET complete_notes=? WHERE id=?", (notes or "", tid))

    def set_in_progress(self, tid, value=True, rid=None):
        """进入进行中：这条待办本次不再弹任何提醒（开始 / 结束 / 催办全部作废）。

        「进行中」的语义就是「我已经在做了，别再催」。以前这里会把到期提醒重排到
        结束时间再弹一次，于是点完「进行中」过一会儿又弹（每天重复的待办尤其明显：
        开始提醒 → 进行中 → 结束提醒再弹一次）。提前提醒先弹出的那次更糟，重排后
        等于同一条提醒弹两遍。现在一律标记为已触发。

        取消「进行中」时按当前起止时间重建提醒，并恢复每日催办。
        """
        with self.conn() as c:
            c.execute("UPDATE todos SET in_progress=? WHERE id=?", (1 if value else 0, tid))
            if value:
                c.execute("UPDATE reminders SET is_triggered=1 WHERE todo_id=? AND is_triggered=0", (tid,))
            else:
                row = c.execute("SELECT start_at,due_at,remind_before FROM todos WHERE id=?", (tid,)).fetchone()
                if row:
                    self._rebuild(c, tid, self._dt(row["start_at"]), self._dt(row["due_at"]),
                                  row["remind_before"] or 0)
        # 取消「进行中」后，若仍处于「开始日期已过」的状态，恢复每日催办
        if not value:
            self.ensure_nags()

    # ---- 每日催办（kind='nag'）----
    # 开始时间已过、但用户一直没点「开始中」的待办，每天 09:00 弹一次，
    # 直到点「开始中」或被完成。首次催办从次日开始：当天新建/当天开始的事项
    # 不立刻弹，避免刚建完就跳提醒。
    NAG_HOUR = 9

    @classmethod
    def _nag_fire_at(cls, now, day_offset=0):
        """当天（或偏移若干天）的催办时刻 09:00。"""
        return (now + timedelta(days=day_offset)).replace(
            hour=cls.NAG_HOUR, minute=0, second=0, microsecond=0)

    def ensure_nags(self):
        """给「开始时间已过、仍未开始、未归档」的待办补一条催办提醒。

        不再排除当天新建的事项：用户明确要求「刚创建时开始时间就在当前时间之前，
        建好后立刻提醒」。提醒时间为今天 09:00；已经过了 09:00 就会在下一次轮询
        （或新建后的立即检查）弹出，弹过之后由 advance_nag 推到次日 09:00。
        未触发的催办只保留一条，保证每天最多弹一次。
        """
        now = datetime.now()
        now_s = self._ts(now)
        fire = self._ts(self._nag_fire_at(now))
        with self.conn() as c:
            # INSERT ... SELECT 单语句完成「查缺 + 补插」：保存待办的桥接线程和
            # 提醒轮询线程会并发调用这里，先 SELECT 再逐条 INSERT 的两步写法
            # 在并发下会各自判断「没有未触发催办」而各插一条，之后每天双弹。
            # 单条 SQL 语句在 SQLite 写锁内原子执行，天然消除这个竞态。
            # nag_count 取历史最大值：旧催办被编辑/重建删掉时次数延续，不从 0 重来。
            cur = c.execute("""INSERT INTO reminders(todo_id,fire_at,kind,nag_count)
                SELECT t.id, ?, 'nag',
                    COALESCE((SELECT MAX(r2.nag_count) FROM reminders r2
                              WHERE r2.todo_id=t.id AND r2.kind='nag'), 0)
                FROM todos t
                WHERE t.is_archived=0 AND t.status=0 AND t.in_progress=0
                  AND t.start_at IS NOT NULL AND t.start_at<>'' AND t.start_at<=?
                  AND NOT EXISTS (SELECT 1 FROM reminders r
                                  WHERE r.todo_id=t.id AND r.kind='nag' AND r.is_triggered=0)""",
                (fire, now_s))
            inserted = cur.rowcount
            # 兜底清理历史并发残留：同一待办只保留一条未触发催办（留次数最多的）
            c.execute("""DELETE FROM reminders WHERE kind='nag' AND is_triggered=0
                AND id NOT IN (SELECT MAX(id) FROM reminders
                               WHERE kind='nag' AND is_triggered=0 GROUP BY todo_id)""")
        return inserted

    def advance_nag(self, rid):
        """催办弹过一次后推到明天 09:00，保持未触发状态以便每天再弹。

        若这条催办已经被排到未来（弹出时轮询就推到了明天 09:00），保持不变：
        用户把弹窗留到次日凌晨才关闭时，按「关闭时刻的明天」再推一次会跳到
        后天，整整跳过一天的催办。
        """
        now = datetime.now()
        with self.conn() as c:
            row = c.execute("SELECT fire_at FROM reminders WHERE id=?", (rid,)).fetchone()
            fire_dt = self._nag_fire_at(now, 1)
            if row:
                cur = self._dt(row["fire_at"])
                if cur and cur > now:
                    fire_dt = cur
            c.execute("UPDATE reminders SET fire_at=?,is_triggered=0 WHERE id=?",
                      (self._ts(fire_dt), rid))

    def bump_nag(self, rid):
        """催办实际弹出一次，计数 +1（关闭/推迟不重复计数）。"""
        with self.conn() as c:
            c.execute("UPDATE reminders SET nag_count=COALESCE(nag_count,0)+1 WHERE id=?", (rid,))

    def due_reminders(self):
        now = self._ts(datetime.now())
        with self.conn() as c:
            rows = c.execute("""SELECT r.id rid, r.snooze_count, r.kind rkind,
                       COALESCE(r.nag_count,0) nag_count, t.*
                FROM reminders r JOIN todos t ON t.id=r.todo_id
                WHERE r.is_triggered=0 AND r.fire_at<=? AND t.is_archived=0
                  AND COALESCE(t.in_progress,0)=0
                ORDER BY CASE r.kind WHEN 'due' THEN 0 WHEN 'start' THEN 1 WHEN 'nag' THEN 2 ELSE 3 END,
                         r.fire_at""",
                (now,)).fetchall()
        return [dict(r) for r in rows]

    def mark_triggered(self, rid):
        with self.conn() as c:
            c.execute("UPDATE reminders SET is_triggered=1 WHERE id=?", (rid,))

    def snooze(self, rid, minutes):
        with self.conn() as c:
            row = c.execute("SELECT kind FROM reminders WHERE id=?", (rid,)).fetchone()
        # 催办提醒没有「推迟几分钟」的语义：关掉就今天不再打扰，明天 09:00 再来
        if row and row["kind"] == "nag":
            self.advance_nag(rid)
            return
        fire = self._ts(datetime.now() + timedelta(minutes=minutes))
        with self.conn() as c:
            c.execute("""UPDATE reminders SET fire_at=?,is_triggered=0,snooze_count=snooze_count+1
                WHERE id=?""", (fire, rid))

    def snooze_todo(self, tid, minutes):
        """把整条待办推迟：结束时间改成 N 分钟后，并按新时间重排提醒。

        不能走 update()：重复待办在 update 里会用重复配置重新推算起止时间，
        把这里改掉的 due_at 覆盖回去，推迟等于没生效。
        """
        due = datetime.now() + timedelta(minutes=minutes)
        with self.conn() as c:
            row = c.execute("SELECT start_at,remind_before FROM todos WHERE id=?", (tid,)).fetchone()
            if not row:
                return
            start = self._dt(row["start_at"])
            before = row["remind_before"] or 0
            # 开始时间原本就晚于新的结束时间（还没开始的未来事项）时，把它一起往后挪，
            # 否则会存出「开始 > 结束」的脏数据；已经开始的则保持开始时间不动。
            if start and start > due:
                start = due - timedelta(minutes=max(int(minutes or 0), 1))
            # 保留用户设置的「提前 N 分钟提醒」：推迟一次不应把该设置永久清零，
            # 否则后续重复系列继承到的 remind_before 也全变成 0。
            c.execute("UPDATE todos SET start_at=?,due_at=? WHERE id=?",
                      (self._ts(start), self._ts(due), tid))
            self._rebuild(c, tid, start, due, before)

# ---------------- 导出 ----------------
def filter_label(flt):
    """把归档筛选条件转成简短可读的标签，用于导出文件名与提示。"""
    if isinstance(flt, str):
        flt = {"kind": {"week": "this_week", "month": "this_month"}.get(flt, flt)}
    flt = flt or {}
    kind = flt.get("kind", "all")
    now = datetime.now()
    y = int(flt.get("year") or now.year)
    if kind == "all":
        return L("全部")
    if kind == "this_week":
        return L("本周")
    if kind == "this_month":
        return L("本月")
    if current_lang() == "en":
        if kind == "this_year":
            return str(now.year)
        if kind == "year":
            return str(y)
        if kind == "month":
            return "Month %d %d" % (int(flt.get('month') or 1), y)
        if kind == "week":
            return "Week %d %d" % (int(flt.get('week') or 1), y)
    else:
        if kind == "this_year":
            return f"{now.year}年"
        if kind == "year":
            return f"{y}年"
        if kind == "month":
            return f"{y}年{int(flt.get('month') or 1)}月"
        if kind == "week":
            return f"{y}年第{int(flt.get('week') or 1)}周"
    return L("归档")

def export_csv(items, path):
    with open(path, "w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f)
        w.writerow(export_headers())
        for t in items:
            w.writerow([t["title"], t["notes"] or "", t.get("complete_notes") or "",
                        t.get("start_at") or "", t["due_at"] or "",
                        t["completed_at"] or "", t["created_at"]])

def export_txt(items, path):
    """纯文本导出：字段用制表符分隔，便于复制到 Excel/记事本，中文不乱码。"""
    lines = ["\t".join(export_headers())]
    for t in items:
        cells = [t["title"], t["notes"] or "", t.get("complete_notes") or "",
                 t.get("start_at") or "", t["due_at"] or "",
                 t["completed_at"] or "", t["created_at"]]
        # 单元格内的换行/制表符替换为空格，保证一行一条记录
        cells = [str(c).replace("\r", " ").replace("\n", " ").replace("\t", " ") for c in cells]
        lines.append("\t".join(cells))
    with open(path, "w", encoding="utf-8-sig") as f:
        f.write("\n".join(lines))

def export_markdown(items, path):
    """Markdown 表格导出；单元格里的换行转为 <br>，竖线转义，避免破坏表格。"""
    head = export_headers()
    def cell(v):
        return str(v or "").replace("\\", "\\\\").replace("|", "\\|").replace("\r", " ").replace("\n", "<br>")
    lines = ["| " + " | ".join(head) + " |", "|" + "|".join(["---"] * len(head)) + "|"]
    for t in items:
        lines.append("| " + " | ".join(cell(t.get(k) or "") for k in
            ("title", "notes", "complete_notes", "start_at", "due_at", "completed_at", "created_at")) + " |")
    with open(path, "w", encoding="utf-8-sig") as f:
        f.write("\n".join(lines))

def export_json(items, path):
    """JSON 导出：保留完整字段与换行，便于程序化处理。"""
    keys = ("title", "notes", "complete_notes", "start_at", "due_at", "completed_at", "created_at")
    data = [{k: t.get(k) or "" for k in keys} for t in items]
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)

def export_excel(items, path):
    from openpyxl import Workbook
    from openpyxl.styles import Font, PatternFill
    wb = Workbook(); ws = wb.active; ws.title = "归档"
    ws.append(export_headers())
    for c in ws[1]:
        c.font = Font(bold=True); c.fill = PatternFill("solid", fgColor="DDEBF7")
    for t in items:
        ws.append([t["title"], t["notes"] or "", t.get("complete_notes") or "",
                   t.get("start_at") or "", t["due_at"] or "",
                   t["completed_at"] or "", t["created_at"]])
    # 公式注入防护：openpyxl 把以 = 开头的字符串按公式写入，用户标题/备注
    # "=1+1" 导出后显示 2（数据失真），=HYPERLINK/DDE 还可能触发外部请求。
    # 强制按文本存储，内容原样保留。
    for row in ws.iter_rows(min_row=2):
        for cell in row:
            if isinstance(cell.value, str) and cell.value[:1] in ("=", "+", "-", "@"):
                cell.data_type = "s"
    for i, w in enumerate([28, 40, 34, 20, 20, 20, 20], 1):
        ws.column_dimensions[chr(64 + i)].width = w
    wb.save(path)

def export_pdf(items, path):
    # PDF 依赖 reportlab，但界面只提供 Excel / TXT 两种导出，这里保留能力并给出
    # 明确的中文提示，而不是把 ModuleNotFoundError 原样抛给用户。
    try:
        from reportlab.lib.pagesizes import A4, landscape
    except ImportError:
        raise RuntimeError(L("当前版本未内置 PDF 导出组件，请改用 Excel 或 TXT 导出"))
    from reportlab.lib import colors
    from reportlab.lib.units import mm
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.cidfonts import UnicodeCIDFont
    from reportlab.platypus import SimpleDocTemplate, Table, TableStyle
    pdfmetrics.registerFont(UnicodeCIDFont("STSong-Light"))
    doc = SimpleDocTemplate(path, pagesize=landscape(A4), leftMargin=15*mm, rightMargin=15*mm)
    data = [export_headers(6)]
    for t in items:
        data.append([t["title"], (t["notes"] or "")[:50], (t.get("complete_notes") or "")[:40],
                     t.get("start_at") or "", t["due_at"] or "", t["completed_at"] or ""])
    tbl = Table(data, colWidths=[40*mm, 70*mm, 55*mm, 36*mm, 36*mm, 36*mm])
    tbl.setStyle(TableStyle([
        ("FONTNAME", (0,0), (-1,-1), "STSong-Light"),
        ("FONTSIZE", (0,0), (-1,-1), 9),
        ("BACKGROUND", (0,0), (-1,0), colors.HexColor("#DDEBF7")),
        ("GRID", (0,0), (-1,-1), 0.4, colors.HexColor("#B0B0B0")),
        ("VALIGN", (0,0), (-1,-1), "MIDDLE"),
        ("ROWBACKGROUNDS", (0,1), (-1,-1), [colors.white, colors.HexColor("#F5F5F5")]),
    ]))
    doc.build([tbl])

# ---------------- JS API ----------------
class Api:
    """暴露给前端的 JS API。

    注意：pywebview 6.x 启动时会递归扫描 js_api 的所有公开属性来生成函数清单。
    因此这里只能把依赖存成私有属性（下划线开头），否则会递归进入 app.window.native
    等 WinForms 对象，触发 pythonnet 的 AccessibilityObject.Bounds 无限递归和跨线程错误。
    """
    def __init__(self, app):
        self._app = app
        self._db = app.db

    def active(self):
        return self._db.active()

    def reorder(self, ids):
        self._db.reorder(ids)

    def archived(self, flt):
        return self._db.archived(flt)

    def archive_items(self):
        return self._db.archive_items()

    def archive_years(self):
        return self._db.archive_years()

    def get(self, tid):
        return self._db.get(tid)

    def save(self, data):
        try:
            start = due = None
            if data.get("start_at"):
                start = self._db._ensure_dt(data["start_at"])
                if start is None:
                    return L("开始时间格式无效，应为 年-月-日 时:分")
                data["start_at"] = start
            if data.get("due_at"):
                due = self._db._ensure_dt(data["due_at"])
                if due is None:
                    return L("结束时间格式无效，应为 年-月-日 时:分")
                data["due_at"] = due
            if start and due and due < start:
                return L("结束时间不能早于开始时间")
            if data.get("id"):
                tid = data["id"]
                self._db.update(data)
            else:
                tid = self._db.add(data)
            # 开始时间已过的待办要立刻催办一次，不能等 10 秒后的常规轮询
            self._db.ensure_nags()
            self._app.kick_reminders()
            # 返回真实落库的起止时间：重复待办的首条时间由配置推算，会覆盖前端
            # 隐藏时间行里的默认日期；前端要用真实时间判断「保存后当前视图能否
            # 看到这条」，否则自动切视图失效，用户以为没保存上。
            row = self._db.get(tid) or {}
            return {"start_at": row.get("start_at"), "due_at": row.get("due_at")}
        except Exception as e:
            return str(e)

    def complete(self, tid, notes=""):
        try:
            self._db.complete(tid, notes)
        except Exception as e:
            # 完成是用户最核心的操作，异常要落到日志和返回值里，不能让前端弹窗卡住不关
            _log("完成待办失败（%s）：%s" % (tid, e))
            return L("完成失败：") + str(e)
        # 丢弃队列里同一条待办还没弹出的其它提醒（开始 + 结束同轮到期、催办等）。
        # 否则刚在浮窗点完「确认完成」关掉，队列里残留的同一条旧提醒会立刻再弹一次，
        # 看起来就像「点完成又弹出一模一样的弹窗」（每天重复的待办尤其明显）。
        try:
            self._app.drop_queued_reminders(tid)
        except Exception as e:
            _log("丢弃已完成待办的排队提醒失败：%s" % e)
        # 从桌面提醒浮窗点「确认完成」时，主窗口列表看不到任何变化（不会重新渲染），
        # 看起来就像「完成了却不归档」，所以完成后主动让主窗口刷新一次
        self._refresh_main()
        return None

    def _refresh_main(self):
        """通知主窗口重新渲染列表（提醒浮窗里的操作改的是同一份数据）。

        不能在当前调用栈里直接 evaluate_js：这次调用本身还挂在 JS 桥接上，
        同步回调主窗口的脚本容易和主线程互相等待（界面卡住），
        所以交给后台线程延迟一点再刷。
        """
        t = threading.Timer(0.08, self._refresh_main_now)
        t.daemon = True
        t.start()

    def _refresh_main_now(self):
        try:
            if self._app.window:
                self._app.window.evaluate_js(
                    "window.reminderRefresh && window.reminderRefresh()")
        except Exception as e:
            _log("刷新主窗口失败：%s" % e)

    def update_complete_notes(self, tid, notes=""):
        self._db.update_complete_notes(tid, notes)

    def set_in_progress(self, tid, value=True, rid=None):
        self._db.set_in_progress(tid, value, rid)
        if value:
            # 队列里可能还压着同一条待办的其它提醒（开始/结束提醒同一轮到期），一并丢掉
            try:
                self._app.drop_queued_reminders(tid)
            except Exception as e:
                _log("丢弃队列提醒失败：%s" % e)
        # 同理：提醒浮窗里点「进行中」，主窗口要立刻看到状态变化
        self._refresh_main()

    def delete(self, tid):
        self._db.delete(tid)

    def delete_many(self, ids):
        return self._db.delete_many(ids)

    def restore(self, tid):
        return self._db.restore(tid)

    def snooze_todo(self, tid, minutes):
        self._db.snooze_todo(tid, minutes)

    def snooze(self, rid, minutes):
        self._db.snooze(rid, minutes)

    def snooze_many(self, rids, minutes):
        """摘要窗点「稍后处理」：整批推迟，避免关掉摘要就等于丢掉这些提醒。"""
        n = 0
        for rid in rids or []:
            try:
                self._db.snooze(rid, minutes)
                n += 1
            except Exception as e:
                _log("批量推迟提醒失败 rid=%s: %s" % (rid, e))
        return n

    def mark_triggered(self, rid):
        self._db.mark_triggered(rid)

    # ---- 自绘标题栏：主窗口控制 ----
    def _win_hwnd(self):
        try:
            if not self._app.window:
                return None
            return int(self._app.window.native.Handle.ToInt64())
        except Exception:
            try:
                u = ctypes.windll.user32
                u.FindWindowW.restype = ctypes.c_void_p
                return u.FindWindowW(None, APP_NAME)
            except Exception:
                return None

    def win_minimize(self):
        try:
            hwnd = self._win_hwnd()
            if hwnd:
                ctypes.windll.user32.ShowWindow(ctypes.c_void_p(hwnd), 6)  # SW_MINIMIZE
            elif self._app.window:
                self._app.window.minimize()
        except Exception as e:
            _log("最小化失败: %s" % e)

    def win_toggle_max(self):
        """最大化/还原切换，返回切换后是否处于最大化（用 Win32 同步执行）。"""
        try:
            hwnd = self._win_hwnd()
            if not hwnd:
                return False
            u = ctypes.windll.user32
            u.IsZoomed.restype = ctypes.c_int
            u.IsZoomed.argtypes = [ctypes.c_void_p]
            was_max = bool(u.IsZoomed(ctypes.c_void_p(hwnd)))
            # 最大化前按当前显示器重算工作区，任务栏在上/下/左/右都不会被遮住
            if not was_max:
                apply_maximized_bounds(self._app.window)
            u.ShowWindow(ctypes.c_void_p(hwnd), 9 if was_max else 3)  # SW_RESTORE / SW_MAXIMIZE
            # SW_MAXIMIZE 会把窗口提到最前，顺手确认它没被塞进置顶层
            clear_topmost(hwnd, "最大化切换")
            # 立刻切窗口圆角（不等后台监听那一轮），最大化不留圆弧、还原恢复圆角
            sync_window_corner(hwnd)
            if not was_max:
                # 系统偶尔不认 MaximizedBounds（例如刚换过任务栏位置），兜底摆正
                fit_maximized_window(self._app.window)
            return not was_max
        except Exception as e:
            _log("最大化切换失败: %s" % e)
            return False

    def win_start_drag(self):
        """最大化状态下的标题栏拖动：还原窗口并让窗口跟着光标走。

        不走 pywebview 的「JS 每帧调 move」：那样每一帧都在改一个已最大化窗口的位置，
        和后台「把窗口摆到工作区」互相抢，肉眼就是整屏连续闪烁。这里改成后台线程用
        物理坐标轮询光标 + SetWindowPos（此时窗口已经还原成浮动窗口，只是平移，
        不会再触发最大化/还原动画）。只按不拖（位移 < 4px）时不动窗口，相当于单击。
        """
        hwnd = self._win_hwnd()
        if not hwnd:
            return False
        if _DRAG_STATE.get("active"):
            return True
        _DRAG_STATE["active"] = True
        threading.Thread(target=self._drag_loop, args=(hwnd,),
                         name="win-drag", daemon=True).start()
        return True

    def _drag_loop(self, hwnd):
        u = ctypes.windll.user32
        h = ctypes.c_void_p(hwnd)
        pt = ctypes.wintypes.POINT()
        try:
            u.GetCursorPos(ctypes.byref(pt))
            sx, sy = pt.x, pt.y
            # 先等真正拖起来（位移超过 4px）再还原窗口，避免单击标题栏就把窗口还原
            moved = False
            for _ in range(120):  # 最多等 1.2 秒
                if not (u.GetAsyncKeyState(0x01) & 0x8000):
                    return  # 左键已松开：只是点了一下，不改变窗口状态
                u.GetCursorPos(ctypes.byref(pt))
                if abs(pt.x - sx) > 4 or abs(pt.y - sy) > 4:
                    moved = True
                    break
                time.sleep(0.01)
            if not moved:
                return
            # 记下按下点在整块屏幕里的相对位置：最大化窗口铺满工作区，
            # 还原后用同一个比例在浮动窗口上取抓取点，窗口才像「跟着手上的点走」
            area = _monitor_work_area(hwnd) or (0, 0, 1, 1)
            rx = (sx - area[0]) / max(area[2], 1)
            rx = min(max(rx, 0.0), 1.0)
            set_window_transitions_disabled(hwnd, True)
            u.ShowWindow(h, 9)  # SW_RESTORE：最大化 -> 浮动窗口
            clear_topmost(hwnd, "拖动还原")
            for _ in range(30):  # 等还原真正生效，否则读到的还是最大化时的矩形
                if not u.IsZoomed(h):
                    break
                time.sleep(0.01)
            # 拖动还原不走原生缩放动画，窗口直接跟手走
            set_window_transitions_disabled(hwnd, False)
            time.sleep(0.02)
            r = _win_rect(hwnd)
            grab_x = min(max(int(rx * r[2]), 0), max(r[2] - 1, 0))
            # 纵向抓取点收在标题栏内（标题栏 36 CSS px，按 DPI 换算），
            # 否则从最大化状态按下时抓取点可能落在还原后窗口的上边缘之外
            try:
                dpi = u.GetDpiForWindow(h) or 96
            except Exception:
                dpi = 96
            tb_h = max(int(36 * dpi / 96), 12)
            grab_y = tb_h // 2
            while self._app.running:
                if not (u.GetAsyncKeyState(0x01) & 0x8000):
                    break
                if not u.IsWindow(hwnd):
                    break
                u.GetCursorPos(ctypes.byref(pt))
                u.SetWindowPos(h, None, pt.x - grab_x, pt.y - grab_y, 0, 0,
                               0x0001 | 0x0004 | 0x0010)  # NOSIZE | NOZORDER | NOACTIVATE
                time.sleep(0.012)
        except Exception as e:
            _log(f"拖动窗口失败: {e}")
        finally:
            _DRAG_STATE["active"] = False
            # 拖动结束后把新位置记下来，下次启动原样还原
            save_window_rect(hwnd)

    def win_start_resize(self, edge):
        """八向缩放：按下角落或边缘热区后由后台线程轮询光标改窗口大小。

        frameless 窗口没有系统边框可拖，所以这条路径自己算新矩形。最小尺寸与
        create_window 的 min_size 保持一致（都是屏幕工作区的 2/3），按窗口所在
        显示器的工作区换算成物理像素后夹住，拖到最小也不会把界面挤坏。
        """
        hwnd = self._win_hwnd()
        if not hwnd:
            _log("缩放：找不到窗口句柄")
            return False
        if edge not in ("nw", "ne", "sw", "se", "n", "s", "w", "e"):
            return False
        if _DRAG_STATE.get("active") or _RESIZE_STATE.get("active"):
            _log(f"缩放：已有操作在进行 edge={edge} drag={_DRAG_STATE} resize={_RESIZE_STATE}")
            return True
        _RESIZE_STATE["active"] = True
        _log(f"缩放开始 edge={edge} hwnd={hwnd} rect={_win_rect(hwnd)}")
        threading.Thread(target=self._resize_loop, args=(hwnd, edge),
                         name="win-resize", daemon=True).start()
        return True

    def _resize_loop(self, hwnd, edge):
        """按「按下点 → 当前光标」的位移改窗口矩形，未被拖动的边固定不动。"""
        u = ctypes.windll.user32
        h = ctypes.c_void_p(hwnd)
        pt = ctypes.wintypes.POINT()
        try:
            u.GetCursorPos(ctypes.byref(pt))
            sx, sy = pt.x, pt.y
            x0, y0, w0, h0 = _win_rect(hwnd)
            try:
                dpi = u.GetDpiForWindow(h) or 96
            except Exception:
                dpi = 96
            # 最小尺寸 = 窗口所在那块屏工作区的 2/3（物理像素）；取不到工作区时
            # 退回主屏算出的 MIN_WIN_W/H 按 DPI 换算
            wa = _monitor_work_area(hwnd)
            if wa:
                min_w, min_h = wa[2] * 2 // 3, wa[3] * 2 // 3
            else:
                min_w = max(int(MIN_WIN_W * dpi / 96), 320)
                min_h = max(int(MIN_WIN_H * dpi / 96), 240)
            while self._app.running:
                if not (u.GetAsyncKeyState(0x01) & 0x8000):
                    break
                if not u.IsWindow(hwnd):
                    break
                u.GetCursorPos(ctypes.byref(pt))
                dx, dy = pt.x - sx, pt.y - sy
                nx, ny, nw, nh = _resize_rect(edge, (x0, y0, w0, h0), dx, dy, min_w, min_h)
                u.SetWindowPos(h, None, nx, ny, nw, nh,
                               0x0004 | 0x0010)      # NOZORDER | NOACTIVATE
                time.sleep(0.008)
        except Exception as e:
            _log(f"缩放窗口失败: {e}")
        finally:
            _RESIZE_STATE["active"] = False
            # 缩放结束后把新尺寸记下来，下次启动原样还原
            save_window_rect(hwnd)

    def win_is_max(self):
        try:
            hwnd = self._win_hwnd()
            if not hwnd:
                return False
            u = ctypes.windll.user32
            u.IsZoomed.restype = ctypes.c_int
            u.IsZoomed.argtypes = [ctypes.c_void_p]
            return bool(u.IsZoomed(ctypes.c_void_p(hwnd)))
        except Exception:
            return False

    def win_close(self):
        """关闭主窗口：发 WM_CLOSE 走原生关闭流程，触发 closing 回调（默认隐藏到托盘）。"""
        try:
            hwnd = self._win_hwnd()
            if hwnd:
                ctypes.windll.user32.PostMessageW(ctypes.c_void_p(hwnd), 0x0010, 0, 0)  # WM_CLOSE
            elif self._app.window:
                self._app.window.destroy()
        except Exception as e:
            _log("关闭窗口失败: %s" % e)

    def _remind_hwnd(self):
        try:
            if not self._app.remind_win:
                return None
            return int(self._app.remind_win.native.Handle.ToInt64())
        except Exception:
            try:
                u = ctypes.windll.user32
                u.FindWindowW.restype = ctypes.c_void_p
                return u.FindWindowW(None, "待办提醒")
            except Exception:
                return None

    def remind_start_drag(self):
        """按住提醒浮窗顶部拖动：无边框小窗没有系统标题栏，WebView2 也不支持
        -webkit-app-region:drag，这里由后台线程按顶点偏移用 SetWindowPos 平移窗口。
        只移动不改大小，窗口左上角锚点（resize_reminder 的 NORTH|WEST）保持不变。"""
        try:
            hwnd = self._remind_hwnd()
            if not hwnd:
                return False
            if _REMIND_DRAG_STATE.get("active"):
                return True
            _REMIND_DRAG_STATE["active"] = True
            threading.Thread(target=self._remind_drag_loop, args=(hwnd,),
                             name="remind-drag", daemon=True).start()
            return True
        except Exception as e:
            _REMIND_DRAG_STATE["active"] = False
            _log(f"提醒窗拖动启动失败: {e}")
            return False

    def _remind_drag_loop(self, hwnd):
        u = ctypes.windll.user32
        h = ctypes.c_void_p(hwnd)
        pt = ctypes.wintypes.POINT()
        try:
            u.GetCursorPos(ctypes.byref(pt))
            sx, sy = pt.x, pt.y
            r = _win_rect(hwnd)
            # 记下按下点在窗口里的偏移，拖动时保持这个偏移，窗口才跟手不会跳
            grab_x, grab_y = sx - r[0], sy - r[1]
            while self._app.running:
                if not (u.GetAsyncKeyState(0x01) & 0x8000):
                    break
                if not u.IsWindow(hwnd) or not u.IsWindowVisible(h):
                    break
                u.GetCursorPos(ctypes.byref(pt))
                u.SetWindowPos(h, None, pt.x - grab_x, pt.y - grab_y, 0, 0,
                               0x0001 | 0x0004 | 0x0010)  # NOSIZE | NOZORDER | NOACTIVATE
                time.sleep(0.012)
        except Exception as e:
            _log(f"拖动提醒窗失败: {e}")
        finally:
            _REMIND_DRAG_STATE["active"] = False

    def hide_reminder(self):
        """隐藏桌面提醒浮窗（提醒页内按钮调用），随后显示排队中的下一条。"""
        _log("隐藏提醒窗（来自提醒页）")
        try:
            with self._app._reminder_win_lock:
                # 先清标记再隐藏：并发的 resize_reminder 拿到锁时已经知道窗口该藏起来，
                # 不会再把窗口重新显示出来；同时清掉兜底显示标记，防止 0.5 秒后又被显示
                self._app._reminder_visible = False
                self._app._pending_show = False
                self._app._reminder_token = ""
                if self._app.remind_win:
                    self._app.remind_win.hide()
        except Exception as e:
            _log("隐藏提醒窗失败: %s" % e)
        try:
            self._app.reminder_done()
        except Exception as e:
            _log("切换到下一条提醒失败: %s" % e)

    def resize_reminder(self, height, token=""):
        """调整桌面提醒浮窗高度（内容长短变化时由页面量高后调用，左上角固定）。

        页面那边已经按屏幕可用高度做过一次上限收口，这里只做兜底，
        避免异常值把窗口拉到屏幕外或缩成一条线。token 用来丢掉上一条提醒
        迟到的量高回调（避免旧回调把下一条或已关闭的窗口重新顶出来）。
        """
        try:
            if self._app.remind_win:
                from webview.window import FixPoint
                h = max(160, min(int(height), 1400))
                with self._app._reminder_win_lock:
                    live_token = getattr(self._app, "_reminder_token", "")
                    if token and live_token and token != live_token:
                        return
                    if getattr(self._app, "_pending_show", False):
                        self._app._show_reminder_locked(h)
                    elif not getattr(self._app, "_reminder_visible", False):
                        # 窗口已隐藏：直接跳过 resize。
                        # 坑：pywebview 的 resize() 内部用 SetWindowPos(..., SWP_SHOWWINDOW)，
                        # 会把刚隐藏的窗口重新「顶」出来。点「确认完成」后 hide_reminder 先隐藏窗口，
                        # 紧接着页面把完成情况输入框收起触发 ResizeObserver → autosize → 这里量高；
                        # 老做法是 resize 之后再 hide，窗口会「显一下又藏回去」，肉眼就是一次闪屏。
                        # 隐藏期间高度无需同步：下一条提醒显示前会重新渲染并量高（_show_reminder_locked）。
                        return
                    else:
                        self._app.remind_win.resize(400, h, FixPoint.NORTH | FixPoint.WEST)
        except Exception as e:
            _log("调整提醒窗高度失败: %s" % e)

    def open_url(self, url):
        """用系统默认浏览器打开外部链接（备注/完成情况里的超链接）。"""
        try:
            url = (url or "").strip()
            if not url:
                return False
            # 只允许常见网页协议，避免误触发本地文件或其它 scheme
            low = url.lower()
            if not (low.startswith("http://") or low.startswith("https://")):
                if low.startswith("www."):
                    url = "https://" + url
                else:
                    return False
            webbrowser.open(url)
            return True
        except Exception as e:
            _log("打开链接失败: %s" % e)
            return False

    def get_setting(self, key):
        return load_settings().get(key)

    def set_setting(self, key, value):
        update_settings(lambda s: s.__setitem__(key, value))

    def set_dnd(self, enabled, start, end):
        """保存免打扰设置并回显归一化后的值；非法时间回落到默认值。"""
        def apply(s):
            s["dnd_enabled"] = bool(enabled)
            s["dnd_start"] = _norm_hhmm(start, DND_DEFAULT_START)
            s["dnd_end"] = _norm_hhmm(end, DND_DEFAULT_END)
        # 归一化结果需要回显，直接在锁内取一次最终值
        out = {}
        def apply_and_capture(s):
            apply(s)
            out.update(s)
        update_settings(apply_and_capture)
        return {"enabled": out["dnd_enabled"], "start": out["dnd_start"], "end": out["dnd_end"]}

    def play_test_sound(self):
        """设置页的「试听」按钮：不受提醒开关影响，点了就一定响一次。"""
        play_chime()
        return True

    # ---- 托盘右键菜单 ----
    def tray_summary(self):
        rows = self._db.active()
        now = datetime.now()
        today = now.strftime("%Y-%m-%d")
        now_s = self._db._ts(now)
        n_today = 0
        for t in rows:
            # 与主界面「今天」视图同口径：按 [开始日, 结束日] 与今天是否相交判断，
            # 跨天事项（昨天开始、明天结束）今天也要计入；逾期未完成的照旧带出。
            s = (t.get("start_at") or "")[:10]
            d = (t.get("due_at") or "")[:10]
            if (not s or s <= today) and (not d or d >= today):
                n_today += 1
            elif (t.get("status") or 0) == 0 and t.get("due_at") and t["due_at"] < now_s:
                n_today += 1
        # theme 一起返回：菜单窗口常驻隐藏，靠这次刷新同步应用主题，
        # 避免系统深色但应用设成浅色时菜单配色对不上
        return {"active": len(rows), "today": n_today,
                "theme": resolved_theme(), "lang": current_lang()}

    def tray_action(self, action):
        self._app.hide_tray_menu()
        if action == "show":
            self._app._tray_show()
        elif action == "new":
            self._app._tray_new()
        elif action == "settings":
            self._app._tray_settings()
        elif action == "quit":
            self._app._tray_quit()
        return True

    # ---- 全局快捷键 ----
    def get_hotkeys(self):
        """返回两项快捷键的当前设置与注册状态，供设置页展示。"""
        s = load_settings()
        status = self._app.hotkey_status()
        out = {"platform_ok": sys.platform == "win32"}
        for action, label in HOTKEY_LABELS.items():
            saved, _ = normalize_hotkey(s.get("hotkey_" + action) or DEFAULT_HOTKEYS[action])
            saved = saved or DEFAULT_HOTKEYS[action]
            st = status.get(action) or {}
            out[action] = {
                "label": L(label),
                "combo": saved,
                "default": DEFAULT_HOTKEYS[action],
                # ok 表示这条设置当前真的注册上了（被别的程序占用时为 False）
                "ok": bool(st.get("ok", True)),
                "error": st.get("error", ""),
            }
        return out

    def set_hotkey(self, action, combo):
        """改一项全局快捷键：校验 → 存盘 → 重新注册；注册失败则回滚。"""
        if action not in DEFAULT_HOTKEYS:
            return {"ok": False, "error": L("未知的快捷键项"), "combo": combo}
        norm, err = normalize_hotkey(combo)
        if err:
            return {"ok": False, "error": err, "combo": combo}
        s = load_settings()
        other = "toggle" if action == "new" else "new"
        other_norm, _ = normalize_hotkey(s.get("hotkey_" + other) or DEFAULT_HOTKEYS[other])
        if norm == (other_norm or DEFAULT_HOTKEYS[other]):
            return {"ok": False, "error": L("与「") + L(HOTKEY_LABELS[other]) + L("」的快捷键重复"),
                    "combo": norm}
        prev = s.get("hotkey_" + action) or DEFAULT_HOTKEYS[action]
        def set_key(x, val):
            x["hotkey_" + action] = val
        update_settings(lambda x: set_key(x, norm))
        st = self._app.reload_hotkeys().get(action) or {}
        if st.get("ok"):
            return {"ok": True, "combo": norm, "error": ""}
        # 注册不上（被占用/系统保留）：回滚设置并恢复原来的注册，避免设置页显示成功却按不出来
        update_settings(lambda x: set_key(x, prev))
        self._app.reload_hotkeys()
        return {"ok": False, "combo": prev,
                "error": st.get("error") or L("该组合可能被其他程序占用")}

    def reset_hotkeys(self):
        """两项快捷键一起恢复默认。"""
        def apply(x):
            for action, combo in DEFAULT_HOTKEYS.items():
                x["hotkey_" + action] = combo
        update_settings(apply)
        st = self._app.reload_hotkeys()
        bad = [L(HOTKEY_LABELS[a]) for a, v in st.items() if not v.get("ok")]
        return {"ok": not bad, "hotkeys": self.get_hotkeys(),
                "error": (L("以下快捷键未能注册：") + "、".join(bad)) if bad else ""}

    def get_autostart(self):
        return is_autostart()

    def toggle_autostart(self):
        new = not is_autostart()
        if not set_autostart(new):
            # 注册表写入失败（组策略/安全软件拦截）时返回真实状态，
            # 不能向界面报假成功
            _log("开机自启切换失败：注册表写入被拒绝")
            return is_autostart()
        return new

    def db_path(self):
        return DB_PATH

    def app_version(self):
        """界面「关于」显示的版本号：与 exe 文件属性同源（version.py）。"""
        return APP_VERSION

    # ---- 手动更新 / 版本检测 ----
    def update_info(self):
        return update_info()

    def check_update(self):
        r = check_update()
        try:
            if r.get("ok") and r.get("available"):
                _UPDATE_NOTIFIED.add(str(r.get("latest") or ""))
        except Exception:
            pass
        return r

    def dismiss_update(self, version):
        return dismiss_update(version)

    def restore_update_notice(self):
        return restore_update_notice()

    def consume_whats_new(self):
        return consume_whats_new()

    def set_auto_check_update(self, enabled):
        enabled = bool(enabled)
        update_settings(lambda s: s.__setitem__("auto_check_update", enabled))
        if enabled:
            try:
                self._app.kick_update_check()
            except Exception:
                pass
        return enabled

    def install_update(self):
        return install_update()

    def rollback_update(self):
        return rollback_update()

    def consume_update_status(self):
        return consume_update_status()

    def update_progress(self):
        return dict(_UPDATE_PROGRESS)

    def quit_for_update(self):
        """更新器已就位后退出本进程；延时一点让前端拿到这次调用的返回值。"""
        threading.Timer(1.0, self._app._tray_quit).start()
        return True

    def _choose_open_path(self):
        """打开文件对话框选择备份文件（UI 线程）。"""
        window = webview.windows[0]
        def show():
            return window.create_file_dialog(
                webview.OPEN_DIALOG, allow_multiple=False,
                file_types=(L("数据库文件 (*.db)"), L("所有文件 (*.*)")))
        try:
            native = window.native
            if native.InvokeRequired:
                from System import Func, Object
                return native.Invoke(Func[Object](show))
        except Exception as e:
            _log(f"打开文件对话框 UI 线程调度失败，回退直接调用: {e}")
        return show()

    def backup(self):
        """把当前数据库另存为用户指定位置的 .db 文件。"""
        result = self._choose_save_path('db', '', prefix='RemindMe备份')
        if not result:
            return {"ok": False, "msg": L("已取消")}
        path = result if isinstance(result, str) else result[0]
        if not str(path).lower().endswith('.db'):
            path = str(path) + '.db'
        try:
            backup_db_to_file(path)
            return {"ok": True, "msg": L("已备份到 ") + str(path)}
        except Exception as e:
            return {"ok": False, "msg": str(e)}

    @staticmethod
    def _normalize_dir(path):
        """把选择框可能返回的数组/.NET 集合统一成单个路径字符串。"""
        if not path:
            return ""
        if isinstance(path, str):
            return path
        # pywebview 的文件夹选择经 .NET Invoke 返回时可能是 tuple/list
        try:
            first = path[0]
            return first if isinstance(first, str) else str(first)
        except Exception:
            return str(path)

    def choose_backup_dir(self):
        """弹出文件夹选择框，返回选中的目录；取消返回空串。

        注意：用户点「取消」/关掉对话框时 create_file_dialog 返回 None，
        这跟「对话框根本没能弹出来」返回值一样。所以回退重试只能看
        「是否真的调用过对话框」，不能看返回值是不是 None，
        否则取消之后会再弹一次（用户报的 bug）。
        """
        window = webview.windows[0]
        state = {"shown": False}

        def show():
            # 先置位再调用：万一对话框内部抛异常，也算已经弹过，不再重试
            state["shown"] = True
            try:
                return window.create_file_dialog(webview.FOLDER_DIALOG, allow_multiple=False)
            except Exception as e:
                _log(f"选择备份目录对话框异常: {e}")
                return None

        result = None
        dispatched = False
        try:
            native = window.native
            if native.InvokeRequired:
                from System import Func, Object
                result = native.Invoke(Func[Object](show))
            else:
                result = show()
            dispatched = True
        except Exception as e:
            _log(f"选择备份目录 UI 线程调度失败: {e}")
        if not dispatched and not state["shown"]:
            try:
                result = show()
            except Exception as e:
                _log(f"选择备份目录失败: {e}")
                return ""
        return self._normalize_dir(result)

    def set_backup_dir(self, path):
        d = self._normalize_dir(path)
        update_settings(lambda s: s.__setitem__("backup_dir", d))

    def open_backup_dir(self):
        """设置页「打开」按钮：用资源管理器打开当前自动备份目录。"""
        s = load_settings()
        d = self._normalize_dir(s.get("backup_dir", ""))
        if not d or not os.path.isdir(d):
            return {"ok": False, "msg": L("备份目录还不存在，先开启自动备份或选择目录")}
        try:
            os.startfile(d)
            return {"ok": True, "msg": ""}
        except Exception as e:
            return {"ok": False, "msg": L("打开目录失败：") + str(e)}

    def set_auto_backup(self, enabled):
        enabled = bool(enabled)
        update_settings(lambda s: s.__setitem__("auto_backup", enabled))
        return enabled

    def set_backup_keep(self, days):
        """设置备份保留时长：7 ~ 180 天，越界自动收敛。返回生效的天数。"""
        value = clamp_backup_keep_days(days)
        def apply(s):
            s["backup_keep_days"] = value
            backup_dir = self._normalize_dir(s.get("backup_dir", ""))
            if s.get("auto_backup") and backup_dir and os.path.isdir(backup_dir):
                self._prune_backups(backup_dir, value)
                s["backup_prune_day"] = datetime.now().strftime("%Y-%m-%d")
        update_settings(apply)
        return value

    def get_backup_info(self):
        """返回自动备份状态：是否开启、目录、保留时长、上次备份时间、已有份数。"""
        s = load_settings()
        keep = clamp_backup_keep_days(s.get("backup_keep_days", s.get("backup_interval_days")))
        last = parse_backup_stamp(s.get("last_backup"))
        now = datetime.now()
        # 固定每小时一份：本小时还没备份过（刚开机 / 刚开启）就马上补，此时不报「下次」时间
        due = (last is None) or (last.strftime("%Y%m%d_%H") != now.strftime("%Y%m%d_%H"))
        nxt = None
        if last and not due:
            nxt = (last + timedelta(hours=1)).replace(minute=0, second=0, microsecond=0)
        backup_dir = self._normalize_dir(s.get("backup_dir", ""))
        dir_exists = bool(backup_dir and os.path.isdir(backup_dir))
        files = self._list_backups(backup_dir)
        return {
            "enabled": bool(s.get("auto_backup", False)),
            "dir": backup_dir,
            "dir_exists": dir_exists,
            "last": last.strftime("%Y-%m-%d %H:%M") if last else "",
            "keep": keep,
            "due": due,
            "next": nxt.strftime("%Y-%m-%d %H:%M") if nxt else "",
            "count": len(files),
            "oldest": files[0][0].strftime("%Y-%m-%d %H:%M") if files else "",
            "keep_min": BACKUP_KEEP_MIN,
            "keep_max": BACKUP_KEEP_MAX,
        }

    @staticmethod
    def _list_backups(backup_dir):
        """列出目录里的自动备份文件，按时间升序返回 [(时间, 路径), ...]。"""
        out = []
        if not backup_dir or not os.path.isdir(backup_dir):
            return out
        try:
            for name in os.listdir(backup_dir):
                ts = backup_file_time(name)
                if ts:
                    out.append((ts, os.path.join(backup_dir, name)))
        except OSError as e:
            _log(f"读取备份目录失败：{e}")
        out.sort(key=lambda it: it[0])
        return out

    def _prune_backups(self, backup_dir, keep_days):
        """删除超过保留时长的自动备份，返回删除数量。
        只动文件名匹配 RemindMe备份_YYYYMMDD_HHMM.db 的文件，用户自己放进去的
        其它文件（包括手动备份改名后的）一律不碰。"""
        cutoff = datetime.now() - timedelta(days=keep_days)
        removed = 0
        for ts, path in self._list_backups(backup_dir):
            if ts >= cutoff:
                continue
            try:
                os.remove(path)
                removed += 1
            except OSError as e:
                _log(f"删除过期备份失败 {path}: {e}")
        if removed:
            _log(f"已清理 {removed} 份超过 {keep_days} 天的备份")
        return removed

    def prune_backups_daily(self):
        """备份保留：每天检测一次，删除超过保留时长的旧备份。

        由 auto_backup_loop 每 60 秒调用，用 settings.json 的 backup_prune_day
        （YYYY-MM-DD）保证一天只跑一次；程序关着的那几天，下次启动后 1 分钟内会补一次。
        只有真的跨天才会去列目录，不会每小时备份时都扫一遍。
        """
        s = load_settings()
        if not s.get("auto_backup"):
            return 0
        backup_dir = self._normalize_dir(s.get("backup_dir", ""))
        if not backup_dir or not os.path.isdir(backup_dir):
            return 0
        today = datetime.now().strftime("%Y-%m-%d")
        if s.get("backup_prune_day") == today:
            return 0
        keep = clamp_backup_keep_days(s.get("backup_keep_days", s.get("backup_interval_days")))
        removed = self._prune_backups(backup_dir, keep)
        # 无论这次删掉几份都记为「今天已检查」，避免目录不可写时每 60 秒重试刷日志
        def mark(x):
            x["backup_prune_day"] = today
        update_settings(mark)
        _log(f"每日清理备份：保留 {keep} 天，删除 {removed} 份")
        return removed

    def auto_backup_tick(self):
        """每小时备份一次：由定时线程每 60 秒调用。
        同一小时只备一份（按 last_backup 的小时判断）；没成功时同一小时不再重试，
        避免目录不可写时每 60 秒刷日志。过期备份的清理走 prune_backups_daily（每天一次）。"""
        s = load_settings()
        if not s.get("auto_backup"):
            return
        backup_dir = self._normalize_dir(s.get("backup_dir", ""))
        if not backup_dir or not os.path.isdir(backup_dir):
            _log(f"自动备份跳过：目录无效 ({backup_dir})")
            return
        # 顺手把旧格式（数组）的目录规整成字符串，避免每次都走兼容分支
        if s.get("backup_dir") != backup_dir:
            d = backup_dir
            update_settings(lambda x: x.__setitem__("backup_dir", d))
        now = datetime.now()
        hour_stamp = now.strftime("%Y%m%d_%H")
        last = parse_backup_stamp(s.get("last_backup"))
        if last and last.strftime("%Y%m%d_%H") == hour_stamp:
            return  # 本小时已经备份过
        if s.get("backup_last_try") == hour_stamp:
            return  # 本小时已尝试过（失败时不要每分钟重试）
        # 标记本小时已尝试与读取状态在同一把锁里完成，避免和界面线程互相覆盖
        claimed = {}
        def claim(x):
            if x.get("backup_last_try") == hour_stamp:
                return
            x["backup_last_try"] = hour_stamp
            claimed["ok"] = True
        update_settings(claim)
        if not claimed.get("ok"):
            return
        try:
            path = os.path.join(backup_dir, f"RemindMe备份_{now:%Y%m%d_%H%M}.db")
            backup_db_to_file(path)
            last_text = now.strftime("%Y-%m-%d %H:%M")
            def mark_done(x):
                x["last_backup"] = last_text
            update_settings(mark_done)
            _log(f"自动备份成功：{path}")
        except Exception as e:
            _log(f"自动备份失败：{e}")

    def restore_data(self):
        """从用户选择的 .db 备份恢复；恢复前先把当前库另存为 .bak。
        注意：不能命名为 restore，否则会覆盖上面的归档恢复 restore(tid)。"""
        result = self._choose_open_path()
        if not result:
            return {"ok": False, "msg": L("已取消")}
        path = result if isinstance(result, str) else result[0]
        try:
            # 恢复期间暂停常规提醒轮询，避免旧提醒在新库上弹出或写入提示状态
            with self._app._poll_lock:
                # 先备份当前库（用 SQLite backup API，不能直接拷贝正在使用的文件）
                try:
                    backup_db_to_file(DB_PATH + '.bak')
                except Exception as e:
                    _log("恢复前备份当前库失败：%s" % e)
                ok, err_key = restore_db_from_file(path)
                if not ok:
                    return {"ok": False, "msg": L(err_key)}
                # 触发迁移，兼容旧备份缺少的新字段
                self._db = Database(DB_PATH)
                # 后台线程（提醒循环等）拿的是 app.db，这里一起换掉，
                # 免得恢复后新提醒还按旧连接去读
                self._app.db = self._db
                # 恢复进来的备份里可能带着大量「当时未完成」的过期开始/结束提醒，
                # 下一轮轮询会全部到期逐条弹窗。这些是历史时刻的提醒，恢复后一律
                # 标记已触发；未完成事项的每日催办仍会由 ensure_nags 正常补上。
                with self._db.conn() as c:
                    c.execute("""UPDATE reminders SET is_triggered=1
                        WHERE is_triggered=0 AND kind<>'nag' AND fire_at<=?""",
                              (self._db._ts(datetime.now()),))
            # 清空旧提醒队列、关闭正在显示的提醒窗，避免旧库的提醒残留
            self._app.reset_after_restore()
            return {"ok": True, "msg": L("备份已恢复，界面将重新加载")}
        except Exception as e:
            return {"ok": False, "msg": str(e)}

    def _choose_save_path(self, ext, label=None, prefix="RemindMe归档"):
        """文件对话框必须在 UI 线程打开；JS API 默认在桥接线程执行。"""
        window = webview.windows[0]
        label = label or L("全部")
        safe = "".join(ch for ch in label if ch not in '\\/:*?"<>|')
        all_types = {
            'xlsx': L('Excel 文件 (*.xlsx)'),
            'csv': L('CSV 文件 (*.csv)'),
            'txt': L('TXT 文件 (*.txt)'),
            'md': L('Markdown 文件 (*.md)'),
            'json': L('JSON 文件 (*.json)'),
            'pdf': L('PDF 文件 (*.pdf)'),
        }
        if ext == 'db':
            types = (L("数据库文件 (*.db)"),)
        else:
            # 当前格式放首位，避免保存对话框自动追加别的扩展名
            types = (all_types.get(ext, all_types['xlsx']),) + tuple(
                v for k, v in all_types.items() if k != ext)
        def show():
            return window.create_file_dialog(
                webview.SAVE_DIALOG,
                save_filename=f"{prefix}_{safe}_{datetime.now():%Y%m%d_%H%M%S}.{ext}",
                file_types=types)
        try:
            native = window.native
            if native.InvokeRequired:
                from System import Func, Object
                return native.Invoke(Func[Object](show))
        except Exception as e:
            _log(f"文件对话框 UI 线程调度失败，回退直接调用: {e}")
        return show()

    def _write_export(self, fmt, items, label):
        writers = {
            "xlsx": export_excel, "csv": export_csv, "txt": export_txt,
            "md": export_markdown, "json": export_json, "pdf": export_pdf,
        }
        fmt = fmt if fmt in writers else "xlsx"
        result = self._choose_save_path(fmt, label)
        if not result:
            return {"ok": False, "msg": L("已取消")}
        path = result if isinstance(result, str) else result[0]
        try:
            writers[fmt](items, path)
            return {"ok": True, "msg": export_done_msg(label, len(items), fmt)}
        except Exception as e:
            return {"ok": False, "msg": str(e)}

    def export(self, fmt, flt):
        items = self._db.archived(flt)
        if not items:
            return {"ok": False, "msg": L("当前筛选范围内没有归档记录")}
        return self._write_export(fmt, items, filter_label(flt))

    def export_ids(self, fmt, ids):
        items = self._db.by_ids(ids)
        if not items:
            return {"ok": False, "msg": L("没有选中的归档记录")}
        label = ("%d selected" % len(items)) if current_lang() == "en" else f"勾选{len(items)}条"
        return self._write_export(fmt, items, label)

# ---------------- 托盘 + 提醒 ----------------
class App:
    def __init__(self):
        self.db = Database()
        self.window = None
        self.remind_win = None
        self.tray = None
        self.tray_win = None
        self.running = True
        # 托盘自绘右键菜单：位置/显隐/观察线程代次，代次变化让旧线程自然退出
        self._tray_menu_lock = threading.Lock()
        self._tray_menu_visible = False
        self._tray_menu_gen = 0
        self._tray_menu_rect = (0, 0, 0, 0)
        # 休眠/长时间挂起检测：轮询间隔远大于 10 秒就把这一轮到期的提醒合并成摘要
        self._last_poll_ts = None
        self._dnd_hold_pending = False
        self._hotkey_thread_id = None
        # 最近一次注册结果：{action: {"combo":..., "ok":bool, "error":str}}
        self._hotkey_status = {}
        self._hotkey_done = threading.Event()
        self._hotkey_lock = threading.Lock()
        # 提醒浮窗一次只显示一条：多条同时到期时排队，用户处理完再显示下一条，
        # 否则后一条会把前一条覆盖掉，等于静默丢了提醒。
        self._reminder_queue = []
        self._reminder_lock = threading.Lock()
        # 常规轮询和「新建后立即检查」共用，避免同一条催办被两个线程重复弹出
        self._poll_lock = threading.Lock()
        self._reminder_showing = False
        self._reminder_shown_at = 0.0
        # 新提醒先让页面量好高度（resize_reminder）再显示窗口，避免先弹出 300px 再跳高
        self._pending_show = False
        # 当前正在显示的提醒标记（每次弹出生成新 token）与内容：用来确认提醒页真的渲染成功、
        # 丢弃上一条提醒迟到的量高回调，以及兜底显示前核对内容
        self._reminder_token = ""
        self._reminder_payload = None
        # 提醒窗当前是否处于显示状态：resize() 带 SWP_SHOWWINDOW，会把隐藏的窗口重新顶出来，
        # 所以量完高后要按这个标记把窗口藏回去
        self._reminder_visible = False
        # pywebview 的 js_bridge_call 每次调用都新开一个线程（util.py 里 Thread(target=_call)），
        # hide_reminder 和随后的 resize_reminder 会并发执行：resize() 内部带 SWP_SHOWWINDOW，
        # 一旦检查标记和调用 resize/hide 之间被另一个线程插入，刚隐藏的弹窗又会被顶出来。
        # 提醒窗的显示 / 隐藏 / 改高统一在这把可重入锁里串行化。
        self._reminder_win_lock = threading.RLock()

    def make_icon(self):
        # 托盘图标直接复用 exe 的 icon.ico，保证两者始终一致；读取失败再降级为代码绘制。
        try:
            from PIL import Image as _Image
            ico = _Image.open(res_path("icon.ico"))
            sizes = sorted(ico.ico.sizes())
            target = min(sizes, key=lambda s: abs(s[0] - 64)) if sizes else None
            img = ico.ico.getimage(target) if target else ico.copy()
            return img.convert("RGBA").resize((64, 64), _Image.LANCZOS)
        except Exception as e:
            _log(f"托盘读取 icon.ico 失败，降级为代码绘制: {e}")
            return draw_bell_icon(64)

    def setup_hotkeys(self):
        """注册全局热键（默认 Ctrl+Alt+N 新建待办、Ctrl+Alt+R 显示/隐藏窗口，可在设置里改）。
        Windows 要求 RegisterHotKey 与 GetMessage 在同一线程，故独立线程持有消息队列；
        改快捷键时由 _reload_hotkeys() 往该线程 PostThreadMessage(WM_APP+1) 触发重新注册。
        热键不可用时（被占用/非 Windows）静默降级，不影响主程序。"""
        if sys.platform != 'win32':
            return
        WM_HOTKEY, WM_RELOAD = 0x0312, 0x8000 + 1   # WM_RELOAD = WM_APP + 1

        def loop():
            try:
                user32 = ctypes.windll.user32
                kernel32 = ctypes.windll.kernel32
                from ctypes import wintypes
                self._hotkey_thread_id = kernel32.GetCurrentThreadId()
                registered = {}   # hotkey id -> action
                status = {}

                def apply():
                    """按 settings.json 重新注册全部热键，并把结果写进 _hotkey_status。"""
                    for hid in list(registered):
                        user32.UnregisterHotKey(None, hid)
                    registered.clear()
                    s = load_settings()
                    for hid, action in ((1, "new"), (2, "toggle")):
                        combo = s.get("hotkey_" + action) or DEFAULT_HOTKEYS[action]
                        norm, err = normalize_hotkey(combo)
                        if err:
                            norm = DEFAULT_HOTKEYS[action]
                            err = ""
                        mods, vk = hotkey_mods_vk(norm)
                        ok = bool(user32.RegisterHotKey(None, hid, mods | _MOD_NOREPEAT, vk))
                        if ok:
                            registered[hid] = action
                        status[action] = {
                            "combo": norm, "ok": ok,
                            "error": "" if ok else L("该组合已被其他程序占用，或系统不允许"),
                        }
                    with self._hotkey_lock:
                        self._hotkey_status = status
                    self._hotkey_done.set()
                    _log("全局热键注册：%s" % {
                        a: (v["combo"], "ok" if v["ok"] else "fail") for a, v in status.items()})

                apply()
                msg = wintypes.MSG()
                while self.running:
                    ret = user32.GetMessageW(ctypes.byref(msg), None, 0, 0)
                    if ret in (0, -1):
                        break
                    if msg.message == WM_RELOAD:
                        apply()
                    elif msg.message == WM_HOTKEY:
                        action = registered.get(int(msg.wParam))
                        if action == "new":
                            self._tray_new()
                        elif action == "toggle":
                            self._toggle_window()
                    user32.TranslateMessage(ctypes.byref(msg))
                    user32.DispatchMessageW(ctypes.byref(msg))
                for hid in list(registered):
                    user32.UnregisterHotKey(None, hid)
            except Exception as e:
                _log(f"全局热键线程异常（已忽略）: {e}")

        threading.Thread(target=loop, daemon=True).start()

    def reload_hotkeys(self, timeout=1.5):
        """让热键线程按最新设置重新注册，并返回 {action: {combo, ok, error}}。

        线程不可用时返回带错误说明的结构，调用方据此提示用户而不是假成功。
        """
        tid = self._hotkey_thread_id
        if not tid:
            return {a: {"combo": DEFAULT_HOTKEYS[a], "ok": False,
                        "error": L("全局热键线程未运行")} for a in DEFAULT_HOTKEYS}
        self._hotkey_done.clear()
        try:
            ctypes.windll.user32.PostThreadMessageW(tid, 0x8000 + 1, 0, 0)
        except Exception as e:
            _log(f"触发热键重载失败: {e}")
            return {a: {"combo": DEFAULT_HOTKEYS[a], "ok": False,
                        "error": L("无法重新注册快捷键")} for a in DEFAULT_HOTKEYS}
        self._hotkey_done.wait(timeout)
        with self._hotkey_lock:
            return dict(self._hotkey_status)

    def hotkey_status(self):
        """当前生效的快捷键（不等线程，直接读上次注册结果）。"""
        with self._hotkey_lock:
            return dict(self._hotkey_status)

    def _toggle_window(self, *_):
        if not self.window:
            return
        try:
            u = ctypes.windll.user32
            hwnd = int(self.window.native.Handle.ToInt64())
            h = ctypes.c_void_p(hwnd)
            # 最小化时 WinForms 的 Visible 仍是 True，直接走 hide 会把窗口弄成
            # 「既不在任务栏也不在屏幕」的状态，再按一次热键也回不来。
            # 最小化一律当作「没显示」：还原 + 置前。
            if u.IsIconic(h):
                u.ShowWindow(h, 9)          # SW_RESTORE
                try:
                    self.window.show()
                except Exception:
                    pass
                return
            visible = bool(self.window.native.Visible)
            if visible:
                self.window.hide()
            else:
                self.window.show()
        except Exception:
            try:
                self.window.show()
            except Exception:
                pass

    def setup_tray(self):
        # 右键不用系统原生菜单（原生菜单没法带待办摘要），改成自绘弹出窗（web/tray.html）。
        # 样式照 WorkBuddy 的托盘右键：纯色卡片、无头部大图、无菜单图标、条目紧凑 32px，
        # 圆角由窗口本身裁（Win11 DWM），不再用灰底 + 外边距伪造阴影。
        # 左键仍是唤起主窗口，右键在这里接管并交给 open_tray_menu()。
        app = self

        class TrayIcon(pystray.Icon):
            def _on_notify(self, wparam, lparam):
                if sys.platform != "win32":
                    return super()._on_notify(wparam, lparam)
                from pystray._util import win32 as _w
                if lparam == _w.WM_RBUTTONUP:
                    app.open_tray_menu()
                elif lparam == _w.WM_LBUTTONUP:
                    app._tray_show()

        self.tray = TrayIcon(APP_NAME, self.make_icon(), APP_NAME)
        threading.Thread(target=self.tray.run, daemon=True).start()

    def open_tray_menu(self):
        """在光标处弹出自绘托盘菜单，自动避开屏幕边缘。"""
        if not self.tray_win or not self.running:
            return
        u = ctypes.windll.user32
        pt = ctypes.wintypes.POINT()
        hwnd, dpi = None, 96
        try:
            # ToInt64 + c_void_p：64 位下句柄低 32 位最高位为 1 时 ToInt32 得到
            # 负数，按默认 c_int 传参变成无效句柄，菜单定位静默失败
            hwnd = ctypes.c_void_p(self.tray_win.native.Handle.ToInt64())
            dpi = u.GetDpiForWindow(hwnd) or 96
        except Exception:
            # 首次右键时隐藏窗可能还没创建句柄，先显示一次再取（随即会被摆到光标处）
            try:
                self.tray_win.show()
                hwnd = ctypes.c_void_p(self.tray_win.native.Handle.ToInt64())
                dpi = u.GetDpiForWindow(hwnd) or 96
            except Exception as e:
                _log(f"托盘菜单取窗口句柄失败: {e}")
                return
        scale = float(dpi) / 96.0
        # 内容实测 173 CSS px（4+摘要 26+3 项 96+分隔 9+退出 32+边框），留 1px 余量
        mw, mh = int(176 * scale), int(174 * scale)
        u.GetCursorPos(ctypes.byref(pt))
        sw, sh = u.GetSystemMetrics(0), u.GetSystemMetrics(1)
        x = max(0, min(pt.x - mw + 8, sw - mw))
        y = max(0, min(pt.y - mh + 8, sh - mh))
        self._tray_menu_rect = (x, y, mw, mh)
        # 必须先走 pywebview 的 show()：隐藏创建的 WebView2 窗口若直接用
        # SetWindowPos(SWP_SHOWWINDOW) 顶出来，只会出现一个空白窗（WebView 没初始化）。
        try:
            self.tray_win.show()
        except Exception as e:
            _log(f"托盘菜单显示失败: {e}")
            return
        # 再挪到光标处；SWP_NOZORDER | SWP_NOACTIVATE，不再带 SWP_SHOWWINDOW
        u.SetWindowPos(hwnd, None, x, y, mw, mh, 0x0004 | 0x0010)
        # Win11 给窗口自己裁 8px 圆角（DWMWA_WINDOW_CORNER_PREFERENCE=33 / DWMWCP_ROUND=2）；
        # Win10 上调用只返回错误码，无副作用，菜单退化成直角矩形。
        try:
            ctypes.windll.dwmapi.DwmSetWindowAttribute(
                hwnd, 33, ctypes.byref(ctypes.c_int(2)), ctypes.sizeof(ctypes.c_int))
        except Exception:
            pass
        try:
            self.tray_win.evaluate_js("refreshTrayMenu()")
        except Exception:
            pass
        with self._tray_menu_lock:
            self._tray_menu_gen += 1
            self._tray_menu_visible = True
            gen = self._tray_menu_gen
        threading.Thread(target=self._tray_menu_watch, args=(gen,), daemon=True).start()

    def hide_tray_menu(self):
        with self._tray_menu_lock:
            if not self._tray_menu_visible:
                return
            self._tray_menu_visible = False
            self._tray_menu_gen += 1
        try:
            if self.tray_win:
                self.tray_win.hide()
        except Exception:
            pass

    def _tray_menu_watch(self, gen):
        """点菜单外或按 Esc 关掉自绘菜单；代次变化说明已经关了或重新打开过。"""
        u = ctypes.windll.user32
        while self.running:
            with self._tray_menu_lock:
                if gen != self._tray_menu_gen or not self._tray_menu_visible:
                    return
            if u.GetAsyncKeyState(0x1B) & 0x8000:      # Esc
                self.hide_tray_menu()
                return
            if u.GetAsyncKeyState(0x01) & 0x8000:      # 左键：落在菜单外就关
                pt = ctypes.wintypes.POINT()
                u.GetCursorPos(ctypes.byref(pt))
                x, y, w, h = self._tray_menu_rect
                if not (x <= pt.x < x + w and y <= pt.y < y + h):
                    self.hide_tray_menu()
                    return
            time.sleep(0.05)

    def _tray_show(self, *_):
        if not self.window:
            return
        # 从托盘单击唤起：确保窗口显示并置前（WinForms 下 show 内含 Show+Activate）
        try:
            self.window.restore()
        except Exception:
            pass
        self.window.show()

    def _tray_new(self, *_):
        if self.window:
            self.window.show()
            self.window.evaluate_js("openEdit(null)")

    def _tray_settings(self, *_):
        if self.window:
            self.window.show()
            self.window.evaluate_js("setPage('settings')")

    def _tray_quit(self, *_):
        # 退出要快：旧实现同步 tray.stop() + window.destroy()（WinForms/WebView2 逐层销毁）
        # 要等 1~2 秒；若只换成 os._exit(0)，ExitProcess 卸载 DLL（.NET/WinForms/WebView2）
        # 仍会再卡约 2 秒。这里只做毫秒级清理（写日志、移除托盘图标），然后调用
        # kernel32.TerminateProcess 立即结束进程，不执行 DLL 卸载。
        # 注意：GetCurrentProcess 必须声明 restype=c_void_p，否则 64 位下伪句柄被截断成
        # 32 位导致 TerminateProcess 失败（ERROR_INVALID_HANDLE）。
        if getattr(self, "_quitting", False):
            return
        self._quitting = True
        self.running = False
        try:
            _log("退出程序")
        except Exception:
            pass
        # 让全局热键线程的 GetMessage 退出，避免残留
        try:
            if self._hotkey_thread_id:
                ctypes.windll.user32.PostThreadMessageW(self._hotkey_thread_id, 0x0012, 0, 0)
        except Exception:
            pass
        # 直接从任务栏删除图标（一次 Shell_NotifyIcon NIM_DELETE），避免留下幽灵图标；
        # 不调用 tray.stop()：它要 join 线程，还会触发隐藏窗口销毁
        try:
            if self.tray:
                self.tray._hide()
                self.tray._running = False
        except Exception:
            pass
        try:
            k32 = ctypes.windll.kernel32
            k32.GetCurrentProcess.restype = ctypes.c_void_p
            k32.TerminateProcess.argtypes = [ctypes.c_void_p, ctypes.c_uint]
            k32.TerminateProcess.restype = ctypes.c_int
            k32.TerminateProcess(k32.GetCurrentProcess(), 0)
        except Exception as e:
            try:
                _log("快速退出失败，回退 os._exit：%s" % e)
            except Exception:
                pass
        # TerminateProcess 正常不会返回；万一失败再退回 os._exit
        os._exit(0)

    def notify(self, title, msg):
        try:
            if self.tray: self.tray.notify(msg, title)
        except Exception:
            pass

    def reminder_loop(self):
        while self.running:
            try:
                self.poll_reminders_once()
            except Exception as e:
                _log("提醒轮询异常：%s" % e)
            time.sleep(10)

    def kick_reminders(self):
        """新建/编辑待办后立刻检查一次到期提醒，不必等 10 秒后的常规轮询。"""
        t = threading.Timer(0.05, self._kick_reminders_now)
        t.daemon = True
        t.start()

    def _kick_reminders_now(self):
        try:
            self.poll_reminders_once()
        except Exception as e:
            _log("立即提醒检查失败：%s" % e)

    def poll_reminders_once(self):
        """给已过开始时间的待办补催办，并把所有到期提醒推入显示队列。"""
        with self._poll_lock:
            now_ts = time.time()
            gap = now_ts - self._last_poll_ts if self._last_poll_ts else 0.0
            self._last_poll_ts = now_ts
            # 休眠 / 长时间挂起会让 10 秒一次的轮询出现巨大间隔，醒来后不要再一条条弹窗
            wake_merge = gap >= 120
            if wake_merge:
                _log("检测到轮询间隔 %.0fs，按唤醒处理：本轮提醒合并成摘要" % gap)

            # 先给「开始日期已过、还没开始」的待办补每日催办，再一起取到期提醒
            self.db.ensure_nags()
            due = self.db.due_reminders()
            # 同一条待办这一轮已经有开始/结束提醒时，不再叠加催办，保证每天最多打扰一次
            already_ids = {p["id"] for p in due if p["rkind"] != "nag"}

            # 免打扰时段：不弹窗、不通知，把提醒整体挪到时段结束时刻再弹
            if in_dnd():
                end = dnd_end_datetime()
                end_s = self.db._ts(end) if end else None
                for p in due:
                    if end_s:
                        # 催办也挪到免打扰结束时刻：以前一律推到「明天 09:00」，
                        # 若免打扰结束时间晚于 09:00（如 22:00→10:00），明天 09:00
                        # 仍在时段内，会被再次顺延，催办永远弹不出来。
                        with self.db.conn() as c:
                            c.execute("UPDATE reminders SET fire_at=? WHERE id=?",
                                      (end_s, p["rid"]))
                        self._dnd_hold_pending = True
                return

            # 唤醒后，或免打扰刚结束攒了一批：合并成一条摘要窗
            merge = wake_merge or self._dnd_hold_pending
            self._dnd_hold_pending = False
            if merge and len(due) >= 2:
                items = []
                seen_ids = set()
                for p in due:
                    if p["rkind"] == "nag":
                        self.db.advance_nag(p["rid"])
                        # 同一待办本轮已有其它提醒、或已收过一条催办（历史并发残留
                        # 的多条 nag）时静默顺延，不重复进摘要
                        if p["id"] in already_ids or p["id"] in seen_ids:
                            continue
                        seen_ids.add(p["id"])
                        self.db.bump_nag(p["rid"])
                        p["nag_count"] = (p.get("nag_count") or 0) + 1
                    else:
                        self.db.mark_triggered(p["rid"])
                        # 同一条待办同一轮最多出现一次（如开始 + 结束提醒同时过期）
                        if p["id"] in seen_ids:
                            continue
                        seen_ids.add(p["id"])
                    items.append({
                        "id": p["id"], "rid": p["rid"], "title": p.get("title") or "",
                        "start_at": p.get("start_at") or "", "due_at": p.get("due_at") or "",
                        "rkind": p.get("rkind") or "", "notes": p.get("notes") or "",
                        "nag_count": p.get("nag_count") or 0,
                    })
                if items:
                    # 不在入队前先发一条「待办提醒」空通知：摘要窗能正常显示时无需重复打扰，
                    # 显示失败则由 _notify_reminder_fallback 发一条带标题摘要的托盘通知，
                    # 避免降级后只剩「待办提醒」四个字、或一次降级收到两条通知。
                    self.enqueue_reminder({"kind": "summary", "count": len(items), "items": items})
                return

            seen_ids = set()
            for p in due:
                if p["rkind"] == "nag":
                    # 催办不消耗掉，只是推到明天同一时刻，并累计催办次数
                    self.db.advance_nag(p["rid"])
                    # 本轮已有其它提醒、或同一待办已弹过一条催办（历史并发残留）时
                    # 静默顺延，不重复弹窗、不计数
                    if p["id"] in already_ids or p["id"] in seen_ids:
                        continue
                    seen_ids.add(p["id"])
                    self.db.bump_nag(p["rid"])
                    p["nag_count"] = (p.get("nag_count") or 0) + 1
                else:
                    self.db.mark_triggered(p["rid"])
                    # 同一条待办同一轮最多弹一次：开始/结束提醒都过期时（如应用在
                    # 两个时间点之后才启动）不再把第二条塞进队列，避免完成一条后
                    # 又弹出一模一样的旧提醒
                    if p["id"] in seen_ids:
                        continue
                    seen_ids.add(p["id"])
                self.notify(L("待办提醒"), p["title"])
                self.enqueue_reminder(p)

    def enqueue_reminder(self, p):
        with self._reminder_lock:
            self._reminder_queue.append(p)
        self.show_next_reminder()

    def _todo_alert_alive(self, tid):
        """指定待办是否还值得提醒（未完成、未归档、未进行中）。"""
        if tid is None:
            return False
        try:
            with self.db.conn() as c:
                row = c.execute(
                    "SELECT is_archived,status,COALESCE(in_progress,0) ip FROM todos WHERE id=?",
                    (tid,)).fetchone()
            return bool(row) and not row["is_archived"] and (row["status"] or 0) == 0 and not row["ip"]
        except Exception as e:
            _log("校验排队提醒状态失败（忽略，照常显示）：%s" % e)
            return True

    def _reminder_payload_alive(self, p):
        """排队中的这条提醒对应的待办是否还值得弹（未完成、未归档、未进行中）。

        完成待办时虽然会主动清队列，但主窗口操作、并发轮询等路径仍可能在队列里
        留下旧提醒；弹出前再校验一次，避免把已完成的待办原样再弹一遍。
        汇总窗（kind=summary）要把 items 里已失效的待办一并剔除，全失效则不再弹窗。
        """
        if not isinstance(p, dict):
            return False
        if p.get("kind") == "summary":
            items = p.get("items") or []
            if not items:
                return False
            ids = [it.get("id") for it in items if isinstance(it, dict) and it.get("id") is not None]
            if not ids:
                return False
            try:
                with self.db.conn() as c:
                    q = ",".join("?" for _ in ids)
                    rows = c.execute(
                        "SELECT id,is_archived,status,COALESCE(in_progress,0) ip FROM todos WHERE id IN (%s)" % q,
                        ids).fetchall()
                alive_ids = {r["id"] for r in rows
                             if not r["is_archived"] and (r["status"] or 0) == 0 and not r["ip"]}
            except Exception as e:
                _log("校验摘要提醒状态失败（忽略，照常显示）：%s" % e)
                return True
            kept = [it for it in items if isinstance(it, dict) and it.get("id") in alive_ids]
            if len(kept) != len(items):
                p["items"] = kept
                p["count"] = len(kept)
                _log("摘要提醒剔除 %d 条已完成/归档/进行中的待办" % (len(items) - len(kept)))
            return bool(kept)
        return self._todo_alert_alive(p.get("id"))

    def show_next_reminder(self):
        """显示队列里的下一条提醒；当前窗口仍开着时先不动。

        最后一条弹出超过 10 分钟仍未处理，视为被用户忽略，直接换下一条，
        避免一条忘关的弹窗把后续所有提醒都堵死。
        """
        dropped = 0
        with self._reminder_lock:
            if not self._reminder_queue:
                return
            if self._reminder_showing and time.time() - self._reminder_shown_at < 600:
                return
            p = None
            while self._reminder_queue:
                cand = self._reminder_queue.pop(0)
                if self._reminder_payload_alive(cand):
                    p = cand
                    break
                dropped += 1
            if p is None:
                self._reminder_showing = False
                p = None
            else:
                self._reminder_showing = True
                self._reminder_shown_at = time.time()
        if dropped:
            _log("跳过 %d 条已失效的排队提醒（待办已完成/已归档/进行中）" % dropped)
        if p is None:
            return
        payload_data = dict(p)
        payload_data["theme"] = resolved_theme()
        payload_data["backdrop"] = resolved_backdrop()
        payload_data["lang"] = current_lang()
        token = "%d_%s" % (int(time.time() * 1000),
                           payload_data.get("rid") or payload_data.get("count") or 0)
        with self._reminder_win_lock:
            self._reminder_token = token
            self._reminder_payload = payload_data
            self._pending_show = bool(self.remind_win)
        # 提醒声音功能已移除：提醒弹出时不再播放提示音（play_chime 保留但不再调用）。
        # 桌面右上角独立置顶提醒窗，主窗口最小化到托盘时也能看到。
        # 注意：任何时候都不把提醒塞进主窗口里当浮层——那看起来就是「提醒跑到主界面里了」；
        # 独立提醒窗渲染失败就在提醒窗里重载重试，最后才降级为系统托盘通知。
        try:
            if not self.remind_win:
                with self._reminder_win_lock:
                    self._pending_show = False
                _log("独立提醒窗不存在，改为托盘通知")
                self._notify_reminder_fallback(payload_data)
                return
            # 先渲染并量高：页面量完会回调 resize_reminder，由它把窗口调到合适高度再显示，
            # 避免先弹出固定 300px 再跳一下；页面异常没回调时，0.5 秒后兜底显示。
            self._start_reminder_render(payload_data, token, 1)
        except Exception as e:
            with self._reminder_win_lock:
                self._pending_show = False
            _log(f"桌面提醒窗显示失败：{e}")
            self._notify_reminder_fallback(payload_data)

    def _reminder_page_ready(self, timeout):
        """提醒窗页面（网页脚本 + pywebview 桥接）是否已经就绪。"""
        try:
            ev = getattr(getattr(self.remind_win, "events", None), "_pywebviewready", None)
            if ev is None:
                return True
            return bool(ev.wait(timeout))
        except Exception:
            return False

    def _reload_reminder_page(self):
        """页面没就绪 / 白屏时重新载入提醒页，返回是否等到页面就绪。"""
        try:
            win = self.remind_win
            if not win:
                return False
            url = getattr(win, "real_url", None)
            if not url:
                return False
            shown = getattr(getattr(win, "events", None), "shown", None)
            if shown is not None and not shown.is_set():
                # 窗口本身还没创建好（极早启动时），重载 API 会在这里干等，交给下次重试
                return False
            _log("重新加载提醒窗页面：%s" % url)
            win.load_url(url)
            return self._reminder_page_ready(6.0)
        except Exception as e:
            _log("重新加载提醒窗页面失败：%s" % e)
            return False

    def _render_reminder_payload(self, payload_data, token):
        """把提醒内容写进提醒窗并确认页面真的渲染成功；页面没就绪 / 失败时重载后重试一次。"""
        data = dict(payload_data)
        data["__token"] = token
        script = "showReminder(%s)" % json.dumps(data, ensure_ascii=False)
        win = self.remind_win
        for attempt in (1, 2):
            try:
                if not self._reminder_page_ready(4.0 if attempt == 1 else 6.0):
                    raise RuntimeError("提醒窗页面未就绪")
                res = win.evaluate_js(script)
                if res is True or res == "true":
                    return True
                raise RuntimeError("showReminder 返回 %r" % (res,))
            except Exception as e:
                _log("提醒窗渲染失败（第 %d 次）：%s" % (attempt, e))
                if attempt == 1:
                    self._reload_reminder_page()
        return False

    def _start_reminder_render(self, payload_data, token, attempt=1):
        """在独立提醒窗里渲染提醒；失败自动重载重试，绝不回退到主界面。"""
        with self._reminder_win_lock:
            if not getattr(self, "_pending_show", False):
                return
            if token != self._reminder_token:
                return
        ok = False
        try:
            ok = self._render_reminder_payload(payload_data, token)
        except Exception as e:
            _log("提醒窗渲染异常（第 %d 轮）：%s" % (attempt, e))
        if ok:
            # 先渲染并量高：页面量完会回调 resize_reminder，由它把窗口调到合适高度再显示，
            # 避免先弹出固定 300px 再跳一下；页面异常没回调时，0.5 秒后兜底显示。
            t = threading.Timer(0.5, self._show_reminder_fallback, args=(token, 0))
            t.daemon = True
            t.start()
            return
        if attempt < 2:
            _log("提醒窗渲染失败，1.5 秒后重新加载重试（第 %d 轮）" % (attempt + 1))
            t = threading.Timer(1.5, self._start_reminder_render,
                                args=(payload_data, token, attempt + 1))
            t.daemon = True
            t.start()
            return
        with self._reminder_win_lock:
            if not getattr(self, "_pending_show", False) or token != self._reminder_token:
                return
            self._pending_show = False
        _log("提醒窗多次渲染失败，改为托盘通知")
        self._notify_reminder_fallback(payload_data)

    def _notify_reminder_fallback(self, payload_data):
        """独立提醒窗渲染不出来时的兜底：只发系统托盘通知并释放队列占位。

        绝不把提醒改到主窗口内显示——用户要求待办提醒始终是桌面右上角的独立浮窗。
        汇总提醒没有顶层 title，这里要用条数 + 待办标题拼出正文，避免降级后
        用户只看到一条没有内容的「待办提醒」。
        """
        try:
            p = payload_data or {}
            title = L("待办提醒")
            if p.get("kind") == "summary":
                items = p.get("items") or []
                body = reminder_summary_msg(len(items) or int(p.get("count") or 0))
                names = [str((it or {}).get("title") or "").strip() for it in items]
                names = [n for n in names if n]
                if names:
                    sep = ", " if current_lang() == "en" else "、"
                    colon = ": " if current_lang() == "en" else "："
                    joined = sep.join(names)
                    max_len = 180 if current_lang() == "en" else 150
                    if len(joined) > max_len:
                        joined = joined[:max_len] + ("..." if current_lang() == "en" else "…")
                    body = body + colon + joined
                self.notify(title, body)
            else:
                msg = str(p.get("title") or "")
                self.notify(title, msg or title)
        except Exception as e:
            _log("提醒兜底通知失败：%s" % e)
        try:
            t = threading.Timer(0.3, self.reminder_done)
            t.daemon = True
            t.start()
        except Exception as e:
            _log("提醒兜底推进队列失败：%s" % e)

    def _show_reminder_locked(self, height):
        """把提醒窗显示出来（调用方必须已持有 _reminder_win_lock）。

        关键顺序：先走 pywebview 的 show()（WinForms Show + Activate），再 resize 到目标高度。
        隐藏创建的 WebView2 窗口如果只靠 resize() 内部的 SetWindowPos(SWP_SHOWWINDOW) 顶出来，
        部分机器上会一直停在白屏（WebView2 没有真正激活 / 重绘）；显示后再触发一次页面重绘。
        """
        from webview.window import FixPoint
        win = self.remind_win
        win.show()
        self._pending_show = False
        self._reminder_visible = True
        win.resize(400, height, FixPoint.NORTH | FixPoint.WEST)
        try:
            win.evaluate_js("window.repaintReminder && window.repaintReminder()")
        except Exception as e:
            _log("提醒窗强制重绘失败：%s" % e)

    def _show_reminder_fallback(self, token="", attempt=0):
        """页面没回调 resize_reminder 时的兜底：先确认内容真的渲染了再显示，绝不把白页顶出来。

        一直确认不了渲染时只降级为系统托盘通知，不会把提醒塞进主窗口里显示。
        """
        if not token:
            return
        payload_data = None
        with self._reminder_win_lock:
            if not getattr(self, "_pending_show", False):
                return
            if token != self._reminder_token:
                return
            rendered = False
            try:
                rendered = self.remind_win.evaluate_js(
                    "window.__reminderRenderToken === %s" % json.dumps(token)) is True
            except Exception as e:
                _log("检查提醒窗渲染状态失败：%s" % e)
            if rendered:
                try:
                    hv = self.remind_win.evaluate_js("window.__reminderLastH || 300")
                    h = int(hv) if isinstance(hv, (int, float)) and hv > 0 else 300
                except Exception:
                    h = 300
                try:
                    self._show_reminder_locked(max(160, min(h, 1400)))
                except Exception as e:
                    _log("兜底显示提醒窗失败：%s" % e)
                return
            if attempt < 12:
                # 页面可能还在渲染：稍后再核对一次，期间不显示空白窗
                t = threading.Timer(0.5, self._show_reminder_fallback, args=(token, attempt + 1))
                t.daemon = True
                t.start()
                return
            self._pending_show = False
            payload_data = getattr(self, "_reminder_payload", None)
            _log("提醒窗 6 秒内未确认渲染，改为托盘通知")
        if payload_data:
            self._notify_reminder_fallback(payload_data)

    def reminder_done(self):
        """提醒浮窗已隐藏：释放占位，继续显示下一条。"""
        with self._reminder_lock:
            self._reminder_showing = False
        self.show_next_reminder()

    def drop_queued_reminders(self, tid):
        """丢掉队列里属于同一条待办的提醒（含汇总提醒里的对应条目）。

        提醒循环会把同一轮里到期的提醒一次性全塞进队列，开始/结束提醒同时到期时
        同一条待办会排两条；点了「进行中」后第二条必须一起丢掉，否则刚关窗又弹一个。
        汇总提醒没有顶层 id，要按 items 里的待办 id 剔除，否则排队期间完成/归档
        其中一条后，仍会弹出包含已完成项的过期汇总窗。
        """
        def _prune(items):
            if not isinstance(items, list):
                return items, False
            kept = [it for it in items if not isinstance(it, dict) or it.get("id") != tid]
            return kept, len(kept) != len(items)

        with self._reminder_lock:
            keep = []
            dropped = 0
            for p in self._reminder_queue:
                if p.get("id") == tid:
                    dropped += 1
                    continue
                if p.get("kind") == "summary":
                    items, hit = _prune(p.get("items"))
                    if hit:
                        if items:
                            p["items"] = items
                            p["count"] = len(items)
                        else:
                            dropped += 1
                            continue
                keep.append(p)
            self._reminder_queue[:] = keep
        # 当前正在展示的汇总窗 payload 也同步剔除，避免降级通知/稍后处理再带上已完成项
        with self._reminder_win_lock:
            cur = getattr(self, "_reminder_payload", None)
            if isinstance(cur, dict) and cur.get("kind") == "summary":
                items, hit = _prune(cur.get("items"))
                if hit:
                    if items:
                        cur["items"] = items
                        cur["count"] = len(items)
                    else:
                        self._reminder_payload = None
        if dropped:
            _log("丢弃队列中同一条待办的 %d 条旧提醒" % dropped)
        return dropped

    def reset_after_restore(self):
        """恢复数据后清掉旧库留下的提醒状态，避免旧提醒继续弹出或误操作新库。"""
        with self._reminder_lock:
            self._reminder_queue.clear()
            self._reminder_showing = False
        with self._reminder_win_lock:
            self._pending_show = False
            self._reminder_visible = False
            self._reminder_token = ""
            self._reminder_payload = None
        self._last_poll_ts = None
        # 恢复进来的旧库里可能有一批过期催办；下一轮按「合并摘要」处理，
        # 避免几十条旧提醒逐条弹窗轰炸
        self._dnd_hold_pending = True
        # 不在 JS 桥接调用栈里直接 evaluate_js（可能和 UI 线程互等），延迟一点再清窗口
        t = threading.Timer(0.05, self._reset_reminder_windows)
        t.daemon = True
        t.start()

    def _reset_reminder_windows(self):
        try:
            with self._reminder_win_lock:
                if self.remind_win:
                    try:
                        self.remind_win.evaluate_js("window.resetReminder && window.resetReminder()")
                    except Exception:
                        pass
                    self.remind_win.hide()
        except Exception as e:
            _log("恢复后隐藏提醒窗失败：%s" % e)

    # ---- 版本自动检测（参考 Tools3000：后台静默检查，发现新版本通知，不自动安装） ----
    def update_loop(self):
        """启动后稍等再检查一次，之后每 6 小时自动检查（可在设置里关闭）。"""
        time.sleep(2.5)
        while self.running:
            try:
                if bool(load_settings().get("auto_check_update", True)):
                    self.auto_check_update()
            except Exception as e:
                _log(f"自动检查更新异常：{e}")
            time.sleep(6 * 3600)

    def kick_update_check(self):
        """开启自动检查后立即补查一次（后台线程，不阻塞界面）。"""
        if getattr(self, "_update_kick_running", False):
            return
        self._update_kick_running = True
        def run():
            try:
                if self.running:
                    self.auto_check_update()
            finally:
                self._update_kick_running = False
        threading.Thread(target=run, daemon=True).start()

    def auto_check_update(self):
        r = check_update()
        try:
            announce = False
            if r.get("ok") and r.get("available"):
                ver = str(r.get("latest") or "")
                dismissed = str(load_settings().get("update_dismissed_version") or "")
                if ver and ver != dismissed and ver not in _UPDATE_NOTIFIED:
                    _UPDATE_NOTIFIED.add(ver)
                    visible = False
                    try:
                        hwnd = _window_hwnd(self.window) or _hwnd_by_title()
                        visible = bool(hwnd and ctypes.windll.user32.IsWindowVisible(
                            ctypes.c_void_p(int(hwnd))))
                    except Exception:
                        visible = False
                    if visible:
                        announce = True  # 窗口开着：由页面弹轻提示 + 刷新设置页更新面板
                    else:
                        title, body = update_available_notice(ver, r.get("current") or APP_VERSION)
                        self.notify(title, body)
            self.push_update_state(announce)
        except Exception as e:
            _log(f"推送更新状态失败：{e}")

    def push_update_state(self, announce=False):
        try:
            if self.window:
                self.window.evaluate_js(
                    "window.onUpdateChecked && window.onUpdateChecked(%s)"
                    % ("true" if announce else "false"))
        except Exception as e:
            _log(f"通知前端刷新更新状态失败：{e}")

    def auto_backup_loop(self):
        """每 60 秒调用一次 auto_backup_tick：本小时还没备份过就备一份。
        启动时会立刻检查一次，所以关着程序的这些小时，一开机就补上。
        过期备份的删除由 prune_backups_daily 负责，每天只跑一次。"""
        api = Api(self)
        while self.running:
            try:
                api.auto_backup_tick()
                api.prune_backups_daily()
            except Exception as e:
                _log(f"自动备份循环异常：{e}")
            time.sleep(60)

# ---------------- 自绘标题栏辅助 ----------------
# 主窗口改为 frameless，标题栏由网页绘制（固定 36px），避免 Windows 原生标题栏
# 在最大化时高度变化、以及 hook 拉高客户区导致的系统边框色带问题。

class _MONITORINFO(ctypes.Structure):
    _fields_ = [("cbSize", ctypes.c_ulong),
                ("rcMonitor", ctypes.wintypes.RECT),
                ("rcWork", ctypes.wintypes.RECT),
                ("dwFlags", ctypes.c_ulong)]


def _rect_list(value):
    """把 settings.json 里的 win_rect 规整成 (x, y, w, h) 物理像素；不合法返回 None。"""
    try:
        vals = [int(round(float(v))) for v in value]
    except Exception:
        return None
    if len(vals) != 4 or vals[2] < 240 or vals[3] < 160:
        return None
    return (vals[0], vals[1], vals[2], vals[3])


def _fit_saved_rect(rect, min_w, min_h):
    """把记忆的窗口矩形夹进它所在显示器的工作区。

    换过分辨率、改过缩放、或那块显示器已经拔掉时，原样摆过去可能整窗落在屏幕外，
    这里按「至少 160px 宽 + 标题栏在屏内」夹一次；连中心点都不在任何显示器上就
    返回 None，让调用方回落到默认的「工作区 3/4 并居中」。
    """
    u = ctypes.windll.user32
    x, y, w, h = rect
    u.MonitorFromPoint.restype = ctypes.c_void_p
    u.MonitorFromPoint.argtypes = [ctypes.wintypes.POINT, ctypes.c_ulong]
    pt = ctypes.wintypes.POINT(x + w // 2, y + h // 2)
    mon = u.MonitorFromPoint(pt, 0)  # MONITOR_DEFAULTTONULL：不在任何屏上就返回 0
    if not mon:
        return None
    mi = _MONITORINFO()
    mi.cbSize = ctypes.sizeof(mi)
    if not u.GetMonitorInfoW(ctypes.c_void_p(mon), ctypes.byref(mi)):
        return None
    wa = mi.rcWork
    aw, ah = wa.right - wa.left, wa.bottom - wa.top
    w = max(min(w, aw), min(min_w, aw))
    h = max(min(h, ah), min(min_h, ah))
    x = max(wa.left - w + 160, min(x, wa.right - 160))
    y = max(wa.top, min(y, wa.bottom - 80))
    return (x, y, w, h)


def save_window_rect(hwnd=None, force=False):
    """把当前窗口的位置和大小记进 settings.json（win_rect，物理像素）。

    最大化 / 最小化时不记录：否则下次会还原成一个「铺满屏幕的浮动窗口」。
    位置没变（2px 容差内）就不写盘，避免后台监听每 250ms 刷一次文件。
    """
    if sys.platform != "win32":
        return False
    try:
        hwnd = hwnd or _hwnd_by_title()
        if not hwnd:
            return False
        u = ctypes.windll.user32
        if u.IsIconic(ctypes.c_void_p(hwnd)) or u.IsZoomed(ctypes.c_void_p(hwnd)):
            return False
        rect = tuple(int(v) for v in _win_rect(hwnd))
        s = load_settings()
        old = _rect_list(s.get("win_rect"))
        if (not force) and old and all(abs(a - b) <= 2 for a, b in zip(old, rect)):
            return False
        update_settings(lambda x: x.__setitem__("win_rect", list(rect)))
        _log(f"记录窗口位置：{rect}")
        return True
    except Exception as e:
        _log(f"记录窗口位置失败：{e}")
        return False


def _target_window_rect(hwnd):
    """算出主窗口该摆的物理矩形 (x, y, w, h)，拿不到显示器信息时返回 None。

    有 win_rect 记忆就按上次的位置（越界时夹回可见区域）；没有就按窗口所在显示器
    工作区的 3/4 居中。窗口第一次显示前和 shown 之后都用这一份口径，两处必须一致，
    否则先出现再被挪走，用户看到的就是「打开时闪一下」。
    """
    u = ctypes.windll.user32
    try:
        dpi = u.GetDpiForWindow(ctypes.c_void_p(hwnd)) or 96
    except Exception:
        dpi = 96
    saved = _rect_list(load_settings().get("win_rect"))
    if saved:
        rect = _fit_saved_rect(saved,
                               max(int(MIN_WIN_W * dpi / 96), 320),
                               max(int(MIN_WIN_H * dpi / 96), 240))
        if rect:
            return rect
        _log(f"记忆的窗口位置 {saved} 不在任何显示器上，回落到默认尺寸")
    wa = _monitor_work_area(hwnd)
    if not wa:
        return None
    aw, ah = wa[2], wa[3]
    w, hh = aw * 3 // 4, ah * 3 // 4
    x = wa[0] + (aw - w) // 2
    y = wa[1] + (ah - hh) // 2
    _log(f"默认窗口尺寸：工作区 {aw}x{ah} → 窗口 {w}x{hh} @({x},{y})")
    return (x, y, w, hh)


def _place_window(hwnd, rect, why):
    """把窗口摆到 rect；已经在容差内就不动，避免同一位置反复 SetWindowPos 引起闪烁。"""
    try:
        cur = _win_rect(hwnd)
        if all(abs(a - b) <= 2 for a, b in zip(cur, rect)):
            return False
        ctypes.windll.user32.SetWindowPos(
            ctypes.c_void_p(hwnd), None, rect[0], rect[1], rect[2], rect[3],
            0x0004 | 0x0010)  # NOZORDER | NOACTIVATE
        _log(f"{why}：{cur} → {rect}")
        return True
    except Exception as e:
        _log(f"{why}失败：{e}")
        return False


def apply_window_geometry_before_show(window):
    """窗口第一次显示之前就摆好位置和大小。

    pywebview 的 before_show 是同步事件，在 BrowserForm 构造完成、Show() 之前触发，
    此时 native 和 HWND 都已存在。不这么做的话窗口会先以 create_window 的默认矩形
    （CenterScreen + DPI 换算误差）显示一帧，再被 shown 里的摆正挪到目标位置——就是
    用户看到的那下闪。此外必须先把 StartPosition 改成 Manual，否则 Show() 里的
    CenterScreen 会再把位置算一遍、覆盖刚摆好的坐标。
    """
    if sys.platform != "win32":
        return
    try:
        hwnd = _window_hwnd(window)
        if not hwnd:
            return
        try:
            from System.Windows.Forms import FormStartPosition
            window.native.StartPosition = FormStartPosition.Manual
        except Exception as e:
            _log(f"设置窗口初始位置模式失败（继续摆正）：{e}")
        rect = _target_window_rect(hwnd)
        if rect:
            visible = bool(ctypes.windll.user32.IsWindowVisible(ctypes.c_void_p(hwnd)))
            _place_window(hwnd, rect, f"显示前摆正窗口(visible={int(visible)})")
    except Exception as e:
        _log(f"显示前摆正窗口失败：{e}")


def apply_default_window_size(window=None):
    """shown 之后的兜底：按同一份口径再摆一次（多屏 / DPI 变化 / 记忆越界时纠正）。"""
    if sys.platform != "win32":
        return
    try:
        hwnd = _window_hwnd(window) if window is not None else _hwnd_by_title()
        if not hwnd:
            return
        rect = _target_window_rect(hwnd)
        if rect:
            _place_window(hwnd, rect, "显示后校准窗口")
    except Exception as e:
        _log(f"设置默认窗口尺寸失败：{e}")


def prepare_frameless(window):
    """关闭 Mica 材质，保证自绘标题栏与侧边栏颜色一致；非 Windows 静默跳过。"""
    if sys.platform != "win32":
        return
    try:
        hwnd = int(window.native.Handle.ToInt64())
    except Exception:
        try:
            hwnd = ctypes.windll.user32.FindWindowW(None, APP_NAME)
        except Exception:
            return
    if not hwnd:
        return
    try:
        dwm = ctypes.windll.dwmapi
        h = ctypes.c_void_p(hwnd)
        # DWMWA_SYSTEMBACKDROP_TYPE=38, 3=NONE：关闭 Mica，避免颜色被调和
        none = ctypes.c_uint32(3)
        dwm.DwmSetWindowAttribute(h, 38, ctypes.byref(none), ctypes.sizeof(none))
    except Exception as e:
        _log(f"关闭 Mica 失败：{e}")
    # 补回窗口边框样式，让系统照常播放最大化/还原/最小化动画（外观仍由网页自绘）
    enable_native_frame_animation(hwnd)
    # 主窗口是普通窗口，创建时可能被系统临时放到置顶层，先退回来
    clear_topmost(hwnd, "启动")
    sync_window_corner(hwnd)


# ---------------- 原生窗口动画（最大化 / 还原 / 最小化） ----------------
# 参考 Electron / WorkBuddy 的无边框做法：WinForms 的 FormBorderStyle=None 会把
# WS_CAPTION / WS_THICKFRAME 等样式从窗口上摘掉，Windows 于是跳过最大化和还原
# 的系统动画（瞬间跳变）。这里把样式补回去，让 DWM 播放原生缩放动画；同时子类化
# 窗口过程，在 WM_NCCALCSIZE 里返回 0 把系统标题栏/边框占位收掉——整窗仍是我们
# 自己的客户区，自绘标题栏、圆角、阴影和现有拖动/缩放逻辑都不受影响。
_WS_CAPTION = 0x00C00000
_WS_THICKFRAME = 0x00040000
_WS_SYSMENU = 0x00080000
_WS_MINIMIZEBOX = 0x00020000
_WS_MAXIMIZEBOX = 0x00010000
_GWL_STYLE = -16
_GWLP_WNDPROC = -4
_WM_NCCALCSIZE = 0x0083
_WM_NCHITTEST = 0x0084
_HTCLIENT = 1
_SWP_NOSIZE = 0x0001
_SWP_NOMOVE = 0x0002
_SWP_NOZORDER = 0x0004
_SWP_NOACTIVATE = 0x0010
_SWP_FRAMECHANGED = 0x0020
_DWMWA_TRANSITIONS_FORCEDISABLED = 3
_FRAME_HOOK = {"hwnd": 0, "cb": None, "old": 0}


class _NCCALCSIZE_PARAMS(ctypes.Structure):
    _fields_ = [("rgrc", ctypes.wintypes.RECT * 3), ("lppos", ctypes.c_void_p)]


def _frame_wndproc(hwnd, msg, wparam, lparam):
    if msg == _WM_NCCALCSIZE and wparam:
        # 整窗通常全是客户区（返回 0，系统不再占标题栏/边框）。
        # 最大化时带 WS_THICKFRAME 的窗口会被系统向外多扩一圈不可见缩放边框
        # （外框比工作区大，标准窗口靠非客户区把它抵掉）；把客户区按这圈边框
        # 缩回去，页面就刚好铺满工作区、不压任务栏。
        try:
            u = ctypes.windll.user32
            u.IsZoomed.restype = ctypes.c_int
            u.IsZoomed.argtypes = [ctypes.c_void_p]
            if u.IsZoomed(ctypes.c_void_p(hwnd)):
                fx, fy = _frame_overhang(hwnd)
                if fx or fy:
                    params = ctypes.cast(lparam, ctypes.POINTER(_NCCALCSIZE_PARAMS)).contents
                    rc = params.rgrc[0]
                    rc.left += fx
                    rc.top += fy
                    rc.right -= fx
                    rc.bottom -= fy
        except Exception:
            pass
        return 0
    if msg == _WM_NCHITTEST:
        return _HTCLIENT  # 命中测试全按客户区；拖动与八向缩放仍走现有逻辑
    old = _FRAME_HOOK.get("old")
    if old:
        try:
            return ctypes.windll.user32.CallWindowProcW(
                ctypes.c_void_p(old), hwnd, msg, wparam, lparam)
        except Exception:
            pass
    return 0


def _maximized_client_rect(hwnd):
    """最大化窗口的可见内容区域（外框扣掉四周不可见缩放边框），用于和工作区比对。"""
    rect = _win_rect(hwnd)
    if not rect:
        return None
    fx, fy = _frame_overhang(hwnd)
    return (rect[0] + fx, rect[1] + fy,
            max(rect[2] - 2 * fx, 1), max(rect[3] - 2 * fy, 1))


def enable_native_frame_animation(hwnd):
    """给无边框窗口补回标准边框样式并子类化，恢复系统最大化/还原动画。可重复调用。"""
    if sys.platform != "win32" or not hwnd:
        return
    try:
        if _FRAME_HOOK.get("hwnd") == hwnd:
            return
        u = ctypes.windll.user32
        if ctypes.sizeof(ctypes.c_void_p) == 8:
            getl, setl = u.GetWindowLongPtrW, u.SetWindowLongPtrW
        else:
            getl, setl = u.GetWindowLongW, u.SetWindowLongW
        getl.restype = ctypes.c_ssize_t
        getl.argtypes = [ctypes.wintypes.HWND, ctypes.c_int]
        setl.restype = ctypes.c_ssize_t
        setl.argtypes = [ctypes.wintypes.HWND, ctypes.c_int, ctypes.c_ssize_t]
        u.CallWindowProcW.restype = ctypes.c_ssize_t
        u.CallWindowProcW.argtypes = [ctypes.c_void_p, ctypes.wintypes.HWND,
                                      ctypes.wintypes.UINT, ctypes.c_size_t, ctypes.c_ssize_t]
        wndproc = ctypes.WINFUNCTYPE(ctypes.c_ssize_t, ctypes.wintypes.HWND,
                                     ctypes.wintypes.UINT, ctypes.c_size_t, ctypes.c_ssize_t)
        cb = wndproc(_frame_wndproc)
        old = setl(hwnd, _GWLP_WNDPROC, ctypes.cast(cb, ctypes.c_void_p).value)
        _FRAME_HOOK.update(hwnd=hwnd, cb=cb, old=int(old) if old else 0)
        style = int(getl(hwnd, _GWL_STYLE))
        new_style = (style | _WS_CAPTION | _WS_THICKFRAME | _WS_SYSMENU
                     | _WS_MINIMIZEBOX | _WS_MAXIMIZEBOX)
        if new_style != style:
            setl(hwnd, _GWL_STYLE, new_style)
        u.SetWindowPos(hwnd, None, 0, 0, 0, 0,
                       _SWP_FRAMECHANGED | _SWP_NOMOVE | _SWP_NOSIZE
                       | _SWP_NOZORDER | _SWP_NOACTIVATE)
    except Exception as e:
        _log(f"启用原生窗口动画失败：{e}")


def set_window_transitions_disabled(hwnd, disabled):
    """临时关闭/恢复 DWM 窗口过渡动画（用于拖动还原、工作区兜底这类不该播动画的场合）。"""
    try:
        dwm = ctypes.windll.dwmapi
        val = ctypes.c_int(1 if disabled else 0)
        dwm.DwmSetWindowAttribute(ctypes.c_void_p(hwnd), _DWMWA_TRANSITIONS_FORCEDISABLED,
                                  ctypes.byref(val), ctypes.sizeof(val))
    except Exception:
        pass


# DWMWA_WINDOW_CORNER_PREFERENCE = 33（Win11 22000+）
# 0=交给系统决定（浮动时圆角、最大化时直角） 1=不圆角 2=圆角 3=小圆角
DWMWCP_DEFAULT = 0
DWMWCP_DONOTROUND = 1
# DWMWA_BORDER_COLOR = 34（Win11 22000+）：0xFFFFFFFE=不画边框 0xFFFFFFFF=默认
DWMWA_COLOR_DEFAULT = 0xFFFFFFFF
DWMWA_COLOR_NONE = 0xFFFFFFFE
_CORNER_STATE = {}


def sync_window_corner(hwnd):
    """窗口贴满屏幕/工作区时去掉圆角和边框，别在四角留「圆角矩形」的痕迹。

    无边框窗口只要系统没认成「最大化」（自己摆满工作区、全屏、瞬时吸附），
    就会继续按普通窗口裁 8px 圆角、画 1px 边框，四角露出一道灰色圆弧。
    判定同时看 IsZoomed 和「矩形是否贴满显示器/工作区」：
    贴满 = 不圆角 + 不画边框；浮动 = 交回系统默认（Win11 圆角 / Win10 直角）。
    """
    if sys.platform != "win32" or not hwnd:
        return
    try:
        u = ctypes.windll.user32
        u.IsZoomed.restype = ctypes.c_int
        u.IsZoomed.argtypes = [ctypes.c_void_p]
        zoomed = bool(u.IsZoomed(ctypes.c_void_p(hwnd)))
        filled = zoomed
        if not filled:
            try:
                rects = _monitor_rects(hwnd)
                cur = _win_rect(hwnd)
                if rects and (_rect_close(cur, rects[0], 3) or _rect_close(cur, rects[1], 3)):
                    filled = True   # 贴满整块显示器或整块工作区
            except Exception:
                filled = zoomed
        want = ((DWMWCP_DONOTROUND, DWMWA_COLOR_NONE) if filled
                else (DWMWCP_DEFAULT, DWMWA_COLOR_DEFAULT))
        if _CORNER_STATE.get(hwnd) == want:
            return
        _CORNER_STATE[hwnd] = want   # Win10 上这两个属性会返回错误，但不必反复重试
        dwm = ctypes.windll.dwmapi
        corner = ctypes.c_int(want[0])
        dwm.DwmSetWindowAttribute(ctypes.c_void_p(hwnd), 33,
                                  ctypes.byref(corner), ctypes.sizeof(corner))
        border = ctypes.c_uint(want[1])
        dwm.DwmSetWindowAttribute(ctypes.c_void_p(hwnd), 34,
                                  ctypes.byref(border), ctypes.sizeof(border))
    except Exception:
        pass


def _window_hwnd(window):
    """取主窗口 HWND（优先 pywebview 的 native.Handle，退回按标题查找）。"""
    try:
        return int(window.native.Handle.ToInt64())
    except Exception:
        return _hwnd_by_title()


def _hwnd_by_title():
    """后台线程专用：纯 Win32 按标题找主窗口，避免跨线程访问 WinForms 控件。"""
    try:
        u = ctypes.windll.user32
        u.FindWindowW.restype = ctypes.c_void_p
        u.FindWindowW.argtypes = [ctypes.c_wchar_p, ctypes.c_wchar_p]
        return u.FindWindowW(None, APP_NAME) or 0
    except Exception:
        return 0


class _MONITORINFO(ctypes.Structure):
    _fields_ = [("cbSize", ctypes.wintypes.DWORD),
                ("rcMonitor", ctypes.wintypes.RECT),
                ("rcWork", ctypes.wintypes.RECT),
                ("dwFlags", ctypes.wintypes.DWORD)]


def _monitor_rects(hwnd):
    """纯 Win32 取窗口所在显示器的 (屏幕矩形, 工作区矩形)，各为 (x, y, w, h)。

    任务栏停在上/下/左/右任意一边时，系统已在 rcWork 里扣掉它，所以工作区天然
    跟着任务栏位置走，不需要假定任务栏在哪一边；多显示器也各算各的。
    """
    u = ctypes.windll.user32
    u.MonitorFromWindow.restype = ctypes.c_void_p
    u.MonitorFromWindow.argtypes = [ctypes.c_void_p, ctypes.c_ulong]
    mon = u.MonitorFromWindow(ctypes.c_void_p(hwnd), 2)  # MONITOR_DEFAULTTONEAREST
    if not mon:
        return None
    mi = _MONITORINFO()
    mi.cbSize = ctypes.sizeof(mi)
    u.GetMonitorInfoW.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
    if not u.GetMonitorInfoW(ctypes.c_void_p(mon), ctypes.byref(mi)):
        return None
    def box(r):
        return (int(r.left), int(r.top), int(r.right - r.left), int(r.bottom - r.top))
    return (box(mi.rcMonitor), box(mi.rcWork))


def _monitor_work_area(hwnd):
    """只取工作区 (x, y, w, h)。"""
    rects = _monitor_rects(hwnd)
    return rects[1] if rects else None


def _win_rect(hwnd):
    r = ctypes.wintypes.RECT()
    ctypes.windll.user32.GetWindowRect(ctypes.c_void_p(hwnd), ctypes.byref(r))
    return (r.left, r.top, r.right - r.left, r.bottom - r.top)


WS_EX_TOPMOST = 0x00000008
_GWL_EXSTYLE = -20


def clear_topmost(hwnd, why=""):
    """主窗口必须是普通窗口：一旦处在置顶层就立刻退回，返回是否真的清过。

    只有置顶窗口才会压在其他软件上面，所以「点了别的软件还挡着它」只可能来自
    WS_EX_TOPMOST。系统、安装包、某些窗口管理工具（PowerToys 的置顶热键等）
    都可能把它塞进置顶层；这里做成幂等清理，顺手记一行日志，便于回头看是谁干的。
    提醒浮窗不走这里——它本来就该置顶。
    """
    if sys.platform != "win32" or not hwnd:
        return False
    try:
        u = ctypes.windll.user32
        u.GetWindowLongW.restype = ctypes.c_long
        u.GetWindowLongW.argtypes = [ctypes.c_void_p, ctypes.c_int]
        ex = u.GetWindowLongW(ctypes.c_void_p(hwnd), _GWL_EXSTYLE)
        if not (ex & WS_EX_TOPMOST):
            return False
        u.SetWindowPos(ctypes.c_void_p(hwnd), ctypes.wintypes.HWND(-2),  # HWND_NOTOPMOST
                       0, 0, 0, 0,
                       0x0001 | 0x0002 | 0x0010)  # NOSIZE | NOMOVE | NOACTIVATE
        _log(f"清除主窗口置顶（{why or '未说明'}）")
        return True
    except Exception as e:
        _log(f"清除置顶失败：{e}")
        return False


def _resize_rect(edge, rect, dx, dy, min_w, min_h):
    """八向缩放：按位移算出新的 (x, y, w, h)，未被拖动的边固定不动。

    edge 取 nw/ne/sw/se/n/s/w/e；缩到最小时不再继续变小，窗口也不会「缩到反向」。
    """
    x0, y0, w0, h0 = rect
    nx, ny, nw, nh = x0, y0, w0, h0
    left = "w" in edge
    right = "e" in edge
    top = "n" in edge
    bottom = "s" in edge
    if left:                              # 左边拖：右边缘固定
        nw = max(w0 - dx, min_w)
        nx = x0 + (w0 - nw)
    elif right:                           # 右边拖：左边缘固定
        nw = max(w0 + dx, min_w)
    if top:                               # 上边拖：下边缘固定
        nh = max(h0 - dy, min_h)
        ny = y0 + (h0 - nh)
    elif bottom:                          # 下边拖：上边缘固定
        nh = max(h0 + dy, min_h)
    return (nx, ny, nw, nh)



class _GUITHREADINFO(ctypes.Structure):
    _fields_ = [("cbSize", ctypes.wintypes.DWORD),
                ("flags", ctypes.wintypes.DWORD),
                ("hwndActive", ctypes.wintypes.HWND),
                ("hwndFocus", ctypes.wintypes.HWND),
                ("hwndCapture", ctypes.wintypes.HWND),
                ("hwndMenuOwner", ctypes.wintypes.HWND),
                ("hwndMoveSize", ctypes.wintypes.HWND),
                ("hwndCaret", ctypes.wintypes.HWND),
                ("rcCaret", ctypes.wintypes.RECT)]

GUI_INMOVESIZE = 0x0002


def _in_move_size_loop(hwnd=None):
    """当前是否正被用户拖动/缩放（系统的移动-缩放模态循环里）。

    拖动中窗口位置每帧都在变，这时如果后台监听还去 SetWindowPos 摆正，
    两边就会互相抢，肉眼看到的就是整屏连续闪烁，所以必须先让路。
    """
    if sys.platform != "win32":
        return False
    try:
        info = _GUITHREADINFO()
        info.cbSize = ctypes.sizeof(info)
        # 传 0 取前台线程的 GUI 状态；拖动时 hwndMoveSize 指向正在移动的窗口
        if not ctypes.windll.user32.GetGUIThreadInfo(0, ctypes.byref(info)):
            return False
        if not (info.flags & GUI_INMOVESIZE):
            return False
        if hwnd and info.hwndMoveSize:
            return int(info.hwndMoveSize) == int(hwnd)
        return True
    except Exception:
        return False


def _rect_close(a, b, tol=2):
    """矩形比较（容差 2px）：DWM 在最大化时偶尔会报 1px 的误差，
    用严格相等判断会每秒都认为「没对齐」，于是反复摆正、整屏闪。"""
    if not a or not b:
        return False
    return all(abs(int(x) - int(y)) <= tol for x, y in zip(a, b))


def _frame_overhang(hwnd):
    """补回标准边框样式后，最大化外框每边会多出一圈不可见缩放边框（物理像素）。

    我们的窗口用 WM_NCCALCSIZE 返回 0 把非客户区收掉了，这圈外扩会真实盖住工作区边缘
    和任务栏，所以写 MaximizedBounds 时要把它扣回来。返回 (fx, fy)。
    """
    try:
        if not _FRAME_HOOK.get("hwnd") or not hwnd:
            return 0, 0
        u = ctypes.windll.user32
        u.GetWindowLongPtrW.restype = ctypes.c_ssize_t
        u.GetWindowLongPtrW.argtypes = [ctypes.wintypes.HWND, ctypes.c_int]
        style = int(u.GetWindowLongPtrW(hwnd, _GWL_STYLE)) & 0xFFFFFFFF
        ex = int(u.GetWindowLongPtrW(hwnd, -20)) & 0xFFFFFFFF
        u.GetDpiForWindow.restype = ctypes.c_uint
        dpi = int(u.GetDpiForWindow(hwnd)) or 96
        r = ctypes.wintypes.RECT(0, 0, 0, 0)
        u.AdjustWindowRectExForDpi.argtypes = [
            ctypes.POINTER(ctypes.wintypes.RECT), ctypes.wintypes.DWORD,
            ctypes.wintypes.BOOL, ctypes.wintypes.DWORD, ctypes.wintypes.UINT]
        u.AdjustWindowRectExForDpi.restype = ctypes.wintypes.BOOL
        if not u.AdjustWindowRectExForDpi(ctypes.byref(r), style, False, ex, dpi):
            return 0, 0
        return max(-r.left, r.right), max(r.bottom, 0)
    except Exception:
        return 0, 0


def apply_maximized_bounds(window):
    """把“最大化”范围限制在当前显示器的工作区（WorkingArea）。

    无边框窗口用 SW_MAXIMIZE 时默认铺满整块屏幕，会盖住任务栏；而任务栏可能贴在
    上/下/左/右任意一边，甚至多显示器各自不同。用 WinForms 的 Screen.WorkingArea
    取当前窗口所在显示器去掉任务栏后的矩形，写进 Form.MaximizedBounds，
    系统在最大化时就会自动避让任务栏。返回工作区矩形，便于调用方比对。
    """
    if sys.platform != "win32":
        return None
    try:
        import System.Drawing as Drawing
        native = window.native
        hwnd = _window_hwnd(window)
        rects = _monitor_rects(hwnd)
        if not rects:
            return None
        mon, work = rects
        # WinForms 把 MaximizedBounds 直接当作 MINMAXINFO.ptMaxPosition，
        # 而系统要求该坐标相对“显示器左上角”，所以这里要减掉屏幕原点
        native.MaximizedBounds = Drawing.Rectangle(
            work[0] - mon[0], work[1] - mon[1], work[2], work[3])
        return work
    except Exception as e:
        _log(f"设置最大化边界失败：{e}")
        return None


def fit_maximized_hwnd(hwnd):
    """把已最大化的窗口摆到当前显示器工作区里，返回是否已对齐（纯 Win32，可后台调用）。

    任务栏换边、改分辨率、换显示器后，Windows 不会重新询问 WinForms 缓存下来的
    MaximizedBounds，已最大化的窗口会停在旧矩形上（盖住任务栏或底部留白）。
    这里先把窗口直接摆正（无闪烁）；摆不动时兜底做一次还原 + 重新最大化。
    用户正在拖动/缩放窗口时直接跳过，否则会和拖动循环抢位置，表现为整屏闪烁。
    """
    if sys.platform != "win32" or not hwnd:
        return False
    u = ctypes.windll.user32
    h = ctypes.c_void_p(hwnd)
    u.IsZoomed.restype = ctypes.c_int
    u.IsZoomed.argtypes = [ctypes.c_void_p]
    try:
        rect = _monitor_work_area(hwnd)
        if not rect or not u.IsZoomed(h):
            return False
        cur = _maximized_client_rect(hwnd)
        if _rect_close(cur, rect):
            return True
        if _in_move_size_loop(hwnd):
            return False  # 正在拖动：别插手，等松手后下一轮再对齐
        # 最大化外框四周带一圈不可见缩放边框，SetWindowPos 的目标要把这圈算回去
        fx, fy = _frame_overhang(hwnd)
        u.SetWindowPos(h, None, rect[0] - fx, rect[1] - fy,
                       rect[2] + 2 * fx, rect[3] + 2 * fy,
                       0x0004 | 0x0010)  # SWP_NOZORDER | SWP_NOACTIVATE
        time.sleep(0.15)
        cur = _maximized_client_rect(hwnd)
        # 偏差超过 8px 才用「还原 + 重新最大化」这种会闪的兜底手段
        if not _rect_close(cur, rect, tol=8):
            set_window_transitions_disabled(hwnd, True)
            u.ShowWindow(h, 9)  # SW_RESTORE
            u.ShowWindow(h, 3)  # SW_MAXIMIZE
            set_window_transitions_disabled(hwnd, False)
            cur = _maximized_client_rect(hwnd)
        ok = _rect_close(cur, rect)
        _log("最大化窗口跟到工作区 %d,%d %dx%d：%s" % (rect + ("已对齐" if ok else "仍不匹配",)))
        return ok
    except Exception as e:
        _log(f"跟随工作区失败：{e}")
        return False


def fit_maximized_window(window):
    """UI 线程版：先刷新 MaximizedBounds（供后续最大化用），再把当前窗口摆正。"""
    try:
        if not apply_maximized_bounds(window):
            return
        fit_maximized_hwnd(_window_hwnd(window))
    except Exception as e:
        _log(f"跟随工作区失败：{e}")


_WORK_AREA_WATCHING = False
# 标题栏拖动是否正在进行（拖动中后台工作区监听要让路，不能去摆正窗口）
_DRAG_STATE = {"active": False}
# 提醒浮窗的顶部拖动状态（和主窗口拖动各管各的，互不影响）
_REMIND_DRAG_STATE = {"active": False}
# 四角缩放是否正在进行（和拖动一样是独占的鼠标操作）
_RESIZE_STATE = {"active": False}
# 窗口最小尺寸（逻辑像素，与 create_window 的 min_size 一致）。
# 只是兜底默认值，main() 启动时会按「屏幕工作区的 1/4」重算并覆盖。
MIN_WIN_W, MIN_WIN_H = 900, 600


def start_work_area_watcher(window, interval=0.25):
    """后台盯着工作区：任务栏换边、改分辨率、换显示器后让最大化窗口跟上。

    只做 Win32 调用（不碰 WinForms 控件），因此可以安全地在后台线程跑。
    除了工作区变化，也会顺手纠正“系统用旧边界最大化”的情况（例如 Win+↑）。
    """
    global _WORK_AREA_WATCHING
    if sys.platform != "win32" or _WORK_AREA_WATCHING:
        return
    _WORK_AREA_WATCHING = True

    def worker():
        u = ctypes.windll.user32
        u.IsWindowVisible.restype = ctypes.c_int
        u.IsIconic.restype = ctypes.c_int
        last_area = None
        failed_area = None  # 已经试过但没摆正的目标，避免每秒重复折腾
        mismatch = 0        # 连续几次发现没对齐：要连续 2 次才动手，避开拖动中的瞬时位置
        saved_rect = _rect_list(load_settings().get("win_rect"))
        cand_rect = None    # 候选矩形：连续 4 次（约 1 秒）不变才认为用户停手了
        cand_count = 0
        while True:
            time.sleep(interval)
            try:
                hwnd = _hwnd_by_title()
                if not hwnd:
                    continue
                # 主窗口不许置顶：切到别的软件时它必须让到后面去
                clear_topmost(hwnd, "工作区监听")
                # 隐藏到托盘 / 最小化时不处理，回来时由 shown、win_toggle_max 重算
                if not u.IsWindowVisible(ctypes.c_void_p(hwnd)):
                    continue
                if u.IsIconic(ctypes.c_void_p(hwnd)):
                    continue
                # 最大化时把 DWM 圆角关掉，否则贴满工作区后四角会露出圆弧痕迹
                sync_window_corner(hwnd)
                area = _monitor_work_area(hwnd)
                if not area:
                    continue
                if area != last_area:
                    if last_area is not None:
                        _log("工作区变化：%s -> %s" % (last_area, area))
                    last_area = area
                    failed_area = None
                    mismatch = 0
                if failed_area == area:
                    continue
                if not u.IsZoomed(ctypes.c_void_p(hwnd)):
                    mismatch = 0
                    # 非最大化时顺手记录窗口矩形：pywebview 自己处理的标题栏拖动、
                    # Win+方向键吸附都会走这里，连续 4 次位置不变（约 1 秒）才写盘，
                    # 拖动过程中不落盘，也就不会把半路的位置存进去
                    if _DRAG_STATE.get("active") or _RESIZE_STATE.get("active"):
                        cand_rect, cand_count = None, 0
                    else:
                        cur = _win_rect(hwnd)
                        if cand_rect == cur:
                            cand_count += 1
                        else:
                            cand_rect, cand_count = cur, 1
                        if cand_count == 4 and (saved_rect is None or
                                                any(abs(a - b) > 2 for a, b in zip(saved_rect, cur))):
                            save_window_rect(hwnd)
                            saved_rect = tuple(int(v) for v in cur)
                    continue  # 非最大化状态，下次最大化时按新工作区算
                # 用户正在拖动 / 缩放：位置每帧都在变，绝不能插手，否则两边抢位置会闪屏
                if _DRAG_STATE.get("active") or _in_move_size_loop(hwnd):
                    mismatch = 0
                    continue
                if _rect_close(_maximized_client_rect(hwnd), area):
                    mismatch = 0
                    continue
                mismatch += 1
                if mismatch < 2:
                    continue  # 先观察一轮，可能是最大化动画还没结束
                if not fit_maximized_hwnd(hwnd):
                    failed_area = area
                    _log("窗口未跟到工作区 %s，稍后随下次最大化重算" % (area,))
            except Exception as e:
                _log(f"工作区监听异常：{e}")

    threading.Thread(target=worker, name="work-area-watch", daemon=True).start()


def main():
    global MIN_WIN_W, MIN_WIN_H
    setup_logging()
    instance_lock = acquire_instance_lock()
    if not instance_lock:
        return
    _log("单实例锁已获取")
    # 必须在创建任何窗口之前：给 WebView2 追加启动参数（--no-sandbox / --disable-gpu）
    patch_webview2_args()

    # 首次打开窗口 = 屏幕工作区的 3/4；四角缩放的最小尺寸 = 工作区的 2/3。
    # 这里量到的还是 DPI 未感知的逻辑像素（pywebview 要到 start() 才 SetProcessDPIAware），
    # 而 create_window 的 width/height/min_size 也按逻辑像素处理，两者单位一致。
    _, _, wa_w, wa_h = work_area()
    win_w, win_h = max(wa_w * 3 // 4, 480), max(wa_h * 3 // 4, 360)
    MIN_WIN_W, MIN_WIN_H = max(wa_w * 2 // 3, 360), max(wa_h * 2 // 3, 280)
    _log(f"工作区 {wa_w}x{wa_h}，默认窗口 {win_w}x{win_h}，最小尺寸 {MIN_WIN_W}x{MIN_WIN_H}")

    app = App()
    api = Api(app)
    html = res_path(os.path.join("web", "index.html"))
    # 窗口底色跟着主题走：深色用户启动时不会先闪一帧白底
    bg = "#202020" if resolved_theme() == "dark" else "#F3F3F3"
    app.window = webview.create_window(
        APP_NAME, html, js_api=api,
        width=win_w, height=win_h, min_size=(MIN_WIN_W, MIN_WIN_H),
        background_color=bg, text_select=False,
        frameless=True, easy_drag=False)
    # 窗口第一次显示之前就摆好位置/尺寸、关掉 Mica：否则会先以默认矩形和带 Mica 的
    # 底色显示一帧，再被 shown 里的回调挪走/改色，视觉上就是「打开时闪一下」
    app.window.events.before_show += apply_window_geometry_before_show
    app.window.events.before_show += prepare_frameless
    # 打开时的尺寸：屏幕工作区的 3/4 并居中（必须在窗口显示后按物理像素摆，见函数内说明）
    app.window.events.shown += apply_default_window_size
    # 自绘标题栏：窗口显示后关闭 Mica，保证标题栏与侧边栏颜色一致。
    app.window.events.shown += prepare_frameless
    # 无边框窗口最大化默认铺满整屏会盖住任务栏，这里限制到显示器工作区
    app.window.events.shown += apply_maximized_bounds
    # 任务栏换边 / 改分辨率 / 换显示器后，让已最大化的窗口跟着走到新工作区
    app.window.events.shown += start_work_area_watcher
    # 拖到另一块显示器 / 系统用旧边界最大化的情况，都由后台的工作区监听在 1 秒内纠正，
    # 这里不再挂 moved 回调（它每次移动都会触发，且回调参数是 (x, y) 而非窗口对象）
    # 点 X 时按设置决定：默认隐藏到托盘，或真正退出。
    # pywebview 约定：closing 回调返回 False 才取消关闭（True 表示继续关闭）。
    def on_closing():
        # 关窗口前先记下当前位置和大小（最大化时这个函数内部会跳过，保留上次浮动矩形）
        save_window_rect()
        try:
            close_action = load_settings().get("close_action", "tray")
        except Exception:
            close_action = "tray"
        if close_action == "tray":
            app.window.hide()
            return False  # 取消真正关闭，仅隐藏到托盘
        # 直接退出：走统一清理（热键线程 + 托盘 + 窗口）
        app._tray_quit()
        return True
    app.window.events.closing += on_closing

    # 桌面右上角独立提醒浮窗：无边框、置顶、初始隐藏，与主窗口共享 api
    remind_html = res_path(os.path.join("web", "reminder.html"))
    sw, sh = screen_size()
    rw, rh = 400, 300
    remind_bg = "#202020" if resolved_theme() == "dark" else "#FFFFFF"
    app.remind_win = webview.create_window(
        "待办提醒", remind_html, js_api=api,
        width=rw, height=rh, x=sw - rw - 16, y=16,
        frameless=True, on_top=True, hidden=True, resizable=False,
        easy_drag=False,  # 关掉整窗可拖：否则完成情况输入框/按钮按下也会拖动窗口
        background_color=remind_bg, text_select=False)
    def on_remind_closing():
        # 提醒窗点关闭只隐藏，不销毁（返回 False 取消关闭）。
        # 必须同时释放队列占位：否则被 Alt+F4 关掉的这条会一直占着「正在显示」，
        # 后面排队的提醒要等 10 分钟超时才会换上来。
        try:
            app.remind_win.hide()
        except Exception:
            pass
        # 与 hide_reminder / resize_reminder 同一把锁：resize 回调持锁读这些标记，
        # 锁外修改会留下检查-执行窗口，刚隐藏的窗口可能被并发量高回调重新顶出来
        with app._reminder_win_lock:
            app._reminder_visible = False
            app._pending_show = False
            app._reminder_token = ""
        try:
            app.reminder_done()
        except Exception as e:
            _log(f"提醒窗关闭后切换下一条失败：{e}")
        return False
    app.remind_win.events.closing += on_remind_closing

    # 托盘右键自绘菜单：无边框、置顶、初始隐藏的小窗，右键时由 open_tray_menu() 定位并显示。
    # 底色跟着主题走，深色模式下不闪白。
    tray_html = res_path(os.path.join("web", "tray.html"))
    tray_bg = "#2C2C2C" if resolved_theme() == "dark" else "#FFFFFF"
    app.tray_win = webview.create_window(
        "托盘菜单", tray_html, js_api=api,
        width=176, height=174, frameless=True, on_top=True, hidden=True,
        resizable=False, background_color=tray_bg, text_select=False)
    def on_tray_menu_closing():
        app.hide_tray_menu()
        return False
    app.tray_win.events.closing += on_tray_menu_closing

    app.setup_tray()
    # 全局快捷键功能已移除：不再注册 Ctrl+Alt+N / Ctrl+Alt+R，
    # 避免占用系统组合键。setup_hotkeys 及热键相关接口保留但不启用。
    threading.Thread(target=app.reminder_loop, daemon=True).start()
    threading.Thread(target=app.auto_backup_loop, daemon=True).start()
    threading.Thread(target=app.update_loop, daemon=True).start()
    _log("进入 webview.start()")
    webview.start(private_mode=False)
    _log("webview.start() 已返回，程序退出")

if __name__ == "__main__":
    try:
        main()
    except Exception:
        _log("main() 异常：\n" + traceback.format_exc())
