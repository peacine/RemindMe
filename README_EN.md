# RemindMe

[简体中文](README.md) · English

A lightweight Windows to-do and reminder tool. A single-file, portable exe — just double-click to run. No Python / .NET SDK / Visual Studio required.

To-dos, settings, and backups all stay on your machine: no account, no telemetry, no background uploads. The only network access is update checking against GitHub's version manifest / Releases, which can be turned off in Settings.

## Quick start

1. Download the latest `RemindMe.exe` from [GitHub Releases](https://github.com/peacine/RemindMe/releases/latest) and double-click it (or run `dist\RemindMe.exe` after building locally).
2. On first run the database is created under `%LOCALAPPDATA%\RemindMe\`; every change is saved to disk immediately afterwards.
3. Closing the main window minimizes it to the tray by default, and reminders keep working. Left-click the tray icon to bring the window back; the right-click menu offers "New to-do / Show main window / Exit".

> Requires the WebView2 runtime (built into Windows 11; usually already installed with Edge on Windows 10). If something goes wrong, check `%LOCALAPPDATA%\RemindMe\runtime.log`.
> WebView2 runs with software rendering by default (`--disable-gpu`, also uses less memory) to avoid blank windows on some GPUs / drivers / remote desktop sessions; to enable hardware acceleration, create `webview2_gpu.flag` under `%LOCALAPPDATA%\RemindMe\`. If the WebView2 sandbox cannot start (whole window blank and the log says the page is not ready), create `webview2_nosandbox.flag` to add `--no-sandbox`.

## Screenshot

Home page (To-dos): Today / This week / All views, four status-color cards (red / orange / green / blue), repeat badges, search, and the new to-do button.

![RemindMe home page](docs/screenshots/home.png)

## Features

### To-dos

- **Create / edit / delete**. The dialog fields are ordered Title, Notes, Repeat rule, Remind-before, then Start → End time (minute precision). Repeat comes before the time fields: once you pick Daily / Weekly / Monthly, the repeat configuration determines the time and the Time row is hidden. Repeat and Remind-before sit side by side, and start/end share one row, making the dialog about one third shorter than before. New items default to "Today 09:00 → 17:00", with the two time fields linked in both directions.
- **Time picker**: click a time box to open two columns for hour and minute. A single click writes the value (you can click hour then minute in succession); double-clicking any item confirms and closes the picker. Clicking outside or pressing Esc also confirms. WebView2 renders native `input[type=time]` popups internally, so double-click-to-confirm cannot be added there — the time box is a read-only text field with a custom-drawn picker instead.
- **Time range switcher**: Today / This week / All, with a sliding animation. Only items intersecting the selected range are shown, so items spanning across days are never missed. When saving, if the current view cannot show the new to-do (for example, one created in "Today" after 17:00 defaults to 09:00 tomorrow), the app switches to a view that can show it and shows a "Saved" toast instead of appearing unresponsive.
- **Status colors** follow progress, evaluated in this order: marked "In progress" → Overdue → Start time not yet reached → Due today → Started → Not started ("In progress" takes priority over red overdue, so the list turns green immediately after you click it in a reminder). The four colors are:
  - **Red · Overdue**: end time has passed;
  - **Orange · Due today**: ends today but not started yet, as a nudge;
  - **Green · In progress**: you clicked "In progress", or the start time has arrived;
  - **Blue · Not started**: start time is still in the future.
- **Card status cue**: all four sides keep a neutral light border, and an 8px status-colored dot before the title indicates the red / orange / green / blue status. On hover the card emits a soft **edge glow that follows the status color** (tight 1px outline + near glow + a very faint outer halo, with a small radius so the light hugs the card edge). Card action buttons (edit / complete / delete, and restore / delete in Archive) use a neutral chip background with muted icons by default, revealing their semantic blue / green / red colors only on hover to reduce visual noise and accidental clicks.
- **Drag to reorder**; double-click for a read-only detail view.

### Reminders

- **Desktop reminder window**: a separate borderless, always-on-top window in the top-right corner, independent of the main window. Its height adapts to content; if notes are long, only the notes area scrolls, capped at 82% of the available height. Its colors follow the light/dark theme (a dark card in dark mode), and all reminder-window text is translated in English mode while user-entered titles and notes are never translated. Before showing, it verifies that the reminder page actually rendered: if the page is not ready or its script fails, it reloads the reminder page and retries; if it still fails, it only falls back to a system tray notification — it never puts the reminder inside the main window and never shows an empty white window. Reminders always appear as the standalone always-on-top window in the top-right corner of the desktop. Showing activates the window normally and forces a repaint, avoiding the white first paint that hidden-created WebView2 windows can have on some machines.
- **Stay mode**: either "auto-dismiss after 10 seconds on top" or "stay on top until closed manually".
- **Draggable reminder window**: drag by its title bar; the notes area, completion input, and buttons never trigger a window drag.
- **Do-not-disturb (DND) period** with configurable start and end times, including across midnight (e.g. 22:00 → 08:00). Reminders due during the period are not shown or notified, and are all delivered after it ends; follow-ups still run once a day.
- **Merged reminders after sleep / DND**: missed reminders are combined into one summary window, where you can act on each item ("In progress" / "Done"), or "Open main window" / "Later" (snooze the whole batch by one hour without losing anything).
- **Dismissed but not handled = remind again in 1 hour**: clicking ×, pressing Esc, or the 10-second timeout all snooze by one hour instead of consuming the reminder.
- **Two actions**: In progress / Done. Clicking "In progress" cancels all remaining reminders for that item (start / end / follow-up) and the main list refreshes to green "In progress" immediately; when completing, you can enter a completion note.
- **Entering a completion note**: after clicking "Done", the top "In progress / Done" row is hidden so only "Cancel / Confirm" remains, avoiding misclicks when both buttons read "Done" in English. The completion input is cleared for every new reminder and never carries over text from the previous one. Confirming completion reliably closes the popup and it cannot be re-shown by concurrent height updates (which previously made it flip back to its initial state and require another click to dismiss).
- **Repeating items advance to the next future occurrence**: completing a daily / weekly / monthly to-do that is several days overdue moves the next occurrence forward to the nearest one after the current time instead of leaving it in the past.
- **Follow-up for items not started**: an item whose start time has passed and which was not marked "In progress" is followed up daily at 09:00, until you start or finish it. An item created with a start time already in the past triggers one follow-up immediately after saving rather than waiting for the poll. The follow-up window shows "Followed up N times", at most once per day; if a start/end reminder already fired in the same round, the follow-up silently defers instead of popping up twice. Clicking × means "not today" — it returns at 09:00 the next day.

### Archive

- Completed items move to the archive automatically, displayed as a tree by Year → Week / Month, with **the newest group at the top and expanded by default**.
- The toolbar switches globally between Week / Month grouping (with a slider animation) and supports search. After filtering by search, "Select all" only selects the currently visible results; hidden records are never batch-deleted or exported.
- **Selection only via the checkbox at the start of a row**: single- or double-clicking a row never selects it. Year and group headers also have checkboxes for select-all (with an indeterminate state). Double-click a row for a read-only detail view.
- **Toolbar**: `N selected · Select all · Clear · Delete · Export` plus the Week / Month switch. Buttons are icon + text, with no background until hover, when a light gray surface fades in; "Clear" only clears the selection and never touches data (hence not "Clear data").
- **Export**: export selected records to Excel or TXT (UTF-8 with BOM, so Excel opens it without mojibake).
- A single item can be restored to the to-do list (with confirmation) or permanently deleted.

### Data and backup

- **Automatic backup runs exactly once per hour**: one copy per hour; hours when the app was closed are made up on the next launch.
- **Backup directory** is configurable; **retention** can be 7 / 15 / 30 (default) / 90 / 180 days.
- **Expired backups are cleaned once a day**: on the first run of a day, automatic backups older than the retention period are deleted (days when the app was closed are made up within a minute after the next launch); shortening the retention triggers an immediate cleanup.
- Only files named `RemindMe备份_YYYYMMDD_HHMM.db` are cleaned; other files you placed in the directory are untouched.
- Manual backup / restore; backups use the SQLite online backup API so a consistent copy is produced even while the app is running, written to a temp file and atomically replaced. Restore validates the backup file first, backs up the current data automatically, and clears stale reminders from the UI afterwards so old reminders do not pop up again. An unwritable directory is not retried repeatedly within the same hour; turning on auto backup when the backup directory is missing prompts you to choose one first.
- Settings reads and writes are locked and atomic, so concurrent background threads updating settings never overwrite each other.
- Settings shows the last backup, next backup time, and the number of existing copies.

### App update

- **Automatic update check** (on by default): runs about 2.5 seconds after launch, then every 6 hours. When a newer version is found, the app shows a "New version vX available" toast if the main window is visible, or a tray notification when it is hidden/minimized. Can be turned off in Settings; turning it back on checks immediately.
- **Check results are brief toasts**: clicking "Check for updates" shows `Checking…` on the button and ignores repeated clicks; the result (up to date / new version vX / check failed) appears once as an auto-dismissing toast instead of a persistent status line in Settings. When an update is available, "Download & restart" and "Skip / Notify me again" appear.
- **Skip this version / Notify me again**: skipping a version persists to settings so neither automatic checks nor the panel keep nagging; "Notify me again" clears it and re-checks immediately.
- **What's New**: when installing an update, the release notes of that version are written to settings; on the next launch the app shows a one-time "Updated to vX" dialog with the release notes (user/release text is never translated), dismissed by "Got it". The Settings → About panel hides the "What's new" release notes, while check for updates / download & restart / roll back remain available.
- In Settings, "About → Check for updates" reads the latest version and compares it with the built-in version; "Download & restart" appears only when a newer version exists. The check tries the static manifest `update.json` on several mirrors in order (`cdn.jsdelivr.net` → `fastly.jsdelivr.net` → `raw.githubusercontent.com`), which does not consume the anonymous GitHub API quota and avoids 403 rate limiting from shared proxy exits; if all manifests time out or are malformed, it automatically falls back to the GitHub Releases API.
- The downloaded exe is verified by file size, PE header, and the SHA-256 provided by the GitHub asset. Replacement is performed by a separate updater after this app exits, followed by an automatic restart; to-do data is unaffected. The updater's status file distinguishes in-progress from final states, so the new version waits until the update actually finishes (success / failure) before reporting the result instead of showing it one launch cycle late.
- During an update the previous exe is kept as a versioned copy (for example `RemindMe_v0.1.6.exe`), while the new build is placed back as `RemindMe.exe` and restarted. If the new version fails to start, the updater automatically restores the old one and restarts; you can also click "Roll back" at any time (the exe directory keeps the last 5 old-version backups and also recognizes legacy `.bak_*` names).
- Downloads try the GitHub direct link first, then fall back to the GitHub API asset channel; if the network is unavailable, an error is shown and local use continues normally.
- Check results are cached in memory for 3 minutes and persisted to disk. On GitHub rate limiting (403 / 429), a missing repository, or a network failure, the last successful result is returned with a "last checked result" note instead of a vague "network failure". A cache from a different app version is discarded.
- The version number is maintained only in `pyapp/version.py`; the GitHub Release tag and the repository's root `update.json` must match it (currently `v0.1.10`) for the update check to recognize a new version. After each release, update `update.json` and purge jsDelivr's cache.

### Interface

- Fluent-style design, light/dark themes follow Windows automatically, with a uniform 10px corner radius. Simplified Chinese / English switching is supported, keeps you on the current page, and **rewrites text in place without reloading the page** (no full-page flash). The translation is reversible, so switching back to Chinese restores all original text, while user-entered titles and notes stay as typed. The language options always keep their native names (中文 / English), so "中文" is not turned into "Chinese" in English mode. In English mode, dynamically rendered status badges on to-do cards (In progress / Overdue, etc.), the archive tree, calendar, and detail dialogs are all translated.
- **A "Saved successfully" toast appears after any setting change** (top-right, fades out after 2.8s), covering theme, language, close action, reminder stay mode, DND, autostart, auto backup, retention/directory, and update switches.
- **Closing the window with "Exit" quits immediately**: the tray icon is removed and the process exits without waiting for thread shutdown or tearing down WebView2 layer by layer (which took 1–2 seconds before).
- **Custom title bar** fixed at 36px, using the same icon as the exe, with identical height in normal and maximized states.
- **Collapsible sidebar (67px icon rail)**: the blue selected background is drawn by a single pseudo-element that shrinks on the same animation curve as the sidebar, so the transition is continuous with no color jump. Expanded and collapsed states share the same left padding, so icons keep the same horizontal position while toggling; when collapsed, the icon is centered in a 43px rounded block (no tile when neither selected nor hovered). The to-do count is shown only as an inline badge while the sidebar is expanded; when collapsed, no count badge is displayed at all (it reappears once expanded).
- **Opens at 3/4 of the screen work area, centered**; resize from **all four corners and all four edges**, with a minimum of 2/3 of the work area. Edges you are not dragging stay put.
- **Remembers the last position and size**: written to `settings.json` immediately after a move or resize and restored on the next launch; after a resolution change, scaling change, or monitor removal the window is clamped back into the visible area instead of landing off-screen.
- **Maximization uses the current monitor's work area**, so a taskbar docked on any of the four sides is never covered; switching sides, resolution, or monitor is followed within 1 second.
- **Dragging a maximized window by the title bar** first restores it to a floating window, then follows the cursor.
- **The main window is never always-on-top** and is normally pushed behind other apps (checked every 250ms; if an external tool forces it into the topmost layer, that flag is cleared immediately). Only reminder windows are always-on-top by design.
- **Tray right-click menu** is a custom Fluent-style popup card (inspired by WorkBuddy): icon and to-do count at the top, then a grouped "Show main window / New to-do / Settings / Exit". Left-clicking the tray icon still opens the main window directly.

## Settings

| Section | Item | Description |
| --- | --- | --- |
| General | Run at startup | Start silently in the tray after Windows login |
| | Language | Simplified Chinese / English; switching stays on the current page; options always use each language's native name (中文 / English) |
| | On window close | Minimize to tray / Exit (Exit terminates immediately with no 1–2s delay) |
| | Reminder stay | Auto-dismiss after 10 seconds / Stay on top until closed |
| | Do-not-disturb period | Toggle + start/end times, supports crossing midnight; reminders are held and merged when it ends |
| Data | Auto backup | Once per hour |
| | Backup directory | Where automatic backups are saved; configurable |
| | Backup retention | 7 / 15 / 30 / 90 / 180 days, checked and cleaned daily |
| | Backup / Restore data | Manual backup and restore; action buttons share the same width |
| About | Automatic update check | Once after launch, then every 6 hours; shows a toast or tray notification when a new version exists |
| | Check for updates / Download & restart | Multi-mirror manifest check, verify and replace; roll back on failure |
| | Skip this version / Notify me again | Skip reminders for that version, or restore them and re-check (check results are toast-only, no persistent status or release notes in the panel) |
| | Roll back | Restore the previous old-version backup and restart (shown when a backup exists) |

> Every setting change shows a "Saved successfully" toast.

> Global hotkeys and reminder sounds have been removed, so the app no longer reserves system key combinations or plays a notification sound.

## Project structure

```
RemindMe/
├── pyapp/
│   ├── remindme_web.py       # Backend: SQLite / reminder engine / tray / backup / export / update / JS API
│   ├── version.py            # Single source of truth for the version (UI and exe properties)
│   ├── remindme.spec         # PyInstaller config (includes pywebview JS injection resources)
│   ├── icon.ico              # App and tray icon
│   └── web/
│       ├── index.html        # Main UI structure and Fluent styles
│       ├── app.js            # Main UI interaction logic
│       ├── i18n.js           # Chinese/English strings and DOM translation layer
│       ├── reminder.html     # Desktop reminder window
│       └── tray.html         # Tray right-click menu
├── tools/build_patched.py    # PyInstaller entry with a Python 3.10rc2 compatibility patch
├── docs/                     # Design documents and screenshots (screenshots/home.png)
├── TODO.md                   # Iteration notes and requirements
├── update.json               # Static update-check manifest (read from jsDelivr first, GitHub API fallback)
├── README.md                 # Chinese documentation
└── README_EN.md              # English documentation
```

> `dist/` is the local build output directory (ignored by `.gitignore`, not tracked in the repository); each new exe is published through [GitHub Releases](https://github.com/peacine/RemindMe/releases/latest).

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

Besides the app pages, `remindme.spec` also collects `webview/js` (required for pywebview to inject `window.pywebview`) and `web/i18n.js`; missing either leaves a packaged build as a static shell with all buttons dead.

A running RemindMe locks `dist\RemindMe.exe`, so build elsewhere first and replace afterwards:

```bash
python -m PyInstaller remindme.spec --distpath ../dist_new --workpath ../build_new --noconfirm --clean
```

Do not overwrite the exe directly while it is in use, and do not delete the old file (the Recycle Bin mechanism may intercept). Rename the old exe as an archive, then copy the new one in:

```bash
ren dist\RemindMe.exe RemindMe.exe.bak_20260101_000000
copy /Y ..\dist_new\RemindMe.exe ..\dist\RemindMe.exe
```

Once the new build is confirmed working, remove `RemindMe.exe.bak_*`, `dist_new\`, and `build*\`.

> If `dist_new\RemindMe.exe` already exists, PyInstaller may fail to delete it during cleanup; rename or remove it before building.
>
> Reminder positioning uses logical screen coordinates, so do not enable DPI awareness — otherwise high-DPI scaling will place reminders off-screen.

## Data and privacy

| Content | Location |
| --- | --- |
| Database | `%LOCALAPPDATA%\RemindMe\remindme.db` |
| Settings | `%LOCALAPPDATA%\RemindMe\settings.json` |
| Runtime log | `%LOCALAPPDATA%\RemindMe\runtime.log` |
| Check-result cache | `%LOCALAPPDATA%\RemindMe\update_cache.json` (fallback when rate-limited or offline) |
| Update cache | `%LOCALAPPDATA%\RemindMe\updates\` (downloaded exe and update script; the exe is removed after a successful install) |

To-dos and settings never leave your machine. The only network activity is: automatic version checks after launch and every 6 hours (can be disabled in Settings), manual "Check for updates", and downloading a new version — all limited to the `update.json` manifest mirrors (jsDelivr / raw.githubusercontent) and GitHub Releases; no to-do content or usage statistics are sent. Clicking an http(s) link in notes or completion text opens the page in your default browser.

## Known limitations

- Windows only (WebView2 and Win32 APIs are used for the tray and window snapping).
- Repeat rules support Daily / Weekly / Monthly; yearly and "every N days" are not supported yet.
- Only one instance may run at a time; a second launch reports that the app is already running.
- Updates come only from GitHub Releases; if GitHub is unreachable you must download and replace the exe manually. Data files are unaffected.
