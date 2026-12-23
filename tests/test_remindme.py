# -*- coding: utf-8 -*-
"""RemindMe 功能回归测试。

覆盖本次修复的缺陷：重复系列恢复防重、催办原子性与去重、免打扰催办、
跨天托盘计数、版本比较、导出公式注入、备份恢复、设置损坏兜底等。
运行：python -m pytest tests/ -v
"""
import json
import os
import sys
import tempfile
import threading
import time
from datetime import datetime, timedelta

import pytest

# 模块导入时即按 LOCALAPPDATA 计算数据目录：先指到临时目录再导入，
# 避免测试碰到真实用户数据
_TMP_HOME = tempfile.mkdtemp(prefix="remindme_test_")
os.environ["LOCALAPPDATA"] = _TMP_HOME
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "pyapp"))

import remindme_web as rm  # noqa: E402


@pytest.fixture(autouse=True)
def clean_settings():
    """每个用例前清空设置，避免免打扰等开关互相串扰。"""
    for p in (rm.SETTINGS_PATH, rm.SETTINGS_PATH + ".corrupt"):
        if os.path.exists(p):
            os.remove(p)
    yield


@pytest.fixture()
def db(tmp_path):
    return rm.Database(str(tmp_path / "test.db"))


@pytest.fixture()
def app(tmp_path, monkeypatch):
    """不创建任何窗口的 App：通知与提醒入队替换为收集器。"""
    a = rm.App()
    a.db = rm.Database(str(tmp_path / "app.db"))
    a.notify = lambda *args, **kwargs: None
    a.enqueued = []
    a.enqueue_reminder = lambda p: a.enqueued.append(p)
    a.kick_reminders = lambda: None
    return a


def ts(dt):
    return dt.strftime("%Y-%m-%d %H:%M:%S")


def add_todo(db, title="测试", start=None, due=None, rule="none", cfg=None, before=0):
    return db.add({"title": title, "notes": "", "start_at": ts(start) if start else None,
                   "due_at": ts(due) if due else None, "repeat_rule": rule,
                   "repeat_config": cfg or "", "remind_before": before})


def set_times(db, tid, start, due):
    with db.conn() as c:
        c.execute("UPDATE todos SET start_at=?,due_at=? WHERE id=?", (ts(start), ts(due), tid))
        c.execute("DELETE FROM reminders WHERE todo_id=?", (tid,))
        db._rebuild(c, tid, start, due, 0)


# ---------------- 重复规则推进 ----------------

def test_daily_complete_advances_to_future(db):
    now = datetime.now()
    tid = add_todo(db, rule="daily", cfg={"st": "09:00", "et": "17:00"})
    set_times(db, tid, now - timedelta(days=5, hours=1), now - timedelta(days=5))
    db.complete(tid)
    active = db.active()
    assert len(active) == 1
    assert db._dt(active[0]["due_at"]) > now


def test_monthly_month_end_clamp():
    cfg = {"sd": 31, "ed": 31, "st": "09:00", "et": "18:00"}
    s, d = rm.Database._next_occurrence("monthly", cfg, datetime(2026, 1, 31, 9, 0))
    assert (s.month, s.day) == (2, 28)          # 2 月没有 31 日，夹到月末
    s2, d2 = rm.Database._next_occurrence("monthly", cfg, s)
    assert (s2.month, s2.day) == (3, 31)        # 3 月恢复 31 日，不逐月漂移
    s3, _ = rm.Database._next_occurrence("monthly", cfg, datetime(2026, 12, 31, 9, 0))
    assert (s3.year, s3.month) == (2027, 1)     # 跨年


def test_fallback_monthly_calendar_month():
    # 旧数据无配置：每月按日历月推进，不再是固定 28 天
    nxt = rm.Database._fallback_next("monthly", datetime(2026, 1, 31, 9, 0))
    assert (nxt.month, nxt.day) == (2, 28)
    assert rm.Database._fallback_next("daily", datetime(2026, 1, 1, 9, 0)).day == 2
    assert rm.Database._fallback_next("weekly", datetime(2026, 1, 1, 9, 0)).day == 8


