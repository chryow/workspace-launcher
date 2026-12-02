"""Unit tests for auto-snapshot window capture and CLI commands."""

from __future__ import annotations

import io
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

TESTS_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(TESTS_DIR.parent / "src"))
sys.path.insert(0, str(TESTS_DIR))

from mock_backend import MockWindowBackend
from workspace_launcher.cli import main as cli_main
from workspace_launcher.config import load_profile
from workspace_launcher.models import Rect, WindowInfo
from workspace_launcher.snapshot import capture_workspace_profile


class SnapshotAndCliTests(unittest.TestCase):
    def _sample_windows(self) -> list[WindowInfo]:
        return [
            # Real app #1: Discord on secondary monitor (with 7px invisible DWM shadow border)
            WindowInfo(
                hwnd=1,
                title="#general - Discord",
                class_name="Chrome_WidgetWin_1",
                pid=100,
                process_name="Discord.exe",
                exe_path=r"C:\Users\Alex\AppData\Local\Discord\app-1.0\Discord.exe",
                rect=Rect(-2567, 0, -1273, 1407),
                visible_rect=Rect(-2560, 0, -1280, 1400),
            ),
            # Real app #2: Spotify on primary monitor
            WindowInfo(
                hwnd=2,
                title="Spotify Premium",
                class_name="Chrome_WidgetWin_0",
                pid=101,
                process_name="Spotify.exe",
                exe_path=r"C:\Users\Alex\AppData\Roaming\Spotify\Spotify.exe",
                rect=Rect(960, 0, 1920, 1040),
                visible_rect=Rect(960, 0, 1920, 1040),
            ),
            # Noise: Windows desktop shell (should be filtered out)
            WindowInfo(
                hwnd=3,
                title="Program Manager",
                class_name="Progman",
                pid=102,
                process_name="explorer.exe",
                exe_path=r"C:\Windows\explorer.exe",
                rect=Rect(0, 0, 1920, 1080),
                visible_rect=Rect(0, 0, 1920, 1080),
            ),
            # Noise: Cloaked UWP app (should be filtered out)
            WindowInfo(
                hwnd=4,
                title="Settings",
                class_name="ApplicationFrameWindow",
                pid=103,
                process_name="ApplicationFrameHost.exe",
                exe_path=r"C:\Windows\System32\ApplicationFrameHost.exe",
                rect=Rect(100, 100, 1000, 800),
                visible_rect=Rect(100, 100, 1000, 800),
                is_cloaked=True,
            ),
            # Noise: Tool window overlay (should be filtered out)
            WindowInfo(
                hwnd=5,
                title="Mini Widget",
                class_name="OverlayWnd",
                pid=104,
                process_name="widget.exe",
                exe_path=r"C:\Tools\widget.exe",
                rect=Rect(10, 10, 400, 300),
                visible_rect=Rect(10, 10, 400, 300),
                is_tool_window=True,
            ),
        ]

    def test_capture_exact_coordinates_and_smart_paths(self) -> None:
        backend = MockWindowBackend(windows=self._sample_windows())
        env = {
            "LOCALAPPDATA": r"C:\Users\Alex\AppData\Local",
            "APPDATA": r"C:\Users\Alex\AppData\Roaming",
        }
        profile, monitors = capture_workspace_profile(backend, "home_evening", env=env)
        self.assertEqual(len(monitors), 2)
        self.assertEqual(len(profile.apps), 2)

        discord, spotify = profile.apps
        # Discord automatically uses Update.exe launcher command + clean visual rect (no -7px DWM border!)
        self.assertEqual(discord.command, r"%LOCALAPPDATA%\Discord\Update.exe")
        self.assertEqual(discord.args, ["--processStart", "Discord.exe"])
        self.assertEqual(discord.placement.monitor, 1)
        self.assertEqual((discord.placement.x, discord.placement.y), (-2560, 0))
        self.assertEqual((discord.placement.width, discord.placement.height), (1280, 1400))

        # Spotify gets portable %APPDATA% path
        self.assertEqual(spotify.command, r"%APPDATA%\Spotify\Spotify.exe")
        self.assertEqual(spotify.placement.monitor, 0)
        self.assertEqual((spotify.placement.x, spotify.placement.y), (960, 0))

    def test_capture_relative_percentage_mode(self) -> None:
        backend = MockWindowBackend(windows=self._sample_windows())
        profile, _ = capture_workspace_profile(backend, "responsive", relative=True)
        discord = profile.apps[0]
        self.assertTrue(discord.placement.relative)
        self.assertEqual(discord.placement.x, "0%")
        self.assertEqual(discord.placement.width, "50%")
        self.assertEqual(discord.placement.height, "100%")

    def test_cli_capture_list_validate_and_launch_end_to_end(self) -> None:
        backend = MockWindowBackend(windows=self._sample_windows())
        with tempfile.TemporaryDirectory() as tmp:
            buf = io.StringIO()
            with redirect_stdout(buf):
                rc = cli_main(["--profiles-dir", tmp, "capture", "my_routine"], backend=backend)
            self.assertEqual(rc, 0)

            loaded, _ = load_profile("my_routine", profiles_dir=Path(tmp))
            self.assertEqual(len(loaded.apps), 2)

            buf = io.StringIO()
            with redirect_stdout(buf):
                rc_list = cli_main(["--profiles-dir", tmp, "list"])
                rc_mon = cli_main(["monitors"], backend=backend)
                rc_win = cli_main(["windows"], backend=backend)
                rc_val = cli_main(["--profiles-dir", tmp, "validate", "my_routine"], backend=backend)
                rc_run = cli_main(
                    ["--profiles-dir", tmp, "launch", "my_routine", "--snap-only"],
                    backend=backend,
                )
            self.assertEqual((rc_list, rc_mon, rc_win, rc_val, rc_run), (0, 0, 0, 0, 0))
            output = buf.getvalue()
            self.assertIn("my_routine", output)
            self.assertIn("Detected 2 monitor(s)", output)
            self.assertIn("Discord.exe", output)
            self.assertIn("SNAPPED", output)


if __name__ == "__main__":
    unittest.main()
