"""Workspace launch & window-snapping orchestration engine."""

from __future__ import annotations

import re
import time
from dataclasses import dataclass
from typing import Callable

from .config import expand_env_vars
from .layout import resolve_placement_rect
from .models import AppSpec, MatchSpec, MonitorInfo, Profile, Rect, WindowInfo
from .win32_api import WindowBackend

_MAX_POLL_INTERVAL = 0.5


@dataclass(slots=True)
class LaunchResult:
    """Outcome for a single application entry during a workspace launch."""

    app_name: str
    status: str  # "reused", "launched", "snapped", "dry_run", "skipped", "timeout", "error"
    hwnd: int | None = None
    target_rect: Rect | None = None
    message: str = ""


def _normalize_proc(name: str) -> str:
    n = name.strip().lower()
    return n[:-4] if n.endswith(".exe") else n


def window_matches(
    window: WindowInfo,
    spec: MatchSpec,
    *,
    pid_hint: int | None = None,
    compiled_regex: re.Pattern[str] | None = None,
) -> bool:
    """Return True if a top-level window satisfies MatchSpec criteria."""
    if not window.is_visible or window.is_cloaked:
        return False
    if window.is_tool_window and not window.is_app_window:
        return False
    if window.has_owner and not window.is_app_window:
        return False

    # Minimized windows report off-screen/tiny rects on Windows until restored
    if not window.is_minimized:
        if window.visible_rect.width < spec.min_width:
            return False
        if window.visible_rect.height < spec.min_height:
            return False

    has_explicit_criteria = any(
        (spec.process_name, spec.title_contains, spec.title_regex, spec.class_name)
    )
    if not has_explicit_criteria:
        return pid_hint is not None and window.pid == pid_hint

    if spec.process_name:
        if _normalize_proc(window.process_name) != _normalize_proc(spec.process_name):
            return False

    if spec.class_name:
        if window.class_name.lower() != spec.class_name.strip().lower():
            return False

    if spec.title_contains:
        if spec.title_contains.lower() not in window.title.lower():
            return False

    if spec.title_regex:
        pattern = compiled_regex or re.compile(spec.title_regex, flags=re.IGNORECASE)
        if not pattern.search(window.title):
            return False

    return True


def _pick_best_window(
    candidates: list[WindowInfo],
    spec: MatchSpec,
    *,
    claimed_hwnds: set[int],
    excluded_hwnds: set[int] | None = None,
    pid_hint: int | None = None,
    compiled_regex: re.Pattern[str] | None = None,
) -> WindowInfo | None:
    excluded = excluded_hwnds or set()
    best: WindowInfo | None = None
    best_key: tuple[int, int, int] = (-1, -1, -1)

    for win in candidates:
        if win.hwnd in claimed_hwnds or win.hwnd in excluded:
            continue
        if not window_matches(win, spec, pid_hint=pid_hint, compiled_regex=compiled_regex):
            continue
        key = (
            1 if (pid_hint is not None and win.pid == pid_hint) else 0,
            0 if win.is_minimized else 1,
            win.visible_rect.area,
        )
        if key > best_key:
            best = win
            best_key = key
    return best


@dataclass(slots=True)
class _PendingLaunch:
    app: AppSpec
    result_index: int
    pid: int | None
    preexisting_hwnds: set[int]
    deadline: float
    compiled_regex: re.Pattern[str] | None = None
    matched_hwnd: int | None = None
    matched_at: float | None = None


