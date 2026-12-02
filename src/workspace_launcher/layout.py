"""Coordinate resolution, multi-monitor mapping, snap presets, and DWM border math."""

from __future__ import annotations

import math

from .models import FrameInsets, MonitorInfo, PlacementSpec, Rect

# Fractional (x, y, width, height) presets relative to a monitor's work area.
SNAP_PRESETS: dict[str, tuple[float, float, float, float]] = {
    "full": (0.0, 0.0, 1.0, 1.0),
    "left": (0.0, 0.0, 0.5, 1.0),
    "right": (0.5, 0.0, 0.5, 1.0),
    "top": (0.0, 0.0, 1.0, 0.5),
    "bottom": (0.0, 0.5, 1.0, 0.5),
    "top-left": (0.0, 0.0, 0.5, 0.5),
    "top-right": (0.5, 0.0, 0.5, 0.5),
    "bottom-left": (0.0, 0.5, 0.5, 0.5),
    "bottom-right": (0.5, 0.5, 0.5, 0.5),
    "left-third": (0.0, 0.0, 1.0 / 3.0, 1.0),
    "center-third": (1.0 / 3.0, 0.0, 1.0 / 3.0, 1.0),
    "right-third": (2.0 / 3.0, 0.0, 1.0 / 3.0, 1.0),
    "left-two-thirds": (0.0, 0.0, 2.0 / 3.0, 1.0),
    "right-two-thirds": (1.0 / 3.0, 0.0, 2.0 / 3.0, 1.0),
    "center": (0.125, 0.1, 0.75, 0.8),
}


def sort_monitors(monitors: list[MonitorInfo]) -> list[MonitorInfo]:
    """Return monitors with primary at index 0, followed by others left-to-right, top-to-bottom."""
    ordered = sorted(
        monitors,
        key=lambda m: (0 if m.is_primary else 1, m.bounds.left, m.bounds.top, m.device_name),
    )
    return [
        MonitorInfo(
            index=i,
            device_name=m.device_name,
            is_primary=m.is_primary,
            bounds=m.bounds,
            work_area=m.work_area,
            dpi_x=m.dpi_x,
            dpi_y=m.dpi_y,
        )
        for i, m in enumerate(ordered)
    ]


def select_monitor(
    monitors: list[MonitorInfo],
    selector: int | str | None,
) -> MonitorInfo:
    """Resolve a monitor selector (index, 'primary', or device name) to a MonitorInfo."""
    if not monitors:
        raise ValueError("No monitors available")

    if selector is None or selector == "primary":
        for mon in monitors:
            if mon.is_primary:
                return mon
        return monitors[0]

    if isinstance(selector, int):
        for mon in monitors:
            if mon.index == selector:
                return mon
        if 0 <= selector < len(monitors):
            return monitors[selector]
        raise ValueError(
            f"Monitor index {selector} out of range (found {len(monitors)} monitor(s))"
        )

    selector_str = str(selector).strip()
    if selector_str.isdigit():
        return select_monitor(monitors, int(selector_str))

    for mon in monitors:
        if mon.device_name.lower() == selector_str.lower():
            return mon

    raise ValueError(f"Monitor '{selector}' not found")


def find_monitor_for_rect(monitors: list[MonitorInfo], rect: Rect) -> MonitorInfo:
    """Return the monitor with the largest overlap area with rect (fallback: nearest center)."""
    if not monitors:
        raise ValueError("No monitors available")

    best_mon = monitors[0]
    best_overlap = -1
    for mon in monitors:
        overlap = rect.intersection_area(mon.bounds)
        if overlap > best_overlap:
            best_overlap = overlap
            best_mon = mon

    if best_overlap > 0:
        return best_mon

    cx, cy = rect.center
    return min(
        monitors,
        key=lambda m: (m.bounds.center[0] - cx) ** 2 + (m.bounds.center[1] - cy) ** 2,
    )


def _is_percent(value: int | float | str | None) -> bool:
    return isinstance(value, str) and value.strip().endswith("%")


def _parse_dimension(value: int | float | str, total: int) -> int:
    """Parse either an integer/float pixel count or a percentage string like '50%'."""
    if isinstance(value, str):
        text = value.strip()
        if text.endswith("%"):
            pct = float(text[:-1].strip())
            if not math.isfinite(pct):
                raise ValueError(f"Non-finite percentage value: {value!r}")
            return round((pct / 100.0) * total)
        num = float(text)
    else:
        num = float(value)
    if not math.isfinite(num):
        raise ValueError(f"Non-finite coordinate value: {value!r}")
    return round(num)


