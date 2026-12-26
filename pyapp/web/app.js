// RemindMe 前端逻辑 —— 通过 pywebview 的 pywebview.api 调用 Python 后端

const $ = (id) => document.getElementById(id);
let state = {
  page: 'todos', search: '', editingId: null, remindData: null, remindHideTimer: null, completingId: null, completeAfter: null,
  scope: 'today', // 待办页视图：today=今天 / week=本周，默认今天；按 start_at 判定
  calTarget: null, calView: 'day', calYear: 0, calMonth: 0, calSelected: null,
  archiveFilter: null, archiveFilterLoaded: false, archiveYears: [],
  // 归档树：按年展开、每年按周/月分组、勾选批量操作
  at: { items: null, openYears: {}, groupMode: 'week', openGroups: {}, selected: {}, yearGroups: {}, loaded: false },
  archiveNoteId: null,
  winSelects: {}, openWinSelect: null
};
// 「检查更新」/ 后台自动检查的最新状态（update_info 返回值），设置页更新面板据此绘制
let updateInfoCache = null;
let updateBusy = false;        // 正在手动/后台检查
let updateDownloading = false; // 正在下载更新
let lastUpdateToastVersion = '';

function esc(s) {
  return String(s ?? '').replace(/[&<>"']/g, c => ({
    '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'
  }[c]));
}