class WorkspaceEngine:
    """Coordinates launching apps, waiting for windows, and snapping them to exact coordinates."""

    def __init__(
        self,
        backend: WindowBackend,
        *,
        clock: Callable[[], float] = time.monotonic,
        sleeper: Callable[[float], None] = time.sleep,
        log: Callable[[str], None] | None = None,
    ) -> None:
        self._backend = backend
        self._clock = clock
        self._sleep = sleeper
        self._log = log or (lambda _msg: None)

    def _snap_window(
        self,
        app: AppSpec,
        hwnd: int,
        monitors: list[MonitorInfo],
        profile: Profile,
        *,
        window_hint: WindowInfo | None = None,
    ) -> Rect:
        win_info = window_hint if window_hint is not None else self._backend.get_window_info(hwnd)
        current_rect = win_info.visible_rect if win_info is not None else None
        target_rect = resolve_placement_rect(app.placement, monitors, current_rect=current_rect)
        compensate = (
            profile.compensate_borders
            if app.placement.compensate_borders is None
            else app.placement.compensate_borders
        )
        self._backend.set_window_rect(
            hwnd,
            target_rect,
            state=app.placement.state,
            always_on_top=app.placement.always_on_top,
            compensate_borders=compensate,
        )
        return target_rect

    def launch_profile(
        self,
        profile: Profile,
        *,
        snap_only: bool = False,
        dry_run: bool = False,
        sequential: bool = False,
        env: dict[str, str] | None = None,
    ) -> list[LaunchResult]:
        """Launch all enabled apps in a profile and snap their windows into place."""
        monitors = self._backend.get_monitors()
        results: list[LaunchResult] = []
        claimed_hwnds: set[int] = set()
        pending: list[_PendingLaunch] = []
        focus_targets: list[tuple[AppSpec, int]] = []

        # Avoid enumerating windows at all during dry-run; enumerate only once upfront otherwise
        initial_windows = [] if dry_run else self._backend.list_windows(visible_only=True)
        all_initial_hwnds = {w.hwnd for w in initial_windows}

        for app in profile.apps:
            if not app.enabled:
                results.append(LaunchResult(app.name, "skipped", message="Disabled in profile"))
                continue

            if dry_run:
                try:
                    expanded_cmd = expand_env_vars(app.command, env=env) if app.command else "(snap-only)"
                    target_rect = resolve_placement_rect(app.placement, monitors)
                    msg = (
                        f"Would run '{expanded_cmd}' -> "
                        f"({target_rect.x}, {target_rect.y}, {target_rect.width}x{target_rect.height}) "
                        f"[{app.placement.state}]"
                    )
                    results.append(LaunchResult(app.name, "dry_run", target_rect=target_rect, message=msg))
                except Exception as exc:
                    results.append(LaunchResult(app.name, "error", message=str(exc)))
                continue

            compiled_re = (
                re.compile(app.match.title_regex, flags=re.IGNORECASE)
                if app.match.title_regex
                else None
            )

            existing = None
            if app.reuse_existing or snap_only:
                existing = _pick_best_window(
                    initial_windows,
                    app.match,
                    claimed_hwnds=claimed_hwnds,
                    compiled_regex=compiled_re,
                )

            if existing is not None:
                claimed_hwnds.add(existing.hwnd)
                try:
                    target_rect = self._snap_window(
                        app, existing.hwnd, monitors, profile, window_hint=existing
                    )
                    status = "snapped" if snap_only else "reused"
                    msg = (
                        f"Snapped existing window '{existing.title}' -> "
                        f"({target_rect.x}, {target_rect.y}, {target_rect.width}x{target_rect.height})"
                    )
                    self._log(f"[{app.name}] {msg}")
                    results.append(
                        LaunchResult(app.name, status, hwnd=existing.hwnd, target_rect=target_rect, message=msg)
                    )
                    if app.focus:
                        focus_targets.append((app, existing.hwnd))
                except Exception as exc:
                    results.append(LaunchResult(app.name, "error", hwnd=existing.hwnd, message=str(exc)))
                continue

            if snap_only:
                results.append(
                    LaunchResult(app.name, "skipped", message="No matching open window (--snap-only)")
                )
                continue

            if not app.command.strip():
                results.append(
                    LaunchResult(app.name, "skipped", message="No command configured and window not open")
                )
                continue

            if app.launch_delay > 0:
                self._sleep(app.launch_delay)

            expanded_cmd = expand_env_vars(app.command, env=env)
            expanded_args = [expand_env_vars(a, env=env) for a in app.args]
            expanded_cwd = expand_env_vars(app.working_dir, env=env) if app.working_dir else None

            preexisting_for_app = all_initial_hwnds if not app.reuse_existing else set()
            try:
                pid = self._backend.launch_process(expanded_cmd, expanded_args, expanded_cwd)
                self._log(f"[{app.name}] Launched '{expanded_cmd}'")
            except Exception as exc:
                msg = f"Failed to launch '{expanded_cmd}': {exc}"
                self._log(f"[{app.name}] {msg}")
                results.append(LaunchResult(app.name, "error", message=msg))
                continue

            timeout = app.timeout if app.timeout is not None else profile.default_timeout
            res_idx = len(results)
            results.append(LaunchResult(app.name, "timeout", message="Waiting for window..."))
            task = _PendingLaunch(
                app=app,
                result_index=res_idx,
                pid=pid,
                preexisting_hwnds=preexisting_for_app,
                deadline=self._clock() + max(0.1, timeout),
                compiled_regex=compiled_re,
            )
            pending.append(task)

            if sequential:
                self._wait_and_snap_pending(
                    pending, results, claimed_hwnds, focus_targets, monitors, profile
                )

        if pending:
            self._wait_and_snap_pending(
                pending, results, claimed_hwnds, focus_targets, monitors, profile
            )

        for _app, hwnd in focus_targets:
            self._backend.focus_window(hwnd)

        return results

    def _wait_and_snap_pending(
        self,
        pending: list[_PendingLaunch],
        results: list[LaunchResult],
        claimed_hwnds: set[int],
        focus_targets: list[tuple[AppSpec, int]],
        monitors: list[MonitorInfo],
        profile: Profile,
    ) -> None:
        base_interval = max(0.05, profile.poll_interval)
        current_interval = base_interval

        while pending:
            now = self._clock()
            # Only enumerate Win32 windows if at least one pending task still needs an HWND
            need_scan = any(t.matched_hwnd is None for t in pending)
            windows = self._backend.list_windows(visible_only=True) if need_scan else []
            still_pending: list[_PendingLaunch] = []
            progressed = False

            for task in pending:
                if task.matched_hwnd is None:
                    win = _pick_best_window(
                        windows,
                        task.app.match,
                        claimed_hwnds=claimed_hwnds,
                        excluded_hwnds=task.preexisting_hwnds,
                        pid_hint=task.pid,
                        compiled_regex=task.compiled_regex,
                    )
                    if win is not None:
                        claimed_hwnds.add(win.hwnd)
                        task.matched_hwnd = win.hwnd
                        task.matched_at = now
                        progressed = True
                    elif now >= task.deadline:
                        timeout_s = (
                            task.app.timeout if task.app.timeout is not None else profile.default_timeout
                        )
                        msg = f"Timed out after {timeout_s:.1f}s waiting for window"
                        self._log(f"[{task.app.name}] {msg}")
                        results[task.result_index] = LaunchResult(
                            task.app.name, "timeout", message=msg
                        )
                        progressed = True
                        continue
                    else:
                        still_pending.append(task)
                        continue

                if task.matched_at is None:
                    still_pending.append(task)
                    continue
                if (now - task.matched_at) < task.app.settle_delay:
                    still_pending.append(task)
                    continue

                try:
                    target_rect = self._snap_window(task.app, task.matched_hwnd, monitors, profile)
                    msg = (
                        f"Launched and snapped -> "
                        f"({target_rect.x}, {target_rect.y}, {target_rect.width}x{target_rect.height})"
                    )
                    self._log(f"[{task.app.name}] {msg}")
                    results[task.result_index] = LaunchResult(
                        task.app.name,
                        "launched",
                        hwnd=task.matched_hwnd,
                        target_rect=target_rect,
                        message=msg,
                    )
                    if task.app.focus:
                        focus_targets.append((task.app, task.matched_hwnd))
                    progressed = True
                except Exception as exc:
                    results[task.result_index] = LaunchResult(
                        task.app.name, "error", hwnd=task.matched_hwnd, message=str(exc)
                    )
                    progressed = True

            pending[:] = still_pending
            if pending:
                # Adaptive backoff: stay crisp when settling/making progress, sleep longer while waiting on slow launchers
                if progressed or any(t.matched_hwnd is not None for t in pending):
                    current_interval = base_interval
                else:
                    current_interval = min(_MAX_POLL_INTERVAL, current_interval * 1.25)
                self._sleep(current_interval)
