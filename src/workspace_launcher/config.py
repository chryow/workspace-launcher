"""Profile JSON serialization, validation, discovery, and Windows env-var expansion."""

from __future__ import annotations

import json
import os
import re
from pathlib import Path
from typing import Any

from .layout import SNAP_PRESETS
from .models import AppSpec, MatchSpec, PlacementSpec, Profile

VALID_STATES = {"normal", "maximized", "minimized"}
_WIN_ENV_PATTERN = re.compile(r"%([^%]+)%")


def expand_env_vars(value: str, env: dict[str, str] | None = None) -> str:
    """Expand both Windows-style (%VAR%) and POSIX-style ($VAR) environment variables."""
    mapping = env if env is not None else os.environ
    # Case-insensitive lookup for Windows environment variables
    lower_map = {k.lower(): v for k, v in mapping.items()}

    def _replace(match: re.Match[str]) -> str:
        key = match.group(1)
        if key in mapping:
            return mapping[key]
        lower_key = key.lower()
        if lower_key in lower_map:
            return lower_map[lower_key]
        return match.group(0)

    expanded = _WIN_ENV_PATTERN.sub(_replace, value)
    if env is None:
        return os.path.expandvars(expanded)
    return expanded


def default_profiles_dir() -> Path:
    """Return the default profiles directory relative to the project root or current directory."""
    env_dir = os.environ.get("WSLAUNCH_PROFILES_DIR")
    if env_dir:
        return Path(env_dir).expanduser()

    # Check relative to package repo root (src/workspace_launcher/config.py -> repo/profiles)
    repo_profiles = Path(__file__).resolve().parents[2] / "profiles"
    if repo_profiles.is_dir():
        return repo_profiles

    cwd_profiles = Path.cwd() / "profiles"
    if cwd_profiles.is_dir():
        return cwd_profiles

    return repo_profiles


def resolve_profile_path(profile_or_path: str, profiles_dir: Path | None = None) -> Path:
    """Resolve either an explicit JSON file path or a profile name inside profiles_dir."""
    candidate = Path(profile_or_path)
    if candidate.suffix.lower() == ".json" or candidate.is_file():
        return candidate

    base_dir = profiles_dir or default_profiles_dir()
    named = base_dir / f"{profile_or_path}.json"
    if named.is_file():
        return named

    # Case-insensitive fallback match in profiles_dir
    if base_dir.is_dir():
        target = f"{profile_or_path.lower()}.json"
        for item in base_dir.iterdir():
            if item.is_file() and item.name.lower() == target:
                return item

    return named


def list_profiles(profiles_dir: Path | None = None) -> list[tuple[str, Path, str]]:
    """Return list of (profile_name, file_path, description) for all JSON profiles."""
    base_dir = profiles_dir or default_profiles_dir()
    if not base_dir.is_dir():
        return []

    results: list[tuple[str, Path, str]] = []
    for path in sorted(base_dir.glob("*.json")):
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
            name = str(raw.get("name") or path.stem)
            desc = str(raw.get("description") or "")
            results.append((name, path, desc))
        except (OSError, json.JSONDecodeError):
            results.append((path.stem, path, "(invalid JSON)"))
    return results