// 把纯文本里的 URL 变成可点击链接；其余文本仍严格转义。
// 支持 http(s):// 和 www. 开头；点击时阻止冒泡，交给后端用系统默认浏览器打开。
function linkify(s) {
  const raw = String(s ?? '');
  // 先按 URL 切成片段，非 URL 片段 esc，URL 片段生成 <a>；遇到中文标点/汉字就截断，
  // 避免 URL 后面的中文（没有空格）被一起吞进链接
  const re = /(https?:\/\/[^\s<>"'\u3000-\u303f\uff00-\uffef\u4e00-\u9fff\u3040-\u30ff\uac00-\ud7af]+|www\.[^\s<>"'\u3000-\u303f\uff00-\uffef\u4e00-\u9fff\u3040-\u30ff\uac00-\ud7af]+)/gi;
  let html = '', last = 0, m;
  while ((m = re.exec(raw)) !== null) {
    html += esc(raw.slice(last, m.index)).replace(/\n/g, '<br>');
    let url = m[0];
    // 去掉结尾的中文/英文标点，避免把句号等算进链接
    url = url.replace(/[.,;:!?，。；：！？、）)\]】>"']+$/, '');
    const href = /^www\./i.test(url) ? 'https://' + url : url;
    html += `<a href="#" class="text-link" data-url="${esc(href)}" onclick="openLink(event,this)">${esc(url)}</a>`;
    last = m.index + m[0].length;
  }
  html += esc(raw.slice(last)).replace(/\n/g, '<br>');
  return html;
}
window.openLink = (ev, el) => {
  ev.preventDefault(); ev.stopPropagation();
  if (window.pywebview && pywebview.api) pywebview.api.open_url(el.dataset.url);
};

// 右上角轻提示：此前按需求关闭了全局提示；现恢复“需要用户注意”的警告/错误提示
// （如未勾选记录就点导出/删除），成功类提示（已保存/已完成等）保持静默。
let toastTimer = null;
function toast(title, msg, important) {
  if (!important) return;
  let el = document.querySelector('.toast');
  if (!el) { el = document.createElement('div'); el.className = 'toast'; document.body.appendChild(el); }
  el.innerHTML = '<div class="tt"></div>' + (msg ? '<div class="tm"></div>' : '');
  el.querySelector('.tt').textContent = title;
  const tm = el.querySelector('.tm'); if (tm) tm.textContent = msg;
  el.classList.add('show');
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => el.classList.remove('show'), 2800);
}

// 设置项切换/修改后的统一反馈：所有设置改动都弹一次「保存成功」
window.settingsSaved = () => toast('保存成功', '', true);

// ---------- 主题 ----------
// 偏好三档：system / light / dark；实际生效值放在 <html data-theme>，CSS 只认它。
// 首屏已由 index.html 里的内联脚本按 localStorage 先定一次，这里负责和 settings.json 对齐。
const darkMq = window.matchMedia('(prefers-color-scheme: dark)');
function themePref() {
  return document.documentElement.dataset.themePref || 'system';
}
function resolveTheme(pref) {
  if (pref === 'dark' || pref === 'light') return pref;
  return darkMq.matches ? 'dark' : 'light';
}
function applyTheme(pref) {
  const p = pref === 'dark' || pref === 'light' ? pref : 'system';
  document.documentElement.dataset.themePref = p;
  document.documentElement.dataset.theme = resolveTheme(p);
  try { localStorage.setItem('themePref', p); } catch (e) {}
}
window.setTheme = async (value) => {
  const p = value === 'dark' || value === 'light' ? value : 'system';
  await pywebview.api.set_setting('theme', p);
  applyTheme(p);
  settingsSaved();
};
// 语言以 settings.json 为准；就地切换不整页 reload（避免整页闪白）：
// 静态文案由 i18n 层按原文/译文双向还原，动态内容按新语言重新渲染当前页。
window.setLanguage = async (value) => {
  const lang = value === 'en' ? 'en' : 'zh';
  if (window.I18N && I18N.lang() === lang) { settingsSaved(); return; }
  try { await pywebview.api.set_setting('language', lang); } catch (e) {}
  window.I18N.setLang(lang);
  // 页面标题由 JS 按当前页赋值（模板里是中文），先重置再交给 i18n 统一转换
  const pt = $('pageTitle');
  if (pt) pt.textContent = { todos: '待办', archive: '归档', settings: '设置' }[state.page] || '';
  window.I18N.apply();
  // 自绘下拉按最长选项文案定宽，中英文长度不同：给已存在的下拉重新量宽，
  // 避免从英文切回中文后「不重复」等较长选项被旧宽度截成「不…」
  document.querySelectorAll('.win-select[data-ws-wrap]').forEach(el => fitWinSelectWidth(el.dataset.wsWrap));
  // 设置页切语言最常见：原地重绘设置页并保留滚动位置；其它页按新语言重渲染
  if (state.page === 'settings') await renderSettings(true);
  else render();
  settingsSaved();
};
// 跟随系统时，Windows 切换深浅色要实时跟过去
darkMq.addEventListener('change', () => {
  if (themePref() === 'system') applyTheme('system');
});

// ---------- 背景风格 ----------
// 素面 solid（默认，与之前一致）/ 雾面 acrylic；实际生效值放在 <html data-backdrop>。
function applyBackdrop(value) {
  const p = value === 'acrylic' ? 'acrylic' : 'solid';
  document.documentElement.dataset.backdrop = p;
  try { localStorage.setItem('backdropPref', p); } catch (e) {}
}
window.setBackdrop = async (value) => {
  const p = value === 'acrylic' ? 'acrylic' : 'solid';
  await pywebview.api.set_setting('backdrop', p);
  applyBackdrop(p);
  settingsSaved();
};

// ---------- 导航 ----------
document.querySelectorAll('.nav-item').forEach(el => {
  el.addEventListener('click', () => {
    document.querySelectorAll('.nav-item').forEach(n => n.classList.remove('active'));
    el.classList.add('active');
    state.page = el.dataset.page;
    $('pageTitle').textContent = { todos: '待办', archive: '归档', settings: '设置' }[state.page];
    const showTop = state.page !== 'settings';
    $('search').style.display = showTop ? '' : 'none';
    // 今天/本周切换栏只在待办页显示
    $('scopeBar').style.display = state.page === 'todos' ? '' : 'none';
    if (state.page === 'todos') moveScopeThumb(state.scope, false);
    $('fab').style.display = 'none'; // 由 render() 按是否需要展示（空状态时按钮并入提示区）
    render();
  });
});
// 托盘菜单等外部入口直接切页，复用同一套导航逻辑
window.setPage = (page) => {
  const el = document.querySelector('.nav-item[data-page="' + page + '"]');
  if (el) el.click();
};

// ---------- 侧边栏折叠 ----------
// 底部箭头按钮切换「全宽 ↔ 图标栏」：宽度交给 .nav.collapsed 的 CSS 过渡，
// 文字由 .lbl 整块隐藏；待办数量徽章只在展开时显示，收起后不显示数量。
function applyNavCollapsed(collapsed) {
  const nav = $('nav');
  if (!nav) return;
  nav.classList.toggle('collapsed', !!collapsed);
  const btn = $('navToggle');
  if (btn) {
    btn.textContent = collapsed ? '»' : '«';
    btn.title = collapsed ? '展开侧栏' : '收起侧栏';
  }
}
window.toggleNav = () => {
  const nav = $('nav');
  if (!nav) return;
  const collapsed = !nav.classList.contains('collapsed');
  applyNavCollapsed(collapsed);
  try { pywebview.api.set_setting('nav_collapsed', collapsed); } catch (e) {}
};

// ---------- 待办页 今天/本周/全部 切换（按 start_at 判定）----------
// 滑动高亮块跟随当前选中项；animate=false 用于初始化/尺寸变化时直接定位，不播放动画
function moveScopeThumb(scope, animate = true) {
  const seg = $('scopeSeg'), thumb = $('scopeThumb');
  if (!seg || !thumb || !seg.offsetParent) return; // 控件隐藏时跳过，避免定位到 0
  const btn = seg.querySelector(`button[data-scope="${scope}"]`);
  if (!btn) return;
  if (!animate) thumb.style.transition = 'none';
  thumb.style.width = btn.offsetWidth + 'px';
  thumb.style.transform = `translateX(${btn.offsetLeft}px)`;
  if (!animate) {
    void thumb.offsetWidth; // 强制回流，随后恢复过渡，不影响下次点击动画
    thumb.style.transition = '';
  }
}
// 最大化状态只会在窗口尺寸变化/重新获得焦点时变，没必要每秒跨 JS↔Python 查一次。
// resize 连续触发时做尾防抖：拖动过程中不查，停下来后再同步一次图标即可。
let maxSyncTimer = null;
function scheduleMaxSync() {
  clearTimeout(maxSyncTimer);
  maxSyncTimer = setTimeout(syncMaxFromWindow, 250);
}
function syncMaxFromWindow() {
  if (!(window.pywebview && pywebview.api && pywebview.api.win_is_max)) return;
  pywebview.api.win_is_max().then(max => tbSyncMaxIcon(!!max)).catch(() => {});
}
window.setScope = (scope) => {
  state.scope = scope;
  $('scopeToday').classList.toggle('active', scope === 'today');
  $('scopeWeek').classList.toggle('active', scope === 'week');
  $('scopeAll').classList.toggle('active', scope === 'all');
  moveScopeThumb(scope);
  render();
};
window.addEventListener('resize', () => {
  moveScopeThumb(state.scope, false);
  scheduleMaxSync();
});
window.addEventListener('focus', scheduleMaxSync);
// 待办是否落在「今天」或「本周」：按 [开始日, 结束日] 区间与视图范围是否相交判断。
// 只要事项横跨今天（例如昨天开始、今天结束），今天视图就要展示。
function scopeRange(scope) {
  if (!scope || scope === 'all') return null;
  const now = new Date();
  const today = new Date(now.getFullYear(), now.getMonth(), now.getDate());
  let from, to; // 视图范围 [from, to)，左闭右开
  if (scope === 'today') {
    from = today;
    to = new Date(today); to.setDate(today.getDate() + 1);
  } else {
    const day = (today.getDay() + 6) % 7; // 周一=0
    from = new Date(today); from.setDate(today.getDate() - day);
    to = new Date(from); to.setDate(from.getDate() + 7);
  }
  return { from, to };
}
function currentScopeRange() {
  return scopeRange(state.scope);
}
function inScope(t, range = currentScopeRange()) {
  if (!range) return true;
  const { from, to } = range;
  // 事项区间：起点=开始日（无开始则视为无限早），终点=结束日后一天（无结束则视为无限晚）
  const start = t.start_at ? parseYmd(t.start_at.slice(0, 10)) : null;
  const due = t.due_at ? parseYmd(t.due_at.slice(0, 10)) : null;
  const itemFrom = start || new Date(-8640000000000000);
  let itemTo;
  if (due) { itemTo = new Date(due); itemTo.setDate(itemTo.getDate() + 1); }
  else itemTo = new Date(8640000000000000);
  // 未设开始时间的待办：开始无限早，只要区间与视图相交就会命中；
  // 但若只有 due 且在视图之前，则不应落入——区间相交判断已覆盖该情况。
  // 跨天事项（昨天开始、明天结束）靠这一条横跨「今天」。
  if (itemFrom < to && itemTo > from) return true;
  // 逾期未完成：结束时间已经过去却还没勾掉的，今天/本周都放行。
  // 这类事项本来只会留在过去那一周的范围里，等于自动从视野里消失（旧账被藏起来），
  // 所以不按日期过滤，一律带出来提醒处理。
  // 注意不能再放行「未到期」的未来事项：那会让明天、下周、明年的事项全涌进「今天」。
  if ((t.status || 0) === 0 && t.due_at) {
    const dueTime = parseYmdHms(t.due_at);
    if (dueTime && dueTime.getTime() < Date.now()) return true;
  }
  return false;
}

$('fab').addEventListener('click', () => openEdit(null));

// 搜索：用拼音等输入法时，组合阶段的 value 是拼音字母，必须等 compositionend
// 拿到最终文字再搜；否则 state.search 会卡在拼音上，表现为“搜不到”。
let searchTimer = null, renderSeq = 0;
function applySearch(value) {
  state.search = (value || '').toLowerCase();
  clearTimeout(searchTimer);
  searchTimer = setTimeout(() => {
    if (state.page === 'todos' || state.page === 'archive') render();
  }, 80);
}
$('search').addEventListener('compositionstart', () => { state.composing = true; });
$('search').addEventListener('compositionend', e => {
  state.composing = false;
  applySearch(e.target.value);
});
$('search').addEventListener('input', e => {
  if (state.composing || e.isComposing) return; // 组合中先不搜
  applySearch(e.target.value);
});
$('search').addEventListener('keydown', e => { if (e.key === 'Enter') e.preventDefault(); });

// 顶栏 / 工具栏的右边缘要和列表卡片对齐：滚动条占掉的宽度由 CSS 变量 --sbw 统一补偿。
// 不再用 JS 实测（内容换 innerHTML 的瞬间量到 0，会让 padding 在 32/40 之间来回跳，
// 滚动时看起来「内容缩了一下」）；.content 上加了 scrollbar-gutter:stable，
// 位置恒定预留，--sbw 与 ::-webkit-scrollbar 的 width 保持一致即可。

// ---------- 渲染 ----------
async function render() {
  // 桥接对象由 pywebview 在导航完成后注入。早期版本打包漏了 webview/js 时，
  // 脚本会在注入前执行并直接抛错，导致页面停在静态骨架、标题栏按钮全部失效。
  // 这里先挡住，等 pywebviewready 再渲染；正常启动不受影响。
  if (!window.pywebview || !window.pywebview.api) return;
  const seq = ++renderSeq;
  // 归档工具栏是独立的、不随内容滚动的一行；切到别的页面要清掉，否则会留在顶部
  if (state.page !== 'archive') {
    const slot = $('atbarSlot');
    if (slot && slot.innerHTML) slot.innerHTML = '';
  }
  if (state.page === 'settings') { $('content').classList.add('is-settings'); renderSettings(); return; }
  const c = $('content');
  c.classList.remove('is-settings'); // 只有设置页不需要给卡片光晕留头顶空间
  if (state.page === 'todos') {
    const all = await pywebview.api.active();
    if (seq !== renderSeq) return; // 已有更新的渲染请求，丢弃旧结果
    const range = currentScopeRange(); // 本次渲染只算一次，避免每个事项重复创建日期对象
    let items = all.filter(t => inScope(t, range));
    if (state.search) items = items.filter(t => (t.title||'').toLowerCase().includes(state.search) || (t.notes||'').toLowerCase().includes(state.search));
    $('navCount').textContent = items.length;
    if (!items.length) {
      if (!all.length) {
        // 完全没有待办：新建按钮直接放在空状态中间，隐藏底部悬浮按钮
        $('fab').style.display = 'none';
        c.innerHTML = `<div class="empty">
          <div class="big">☑</div>
          <p>还没有待办，先创建一个吧</p>
          <button class="btn primary empty-new" onclick="openEdit(null)">＋ 新建待办</button>
        </div>`;
      } else {
        // 搜索/筛选无结果
        $('fab').style.display = '';
        const scopeName = state.scope === 'today' ? '今天' : (state.scope === 'week' ? '本周' : '全部');
        const tip = state.search ? '没有匹配的待办' : `${scopeName}没有待办`;
        c.innerHTML = `<div class="empty"><div class="big">🔍</div><p>${tip}</p></div>`;
      }
      return;
    }
    $('fab').style.display = '';
    c.innerHTML = items.map(cardTodo).join('');
  } else if (state.page === 'archive') {
    await renderArchiveTree(seq);
  }
}

// ---------- 归档树（年 → 周/月 → 待办） ----------
// 「周/月」蓝底滑块：只改 transform 和文字 class，不重建 DOM，滑块才会滑过去
function syncAtMode(mode) {
  const bar = $('atbarSlot');
  if (!bar) return;
  const th = bar.querySelector('.at-mode-thumb');
  if (th) th.style.transform = `translateX(${mode === 'month' ? 100 : 0}%)`;
  bar.querySelectorAll('.at-mode button').forEach((b, i) => {
    b.classList.toggle('active', (i === 0) === (mode === 'week'));
  });
}
async function renderArchiveTree(seq) {
  const at = state.at;
  if (!at.loaded) {
    at.items = await pywebview.api.archive_items();
    at.loaded = true;
  }
  if (seq !== renderSeq) return;
  const all = at.items || [];
  let items = all;
  if (state.search) items = items.filter(t =>
    (t.title||'').toLowerCase().includes(state.search) ||
    (t.notes||'').toLowerCase().includes(state.search));
  const searching = !!state.search;

  // 年份统一按日历年(cy)分组；周号为该日历年内的第几周（前端统一计算，跨年不错位）
  const collectYears = (arr) => [...new Set(
    arr.map(t => t.cy).filter(y => y != null))].sort((a,b)=>b-a);
  const allYears = collectYears(all);
  const years = searching ? collectYears(items) : allYears;
  at.visibleIds = items.map(t => t.id);
  // 搜索条件变化后，先前勾选但已被过滤隐藏的记录要移出选择集：
  // 否则「搜 A 勾选 → 改搜 B → 删除」会把看不见的 A 记录一并永久删掉
  if (searching) {
    const vis = new Set(at.visibleIds);
    for (const k of Object.keys(at.selected)) {
      if (!vis.has(+k)) delete at.selected[k];
    }
  }
  if (!at.openYears.__init) {
    if (allYears.length) at.openYears[allYears[0]] = true;
    at.openYears.__init = true;
  }
  const sel = at.selected;
  const selCount = Object.keys(sel).filter(k => sel[k]).length;

  const curMode = at.groupMode || 'week';
  // 归档导出：单个按钮弹出格式选择，复用统一的 Win11 风格下拉；
  // transient 让格式选择不记忆上次选项，每次打开菜单默认不选中
  state.winSelects['atExportFmt'] = {
    value: '', keepLabel: true, transient: true, onChange: 'atExport',
    options: [
      { value: 'xlsx', label: 'Excel 文件 (.xlsx)' },
      { value: 'txt',  label: '文本 (.txt)' }
    ]
  };
  // 工具栏渲染到滚动区外面的 #atbarSlot，列表滚动时它一动不动。
  // 骨架只建一次：切换周/月时若重建整块 innerHTML，滑块会「瞬间跳位」滑不过去。
  const slot = $('atbarSlot');
  if (!slot.querySelector('.atbar')) {
    slot.innerHTML = `<div class="atbar">
    <span class="at-count">已选 <b id="atSelCount">${selCount}</b> 项</span>
    <div class="at-tools">
      <button class="at-icon-btn" aria-label="全选所有" onclick="atSelectAll()">
        <svg viewBox="0 0 18 18" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round"><path d="M2.8 4.9h4.6M2.8 9h4.6M2.8 13.1h4.6"/><path d="M9.5 9.2l2.3 2.3 3.9-4.9"/></svg><span class="lbl">全选</span>
      </button>
      <button class="at-icon-btn" aria-label="取消选择" onclick="atClearSelect()">
        <svg viewBox="0 0 18 18" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round"><path d="M5 5l8 8M13 5l-8 8"/></svg><span class="lbl">取消</span>
      </button>
      <button class="at-icon-btn danger" aria-label="删除选中" onclick="atDeleteSelected()">
        <svg viewBox="0 0 18 18" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round"><path d="M3 5.1h12"/><path d="M7.1 5.1V3.5c0-.4.3-.7.7-.7h2.4c.4 0 .7.3.7.7v1.6"/><path d="M4.7 5.1l.66 9.3c.04.5.46.9.96.9h5.36c.5 0 .92-.4.96-.9l.66-9.3"/><path d="M7.6 7.9v4.4M10.4 7.9v4.4"/></svg><span class="lbl">删除</span>
      </button>
      <button class="at-icon-btn" aria-label="导出选中" onclick="atExportClick(event)">
        <svg viewBox="0 0 18 18" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round"><path d="M9 11.9V3.1"/><path d="M5.7 6.4L9 3.1l3.3 3.3"/><path d="M3.2 12.4v1.9c0 .6.4 1 1 1h9.6c.6 0 1-.4 1-1v-1.9"/></svg><span class="lbl">导出</span>
      </button>
    </div>
    <div class="spacer"></div>
    <div class="at-mode">
      <span class="at-mode-thumb" style="transform:translateX(${curMode==='month'?100:0}%)"></span>
      <button class="${curMode==='week'?'active':''}" onclick="atSetGroupBy('week')">周</button>
      <button class="${curMode==='month'?'active':''}" onclick="atSetGroupBy('month')">月</button>
    </div>
  </div>`;
  } else {
    const cnt = $('atSelCount');
    if (cnt) cnt.textContent = selCount;
  }
  syncAtMode(curMode);
  let html = '';

  if (!all.length) {
    at.visibleIds = [];
    html += `<div class="empty"><div class="big">▤</div><p>还没有归档记录</p></div>`;
    $('content').innerHTML = html;
    return;
  }
  if (!items.length) {
    at.visibleIds = [];
    html += `<div class="empty"><div class="big">🔍</div><p>没有匹配的归档记录</p></div>`;
    $('content').innerHTML = html;
    return;
  }

  at.yearGroups = {};
  for (const year of years) {
    const yearItems = items.filter(t => t.cy === year);
    if (!yearItems.length) continue;
    const yOpen = searching ? true : at.openYears[year];
    const mode = curMode;
    const gid = (key) => `${year}-${mode}-${key}`;
    const groups = atBuildGroups(yearItems, year, mode, gid);
    at.yearGroups[year] = yearItems.map(t => t.id);
    const yearPicked = yearItems.filter(t => sel[t.id]).length;
    const yearAllPicked = yearPicked === yearItems.length;
    html += `<div class="at-year">
      <div class="at-year-head" onclick="atToggleYear(${year})">
        <input type="checkbox" class="at-ycheck"
          data-year="${year}" data-sel="${yearPicked}" data-total="${yearItems.length}"
          ${yearAllPicked?'checked':''} onclick="event.stopPropagation()"
          onchange="atToggleYearAll(${year},this.checked)"
          aria-label="${esc(I18N.yearAll(year))}">
        <span class="at-caret ${yOpen?'open':''}">▸</span>
        <b>${I18N.yearLabel(year)}</b><span class="at-num">${I18N.count(yearItems.length)}</span>
      </div>`;
    if (yOpen) {
      html += `<div class="at-year-body">`;
      for (const g of groups) {
        // 分组已按时间倒序，首个分组即最新周/月，默认展开
        if (at.openGroups[g.id] === undefined) at.openGroups[g.id] = (g === groups[0]);
        const gOpen = searching ? true : !!at.openGroups[g.id];
        const picked = g.items.filter(t => sel[t.id]).length;
        const allPicked = picked === g.items.length;
        at.groups = at.groups || {};
        at.groups[g.id] = g.items.map(t => t.id);
        const range = mode === 'week' ? atWeekRange(year, g.key) : atMonthRange(year, g.key);
        html += `<div class="at-group">
          <div class="at-group-head">
            <input type="checkbox" class="at-gcheck" data-gid="${g.id}" data-sel="${picked}" data-total="${g.items.length}"
              ${allPicked?'checked':''} onclick="event.stopPropagation()" onchange="atToggleGroupAll('${g.id}',this.checked)">
            <span class="at-gname" onclick="atToggleGroup('${g.id}')">
              <span class="at-caret ${gOpen?'open':''}">▸</span>${esc(g.label)}
              <span class="at-range">${esc(range)}</span><span class="at-num">${I18N.count(g.items.length)}</span>
            </span>
          </div>`;
        if (gOpen) {
          html += `<div class="at-items">` + g.items.map(t => atItemRow(t)).join('') + `</div>`;
        }
        html += `</div>`;
      }
      html += `</div>`;
    }
    html += `</div>`;
  }
  $('content').innerHTML = html;
  document.querySelectorAll('input.at-gcheck, input.at-ycheck').forEach(el => {
    el.indeterminate = +el.dataset.sel > 0 && +el.dataset.sel < +el.dataset.total;
  });
}

function atBuildGroups(items, year, mode, gid) {
  const map = {};
  // 同一年所有事项共用 jan1 / 偏移，避免每条归档重复创建两个 Date
  const jan1 = new Date(year, 0, 1);
  const yearOffset = (jan1.getDay() + 6) % 7;
  for (const t of items) {
    const key = mode === 'week' ? atWeekOfYear(t, year, jan1, yearOffset) : t.cm;
    if (key == null) continue;
    (map[key] || (map[key] = [])).push(t);
  }
  // 时间倒序：最新的一周 / 一个月排在最上面
  const keys = Object.keys(map).map(Number).sort((a,b)=>b-a);
  return keys.map(k => ({
    key: k,
    id: gid(k),
    label: mode === 'week' ? I18N.week(k) : I18N.month(k),
    items: map[k]
  }));
}
// 完成日期在日历年内的周序号：周一为一周起点，含 1 月 1 日的那周为第 1 周。
function atWeekOfYear(t, year, jan1 = new Date(year, 0, 1), offset = (jan1.getDay() + 6) % 7) {
  const s = (t.completed_at || '').slice(0, 10);
  const p = s.split('-').map(Number);
  if (p.length !== 3 || p[0] !== year) return null;
  const d = new Date(p[0], p[1] - 1, p[2]);
  // offset 是 1 月 1 日是本周第几天（周一=0）。
  // Math.round：两个本地午夜的毫秒差在夏令时时区不是整天数（±1 小时），
  // 不取整会让恰为周一的记录被 floor 划进上一周
  return Math.floor((offset + Math.round((d - jan1) / 86400000)) / 7) + 1;
}
function atWeekRange(year, week) {
  const jan1 = new Date(year, 0, 1);
  const offset = (jan1.getDay() + 6) % 7;
  const start = new Date(jan1);
  start.setDate(jan1.getDate() - offset + (week - 1) * 7);
  const end = new Date(start); end.setDate(start.getDate() + 6);
  return `${ymd(start)} — ${ymd(end)}`;
}
function atMonthRange(year, month) {
  const last = new Date(year, month, 0).getDate();
  const p = n => String(n).padStart(2, '0');
  return `${year}-${p(month)}-01 — ${year}-${p(month)}-${p(last)}`;
}
function atItemRow(t) {
  const picked = !!state.at.selected[t.id];
  return `<div class="at-item ${picked?'picked':''}" data-id="${t.id}" title="单击左侧复选框选择，双击查看详情"
      ondblclick="atRowDblClick(event,${t.id})">
    <input type="checkbox" class="at-icheck" ${picked?'checked':''}
      onclick="event.stopPropagation()" ondblclick="event.stopPropagation()"
      onchange="atToggleSelect(${t.id},this.checked)">
    <div class="at-item-main">
      <div class="at-item-title" data-i18n-skip>\u200B${esc(t.title)}</div>
      <div class="at-item-meta">完成于 ${esc(t.completed_at||'')}</div>
      ${t.complete_notes ? `<div class="at-item-note">完成情况：<span data-i18n-skip>\u200B${linkify(t.complete_notes)}</span></div>` : ''}
    </div>
    <div class="card-actions" onclick="event.stopPropagation()" ondblclick="event.stopPropagation()">
      <button class="icon-btn edit" title="编辑完成情况" onclick="openArchiveNote(${t.id})"><svg><use href="#ic-edit"/></svg></button>
      <button class="icon-btn restore" title="恢复为待办" onclick="restoreTodo(${t.id})"><svg><use href="#ic-restore"/></svg></button>
      <button class="icon-btn del" title="彻底删除" onclick="deleteTodo(${t.id})"><svg><use href="#ic-del"/></svg></button>
    </div>
  </div>`;
}
// 勾选/取消只由行首复选框负责；整行双击只打开只读详情，不改变选择状态。
window.atRowDblClick = (e, id) => {
  e.preventDefault();
  showArchiveDetail(id);
};

window.atToggleYear = (year) => {
  state.at.openYears[year] = !state.at.openYears[year];
  render();
};
window.atSetGroupBy = (mode) => {
  if (state.at.groupMode === mode) return;
  state.at.groupMode = mode;
  state.at.openGroups = {};
  syncAtMode(mode);   // 滑块自己滑过去；列表直接换，不做淡入（用户反馈闪一下很难受）
  render();
};
window.atToggleGroup = (gid) => {
  state.at.openGroups[gid] = !state.at.openGroups[gid];
  render();
};
// 勾选状态只影响复选框/半选/picked 样式/顶部计数，用局部 DOM 更新即可，
// 避免每次勾选都全量重建整棵归档树（大归档量时明显卡顿）。
function refreshArchiveSelection() {
  const sel = state.at.selected;
  const c = $('content');
  if (!c) return;
  const cnt = $('atSelCount');
  if (cnt) cnt.textContent = Object.keys(sel).filter(k => sel[k]).length;
  c.querySelectorAll('.at-item').forEach(row => {
    const id = +row.dataset.id;
    const on = !!sel[id];
    row.classList.toggle('picked', on);
    const box = row.querySelector('input.at-icheck');
    if (box && box.checked !== on) box.checked = on;
  });
  c.querySelectorAll('input.at-gcheck, input.at-ycheck').forEach(el => {
    const ids = el.classList.contains('at-gcheck')
      ? ((state.at.groups && state.at.groups[el.dataset.gid]) || [])
      : ((state.at.yearGroups && state.at.yearGroups[el.dataset.year]) || []);
    let picked = 0;
    for (const id of ids) if (sel[id]) picked++;
    el.checked = ids.length > 0 && picked === ids.length;
    el.indeterminate = picked > 0 && picked < ids.length;
    el.dataset.sel = picked;
    el.dataset.total = ids.length;
  });
}
window.atToggleSelect = (id, on) => {
  if (on) state.at.selected[id] = true; else delete state.at.selected[id];
  refreshArchiveSelection();
};
window.atToggleGroupAll = (gid, on) => {
  const ids = (state.at.groups && state.at.groups[gid]) || [];
  for (const id of ids) { if (on) state.at.selected[id] = true; else delete state.at.selected[id]; }
  refreshArchiveSelection();
};
window.atToggleYearAll = (year, on) => {
  const ids = (state.at.yearGroups && state.at.yearGroups[year]) || [];
  for (const id of ids) { if (on) state.at.selected[id] = true; else delete state.at.selected[id]; }
  refreshArchiveSelection();
};
window.atSelectAll = () => {
  // 只勾选当前可见（搜索过滤后）的记录，避免搜索时全选把隐藏记录一起删掉
  const ids = Array.isArray(state.at.visibleIds)
    ? state.at.visibleIds
    : (state.at.items || []).map(t => t.id);
  for (const id of ids) state.at.selected[id] = true;
  refreshArchiveSelection();
};
window.atClearSelect = () => { state.at.selected = {}; refreshArchiveSelection(); };
window.selectedIds = () => Object.keys(state.at.selected).map(Number).filter(id => state.at.selected[id]);
window.atExport = async (fmt) => {
  fmt = fmt || 'xlsx';
  const ids = selectedIds();
  if (!ids.length) { toast('导出失败', '请先勾选要导出的归档记录', true); return; }
  const r = await pywebview.api.export_ids(fmt, ids);
  toast(r.ok ? '导出完成' : '导出失败', r.msg, !r.ok);
};
// 未勾选任何归档记录时点击“导出选中”直接提示，不弹格式菜单
window.atExportClick = (ev) => {
  if (!selectedIds().length) { toast('导出失败', '请先勾选要导出的归档记录', true); return; }
  toggleWinSelect(ev, 'atExportFmt');
};
window.atDeleteSelected = async () => {
  const ids = selectedIds();
  if (!ids.length) { toast('删除失败', '请先勾选要删除的归档记录', true); return; }
  askConfirm('确认批量删除', `确定要彻底删除选中的 ${ids.length} 条归档记录吗？此操作不可撤销。`, async () => {
    const n = await pywebview.api.delete_many(ids);
    state.at.selected = {};
    state.at.loaded = false;
    toast('已删除', `彻底删除 ${n} 条归档记录`);
    render();
  });
};

const REPEAT_LABEL = { daily:'每天', weekly:'每周', monthly:'每月' };
// 状态色按一件事的推进顺序走：蓝（开始时间未到）→ 绿（进行中）→ 橙（今天到期）→ 红（已过期）。
// 判定顺序：已过期 → 开始时间未到 → 今天到期 → 进行中 → 未开始。
// 「已逾期」优先于「进行中」：只要结束时间已过且未完成，就必须显示红色逾期，
// 不能因为点过「进行中」而把逾期事实盖掉；「进行中」仍由标题上的绿色小徽章单独表达。
// 无到期时间 / 日期非法的进行中事项没有逾期概念，仍显示绿色。
function dueState(t) {
  if (!t.due_at) return t.in_progress ? { cls:'in-progress', tag:'' } : { cls:'', tag:'' };
  const due = new Date(t.due_at.replace(/-/g,'/'));
  if (isNaN(due.getTime())) return t.in_progress ? { cls:'in-progress', tag:'' } : { cls:'', tag:'' };
  const now = new Date();
  const tomorrow = new Date(now.getFullYear(), now.getMonth(), now.getDate()+1).getTime();
  if (due.getTime() < now) return { cls:'overdue', tag:'已逾期' };
  const start = t.start_at ? new Date(t.start_at.replace(/-/g,'/')) : null;
  const hasStart = !!(start && !isNaN(start.getTime()));
  // 点过「进行中」的事项即使开始时间被编辑推到未来，也保持绿色：
  // 蓝色「未开始」边框配绿色「进行中」徽章自相矛盾
  if (hasStart && start.getTime() > now.getTime())
    return t.in_progress ? { cls:'in-progress', tag:'' } : { cls:'not-started', tag:'' };
  if (due.getTime() < tomorrow) return { cls:'due-today', tag:'今天到期' };
  if (t.in_progress || hasStart) return { cls:'in-progress', tag:'' };
  return { cls:'not-started', tag:'' };
}
// 详情里的状态文案与卡片边框色保持同一套判定，避免「边框绿色、状态写待办」这种自相矛盾
const STATE_LABEL = { overdue:'已逾期', 'due-today':'今天到期', 'in-progress':'进行中', 'not-started':'未开始' };
function stateHtml(t) {
  const cls = dueState(t).cls;
  if (!cls) return '待办';
  return `<span class="due-tag ${cls}">${STATE_LABEL[cls] || '待办'}</span>`;
}
function cardTodo(t) {
  const due = t.due_at ? formatDue(t.due_at) : '无到期时间';
  const when = t.start_at ? `${formatDue(t.start_at)} → ${due}` : due;
  const ds = dueState(t);
  const rep = REPEAT_LABEL[t.repeat_rule];
  return `<div class="card ${ds.cls}" data-id="${t.id}" draggable="true" ondblclick="showTodoDetail(${t.id})">
    <div class="card-body">
      <div class="card-title"><span data-i18n-skip>\u200B${esc(t.title)}</span> ${t.in_progress ? `<span class="prog-badge">进行中</span>` : ''}${rep ? `<span class="repeat-badge">${rep}</span>` : ''}</div>
      ${t.notes ? `<div class="card-notes" data-i18n-skip>\u200B${linkify(t.notes)}</div>` : ''}
      <div class="card-meta">
        <span class="due-tag ${ds.cls}">🕐 ${esc(when)}${ds.tag ? ` · ${ds.tag}` : ''}</span>
        ${t.remind_before ? `<span>提前 ${t.remind_before} 分钟</span>` : ''}
      </div>
    </div>
    <div class="card-actions" ondblclick="event.stopPropagation()">
      <button class="icon-btn edit" title="编辑" onclick="openEdit(${t.id})"><svg><use href="#ic-edit"/></svg></button>
      <button class="icon-btn done" title="标记完成" onclick="completeTodo(${t.id})"><svg><use href="#ic-done"/></svg></button>
      <button class="icon-btn del" title="删除" onclick="deleteTodo(${t.id})"><svg><use href="#ic-del"/></svg></button>
    </div>
  </div>`;
}

// ---------- 拖拽排序 ----------
let dragId = null;
document.addEventListener('dragstart', e => {
  const card = e.target.closest && e.target.closest('#content .card[data-id]');
  if (!card) return;
  dragId = card.dataset.id;
  card.classList.add('dragging');
  e.dataTransfer.effectAllowed = 'move';
  try { e.dataTransfer.setData('text/plain', dragId); } catch (_) {}
});
document.addEventListener('dragend', e => {
  const card = e.target.closest && e.target.closest('#content .card[data-id]');
  if (card) card.classList.remove('dragging');
  document.querySelectorAll('.card.drag-over').forEach(c => c.classList.remove('drag-over'));
  dragId = null;
});
document.addEventListener('dragover', e => {
  if (dragId === null) return;
  const card = e.target.closest && e.target.closest('#content .card[data-id]');
  if (!card || card.dataset.id === dragId) return;
  e.preventDefault();
  e.dataTransfer.dropEffect = 'move';
  document.querySelectorAll('.card.drag-over').forEach(c => c.classList.remove('drag-over'));
  card.classList.add('drag-over');
});
document.addEventListener('drop', async e => {
  const card = e.target.closest && e.target.closest('#content .card[data-id]');
  if (!card || dragId === null) return;
  e.preventDefault();
  const targetId = card.dataset.id;
  if (targetId === dragId) return;
  const container = $('content');
  const cards = Array.from(container.querySelectorAll('.card[data-id]'));
  const dragged = cards.find(c => c.dataset.id === dragId);
  if (!dragged) return;
  // 插入到目标卡片位置
  if (dragged.getBoundingClientRect().top < card.getBoundingClientRect().top) {
    card.parentNode.insertBefore(dragged, card.nextSibling);
  } else {
    card.parentNode.insertBefore(dragged, card);
  }
  const visibleOrder = Array.from(container.querySelectorAll('.card[data-id]')).map(c => Number(c.dataset.id));
  dragId = null;
  try {
    // 合并未在当前视图显示的待办，保持其后置顺序，保证全量排序稳定
    const all = await pywebview.api.active();
    const allIds = all.map(t => t.id);
    const full = visibleOrder.concat(allIds.filter(id => !visibleOrder.includes(id)));
    await pywebview.api.reorder(full);
  } catch (_) {}
  await render();
});

function cardArchive(t) {
  return `<div class="card">
    <div class="card-body">
      <div class="card-title" data-i18n-skip>\u200B${esc(t.title)}</div>
      ${t.notes ? `<div class="card-notes" data-i18n-skip>\u200B${linkify(t.notes)}</div>` : ''}
      <div class="card-meta"><span>✓ 完成于 ${esc(t.completed_at||'')}</span></div>
    </div>
    <div class="card-actions">
      <button class="icon-btn restore" title="恢复为待办" onclick="restoreTodo(${t.id})"><svg><use href="#ic-restore"/></svg></button>
      <button class="icon-btn del" title="彻底删除" onclick="deleteTodo(${t.id})"><svg><use href="#ic-del"/></svg></button>
    </div>
  </div>`;
}

function formatDue(s) {
  // s: "2026-11-22 09:00:00"
  if (!s) return '';
  const parts = s.split(' ');
  if (parts.length >= 2) return parts[0] + ' ' + parts[1].slice(0,5);
  return s;
}

// ---------- 日历选择（仿 Windows 日历） ----------
const pad2 = n => String(n).padStart(2, '0');
function ymd(d) { return `${d.getFullYear()}-${pad2(d.getMonth()+1)}-${pad2(d.getDate())}`; }
function parseYmd(s) {
  const m = /^(\d{4})-(\d{2})-(\d{2})$/.exec((s || '').trim());
  return m ? new Date(+m[1], +m[2] - 1, +m[3]) : null;
}
// 带时分的完整时间（结束时间用于判断「还没到期」），拿不到时分时按 00:00 算
function parseYmdHms(s) {
  const m = /^(\d{4})-(\d{2})-(\d{2})(?:[ T](\d{1,2}):(\d{2})(?::(\d{2}))?)?/.exec((s || '').trim());
  return m ? new Date(+m[1], +m[2] - 1, +m[3], +(m[4] || 0), +(m[5] || 0), +(m[6] || 0)) : null;
}
function setDateButton(target, value) {
  const btn = $(target === 'start' ? 'fStartDate' : 'fEndDate');
  btn.textContent = value || '选择日期';
  btn.classList.toggle('placeholder', !value);
}
function openCalendar(target, anchor) {
  state.calTarget = target;
  state.calView = 'day';
  const btn = $(target === 'start' ? 'fStartDate' : 'fEndDate');
  const cur = parseYmd(btn.textContent);
  const base = cur || new Date();
  state.calYear = base.getFullYear();
  state.calMonth = base.getMonth() + 1;
  state.calSelected = cur ? ymd(cur) : null;
  renderCalendar();
  const pop = $('calPopup');
  pop.classList.add('show');
  const r = anchor.getBoundingClientRect();
  const w = 282, h = pop.offsetHeight || 330;
  let left = r.left, top = r.bottom + 6;
  if (left + w > window.innerWidth - 12) left = window.innerWidth - w - 12;
  if (top + h > window.innerHeight - 12) top = Math.max(12, r.top - h - 6);
  pop.style.left = Math.max(12, left) + 'px';
  pop.style.top = top + 'px';
}
function closeCalendar() {
  $('calPopup').classList.remove('show');
  state.calTarget = null;
}
function renderCalendar() {
  const period = $('calPeriod'), body = $('calBody'), today = ymd(new Date());
  if (state.calView === 'day') {
    period.textContent = I18N.yearMonth(state.calYear, state.calMonth);
    let html = '<div class="cal-grid">' +
      [0,1,2,3,4,5,6].map(i => `<div class="cal-week">${esc(I18N.weekdayShort(i))}</div>`).join('');
    const first = new Date(state.calYear, state.calMonth - 1, 1);
    const offset = (first.getDay() + 6) % 7;  // 周一作为一周起点
    const start = new Date(state.calYear, state.calMonth - 1, 1 - offset);
    for (let i = 0; i < 42; i++) {
      const d = new Date(start.getFullYear(), start.getMonth(), start.getDate() + i);
      const key = ymd(d), cls = ['cal-day'];
      if (d.getMonth() + 1 !== state.calMonth) cls.push('other');
      if (key === today) cls.push('today');
      if (key === state.calSelected) cls.push('sel');
      html += `<button type="button" class="${cls.join(' ')}" onclick="calPickDate('${key}')">${d.getDate()}</button>`;
    }
    body.innerHTML = html + '</div>';
  } else if (state.calView === 'month') {
    period.textContent = I18N.yearOnly(state.calYear);
    let html = '<div class="cal-cells">';
    for (let m = 1; m <= 12; m++) {
      html += `<button type="button" class="cal-cell${m === state.calMonth ? ' sel' : ''}" onclick="calPickMonth(${m})">${esc(I18N.monthShort(m))}</button>`;
    }
    body.innerHTML = html + '</div>';
  } else {
    const from = state.calYear - 5;
    period.textContent = `${from} - ${from + 11}`;
    let html = '<div class="cal-cells">';
    for (let y = from; y < from + 12; y++) {
      html += `<button type="button" class="cal-cell${y === state.calYear ? ' sel' : ''}" onclick="calPickYear(${y})">${y}</button>`;
    }
    body.innerHTML = html + '</div>';
  }
}
function switchCalView() {
  state.calView = state.calView === 'day' ? 'month' : state.calView === 'month' ? 'year' : 'day';
  renderCalendar();
}
function calShift(delta) {
  if (state.calView === 'day') {
    const d = new Date(state.calYear, state.calMonth - 1 + delta, 1);
    state.calYear = d.getFullYear(); state.calMonth = d.getMonth() + 1;
  } else if (state.calView === 'month') {
    state.calYear += delta;
  } else {
    state.calYear += delta * 12;
  }
  renderCalendar();
}
// 起止时间联动：改动一方后保证 开始 <= 结束（相等合法）
function rangeVals() {
  const toDt = (dateStr, hm) => {
    const d = parseYmd(dateStr);
    if (!d || !/^\d{2}:\d{2}$/.test(hm || '')) return null;
    const [h, m] = hm.split(':').map(Number);
    return new Date(d.getFullYear(), d.getMonth(), d.getDate(), h, m);
  };
  return {
    start: toDt($('fStartDate').textContent.trim(), $('fStartTime').value),
    end: toDt($('fEndDate').textContent.trim(), $('fEndTime').value),
  };
}
function syncStartChanged() {
  const { start, end } = rangeVals();
  if (start && end && start > end) {
    setDateButton('end', ymd(start));
    $('fEndTime').value = `${pad2(start.getHours())}:${pad2(start.getMinutes())}`;
  }
}
function syncEndChanged() {
  const { start, end } = rangeVals();
  if (start && end && end < start) {
    setDateButton('start', ymd(end));
    $('fStartTime').value = `${pad2(end.getHours())}:${pad2(end.getMinutes())}`;
  }
}
function calPickDate(value) {
  const target = state.calTarget;
  state.calSelected = value;
  setDateButton(target, value);
  closeCalendar();
  if (target === 'start') syncStartChanged();
  else if (target === 'end') syncEndChanged();
}
function calPickMonth(m) { state.calMonth = m; state.calView = 'day'; renderCalendar(); }
function calPickYear(y) { state.calYear = y; state.calView = 'month'; renderCalendar(); }
function calGoToday() { calPickDate(ymd(new Date())); }

// 浮层内部点击（含重绘后脱离 DOM 的按钮）统一在此截断，
// 避免冒泡到 document 后被误判为“点击外部”而关闭日历。
$('calPopup').addEventListener('click', e => e.stopPropagation());

$('calPrev').addEventListener('click', () => calShift(-1));
$('calNext').addEventListener('click', () => calShift(1));
$('calToday').addEventListener('click', calGoToday);
document.addEventListener('click', e => {
  if (!$('calPopup').classList.contains('show')) return;
  if (e.target.closest('#calPopup') || e.target.closest('.date-pick')) return;
  // 兜底：重绘后脱离 DOM 的按钮，父链已断开，用坐标判断是否仍落在浮层内
  const box = $('calPopup').getBoundingClientRect();
  if (e.clientX >= box.left && e.clientX <= box.right &&
      e.clientY >= box.top && e.clientY <= box.bottom) return;
  closeCalendar();
});
document.addEventListener('keydown', e => {
  if (e.key !== 'Escape') return;
  closeCalendar();
  closeTimePicker();
});
// 弹窗滚动时关掉时间/日历浮层：两者是 fixed 定位，输入框随弹窗滚走后
// 浮层留在原屏幕位置，继续点选会写进已滚出视野的输入框（与 winSelect 同策略）。
// 浮层内部的滚动（时/分列表、日历网格）不在此列。
document.addEventListener('scroll', e => {
  const t = e.target;
  if (t && t.closest && (t.closest('#timePopup') || t.closest('#calPopup'))) return;
  closeTimePicker();
  closeCalendar();
}, true);

// ---------- 时间选择（自绘弹层，双击即确定） ----------
// 原生 input[type=time] 的弹层是 WebView2 自己绘制的原生控件，DOM 里根本拿不到，
// 所以「双击确定」没法加在它上面。这里把时间框换成只读文本框，弹层自己画：
// 单击时/分即生效（相当于边选边预览），双击同一项 = 确定并收起，点外面或 Esc 也算确定。
let tpInput = null;   // 当前正在编辑的输入框
let tpHour = 0, tpMin = 0;

function timeFieldHtml(id, value) {
  return `<div class="tp-wrap"><input type="text" readonly id="${id}" value="${esc(value)}"`
    + ` onclick="openTimePicker(this)"><svg class="tp-ico" aria-hidden="true"><use href="#ic-clock"/></svg></div>`;
}
function tpBuild() {
  if ($('tpHours').childElementCount) return;
  const col = max => Array.from({ length: max }, (_, i) =>
    `<button type="button" class="tp-item" data-v="${i}">${pad2(i)}</button>`).join('');
  $('tpHours').innerHTML = col(24);
  $('tpMins').innerHTML = col(60);
}
// 只切 class，不重绘节点：重绘会让双击的第二次点击落在一个新节点上，dblclick 就发不出来
function tpMark() {
  [...$('tpHours').children].forEach(b => b.classList.toggle('sel', +b.dataset.v === tpHour));
  [...$('tpMins').children].forEach(b => b.classList.toggle('sel', +b.dataset.v === tpMin));
}
function tpScrollToSel() {
  [['tpHours', tpHour], ['tpMins', tpMin]].forEach(([id, v]) => {
    const c = $(id), it = c.children[v];
    if (!it) return;
    c.scrollTop = it.offsetTop - (c.clientHeight - it.offsetHeight) / 2;
  });
}
function openTimePicker(input) {
  const m = /^(\d{1,2}):(\d{2})/.exec(input.value || '') || [];
  tpHour = Math.min(23, Math.max(0, +(m[1] || 0)));
  tpMin = Math.min(59, Math.max(0, +(m[2] || 0)));
  if (tpInput && tpInput !== input) tpInput.classList.remove('open');
  tpInput = input;
  tpBuild();
  tpMark();
  const pop = $('timePopup');
  pop.classList.add('show');
  input.classList.add('open');
  const r = input.getBoundingClientRect();
  const w = pop.offsetWidth, h = pop.offsetHeight;
  let left = r.right - w;                    // 右对齐输入框，弹层不会伸出弹窗外
  if (left + w > window.innerWidth - 12) left = window.innerWidth - w - 12;
  if (left < 12) left = 12;
  let top = r.bottom + 6;
  if (top + h > window.innerHeight - 12) top = Math.max(12, r.top - h - 6);
  pop.style.left = left + 'px';
  pop.style.top = top + 'px';
  tpScrollToSel();
}
function closeTimePicker() {
  const pop = $('timePopup');
  if (!pop) return;
  pop.classList.remove('show');
  if (tpInput) tpInput.classList.remove('open');
  tpInput = null;
}
function tpSet(h, m) {
  tpHour = h; tpMin = m;
  tpMark();
  if (!tpInput) return;
  const v = `${pad2(h)}:${pad2(m)}`;
  if (tpInput.value === v) return;
  tpInput.value = v;
  // 走 change 事件，起止时间联动的现有监听照旧生效
  tpInput.dispatchEvent(new Event('change', { bubbles: true }));
}
function tpItemPick(e, close) {
  const it = e.target.closest && e.target.closest('.tp-item');
  if (!it) return;
  e.stopPropagation();
  const isHour = it.parentElement.id === 'tpHours';
  const v = +it.dataset.v;
  tpSet(isHour ? v : tpHour, isHour ? tpMin : v);
  if (close) closeTimePicker();
}
$('timePopup').addEventListener('click', e => tpItemPick(e, false));
$('timePopup').addEventListener('dblclick', e => tpItemPick(e, true));
document.addEventListener('click', e => {
  if (!$('timePopup').classList.contains('show')) return;
  if (e.target.closest('#timePopup') || e.target.closest('.tp-wrap')) return;
  closeTimePicker();
});

// ---------- 归档筛选（全部/今年/本月/本周/指定年/月/周） ----------
function isoWeeksInYear(year) {
  // ISO 年只有 52 或 53 周：看 12 月 28 日所在周
  const d = new Date(year, 11, 28);
  const day = (d.getDay() + 6) % 7; // 周一=0
  d.setDate(d.getDate() - day + 3); // 移到该周周四
  const jan4 = new Date(d.getFullYear(), 0, 4);
  const jan4Day = (jan4.getDay() + 6) % 7;
  jan4.setDate(jan4.getDate() - jan4Day + 3);
  return Math.round((d - jan4) / (7 * 86400000)) + 1;
}
function mondayOfISOWeek(year, week) {
  const jan4 = new Date(year, 0, 4);
  const jan4Day = (jan4.getDay() + 6) % 7; // 周一=0
  const monday = new Date(jan4);
  monday.setDate(jan4.getDate() - jan4Day + (week - 1) * 7);
  return monday;
}
function archiveRangeTip(flt) {
  const now = new Date();
  const y = flt.year || now.getFullYear();
  const en = window.I18N && I18N.lang() === 'en';
  const pad = n => String(n).padStart(2, '0');
  if (flt.kind === 'year') {
    return en ? `${y}-01-01 — ${y}-12-31`
              : `${y} 年 1 月 1 日 — ${y} 年 12 月 31 日`;
  }
  if (flt.kind === 'month') {
    const m = flt.month || 1;
    const last = new Date(y, m, 0).getDate();
    return en ? `${y}-${pad(m)}-01 — ${y}-${pad(m)}-${pad(last)}`
              : `${y} 年 ${m} 月 1 日 — ${m} 月 ${last} 日`;
  }
  if (flt.kind === 'week') {
    const w = Math.min(flt.week || 1, isoWeeksInYear(y));
    const start = mondayOfISOWeek(y, w);
    const end = new Date(start); end.setDate(start.getDate() + 6);
    return `${ymd(start)} — ${ymd(end)}` + (en ? ' (ISO week)' : '（ISO 周）');
  }
  if (flt.kind === 'this_week') {
    const day = (now.getDay() + 6) % 7;
    const start = new Date(now); start.setDate(now.getDate() - day);
    const end = new Date(start); end.setDate(start.getDate() + 6);
    return `${ymd(start)} — ${ymd(end)}`;
  }
  if (flt.kind === 'this_month') {
    const m = now.getMonth() + 1, last = new Date(now.getFullYear(), m, 0).getDate();
    return en ? `${now.getFullYear()}-${pad(m)}-01 — ${now.getFullYear()}-${pad(m)}-${pad(last)}`
              : `${now.getFullYear()} 年 ${m} 月 1 日 — ${m} 月 ${last} 日`;
  }
  if (flt.kind === 'this_year') {
    return en ? `${now.getFullYear()}-01-01 — ${now.getFullYear()}-12-31`
              : `${now.getFullYear()} 年 1 月 1 日 — 12 月 31 日`;
  }
  return en ? 'All archived items' : '全部归档记录';
}
async function initArchiveFilter() {
  const years = await pywebview.api.archive_years();
  state.archiveYears = Array.isArray(years) ? years : [];
  let f = await pywebview.api.get_setting('archive_filter');
  if (!f || !f.kind) {
    // 兼容旧版 archive_mode：week→本周，month→本月，all→全部
    const old = await pywebview.api.get_setting('archive_mode');
    f = old === 'week' ? { kind: 'this_week' } : old === 'all' ? { kind: 'all' } : { kind: 'this_month' };
  }
  state.archiveFilter = f;
  state.archiveFilterLoaded = true;
}
async function persistArchiveFilter() {
  await pywebview.api.set_setting('archive_filter', state.archiveFilter);
  await pywebview.api.set_setting('archive_mode', 'all'); // 旧字段不再作为筛选依据
}
window.setArchiveKind = async (kind) => {
  const y = state.archiveFilter?.year || new Date().getFullYear();
  const f = { kind };
  if (kind === 'year' || kind === 'month' || kind === 'week') {
    f.year = y;
    if (kind === 'month') f.month = state.archiveFilter?.month || new Date().getMonth() + 1;
    if (kind === 'week') {
      const iso = new Date(); const d = new Date(iso.getFullYear(), iso.getMonth(), iso.getDate());
      const day = (d.getDay() + 6) % 7; d.setDate(d.getDate() - day + 3);
      const jan4 = new Date(d.getFullYear(), 0, 4); const jd = (jan4.getDay() + 6) % 7;
      jan4.setDate(jan4.getDate() - jd + 3);
      f.week = Math.round((d - jan4) / (7 * 86400000)) + 1;
    }
  }
  state.archiveFilter = f;
  await persistArchiveFilter();
  render();
};
window.setArchiveYear = async (y) => {
  state.archiveFilter.year = y;
  if (state.archiveFilter.kind === 'week')
    state.archiveFilter.week = Math.min(state.archiveFilter.week || 1, isoWeeksInYear(y));
  await persistArchiveFilter();
  render();
};
window.setArchiveMonth = async (m) => {
  state.archiveFilter.month = m;
  await persistArchiveFilter();
  render();
};
window.setArchiveWeek = async (w) => {
  state.archiveFilter.week = w;
  await persistArchiveFilter();
  render();
};
// 标记完成：先弹窗（完成情况可选填写），确认后落库并移入归档。
// afterDone 用于提醒弹窗：完成后还需标记该提醒已触发。
function openComplete(id, afterDone) {
  state.completingId = id;
  state.completeAfter = afterDone || null;
  $('fCompleteNotes').value = '';
  pywebview.api.get(id).then(t => {
    $('completeTodoName').textContent = t ? '\u200B' + t.title : '';
  });
  $('completeOverlay').classList.add('show');
  setTimeout(() => $('fCompleteNotes').focus(), 50);
}
window.completeTodo = (id) => openComplete(id);
$('completeCancel').addEventListener('click', () => $('completeOverlay').classList.remove('show'));
$('completeOverlay').addEventListener('click', e => {
  if (e.target === $('completeOverlay')) $('completeOverlay').classList.remove('show');
});
$('completeOk').addEventListener('click', async () => {
  const id = state.completingId;
  if (!id) return;
  const btn = $('completeOk');
  if (btn.disabled) return;              // 连点只算一次
  btn.disabled = true;
  const notes = $('fCompleteNotes').value.trim();
  let err = null;
  try {
    err = await pywebview.api.complete(id, notes);
  } catch (e) {
    err = '完成失败：' + (e && e.message ? e.message : e);
  } finally {
    btn.disabled = false;
  }
  if (err) { toast('完成失败', err, true); return; }   // 失败时保留弹窗，用户可以重试
  $('completeOverlay').classList.remove('show');
  state.completingId = null;
  // 修复：完成后归档树缓存失效，切到归档页能立刻看到新记录
  state.at.loaded = false;
  if (state.completeAfter) { await state.completeAfter(); state.completeAfter = null; }
  toast('已完成', '待办已移入归档');
  render();
});

// 桌面提醒浮窗里点了「进行中 / 已完成」后，后端会调用这里让主窗口列表跟着变；
// 否则数据已经改了，列表却还是旧的，看起来像「确认完成却没归档」。
// 主窗口正开着编辑/详情等弹窗时不打断，等下一次交互自然刷新。
window.reminderRefresh = () => {
  if (document.querySelector('.overlay.show')) return;
  state.at.loaded = false;
  render();
};

// 删除 / 恢复统一走二次确认弹窗；删除是危险操作（红色按钮），恢复是普通操作
function askConfirm(title, body, onOk, opts) {
  opts = opts || {};
  const okBtn = $('confirmOk');
  $('confirmTitle').textContent = title;
  $('confirmBody').textContent = body;
  okBtn.textContent = opts.okText || '删除';
  okBtn.className = 'btn ' + (opts.danger === false ? 'primary' : 'danger-solid');
  const cancelBtn = $('confirmCancel');
  if (cancelBtn) cancelBtn.style.display = opts.hideCancel ? 'none' : '';
  const cb = $('confirmBody');
  if (opts.skipBody) cb.setAttribute('data-i18n-skip', ''); else cb.removeAttribute('data-i18n-skip');
  $('confirmOverlay').classList.add('show');
  okBtn.onclick = async () => {
    $('confirmOverlay').classList.remove('show');
    await onOk();
  };
}
$('confirmCancel').addEventListener('click', () => $('confirmOverlay').classList.remove('show'));
$('confirmOverlay').addEventListener('click', e => {
  if (e.target === $('confirmOverlay')) $('confirmOverlay').classList.remove('show');
});

window.deleteTodo = async (id) => {
  const t = await pywebview.api.get(id);
  const name = window.I18N ? I18N.protect(t ? t.title : '这条待办') : (t ? t.title : '这条待办');
  askConfirm('确认删除', `确定要删除「${name}」吗？此操作不可撤销。`, async () => {
    await pywebview.api.delete(id);
    if (state.page === 'archive') { state.at.loaded = false; delete state.at.selected[id]; }
    render();
  });
};
window.restoreTodo = async (id) => {
  const t = await pywebview.api.get(id);
  const name = window.I18N ? I18N.protect(t ? t.title : '这条事项') : (t ? t.title : '这条事项');
  askConfirm('恢复为待办', `确定要把「${name}」恢复为待办吗？恢复后它会回到待办列表，并按原时间重新安排提醒。`, async () => {
    const err = await pywebview.api.restore(id);
    // 重复待办已有未完成的一期时后端会拒绝恢复，避免同系列分叉、提醒翻倍
    if (typeof err === 'string' && err) { toast('恢复失败', err, true); return; }
    if (state.page === 'archive') { state.at.loaded = false; delete state.at.selected[id]; }
    render();
  }, { okText: '恢复', danger: false });
};

// 归档项编辑完成情况：仅通过编辑按钮触发（双击为只读详情）
function openArchiveNote(id) {
  state.archiveNoteId = id;
  const t = (state.at.items || []).find(x => x.id === id);
  $('archiveNoteTitle').textContent = t ? '\u200B' + t.title : '';
  $('fArchiveNote').value = t ? (t.complete_notes || '') : '';
  $('archiveNoteOverlay').classList.add('show');
  setTimeout(() => $('fArchiveNote').focus(), 50);
}
$('archiveNoteCancel').addEventListener('click', () => $('archiveNoteOverlay').classList.remove('show'));
$('archiveNoteOverlay').addEventListener('click', e => {
  if (e.target === $('archiveNoteOverlay')) $('archiveNoteOverlay').classList.remove('show');
});
$('archiveNoteOk').addEventListener('click', async () => {
  const id = state.archiveNoteId;
  if (!id) return;
  await pywebview.api.update_complete_notes(id, $('fArchiveNote').value.trim());
  $('archiveNoteOverlay').classList.remove('show');
  state.archiveNoteId = null;
  state.at.loaded = false; // 让归档树重新加载，显示更新后的完成情况
  render();
});

// ---------- 编辑弹窗 ----------
// ---------- 重复配置动态表单 ----------
const WEEKDAYS = ['周一','周二','周三','周四','周五','周六','周日'];
// 周几下拉：用与设置页同一套自绘组件（原生 select 的展开列表是系统弹层，样式改不了）
function weekdaySelectHtml(id, sel) {
  return winSelectHtml(id, {
    value: String(sel),
    options: WEEKDAYS.map((w, i) => ({ value: String(i), label: w }))
  });
}
function parseRepeatCfg(t) {
  if (!t || !t.repeat_config) return {};
  try { return JSON.parse(t.repeat_config) || {}; } catch (_) { return {}; }
}
// 渲染重复配置区。cfg 为已有配置（编辑时回填）；新建时留空由默认值填充。
window.renderRepeatConfig = (cfg) => {
  const box = $('repeatConfig');
  if (!box) return;
  cfg = cfg || {};
  const rule = selVal('fRepeat', 'none');
  // 重复待办由配置决定时间，隐藏下方的开始/结束时间字段
  const tf = $('timeFields');
  if (tf) tf.style.display = (rule === 'none') ? '' : 'none';
  if (rule === 'none') { box.innerHTML = ''; return; }
  // 默认时分取当前起止时间输入框的时分
  const defStart = ($('fStartTime') && $('fStartTime').value) || '09:00';
  const defEnd = ($('fEndTime') && $('fEndTime').value) || '10:00';
  const st = cfg.st || defStart, et = cfg.et || defEnd;
  if (rule === 'daily') {
    box.innerHTML = `
      <div class="rc-row">
        <span class="rc-label">每天</span>
        ${timeFieldHtml('rcSt', st)}
        <span class="rc-sep">至</span>
        ${timeFieldHtml('rcEt', et)}
      </div>
      <div class="rc-tip">每天在该时间段重复，完成后自动生成下一天。</div>`;
  } else if (rule === 'weekly') {
    const sw = cfg.sw != null ? cfg.sw : 0, ew = cfg.ew != null ? cfg.ew : 4;
    box.innerHTML = `
      <div class="rc-row">
        <span class="rc-label">开始</span>
        ${weekdaySelectHtml('rcSw', sw)}
        ${timeFieldHtml('rcSt', st)}
      </div>
      <div class="rc-row">
        <span class="rc-label">结束</span>
        ${weekdaySelectHtml('rcEw', ew)}
        ${timeFieldHtml('rcEt', et)}
      </div>
      <div class="rc-tip">每周从开始周几到结束周几重复，完成后自动生成下一周。</div>`;
  } else if (rule === 'monthly') {
    const sd = cfg.sd || 1, ed = cfg.ed || sd;
    box.innerHTML = `
      <div class="rc-row">
        <span class="rc-label">开始</span>
        <input type="number" id="rcSd" min="1" max="31" value="${+sd}">
        <span class="rc-sep">日</span>
        ${timeFieldHtml('rcSt', st)}
      </div>
      <div class="rc-row">
        <span class="rc-label">结束</span>
        <input type="number" id="rcEd" min="1" max="31" value="${+ed}">
        <span class="rc-sep">日</span>
        ${timeFieldHtml('rcEt', et)}
      </div>
      <div class="rc-tip">每月这些日期重复，完成后自动生成下个月（日期超出当月天数时取月末）。</div>`;
  }
};
function collectRepeatConfig() {
  const rule = selVal('fRepeat', 'none');
  if (rule === 'none') return '';
  const g = id => $(id) ? $(id).value : '';
  if (rule === 'daily') return JSON.stringify({ st: g('rcSt'), et: g('rcEt') });
  if (rule === 'weekly') return JSON.stringify({ sw: +selVal('rcSw'), st: g('rcSt'), ew: +selVal('rcEw'), et: g('rcEt') });
  if (rule === 'monthly') return JSON.stringify({ sd: +g('rcSd'), st: g('rcSt'), ed: +g('rcEd'), et: g('rcEt') });
  return '';
}
// 弹窗里的「重复 / 提前提醒」也换成自绘下拉：原生 select 的展开列表由系统绘制，
// 改不了样式，跟设置页的两套外观永远对不上。
$('fRepeatSlot').innerHTML = winSelectHtml('fRepeat', {
  value: 'none',
  options: [
    { value: 'none', label: '不重复' },
    { value: 'daily', label: '每天' },
    { value: 'weekly', label: '每周' },
    { value: 'monthly', label: '每月' }
  ],
  onChange: 'onRepeatRuleChange'
});
$('fBeforeSlot').innerHTML = winSelectHtml('fBefore', {
  value: '0',
  options: [
    { value: '0', label: '准点' },
    { value: '5', label: '提前 5 分钟' },
    { value: '10', label: '提前 10 分钟' },
    { value: '15', label: '提前 15 分钟' },
    { value: '30', label: '提前 30 分钟' },
    { value: '60', label: '提前 60 分钟' }
  ]
});
// 选择变化时用空配置重建（保留默认时分）
window.onRepeatRuleChange = () => window.renderRepeatConfig();
// 起止时间输入框联动：调整一方后另一方自动收敛，保证开始 <= 结束
$('fStartTime').addEventListener('change', syncStartChanged);
$('fEndTime').addEventListener('change', syncEndChanged);

// 只读详情：待办/归档双击事项展示，不提供编辑入口（编辑只走编辑按钮）
function detailRepeatText(t) {
  const rep = REPEAT_LABEL[t.repeat_rule] || '';
  if (!rep) return '';
  const c = parseRepeatCfg(t);
  const wd = v => WEEKDAYS[+v] || '周一';   // 配置里存的是 0~6，展示成「周一…周日」
  if (t.repeat_rule === 'daily') return `${rep} ${c.st||''} → ${c.et||''}`;
  if (t.repeat_rule === 'weekly') return `${rep} ${wd(c.sw)} ${c.st||''} → ${wd(c.ew)} ${c.et||''}`;
  if (t.repeat_rule === 'monthly') {
    // 英文按语言直接拼好：中文「15日」会被词典子串替换成病句 "15Day"
    if (window.I18N && I18N.lang() === 'en')
      return `${rep} day ${c.sd||1} ${c.st||''} → day ${c.ed||1} ${c.et||''}`;
    return `${rep} ${c.sd||1}日 ${c.st||''} → ${c.ed||1}日 ${c.et||''}`;
  }
  return rep;
}
function detailWhen(t) {
  if (t.start_at) return `${formatDue(t.start_at)} → ${formatDue(t.due_at)}`;
  return t.due_at ? formatDue(t.due_at) : '未设置';
}
// 切换/关闭详情时清除文本选区，避免上一个详情的全选高亮带到下一个详情
function clearDetailSelection() {
  try {
    const sel = window.getSelection();
    if (sel && sel.removeAllRanges) sel.removeAllRanges();
  } catch (_) {}
}
async function showTodoDetail(id) {
  const t = await pywebview.api.get(id);
  if (!t) return;
  const repText = detailRepeatText(t);
  $('detailTitle').textContent = '待办详情';
  $('detailBody').innerHTML = `
    <div data-i18n-skip style="font-size:17px;font-weight:600;color:var(--text);margin-bottom:12px">\u200B${esc(t.title)}</div>
    <div><b>状态：</b>${stateHtml(t)}</div>
    <div><b>时间：</b>${esc(detailWhen(t))}</div>
    ${repText ? `<div><b>重复：</b>${esc(repText)}</div>` : ''}
    ${t.remind_before ? `<div><b>提醒：</b>提前 ${t.remind_before} 分钟</div>` : ''}
    ${t.notes ? `<div style="margin-top:10px"><b>备注：</b><br><span data-i18n-skip>\u200B${linkify(t.notes)}</span></div>` : ''}`;
  clearDetailSelection();
  $('detailOverlay').classList.add('show');
}
async function showArchiveDetail(id) {
  const t = await pywebview.api.get(id);
  if (!t) return;
  const repText = detailRepeatText(t);
  $('detailTitle').textContent = '归档详情';
  $('detailBody').innerHTML = `
    <div data-i18n-skip style="font-size:17px;font-weight:600;color:var(--text);margin-bottom:12px">\u200B${esc(t.title)}</div>
    <div><b>状态：</b>已完成归档</div>
    <div><b>完成于：</b>${esc(t.completed_at || '')}</div>
    <div><b>原时间：</b>${esc(detailWhen(t))}</div>
    ${repText ? `<div><b>重复：</b>${esc(repText)}</div>` : ''}
    ${t.remind_before ? `<div><b>提醒：</b>提前 ${t.remind_before} 分钟</div>` : ''}
    ${t.notes ? `<div style="margin-top:10px"><b>备注：</b><br><span data-i18n-skip>\u200B${linkify(t.notes)}</span></div>` : ''}
    ${t.complete_notes ? `<div style="margin-top:10px"><b>完成情况：</b><br><span data-i18n-skip>\u200B${linkify(t.complete_notes)}</span></div>` : ''}`;
  clearDetailSelection();
  $('detailOverlay').classList.add('show');
}
// 详情弹窗只由「关闭」按钮收起：点遮罩/弹窗外区域不会误关，方便对着背景继续看或选中文字
$('detailClose').addEventListener('click', () => { clearDetailSelection(); $('detailOverlay').classList.remove('show'); });
async function openEdit(id) {
  state.editingId = id;
  closeTimePicker();
  $('editErr').textContent = '';
  // 上一轮为旧数据临时补的下拉选项（历史遗留值）不要带到这次来
  ['fBefore', 'fRepeat'].forEach(k => {
    const d = state.winSelects[k];
    if (d) d.options = d.options.filter(o => !o.temp);
  });
  let t = null;
  if (id) t = await pywebview.api.get(id);
  $('editTitle').textContent = id ? '编辑待办' : '新建待办';
  $('fTitle').value = t ? t.title : '';
  $('fNotes').value = t ? (t.notes||'') : '';
  // 新建默认落在「今天」，这样默认视图（今天）里能立刻看到刚建的待办；
  // 时间默认按一个工作日：09:00 开始、17:00 结束。
  // 已经过了 17:00 则默认落到明天，避免刚建完就显示已逾期、并立刻弹到期提醒。
  const now = new Date();
  const base = now.getHours() >= 17
    ? new Date(now.getFullYear(), now.getMonth(), now.getDate() + 1)
    : now;
  const today = ymd(base);
  const dueVal = (t && t.due_at) ? t.due_at : `${today} 17:00:00`;
  const startVal = (t && t.start_at) ? t.start_at
    : (t && t.due_at ? t.due_at : `${today} 09:00:00`);
  setDateButton('start', startVal.slice(0, 10));
  $('fStartTime').value = startVal.slice(11, 16) || '09:00';
  setDateButton('end', dueVal.slice(0, 10));
  $('fEndTime').value = dueVal.slice(11, 16) || '17:00';
  setSelVal('fBefore', t ? t.remind_before : 0);
  setSelVal('fRepeat', (t && t.repeat_rule) || 'none');
  // 重复配置区：编辑时回填原配置，新建时用默认时分
  window.renderRepeatConfig(t ? parseRepeatCfg(t) : {});
  $('editOverlay').classList.add('show');
  setTimeout(()=>$('fTitle').focus(), 50);
}
$('editCancel').addEventListener('click', () => {
  closeTimePicker();
  $('editOverlay').classList.remove('show');
  // 取消编辑时提醒窗可能已经改过数据，回到列表前重新渲染一次避免显示旧内容
  render();
});
// 新建/编辑待办弹窗不再因点击遮罩关闭，避免误点背景丢失已填写内容；
// 时间选择器仍由它自己的 document 点击监听负责关闭。
$('editSave').addEventListener('click', async () => {
  $('editErr').textContent = '';
  const title = $('fTitle').value.trim();
  if (!title) { $('editErr').textContent = '标题不能为空'; return; }
  const validDate = s => /^\d{4}-\d{2}-\d{2}$/.test(s);
  const sd = $('fStartDate').textContent.trim();
  const st = $('fStartTime').value.trim() || '09:00';
  const ed = $('fEndDate').textContent.trim();
  const et = $('fEndTime').value.trim() || '09:00';
  let start_at = null, due_at = null;
  if (sd) {
    if (!validDate(sd)) { $('editErr').textContent = '开始日期格式应为 年-月-日'; return; }
    start_at = `${sd} ${st}:00`;
  }
  if (!ed || !validDate(ed)) { $('editErr').textContent = '请选择结束日期'; return; }
  due_at = `${ed} ${et}:00`;
  if (start_at && new Date(due_at.replace(/-/g, '/')) < new Date(start_at.replace(/-/g, '/'))) {
    $('editErr').textContent = '结束时间不能早于开始时间'; return;
  }
  const data = {
    id: state.editingId, title, notes: $('fNotes').value.trim(),
    start_at, due_at, remind_before: +selVal('fBefore', 0),
    repeat_rule: selVal('fRepeat', 'none'),
    repeat_config: collectRepeatConfig(),
  };
  const r = await pywebview.api.save(data);
  // 成功返回 {start_at, due_at}（真实落库时间），失败返回错误字符串
  if (typeof r === 'string') { $('editErr').textContent = r; return; }
  closeTimePicker();
  $('editOverlay').classList.remove('show');
  // 清空搜索词，否则新建/编辑后的待办会被残留的搜索条件过滤掉，看起来像“没保存”
  clearTimeout(searchTimer);
  state.search = '';
  $('search').value = '';
  // 17 点后新建默认排到明天，若当前还在「今天」视图会被过滤掉、看着像没反应：
  // 自动切到能看见这条待办的视图（今天 → 本周 → 全部）。
  let switched = false;
  if (state.page === 'todos') {
    // 用后端真实落库的时间判断：重复待办的首条时间由配置推算（如「每周五」
    // 落在本周五），隐藏时间行里的默认「今天」会被覆盖，不能拿它判断可见性
    const sample = {
      start_at: (r && r.start_at) || start_at,
      due_at: (r && r.due_at) || due_at,
      status: 0,
    };
    const fits = sc => inScope(sample, scopeRange(sc));
    if (!fits(state.scope)) {
      const target = ['today', 'week', 'all'].find(fits) || 'all';
      if (target !== state.scope) { window.setScope(target); switched = true; }
    }
  }
  toast('已保存', window.I18N ? I18N.protect(title) : title, true);
  if (!switched) render();
});

// ---------- 提醒弹窗 ----------
// 「关掉但没处理」统一按 1 小时后再提醒（右上角 ×、Esc、10 秒自动消失都走这里）
const CLOSE_DEFER_MINUTES = 60;
window.closeRemindOverlay = async () => {
  clearTimeout(state.remindHideTimer);
  const rid = state.remindData && state.remindData.rid;
  $('remindOverlay').classList.remove('show');
  state.remindData = null; // 先清状态，避免连点重复推迟
  if (rid) { try { await pywebview.api.snooze(rid, CLOSE_DEFER_MINUTES); } catch (e) {} }
  render();
};
// 提醒弹窗不再提供「推迟几分钟」：关掉就等于 1 小时后再提醒
window.showReminder = (payload) => {
  state.remindData = payload;
  const when = payload.start_at ? `${formatDue(payload.start_at)} → ${formatDue(payload.due_at)}` : formatDue(payload.due_at);
  const kindTip = payload.rkind === 'start' ? '开始时间到了' : (payload.rkind === 'due' ? '结束时间到了' : '待办提醒');
  const inProgress = !!payload.in_progress;
  $('remindBody').innerHTML = `
    <div data-i18n-skip style="font-size:19px;font-weight:600;margin-bottom:8px">\u200B${esc(payload.title)}</div>
    <div style="font-size:12.5px;color:var(--text2)">${kindTip} · 时间：${esc(when)}</div>
    ${inProgress ? `<div style="font-size:12px;color:#1D9E75;margin-top:6px;font-weight:600">● 进行中</div>` : ''}
    ${payload.snooze_count ? `<div style="font-size:12px;color:var(--text3);margin-top:4px">已推迟 ${payload.snooze_count} 次</div>` : ''}
    ${payload.notes ? `<div style="font-size:12.5px;color:var(--text2);margin-top:8px" data-i18n-skip>\u200B${linkify(payload.notes)}</div>` : ''}`;
  // 进行中的提醒：只能「已完成」，不再显示「进行中」
  $('remindProgress').style.display = inProgress ? 'none' : '';
  $('remindOverlay').classList.add('show');
  // 按设置决定停留：flash=置顶10秒后自动消失；sticky=一直置顶直到手动处理
  clearTimeout(state.remindHideTimer);
  pywebview.api.get_setting('remind_stay').then(stay => {
    if (stay === 'flash') {
      // 10 秒内没点任何按钮：同「关闭」，1 小时后再提醒，不能直接消耗掉这条提醒
      state.remindHideTimer = setTimeout(() => { closeRemindOverlay(); }, 10000);
    }
  }).catch(() => {});
};
$('remindClose').addEventListener('click', () => {
  closeRemindOverlay();
});
$('remindProgress').addEventListener('click', async () => {
  if (!state.remindData) return;
  const rid = state.remindData.rid;
  const tid = state.remindData.id;
  clearTimeout(state.remindHideTimer);
  $('remindOverlay').classList.remove('show');
  state.remindData = null; // 先清状态，避免连点重复操作
  // 后端会把这条待办剩下的提醒（开始 / 结束 / 催办）全部作废，并丢掉队列里同一条的其它提醒；
  // 这里不能再 mark_triggered，否则提前弹出的到期提醒会被一并取消的逻辑就反了。
  await pywebview.api.set_in_progress(tid, true, rid);
  render();
});
$('remindDone').addEventListener('click', async () => {
  if (!state.remindData) return;
  const rid = state.remindData.rid;
  const tid = state.remindData.id;
  clearTimeout(state.remindHideTimer);
  $('remindOverlay').classList.remove('show');
  state.remindData = null;
  // 同样走完成弹窗，可填写完成情况；确认后额外标记提醒已触发
  openComplete(tid, async () => { await pywebview.api.mark_triggered(rid); });
});

// ---------- Win11 风格下拉 ----------
// 触发器和浮层都在 DOM 里自行绘制，浮层挂到 body 并使用 fixed 定位，
// 这样不会被设置页滚动容器裁切；值仍由 state.winSelects 统一管理。
// 触发框上要显示的文字：历史遗留值不在预设选项里时补一个临时选项，
// 否则 find 不到就会渲染成空白（备份保留天数允许 7~180 任意值，很容易踩到）
function wsEnsureOption(id, def) {
  let cur = def.options.find(o => String(o.value) === String(def.value));
  if (cur || def.value === '' || def.value == null) return cur;
  const label = def.fallbackLabel
    ? def.fallbackLabel(def.value)
    : (id === 'fBefore' ? `提前 ${def.value} 分钟` : String(def.value));
  cur = { value: String(def.value), label, temp: true };
  def.options.push(cur);
  return cur;
}

// 按全部选项中最长的一条固定触发框宽度，避免切换选项时按钮忽宽忽窄
function fitWinSelectWidth(id) {
  const def = state.winSelects[id];
  const btn = document.querySelector(`.win-sel-btn[data-ws="${id}"]`);
  if (!def || !btn || !def.options.length) return;
  // 新建/编辑弹窗里的两列下拉直接撑满列宽：按最长选项定宽会把中文「不重复」
  // 压成「不…」，也会让下拉框和同列的日期/时间框左右不齐
  if (btn.closest('.dialog-edit')) { btn.style.width = ''; return; }
  const label = btn.querySelector('.win-sel-label');
  const arrow = btn.querySelector('.win-sel-arrow');
  const cs = getComputedStyle(btn);
  const lcs = label ? getComputedStyle(label) : cs;
  const probe = document.createElement('span');
  probe.style.cssText = 'position:fixed;left:-9999px;top:0;visibility:hidden;white-space:nowrap;';
  probe.style.font = lcs.font || '';
  probe.style.fontSize = lcs.fontSize;
  probe.style.fontFamily = lcs.fontFamily;
  probe.style.fontWeight = lcs.fontWeight;
  probe.style.letterSpacing = lcs.letterSpacing;
  document.body.appendChild(probe);
  let maxText = 0;
  for (const o of def.options) {
    const raw = String(o.label == null ? '' : o.label);
    // 选项存的是中文原文，英文界面由 i18n 就地翻译，测量要用当前语言的实际文案
    probe.textContent = window.I18N ? I18N.t(raw) : raw;
    maxText = Math.max(maxText, probe.getBoundingClientRect().width);
  }
  probe.remove();
  const extra = parseFloat(cs.paddingLeft) + parseFloat(cs.paddingRight)
    + parseFloat(cs.borderLeftWidth) + parseFloat(cs.borderRightWidth)
    + (parseFloat(cs.columnGap) || 0)
    + (arrow ? arrow.getBoundingClientRect().width : 12);
  btn.style.width = Math.ceil(maxText + extra + 2) + 'px';
}

function winSelectHtml(id, def) {
  state.winSelects[id] = def;
  const cur = wsEnsureOption(id, def);
  // 等本次 innerHTML 插入完成后再测量，确保拿到真实计算样式
  requestAnimationFrame(() => fitWinSelectWidth(id));
  return `<div class="win-select ${def.cls || ''}" data-ws-wrap="${esc(id)}">
    <button type="button" class="win-sel-btn" data-ws="${esc(id)}"
            aria-haspopup="listbox" aria-expanded="false"
            onclick="toggleWinSelect(event, '${esc(id)}')">
      <span class="win-sel-label">${esc(cur ? cur.label : '')}</span>
      <svg class="win-sel-arrow" viewBox="0 0 12 12" aria-hidden="true"><path d="M2.5 4.5 6 8l3.5-3.5"/></svg>
    </button>
  </div>`;
}

// 读写自绘下拉的值：state.winSelects 是唯一数据源，触发框文字跟着一起更新
function selVal(id, dflt) {
  const def = state.winSelects[id];
  return def ? def.value : (dflt === undefined ? '' : dflt);
}
function setSelVal(id, value) {
  const def = state.winSelects[id];
  if (!def) return;
  def.value = String(value);
  const cur = wsEnsureOption(id, def);
  const btn = document.querySelector(`.win-sel-btn[data-ws="${id}"]`);
  const label = btn && btn.querySelector('.win-sel-label');
  if (label && cur) label.textContent = cur.label;
}

function closeWinSelect() {
  document.body.classList.remove('menu-open');
  if (!state.openWinSelect) return; // 全局 click/scroll/resize 高频触发时避免无意义 DOM 写入
  const menu = $('winSelMenu');
  if (menu) { menu.hidden = true; menu.innerHTML = ''; }
  if (state.openWinSelect) {
    const btn = document.querySelector(`.win-sel-btn[data-ws="${state.openWinSelect}"]`);
    if (btn) { btn.classList.remove('open'); btn.setAttribute('aria-expanded', 'false'); }
  }
  state.openWinSelect = null;
}

window.toggleWinSelect = (ev, id) => {
  ev.stopPropagation();
  if (state.openWinSelect === id) { closeWinSelect(); return; }
  closeWinSelect();
  const def = state.winSelects[id];
  const btn = ev.currentTarget;
  const menu = $('winSelMenu');
  if (!def || !btn || !menu) return;

  menu.innerHTML = def.options.map(o => `
    <div class="win-sel-option ${o.value === def.value ? 'selected' : ''}"
         data-value="${esc(o.value)}" data-label="${esc(o.label)}"
         role="option" tabindex="0"
         aria-selected="${o.value === def.value ? 'true' : 'false'}">${esc(o.label)}</div>`).join('');

  const r = btn.getBoundingClientRect();
  menu.hidden = false;
  document.body.classList.add('menu-open'); // 菜单展开时隐藏图标按钮的悬停提示，避免两层浮层重叠
  menu.style.width = '';
  const width = Math.max(menu.offsetWidth, r.width);
  menu.style.width = width + 'px';
  const height = menu.offsetHeight;
  const gap = 4;
  let left = r.left;
  let top = r.bottom + gap;
  if (top + height > window.innerHeight - 8) top = Math.max(8, r.top - height - gap);
  if (left + width > window.innerWidth - 8) left = window.innerWidth - width - 8;
  left = Math.max(8, left);
  menu.style.left = left + 'px';
  menu.style.top = top + 'px';

  btn.classList.add('open');
  btn.setAttribute('aria-expanded', 'true');
  state.openWinSelect = id;

  menu.querySelectorAll('.win-sel-option').forEach(opt => {
    const pick = () => {
      const value = opt.dataset.value;
      if (!def.transient) def.value = value;
      if (!def.keepLabel) {
        const labelNode = btn.querySelector('.win-sel-label');
        if (labelNode) labelNode.textContent = opt.dataset.label;
      }
      closeWinSelect();
      if (def.onChange) window[def.onChange](value);
    };
    opt.addEventListener('click', ev2 => { ev2.stopPropagation(); pick(); });
    opt.addEventListener('keydown', ev2 => {
      if (ev2.key === 'Enter' || ev2.key === ' ') { ev2.preventDefault(); pick(); }
    });
  });

  (menu.querySelector('.win-sel-option.selected') || menu.querySelector('.win-sel-option'))?.focus();
};

document.addEventListener('click', ev => {
  if (!ev.target.closest('.win-select, .win-sel-menu')) closeWinSelect();
});
document.addEventListener('keydown', ev => {
  if (ev.key === 'Escape' && state.openWinSelect) {
    const id = state.openWinSelect;
    closeWinSelect();
    document.querySelector(`.win-sel-btn[data-ws="${id}"]`)?.focus();
    return;
  }
  if (state.openWinSelect && (ev.key === 'ArrowDown' || ev.key === 'ArrowUp')) {
    const opts = Array.from($('winSelMenu').querySelectorAll('.win-sel-option'));
    if (!opts.length) return;
    const i = opts.indexOf(document.activeElement);
    const next = ev.key === 'ArrowDown'
      ? (i < 0 ? 0 : Math.min(opts.length - 1, i + 1))
      : (i < 0 ? opts.length - 1 : Math.max(0, i - 1));
    ev.preventDefault();
    opts[next].focus();
  }
});
document.addEventListener('scroll', closeWinSelect, true);
window.addEventListener('resize', closeWinSelect);

// ---------- 设置页 ----------
// 备份保留时长的人类可读写法：整月按 30 天折算（90 天 = 3 个月），非整月就写天数
function backupKeepLabel(days) {
  const n = +days || 30;
  if (n % 30 === 0 && n >= 30) return (n / 30) + ' 个月';
  return n + ' 天';
}
async function renderSettings(keepScroll) {
  // 局部操作（改备份保留、切自动备份）会重渲染整页，这里保住滚动位置，
  // 否则用户滚到下面改一项，页面会瞬间弹回顶部
  const scroller = $('content');
  const keepTop = keepScroll ? scroller.scrollTop : 0;
  closeWinSelect();
  // 这些读取互不依赖，并行发起，减少 JS ↔ Python 桥接的串行等待
  const [auto, path, closeActionRaw, remindStayRaw, backupInfo,
         dndOnRaw, dndStartRaw, dndEndRaw, themeRaw, backdropRaw, appVersionRaw,
         updateInfoRaw] = await Promise.all([
    pywebview.api.get_autostart(),
    pywebview.api.db_path(),
    pywebview.api.get_setting('close_action'),
    pywebview.api.get_setting('remind_stay'),
    pywebview.api.get_backup_info(),
    pywebview.api.get_setting('dnd_enabled'),
    pywebview.api.get_setting('dnd_start'),
    pywebview.api.get_setting('dnd_end'),
    pywebview.api.get_setting('theme'),
    pywebview.api.get_setting('backdrop'),
    pywebview.api.app_version(),
    pywebview.api.update_info()
  ]);
  const closeAction = closeActionRaw || 'tray';
  const remindStay = remindStayRaw || 'sticky';
  const dndOn = !!dndOnRaw, dndStart = dndStartRaw || '22:00', dndEnd = dndEndRaw || '08:00';
  const themeValue = themeRaw || 'system';
  const backdropValue = backdropRaw === 'acrylic' ? 'acrylic' : 'solid';
  // 版本号来自后端的 version.py（与 exe 文件属性同源），取不到就只显示名字
  const appVersion = String(appVersionRaw || '').trim();
  const hasBackup = !!(updateInfoRaw && updateInfoRaw.has_backup);
  const bkKeep = backupInfo.keep || 30;
  // 后端已经返回了备份时间/份数，之前只在界面上显示了开关和目录，这里补上
  const bkMeta = backupInfo.enabled ? [
    backupInfo.last ? '上次备份 ' + backupInfo.last : '还没有备份记录',
    backupInfo.count
      ? `已有 ${backupInfo.count} 份` + (backupInfo.oldest ? `（最早 ${backupInfo.oldest}）` : '')
      : '',
    backupInfo.next ? '下次约 ' + backupInfo.next : ''
  ].filter(Boolean).join(' · ') : '';
  const bkKeepDesc = '超过保留时长的备份，会在每天检查时清理';
  const bkDirDesc = backupInfo.dir
    ? `<span class="bk-path">${esc(backupInfo.dir)}</span>`
    : '自动备份文件保存的位置';
  scroller.innerHTML = `<div class="settings">
    <div class="section">
      <h3>外观</h3>
      <div class="set-row">
        <div class="info"><div class="t">主题</div><div class="d">跟随系统时，随 Windows 的深浅色设置自动切换</div></div>
        ${winSelectHtml('themeSel', {
          value: themeValue,
          options: [
            { value: 'system', label: '跟随系统' },
            { value: 'light', label: '浅色' },
            { value: 'dark', label: '深色' }
          ],
          onChange: 'setTheme'
        })}
      </div>
      <div class="set-row">
        <div class="info"><div class="t">背景</div><div class="d">素面：干净利落的纯色底面；雾面：柔和细腻的磨砂质感</div></div>
        ${winSelectHtml('backdropSel', {
          value: backdropValue,
          options: [
            { value: 'solid', label: '素面' },
            { value: 'acrylic', label: '雾面' }
          ],
          onChange: 'setBackdrop'
        })}
      </div>
    </div>
    <div class="section">
      <h3>常规</h3>
      <div class="set-row">
        <div class="info"><div class="t">开机自动启动</div><div class="d">登录 Windows 后自动在托盘静默启动</div></div>
        <button type="button" class="toggle ${auto?'on':''}" role="switch" aria-checked="${auto?'true':'false'}" aria-label="开机自动启动" onclick="toggleAutostart(this)"></button>
      </div>
      <div class="set-row">
        <div class="info"><div class="t">语言</div><div class="d">界面语言，切换后自动重新加载</div></div>
        ${winSelectHtml('languageSel', {
          value: window.I18N ? I18N.lang() : 'zh',
          options: [
            { value: 'zh', label: '中文' },
            { value: 'en', label: 'English' }
          ],
          onChange: 'setLanguage'
        })}
      </div>
      <div class="set-row">
        <div class="info"><div class="t">关闭窗口时</div><div class="d">点击标题栏的 × 时执行的动作</div></div>
        ${winSelectHtml('closeAction', {
          value: closeAction,
          options: [
            { value: 'tray', label: '隐藏到托盘' },
            { value: 'quit', label: '退出程序' }
          ],
          onChange: 'setCloseAction'
        })}
      </div>
    </div>
    <div class="section">
      <h3>提醒</h3>
      <div class="set-row">
        <div class="info"><div class="t">提醒停留</div><div class="d">提醒窗怎么消失；没处理的会在 1 小时后再提醒一次</div></div>
        ${winSelectHtml('remindStay', {
          value: remindStay,
          options: [
            { value: 'flash', label: '10 秒后自动消失' },
            { value: 'sticky', label: '一直显示，手动关闭' }
          ],
          onChange: 'setRemindStay'
        })}
      </div>
      <div class="set-row wrap">
        <div class="info"><div class="t">免打扰时段</div><div class="d">时段内到点的待办不弹窗，时段结束后一起提醒，可跨零点</div></div>
        <button type="button" class="toggle ${dndOn?'on':''}" role="switch" aria-checked="${dndOn?'true':'false'}" aria-label="免打扰时段" onclick="toggleDnd(this)"></button>
        <div id="dndTimes" class="dnd-times" style="display:${dndOn?'flex':'none'}">
          <span class="dnd-tip">从</span>
          ${timeFieldHtml('dndStart', dndStart)}
          <span class="dnd-tip">到</span>
          ${timeFieldHtml('dndEnd', dndEnd)}
          <span class="dnd-tip">改完自动保存</span>
        </div>
      </div>
    </div>
    <div class="section">
      <h3>数据管理</h3>
      <div class="set-row">
        <div class="info">
          <div class="t">自动备份</div><div class="d">每小时自动备份一次</div>
          ${bkMeta ? `<div class="backup-meta">${esc(bkMeta)}</div>` : ''}
        </div>
        <button type="button" class="toggle ${backupInfo.enabled?'on':''}" role="switch" aria-checked="${backupInfo.enabled?'true':'false'}" aria-label="自动备份" onclick="toggleAutoBackup(this)"></button>
      </div>
      <div class="set-row" id="backupDirRow" style="${backupInfo.enabled?'':'display:none'}">
        <div class="info"><div class="t">备份目录</div><div class="d">${bkDirDesc}</div></div>
        <div class="row-actions">
          <button class="btn small data-act" onclick="chooseBackupDir()">更改</button>
        </div>
      </div>
      <div class="set-row" id="backupKeepRow" style="${backupInfo.enabled?'':'display:none'}">
        <div class="info"><div class="t">备份保留</div><div class="d">${bkKeepDesc}</div></div>
        ${winSelectHtml('backupKeep', {
          cls: 'ws-compact data-act',
          value: String(bkKeep),
          fallbackLabel: v => v + ' 天',
          options: [
            { value: '7', label: '7 天' },
            { value: '15', label: '15 天' },
            { value: '30', label: '1 个月' },
            { value: '90', label: '3 个月' },
            { value: '180', label: '6 个月' }
          ],
          onChange: 'setBackupKeep'
        })}
      </div>
      <div class="set-row">
        <div class="info"><div class="t">备份数据</div><div class="d">把全部待办和归档导出成一个 .db 文件</div></div>
        <button class="btn data-act" onclick="backupData()">立即备份</button>
      </div>
      <div class="set-sep"></div>
      <div class="set-row">
        <div class="info"><div class="t">恢复数据</div><div class="d">从 .db 备份恢复，覆盖当前全部数据；覆盖前会先备份现在这份</div></div>
        <button class="btn danger data-act" onclick="restoreData()">覆盖恢复</button>
      </div>
      <div id="dataStatus" class="data-status"></div>
    </div>
    <div class="section">
      <h3>关于</h3>
      <div class="about-head">
        <div class="about-title">RemindMe${appVersion ? `<span class="ver-chip">v${esc(appVersion)}</span>` : ''}</div>
      </div>
      <div class="set-sep"></div>
      <div class="set-row">
        <div class="info"><div class="t">自动检查更新</div><div class="d">启动时和每隔几小时自动检查新版本，发现后会提醒你，不会自动安装</div></div>
        <button type="button" class="toggle ${updateInfoRaw && updateInfoRaw.auto_check === false ? '' : 'on'}" id="autoUpdateToggle" role="switch" aria-checked="${updateInfoRaw && updateInfoRaw.auto_check === false ? 'false' : 'true'}" aria-label="自动检查更新" onclick="toggleAutoUpdateCheck(this)"></button>
      </div>
      <div class="set-row top">
        <div class="info">
          <div class="t">检查 GitHub 上的新版本</div>
          <div class="d" id="updateDesc">更新只替换程序，待办数据保持不变</div>
          <div id="updateNotesWrap" class="update-notes-wrap" style="display:none">
            <div class="update-notes-title">更新内容</div>
            <div id="updateNotes" class="update-notes" data-i18n-skip></div>
          </div>
          <div id="updateExtra" class="update-extra" style="display:none">
            <button type="button" class="link-btn" id="dismissUpdateBtn" onclick="dismissUpdate()">忽略此版本</button>
            <button type="button" class="link-btn" id="restoreUpdateBtn" onclick="restoreUpdateNotice()">恢复提醒</button>
          </div>
        </div>
        <div class="row-actions">
          <button class="btn" id="checkUpdateBtn" onclick="checkUpdate()">检查更新</button>
          <button class="btn primary" id="installUpdateBtn" style="display:none" onclick="installUpdate()">下载并重启</button>
          <button class="btn" id="rollbackBtn" style="display:${hasBackup?'':'none'}" onclick="rollbackUpdate()">回退版本</button>
        </div>
      </div>
      <div class="set-sep"></div>
      <div class="about-head">
        <div class="about-sub">数据只存在本机，不联网上传</div>
        <div class="path">数据文件：${esc(path)}</div>
      </div>
    </div>
  </div>`;
  if (keepTop) scroller.scrollTop = keepTop;
  paintUpdatePanel(updateInfoRaw);
  // 英文界面下设置页是整块 innerHTML 重建的，立刻同步翻译一次，避免出现一帧中文
  if (window.I18N && I18N.lang() === 'en') window.I18N.apply();
}

// ---------- 手动更新 / 自动版本检测 ----------
// GitHub Releases 上找新版 → 用户确认 → 下载校验 → 独立更新器替换并重启；
// 替换失败由更新器自动把旧版备份换回去，结果在下一次启动时提示。
// 更新面板绘制：参考 Tools3000 的「关于 → 更新」状态机
// （检查中 / 已是最新 / 发现新版本 / 已忽略该版本 / 检查失败），按钮随状态切换。
function paintUpdatePanel(info) {
  _paintUpdatePanel(info);
  // 面板文案是 JS 动态写入的中文，英文界面下写完立刻就地翻译
  if (window.I18N && I18N.lang() === 'en') window.I18N.apply();
}

function _paintUpdatePanel(info) {
  if (!info) return;
  updateInfoCache = info;
  const desc = $('updateDesc');
  if (!desc) return; // 当前不在设置页
  const st = (info && info.state) || { status: 'idle' };
  const res = (st.result && st.result.ok) ? st.result : null;
  const btnCheck = $('checkUpdateBtn'), btnInstall = $('installUpdateBtn'), btnRollback = $('rollbackBtn');
  const btnDismiss = $('dismissUpdateBtn'), btnRestore = $('restoreUpdateBtn');
  const notesWrap = $('updateNotesWrap'), extra = $('updateExtra');
  const autoToggle = $('autoUpdateToggle');
  const show = (el, on) => { if (el) el.style.display = on ? '' : 'none'; };

  if (autoToggle) {
    const on = info.auto_check !== false;
    autoToggle.classList.toggle('on', on);
    autoToggle.setAttribute('aria-checked', on ? 'true' : 'false');
  }
  if (btnRollback) btnRollback.style.display = info.has_backup ? '' : 'none';
  // 下载流程自己更新状态文案，期间不要覆盖面板
  if (updateDownloading) return;
  // 检查结果不再常驻在「关于」板块里，统一用 toast 轻提示；这里只维护按钮状态
  desc.textContent = '更新只替换程序，待办数据保持不变';
  show(btnInstall, false);
  show(notesWrap, false);
  show(extra, false);
  show(btnDismiss, false);
  show(btnRestore, false);

  const dismissed = String(info.dismissed || '');
  const checking = updateBusy || st.status === 'checking';
  if (checking) {
    if (btnCheck) { btnCheck.disabled = true; btnCheck.textContent = '检查中…'; }
    return;
  }
  if (btnCheck) { btnCheck.disabled = false; btnCheck.textContent = '检查更新'; }

  if (st.status === 'error') return;
  if (res && res.available) {
    const skipped = dismissed === String(res.latest || '');
    show(btnInstall, true);
    if (btnInstall) btnInstall.disabled = false;
    // 隐藏设置页「关于」板块中的「更新内容」发布说明，检查更新、下载重启等更新功能照常保留
    show(notesWrap, false);
    show(extra, true);
    show(btnDismiss, !skipped);
    show(btnRestore, skipped);
  }
}

window.toggleAutoUpdateCheck = async (el) => {
  const on = !el.classList.contains('on');
  let v = on;
  try { v = await pywebview.api.set_auto_check_update(on); } catch (e) {}
  el.classList.toggle('on', !!v);
  el.setAttribute('aria-checked', v ? 'true' : 'false');
  settingsSaved();
  if (v && state.page === 'settings') {
    // 后端会立刻后台补查一次，并在结果出来时调用 onUpdateChecked 刷新面板
    const info = updateInfoCache;
    if (info) { info.state = { status: 'checking', result: null, error: '', at: Date.now() / 1000 }; updateBusy = false; paintUpdatePanel(info); }
  }
};

window.checkUpdate = async () => {
  if (updateBusy) return;
  updateBusy = true;
  try {
    let info = updateInfoCache;
    if (!info) { try { info = await pywebview.api.update_info(); } catch (e) {} }
    if (info) paintUpdatePanel(info);
    let r;
    try { r = await pywebview.api.check_update(); }
    catch (e) { r = { ok: false, error: String(e) }; }
    updateBusy = false;
    try { const fresh = await pywebview.api.update_info(); if (fresh) info = fresh; } catch (e) {}
    updateInfoCache = info;
    if (r && r.ok && r.available) lastUpdateToastVersion = String(r.latest || '');
    if (state.page === 'settings') paintUpdatePanel(info);
    if (!r || !r.ok) toast('检查更新失败', (r && r.error) || '', true);
    else if (r.available) toast('发现新版本 v' + r.latest, '打开设置页即可下载更新', true);
    else toast('已是最新版本', '', true);
  } finally {
    updateBusy = false;
  }
};

// 后台自动检查完成后由后端调用：刷新设置页状态，窗口可见且发现新版本时弹一条轻提示
window.onUpdateChecked = async (announce) => {
  if (!window.pywebview || !pywebview.api) return;
  let info;
  try { info = await pywebview.api.update_info(); } catch (e) { return; }
  updateInfoCache = info;
  if (state.page === 'settings') paintUpdatePanel(info);
  const res = info.state && info.state.result;
  if (res && res.ok && res.available && String(info.dismissed || '') !== String(res.latest || '')) {
    if (lastUpdateToastVersion !== String(res.latest)) {
      lastUpdateToastVersion = String(res.latest);
      toast('发现新版本 ' + 'v' + res.latest, '打开设置页即可下载更新', !!announce);
    }
  }
};

window.installUpdate = async () => {
  let info = updateInfoCache;
  let res = info && info.state && info.state.result;
  if (!res || !res.available) {
    await window.checkUpdate();
    info = updateInfoCache;
    res = info && info.state && info.state.result;
  }
  if (!res || !res.available) return;
  askConfirm('下载并重启', '下载后会自动替换程序并重启；如果新版本无法启动会自动回退。继续吗？', async () => {
    const btnCheck = $('checkUpdateBtn'), btnInstall = $('installUpdateBtn');
    updateDownloading = true;
    if (btnCheck) btnCheck.disabled = true;
    if (btnInstall) { btnInstall.disabled = true; btnInstall.textContent = '下载中 0%'; }
    const timer = setInterval(async () => {
      try {
        const p = await pywebview.api.update_progress();
        if (btnInstall && p && p.percent >= 0) btnInstall.textContent = '下载中 ' + p.percent + '%';
      } catch (e) {}
    }, 400);
    let r;
    try { r = await pywebview.api.install_update(); }
    catch (e) { r = { ok: false, error: String(e) }; }
    clearInterval(timer);
    updateDownloading = false;
    if (!r.ok) {
      if (btnCheck) btnCheck.disabled = false;
      if (btnInstall) { btnInstall.disabled = false; btnInstall.textContent = '下载并重启'; }
      toast('下载失败', r.error || '', true);
      return;
    }
    toast('更新准备就绪，即将重启…', '', true);
    if (btnCheck) btnCheck.disabled = true;
    if (btnInstall) btnInstall.disabled = true;
    // 等界面把状态画出来再退出；更新器会在进程退出后接管文件替换
    setTimeout(() => { pywebview.api.quit_for_update().catch(() => {}); }, 1200);
  }, { okText: '下载并重启', danger: false });
};

window.dismissUpdate = async () => {
  const res = updateInfoCache && updateInfoCache.state && updateInfoCache.state.result;
  const ver = res && res.latest;
  if (!ver) return;
  try { await pywebview.api.dismiss_update(ver); } catch (e) {}
  try {
    const info = await pywebview.api.update_info();
    if (info) { updateInfoCache = info; if (state.page === 'settings') paintUpdatePanel(info); }
  } catch (e) {}
  toast('已忽略该版本的更新提醒', '', true);
};

window.restoreUpdateNotice = async () => {
  try { await pywebview.api.restore_update_notice(); } catch (e) {}
  toast('已恢复更新提醒，正在重新检查最新版本', '', true);
  await window.checkUpdate();
};

window.consumeWhatsNew = async () => {
  let r;
  try { r = await pywebview.api.consume_whats_new(); } catch (e) { return; }
  if (!r || !r.ok) return;
  const title = '已更新到 v' + r.version;
  const body = String(r.notes || '').trim() || '新版本已安装。';
  askConfirm(title, body, async () => {}, { okText: '知道了', danger: false, hideCancel: true, skipBody: true });
};

window.rollbackUpdate = () => {
  askConfirm('回退版本', '会恢复到上一个版本并重启，确定吗？', async () => {
    let r;
    try { r = await pywebview.api.rollback_update(); }
    catch (e) { r = { ok: false, error: String(e) }; }
    if (!r.ok) { toast('回退失败', r.error || '', true); return; }
    toast(r.msg || '已回退版本', '', true);
    setTimeout(() => { pywebview.api.quit_for_update().catch(() => {}); }, 1200);
  }, { okText: '回退版本' });
};
async function consumeUpdateResult() {
  // 新进程启动时更新器还在校验/重启（running）；必须等终态出来再提示并删除状态文件，
  // 否则只能看到 running，真正的成功/失败会拖到下一次启动才弹。
  let announced = false;
  const startedAt = Date.now();
  while (Date.now() - startedAt < 35000) {
    let r;
    try { r = await pywebview.api.consume_update_status(); }
    catch (e) { return; }
    if (!r || !r.state) return;
    if (r.state === 'success') {
      toast(r.kind === 'rollback' ? '回退成功' : '更新成功', '', true);
      return;
    }
    if (r.state === 'failed') {
      toast(r.kind === 'rollback' ? '回退失败' : '更新失败',
            r.kind === 'rollback' ? (r.message || '') : '已自动回退到旧版本', true);
      return;
    }
    if (r.state === 'pending' || r.state === 'running') {
      if (!announced) {
        announced = true;
        toast('更新已开始', '后台仍在处理中', true);
      }
      await new Promise(resolve => setTimeout(resolve, 1000));
      continue;
    }
    return;
  }
}
window.backupData = async () => {
  const r = await pywebview.api.backup();
  $('dataStatus').textContent = r.msg || '';
  $('dataStatus').className = 'data-status ' + (r.ok ? 'ok' : 'err');
};
window.restoreData = () => {
  askConfirm('恢复数据', '会覆盖当前全部待办和归档，覆盖前先备份现在这份。确定恢复吗？', async () => {
    const r = await pywebview.api.restore_data();
    if (r.ok) {
      // 恢复后清掉前端残留的旧提醒浮窗状态，避免旧提醒还挂在界面上
      clearTimeout(state.remindHideTimer);
      state.remindData = null;
      const ro = $('remindOverlay');
      if (ro) ro.classList.remove('show');
      // 恢复后重新触发迁移并刷新界面
      state.at.loaded = false;
      state.at.selected = {};
      render();
    }
    if (state.page === 'settings') {
      $('dataStatus').textContent = r.msg || '';
      $('dataStatus').className = 'data-status ' + (r.ok ? 'ok' : 'err');
    }
  }, { okText: '覆盖恢复' });
};
window.toggleAutostart = async (el) => {
  const on = await pywebview.api.toggle_autostart();
  el.classList.toggle('on', on);
  el.setAttribute('aria-checked', on ? 'true' : 'false');
  settingsSaved();
};
window.setCloseAction = async (value) => {
  await pywebview.api.set_setting('close_action', value);
  settingsSaved();
};
window.setRemindStay = async (value) => {
  await pywebview.api.set_setting('remind_stay', value);
  settingsSaved();
};
// 免打扰时段：开关切换时把当前两个时间一起存；时间选择器改完自动保存
window.toggleDnd = async (el) => {
  const on = !el.classList.contains('on');
  await pywebview.api.set_dnd(on, $('dndStart').value, $('dndEnd').value);
  el.classList.toggle('on', on);
  el.setAttribute('aria-checked', on ? 'true' : 'false');
  $('dndTimes').style.display = on ? 'flex' : 'none';
  settingsSaved();
};
window.saveDndTimes = async () => {
  const box = $('dndTimes');
  if (!box || box.style.display === 'none') return;
  await pywebview.api.set_dnd(true, $('dndStart').value, $('dndEnd').value);
  settingsSaved();
};
$('content').addEventListener('change', e => {
  if (e.target.id === 'dndStart' || e.target.id === 'dndEnd') window.saveDndTimes();
});
window.toggleAutoBackup = async (el) => {
  const info = await pywebview.api.get_backup_info();
  const want = !info.enabled;
  if (want && (!info.dir || !info.dir_exists)) {
    // 首次开启或原目录已被删除：先选一个新目录，取消则不开启
    const dir = await pywebview.api.choose_backup_dir();
    if (!dir) return; // 取消则不开启
    await pywebview.api.set_backup_dir(dir);
  }
  const on = await pywebview.api.set_auto_backup(want);
  el.classList.toggle('on', on);
  el.setAttribute('aria-checked', on ? 'true' : 'false');
  const row = $('backupDirRow');
  if (row) row.style.display = on ? '' : 'none';
  const irow = $('backupKeepRow');
  if (irow) irow.style.display = on ? '' : 'none';
  await renderSettings(true);
  settingsSaved();
};
window.setBackupKeep = async (value) => {
  await pywebview.api.set_backup_keep(value);
  await renderSettings(true);
  settingsSaved();
};
window.chooseBackupDir = async () => {
  const dir = await pywebview.api.choose_backup_dir();
  if (!dir) return;
  await pywebview.api.set_backup_dir(dir);
  await renderSettings(true);
  settingsSaved();
};
window.openBackupDir = async () => {
  // 入口已从设置页移除（备份目录只留「更改」），保留函数方便以后从别处调用
  const r = await pywebview.api.open_backup_dir();
  if (!r || !r.ok) toast('打不开备份目录', (r && r.msg) || '', true);
};

// ---------- 自绘标题栏 ----------
// 只允许标题栏 / 侧边栏空白区拖动窗口。
// pywebview 的拖动是「每帧调一次 move」的 JS 实现；窗口最大化时那样会不停修改一个
// 已最大化窗口的位置，和后台「把窗口摆到工作区」的逻辑互相抢，整屏会连续闪烁。
// 所以最大化时拦下它的 mousedown，改用系统原生的拖动标题栏（Windows 会自动把窗口
// 还原成浮动窗口并跟随光标，还自带拖到屏幕边缘分屏）。
let isMaximized = false;
document.addEventListener('mousedown', e => {
  if (!isMaximized || e.button !== 0) return;
  if (!e.target.closest('.pywebview-drag-region')) return;
  if (e.target.closest('.tb-actions, .nav-item, button, input, a, .win-sel-menu, .cal-pop')) return;
  e.stopPropagation(); // 捕获阶段截断，body 上 pywebview 的拖动监听收不到
  if (window.pywebview && pywebview.api && pywebview.api.win_start_drag) {
    pywebview.api.win_start_drag();
  }
}, true);
document.addEventListener('mousedown', e => {
  const inDragRegion = !!e.target.closest('.pywebview-drag-region');
  const noDrag = !!e.target.closest('.tb-actions, .nav-item, button, input, a, .win-sel-menu, .cal-pop');
  // 冒泡到 document 时截断，pywebview 挂在 window 上的拖动监听就收不到；
  // 目标元素自己的 mousedown/click/dblclick 已经先执行，不受影响。
  if (!inDragRegion || noDrag) e.stopPropagation();
});

// 八向缩放：frameless 窗口没有系统边框可拖，四角 + 四边都放了透明热区。
// 按下后交给后端轮询光标改窗口大小（后端会夹住最小尺寸），
// 这里不再自己算，否则会和 win32 的 SetWindowPos 打架。
document.addEventListener('mousedown', e => {
  if (e.button !== 0) return;
  const handle = e.target.closest && e.target.closest('.rs-handle');
  if (!handle) return;
  e.preventDefault();   // 别触发拖选文本
  e.stopPropagation();  // 也别让标题栏拖动接管
  if (isMaximized) return;
  if (window.pywebview && pywebview.api && pywebview.api.win_start_resize) {
    pywebview.api.win_start_resize(handle.dataset.rs);
  }
}, true);
const MAX_ICON = '<rect x="1.5" y="1.5" width="9" height="9" fill="none" stroke="currentColor" stroke-width="1"/>';
const RESTORE_ICON = '<rect x="2.5" y="0.8" width="7" height="7" fill="none" stroke="currentColor" stroke-width="1"/>' +
  '<path d="M1.5 3.5v7h7" fill="none" stroke="currentColor" stroke-width="1"/>';

function tbSyncMaxIcon(max) {
  isMaximized = !!max;
  // 最大化时四角缩放热区没有意义（也不能缩），直接隐藏
  document.body.classList.toggle('is-max', !!max);
  const icon = $('tbMaxIcon');
  if (icon) icon.innerHTML = max ? RESTORE_ICON : MAX_ICON;
  const btn = $('tbMax');
  if (btn) btn.title = max ? '还原' : '最大化';
}

window.tbToggleMax = async () => {
  const max = await pywebview.api.win_toggle_max();
  tbSyncMaxIcon(!!max);
};

window.tbDoubleClick = (e) => {
  // 双击标题栏空白处切换最大化；按钮区域内不处理
  if (e.target.closest && e.target.closest('.tb-actions')) return;
  window.tbToggleMax();
};

// ---------- 初始化 ----------
window.addEventListener('pywebviewready', async () => {
  // settings.json 才是偏好的准绳：先把主题和背景对齐，再渲染第一屏
  try { applyTheme(await pywebview.api.get_setting('theme') || 'system'); } catch (e) {}
  try { applyBackdrop(await pywebview.api.get_setting('backdrop')); } catch (e) {}
  try { applyNavCollapsed(await pywebview.api.get_setting('nav_collapsed'), true); } catch (e) {}
  // 首屏用 localStorage 抢先定语言，这里和 settings.json 对齐；不一致就重载一次全量纠正
  try { window.I18N.syncFromBackend(await pywebview.api.get_setting('language')); } catch (e) {}
  render();
  syncMaxFromWindow();
  // 更新器是在上一个进程退出后干活的，结果只能在新进程启动后读一次
  consumeUpdateResult();
  // 升级到新版本后首次启动：弹一次「更新内容」
  setTimeout(() => { consumeWhatsNew(); }, 450);
});
// 语言切换触发的重载：恢复切换前所在页面。
// 用 sessionStorage 的一次性标记，避免影响正常启动（正常启动无标记，仍是待办页）。
// 复用 .nav-item 的 click 逻辑，保证高亮、标题、搜索栏、scopeBar 和 render() 全部同步。
(function restorePageAfterLangReload() {
  let p = '';
  try { p = sessionStorage.getItem('remindme_restore_page') || ''; } catch (e) {}
  try { sessionStorage.removeItem('remindme_restore_page'); } catch (e) {}
  if (p && p !== state.page) {
    const el = document.querySelector('.nav-item[data-page="' + p + '"]');
    if (el) el.click();
  }
})();
render();
moveScopeThumb(state.scope, false); // 首屏高亮块对准「今天」，无动画