def test_complete_idempotent(db):
    now = datetime.now()
    tid = add_todo(db, rule="daily", cfg={"st": "09:00", "et": "17:00"})
    set_times(db, tid, now - timedelta(days=1), now - timedelta(hours=2))
    db.complete(tid)
    db.complete(tid)   # 连点 / 双端并发
    assert len(db.active()) == 1


# ---------------- 归档恢复防重 ----------------

def test_restore_rejects_duplicate_series(db):
    now = datetime.now()
    tid = add_todo(db, title="每日站会", rule="daily", cfg={"st": "09:00", "et": "09:30"})
    set_times(db, tid, now - timedelta(days=1), now - timedelta(days=1))
    db.complete(tid)
    assert len(db.active()) == 1
    err = db.restore(tid)
    assert isinstance(err, str) and err          # 拒绝恢复
    assert len(db.active()) == 1                 # 不分叉
    assert db.get(tid)["is_archived"] == 1       # 仍在归档


def test_restore_non_repeat_ok(db):
    now = datetime.now()
    tid = add_todo(db, start=now - timedelta(days=2), due=now - timedelta(days=1))
    db.complete(tid)
    assert db.restore(tid) is None
    t = db.get(tid)
    assert t["is_archived"] == 0 and t["status"] == 0


def test_restore_repeat_without_open_occurrence_ok(db):
    now = datetime.now()
    tid = add_todo(db, rule="daily", cfg={"st": "09:00", "et": "17:00"})
    set_times(db, tid, now - timedelta(days=1), now - timedelta(days=1))
    db.complete(tid)
    # 手动删掉完成时生成的下一条，模拟系列已无未完成项
    for t in db.active():
        db.delete(t["id"])
    assert db.restore(tid) is None
    assert len(db.active()) == 1


# ---------------- 催办 ----------------

