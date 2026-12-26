# RemindMe

[English](README_EN.md) · 简体中文

轻量级 Windows 待办提醒工具。免安装单文件 exe，双击即可运行。

待办、设置和备份全部保存在本机，没有账号、遥测或后台上传；只有检查更新时才会访问 GitHub，可在设置里关闭。

![RemindMe 首页](docs/screenshots/home.png)

## 快速开始

1. 从 [GitHub Releases](https://github.com/peacine/RemindMe/releases/latest) 下载最新版 `RemindMe.exe`，双击运行；
2. 首次运行会在 `%LOCALAPPDATA%\RemindMe\` 建立数据库，之后所有改动即时落盘；
3. 关闭主窗口默认最小化到托盘，提醒继续工作；托盘图标单击唤起窗口，右键菜单可「新建待办 / 显示主窗口 / 退出」。

需要 WebView2 运行时（Windows 11 自带，Windows 10 一般随 Edge 安装）。若出现白屏等异常，日志在 `%LOCALAPPDATA%\RemindMe\runtime.log`。

## 功能亮点

**待办**
- 新建 / 编辑 / 删除，支持备注、每天 / 每周 / 每月重复、提前提醒，起止时间精确到分钟
- 今天 / 本周 / 全部三种视图，跨天事项不漏
- 红 / 橙 / 绿 / 蓝四种状态色：已逾期 / 今天到期 / 进行中 / 未开始
- 拖拽排序，双击查看只读详情，长文本与长链接自动折行

**提醒**
- 独立置顶提醒窗出现在桌面右上角，高度随内容自适应，可拖动；外观跟随主界面的主题与背景风格（素面 / 雾面）
- 「进行中 / 已完成」两个动作，可填写完成情况；关掉没处理会 1 小时后再提醒
- 免打扰时段（支持跨零点），期间提醒攒到结束后合并推送
- 休眠唤醒后错过的提醒合并成一张汇总窗，可逐条处理或整批推迟
- 未开始的事项每天 09:00 催办一次

**归档**
- 已完成事项自动归档，按「年 → 周 / 月」树形展示，最新分组在最上
- 行首复选框勾选，支持整年 / 整组全选、搜索过滤
- 导出勾选记录为 Excel 或 TXT；单条可恢复或彻底删除

**数据与备份**
- 每小时自动备份一次，保留 7 / 15 / 30 / 90 / 180 天，过期每天自动清理
- 备份目录可自选，支持手动备份与恢复；程序运行中备份也能得到一致副本

**程序更新**
- 启动后自动检查一次，之后每 6 小时一次；发现新版弹提示或发托盘通知
- 「下载并重启」自动替换并重启，旧版保留为带版本号的副本，失败自动回退
- 支持「忽略此版本」和手动「回退版本」

**界面**
- Fluent 风格，明暗主题跟随 Windows，圆角统一 10px
- 背景可选「素面」或「雾面」（干净的纯色底面 / 柔和细腻的磨砂质感）
- 简体中文 / English 原地切换，不重载页面
- 侧栏可收起为图标栏；窗口记住上次位置和大小，四边四角可缩放
- 最大化 / 还原使用系统原生窗口缩放动画，保留自绘标题栏与圆角
- 自绘标题栏与托盘右键菜单
- 内存占用精简：主界面、提醒窗与托盘菜单共用同一渲染进程，软件渲染下再合并 GPU 进程

## 设置项

| 分区 | 项 |
| --- | --- |
| 外观 | 主题（跟随系统 / 浅色 / 深色）、背景（素面 / 雾面） |
| 常规 | 开机自动启动、语言、关闭窗口时（最小化到托盘 / 直接退出）、提醒停留、免打扰时段 |
| 数据管理 | 自动备份、备份目录、备份保留、备份数据 / 恢复数据 |
| 关于 | 自动检查更新、检查更新 / 下载并重启、忽略此版本、回退版本 |

## 项目结构

```
RemindMe/
├── pyapp/
│   ├── remindme_web.py       # 后端：SQLite / 提醒引擎 / 托盘 / 备份 / 导出 / 更新 / JS API
│   ├── version.py            # 版本号唯一来源
│   ├── remindme.spec         # PyInstaller 打包配置
│   ├── icon.ico              # 应用与托盘图标
│   └── web/                  # index.html / app.js / i18n.js / reminder.html / tray.html
├── tools/build_patched.py    # PyInstaller 打包入口
├── docs/                     # 设计文档与截图
├── update.json               # 更新检查静态清单
├── README.md                 # 中文说明
└── README_EN.md              # 英文说明
```

`dist/` 为本地打包输出目录（已加入 `.gitignore`）；新版 exe 通过 [GitHub Releases](https://github.com/peacine/RemindMe/releases/latest) 发布。

## 从源码运行

```bash
pip install pywebview pythonnet pystray Pillow openpyxl
cd pyapp
python remindme_web.py
```

测试环境：Python 3.13 + pywebview 6.2.1。

## 重新打包

```bash
cd pyapp
python ../tools/build_patched.py remindme.spec --distpath ../dist --workpath ../build --noconfirm --clean
```

正在运行的 RemindMe 会锁住 `dist\RemindMe.exe`，此时先打包到 `../dist_new`，再把旧 exe 改名留档后复制新版过去。

## 数据与隐私

| 内容 | 位置 |
| --- | --- |
| 数据库 | `%LOCALAPPDATA%\RemindMe\remindme.db` |
| 设置 | `%LOCALAPPDATA%\RemindMe\settings.json` |
| 运行日志 | `%LOCALAPPDATA%\RemindMe\runtime.log` |
| 更新缓存 | `%LOCALAPPDATA%\RemindMe\updates\` |

待办和设置不会离开本机。联网行为只有自动 / 手动检查更新与下载新版，只访问 `update.json` 的镜像与 GitHub Releases，不携带待办内容或使用统计。

## 已知限制

- 仅支持 Windows（依赖 WebView2 与 Win32 API）。
- 重复规则支持每天 / 每周 / 每月，暂不支持「每年」「每 N 天」。
- 同一时间只允许运行一个实例。
- 自动更新以 GitHub Releases 为唯一来源；无法访问 GitHub 时需手动下载 exe 替换，数据文件不受影响。
