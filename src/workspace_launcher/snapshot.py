"""Auto-snapshot engine: captures currently open desktop windows into a reusable profile."""

from __future__ import annotations

import os
from datetime import datetime
from pathlib import Path

from .layout import find_monitor_for_rect, rect_to_relative_percentages
from .models import AppSpec, MatchSpec, MonitorInfo, PlacementSpec, Profile, WindowInfo
from .win32_api import WindowBackend

# Windows shell / system classes that should never be captured as workspace apps.
IGNORED_CLASS_NAMES = {
    "progman",
    "workerw",
    "shell_traywnd",
    "shell_secondarytraywnd",
    "windows.ui.core.corewindow",
    "applicationframewindow",  # handled only if it has a real title/process below
    "dv2controlhost",
    "msgrimewindow",
    "ime",
    "tasklistthumbnailwnd",
}

IGNORED_PROCESS_NAMES = {
    "textinputhost.exe",
    "shellexperiencehost.exe",
    "startmenuexperiencehost.exe",
    "searchhost.exe",
    "lockapp.exe",
    "nvidia overlay.exe",
}

# Known apps whose running process differs from their updater/launcher executable.
KNOWN_LAUNCHER_HINTS: dict[str, tuple[str, list[str]]] = {
    "discord.exe": (r"%LOCALAPPDATA%\Discord\Update.exe", ["--processStart", "Discord.exe"]),
    "discordptb.exe": (r"%LOCALAPPDATA%\DiscordPTB\Update.exe", ["--processStart", "DiscordPTB.exe"]),
    "discordcanary.exe": (
        r"%LOCALAPPDATA%\DiscordCanary\Update.exe",
        ["--processStart", "DiscordCanary.exe"],
    ),
}


def is_capturable_window(
    window: WindowInfo,
    *,
    include_minimized: bool = False,
    min_width: int = 150,
    min_height: int = 100,
) -> bool:
    """Return True if a window looks like a real top-level user application window."""
    if not window.is_visible:
        return False
    if window.is_cloaked:
        return False
    if window.is_minimized and not include_minimized:
        return False
    if not window.title.strip():
        return False
    if window.is_tool_window and not window.is_app_window:
        return False
    if window.has_owner and not window.is_app_window:
        return False

    cls_lower = window.class_name.lower()
    if cls_lower in IGNORED_CLASS_NAMES and cls_lower != "applicationframewindow":
        return False

    proc_lower = window.process_name.lower()
    if proc_lower in IGNORED_PROCESS_NAMES:
        return False

    # Skip zero/tiny helper windows (unless minimized and explicitly included)
    if not window.is_minimized:
        if window.visible_rect.width < min_width or window.visible_rect.height < min_height:
            return False

    return True


def _abbreviate_windows_path(exe_path: str, env: dict[str, str] | None = None) -> str:
    """Replace common Windows user directories with portable %ENV% tokens when possible."""
    if not exe_path:
        return ""
    mapping = env if env is not None else os.environ
    # Check most specific prefixes first
    candidates = ("LOCALAPPDATA", "APPDATA", "USERPROFILE", "PROGRAMFILES(X86)", "PROGRAMFILES")
    norm_path = exe_path.replace("/", "\\")
    norm_lower = norm_path.lower()
    for var in candidates:
        val = mapping.get(var)
        if not val:
            continue
        val_norm = val.replace("/", "\\").rstrip("\\")
        if not val_norm:
            continue
        if norm_lower.startswith(val_norm.lower() + "\\"):
            remainder = norm_path[len(val_norm) :]
            return f"%{var}%{remainder}"
    return exe_path


def _friendly_app_name(window: WindowInfo) -> str:
    if window.process_name:
        stem = Path(window.process_name).stem
        if stem:
            return stem.capitalize() if stem.islower() else stem
    return window.title[:40].strip() or "Application"


def capture_workspace_profile(
    backend: WindowBackend,
    profile_name: str,
    *,
    description: str = "",
    relative: bool = False,
    include_minimized: bool = False,
    exclude_processes: set[str] | None = None,
    only_processes: set[str] | None = None,
    portable_paths: bool = True,
    env: dict[str, str] | None = None,
) -> tuple[Profile, list[MonitorInfo]]:
    """Inspect open windows across all monitors and build a Profile."""
    monitors = backend.get_monitors()
    windows = backend.list_windows(visible_only=True)

    excluded = {p.lower() for p in (exclude_processes or set())}
    included = {p.lower() for p in (only_processes or set())}

    # Count occurrences per process so duplicate browser/terminal windows can add title hints
    capturable: list[WindowInfo] = []
    for win in windows:
        if not is_capturable_window(win, include_minimized=include_minimized):
            continue
        proc_lower = win.process_name.lower()
        if excluded and proc_lower in excluded:
            continue
        if included and proc_lower not in included:
            continue
        capturable.append(win)

    proc_counts: dict[str, int] = {}
    for win in capturable:
        key = win.process_name.lower()
        proc_counts[key] = proc_counts.get(key, 0) + 1

    apps: list[AppSpec] = []
    seen_names: dict[str, int] = {}

    for win in capturable:
        mon = find_monitor_for_rect(monitors, win.visible_rect)
        proc_lower = win.process_name.lower()

        if proc_lower in KNOWN_LAUNCHER_HINTS:
            command, args = KNOWN_LAUNCHER_HINTS[proc_lower]
            args = list(args)
        else:
            command = _abbreviate_windows_path(win.exe_path, env=env) if portable_paths else win.exe_path
            args = []

        base_name = _friendly_app_name(win)
        seen_names[base_name] = seen_names.get(base_name, 0) + 1
        app_name = (
            base_name if seen_names[base_name] == 1 else f"{base_name} #{seen_names[base_name]}"
        )

        # If multiple windows share the same process, keep a title_contains hint to tell them apart
        title_hint = None
        if proc_counts.get(proc_lower, 0) > 1 and win.title:
            title_hint = win.title[:60]

        match = MatchSpec(
            process_name=win.process_name or None,
            title_contains=title_hint,
        )

        state = "normal"
        if win.is_maximized:
            state = "maximized"
        elif win.is_minimized:
            state = "minimized"

        if relative:
            pct = rect_to_relative_percentages(win.visible_rect, mon)
            placement = PlacementSpec(
                monitor=mon.index,
                x=pct["x"],
                y=pct["y"],
                width=pct["width"],
                height=pct["height"],
                relative=True,
                state=state,
            )
        else:
            placement = PlacementSpec(
                monitor=mon.index,
                x=win.visible_rect.x,
                y=win.visible_rect.y,
                width=win.visible_rect.width,
                height=win.visible_rect.height,
                state=state,
            )

        apps.append(
            AppSpec(
                name=app_name,
                command=command,
                args=args,
                match=match,
                placement=placement,
                reuse_existing=proc_counts.get(proc_lower, 0) == 1,
            )
        )

    final_desc = description or f"Captured workspace snapshot ({datetime.now().strftime('%Y-%m-%d %H:%M')})"
    profile = Profile(name=profile_name, description=final_desc, apps=apps)
    return profile, monitors
