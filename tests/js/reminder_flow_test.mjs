// RemindMe 提醒窗（reminder.html）关键交互流程测试（Node 环境 + 轻量 DOM 桩）。
// 覆盖：汇总窗完成情况输入态与「进行中」并发不再错位、桥接超时不当成功、
// 「打开主界面」整批推迟、flash 定时器重排、单条完成情况残留清空。
// 运行：node tests/js/reminder_flow_test.mjs
import fs from 'node:fs';
import path from 'node:path';
import vm from 'node:vm';
import { fileURLToPath } from 'node:url';

const root = path.join(path.dirname(fileURLToPath(import.meta.url)), '..', '..');
const html = fs.readFileSync(path.join(root, 'pyapp', 'web', 'reminder.html'), 'utf8');
const script = html.match(/<script>([\s\S]*?)<\/script>/)[1];

// ---------- 轻量 DOM / 桥接桩 ----------
const elements = new Map();
function makeEl(id) {
  return {
    id, style: {}, dataset: {}, value: '', textContent: '', innerHTML: '',
    disabled: false, title: '', placeholder: '',
    offsetHeight: 300, clientHeight: 200, scrollHeight: 200, scrollTop: 0,
    classList: {
      _s: new Set(),
      add(c) { this._s.add(c); },
      remove(c) { this._s.delete(c); },
      contains(c) { return this._s.has(c); },
      toggle(c, f) {
        const on = f === undefined ? !this._s.has(c) : !!f;
        on ? this._s.add(c) : this._s.delete(c);
      },
    },
    listeners: {},
    addEventListener(t, f) { (this.listeners[t] ||= []).push(f); },
    getBoundingClientRect() { return { left: 0, right: 400, top: 0, bottom: 100 }; },
    closest() { return null; },
    click() { for (const f of this.listeners.click || []) f({ target: this }); },
  };
}
const $ = id => { if (!elements.has(id)) elements.set(id, makeEl(id)); return elements.get(id); };

const calls = { completed: [], progressed: [], snoozedMany: [], hidden: 0, marked: [], tray: [] };
let completeImpl = async () => null;
globalThis.pywebview = {
  api: {
    get_setting: async () => 'stay',
    complete: (tid, notes) => { calls.completed.push([tid, notes]); return completeImpl(tid, notes); },
    set_in_progress: async (tid, v, rid) => { calls.progressed.push([tid, rid]); return null; },
    mark_triggered: async rid => { calls.marked.push(rid); },
    snooze: async () => {},
    snooze_many: async (rids, m) => { calls.snoozedMany.push(rids); },
    hide_reminder: async () => { calls.hidden++; },
    tray_action: async a => { calls.tray.push(a); },
    resize_reminder: async () => {},
    remind_start_drag: async () => {},
    open_url: async () => {},
  },
};
globalThis.window = globalThis;
globalThis.I18N = { lang: () => 'zh', setLang() {} };
globalThis.screen = { availHeight: 900 };
globalThis.document = {
  readyState: 'complete',
  documentElement: { lang: '', dataset: {} },
  title: '',
  getElementById: $,
  listeners: {},
  addEventListener(t, f) { (this.listeners[t] ||= []).push(f); },
};

vm.runInThisContext(script, { filename: 'reminder-inline.js' });

// ---------- 工具 ----------
let failures = 0;
function check(name, cond) {
  if (cond) console.log('  PASS  ' + name);
  else { failures++; console.error('  FAIL  ' + name); }
}
const tick = () => new Promise(r => setTimeout(r, 20));
function sumClick(act, i) {
  const btn = {
    dataset: { act }, disabled: false,
    closest: sel => (sel === '.sum-item' ? { dataset: { i: String(i) } } : null),
  };
  const ev = { target: { closest: sel => (sel === 'button[data-act]' ? btn : null) } };
  return $('sumList').listeners.click[0](ev);
}
const summary = {
  kind: 'summary', count: 2, __token: 't1', theme: 'light', lang: 'zh',
  items: [
    { id: 1, rid: 'r1', title: 'A', start_at: '', due_at: '', rkind: 'due', notes: '', nag_count: 0 },
    { id: 2, rid: 'r2', title: 'B', start_at: '', due_at: '', rkind: 'due', notes: '', nag_count: 0 },
  ],
};

