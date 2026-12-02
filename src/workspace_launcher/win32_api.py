"""Win32 API wrapper using pure Python ctypes (zero third-party dependencies).

Optimized for minimal CPU, memory, and Win32 kernel handle overhead:
- Per-Monitor DPI Awareness v2 initialization
- Early filtering inside EnumWindows (skips hidden/cloaked/tool windows before OpenProcess)
- Bounded PID -> executable path cache + reusable ctypes buffers
- DWM extended frame bounds compensation & two-pass cross-DPI positioning
"""

from __future__ import annotations

import abc
import ctypes
import os
import subprocess
import sys
from pathlib import Path
from typing import Any

from .layout import apply_border_compensation, sort_monitors
from .models import FrameInsets, MonitorInfo, Rect, WindowInfo


# Win32 constants
SW_SHOW = 5
SW_MINIMIZE = 6
SW_MAXIMIZE = 3
SW_RESTORE = 9

GW_OWNER = 4
GWL_EXSTYLE = -20
WS_EX_TOOLWINDOW = 0x00000080
WS_EX_APPWINDOW = 0x00040000

SWP_NOZORDER = 0x0004
SWP_NOACTIVATE = 0x0010
SWP_SHOWWINDOW = 0x0040

MONITORINFOF_PRIMARY = 0x00000001
MDT_EFFECTIVE_DPI = 0

DWMWA_EXTENDED_FRAME_BOUNDS = 9
DWMWA_CLOAKED = 14

PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
DETACHED_PROCESS = 0x00000008
CREATE_NEW_PROCESS_GROUP = 0x00000200

_PID_CACHE_MAX = 256


class WindowBackend(abc.ABC):
    """Abstract interface for window & monitor operations (enables deterministic testing)."""

    @abc.abstractmethod
    def enable_dpi_awareness(self) -> None:
        """Enable Per-Monitor DPI Awareness v2 so coordinates are physical pixels."""

    @abc.abstractmethod
    def get_monitors(self) -> list[MonitorInfo]:
        """Enumerate all active displays sorted with primary at index 0."""

    @abc.abstractmethod
    def list_windows(self, *, visible_only: bool = True) -> list[WindowInfo]:
        """Enumerate top-level windows (defaults to visible non-cloaked app windows)."""

    @abc.abstractmethod
    def get_window_info(self, hwnd: int) -> WindowInfo | None:
        """Fetch fresh geometry and state for a specific window handle."""

    @abc.abstractmethod
    def set_window_rect(
        self,
        hwnd: int,
        target_visual_rect: Rect,
        *,
        state: str = "normal",
        always_on_top: bool | None = None,
        compensate_borders: bool = True,
    ) -> bool:
        """Move and resize a window to exact visual screen coordinates."""

    @abc.abstractmethod
    def focus_window(self, hwnd: int) -> bool:
        """Bring a window to the foreground."""

    @abc.abstractmethod
    def launch_process(
        self,
        command: str,
        args: list[str] | None = None,
        working_dir: str | None = None,
    ) -> int | None:
        """Launch an application executable, shortcut, or URI protocol. Returns PID if available."""