def parse_profile(data: dict[str, Any], fallback_name: str = "workspace") -> Profile:
    """Parse a JSON dictionary into a validated Profile dataclass."""
    if not isinstance(data, dict):
        raise ValueError("Profile root must be a JSON object")

    apps_raw = data.get("apps", [])
    if not isinstance(apps_raw, list):
        raise ValueError("'apps' must be a JSON array")

    apps: list[AppSpec] = []
    for idx, item in enumerate(apps_raw):
        if not isinstance(item, dict):
            raise ValueError(f"App entry #{idx + 1} must be a JSON object")

        name = str(item.get("name") or f"App {idx + 1}")
        command = str(item.get("command") or "")
        args_raw = item.get("args") or []
        if not isinstance(args_raw, list):
            raise ValueError(f"App '{name}': 'args' must be an array of strings")
        args = [str(a) for a in args_raw]

        working_dir = item.get("working_dir")
        if working_dir is not None:
            working_dir = str(working_dir)

        match_raw = item.get("match") or {}
        if not isinstance(match_raw, dict):
            raise ValueError(f"App '{name}': 'match' must be a JSON object")
        match = MatchSpec(
            process_name=match_raw.get("process_name"),
            title_contains=match_raw.get("title_contains"),
            title_regex=match_raw.get("title_regex"),
            class_name=match_raw.get("class_name"),
            min_width=int(match_raw.get("min_width", 200)),
            min_height=int(match_raw.get("min_height", 150)),
        )

        # Auto-infer process_name from command when no match criteria are specified
        if (
            not match.process_name
            and not match.title_contains
            and not match.title_regex
            and not match.class_name
            and command.lower().endswith(".exe")
        ):
            match.process_name = os.path.basename(command.replace("\\", "/"))

        place_raw = item.get("placement") or {}
        if not isinstance(place_raw, dict):
            raise ValueError(f"App '{name}': 'placement' must be a JSON object")

        state = str(place_raw.get("state", "normal")).strip().lower()
        if state not in VALID_STATES:
            raise ValueError(
                f"App '{name}': invalid placement.state '{state}'. Valid: {sorted(VALID_STATES)}"
            )

        snap = place_raw.get("snap")
        if snap is not None:
            snap_norm = str(snap).strip().lower()
            if snap_norm not in SNAP_PRESETS:
                raise ValueError(
                    f"App '{name}': unknown placement.snap '{snap}'. "
                    f"Valid: {', '.join(sorted(SNAP_PRESETS))}"
                )
            snap = snap_norm

        placement = PlacementSpec(
            x=place_raw.get("x"),
            y=place_raw.get("y"),
            width=place_raw.get("width"),
            height=place_raw.get("height"),
            monitor=place_raw.get("monitor"),
            snap=snap,
            relative=bool(place_raw.get("relative", False)),
            use_full_monitor=bool(place_raw.get("use_full_monitor", False)),
            state=state,
            always_on_top=place_raw.get("always_on_top"),
            compensate_borders=place_raw.get("compensate_borders"),
        )

        apps.append(
            AppSpec(
                name=name,
                command=command,
                args=args,
                working_dir=working_dir,
                match=match,
                placement=placement,
                reuse_existing=bool(item.get("reuse_existing", True)),
                launch_delay=float(item.get("launch_delay", 0.0)),
                settle_delay=float(item.get("settle_delay", 0.35)),
                timeout=float(item["timeout"]) if item.get("timeout") is not None else None,
                focus=bool(item.get("focus", False)),
                enabled=bool(item.get("enabled", True)),
            )
        )

    return Profile(
        name=str(data.get("name") or fallback_name),
        description=str(data.get("description") or ""),
        apps=apps,
        default_timeout=float(data.get("default_timeout", 20.0)),
        poll_interval=float(data.get("poll_interval", 0.25)),
        compensate_borders=bool(data.get("compensate_borders", True)),
    )


def load_profile(profile_or_path: str, profiles_dir: Path | None = None) -> tuple[Profile, Path]:
    """Load and parse a profile JSON file by name or explicit path."""
    path = resolve_profile_path(profile_or_path, profiles_dir=profiles_dir)
    if not path.is_file():
        raise FileNotFoundError(f"Profile not found: {path}")

    raw = json.loads(path.read_text(encoding="utf-8"))
    return parse_profile(raw, fallback_name=path.stem), path


def save_profile(profile: Profile, destination: Path) -> Path:
    """Write a Profile to disk as pretty-formatted JSON."""
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_text(
        json.dumps(profile.to_dict(), indent=2) + "\n",
        encoding="utf-8",
    )
    return destination
