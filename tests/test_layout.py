"""Unit tests for multi-monitor layout resolution, snap presets, and DWM border math."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from workspace_launcher.layout import (
    apply_border_compensation,
    find_monitor_for_rect,
    rect_to_relative_percentages,
    resolve_placement_rect,
    select_monitor,
    sort_monitors,
)
from workspace_launcher.models import FrameInsets, MonitorInfo, PlacementSpec, Rect


class LayoutTests(unittest.TestCase):
    def setUp(self) -> None:
        self.monitors = sort_monitors(
            [
                # Secondary monitor positioned to the LEFT (negative X coordinates)
                MonitorInfo(
                    index=0,
                    device_name=r"\\.\DISPLAY2",
                    is_primary=False,
                    bounds=Rect(-2560, 0, 0, 1440),
                    work_area=Rect(-2560, 0, 0, 1400),
                    dpi_x=144,
                    dpi_y=144,
                ),
                # Primary monitor
                MonitorInfo(
                    index=1,
                    device_name=r"\\.\DISPLAY1",
                    is_primary=True,
                    bounds=Rect(0, 0, 1920, 1080),
                    work_area=Rect(0, 0, 1920, 1040),
                    dpi_x=96,
                    dpi_y=96,
                ),
            ]
        )

    def test_sort_monitors_places_primary_at_index_zero(self) -> None:
        self.assertTrue(self.monitors[0].is_primary)
        self.assertEqual(self.monitors[0].index, 0)
        self.assertEqual(self.monitors[0].device_name, r"\\.\DISPLAY1")
        self.assertEqual(self.monitors[1].index, 1)
        self.assertEqual(self.monitors[1].device_name, r"\\.\DISPLAY2")

    def test_select_monitor_by_primary_index_and_device_name(self) -> None:
        self.assertEqual(select_monitor(self.monitors, "primary").index, 0)
        self.assertEqual(select_monitor(self.monitors, 1).device_name, r"\\.\DISPLAY2")
        self.assertEqual(select_monitor(self.monitors, r"\\.\display2").index, 1)
        with self.assertRaises(ValueError):
            select_monitor(self.monitors, 5)

    def test_snap_presets_flush_alignment(self) -> None:
        left = resolve_placement_rect(PlacementSpec(monitor=0, snap="left"), self.monitors)
        right = resolve_placement_rect(PlacementSpec(monitor=0, snap="right"), self.monitors)
        self.assertEqual(left, Rect(0, 0, 960, 1040))
        self.assertEqual(right, Rect(960, 0, 1920, 1040))
        self.assertEqual(left.right, right.left)

        # Thirds on negative-coordinate secondary monitor
        t1 = resolve_placement_rect(PlacementSpec(monitor=1, snap="left-third"), self.monitors)
        t2 = resolve_placement_rect(PlacementSpec(monitor=1, snap="center-third"), self.monitors)
        t3 = resolve_placement_rect(PlacementSpec(monitor=1, snap="right-third"), self.monitors)
        self.assertEqual(t1.left, -2560)
        self.assertEqual(t1.right, t2.left)
        self.assertEqual(t2.right, t3.left)
        self.assertEqual(t3.right, 0)
        self.assertEqual(t3.bottom, 1400)

    def test_percentage_coordinates_on_secondary_monitor(self) -> None:
        spec = PlacementSpec(
            monitor=1, x="25%", y="50%", width="75%", height="50%", relative=True
        )
        rect = resolve_placement_rect(spec, self.monitors)
        self.assertEqual(rect, Rect(-1920, 700, 0, 1400))

    def test_absolute_negative_coordinates(self) -> None:
        spec = PlacementSpec(x=-1280, y=100, width=1280, height=900)
        rect = resolve_placement_rect(spec, self.monitors)
        self.assertEqual(rect, Rect(-1280, 100, 0, 1000))

    def test_dwm_border_compensation(self) -> None:
        # Windows 10/11 typical 7px invisible border on left, right, bottom
        raw = Rect(93, 100, 907, 707)
        visible = Rect(100, 100, 900, 700)
        insets = FrameInsets.from_rects(raw, visible)
        self.assertEqual(insets, FrameInsets(left=7, top=0, right=7, bottom=7))

        desired_visual = Rect(0, 0, 960, 1040)
        compensated = apply_border_compensation(desired_visual, insets)
        self.assertEqual(compensated, Rect(-7, 0, 967, 1047))

    def test_find_monitor_for_rect_and_relative_percentages(self) -> None:
        win_rect = Rect(-2560, 0, -1280, 1400)
        mon = find_monitor_for_rect(self.monitors, win_rect)
        self.assertEqual(mon.index, 1)
        pct = rect_to_relative_percentages(win_rect, mon)
        self.assertEqual(pct, {"x": "0%", "y": "0%", "width": "50%", "height": "100%"})


if __name__ == "__main__":
    unittest.main()
