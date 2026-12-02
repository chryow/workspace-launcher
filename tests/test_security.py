"""Security regression tests for path traversal, URI allowlisting, ReDoS, bounds, and symlinks."""

from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path

TESTS_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(TESTS_DIR.parent / "src"))
sys.path.insert(0, str(TESTS_DIR))

from mock_backend import MockWindowBackend
from workspace_launcher.cli import main as cli_main
from workspace_launcher.config import (
    MAX_PROFILE_BYTES,
    load_profile,
    parse_profile,
    resolve_profile_path,
    save_profile,
    validate_profile_name,
)
from workspace_launcher.layout import resolve_placement_rect
from workspace_launcher.models import MonitorInfo, PlacementSpec, Profile, Rect
from workspace_launcher.win32_api import classify_and_validate_launch


class SecurityTests(unittest.TestCase):
    def test_profile_name_rejects_traversal_and_shell_metacharacters(self) -> None:
        for bad in (
            "../evil",
            "..\\evil",
            "foo/bar",
            'gaming" --bad',
            "a;whoami",
            "gaming\x00",
            "",
            "a" * 65,
            "foo..bar",
        ):
            with self.subTest(bad=bad):
                with self.assertRaises(ValueError):
                    validate_profile_name(bad)
                with self.assertRaises(ValueError):
                    resolve_profile_path(bad)

        self.assertEqual(validate_profile_name("gaming_v2.0-home"), "gaming_v2.0-home")

    def test_capture_cli_blocks_path_traversal(self) -> None:
        backend = MockWindowBackend()
        with tempfile.TemporaryDirectory() as tmp:
            rc = cli_main(["--profiles-dir", tmp, "capture", "../escape"], backend=backend)
            self.assertEqual(rc, 1)
            self.assertFalse((Path(tmp).parent / "escape.json").exists())

    def test_uri_scheme_allowlist_blocks_dangerous_protocols(self) -> None:
        for safe in (
            "https://www.youtube.com",
            "steam://open/main",
            "spotify:",
            "ms-settings:display",
        ):
            with self.subTest(safe=safe):
                _, _, _, is_uri = classify_and_validate_launch(safe)
                self.assertTrue(is_uri)

        for dangerous in (
            "file:///C:/Windows/System32/calc.exe",
            "ms-msdt:/id PCWDiagnostic",
            "search-ms:query=test",
            "javascript:alert(1)",
            "vbscript:msgbox(1)",
        ):
            with self.subTest(dangerous=dangerous):
                with self.assertRaises(ValueError):
                    classify_and_validate_launch(dangerous)

        # Control characters in commands/args/cwd must be rejected
        with self.assertRaises(ValueError):
            classify_and_validate_launch("chrome.exe\x00evil")
        with self.assertRaises(ValueError):
            classify_and_validate_launch("chrome.exe", args=["--ok", "bad\narg"])
        with self.assertRaises(ValueError):
            classify_and_validate_launch("chrome.exe", working_dir="C:\\bad\rdir")

    def test_rejects_redos_patterns_and_oversized_regexes(self) -> None:
        with self.assertRaises(ValueError):
            parse_profile(
                {
                    "apps": [
                        {
                            "name": "EvilRegex",
                            "command": "app.exe",
                            "match": {"title_regex": "(a+)+$"},
                            "placement": {"snap": "left"},
                        }
                    ]
                }
            )
        with self.assertRaises(ValueError):
            parse_profile(
                {
                    "apps": [
                        {
                            "name": "HugeRegex",
                            "command": "app.exe",
                            "match": {"title_regex": "a" * 300},
                            "placement": {"snap": "left"},
                        }
                    ]
                }
            )

    def test_rejects_extreme_or_non_finite_timings_and_coordinates(self) -> None:
        with self.assertRaises(ValueError):
            parse_profile({"default_timeout": 999999, "apps": []})
        with self.assertRaises(ValueError):
            parse_profile({"poll_interval": 0.0001, "apps": []})
        with self.assertRaises(ValueError):
            parse_profile(
                {"apps": [{"name": "A", "command": "a.exe", "launch_delay": float("inf")}]}
            )

        monitors = [
            MonitorInfo(0, r"\\.\DISPLAY1", True, Rect(0, 0, 1920, 1080), Rect(0, 0, 1920, 1040))
        ]
        with self.assertRaises(ValueError):
            resolve_placement_rect(
                PlacementSpec(monitor=0, x="nan%", y="0%", width="50%", height="50%", relative=True),
                monitors,
            )

    def test_refuses_oversized_profile_and_symlink_overwrite(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            huge = tmp_path / "huge.json"
            huge.write_text(" " * (MAX_PROFILE_BYTES + 10), encoding="utf-8")
            with self.assertRaises(ValueError):
                load_profile(str(huge))

            real_target = tmp_path / "real.txt"
            real_target.write_text("do not touch", encoding="utf-8")
            link = tmp_path / "evil.json"
            os.symlink(real_target, link)
            with self.assertRaises(ValueError):
                save_profile(Profile(name="test"), link)
            self.assertEqual(real_target.read_text(encoding="utf-8"), "do not touch")


if __name__ == "__main__":
    unittest.main()