// ---------- 用例 1：输入态冻结列表 + rid 定位 ----------
console.log('用例 1：汇总窗完成输入态与进行中并发');
window.showReminder(JSON.parse(JSON.stringify(summary)));
await sumClick('done', 1);                       // 对第 2 条打开完成情况输入
check('打开输入态', $('doneBox').style.display === 'block');
await sumClick('progress', 0);                   // 输入态期间点第 1 条进行中：应被冻结
check('输入态期间列表按钮被冻结', calls.progressed.length === 0);
$('doneCancel').click();                         // 取消输入
await sumClick('progress', 0);                   // 现在处理第 1 条
await tick();
check('第 1 条已进行中', calls.progressed.length === 1 && calls.progressed[0][0] === 1);
await sumClick('done', 0);                       // 剩下的第 2 条（索引已前移）
$('notes').value = '完成了 B';
$('doneOk').click();
await tick();
check('完成的是第 2 条（rid 定位，不受索引前移影响）',
  calls.completed.length === 1 && calls.completed[0][0] === 2 && calls.completed[0][1] === '完成了 B');
check('全部处理完后关窗', calls.hidden >= 1);

// ---------- 用例 2：complete 超时不当成功 ----------
console.log('用例 2：桥接超时按「结果未知」处理');
calls.hidden = 0; calls.marked.length = 0;
completeImpl = () => new Promise(() => {});      // 永不返回
window.showReminder({ id: 9, rid: 'r9', title: 'C', rkind: 'due', start_at: '', due_at: '', notes: '', __token: 't2' });
$('done').click();
$('doneOk').click();
await new Promise(r => setTimeout(r, 2700));
check('超时不关窗', calls.hidden === 0);
check('超时不消耗提醒', calls.marked.length === 0);
check('提示重试且按钮恢复可点', /超时|Timed out/.test($('tag').textContent) && $('doneOk').disabled === false);
completeImpl = async () => null;

// ---------- 用例 3：打开主界面整批推迟 ----------
console.log('用例 3：汇总窗「打开主界面」不丢提醒');
calls.snoozedMany.length = 0; calls.tray.length = 0;
window.showReminder(JSON.parse(JSON.stringify(summary)));
$('sumOpen').click();
await tick();
check('唤起主窗口', calls.tray.includes('show'));
check('整批推迟 1 小时', calls.snoozedMany.length === 1 &&
  JSON.stringify(calls.snoozedMany[0]) === JSON.stringify(['r1', 'r2']));

// ---------- 用例 4：单条完成情况取消后重开不带残留 ----------
console.log('用例 4：完成情况输入残留');
window.showReminder({ id: 5, rid: 'r5', title: 'D', rkind: 'due', start_at: '', due_at: '', notes: '', __token: 't3' });
$('done').click();
$('notes').value = '上次填了一半';
$('doneCancel').click();
$('done').click();
check('重新打开输入框已清空', $('notes').value === '');

// ---------- 用例 5：flash 模式输入态错过定时器后仍会自动消失 ----------
console.log('用例 5：flash 定时器重排');
pywebview.api.get_setting = async () => 'flash';
calls.hidden = 0;
window.showReminder({ id: 6, rid: 'r6', title: 'E', rkind: 'due', start_at: '', due_at: '', notes: '', __token: 't4' });
$('done').click();                               // 10 秒定时器触发时处于输入态
await new Promise(r => setTimeout(r, 10300));    // 错过第一次触发
check('输入态期间不自动关窗', calls.hidden === 0);
$('doneCancel').click();
await new Promise(r => setTimeout(r, 10300));    // 重排的定时器到期
check('取消输入后仍按 10 秒自动消失', calls.hidden === 1);

console.log(failures ? `\n${failures} 项失败` : '\n全部通过');
process.exit(failures ? 1 : 0);
