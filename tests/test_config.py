"""Unit tests for profile config loading, saving, validation, and env expansion."""

from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from workspace_launcher.config import (
    expand_env_vars,
    list_profiles,
    load_profile,
    parse_profile,
    save_profile,
)
from workspace_launcher.models import AppSpec, MatchSpec, PlacementSpec, Profile


class ConfigTests(unittest.TestCase):
    def test_expand_env_vars_case_insensitive_windows_tokens(self) -> None:
        env = {
            "LOCALAPPDATA": r"C:\Users\Alex\AppData\Local",
            "PROGRAMFILES(X86)": r"C:\Program Files (x86)",
        }
        self.assertEqual(
            expand_env_vars(r"%localappdata%\Discord\Update.exe", env=env),
            r"C:\Users\Alex\AppData\Local\Discord\Update.exe",
        )
        self.assertEqual(
            expand_env_vars(r"%PROGRAMFILES(X86)%\Steam\steam.exe", env=env),
            r"C:\Program Files (x86)\Steam\steam.exe",
        )

    def test_auto_infers_process_name_from_exe_command(self) -> None:
        profile = parse_profile(
            {
                "name": "test",
                "apps": [
                    {
                        "name": "Spotify",
                        "command": r"%APPDATA%\Spotify\Spotify.exe",
                        "placement": {"snap": "right"},
                    }
                ],
            }
        )
        self.assertEqual(profile.apps[0].match.process_name, "Spotify.exe")

    def test_validation_rejects_bad_snap_and_state(self) -> None:
        with self.assertRaises(ValueError):
            parse_profile(
                {
                    "apps": [
                        {"name": "BadSnap", "command": "foo.exe", "placement": {"snap": "diagonal"}}
                    ]
                }
            )
        with self.assertRaises(ValueError):
            parse_profile(
                {
                    "apps": [
                        {
                            "name": "BadState",
                            "command": "foo.exe",
                            "placement": {"state": "fullscreen_magic"},
                        }
                    ]
                }
            )

    def test_save_and_reload_round_trip(self) -> None:
        profile = Profile(
            name="roundtrip",
            description="Test profile",
            apps=[
                AppSpec(
                    name="Discord",
                    command=r"%LOCALAPPDATA%\Discord\Update.exe",
                    args=["--processStart", "Discord.exe"],
                    match=MatchSpec(process_name="Discord.exe"),
                    placement=PlacementSpec(monitor=1, x=-2560, y=0, width=800, height=1400),
                    focus=True,
                )
            ],
        )
        with tempfile.TemporaryDirectory() as tmp:
            dest = Path(tmp) / "roundtrip.json"
            save_profile(profile, dest)
            loaded, loaded_path = load_profile("roundtrip", profiles_dir=Path(tmp))
            self.assertEqual(loaded_path, dest)
            self.assertEqual(loaded.name, "roundtrip")
            self.assertEqual(len(loaded.apps), 1)
            self.assertEqual(loaded.apps[0].placement.x, -2560)
            self.assertTrue(loaded.apps[0].focus)

            listed = list_profiles(Path(tmp))
            self.assertEqual(len(listed), 1)
            self.assertEqual(listed[0][0], "roundtrip")

    def test_shipped_example_profiles_are_valid(self) -> None:
        repo_profiles = Path(__file__).resolve().parents[1] / "profiles"
        for name in ("gaming", "work"):
            profile, _ = load_profile(name, profiles_dir=repo_profiles)
            self.assertGreater(len(profile.apps), 0)


if __name__ == "__main__":
    unittest.main()