def resolve_placement_rect(
    placement: PlacementSpec,
    monitors: list[MonitorInfo],
    current_rect: Rect | None = None,
) -> Rect:
    """Resolve a PlacementSpec into exact virtual-screen visual coordinates."""
    has_percent = any(
        _is_percent(v) for v in (placement.x, placement.y, placement.width, placement.height)
    )
    use_monitor_frame = (
        placement.snap is not None
        or placement.relative
        or has_percent
        or (
            placement.monitor is not None
            and placement.x is None
            and placement.y is None
        )
    )

    if placement.snap is not None:
        preset_key = placement.snap.strip().lower()
        if preset_key not in SNAP_PRESETS:
            valid = ", ".join(sorted(SNAP_PRESETS))
            raise ValueError(f"Unknown snap preset '{placement.snap}'. Valid presets: {valid}")
        mon = select_monitor(monitors, placement.monitor)
        area = mon.bounds if placement.use_full_monitor else mon.work_area
        fx, fy, fw, fh = SNAP_PRESETS[preset_key]
        x = area.left + round(fx * area.width)
        y = area.top + round(fy * area.height)
        # Ensure right/bottom edges sit flush with no 1px rounding gap
        right = area.left + round((fx + fw) * area.width)
        bottom = area.top + round((fy + fh) * area.height)
        return Rect(left=x, top=y, right=right, bottom=bottom)

    if use_monitor_frame:
        mon = select_monitor(monitors, placement.monitor)
        area = mon.bounds if placement.use_full_monitor else mon.work_area

        if placement.x is None and placement.y is None and placement.width is None and placement.height is None:
            # Target monitor with no explicit rect -> fit work area (commonly paired with state="maximized")
            return area

        x_off = _parse_dimension(placement.x, area.width) if placement.x is not None else 0
        y_off = _parse_dimension(placement.y, area.height) if placement.y is not None else 0

        if placement.width is not None:
            width = _parse_dimension(placement.width, area.width)
        elif current_rect is not None:
            width = current_rect.width
        else:
            width = area.width - x_off

        if placement.height is not None:
            height = _parse_dimension(placement.height, area.height)
        elif current_rect is not None:
            height = current_rect.height
        else:
            height = area.height - y_off

        return Rect.from_xywh(area.left + x_off, area.top + y_off, max(1, width), max(1, height))

    # Absolute virtual-screen coordinates (supports negative coordinates on secondary displays)
    if placement.x is None or placement.y is None:
        if current_rect is None:
            raise ValueError(
                "Placement requires either 'snap', 'monitor', or explicit 'x' and 'y' coordinates"
            )
        x = current_rect.x if placement.x is None else round(float(placement.x))
        y = current_rect.y if placement.y is None else round(float(placement.y))
    else:
        x = round(float(placement.x))
        y = round(float(placement.y))

    if placement.width is not None:
        width = round(float(placement.width))
    elif current_rect is not None:
        width = current_rect.width
    else:
        raise ValueError("Placement requires 'width' when no current window size is available")

    if placement.height is not None:
        height = round(float(placement.height))
    elif current_rect is not None:
        height = current_rect.height
    else:
        raise ValueError("Placement requires 'height' when no current window size is available")

    return Rect.from_xywh(x, y, max(1, width), max(1, height))


def apply_border_compensation(desired_visual: Rect, insets: FrameInsets) -> Rect:
    """Expand desired visual rect by invisible DWM borders so visible edges align flush."""
    return Rect(
        left=desired_visual.left - insets.left,
        top=desired_visual.top - insets.top,
        right=desired_visual.right + insets.right,
        bottom=desired_visual.bottom + insets.bottom,
    )


def rect_to_relative_percentages(rect: Rect, monitor: MonitorInfo, use_full_monitor: bool = False) -> dict[str, str]:
    """Convert an exact visual Rect to monitor-relative percentage strings."""
    area = monitor.bounds if use_full_monitor else monitor.work_area
    if area.width <= 0 or area.height <= 0:
        return {"x": "0%", "y": "0%", "width": "100%", "height": "100%"}

    def _fmt(val: float) -> str:
        rounded = round(val, 2)
        if rounded == int(rounded):
            return f"{int(rounded)}%"
        return f"{rounded}%"

    x_pct = ((rect.left - area.left) / area.width) * 100.0
    y_pct = ((rect.top - area.top) / area.height) * 100.0
    w_pct = (rect.width / area.width) * 100.0
    h_pct = (rect.height / area.height) * 100.0
    return {
        "x": _fmt(x_pct),
        "y": _fmt(y_pct),
        "width": _fmt(w_pct),
        "height": _fmt(h_pct),
    }
