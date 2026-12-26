# RemindMe

[简体中文](README.md) · English

A lightweight Windows to-do and reminder tool. A single-file, portable exe — just double-click to run.

To-dos, settings, and backups all stay on your machine: no account, no telemetry, no background uploads. The only network access is update checking against GitHub, which can be turned off in Settings.

![RemindMe home page](docs/screenshots/home.png)

## Quick start

1. Download the latest `RemindMe.exe` from [GitHub Releases](https://github.com/peacine/RemindMe/releases/latest) and double-click it;
2. On first run the database is created under `%LOCALAPPDATA%\RemindMe\`; every change is saved to disk immediately afterwards;
3. Closing the main window minimizes it to the tray by default, and reminders keep working. Left-click the tray icon to bring the window back; the right-click menu offers "New to-do / Show main window / Exit".

Requires the WebView2 runtime (built into Windows 11; usually installed with Edge on Windows 10). If something goes wrong, check `%LOCALAPPDATA%\RemindMe\runtime.log`.

## Highlights

**To-dos**
- Create / edit / delete, with notes, daily / weekly / monthly repeat, and remind-before; start and end times are minute-precise
- Today / This week / All views; items spanning multiple days are never missed
- Four status colors: red overdue / orange due today / green in progress / blue not started
- Drag to reorder; double-click for a read-only detail view, with long text and URLs wrapped automatically

**Reminders**
- A standalone always-on-top window in the top-right corner of the desktop; height adapts to content and it can be dragged; its appearance follows the main window's theme and background style (Plain / Frosted)
- "In progress / Done" actions with an optional completion note; dismissing without handling reminds you again in 1 hour
- Do-not-disturb period (can cross midnight); reminders are held and merged when it ends
- Reminders missed during sleep are combined into one summary window — handle them one by one or snooze the whole batch
- Items not started get one follow-up per day at 09:00

**Archive**
- Completed items are archived automatically as a Year → Week / Month tree, newest group on top
- Row checkboxes with select-all per year / group, plus search filtering
- Export selected records to Excel or TXT; single items can be restored or permanently deleted

**Data and backup**
- Automatic backup once per hour, kept for 7 / 15 / 30 / 90 / 180 days with daily cleanup of expired copies
- Configurable backup directory, plus manual backup and restore; backups stay consistent even while the app is running

**App update**
- Checks once after launch and then every 6 hours; a new version shows a toast or tray notification
- "Download & restart" replaces the exe and restarts, keeping the old version as a versioned copy and rolling back automatically on failure
- Supports "Skip this version" and manual "Roll back"

**Interface**
- Fluent-style design, light/dark themes follow Windows, uniform 10px corner radius
- Background can be Plain or Frosted (a clean solid surface / a soft, finely frosted texture)
- Simplified Chinese / English switching in place, without reloading the page
- Collapsible sidebar; the window remembers its last position and size and can be resized from all edges and corners
- Maximize / restore uses the system-native window scaling animation, keeping the custom title bar and rounded corners
- Custom title bar and tray right-click menu
- Lean memory footprint: the main window, reminder window and tray menu share one renderer process, and the GPU process is merged under software rendering

## Settings

| Section | Items |
| --- | --- |
| Appearance | Theme (Follow system / Light / Dark), Background (Plain / Frosted) |
| General | Run at startup, Language, On window close (Minimize to tray / Exit), Reminder stay, Do-not-disturb period |
| Data | Auto backup, Backup directory, Backup retention, Backup / Restore data |
| About | Automatic update check, Check for updates / Download & restart, Skip this version, Roll back |

## Project structure

```
RemindMe/
├── pyapp/
│   ├── remindme_web.py       # Backend: SQLite / reminder engine / tray / backup / export / update / JS API
│   ├── version.py            # Single source of truth for the version
│   ├── remindme.spec         # PyInstaller config
│   ├── icon.ico              # App and tray icon
│   └── web/                  # index.html / app.js / i18n.js / reminder.html / tray.html
├── tools/build_patched.py    # PyInstaller entry
├── docs/                     # Design documents and screenshots
├── update.json               # Static update-check manifest
├── README.md                 # Chinese documentation
└── README_EN.md              # English documentation
```

`dist/` is the local build output directory (ignored by `.gitignore`); each new exe is published through [GitHub Releases](https://github.com/peacine/RemindMe/releases/latest).

## Run from source

```bash
pip install pywebview pythonnet pystray Pillow openpyxl
cd pyapp
python remindme_web.py
```

Tested with Python 3.13 + pywebview 6.2.1.

## Rebuild

```bash
cd pyapp
python ../tools/build_patched.py remindme.spec --distpath ../dist --workpath ../build --noconfirm --clean
```

A running RemindMe locks `dist\RemindMe.exe`, so build into `../dist_new` first, then rename the old exe as an archive and copy the new one in.

## Data and privacy

| Content | Location |
| --- | --- |
| Database | `%LOCALAPPDATA%\RemindMe\remindme.db` |
| Settings | `%LOCALAPPDATA%\RemindMe\settings.json` |
| Runtime log | `%LOCALAPPDATA%\RemindMe\runtime.log` |
| Update cache | `%LOCALAPPDATA%\RemindMe\updates\` |

To-dos and settings never leave your machine. The only network activity is automatic / manual update checks and downloading a new version, limited to the `update.json` mirrors and GitHub Releases; no to-do content or usage statistics are sent.

## Known limitations

- Windows only (WebView2 and Win32 APIs are used for the tray and window snapping).
- Repeat rules support Daily / Weekly / Monthly; yearly and "every N days" are not supported yet.
- Only one instance may run at a time.
- Updates come only from GitHub Releases; if GitHub is unreachable you must download and replace the exe manually. Data files are unaffected.
