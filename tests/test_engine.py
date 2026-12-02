"""Unit tests for WorkspaceEngine launch, window matching, settle delay, and snapping."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

TESTS_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(TESTS_DIR.parent / "src"))
sys.path.insert(0, str(TESTS_DIR))

from mock_backend import MockWindowBackend
from workspace_launcher.engine import WorkspaceEngine
from workspace_launcher.models import AppSpec, MatchSpec, PlacementSpec, Profile, Rect, WindowInfo


class FakeClock:
    def __init__(self) -> None:
        self.now = 0.0

    def __call__(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.now += seconds


class EngineTests(unittest.TestCase):
    def test_reuses_existing_minimized_window_and_launches_missing_app(self) -> None:
        # Spotify is already open (minimized with off-screen Windows coords); Discord must be launched.
        existing_spotify = WindowInfo(
            hwnd=101,
            title="Spotify Premium",
            class_name="Chrome_WidgetWin_0",
            pid=42,
            process_name="Spotify.exe",
            exe_path=r"C:\Users\Alex\AppData\Roaming\Spotify\Spotify.exe",
            rect=Rect(-32000, -32000, -31840, -31972),
            visible_rect=Rect(-32000, -32000, -31840, -31972),
            is_visible=True,
            is_minimized=True,
        )

        def on_launch(cmd: str, args: list[str], _cwd: str | None, b: MockWindowBackend) -> int:
            if "Discord" in cmd:
                # Simulate Discord updater spawning the real Discord.exe window after 2 polls
                b.schedule_window_on_poll(
                    2,
                    WindowInfo(
                        hwnd=202,
                        title="Discord",
                        class_name="Chrome_WidgetWin_1",
                        pid=999,
                        process_name="Discord.exe",
                        exe_path=r"C:\Users\Alex\AppData\Local\Discord\app-1.0\Discord.exe",
                        rect=Rect(193, 100, 1207, 907),  # 7px DWM invisible borders
                        visible_rect=Rect(200, 100, 1200, 900),
                    ),
                )
            return 500

        backend = MockWindowBackend(windows=[existing_spotify], on_launch=on_launch)
        clock = FakeClock()
        engine = WorkspaceEngine(backend, clock=clock, sleeper=clock.sleep)

        profile = Profile(
            name="gaming",
            poll_interval=0.25,
            apps=[
                AppSpec(
                    name="Spotify",
                    command=r"%APPDATA%\Spotify\Spotify.exe",
                    match=MatchSpec(process_name="Spotify.exe"),
                    placement=PlacementSpec(monitor=0, snap="right"),
                ),
                AppSpec(
                    name="Discord",
                    command=r"%LOCALAPPDATA%\Discord\Update.exe",
                    args=["--processStart", "Discord.exe"],
                    match=MatchSpec(process_name="Discord.exe"),
                    placement=PlacementSpec(monitor=0, snap="left"),
                    settle_delay=0.5,
                    focus=True,
                ),
            ],
        )

        results = engine.launch_profile(
            profile,
            env={"LOCALAPPDATA": r"C:\Users\Alex\AppData\Local", "APPDATA": r"C:\Users\Alex\AppData\Roaming"},
        )

        self.assertEqual(results[0].status, "reused")
        self.assertEqual(results[0].hwnd, 101)
        self.assertEqual(results[0].target_rect, Rect(960, 0, 1920, 1040))

        self.assertEqual(results[1].status, "launched")
        self.assertEqual(results[1].hwnd, 202)
        self.assertEqual(results[1].target_rect, Rect(0, 0, 960, 1040))

        # Only Discord was launched; Spotify was reused
        self.assertEqual(len(backend.launch_calls), 1)
        self.assertEqual(backend.launch_calls[0].command, r"C:\Users\Alex\AppData\Local\Discord\Update.exe")

        # DWM 7px invisible border compensation applied to Discord's raw rect
        discord_snap = [c for c in backend.snap_calls if c.hwnd == 202][0]
        self.assertEqual(discord_snap.applied_raw_rect, Rect(-7, 0, 967, 1047))

        # Focus was applied to Discord at the end
        self.assertEqual(backend.focused_hwnds, [202])

    def test_snap_only_and_dry_run_modes(self) -> None:
        backend = MockWindowBackend(windows=[])
        clock = FakeClock()
        engine = WorkspaceEngine(backend, clock=clock, sleeper=clock.sleep)

        profile = Profile(
            name="test",
            apps=[
                AppSpec(
                    name="Chrome",
                    command="chrome",
                    match=MatchSpec(process_name="chrome.exe"),
                    placement=PlacementSpec(monitor=1, snap="full"),
                )
            ],
        )

        dry = engine.launch_profile(profile, dry_run=True)
        self.assertEqual(dry[0].status, "dry_run")
        self.assertEqual(dry[0].target_rect, Rect(-2560, 0, 0, 1400))
        self.assertEqual(len(backend.launch_calls), 0)

        snap_only = engine.launch_profile(profile, snap_only=True)
        self.assertEqual(snap_only[0].status, "skipped")
        self.assertEqual(len(backend.launch_calls), 0)

    def test_timeout_when_window_never_appears(self) -> None:
        backend = MockWindowBackend(windows=[])
        clock = FakeClock()
        engine = WorkspaceEngine(backend, clock=clock, sleeper=clock.sleep)

        profile = Profile(
            name="slow",
            poll_interval=0.5,
            apps=[
                AppSpec(
                    name="GhostApp",
                    command="ghost.exe",
                    match=MatchSpec(process_name="ghost.exe"),
                    placement=PlacementSpec(monitor=0, snap="center"),
                    timeout=2.0,
                )
            ],
        )
        results = engine.launch_profile(profile)
        self.assertEqual(results[0].status, "timeout")
        self.assertGreaterEqual(clock.now, 2.0)

    def test_duplicate_process_never_double_claims_same_window(self) -> None:
        win1 = WindowInfo(
            hwnd=301,
            title="YouTube - Google Chrome",
            class_name="Chrome_WidgetWin_1",
            pid=55,
            process_name="chrome.exe",
            exe_path=r"C:\Program Files\Google\Chrome\Application\chrome.exe",
            rect=Rect(0, 0, 1000, 800),
            visible_rect=Rect(0, 0, 1000, 800),
        )

        def on_launch(_cmd: str, _args: list[str], _cwd: str | None, b: MockWindowBackend) -> int:
            b.schedule_window_on_poll(
                1,
                WindowInfo(
                    hwnd=302,
                    title="Twitch - Google Chrome",
                    class_name="Chrome_WidgetWin_1",
                    pid=55,
                    process_name="chrome.exe",
                    exe_path=r"C:\Program Files\Google\Chrome\Application\chrome.exe",
                    rect=Rect(100, 100, 900, 700),
                    visible_rect=Rect(100, 100, 900, 700),
                ),
            )
            return 55

        backend = MockWindowBackend(windows=[win1], on_launch=on_launch)
        clock = FakeClock()
        engine = WorkspaceEngine(backend, clock=clock, sleeper=clock.sleep)

        profile = Profile(
            name="dual_browser",
            apps=[
                AppSpec(
                    name="Chrome Left",
                    command="chrome",
                    match=MatchSpec(process_name="chrome.exe"),
                    placement=PlacementSpec(monitor=0, snap="left"),
                    reuse_existing=True,
                ),
                AppSpec(
                    name="Chrome Right",
                    command="chrome",
                    args=["--new-window", "https://twitch.tv"],
                    match=MatchSpec(process_name="chrome.exe"),
                    placement=PlacementSpec(monitor=0, snap="right"),
                    reuse_existing=False,
                    settle_delay=0.0,
                ),
            ],
        )

        results = engine.launch_profile(profile)
        self.assertEqual(results[0].hwnd, 301)
        self.assertEqual(results[1].hwnd, 302)
        self.assertEqual(results[0].target_rect, Rect(0, 0, 960, 1040))
        self.assertEqual(results[1].target_rect, Rect(960, 0, 1920, 1040))

    def test_efficiency_dry_run_and_single_scan_for_existing_windows(self) -> None:
        w1 = WindowInfo(
            hwnd=401,
            title="Discord",
            class_name="Chrome_WidgetWin_1",
            pid=10,
            process_name="Discord.exe",
            exe_path=r"C:\Discord\Discord.exe",
            rect=Rect(0, 0, 800, 600),
            visible_rect=Rect(0, 0, 800, 600),
        )
        w2 = WindowInfo(
            hwnd=402,
            title="Spotify",
            class_name="Chrome_WidgetWin_0",
            pid=11,
            process_name="Spotify.exe",
            exe_path=r"C:\Spotify\Spotify.exe",
            rect=Rect(0, 0, 800, 600),
            visible_rect=Rect(0, 0, 800, 600),
        )
        profile = Profile(
            name="fast",
            apps=[
                AppSpec(
                    name="Discord",
                    command="discord.exe",
                    match=MatchSpec(process_name="Discord.exe"),
                    placement=PlacementSpec(monitor=0, snap="left"),
                ),
                AppSpec(
                    name="Spotify",
                    command="spotify.exe",
                    match=MatchSpec(process_name="Spotify.exe"),
                    placement=PlacementSpec(monitor=0, snap="right"),
                ),
            ],
        )

        # Dry-run should not enumerate windows at all
        backend_dry = MockWindowBackend(windows=[w1, w2])
        engine_dry = WorkspaceEngine(backend_dry)
        engine_dry.launch_profile(profile, dry_run=True)
        self.assertEqual(backend_dry.list_windows_calls, 0)

        # Reusing N existing windows should enumerate windows only ONCE total
        backend_reuse = MockWindowBackend(windows=[w1, w2])
        engine_reuse = WorkspaceEngine(backend_reuse)
        results = engine_reuse.launch_profile(profile)
        self.assertEqual([r.status for r in results], ["reused", "reused"])
        self.assertEqual(backend_reuse.list_windows_calls, 1)


if __name__ == "__main__":
    unittest.main()
