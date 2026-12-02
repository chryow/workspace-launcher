"""Core data models for monitors, windows, placement rules, and workspace profiles."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass(frozen=True, slots=True)
class Rect:
    """Axis-aligned screen rectangle in physical virtual-screen pixels."""

    left: int
    top: int
    right: int
    bottom: int

    @classmethod
    def from_xywh(cls, x: int, y: int, width: int, height: int) -> Rect:
        return cls(left=x, top=y, right=x + width, bottom=y + height)

    @property
    def x(self) -> int:
        return self.left

    @property
    def y(self) -> int:
        return self.top

    @property
    def width(self) -> int:
        return max(0, self.right - self.left)

    @property
    def height(self) -> int:
        return max(0, self.bottom - self.top)

    @property
    def center(self) -> tuple[int, int]:
        return (self.left + self.width // 2, self.top + self.height // 2)

    @property
    def area(self) -> int:
        return self.width * self.height

    def intersection_area(self, other: Rect) -> int:
        ix = max(0, min(self.right, other.right) - max(self.left, other.left))
        iy = max(0, min(self.bottom, other.bottom) - max(self.top, other.top))
        return ix * iy

    def to_xywh(self) -> tuple[int, int, int, int]:
        return (self.x, self.y, self.width, self.height)


@dataclass(frozen=True, slots=True)
class FrameInsets:
    """Invisible DWM drop-shadow/resize border padding around a window."""

    left: int = 0
    top: int = 0
    right: int = 0
    bottom: int = 0

    @classmethod
    def from_rects(cls, raw_rect: Rect, visible_rect: Rect) -> FrameInsets:
        """Compute invisible border insets from GetWindowRect vs DWMWA_EXTENDED_FRAME_BOUNDS."""
        return cls(
            left=max(0, visible_rect.left - raw_rect.left),
            top=max(0, visible_rect.top - raw_rect.top),
            right=max(0, raw_rect.right - visible_rect.right),
            bottom=max(0, raw_rect.bottom - visible_rect.bottom),
        )


@dataclass(frozen=True, slots=True)
class MonitorInfo:
    """Physical display geometry and DPI information."""

    index: int
    device_name: str
    is_primary: bool
    bounds: Rect
    work_area: Rect
    dpi_x: int = 96
    dpi_y: int = 96

    @property
    def scale_percent(self) -> int:
        return round((self.dpi_x / 96.0) * 100)


@dataclass(frozen=True, slots=True)
class WindowInfo:
    """Snapshot of a top-level Win32 window."""

    hwnd: int
    title: str
    class_name: str
    pid: int
    process_name: str
    exe_path: str
    rect: Rect
    visible_rect: Rect
    is_visible: bool = True
    is_minimized: bool = False
    is_maximized: bool = False
    is_cloaked: bool = False
    is_tool_window: bool = False
    has_owner: bool = False
    is_app_window: bool = False

    @property
    def frame_insets(self) -> FrameInsets:
        return FrameInsets.from_rects(self.rect, self.visible_rect)


@dataclass(slots=True)
class MatchSpec:
    """Criteria used to identify a running application window."""

    process_name: str | None = None
    title_contains: str | None = None
    title_regex: str | None = None
    class_name: str | None = None
    min_width: int = 200
    min_height: int = 150

    def to_dict(self) -> dict[str, Any]:
        data: dict[str, Any] = {}
        if self.process_name:
            data["process_name"] = self.process_name
        if self.title_contains:
            data["title_contains"] = self.title_contains
        if self.title_regex:
            data["title_regex"] = self.title_regex
        if self.class_name:
            data["class_name"] = self.class_name
        if self.min_width != 200:
            data["min_width"] = self.min_width
        if self.min_height != 150:
            data["min_height"] = self.min_height
        return data


@dataclass(slots=True)
class PlacementSpec:
    """Desired screen position, size, monitor targeting, and window state."""

    x: int | float | str | None = None
    y: int | float | str | None = None
    width: int | float | str | None = None
    height: int | float | str | None = None
    monitor: int | str | None = None
    snap: str | None = None
    relative: bool = False
    use_full_monitor: bool = False
    state: str = "normal"  # "normal", "maximized", "minimized"
    always_on_top: bool | None = None
    compensate_borders: bool | None = None

    def to_dict(self) -> dict[str, Any]:
        data: dict[str, Any] = {}
        if self.monitor is not None:
            data["monitor"] = self.monitor
        if self.snap is not None:
            data["snap"] = self.snap
        if self.x is not None:
            data["x"] = self.x
        if self.y is not None:
            data["y"] = self.y
        if self.width is not None:
            data["width"] = self.width
        if self.height is not None:
            data["height"] = self.height
        if self.relative:
            data["relative"] = True
        if self.use_full_monitor:
            data["use_full_monitor"] = True
        if self.state != "normal":
            data["state"] = self.state
        if self.always_on_top is not None:
            data["always_on_top"] = self.always_on_top
        if self.compensate_borders is not None:
            data["compensate_borders"] = self.compensate_borders
        return data


@dataclass(slots=True)
class AppSpec:
    """Configuration for one application inside a workspace profile."""

    name: str
    command: str = ""
    args: list[str] = field(default_factory=list)
    working_dir: str | None = None
    match: MatchSpec = field(default_factory=MatchSpec)
    placement: PlacementSpec = field(default_factory=PlacementSpec)
    reuse_existing: bool = True
    launch_delay: float = 0.0
    settle_delay: float = 0.35
    timeout: float | None = None
    focus: bool = False
    enabled: bool = True

    def to_dict(self) -> dict[str, Any]:
        data: dict[str, Any] = {
            "name": self.name,
            "command": self.command,
        }
        if self.args:
            data["args"] = list(self.args)
        if self.working_dir:
            data["working_dir"] = self.working_dir
        match_dict = self.match.to_dict()
        if match_dict:
            data["match"] = match_dict
        data["placement"] = self.placement.to_dict()
        if not self.reuse_existing:
            data["reuse_existing"] = False
        if self.launch_delay:
            data["launch_delay"] = self.launch_delay
        if self.settle_delay != 0.35:
            data["settle_delay"] = self.settle_delay
        if self.timeout is not None:
            data["timeout"] = self.timeout
        if self.focus:
            data["focus"] = True
        if not self.enabled:
            data["enabled"] = False
        return data


@dataclass(slots=True)
class Profile:
    """A named workspace profile containing ordered applications and defaults."""

    name: str
    description: str = ""
    apps: list[AppSpec] = field(default_factory=list)
    default_timeout: float = 20.0
    poll_interval: float = 0.25
    compensate_borders: bool = True

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "description": self.description,
            "default_timeout": self.default_timeout,
            "poll_interval": self.poll_interval,
            "compensate_borders": self.compensate_borders,
            "apps": [app.to_dict() for app in self.apps],
        }
