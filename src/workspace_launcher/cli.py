"""Command-line interface for One-Click Workspace Launcher."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import TYPE_CHECKING

from .config import (
    default_profiles_dir,
    list_profiles,
    load_profile,
    save_profile,
    validate_profile_name,
    validate_safe_text,
)

if TYPE_CHECKING:
    from .win32_api import WindowBackend


def _create_backend() -> WindowBackend:
    from .win32_api import Win32Backend

    return Win32Backend()


def _cmd_launch(args: argparse.Namespace, backend: WindowBackend | None = None) -> int:
    from .engine import WorkspaceEngine

    profiles_dir = Path(args.profiles_dir) if args.profiles_dir else None
    profile, path = load_profile(args.profile, profiles_dir=profiles_dir)

    if backend is None:
        backend = _create_backend()

    mode_label = "DRY RUN" if args.dry_run else ("SNAP ONLY" if args.snap_only else "LAUNCH")
    print(f"[{mode_label}] Profile '{profile.name}' ({path})")

    engine = WorkspaceEngine(backend, log=lambda m: print(f"  {m}") if args.verbose else None)
    results = engine.launch_profile(
        profile,
        snap_only=args.snap_only,
        dry_run=args.dry_run,
        sequential=args.sequential,
    )

    had_error = False
    for res in results:
        tag = res.status.upper().ljust(8)
        print(f"  [{tag}] {res.app_name}: {res.message}")
        if res.status in {"error", "timeout"}:
            had_error = True

    return 1 if had_error else 0


def _cmd_capture(args: argparse.Namespace, backend: WindowBackend | None = None) -> int:
    from .snapshot import capture_workspace_profile

    if backend is None:
        backend = _create_backend()

    safe_name = validate_profile_name(args.name)
    profiles_dir = (
        Path(args.profiles_dir) if args.profiles_dir else default_profiles_dir()
    ).resolve()
    output_path = Path(args.output) if args.output else (profiles_dir / f"{safe_name}.json")
    if output_path.exists() and not args.force:
        print(
            f"Error: {output_path} already exists. Pass --force to overwrite.",
            file=sys.stderr,
        )
        return 1

    exclude = {p.strip() for p in args.exclude.split(",") if p.strip()} if args.exclude else None
    only = {p.strip() for p in args.only.split(",") if p.strip()} if args.only else None

    profile, monitors = capture_workspace_profile(
        backend,
        safe_name,
        description=args.description or "",
        relative=args.relative,
        include_minimized=args.include_minimized,
        exclude_processes=exclude,
        only_processes=only,
        portable_paths=not args.absolute_paths,
    )

    if not profile.apps:
        print("No capturable application windows were found.", file=sys.stderr)
        return 1

    save_profile(profile, output_path)
    print(f"Captured {len(profile.apps)} window(s) across {len(monitors)} monitor(s) -> {output_path}")
    for app in profile.apps:
        p = app.placement
        print(
            f"  - {app.name} ({app.match.process_name or '?'}) | "
            f"monitor={p.monitor} pos=({p.x}, {p.y}) size=({p.width}x{p.height}) state={p.state}"
        )
    return 0


def _cmd_list(args: argparse.Namespace) -> int:
    profiles_dir = Path(args.profiles_dir) if args.profiles_dir else default_profiles_dir()
    profiles = list_profiles(profiles_dir)
    if not profiles:
        print(f"No profiles found in {profiles_dir}")
        return 0

    print(f"Profiles in {profiles_dir}:")
    for name, path, desc in profiles:
        suffix = f" - {desc}" if desc else ""
        print(f"  * {name} ({path.name}){suffix}")
    return 0


def _cmd_monitors(_args: argparse.Namespace, backend: WindowBackend | None = None) -> int:
    if backend is None:
        backend = _create_backend()
    monitors = backend.get_monitors()
    print(f"Detected {len(monitors)} monitor(s):")
    for m in monitors:
        primary = " [PRIMARY]" if m.is_primary else ""
        print(
            f"  Monitor {m.index}{primary}: {m.device_name} | "
            f"Bounds=({m.bounds.x}, {m.bounds.y}, {m.bounds.width}x{m.bounds.height}) | "
            f"WorkArea=({m.work_area.x}, {m.work_area.y}, {m.work_area.width}x{m.work_area.height}) | "
            f"DPI={m.dpi_x} ({m.scale_percent}%)"
        )
    return 0


def _cmd_windows(args: argparse.Namespace, backend: WindowBackend | None = None) -> int:
    from .layout import find_monitor_for_rect
    from .snapshot import is_capturable_window

    if backend is None:
        backend = _create_backend()
    monitors = backend.get_monitors()
    windows = backend.list_windows(visible_only=not args.all)
    shown = 0
    for win in windows:
        if not args.all and not is_capturable_window(win, include_minimized=True):
            continue
        mon = find_monitor_for_rect(monitors, win.visible_rect) if monitors else None
        mon_idx = mon.index if mon is not None else "?"
        insets = win.frame_insets
        state = "maximized" if win.is_maximized else ("minimized" if win.is_minimized else "normal")
        print(
            f"  HWND={win.hwnd:<10} proc={win.process_name:<22} mon={mon_idx} "
            f"rect=({win.visible_rect.x}, {win.visible_rect.y}, "
            f"{win.visible_rect.width}x{win.visible_rect.height}) "
            f"insets=({insets.left},{insets.top},{insets.right},{insets.bottom}) "
            f"[{state}] title={win.title!r}"
        )
        shown += 1
    print(f"Total shown: {shown}")
    return 0


def _cmd_validate(args: argparse.Namespace, backend: WindowBackend | None = None) -> int:
    from .layout import resolve_placement_rect

    profiles_dir = Path(args.profiles_dir) if args.profiles_dir else None
    profile, path = load_profile(args.profile, profiles_dir=profiles_dir)
    print(f"Valid profile: '{profile.name}' ({path}) with {len(profile.apps)} app(s)")

    if sys.platform == "win32" or backend is not None:
        if backend is None:
            backend = _create_backend()
        monitors = backend.get_monitors()
        for app in profile.apps:
            rect = resolve_placement_rect(app.placement, monitors)
            print(
                f"  - {app.name}: ({rect.x}, {rect.y}, {rect.width}x{rect.height}) "
                f"[{app.placement.state}]"
            )
    else:
        for app in profile.apps:
            print(f"  - {app.name}: placement={app.placement.to_dict()}")
    return 0


def _cmd_shortcut(args: argparse.Namespace) -> int:
    if sys.platform != "win32":
        print("Shortcut creation is only supported on Windows.", file=sys.stderr)
        return 1

    import os
    import subprocess

    safe_profile = validate_profile_name(args.profile)
    safe_shortcut = None
    if args.shortcut_name:
        safe_shortcut = validate_safe_text(args.shortcut_name.strip(), "shortcut_name")
        if ".." in safe_shortcut or any(ch in safe_shortcut for ch in r'\/:*?"<>|'):
            raise ValueError(f"Invalid shortcut name: {args.shortcut_name!r}")

    repo_root = Path(__file__).resolve().parents[2]
    ps_script = repo_root / "scripts" / "create_shortcut.ps1"
    if not ps_script.is_file():
        print(f"Shortcut helper script not found: {ps_script}", file=sys.stderr)
        return 1

    system_root = os.environ.get("SystemRoot", r"C:\Windows")
    ps_exe = str(Path(system_root) / "System32" / "WindowsPowerShell" / "v1.0" / "powershell.exe")

    cmd = [
        ps_exe,
        "-NoProfile",
        "-ExecutionPolicy",
        "Bypass",
        "-File",
        str(ps_script),
        "-Profile",
        safe_profile,
    ]
    if safe_shortcut:
        cmd.extend(["-ShortcutName", safe_shortcut])
    if args.snap_only:
        cmd.append("-SnapOnly")

    completed = subprocess.run(cmd, shell=False, check=False)  # noqa: S603 - System32 PowerShell with validated args
    return completed.returncode


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="wslaunch",
        description="One-Click Windows Workspace Launcher via the Win32 API.",
    )
    parser.add_argument(
        "--profiles-dir",
        help="Directory containing profile JSON files (defaults to ./profiles).",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p_launch = sub.add_parser("launch", help="Launch a workspace profile and snap all windows.")
    p_launch.add_argument("profile", help="Profile name (e.g. 'gaming') or path to a .json file.")
    p_launch.add_argument(
        "--snap-only",
        action="store_true",
        help="Do not launch closed apps; only snap currently running matching windows.",
    )
    p_launch.add_argument(
        "--dry-run",
        action="store_true",
        help="Show resolved commands and target coordinates without moving or launching anything.",
    )
    p_launch.add_argument(
        "--sequential",
        action="store_true",
        help="Launch and wait for each app one by one instead of launching in parallel.",
    )
    p_launch.add_argument("-v", "--verbose", action="store_true", help="Print detailed progress logs.")

    p_cap = sub.add_parser(
        "capture",
        help="Snapshot your currently open windows & exact screen coordinates into a profile.",
    )
    p_cap.add_argument("name", help="Name of the new profile (e.g. 'evening_gaming').")
    p_cap.add_argument(
        "--relative",
        action="store_true",
        help="Save monitor-relative percentages (e.g. '50%') instead of raw pixel coordinates.",
    )
    p_cap.add_argument(
        "--include-minimized",
        action="store_true",
        help="Include minimized windows in the captured profile.",
    )
    p_cap.add_argument(
        "--exclude",
        help="Comma-separated process names to skip (e.g. 'WindowsTerminal.exe,powershell.exe').",
    )
    p_cap.add_argument(
        "--only",
        help="Comma-separated process names to include exclusively (e.g. 'Discord.exe,Spotify.exe').",
    )
    p_cap.add_argument("--description", help="Optional description for the captured profile.")
    p_cap.add_argument("-o", "--output", help="Custom output JSON path.")
    p_cap.add_argument(
        "--absolute-paths",
        action="store_true",
        help="Keep full absolute exe paths instead of portable %%LOCALAPPDATA%%/%%PROGRAMFILES%% tokens.",
    )
    p_cap.add_argument("-f", "--force", action="store_true", help="Overwrite existing profile file.")

    sub.add_parser("list", help="List available workspace profiles.")
    sub.add_parser("monitors", help="Show detected monitors, work areas, and DPI scaling.")

    p_win = sub.add_parser("windows", help="Inspect currently open windows and exact coordinates.")
    p_win.add_argument("--all", action="store_true", help="Include hidden/system/tool windows.")

    p_val = sub.add_parser("validate", help="Validate a profile JSON and preview target rects.")
    p_val.add_argument("profile", help="Profile name or path to a .json file.")

    p_sc = sub.add_parser(
        "shortcut",
        help="Create a silent one-click Windows Desktop shortcut for a profile.",
    )
    p_sc.add_argument("profile", help="Profile name to launch when double-clicked.")
    p_sc.add_argument("--shortcut-name", help="Custom label for the Desktop shortcut.")
    p_sc.add_argument(
        "--snap-only",
        action="store_true",
        help="Create a shortcut that only snaps already-open windows.",
    )

    return parser


def main(argv: list[str] | None = None, backend: WindowBackend | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    try:
        if args.command == "launch":
            return _cmd_launch(args, backend=backend)
        if args.command == "capture":
            return _cmd_capture(args, backend=backend)
        if args.command == "list":
            return _cmd_list(args)
        if args.command == "monitors":
            return _cmd_monitors(args, backend=backend)
        if args.command == "windows":
            return _cmd_windows(args, backend=backend)
        if args.command == "validate":
            return _cmd_validate(args, backend=backend)
        if args.command == "shortcut":
            return _cmd_shortcut(args)
        parser.error(f"Unknown command: {args.command}")
        return 2
    except Exception as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
