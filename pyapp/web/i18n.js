/* RemindMe 多语言层。
 *
 * 设计取舍：界面文案散落在 index.html 的静态标签、app.js 的模板字符串、tray.html
 * 里，逐处改成 t('...') 要动几百行且容易漏。这里用「中文原文当键」的词典，
 * 在 DOM 层统一翻译文本节点和 title/placeholder/aria-label 属性，并挂
 * MutationObserver 覆盖后续动态渲染。用户自己输入的待办标题/备注用
 * data-i18n-skip 排除，不会被误翻译。
 *
 * 语言的唯一准绳是 settings.json 的 language（zh/en）；localStorage 只用于首屏
 * 抢先定语言，避免闪一帧中文。切换语言后整页 reload，保证所有状态重新按新语言渲染。
 */
(function (global) {
  'use strict';

  var EN = {
    // 导航 / 通用
    '待办': 'To-do', '归档': 'Archive', '设置': 'Settings', '关于': 'About',
    '外观': 'Appearance', '常规': 'General', '快捷键': 'Hotkeys', '数据管理': 'Data',
    '提醒': 'Reminders', '主题': 'Theme', '跟随系统': 'Follow system',
    '跟随系统时，随 Windows 的深浅色设置自动切换': 'When following the system, the theme switches automatically with the Windows light/dark setting',
    '语言': 'Language', '界面语言，切换后自动重新加载': 'Interface language, reloads on change',
    '浅色': 'Light', '深色': 'Dark',
    '背景': 'Background', '素面': 'Plain', '雾面': 'Frosted',
    '素面：干净利落的纯色底面；雾面：柔和细腻的磨砂质感': 'Plain: a clean solid surface; Frosted: a soft, finely frosted texture',
    '今天': 'Today', '本周': 'This week', '全部': 'All',
    '全选': 'Select all', '全选所有': 'Select all', '取消选择': 'Clear selection',
    '删除': 'Delete', '导出': 'Export', '导出选中': 'Export selected',
    '编辑': 'Edit', '取消': 'Cancel', '保存': 'Save', '关闭': 'Close',
    '还原': 'Restore', '最小化': 'Minimize', '最大化': 'Maximize',
    '收起侧栏': 'Collapse sidebar', '展开侧栏': 'Expand sidebar',
    '新建待办': 'New to-do', '显示主窗口': 'Show main window',
    '显示 / 隐藏窗口': 'Show / hide window', '退出 RemindMe': 'Quit RemindMe',
    '退出程序': 'Quit app', '隐藏到托盘': 'Hide to tray',
    '搜索标题或备注…': 'Search title or notes…',
    '托盘菜单': 'Tray menu', '待办提醒工具': 'To-do reminder',

    // 状态 / 标签
    '已逾期': 'Overdue', '今天到期': 'Due today', '进行中': 'In progress',
    '未开始': 'Not started', '无到期时间': 'No due date',
    '待办详情': 'To-do details', '归档详情': 'Archive details',
    '编辑待办': 'Edit to-do', '确认删除': 'Confirm delete',
    '标记完成': 'Mark done', '确认完成': 'Done', '恢复为待办': 'Restore as to-do',
    '彻底删除': 'Delete permanently', '编辑完成情况': 'Edit completion note',

    // 编辑弹窗
    '标题': 'Title', '标题 *': 'Title *', '备注': 'Notes', '时间': 'Time',
    '重复': 'Repeat', '提前提醒': 'Remind before',
    '时间（开始 → 结束）': 'Time (start → end)',
    '选择日期': 'Pick a date', '不重复': 'No repeat',
    '每天': 'Daily', '每周': 'Weekly', '每月': 'Monthly', '准点': 'On time',
    // 重复配置区（动态渲染）
    '开始': 'Start', '结束': 'End', '至': 'to',
    '每天在该时间段重复，完成后自动生成下一天。':
      'Repeats daily in this time range; completing creates the next day.',
    '每周从开始周几到结束周几重复，完成后自动生成下一周。':
      'Repeats weekly from the start day to the end day; completing creates the next week.',
    '每月这些日期重复，完成后自动生成下个月（日期超出当月天数时取月末）。':
      'Repeats monthly on these dates; completing creates the next month (dates beyond the month end are clamped).',
    '周一': 'Mon', '周二': 'Tue', '周三': 'Wed', '周四': 'Thu',
    '周五': 'Fri', '周六': 'Sat', '周日': 'Sun',
    '完成情况': 'Completion note', '完成情况（可选）': 'Completion note (optional)',
    '记录本次完成情况，便于日后回顾（可留空）': 'How did it go? Optional, for later review',
    '记录完成情况，便于日后回顾（可留空）': 'How did it go? Optional, for later review',
    '补充说明（可选）': 'Optional details',
    '例如：产品需求评审': 'e.g. Review product requirements',
    '标题不能为空': 'Title is required',
    '开始日期格式应为 年-月-日': 'Start date must be YYYY-MM-DD',
    '请选择结束日期': 'Please pick an end date',
    '结束时间不能早于开始时间': 'End time cannot be earlier than start time',
    '开始时间到了': 'Start time reached', '结束时间到了': 'Due time reached',
    '时间：': 'Time:', '重复：': 'Repeat:', '状态：': 'Status:',
    '备注：': 'Notes:', '完成情况：': 'Completion:',
    '完成于': 'Completed', '完成于：': 'Completed:',
    '分钟': 'min', '提前': 'Early',

    // 提醒浮窗
    '⏰ 待办提醒': '⏰ To-do reminder', '待办提醒': 'To-do reminder',
    '已完成': 'Done', '关闭（1 小时后再提醒）': 'Close (remind again in 1 hour)',
    '原时间：': 'Original time:', '提前 10 分钟': '10 min early',

    // 空状态 / 归档
    '还没有待办，先创建一个吧': 'No to-dos yet. Create your first one.',
    '＋ 新建待办': '＋ New to-do',
    '没有匹配的待办': 'No matching to-dos',
    '还没有归档记录': 'No archived items',
    '没有匹配的归档记录': 'No matching archived items',
    '全部归档记录': 'All archived items',
    '归档记录': ' archived items',
    '本周归档记录': 'This week', '本月归档记录': 'This month',
    '已选': 'Selected', '项': 'items', '条': '',
    '周': 'Week', '月': 'Month', '日': 'Day',
    '单击左侧复选框选择，双击查看详情': 'Click checkbox to select, double-click for details',
    '确认批量删除': 'Confirm batch delete',
    '请先勾选要导出的归档记录': 'Select archived items to export first',
    '请先勾选要删除的归档记录': 'Select archived items to delete first',
    '导出完成': 'Exported', '导出失败': 'Export failed',
    '删除失败': 'Delete failed', '已删除': 'Deleted',
    'Excel 文件 (.xlsx)': 'Excel file (.xlsx)',
    '文本 (.txt)': 'Text (.txt)',
    'CSV 文件 (.csv)': 'CSV file (.csv)',
    'Markdown 文件 (.md)': 'Markdown file (.md)',
    'JSON 文件 (.json)': 'JSON file (.json)',
    'PDF 文件 (.pdf)': 'PDF file (.pdf)',

    // 日历 / 时间选择
    '上一个月': 'Previous month', '下一个月': 'Next month',
    '切换 日/月/年 视图': 'Switch day/month/year view',
    '回到今天': 'Today',

    // 设置页
    '开机自动启动': 'Start with Windows', '开机自启': 'Auto start',
    '登录 Windows 后自动在托盘静默启动': 'Start silently in the tray after Windows sign-in',
    '关闭窗口时': 'When closing the window',
    '点击标题栏的 × 时执行的动作': 'Action when clicking × on the title bar',
    '提醒停留': 'Reminder duration',
    '提醒窗怎么消失；没处理的会在 1 小时后再提醒一次': 'How reminders disappear; unhandled ones repeat after 1 hour',
    '10 秒后自动消失': 'Auto-dismiss after 10 seconds',
    '一直显示，手动关闭': 'Stay until dismissed manually',
    '提醒声音': 'Reminder sound', '提醒弹出时播放提示音': 'Play a sound when a reminder pops up',
    '试听': 'Preview',
    '免打扰时段': 'Do Not Disturb',
    '时段内到点的待办不弹窗，时段结束后一起提醒，可跨零点': 'No pop-ups during this period; reminders are grouped and delivered afterwards. Can cross midnight.',
    '从': 'From', '到': 'To', '改完自动保存': 'Saved automatically',
    '自动备份': 'Auto backup', '每小时自动备份一次': 'Backs up once per hour',
    '还没有备份记录': 'No backups yet', '上次备份 ': 'Last backup ',
    '下次约 ': 'Next around ', '已有 ': '', '份': ' copies',
    '最早 ': 'earliest ', '超过保留时长的备份，会在每天检查时清理': 'Old backups beyond the retention period are cleaned up daily',
    '备份目录': 'Backup folder', '自动备份文件保存的位置': 'Where automatic backups are stored',
    '更改': 'Change', '备份保留': 'Keep backups', '7 天': '7 days',
    '15 天': '15 days', '1 个月': '1 month', '3 个月': '3 months', '6 个月': '6 months',
    '天': ' days', '个月': ' months',
    '备份数据': 'Back up data', '把全部待办和归档导出成一个 .db 文件': 'Export all to-dos and archives into one .db file',
    '立即备份': 'Back up now', '恢复数据': 'Restore data',
    '从 .db 备份恢复，覆盖当前全部数据；覆盖前会先备份现在这份': 'Restore from a .db backup, replacing all current data; current data is backed up first',
    '覆盖恢复': 'Overwrite & restore',
    '按 Esc 取消 · 改完立即生效': 'Esc to cancel · applies immediately',
    '恢复默认': 'Reset to default',
    '点右侧按钮，再按下想要的组合键；须包含 Ctrl / Shift / Alt / Win': 'Click the button, then press a combination including Ctrl / Shift / Alt / Win',
    '全局生效，主窗口在托盘里也能用': 'Works globally, even when the main window is in the tray',
    '数据只存在本机，不联网上传': 'Stored locally only — never uploaded',
    '数据文件：': 'Data file: ',
    '点击修改': 'Click to change',
    '未生效：': 'Inactive: ', '可能被其他程序占用': 'May be used by another app',
    '请按下组合键…': 'Press a key combination…',
    '正在录制：直接按下组合键即可保存，Esc 取消': 'Recording: press a combination to save, Esc to cancel',
    '已取消录制': 'Recording cancelled',
    '这个按键不支持，换成字母 / 数字 / F1~F24 等': 'Key not supported; use a letter, digit, or F1–F24',
    '必须至少带一个 Ctrl / Shift / Alt / Win 修饰键': 'Include at least one Ctrl / Shift / Alt / Win modifier',
    '保存中…': 'Saving…', '保存失败：': 'Save failed: ',
    '请换一个组合再试': 'Try a different combination',
    '快捷键没改成': 'Hotkey not changed', '快捷键已更新': 'Hotkey updated',
    '已恢复默认快捷键': 'Hotkeys reset to default', '部分快捷键未能注册': 'Some hotkeys could not be registered',
    '小键盘': 'Num', '小键盘 *': 'Num *', '小键盘 +': 'Num +',
    '小键盘 -': 'Num -', '小键盘 .': 'Num .', '小键盘 /': 'Num /',
    '打不开备份目录': 'Cannot open backup folder',
    '最多保留 ': 'Keep at most ', '内的备份': ' of backups',

    // 手动更新
    '检查 GitHub 上的新版本': 'Check GitHub for a newer version',
    '更新只替换程序，待办数据保持不变': 'Only the app is replaced; your to-dos stay untouched',
    '检查更新': 'Check for updates',
    '检查中…': 'Checking…', '下载并重启': 'Download & restart',
    '回退版本': 'Roll back', '当前版本 ': 'Current version ',
    '发现新版本 ': 'New version ', '（当前 v': ' (current v',
    '正在检查最新版本': 'Checking for the latest version',
    '已经是最新版本': 'Already up to date',
    '检查更新失败': 'Update check failed',
    '正在下载更新，完成后会自动重启…': 'Downloading update; the app will restart when ready…',
    '下载中 ': 'Downloading ', '更新准备就绪，即将重启…': 'Update ready, restarting…',
    '下载后会自动替换程序并重启；如果新版本无法启动会自动回退。继续吗？':
      'The app will be replaced and restarted. If the new version fails to start, the previous one is restored automatically. Continue?',
    '会恢复到上一个版本并重启，确定吗？': 'Restore the previous version and restart?',
    '更新成功': 'Update installed', '更新失败': 'Update failed',
    '下载失败': 'Download failed', '更新已开始': 'Update started',
    '回退成功': 'Rollback complete', '回退失败': 'Rollback failed',
    '已自动回退到旧版本': 'Restored the previous version',
    '后台仍在处理中': 'Still running in the background',

    // 提示
    '已改为跟随系统': 'Now following system theme',
    '已切换为深色': 'Switched to dark', '已切换为浅色': 'Switched to light',
    '已开启': 'Enabled', '已关闭': 'Disabled',
    '已推迟': 'Snoozed', '已完成归档': 'Archived',
    '会覆盖当前全部待办和归档，覆盖前先备份现在这份': 'This replaces all current to-dos and archives; current data is backed up first.',
    '确定恢复吗？': 'Restore now?',
    '确定要删除「': 'Delete "', '」吗？此操作不可撤销。': '"? This cannot be undone.',
    '确定要把「': 'Restore "', '」恢复为待办吗？恢复后它会回到待办列表，并按原时间重新安排提醒。': '" as a to-do? It will return to the list with reminders rescheduled.',
    '确定要彻底删除选中的 ': 'Permanently delete the selected ',
    '条归档记录吗？此操作不可撤销。': ' archived items? This cannot be undone.',
    '已保存': 'Saved', '未设置': 'Not set', '恢复': 'Restore',
    '删除选中': 'Delete selected',
    '完成失败': 'Could not complete', '完成失败：': 'Could not complete: ',
    '恢复失败': 'Restore failed',
    '该重复待办已有未完成的一期，无需恢复；请在待办列表中处理现有那条。':
      'This repeating to-do already has an open occurrence. Handle the existing one in the to-do list instead.',
    '不能恢复当前正在使用的数据库文件': 'Cannot restore the database file currently in use',
    '待办已移入归档': 'Moved to archive',
    '已推迟 ': 'Snoozed ', '已催办 ': 'Reminded ', ' 次': ' times',
    '今天没有待办': 'No to-dos today', '本周没有待办': 'No to-dos this week',
    '全部没有待办': 'No to-dos at all',
    '（暂时无法在线检查，显示上次结果）': ' (live check unavailable; showing the last result)',
    '打开主界面': 'Open main window', '稍后处理': 'Later',
    '完成情况（可选，便于日后回顾）': 'Completion note (optional, for later review)',
    '每日催办': 'Daily reminder',
    '⏰ 提醒汇总': '⏰ Reminder summary',
    '⏰ 待办催办': '⏰ To-do follow-up',
    '⏰ 开始提醒': '⏰ Start reminder',
    '⏰ 结束提醒': '⏰ End reminder',
    '这些是唤醒或免打扰期间攒下的提醒': 'Reminders collected while asleep or during Do Not Disturb',
    '已逾期，还没开始': 'Overdue and not started',
    '开始时间已过，还没开始': 'Start time passed and not started',
    '关闭（明天再提醒）': 'Close (remind again tomorrow)',
    '（ISO 周）': ' (ISO week)',
    '已取消': 'Cancelled',
    '正在读取待办…': 'Loading to-dos…',
    '重新加载': 'Reload', '切换语言后界面会重新加载': 'The interface reloads after switching language',

    // 设置保存反馈 / 自动版本检测（参考 Tools3000 的更新面板）
    '保存成功': 'Saved successfully',
    '自动检查更新': 'Check for updates automatically',
    '启动时和每隔几小时自动检查新版本，发现后会提醒你，不会自动安装':
      'Checks for new versions on startup and every few hours, notifies you, and never installs automatically',
    '忽略此版本': 'Skip this version',
    '恢复提醒': 'Notify me again',
    '正在检查最新版本…': 'Checking for the latest version…',
    '已是最新版本': 'Up to date',
    ' · 当前 v': ' · current v',
    ' · 已忽略该版本提醒': ' · skipped this version',
    '更新内容': "What's new",
    '已忽略该版本的更新提醒': 'Skipped notifications for this version',
    '已恢复更新提醒，正在重新检查最新版本': 'Notifications restored; checking again…',
    '打开设置页即可下载更新': 'Open Settings to download and install',
    '已更新到 ': 'Updated to ',
    '新版本已安装。': 'The new version is installed.',
    '新版本内容': "What's new",
    '知道了': 'Got it'
  };

  // 长键优先，避免「今天」被「天」先替换掉
  var KEYS = Object.keys(EN).sort(function (a, b) { return b.length - a.length; });
  var lang = 'zh';
  var applying = false;
  var ATTRS = ['title', 'placeholder', 'aria-label'];

  // 当前正在翻译的节点。DOM 观察者对动态节点的跳过判断有时不可靠，
  // 这里在翻译函数入口再按节点硬拦一次，确保用户输入的标题/备注原样保留。
  var currentNode = null;

  // 记录被翻译前的原文 / 译文：切回中文时按原文精确还原，不依赖英→中反查
  // （反查会撞多义词，例如「今天」和「回到今天」都译成 Today）。
  // 节点文本被业务代码重新赋值后，旧记录不再匹配，新中文会重新翻译并覆盖记录。
  var textMap = new WeakMap();
  var attrMap = new WeakMap();

  function isUserData(node) {
    if (!node) return false;
    var el = node.nodeType === 3 ? node.parentElement : node;
    return !!(el && el.closest && el.closest('[data-i18n-skip]'));
  }

  // 用户数据的文本前面会带一个零宽哨兵字符（\u200B，不可见、不占宽度），
  // 翻译函数见到就原样返回。用零宽字符是为了不在界面上显示成方框：
  // 早先用私有区字符 \uE000，WebView2 无对应字形会渲染成 □。
  // data-i18n-skip 是语义标记，哨兵是兜底：动态 innerHTML 场景下更可靠。
  // 成对哨兵（protect）只保护中间的用户文本，外面的静态句子照常翻译。
  var USER_SENTINEL = '\u200B';

  function translatePlain(out) {
    for (var i = 0; i < KEYS.length; i++) {
      var k = KEYS[i];
      if (out.indexOf(k) >= 0) out = out.split(k).join(EN[k]);
    }
    return out;
  }

  function t(s) {
    if (lang !== 'en' || !s) return s;
    if (isUserData(currentNode)) return s;
    var str = String(s);
    if (str.indexOf(USER_SENTINEL) < 0) return translatePlain(str);
    // 按哨兵分段：偶数段翻译，奇数段是受保护的用户原文（成对时中间段受保护，
    // 单个前缀时其后整段都受保护，与旧用法兼容）
    var parts = str.split(USER_SENTINEL);
    for (var i = 0; i < parts.length; i += 2) parts[i] = translatePlain(parts[i]);
    return parts.join(USER_SENTINEL);
  }

  function protect(s) {
    return USER_SENTINEL + String(s == null ? '' : s) + USER_SENTINEL;
  }

  function translateAttrs(el) {
    if (isUserData(el)) return;
    var recMap = attrMap.get(el);
    currentNode = el;
    try {
      for (var i = 0; i < ATTRS.length; i++) {
        var a = ATTRS[i];
        if (!el.hasAttribute(a)) continue;
        var v = el.getAttribute(a);
        var rec = recMap && recMap[a];
        if (rec && rec.out === v) continue; // 已是译文，不重复翻
        var nv = t(v);
        if (nv !== v) {
          el.setAttribute(a, nv);
          if (!recMap) { recMap = {}; attrMap.set(el, recMap); }
          recMap[a] = { src: v, out: nv };
        } else if (rec) {
          delete recMap[a];
        }
      }
    } finally {
      currentNode = null;
    }
  }

  function restoreAttrs(el) {
    var recMap = attrMap.get(el);
    if (!recMap) return;
    for (var a in recMap) {
      if (!Object.prototype.hasOwnProperty.call(recMap, a)) continue;
      var rec = recMap[a];
      if (el.getAttribute(a) === rec.out) el.setAttribute(a, rec.src);
      delete recMap[a];
    }
    attrMap.delete(el);
  }

  function translateTextEl(node) {
    if (node.parentElement && node.parentElement.closest('[data-i18n-skip]')) return;
    var v = node.nodeValue;
    if (!v || !/\S/.test(v)) return;
    var rec = textMap.get(node);
    if (rec && rec.out === v) return; // 已是译文，不重复翻
    currentNode = node;
    var nv = t(v);
    currentNode = null;
    if (nv !== v) {
      textMap.set(node, { src: v, out: nv });
      node.nodeValue = nv;
    } else if (rec) {
      textMap.delete(node); // 值已变回无需翻译的内容，旧记录作废
    }
  }

  function restoreTextEl(node) {
    var rec = textMap.get(node);
    if (!rec) return;
    if (node.nodeValue === rec.out) node.nodeValue = rec.src;
    textMap.delete(node);
  }

  // 显式递归：遇到 data-i18n-skip 直接整棵子树不进，比 TreeWalker 的过滤更可靠
  function walkNode(node, mode) {
    if (!node) return;
    if (node.nodeType === 1) {
      var tag = node.tagName;
      if (tag === 'SCRIPT' || tag === 'STYLE' || tag === 'TEMPLATE') return;
      if (node.hasAttribute('data-i18n-skip')) return;
      if (mode === 'restore') restoreAttrs(node); else translateAttrs(node);
      for (var c = node.firstChild; c; c = c.nextSibling) walkNode(c, mode);
    } else if (node.nodeType === 3) {
      if (mode === 'restore') restoreTextEl(node); else translateTextEl(node);
    }
  }

  function translateTree(root) {
    if (!root) return;
    applying = true;
    try {
      if (lang === 'en') walkNode(root, 'translate');
      else walkNode(root, 'restore');
    } finally { applying = false; }
  }

  // 把一个刚插入的节点翻成英文：元素走整棵子树，文本节点单独翻译。
  // 用户输入区域（data-i18n-skip 及其子树）整棵跳过。
  function translateNode(node) {
    if (!node) return;
    if (node.nodeType === 1) {
      if (node.hasAttribute('data-i18n-skip')) return;
      if (node.parentElement && node.parentElement.closest && node.parentElement.closest('[data-i18n-skip]')) return;
      translateTree(node);
    } else if (node.nodeType === 3) {
      translateTextEl(node);
    }
  }

  function observe() {
    if (!global.MutationObserver) return;
    var mo = new MutationObserver(function (records) {
      if (applying || lang !== 'en') return;
      for (var i = 0; i < records.length; i++) {
        var r = records[i];
        if (r.type === 'attributes') {
          var el = r.target;
          if (el && el.nodeType === 1 && !el.hasAttribute('data-i18n-skip')) translateAttrs(el);
        } else if (r.type === 'childList') {
          // innerHTML 一次插入多个节点（待办卡片、归档树等）时 addedNodes 会有多个，
          // 必须每个都翻，只处理第一个会导致除首张卡片外全是中文
          for (var j = 0; j < r.addedNodes.length; j++) translateNode(r.addedNodes[j]);
        } else if (r.type === 'characterData') {
          translateNode(r.target);
        }
      }
    });
    mo.observe(document.body, {
      childList: true, subtree: true, characterData: true, attributes: true,
      attributeFilter: ATTRS
    });
  }

  function setLang(v) {
    lang = (v === 'en') ? 'en' : 'zh';
    document.documentElement.lang = lang === 'en' ? 'en' : 'zh-CN';
    global.localStorage.setItem('remindme_lang', lang);
    return lang;
  }

  // 后端返回的语言与首屏 localStorage 不一致时，重载一次即可全量纠正
  function syncFromBackend(v) {
    var want = (v === 'en') ? 'en' : 'zh';
    if (global.localStorage.getItem('remindme_lang') === want) return;
    global.localStorage.setItem('remindme_lang', want);
    global.location.reload();
  }

  global.I18N = {
    t: t,
    protect: protect,
    lang: function () { return lang; },
    setLang: setLang,
    syncFromBackend: syncFromBackend,
    // 按当前语言就地全量转换：英文→逐节点翻译并记录原文，中文→逐节点还原原文
    apply: function () { translateTree(document.body); },
    reload: function () { global.location.reload(); },
    // 动态拼接的计数/日期，避免把「年/月/周/条」当普通词替换
    count: function (n) { return lang === 'en' ? n + (n === 1 ? ' item' : ' items') : n + ' 条'; },
    selected: function (n) { return lang === 'en' ? 'Selected ' : '已选 '; },
    week: function (n) { return lang === 'en' ? 'Week ' + n : '第 ' + n + ' 周'; },
    month: function (n) { return lang === 'en' ? 'Month ' + n : n + ' 月'; },
    yearLabel: function (n) { return lang === 'en' ? String(n) : n + ' 年'; },
    yearMonth: function (y, m) { return lang === 'en' ? y + ' / ' + m : y + '年 ' + m + '月'; },
    yearOnly: function (y) { return lang === 'en' ? String(y) : y + '年'; },
    weekdayShort: function (i) {
      return lang === 'en'
        ? ['Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun'][i] || ''
        : ['一', '二', '三', '四', '五', '六', '日'][i] || '';
    },
    monthShort: function (n) {
      return lang === 'en'
        ? ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'][n - 1] || String(n)
        : n + ' 月';
    },
    yearAll: function (y) {
      return lang === 'en' ? 'Select all archived items in ' + y : '选择' + y + '年全部归档';
    }
  };

  setLang(global.localStorage.getItem('remindme_lang') || 'zh');
  function boot() { translateTree(document.body); observe(); }
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', boot);
  else boot();
})(window);
