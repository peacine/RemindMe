# RemindMe

轻量级 Windows 11 待办提醒工具。**免安装单文件 exe，双击即可运行，无需任何运行环境（不需要 Python / .NET / Visual Studio）。**

## 直接运行

```
dist\RemindMe.exe      ← 双击这个即可
```

- 首次运行会在 `%LOCALAPPDATA%\RemindMe\` 创建数据库，全部数据存本机，不联网。
- 关闭窗口后程序最小化到系统托盘（右下角），提醒继续工作；托盘右键菜单可"显示主窗口 / 新建待办 / 退出"。
- 重复双击 exe 不会启动多个实例，会提示程序已在运行（请勿在托盘里重复启动）。
- 若再次出现异常，日志写在 `%LOCALAPPDATA%\RemindMe\runtime.log`，可据此定位。
- 提醒精确到分钟，重启电脑后未触发的提醒仍会弹出。

## 功能

- **待办管理**：新建 / 编辑 / 删除，字段含标题、备注、开始时间、结束时间（到期，精确到分钟）、优先级、提前提醒；日期用仿 Windows 日历选择，支持月/年切换与「回到今天」。
- **到期提醒**：到点弹窗 + 托盘通知，支持"稍后提醒（1/5/10/30 分钟）"和"标记完成"。
- **归档**：已完成的待办自动进入归档，按「年 → 周/月 → 待办」树形展示；年份可展开，每年内可切换按周或按月（默认按周），每个分组可展开并支持「全选」，待办可逐条勾选。
- **批量操作**：勾选后可批量导出或彻底删除；单条也可恢复为待办或彻底删除。
- **导出**：CSV / Excel(.xlsx) / PDF，导出勾选的归档记录（中文正常，文件名自带数量标签）。设置页仍可按筛选范围导出全部。
- **开机自启**：设置页一键开关。
- **界面**：仿 Fluent 风格（圆角卡片、系统强调色、明暗主题自动跟随 Windows、流畅动画），基于 WebView2（Win11 自带）。

## 项目结构

```
RemindMe/
├── dist/
│   └── RemindMe.exe          # 交付物：单文件可执行程序（23MB）
├── pyapp/                    # 源码（如需修改后重新打包）
│   ├── remindme_web.py       # 后端：SQLite / 提醒引擎 / 托盘 / 导出 / JS API
│   ├── remindme.spec         # PyInstaller 打包配置
│   └── web/
│       ├── index.html        # 界面结构 + Fluent 样式
│       └── app.js            # 前端交互逻辑
├── docs/                     # 设计文档
│   ├── 01-需求拆解与技术选型.md
│   ├── 02-界面设计说明.md
│   ├── 03-数据库设计.md
│   └── 04-实现计划与打包发布.md
└── src/RemindMe/             # C# WinUI 3 原生版源码（备选方案，需 VS 2022 编译）
```

## 重新打包（可选）

前提：Python 3.13 + 依赖 `pywebview pythonnet==3.0.5 pystray Pillow openpyxl reportlab pyinstaller`。

```bash
cd pyapp
python -m PyInstaller remindme.spec --distpath ../dist --workpath ../build --noconfirm
```

> 注意：`pythonnet` 需锁定 3.0.5，新版 3.2.x 在 Windows 上有无障碍接口的递归 bug。

## 为什么有两个版本

- `dist\RemindMe.exe` 是**当前交付的可运行版本**（Python + WebView2，免环境）。
- `src\RemindMe\` 是最初设计的 **C# WinUI 3 原生版源码**，界面是真正的 Win11 原生 Fluent 控件，但需要 Visual Studio 2022 环境编译，无法在本机产出 exe，作为备选保留。

## 隐私

数据全部保存在 `%LOCALAPPDATA%\RemindMe\remindme.db` 与 `settings.json`，不上传、不联网。
