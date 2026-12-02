"""Deterministic in-memory WindowBackend mock for testing without Windows."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Callable

from workspace_launcher.layout import apply_border_compensation, sort_monitors
from workspace_launcher.models import FrameInsets, MonitorInfo, Rect, WindowInfo
from workspace_launcher.win32_api import WindowBackend


@dataclass
class SnapCall:
    hwnd: int
    target_visual_rect: Rect
    applied_raw_rect: Rect
    state: str
    always_on_top: bool | None
    compensate_borders: bool


@dataclass
class LaunchCall:
    command: str
    args: list[str]
    working_dir: str | None


class MockWindowBackend(WindowBackend):
    """Simulates multi-monitor Windows behavior including DWM borders and delayed app spawns."""

    def __init__(
        self,
        monitors: list[MonitorInfo] | None = None,
        windows: list[WindowInfo] | None = None,
        on_launch: Callable[[str, list[str], str | None, MockWindowBackend], int | None] | None = None,
    ) -> None:
        self.monitors = sort_monitors(
            monitors
            or [
                MonitorInfo(
                    index=0,
                    device_name=r"\\.\DISPLAY1",
                    is_primary=True,
                    bounds=Rect(0, 0, 1920, 1080),
                    work_area=Rect(0, 0, 1920, 1040),
                    dpi_x=96,
                    dpi_y=96,
                ),
                MonitorInfo(
                    index=1,
                    device_name=r"\\.\DISPLAY2",
                    is_primary=False,
                    bounds=Rect(-2560, 0, 0, 1440),
                    work_area=Rect(-2560, 0, 0, 1400),
                    dpi_x=144,
                    dpi_y=144,
                ),
            ]
        )
        self.windows: dict[int, WindowInfo] = {w.hwnd: w for w in (windows or [])}
        self._on_launch = on_launch
        self.dpi_enabled = False
        self.snap_calls: list[SnapCall] = []
        self.launch_calls: list[LaunchCall] = []
        self.focused_hwnds: list[int] = []
        self.list_windows_calls = 0
        self.scheduled_spawns: list[tuple[int, WindowInfo]] = []

    def enable_dpi_awareness(self) -> None:
        self.dpi_enabled = True

    def get_monitors(self) -> list[MonitorInfo]:
        return list(self.monitors)

    def schedule_window_on_poll(self, poll_number: int, window: WindowInfo) -> None:
        self.scheduled_spawns.append((poll_number, window))

    def list_windows(self, *, visible_only: bool = True) -> list[WindowInfo]:
        self.list_windows_calls += 1
        remaining: list[tuple[int, WindowInfo]] = []
        for poll_num, win in self.scheduled_spawns:
            if self.list_windows_calls >= poll_num:
                self.windows[win.hwnd] = win
            else:
                remaining.append((poll_num, win))
        self.scheduled_spawns = remaining
        all_wins = list(self.windows.values())
        if visible_only:
            return [
                w
                for w in all_wins
                if w.is_visible
                and not w.is_cloaked
                and (w.is_app_window or (not w.is_tool_window and not w.has_owner))
            ]
        return all_wins

    def get_window_info(self, hwnd: int) -> WindowInfo | None:
        return self.windows.get(hwnd)

    def set_window_rect(
        self,
        hwnd: int,
        target_visual_rect: Rect,
        *,
        state: str = "normal",
        always_on_top: bool | None = None,
        compensate_borders: bool = True,
    ) -> bool:
        win = self.windows.get(hwnd)
        if win is None:
            return False

        insets = win.frame_insets if compensate_borders else FrameInsets()
        applied_raw = apply_border_compensation(target_visual_rect, insets)
        self.snap_calls.append(
            SnapCall(
                hwnd=hwnd,
                target_visual_rect=target_visual_rect,
                applied_raw_rect=applied_raw,
                state=state,
                always_on_top=always_on_top,
                compensate_borders=compensate_borders,
            )
        )
        self.windows[hwnd] = WindowInfo(
            hwnd=win.hwnd,
            title=win.title,
            class_name=win.class_name,
            pid=win.pid,
            process_name=win.process_name,
            exe_path=win.exe_path,
            rect=applied_raw,
            visible_rect=target_visual_rect,
            is_visible=True,
            is_minimized=(state == "minimized"),
            is_maximized=(state == "maximized"),
            is_cloaked=win.is_cloaked,
            is_tool_window=win.is_tool_window,
            has_owner=win.has_owner,
            is_app_window=win.is_app_window,
        )
        return True

    def focus_window(self, hwnd: int) -> bool:
        if hwnd not in self.windows:
            return False
        self.focused_hwnds.append(hwnd)
        return True

    def launch_process(
        self,
        command: str,
        args: list[str] | None = None,
        working_dir: str | None = None,
    ) -> int | None:
        call = LaunchCall(command=command, args=list(args or []), working_dir=working_dir)
        self.launch_calls.append(call)
        if self._on_launch is not None:
            return self._on_launch(call.command, call.args, call.working_dir, self)
        return 1000 + len(self.launch_calls)
