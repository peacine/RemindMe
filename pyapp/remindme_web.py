# -*- coding: utf-8 -*-
"""
RemindMe - Windows 待办提醒工具（Web 界面版）
pywebview(WebView2) + SQLite + pystray 托盘 + PyInstaller 单文件打包
数据目录: %LOCALAPPDATA%\\RemindMe
"""
import os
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
from datetime import datetime, timedelta, date
from pathlib import Path

import webview
import pystray
from PIL import Image, ImageDraw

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
LOG_PATH = os.path.join(app_dir(), "runtime.log")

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
            text = "RemindMe 已在运行，请查看屏幕右下角的系统托盘图标。"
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

def res_path(rel):
    if getattr(sys, "frozen", False):
        root = getattr(sys, "_MEIPASS", os.path.dirname(sys.executable))
    else:
        root = os.path.dirname(os.path.abspath(__file__))
    return os.path.join(root, rel)

def load_settings():
    try:
        with open(SETTINGS_PATH, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {}

def save_settings(s):
    try:
        with open(SETTINGS_PATH, "w", encoding="utf-8") as f:
            json.dump(s, f, ensure_ascii=False, indent=2)
    except Exception:
        pass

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

    def conn(self):
        c = sqlite3.connect(self.path, check_same_thread=False)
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
            st = cfg.get('st', '09:00'); et = cfg.get('et', '10:00')
            sd = cls._hm_to_dt(base.date(), st)
            ed = cls._hm_to_dt(base.date(), et)
            if ed and sd and ed <= sd:
                ed += timedelta(days=1)
            return sd, ed
        if rule == 'weekly':
            sw = int(cfg.get('sw', 0)); ew = int(cfg.get('ew', sw))
            st = cfg.get('st', '09:00'); et = cfg.get('et', '18:00')
            monday = base.date() - timedelta(days=base.weekday())
            sd = cls._hm_to_dt(monday + timedelta(days=sw), st)
            off = (ew - sw) % 7
            ed = cls._hm_to_dt(monday + timedelta(days=sw + off), et)
            if ed and sd and ed <= sd:
                ed += timedelta(weeks=1)
            return sd, ed
        if rule == 'monthly':
            sd = int(cfg.get('sd', 1)); ed = int(cfg.get('ed', sd))
            st = cfg.get('st', '09:00'); et = cfg.get('et', '18:00')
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

    @classmethod
    def _next_occurrence(cls, rule, cfg, base=None):
        """按重复规则与配置推算下一次的 (start_at, due_at)。
        cfg 结构（周几 0=周一 … 6=周日）：
          daily:   {}
          weekly:  {sw:开始周几, st:'HH:MM', ew:结束周几, et:'HH:MM'}
          monthly: {sd:开始日, st:'HH:MM', ed:结束日, et:'HH:MM'}
        """
        base = base or datetime.now()
        cfg = cfg or {}
        if rule == 'daily':
            # 每天：用配置的起止时分，日期为 base 次日
            st = cfg.get('st', '09:00'); et = cfg.get('et', '10:00')
            nd = base.date() + timedelta(days=1)
            sd = cls._hm_to_dt(nd, st)
            ed = cls._hm_to_dt(nd, et)
            if ed and sd and ed <= sd:
                ed += timedelta(days=1)
            return sd, ed
        if rule == 'weekly':
            sw = int(cfg.get('sw', 0)); ew = int(cfg.get('ew', sw))
            st = cfg.get('st', '09:00'); et = cfg.get('et', '18:00')
            # 找 base 之后（含当天若尚未过）下一个开始周几
            # Python weekday(): 周一=0 … 周日=6，与前端约定一致，无需转换
            cur = base.weekday()
            delta = (sw - cur) % 7
            if delta == 0 and cls._hm_to_dt(base.date(), st) and cls._hm_to_dt(base.date(), st) > base:
                delta = 0
            elif delta == 0:
                delta = 7
            start_date = base.date() + timedelta(days=delta)
            sd = cls._hm_to_dt(start_date, st)
            # 结束周几相对开始周几的偏移
            off = (ew - sw) % 7
            if off == 0:
                ed = sd
            else:
                ed = cls._hm_to_dt(start_date + timedelta(days=off), et)
            return sd, ed
        if rule == 'monthly':
            sd = int(cfg.get('sd', 1)); ed = int(cfg.get('ed', sd))
            st = cfg.get('st', '09:00'); et = cfg.get('et', '18:00')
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
            week = max(1, min(53, int(flt.get("week") or 1)))
            try:
                start = datetime.fromisocalendar(year, week, 1)
            except ValueError:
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
        """每个待办默认两条提醒：开始时间(start) + 结束时间(due，应用提前提醒)。"""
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
            c.execute("UPDATE todos SET status=1,completed_at=?,is_archived=1,complete_notes=?,in_progress=0 WHERE id=?",
                      (now, notes or "", tid))
            c.execute("UPDATE reminders SET is_triggered=1 WHERE todo_id=? AND is_triggered=0", (tid,))
            # 重复待办：归档当前条后，按规则+配置生成下一条未完成待办
            rule = t.get("repeat_rule") or 'none'
            if rule != 'none':
                cfg_raw = t.get("repeat_config") or ''
                try:
                    cfg = json.loads(cfg_raw) if cfg_raw else {}
                except Exception:
                    cfg = {}
                base = self._dt(t.get("due_at")) or now_dt
                next_start, next_due = self._next_occurrence(rule, cfg, base)
                if not next_due:
                    # 无配置（旧数据）回退：按规则平移，时分沿用当前待办
                    step = {'daily': timedelta(days=1), 'weekly': timedelta(weeks=1),
                            'monthly': timedelta(weeks=4)}.get(rule, timedelta(days=1))
                    next_due = base + step
                    if t.get("start_at") and t.get("due_at"):
                        next_start = next_due - (self._dt(t["due_at"]) - self._dt(t["start_at"]))
                if next_due:
                    row2 = c.execute("SELECT MIN(sort_order) m FROM todos").fetchone()
                    first = (row2["m"] if row2 and row2["m"] is not None else 0) - 1
                    cur = c.execute("""INSERT INTO todos
                        (title,notes,start_at,due_at,priority,remind_before,created_at,repeat_rule,sort_order,repeat_config)
                        VALUES(?,?,?,?,?,?,?,?,?,?)""",
                        (t["title"], t.get("notes",""), self._ts(next_start), self._ts(next_due),
                         t.get("priority",1), t.get("remind_before",0), now, rule, first, cfg_raw))
                    self._rebuild(c, cur.lastrowid, next_start, next_due, t.get("remind_before",0))

    def restore(self, tid):
        with self.conn() as c:
            c.execute("UPDATE todos SET status=0,completed_at=NULL,is_archived=0,complete_notes='',in_progress=0 WHERE id=?", (tid,))
            # 恢复为待办后重建提醒，否则该待办不会再提醒
            row = c.execute("SELECT * FROM todos WHERE id=?", (tid,)).fetchone()
            if row:
                t = dict(row)
                self._rebuild(c, tid, self._dt(t.get("start_at")), self._dt(t.get("due_at")), t.get("remind_before", 0))

    def update_complete_notes(self, tid, notes):
        with self.conn() as c:
            c.execute("UPDATE todos SET complete_notes=? WHERE id=?", (notes or "", tid))

    def set_in_progress(self, tid, value=True, rid=None):
        """进入进行中：开始提醒不再弹，到期提醒改到真正的结束时间再弹一次。

        rid 为当前弹窗对应的提醒（提醒循环已先把它标记为已触发）：
        若它是「提前提醒」先弹的到期提醒，这里会重新排到 due_at，
        避免点了「进行中」后结束时间反而不再提醒。
        """
        with self.conn() as c:
            c.execute("UPDATE todos SET in_progress=? WHERE id=?", (1 if value else 0, tid))
            if not value:
                return
            # 进行中后不再需要开始提醒
            c.execute("UPDATE reminders SET is_triggered=1 WHERE todo_id=? AND kind='start' AND is_triggered=0", (tid,))
            row = c.execute("SELECT due_at FROM todos WHERE id=?", (tid,)).fetchone()
            due = self._dt(row["due_at"]) if row else None
            now = datetime.now()
            if due and due > now:
                # 结束时间未到：保留唯一一条到期提醒，并在结束时间准点弹出
                cur = c.execute("UPDATE reminders SET fire_at=?,is_triggered=0 WHERE todo_id=? AND kind='due'",
                                (self._ts(due), tid))
                if cur.rowcount == 0:  # 旧数据可能没有到期提醒，补一条
                    c.execute("INSERT INTO reminders(todo_id,fire_at,kind) VALUES(?,?,'due')",
                              (tid, self._ts(due)))
            else:
                # 结束时间已过（或没有结束时间）：不再重复弹出
                c.execute("UPDATE reminders SET is_triggered=1 WHERE todo_id=? AND kind='due'", (tid,))

    def due_reminders(self):
        now = self._ts(datetime.now())
        with self.conn() as c:
            rows = c.execute("""SELECT r.id rid, r.snooze_count, r.kind rkind, t.*
                FROM reminders r JOIN todos t ON t.id=r.todo_id
                WHERE r.is_triggered=0 AND r.fire_at<=? AND t.is_archived=0
                ORDER BY r.fire_at""", (now,)).fetchall()
        return [dict(r) for r in rows]

    def mark_triggered(self, rid):
        with self.conn() as c:
            c.execute("UPDATE reminders SET is_triggered=1 WHERE id=?", (rid,))

    def snooze(self, rid, minutes):
        fire = self._ts(datetime.now() + timedelta(minutes=minutes))
        with self.conn() as c:
            c.execute("""UPDATE reminders SET fire_at=?,is_triggered=0,snooze_count=snooze_count+1
                WHERE id=?""", (fire, rid))

    def snooze_todo(self, tid, minutes):
        due = datetime.now() + timedelta(minutes=minutes)
        t = self.get(tid)
        if t:
            t["due_at"] = due
            t["remind_before"] = 0
            self.update(t)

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
        return "全部"
    if kind == "this_week":
        return "本周"
    if kind == "this_month":
        return "本月"
    if kind == "this_year":
        return f"{now.year}年"
    if kind == "year":
        return f"{y}年"
    if kind == "month":
        return f"{y}年{int(flt.get('month') or 1)}月"
    if kind == "week":
        return f"{y}年第{int(flt.get('week') or 1)}周"
    return "归档"

def export_csv(items, path):
    with open(path, "w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f)
        w.writerow(["标题", "备注", "完成情况", "开始时间", "结束时间", "完成时间", "创建时间"])
        for t in items:
            w.writerow([t["title"], t["notes"] or "", t.get("complete_notes") or "",
                        t.get("start_at") or "", t["due_at"] or "",
                        t["completed_at"] or "", t["created_at"]])

def export_txt(items, path):
    """纯文本导出：字段用制表符分隔，便于复制到 Excel/记事本，中文不乱码。"""
    lines = ["\t".join(["标题", "备注", "完成情况", "开始时间", "结束时间", "完成时间", "创建时间"])]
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
    head = ["标题", "备注", "完成情况", "开始时间", "结束时间", "完成时间", "创建时间"]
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
    ws.append(["标题", "备注", "完成情况", "开始时间", "结束时间", "完成时间", "创建时间"])
    for c in ws[1]:
        c.font = Font(bold=True); c.fill = PatternFill("solid", fgColor="DDEBF7")
    for t in items:
        ws.append([t["title"], t["notes"] or "", t.get("complete_notes") or "",
                   t.get("start_at") or "", t["due_at"] or "",
                   t["completed_at"] or "", t["created_at"]])
    for i, w in enumerate([28, 40, 34, 20, 20, 20, 20], 1):
        ws.column_dimensions[chr(64 + i)].width = w
    wb.save(path)

def export_pdf(items, path):
    from reportlab.lib.pagesizes import A4, landscape
    from reportlab.lib import colors
    from reportlab.lib.units import mm
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.cidfonts import UnicodeCIDFont
    from reportlab.platypus import SimpleDocTemplate, Table, TableStyle
    pdfmetrics.registerFont(UnicodeCIDFont("STSong-Light"))
    doc = SimpleDocTemplate(path, pagesize=landscape(A4), leftMargin=15*mm, rightMargin=15*mm)
    data = [["标题", "备注", "完成情况", "开始时间", "结束时间", "完成时间"]]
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
                    return "开始时间格式无效，应为 年-月-日 时:分"
                data["start_at"] = start
            if data.get("due_at"):
                due = self._db._ensure_dt(data["due_at"])
                if due is None:
                    return "结束时间格式无效，应为 年-月-日 时:分"
                data["due_at"] = due
            if start and due and due < start:
                return "结束时间不能早于开始时间"
            if data.get("id"):
                self._db.update(data)
            else:
                self._db.add(data)
            return None
        except Exception as e:
            return str(e)

    def complete(self, tid, notes=""):
        self._db.complete(tid, notes)

    def update_complete_notes(self, tid, notes=""):
        self._db.update_complete_notes(tid, notes)

    def set_in_progress(self, tid, value=True, rid=None):
        self._db.set_in_progress(tid, value, rid)

    def delete(self, tid):
        self._db.delete(tid)

    def delete_many(self, ids):
        return self._db.delete_many(ids)

    def restore(self, tid):
        self._db.restore(tid)

    def snooze_todo(self, tid, minutes):
        self._db.snooze_todo(tid, minutes)

    def snooze(self, rid, minutes):
        self._db.snooze(rid, minutes)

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
            if not was_max:
                # 系统偶尔不认 MaximizedBounds（例如刚换过任务栏位置），兜底摆正
                fit_maximized_window(self._app.window)
            return not was_max
        except Exception as e:
            _log("最大化切换失败: %s" % e)
            return False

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

    def hide_reminder(self):
        """隐藏桌面提醒浮窗（提醒页内按钮调用）。"""
        try:
            if self._app.remind_win:
                self._app.remind_win.hide()
        except Exception as e:
            _log("隐藏提醒窗失败: %s" % e)

    def resize_reminder(self, height):
        """调整桌面提醒浮窗高度（展开/收起完成情况输入框时调用，左上角固定）。"""
        try:
            if self._app.remind_win:
                from webview.window import FixPoint
                self._app.remind_win.resize(400, int(height), FixPoint.NORTH | FixPoint.WEST)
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
        s = load_settings(); s[key] = value; save_settings(s)

    def get_autostart(self):
        return is_autostart()

    def toggle_autostart(self):
        new = not is_autostart()
        set_autostart(new)
        return new

    def db_path(self):
        return DB_PATH

    def _choose_open_path(self):
        """打开文件对话框选择备份文件（UI 线程）。"""
        window = webview.windows[0]
        def show():
            return window.create_file_dialog(
                webview.OPEN_DIALOG, allow_multiple=False,
                file_types=('数据库文件 (*.db)', '所有文件 (*.*)'))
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
            return {"ok": False, "msg": "已取消"}
        path = result if isinstance(result, str) else result[0]
        if not str(path).lower().endswith('.db'):
            path = str(path) + '.db'
        try:
            shutil.copy2(DB_PATH, path)
            return {"ok": True, "msg": f"已备份到 {path}"}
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
        """弹出文件夹选择框，返回选中的目录；取消返回空串。"""
        window = webview.windows[0]
        def show():
            return window.create_file_dialog(webview.FOLDER_DIALOG, allow_multiple=False)
        result = None
        try:
            native = window.native
            if native.InvokeRequired:
                from System import Func, Object
                result = native.Invoke(Func[Object](show))
            else:
                result = show()
        except Exception as e:
            _log(f"选择备份目录 UI 线程调度失败，回退直接调用: {e}")
        if result is None:
            try:
                result = show()
            except Exception as e:
                _log(f"选择备份目录失败: {e}")
                return ""
        return self._normalize_dir(result)

    def set_backup_dir(self, path):
        s = load_settings(); s["backup_dir"] = self._normalize_dir(path); save_settings(s)

    def set_auto_backup(self, enabled):
        s = load_settings(); s["auto_backup"] = bool(enabled); save_settings(s)
        return bool(enabled)

    def get_backup_info(self):
        """返回自动备份状态：是否开启、目录、上次备份时间。"""
        s = load_settings()
        return {
            "enabled": bool(s.get("auto_backup", False)),
            "dir": self._normalize_dir(s.get("backup_dir", "")),
            "last": s.get("last_backup", ""),
        }

    def auto_backup_tick(self):
        """整点自动备份：由定时线程每小时调用一次。
        仅当开启且目录有效时执行；同一小时只备份一次。"""
        s = load_settings()
        if not s.get("auto_backup"):
            return
        backup_dir = self._normalize_dir(s.get("backup_dir", ""))
        if not backup_dir or not os.path.isdir(backup_dir):
            _log(f"自动备份跳过：目录无效 ({backup_dir})")
            return
        # 顺手把旧格式（数组）的目录规整成字符串，避免每次都走兼容分支
        if s.get("backup_dir") != backup_dir:
            s["backup_dir"] = backup_dir
            save_settings(s)
        stamp = datetime.now().strftime("%Y%m%d_%H")
        if s.get("last_backup") == stamp:
            return  # 本小时已备份
        try:
            path = os.path.join(backup_dir, f"RemindMe备份_{datetime.now():%Y%m%d_%H%M}.db")
            shutil.copy2(DB_PATH, path)
            s["last_backup"] = stamp
            save_settings(s)
            _log(f"自动备份成功：{path}")
        except Exception as e:
            _log(f"自动备份失败：{e}")

    def restore_data(self):
        """从用户选择的 .db 备份恢复；恢复前先把当前库另存为 .bak。
        注意：不能命名为 restore，否则会覆盖上面的归档恢复 restore(tid)。"""
        result = self._choose_open_path()
        if not result:
            return {"ok": False, "msg": "已取消"}
        path = result if isinstance(result, str) else result[0]
        try:
            # 校验是有效 sqlite 且含 todos 表
            check = sqlite3.connect(path)
            cols = {r[1] for r in check.execute("PRAGMA table_info(todos)")}
            check.close()
            if 'title' not in cols:
                return {"ok": False, "msg": "所选文件不是有效的 RemindMe 数据库"}
            # 先备份当前库
            bak = DB_PATH + '.bak'
            try:
                shutil.copy2(DB_PATH, bak)
            except Exception:
                pass
            shutil.copy2(path, DB_PATH)
            # 触发迁移，兼容旧备份缺少的新字段
            self._db = Database(DB_PATH)
            return {"ok": True, "msg": "备份已恢复，界面将重新加载"}
        except Exception as e:
            return {"ok": False, "msg": str(e)}

    def _choose_save_path(self, ext, label="全部", prefix="RemindMe归档"):
        """文件对话框必须在 UI 线程打开；JS API 默认在桥接线程执行。"""
        window = webview.windows[0]
        safe = "".join(ch for ch in label if ch not in '\\/:*?"<>|')
        all_types = {
            'xlsx': 'Excel 文件 (*.xlsx)',
            'csv': 'CSV 文件 (*.csv)',
            'txt': 'TXT 文件 (*.txt)',
            'md': 'Markdown 文件 (*.md)',
            'json': 'JSON 文件 (*.json)',
            'pdf': 'PDF 文件 (*.pdf)',
        }
        if ext == 'db':
            types = ('数据库文件 (*.db)',)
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
            return {"ok": False, "msg": "已取消"}
        path = result if isinstance(result, str) else result[0]
        try:
            writers[fmt](items, path)
            return {"ok": True, "msg": f"已导出 {label} 的 {len(items)} 条记录（{fmt.upper()}）"}
        except Exception as e:
            return {"ok": False, "msg": str(e)}

    def export(self, fmt, flt):
        items = self._db.archived(flt)
        if not items:
            return {"ok": False, "msg": "当前筛选范围内没有归档记录"}
        return self._write_export(fmt, items, filter_label(flt))

    def export_ids(self, fmt, ids):
        items = self._db.by_ids(ids)
        if not items:
            return {"ok": False, "msg": "没有选中的归档记录"}
        return self._write_export(fmt, items, f"勾选{len(items)}条")

# ---------------- 托盘 + 提醒 ----------------
class App:
    def __init__(self):
        self.db = Database()
        self.window = None
        self.remind_win = None
        self.tray = None
        self.running = True
        self._hotkey_thread_id = None
        self._backup_checked_on_start = True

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
        """注册全局热键：Ctrl+Alt+N 新建待办，Ctrl+Alt+R 显示/隐藏窗口。
        Windows 要求 RegisterHotKey 与 GetMessage 在同一线程，故独立线程持有消息队列。
        热键不可用时（被占用/非 Windows）静默降级，不影响主程序。"""
        if sys.platform != 'win32':
            return
        def loop():
            try:
                user32 = ctypes.windll.user32
                kernel32 = ctypes.windll.kernel32
                self._hotkey_thread_id = kernel32.GetCurrentThreadId()
                MOD_CONTROL, MOD_ALT = 0x0002, 0x0001
                VK_N, VK_R = 0x4E, 0x52
                WM_HOTKEY, WM_QUIT = 0x0312, 0x0012
                ok_n = user32.RegisterHotKey(None, 1, MOD_CONTROL | MOD_ALT, VK_N)
                ok_r = user32.RegisterHotKey(None, 2, MOD_CONTROL | MOD_ALT, VK_R)
                _log(f"全局热键注册 new={ok_n} toggle={ok_r}")
                from ctypes import wintypes
                msg = wintypes.MSG()
                while self.running:
                    ret = user32.GetMessageW(ctypes.byref(msg), None, 0, 0)
                    if ret in (0, -1):
                        break
                    if msg.message == WM_HOTKEY:
                        if msg.wParam == 1:
                            self._tray_new()
                        elif msg.wParam == 2:
                            self._toggle_window()
                    user32.TranslateMessage(ctypes.byref(msg))
                    user32.DispatchMessageW(ctypes.byref(msg))
                if ok_n:
                    user32.UnregisterHotKey(None, 1)
                if ok_r:
                    user32.UnregisterHotKey(None, 2)
            except Exception as e:
                _log(f"全局热键线程异常（已忽略）: {e}")

        threading.Thread(target=loop, daemon=True).start()

    def _toggle_window(self, *_):
        if not self.window:
            return
        try:
            native = self.window.native
            visible = bool(native.Visible)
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
        menu = pystray.Menu(
            pystray.MenuItem("显示主窗口", self._tray_show, default=True),
            pystray.MenuItem("新建待办", self._tray_new),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem("退出", self._tray_quit),
        )
        self.tray = pystray.Icon(APP_NAME, self.make_icon(), APP_NAME, menu)
        threading.Thread(target=self.tray.run, daemon=True).start()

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

    def _tray_quit(self, *_):
        self.running = False
        # 让全局热键线程的 GetMessage 退出，避免残留
        try:
            if self._hotkey_thread_id:
                ctypes.windll.user32.PostThreadMessageW(self._hotkey_thread_id, 0x0012, 0, 0)
        except Exception:
            pass
        try:
            if self.tray: self.tray.stop()
        except Exception:
            pass
        try:
            if self.window: self.window.destroy()
        except Exception:
            pass
        os._exit(0)

    def notify(self, title, msg):
        try:
            if self.tray: self.tray.notify(msg, title)
        except Exception:
            pass

    def reminder_loop(self):
        while self.running:
            try:
                due = self.db.due_reminders()
                for p in due:
                    self.db.mark_triggered(p["rid"])
                    self.notify("待办提醒", p["title"])
                    payload = json.dumps(p, ensure_ascii=False)  # 同一条提醒可能走重试/回退，只序列化一次
                    # 桌面右上角独立置顶提醒窗，主窗口最小化到托盘时也能看到
                    if self.remind_win:
                        try:
                            self.remind_win.evaluate_js(f"showReminder({payload})")
                            self.remind_win.show()
                        except Exception as e:
                            _log(f"桌面提醒窗显示失败，回退主窗口：{e}")
                            if self.window:
                                self.window.evaluate_js(f"showReminder({payload})")
                    elif self.window:
                        self.window.evaluate_js(f"showReminder({payload})")
            except Exception:
                pass
            time.sleep(10)

    def auto_backup_loop(self):
        """启动时先补检查一次，之后每 60 秒检查，整点附近触发自动备份。
        auto_backup_tick 内部按小时戳去重，同一小时不会重复备份。"""
        api = Api(self)
        while self.running:
            try:
                # 启动时/整点后 5 分钟内执行；tick 内部按小时去重
                if self._backup_checked_on_start or datetime.now().minute < 5:
                    api.auto_backup_tick()
                    self._backup_checked_on_start = False
            except Exception as e:
                _log(f"自动备份循环异常：{e}")
            time.sleep(60)

# ---------------- 自绘标题栏辅助 ----------------
# 主窗口改为 frameless，标题栏由网页绘制（固定 36px），避免 Windows 原生标题栏
# 在最大化时高度变化、以及 hook 拉高客户区导致的系统边框色带问题。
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
        rects = _monitor_rects(_window_hwnd(window))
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
        if _win_rect(hwnd) == rect:
            return True
        u.SetWindowPos(h, None, rect[0], rect[1], rect[2], rect[3],
                       0x0004 | 0x0010)  # SWP_NOZORDER | SWP_NOACTIVATE
        time.sleep(0.15)
        if _win_rect(hwnd) != rect:
            u.ShowWindow(h, 9)  # SW_RESTORE
            u.ShowWindow(h, 3)  # SW_MAXIMIZE
        ok = _win_rect(hwnd) == rect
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
        while True:
            time.sleep(interval)
            try:
                hwnd = _hwnd_by_title()
                if not hwnd:
                    continue
                # 隐藏到托盘 / 最小化时不处理，回来时由 shown、win_toggle_max 重算
                if not u.IsWindowVisible(ctypes.c_void_p(hwnd)):
                    continue
                if u.IsIconic(ctypes.c_void_p(hwnd)):
                    continue
                area = _monitor_work_area(hwnd)
                if not area:
                    continue
                if area != last_area:
                    if last_area is not None:
                        _log("工作区变化：%s -> %s" % (last_area, area))
                    last_area = area
                    failed_area = None
                if failed_area == area:
                    continue
                if not u.IsZoomed(ctypes.c_void_p(hwnd)):
                    continue  # 非最大化状态，下次最大化时按新工作区算
                if _win_rect(hwnd) == area:
                    continue
                if not fit_maximized_hwnd(hwnd):
                    failed_area = area
                    _log("窗口未跟到工作区 %s，稍后随下次最大化重算" % (area,))
            except Exception as e:
                _log(f"工作区监听异常：{e}")

    threading.Thread(target=worker, name="work-area-watch", daemon=True).start()


def main():
    setup_logging()
    instance_lock = acquire_instance_lock()
    if not instance_lock:
        return
    _log("单实例锁已获取")

    app = App()
    api = Api(app)
    html = res_path(os.path.join("web", "index.html"))
    app.window = webview.create_window(
        APP_NAME, html, js_api=api,
        width=1200, height=760, min_size=(900, 600),
        background_color="#F3F3F3", text_select=False,
        frameless=True, easy_drag=False)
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
    app.remind_win = webview.create_window(
        "待办提醒", remind_html, js_api=api,
        width=rw, height=rh, x=sw - rw - 16, y=16,
        frameless=True, on_top=True, hidden=True, resizable=False,
        background_color="#FFFFFF", text_select=False)
    def on_remind_closing():
        # 提醒窗点关闭只隐藏，不销毁（返回 False 取消关闭）
        try:
            app.remind_win.hide()
        except Exception:
            pass
        return False
    app.remind_win.events.closing += on_remind_closing

    app.setup_tray()
    app.setup_hotkeys()
    threading.Thread(target=app.reminder_loop, daemon=True).start()
    threading.Thread(target=app.auto_backup_loop, daemon=True).start()
    _log("进入 webview.start()")
    webview.start(private_mode=False)
    _log("webview.start() 已返回，程序退出")

if __name__ == "__main__":
    try:
        main()
    except Exception:
        _log("main() 异常：\n" + traceback.format_exc())