def test_ensure_nags_concurrent_single(db):
    now = datetime.now()
    add_todo(db, start=now - timedelta(hours=2), due=now + timedelta(days=1))
    errors = []

    def worker():
        try:
            for _ in range(10):
                db.ensure_nags()
        except Exception as e:
            errors.append(e)

    threads = [threading.Thread(target=worker) for _ in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert not errors
    with db.conn() as c:
        n = c.execute("SELECT COUNT(*) n FROM reminders WHERE kind='nag' AND is_triggered=0").fetchone()["n"]
    assert n == 1


def test_ensure_nags_cleans_legacy_duplicates(db):
    now = datetime.now()
    tid = add_todo(db, start=now - timedelta(hours=2), due=now + timedelta(days=1))
    with db.conn() as c:
        for _ in range(3):   # 历史并发残留
            c.execute("INSERT INTO reminders(todo_id,fire_at,kind,nag_count) VALUES(?,?,'nag',2)",
                      (tid, ts(now - timedelta(minutes=1))))
    db.ensure_nags()
    with db.conn() as c:
        n = c.execute("SELECT COUNT(*) n FROM reminders WHERE kind='nag' AND is_triggered=0").fetchone()["n"]
    assert n == 1


def test_advance_nag_no_double_skip(db):
    now = datetime.now()
    tid = add_todo(db, start=now - timedelta(days=1), due=now + timedelta(days=1))
    tomorrow9 = (now + timedelta(days=1)).replace(hour=9, minute=0, second=0, microsecond=0)
    with db.conn() as c:
        cur = c.execute("INSERT INTO reminders(todo_id,fire_at,kind) VALUES(?,?,'nag')",
                        (tid, ts(tomorrow9)))
        rid = cur.lastrowid
    # 弹窗留到次日凌晨才关：已排到未来的催办不再顺延，避免跳过一天
    db.advance_nag(rid)
    with db.conn() as c:
        row = c.execute("SELECT fire_at FROM reminders WHERE id=?", (rid,)).fetchone()
    assert row["fire_at"] == ts(tomorrow9)


def test_poll_dedups_multiple_nags(app):
    db = app.db
    now = datetime.now()
    tid = add_todo(db, start=now - timedelta(days=1), due=now + timedelta(days=1))
    with db.conn() as c:
        for _ in range(2):
            c.execute("INSERT INTO reminders(todo_id,fire_at,kind) VALUES(?,?,'nag')",
                      (tid, ts(now - timedelta(minutes=1))))
    app.poll_reminders_once()
    assert len(app.enqueued) == 1


def test_dnd_nag_moved_to_end_not_swallowed(app):
    now = datetime.now()
    start = (now - timedelta(hours=1)).strftime("%H:%M")
    end = (now + timedelta(hours=2)).strftime("%H:%M")
    rm.update_settings(lambda s: s.update(dnd_enabled=True, dnd_start=start, dnd_end=end))
    assert rm.in_dnd()
    db = app.db
    tid = add_todo(db, start=now - timedelta(days=1), due=now + timedelta(days=1))
    with db.conn() as c:
        c.execute("INSERT INTO reminders(todo_id,fire_at,kind) VALUES(?,?,'nag')",
                  (tid, ts(now - timedelta(minutes=1))))
    app.poll_reminders_once()
    assert app.enqueued == []                    # 免打扰内不弹
    end_dt = rm.dnd_end_datetime()
    with db.conn() as c:
        row = c.execute("SELECT fire_at,is_triggered FROM reminders WHERE todo_id=? AND kind='nag'",
                        (tid,)).fetchone()
    # 挪到免打扰结束时刻（而不是被推到明天 09:00 后永远吞掉）
    assert row["fire_at"] == ts(end_dt)
    assert row["is_triggered"] == 0
    assert app._dnd_hold_pending


def test_rebuild_preserves_nag_count_through_in_progress(db):
    now = datetime.now()
    tid = add_todo(db, start=now - timedelta(days=3), due=now + timedelta(days=1))
    db.ensure_nags()
    with db.conn() as c:
        c.execute("UPDATE reminders SET nag_count=3 WHERE todo_id=? AND kind='nag'", (tid,))
    db.set_in_progress(tid, True)
    t = db.get(tid)
    db.update({"id": tid, "title": "改个标题", "notes": "", "start_at": t["start_at"],
               "due_at": t["due_at"], "repeat_rule": "none", "repeat_config": "",
               "remind_before": 0})
    db.set_in_progress(tid, False)
    with db.conn() as c:
        row = c.execute("SELECT nag_count FROM reminders WHERE todo_id=? AND kind='nag'",
                        (tid,)).fetchone()
    assert row is not None and row["nag_count"] == 3


def test_snooze_todo_keeps_remind_before(db):
    now = datetime.now()
    tid = add_todo(db, start=now - timedelta(hours=1), due=now + timedelta(hours=2), before=15)
    db.snooze_todo(tid, 60)
    assert db.get(tid)["remind_before"] == 15


# ---------------- 提醒合并 / 托盘 ----------------

def test_restore_merge_flag(app):
    app.reset_after_restore()
    assert app._dnd_hold_pending is True         # 恢复后旧催办按摘要合并，不逐条轰炸


def test_tray_summary_counts_cross_day(app):
    now = datetime.now()
    add_todo(app.db, title="跨天", start=now - timedelta(days=1), due=now + timedelta(days=1))
    add_todo(app.db, title="上周", start=now - timedelta(days=8), due=now - timedelta(days=7))
    api = rm.Api(app)
    s = api.tray_summary()
    # 跨天事项计入今天；逾期未完成的也照旧带出（与主界面今天视图同口径）
    assert s["today"] == 2
    assert s["active"] == 2


# ---------------- 保存接口 ----------------

def test_save_returns_real_dates(app):
    api = rm.Api(app)
    now = datetime.now()
    r = api.save({"title": "每周五", "notes": "", "start_at": ts(now), "due_at": ts(now),
                  "repeat_rule": "weekly",
                  "repeat_config": {"sw": 4, "st": "09:00", "ew": 4, "et": "18:00"},
                  "remind_before": 0})
    assert isinstance(r, dict)
    fs, fd = rm.Database.first_occurrence("weekly", {"sw": 4, "st": "09:00", "ew": 4, "et": "18:00"})
    assert r["start_at"] == ts(fs) and r["due_at"] == ts(fd)


def test_save_error_is_string(app):
    api = rm.Api(app)
    r = api.save({"title": "x", "start_at": "不是时间", "due_at": None})
    assert isinstance(r, str)


# ---------------- 版本比较 ----------------

def test_ver_tuple_four_segments():
    assert rm._ver_tuple("v1.2.3.4") == (1, 2, 3, 4)
    assert rm._ver_newer("1.2.3.4", "1.2.3") is True
    assert rm._ver_newer("1.2.3", "1.2.3.0") is False   # 补零对齐，同版本
    assert rm._ver_newer("0.1.9", "0.1.8") is True
    assert rm._ver_newer("0.1.8", "0.1.8") is False


def test_versioned_backup_discovery(tmp_path):
    exe = str(tmp_path / "RemindMe.exe")
    open(exe, "wb").write(b"MZ")
    # 带预发布后缀的版本备份也要能被发现（回退依赖它）
    p = rm._versioned_backup_path(exe, "0.2.0-beta")
    open(p, "wb").write(b"MZ")
    assert p in rm._exe_backups(exe)
    # 目录含 glob 特殊字符时旧式 .bak_* 也能匹配
    weird = tmp_path / "[test]"
    weird.mkdir()
    exe2 = str(weird / "RemindMe.exe")
    open(exe2, "wb").write(b"MZ")
    bak = exe2 + ".bak_20260101_000000"
    open(bak, "wb").write(b"MZ")
    assert bak in rm._exe_backups(exe2)


def test_update_script_rollback_recovery(tmp_path):
    exe = str(tmp_path / "MyApp.exe")
    script = rm._make_update_script("rollback", exe, "", exe + ".bak", "")
    text = open(script, encoding="utf-16").read()
    assert "GetFileName($exe)" in text           # 进程匹配跟随 exe 名，不硬编码
    assert "'RemindMe.exe'" not in text
    assert ".failed" in text and "Move-Item -LiteralPath ($exe + '.failed') -Destination $exe" in text


# ---------------- 备份 / 恢复 / 设置 ----------------

def test_clamp_backup_keep_inf():
    assert rm.clamp_backup_keep_days("inf") == rm.BACKUP_KEEP_DEFAULT
    assert rm.clamp_backup_keep_days("nan") == rm.BACKUP_KEEP_DEFAULT
    assert rm.clamp_backup_keep_days(999) == rm.BACKUP_KEEP_MAX
    assert rm.clamp_backup_keep_days(1) == rm.BACKUP_KEEP_MIN


def test_backup_restore_roundtrip(tmp_path, monkeypatch):
    dbpath = str(tmp_path / "main.db")
    monkeypatch.setattr(rm, "DB_PATH", dbpath)
    db = rm.Database(dbpath)
    add_todo(db, title="备份前")
    bak = str(tmp_path / "bak.db")
    rm.backup_db_to_file(bak)
    add_todo(db, title="备份后")
    ok, err = rm.restore_db_from_file(bak)
    assert ok, err
    db2 = rm.Database(dbpath)
    titles = [t["title"] for t in db2.active()]
    assert titles == ["备份前"]


def test_restore_rejects_current_db(tmp_path, monkeypatch):
    dbpath = str(tmp_path / "main.db")
    monkeypatch.setattr(rm, "DB_PATH", dbpath)
    rm.Database(dbpath)
    ok, err = rm.restore_db_from_file(dbpath)
    assert not ok and "正在使用" in err


def test_settings_corrupt_keeps_copy():
    with open(rm.SETTINGS_PATH, "w", encoding="utf-8") as f:
        f.write("{broken json")
    assert rm.load_settings() == {}
    assert os.path.exists(rm.SETTINGS_PATH + ".corrupt")


def test_filter_range_week_clamped():
    # 2025 ISO 年只有 52 周：第 53 周夹到 52，而不是回落到 1 月 1 日
    start, end = rm.Database._filter_range({"kind": "week", "year": 2025, "week": 53})
    assert start == datetime.fromisocalendar(2025, 52, 1)
    assert (end - start).days == 7


# ---------------- 导出 ----------------

def test_excel_formula_injection(tmp_path):
    from openpyxl import load_workbook
    items = [{"title": "=1+1", "notes": "+cmd", "complete_notes": "-2",
              "start_at": "", "due_at": "", "completed_at": "", "created_at": "@x"}]
    path = str(tmp_path / "out.xlsx")
    rm.export_excel(items, path)
    ws = load_workbook(path).active
    for row in ws.iter_rows(min_row=2):
        for cell in row:
            if cell.value is not None:
                assert cell.data_type == "s", f"{cell.coordinate} 被按公式写入"
    assert ws.cell(row=2, column=1).value == "=1+1"   # 内容原样保留


# ---------------- 汇总提醒降级 / 队列有效性 ----------------

def test_merge_summary_notify_only_on_fallback(app, monkeypatch):
    notes = []
    monkeypatch.setattr(app, "notify", lambda title, msg: notes.append((title, msg)))
    monkeypatch.setattr(app, "reminder_done", lambda: None)
    now = datetime.now()
    t1 = add_todo(app.db, title="甲待办")
    t2 = add_todo(app.db, title="乙待办")
    with app.db.conn() as c:
        for tid in (t1, t2):
            c.execute("INSERT INTO reminders(todo_id,fire_at,kind) VALUES(?,?,'due')",
                      (tid, ts(now - timedelta(minutes=1))))
    app._last_poll_ts = time.time() - 130   # 唤醒合并成摘要
    app._dnd_hold_pending = False
    app.poll_reminders_once()
    assert len(app.enqueued) == 1
    assert app.enqueued[0]["kind"] == "summary"
    assert notes == []                       # 入队时不发空通知
    app._notify_reminder_fallback(app.enqueued[0])
    assert len(notes) == 1                   # 降级只发一条
    assert "2 条" in notes[0][1]
    assert "甲待办" in notes[0][1] and "乙待办" in notes[0][1]


def test_drop_queued_reminders_prunes_summary_items(app):
    t1 = add_todo(app.db, title="甲")
    t2 = add_todo(app.db, title="乙")
    summary = {"kind": "summary", "count": 2, "items": [
        {"id": t1, "rid": 11, "title": "甲"},
        {"id": t2, "rid": 12, "title": "乙"},
    ]}
    app._reminder_queue.append(summary)
    app._reminder_payload = dict(summary)
    assert app.drop_queued_reminders(t1) == 0   # 摘要仍有效，只删掉其中一项
    assert len(app._reminder_queue) == 1
    assert app._reminder_queue[0]["count"] == 1
    assert [it["id"] for it in app._reminder_queue[0]["items"]] == [t2]
    assert app._reminder_payload["count"] == 1
    assert app.drop_queued_reminders(t2) == 1
    assert app._reminder_queue == []
    assert app._reminder_payload is None


def test_summary_alive_filters_done_and_in_progress(app):
    t1 = add_todo(app.db, title="甲")
    t2 = add_todo(app.db, title="乙")
    t3 = add_todo(app.db, title="丙")
    app.db.set_in_progress(t2, True)
    app.db.complete(t3)
    summary = {"kind": "summary", "count": 3, "items": [
        {"id": t1, "rid": 1, "title": "甲"},
        {"id": t2, "rid": 2, "title": "乙"},
        {"id": t3, "rid": 3, "title": "丙"},
    ]}
    assert app._reminder_payload_alive(summary) is True
    assert summary["count"] == 1
    assert [it["id"] for it in summary["items"]] == [t1]
    app.db.complete(t1)
    assert app._reminder_payload_alive(summary) is False