class Win32Backend(WindowBackend):
    """Native Windows implementation backed by user32, dwmapi, kernel32, and shcore."""

    def __init__(self) -> None:
        if sys.platform != "win32":
            raise RuntimeError(
                "Win32Backend requires Windows. Run on Windows or pass a mock backend for tests."
            )

        from ctypes import wintypes

        self._wintypes = wintypes
        self._user32 = ctypes.WinDLL("user32", use_last_error=True)
        self._kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        self._dwmapi = self._try_load_dll("dwmapi")
        self._shcore = self._try_load_dll("shcore")
        self._shell32 = self._try_load_dll("shell32")

        # Reusable buffers & bounded PID->path cache avoid repeated allocations/syscalls during polling
        self._class_buf = ctypes.create_unicode_buffer(128)
        self._path_buf = ctypes.create_unicode_buffer(512)
        self._rect_buf = wintypes.RECT()
        self._dword_buf = wintypes.DWORD(0)
        self._pid_path_cache: dict[int, str] = {}

        self._setup_signatures()
        self.enable_dpi_awareness()

    @staticmethod
    def _try_load_dll(name: str) -> Any | None:
        try:
            return ctypes.WinDLL(name, use_last_error=True)
        except OSError:
            return None

    def _setup_signatures(self) -> None:
        wt = self._wintypes
        u32 = self._user32
        k32 = self._kernel32

        class MONITORINFOEXW(ctypes.Structure):
            _fields_ = [
                ("cbSize", wt.DWORD),
                ("rcMonitor", wt.RECT),
                ("rcWork", wt.RECT),
                ("dwFlags", wt.DWORD),
                ("szDevice", ctypes.c_wchar * 32),
            ]

        self._MONITORINFOEXW = MONITORINFOEXW

        if hasattr(u32, "SetProcessDpiAwarenessContext"):
            u32.SetProcessDpiAwarenessContext.argtypes = [ctypes.c_void_p]
            u32.SetProcessDpiAwarenessContext.restype = wt.BOOL
        if hasattr(u32, "SetProcessDPIAware"):
            u32.SetProcessDPIAware.argtypes = []
            u32.SetProcessDPIAware.restype = wt.BOOL

        self._MONITORENUMPROC = ctypes.WINFUNCTYPE(
            wt.BOOL, wt.HMONITOR, wt.HDC, ctypes.POINTER(wt.RECT), wt.LPARAM
        )
        u32.EnumDisplayMonitors.argtypes = [
            wt.HDC,
            ctypes.POINTER(wt.RECT),
            self._MONITORENUMPROC,
            wt.LPARAM,
        ]
        u32.EnumDisplayMonitors.restype = wt.BOOL

        u32.GetMonitorInfoW.argtypes = [wt.HMONITOR, ctypes.POINTER(MONITORINFOEXW)]
        u32.GetMonitorInfoW.restype = wt.BOOL

        self._WNDENUMPROC = ctypes.WINFUNCTYPE(wt.BOOL, wt.HWND, wt.LPARAM)
        u32.EnumWindows.argtypes = [self._WNDENUMPROC, wt.LPARAM]
        u32.EnumWindows.restype = wt.BOOL

        u32.IsWindow.argtypes = [wt.HWND]
        u32.IsWindow.restype = wt.BOOL
        u32.IsWindowVisible.argtypes = [wt.HWND]
        u32.IsWindowVisible.restype = wt.BOOL
        u32.IsIconic.argtypes = [wt.HWND]
        u32.IsIconic.restype = wt.BOOL
        u32.IsZoomed.argtypes = [wt.HWND]
        u32.IsZoomed.restype = wt.BOOL

        u32.GetWindowTextLengthW.argtypes = [wt.HWND]
        u32.GetWindowTextLengthW.restype = ctypes.c_int
        u32.GetWindowTextW.argtypes = [wt.HWND, wt.LPWSTR, ctypes.c_int]
        u32.GetWindowTextW.restype = ctypes.c_int

        u32.GetClassNameW.argtypes = [wt.HWND, wt.LPWSTR, ctypes.c_int]
        u32.GetClassNameW.restype = ctypes.c_int

        u32.GetWindowRect.argtypes = [wt.HWND, ctypes.POINTER(wt.RECT)]
        u32.GetWindowRect.restype = wt.BOOL

        u32.GetWindow.argtypes = [wt.HWND, wt.UINT]
        u32.GetWindow.restype = wt.HWND

        if hasattr(u32, "GetWindowLongPtrW"):
            self._get_window_long = u32.GetWindowLongPtrW
            self._get_window_long.argtypes = [wt.HWND, ctypes.c_int]
            self._get_window_long.restype = ctypes.c_ssize_t
        else:
            self._get_window_long = u32.GetWindowLongW
            self._get_window_long.argtypes = [wt.HWND, ctypes.c_int]
            self._get_window_long.restype = wt.LONG

        u32.GetWindowThreadProcessId.argtypes = [wt.HWND, ctypes.POINTER(wt.DWORD)]
        u32.GetWindowThreadProcessId.restype = wt.DWORD

        u32.ShowWindow.argtypes = [wt.HWND, ctypes.c_int]
        u32.ShowWindow.restype = wt.BOOL

        u32.SetWindowPos.argtypes = [
            wt.HWND,
            ctypes.c_void_p,
            ctypes.c_int,
            ctypes.c_int,
            ctypes.c_int,
            ctypes.c_int,
            wt.UINT,
        ]
        u32.SetWindowPos.restype = wt.BOOL

        u32.BringWindowToTop.argtypes = [wt.HWND]
        u32.BringWindowToTop.restype = wt.BOOL

        u32.SetForegroundWindow.argtypes = [wt.HWND]
        u32.SetForegroundWindow.restype = wt.BOOL

        k32.OpenProcess.argtypes = [wt.DWORD, wt.BOOL, wt.DWORD]
        k32.OpenProcess.restype = wt.HANDLE

        k32.QueryFullProcessImageNameW.argtypes = [
            wt.HANDLE,
            wt.DWORD,
            wt.LPWSTR,
            ctypes.POINTER(wt.DWORD),
        ]
        k32.QueryFullProcessImageNameW.restype = wt.BOOL

        k32.CloseHandle.argtypes = [wt.HANDLE]
        k32.CloseHandle.restype = wt.BOOL

        if self._dwmapi is not None:
            self._dwmapi.DwmGetWindowAttribute.argtypes = [
                wt.HWND,
                wt.DWORD,
                ctypes.c_void_p,
                wt.DWORD,
            ]
            self._dwmapi.DwmGetWindowAttribute.restype = ctypes.c_long

        if self._shcore is not None:
            if hasattr(self._shcore, "SetProcessDpiAwareness"):
                self._shcore.SetProcessDpiAwareness.argtypes = [ctypes.c_int]
                self._shcore.SetProcessDpiAwareness.restype = ctypes.c_long
            if hasattr(self._shcore, "GetDpiForMonitor"):
                self._shcore.GetDpiForMonitor.argtypes = [
                    wt.HMONITOR,
                    ctypes.c_int,
                    ctypes.POINTER(wt.UINT),
                    ctypes.POINTER(wt.UINT),
                ]
                self._shcore.GetDpiForMonitor.restype = ctypes.c_long

        if self._shell32 is not None:
            self._shell32.ShellExecuteW.argtypes = [
                wt.HWND,
                wt.LPCWSTR,
                wt.LPCWSTR,
                wt.LPCWSTR,
                wt.LPCWSTR,
                ctypes.c_int,
            ]
            self._shell32.ShellExecuteW.restype = ctypes.c_void_p

    def enable_dpi_awareness(self) -> None:
        if hasattr(self._user32, "SetProcessDpiAwarenessContext"):
            if self._user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4)):
                return
        if self._shcore is not None and hasattr(self._shcore, "SetProcessDpiAwareness"):
            if self._shcore.SetProcessDpiAwareness(2) == 0:
                return
        if hasattr(self._user32, "SetProcessDPIAware"):
            self._user32.SetProcessDPIAware()

    def _get_monitor_dpi(self, hmonitor: Any) -> tuple[int, int]:
        if self._shcore is None or not hasattr(self._shcore, "GetDpiForMonitor"):
            return (96, 96)
        dpi_x = self._wintypes.UINT(96)
        dpi_y = self._wintypes.UINT(96)
        hr = self._shcore.GetDpiForMonitor(
            hmonitor, MDT_EFFECTIVE_DPI, ctypes.byref(dpi_x), ctypes.byref(dpi_y)
        )
        if hr == 0:
            return (int(dpi_x.value), int(dpi_y.value))
        return (96, 96)

    def get_monitors(self) -> list[MonitorInfo]:
        monitors: list[MonitorInfo] = []

        def _callback(hmonitor: Any, _hdc: Any, _lprect: Any, _lparam: Any) -> bool:
            info = self._MONITORINFOEXW()
            info.cbSize = ctypes.sizeof(self._MONITORINFOEXW)
            if self._user32.GetMonitorInfoW(hmonitor, ctypes.byref(info)):
                dpi_x, dpi_y = self._get_monitor_dpi(hmonitor)
                monitors.append(
                    MonitorInfo(
                        index=len(monitors),
                        device_name=info.szDevice,
                        is_primary=bool(info.dwFlags & MONITORINFOF_PRIMARY),
                        bounds=Rect(
                            info.rcMonitor.left,
                            info.rcMonitor.top,
                            info.rcMonitor.right,
                            info.rcMonitor.bottom,
                        ),
                        work_area=Rect(
                            info.rcWork.left,
                            info.rcWork.top,
                            info.rcWork.right,
                            info.rcWork.bottom,
                        ),
                        dpi_x=dpi_x,
                        dpi_y=dpi_y,
                    )
                )
            return True

        cb = self._MONITORENUMPROC(_callback)
        self._user32.EnumDisplayMonitors(None, None, cb, 0)
        return sort_monitors(monitors)

    def _get_window_text(self, hwnd: int) -> str:
        length = self._user32.GetWindowTextLengthW(hwnd)
        if length <= 0:
            return ""
        buf = ctypes.create_unicode_buffer(length + 1)
        self._user32.GetWindowTextW(hwnd, buf, length + 1)
        return buf.value

    def _get_class_name(self, hwnd: int) -> str:
        written = self._user32.GetClassNameW(hwnd, self._class_buf, len(self._class_buf))
        return self._class_buf.value if written > 0 else ""

    def _get_raw_rect(self, hwnd: int) -> Rect:
        if self._user32.GetWindowRect(hwnd, ctypes.byref(self._rect_buf)):
            r = self._rect_buf
            return Rect(r.left, r.top, r.right, r.bottom)
        return Rect(0, 0, 0, 0)

    def _get_visible_rect(self, hwnd: int, fallback: Rect) -> Rect:
        if self._dwmapi is None:
            return fallback
        hr = self._dwmapi.DwmGetWindowAttribute(
            hwnd,
            DWMWA_EXTENDED_FRAME_BOUNDS,
            ctypes.byref(self._rect_buf),
            ctypes.sizeof(self._rect_buf),
        )
        if hr == 0:
            r = self._rect_buf
            if r.right > r.left and r.bottom > r.top:
                return Rect(r.left, r.top, r.right, r.bottom)
        return fallback

    def _is_window_cloaked(self, hwnd: int) -> bool:
        if self._dwmapi is None:
            return False
        self._dword_buf.value = 0
        hr = self._dwmapi.DwmGetWindowAttribute(
            hwnd,
            DWMWA_CLOAKED,
            ctypes.byref(self._dword_buf),
            ctypes.sizeof(self._dword_buf),
        )
        return hr == 0 and self._dword_buf.value != 0

    def _get_process_path(self, pid: int) -> str:
        if pid <= 0:
            return ""
        cached = self._pid_path_cache.get(pid)
        if cached is not None:
            return cached

        handle = self._kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
        if not handle:
            return ""
        try:
            self._dword_buf.value = len(self._path_buf)
            if self._kernel32.QueryFullProcessImageNameW(
                handle, 0, self._path_buf, ctypes.byref(self._dword_buf)
            ):
                path = self._path_buf.value
                if len(self._pid_path_cache) >= _PID_CACHE_MAX:
                    self._pid_path_cache.clear()
                self._pid_path_cache[pid] = path
                return path
            return ""
        finally:
            self._kernel32.CloseHandle(handle)

    def _inspect_hwnd(self, hwnd: int, *, filter_non_app: bool = False) -> WindowInfo | None:
        is_visible = bool(self._user32.IsWindowVisible(hwnd))
        if filter_non_app and not is_visible:
            return None

        ex_style = int(self._get_window_long(hwnd, GWL_EXSTYLE))
        is_tool = bool(ex_style & WS_EX_TOOLWINDOW)
        is_app = bool(ex_style & WS_EX_APPWINDOW)
        has_owner = bool(self._user32.GetWindow(hwnd, GW_OWNER))

        if filter_non_app and not is_app and (is_tool or has_owner):
            return None

        is_cloaked = self._is_window_cloaked(hwnd)
        if filter_non_app and is_cloaked:
            return None

        self._dword_buf.value = 0
        self._user32.GetWindowThreadProcessId(hwnd, ctypes.byref(self._dword_buf))
        pid = int(self._dword_buf.value)
        exe_path = self._get_process_path(pid)
        process_name = os.path.basename(exe_path) if exe_path else ""

        raw_rect = self._get_raw_rect(hwnd)
        visible_rect = self._get_visible_rect(hwnd, raw_rect)

        return WindowInfo(
            hwnd=hwnd,
            title=self._get_window_text(hwnd),
            class_name=self._get_class_name(hwnd),
            pid=pid,
            process_name=process_name,
            exe_path=exe_path,
            rect=raw_rect,
            visible_rect=visible_rect,
            is_visible=is_visible,
            is_minimized=bool(self._user32.IsIconic(hwnd)),
            is_maximized=bool(self._user32.IsZoomed(hwnd)),
            is_cloaked=is_cloaked,
            is_tool_window=is_tool,
            has_owner=has_owner,
            is_app_window=is_app,
        )

    def get_window_info(self, hwnd: int) -> WindowInfo | None:
        if not self._user32.IsWindow(hwnd):
            return None
        return self._inspect_hwnd(int(hwnd), filter_non_app=False)

    def list_windows(self, *, visible_only: bool = True) -> list[WindowInfo]:
        hwnds: list[int] = []
        is_visible_fn = self._user32.IsWindowVisible

        def _callback(hwnd: int, _lparam: int) -> bool:
            if not visible_only or is_visible_fn(hwnd):
                hwnds.append(int(hwnd))
            return True

        cb = self._WNDENUMPROC(_callback)
        self._user32.EnumWindows(cb, 0)

        windows: list[WindowInfo] = []
        for hwnd in hwnds:
            info = self._inspect_hwnd(hwnd, filter_non_app=visible_only)
            if info is not None:
                windows.append(info)
        return windows

    def _apply_pos(self, hwnd: int, rect: Rect, always_on_top: bool | None) -> bool:
        if always_on_top is True:
            insert_after = ctypes.c_void_p(-1)  # HWND_TOPMOST
            flags = SWP_NOACTIVATE | SWP_SHOWWINDOW
        elif always_on_top is False:
            insert_after = ctypes.c_void_p(-2)  # HWND_NOTOPMOST
            flags = SWP_NOACTIVATE | SWP_SHOWWINDOW
        else:
            insert_after = ctypes.c_void_p(0)  # HWND_TOP
            flags = SWP_NOZORDER | SWP_NOACTIVATE | SWP_SHOWWINDOW

        return bool(
            self._user32.SetWindowPos(
                hwnd,
                insert_after,
                rect.x,
                rect.y,
                rect.width,
                rect.height,
                flags,
            )
        )

    def set_window_rect(
        self,
        hwnd: int,
        target_visual_rect: Rect,
        *,
        state: str = "normal",
        always_on_top: bool | None = None,
        compensate_borders: bool = True,
    ) -> bool:
        if not self._user32.IsWindow(hwnd):
            return False

        if self._user32.IsIconic(hwnd) or self._user32.IsZoomed(hwnd):
            self._user32.ShowWindow(hwnd, SW_RESTORE)

        def _compensated(rect: Rect) -> Rect:
            if not compensate_borders:
                return rect
            raw = self._get_raw_rect(hwnd)
            vis = self._get_visible_rect(hwnd, raw)
            insets = FrameInsets.from_rects(raw, vis)
            return apply_border_compensation(rect, insets)

        first_rect = _compensated(target_visual_rect)
        ok = self._apply_pos(hwnd, first_rect, always_on_top)

        second_rect = _compensated(target_visual_rect)
        if second_rect != first_rect:
            ok = self._apply_pos(hwnd, second_rect, always_on_top) and ok

        norm_state = state.strip().lower()
        if norm_state == "maximized":
            self._user32.ShowWindow(hwnd, SW_MAXIMIZE)
        elif norm_state == "minimized":
            self._user32.ShowWindow(hwnd, SW_MINIMIZE)

        return ok

    def focus_window(self, hwnd: int) -> bool:
        if not self._user32.IsWindow(hwnd):
            return False
        if self._user32.IsIconic(hwnd):
            self._user32.ShowWindow(hwnd, SW_RESTORE)
        self._user32.BringWindowToTop(hwnd)
        return bool(self._user32.SetForegroundWindow(hwnd))

    def launch_process(
        self,
        command: str,
        args: list[str] | None = None,
        working_dir: str | None = None,
    ) -> int | None:
        args = args or []
        cmd = command.strip()
        if not cmd:
            raise ValueError("App command cannot be empty")

        scheme = cmd.split(":", 1)[0] if ":" in cmd else ""
        is_uri = "://" in cmd or (
            len(scheme) > 1
            and not Path(cmd).drive
            and not cmd.startswith("\\")
            and scheme.replace("-", "").replace("+", "").isalnum()
        )
        if is_uri or (cmd.lower().endswith(".lnk") and not args):
            os.startfile(cmd)  # type: ignore[attr-defined]
            return None

        try:
            proc = subprocess.Popen(
                [cmd, *args],
                cwd=working_dir or None,
                creationflags=DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP,
                close_fds=True,
            )
            return proc.pid
        except FileNotFoundError:
            if self._shell32 is not None:
                params = subprocess.list2cmdline(args) if args else None
                result = self._shell32.ShellExecuteW(
                    None, "open", cmd, params, working_dir or None, SW_SHOW
                )
                if result and int(result) > 32:
                    return None
            raise
