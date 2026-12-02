# One-Click Workspace Launcher (Windows API)

Launch your exact daily routine (Discord, browser, music, game client, dev tools) with a single click and snap every window to exact screen coordinates using the native Windows API (`user32.dll`, `dwmapi.dll`, `kernel32.dll`, `shcore.dll`) — **zero third-party pip packages required**.

## Key Features

- **Pure Python 3.10+ (`ctypes`)**: Zero third-party dependencies (~45 KB package source), `slots=True` dataclasses, lazy CLI imports, and no `.pyc`/`__pycache__` disk writes (`-B` / `sys.dont_write_bytecode`).
- **Low-Overhead Win32 Polling**: Filters hidden/cloaked/tool windows inside `EnumWindows` before opening process handles, caches `PID -> exe` paths, reuses `ctypes` buffers, and uses adaptive poll backoff.
- **Auto-Snapshot Mode (`capture`)**: Arrange your apps the way you like them once, run one command, and automatically generate a ready-to-use profile with exact coordinates.
- **Multi-Monitor & Mixed-DPI Aware**: Uses `SetProcessDpiAwarenessContext(PER_MONITOR_AWARE_V2)` and two-pass `SetWindowPos` so windows land cleanly even across mixed 4K/1080p scaling or negative left-of-primary coordinates.
- **DWM Invisible-Border Compensation**: Reads `DWMWA_EXTENDED_FRAME_BOUNDS` so Windows 10/11's ~7px invisible drop-shadow borders don't leave awkward gaps between snapped windows.
- **Multiple Profiles & One-Click Desktop Shortcuts**: Create silent Desktop/Taskbar shortcuts (`wscript.exe` + `pythonw.exe`) that launch your routine with zero flashing terminal window.
- **Smart Window Handling**: Reuses already-open windows (even minimized ones), handles updater-style apps like Discord (`Update.exe` -> `Discord.exe`), supports `--snap-only` to re-tile open windows, and launches in parallel.

---

## Quick Start (Windows)

### 1. Capture Your Current Layout Automatically (Fastest Way)

Open your routine apps (Discord, Chrome, Spotify, Steam, etc.) and arrange them exactly where you want them across your monitors. Then run:

```powershell
python launcher.py capture gaming
```

Want resolution-independent monitor percentages (`50%`, `100%`) instead of raw pixels?

```powershell
python launcher.py capture gaming --relative --force
```

Useful capture filters:

```powershell
# Skip terminal windows when capturing
python launcher.py capture gaming --exclude WindowsTerminal.exe,powershell.exe --force

# Capture only specific apps
python launcher.py capture gaming --only Discord.exe,chrome.exe,Spotify.exe,steamwebhelper.exe --force
```

### 2. Launch Your Workspace

```powershell
# Launch missing apps and snap everything into place
python launcher.py launch gaming

# Re-snap currently open windows without launching anything new
python launcher.py launch gaming --snap-only

# Preview resolved commands & exact pixel rects without moving anything
python launcher.py launch gaming --dry-run
```

### 3. Create a Silent One-Click Desktop Shortcut

```powershell
python launcher.py shortcut gaming
```

Or create a second shortcut that only re-snaps already-open windows:

```powershell
python launcher.py shortcut gaming --snap-only --shortcut-name "Snap Gaming"
```

You can pin the created `.lnk` shortcut to your Windows Taskbar or assign a global hotkey (`Right-click -> Properties -> Shortcut key`, e.g., `Ctrl+Alt+G`).

---

## Handy Inspection Commands

```powershell
# List all saved profiles
python launcher.py list

# Show every monitor's index, bounds, work area, and DPI scaling
python launcher.py monitors

# Show all open windows, process names, exact visual rects, and DWM frame insets
python launcher.py windows

# Validate a profile JSON and preview its computed pixel coordinates
python launcher.py validate gaming
```

---

## Profile JSON Reference

Profiles live in `profiles/<name>.json`. You can position each window in **three ways**:

### 1. Exact Pixel Coordinates (Absolute or Negative Multi-Monitor)
```json
"placement": {
  "x": -2560,
  "y": 0,
  "width": 1280,
  "height": 1400
}
```

### 2. Monitor-Relative Percentages (Adapts to Resolution & Respects Taskbar)
```json
"placement": {
  "monitor": 0,
  "x": "33.33%",
  "y": "0%",
  "width": "66.67%",
  "height": "60%",
  "relative": true
}
```

### 3. Built-In Snap Presets
```json
"placement": {
  "monitor": 1,
  "snap": "left-third",
  "state": "normal"
}
```

Supported `snap` presets:
`full`, `left`, `right`, `top`, `bottom`, `top-left`, `top-right`, `bottom-left`, `bottom-right`, `left-third`, `center-third`, `right-third`, `left-two-thirds`, `right-two-thirds`, `center`.

### App Entry Options

| Field | Default | Description |
|---|---|---|
| `name` | required | Display name shown in logs |
| `command` | `""` | `.exe` path (supports `%LOCALAPPDATA%`, `%APPDATA%`, `%PROGRAMFILES%`), App Path name (`chrome`), `.lnk`, or URI (`steam://open/main`, `spotify:`) |
| `args` | `[]` | Command-line arguments |
| `working_dir` | `null` | Optional working directory |
| `match.process_name` | auto from `.exe` | Process name to find (e.g. `Discord.exe`) |
| `match.title_contains` | `null` | Case-insensitive window title substring |
| `match.title_regex` | `null` | Case-insensitive regex matched against window title |
| `match.class_name` | `null` | Win32 window class name |
| `placement.monitor` | primary (`0`) | Monitor index (`0`, `1`), `"primary"`, or device name (`\\\\.\\DISPLAY2`) |
| `placement.state` | `"normal"` | `"normal"`, `"maximized"`, or `"minimized"` |
| `placement.always_on_top` | `null` | `true` to pin on top, `false` to unpin |
| `placement.use_full_monitor` | `false` | `true` to ignore taskbar area (`rcMonitor` instead of `rcWork`) |
| `reuse_existing` | `true` | Reuse and snap an existing matching window instead of launching a duplicate |
| `settle_delay` | `0.35` | Seconds to wait after a new window appears before snapping (helps Electron/CEF apps like Discord & Spotify) |
| `timeout` | `20.0` | Max seconds to wait for a launched app's window |
| `focus` | `false` | Bring this window to the foreground at the end of the launch |

---

## Optional Editable Install (`wslaunch` command)

If you want to invoke `wslaunch` from any folder:

```powershell
pip install -e .
wslaunch launch gaming
```

## Running Tests

The core layout, config, snapshot, and launch orchestration logic is verified with a mock Win32 backend so tests run anywhere:

```bash
python3 -m unittest discover -s tests -v
```
