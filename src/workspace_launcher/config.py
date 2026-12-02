"""Profile JSON serialization, strict validation, discovery, and Windows env-var expansion."""

from __future__ import annotations

import json
import math
import os
import re
import tempfile
from pathlib import Path
from typing import Any

from .layout import SNAP_PRESETS
from .models import AppSpec, MatchSpec, PlacementSpec, Profile

VALID_STATES = {"normal", "maximized", "minimized"}
MAX_PROFILE_BYTES = 1_048_576  # 1 MiB ceiling prevents memory exhaustion from malformed inputs
MAX_REGEX_LENGTH = 256

_WIN_ENV_PATTERN = re.compile(r"%([^%]+)%")
_SAFE_NAME_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$")
# Heuristic guard against catastrophic backtracking (nested quantifiers like (a+)+ or (.*)*)
_NESTED_QUANTIFIER_PATTERN = re.compile(r"\([^()]*[+*][^()]*\)[+*{]")


def validate_profile_name(name: str) -> str:
    """Ensure a profile name is a safe identifier with no path traversal or shell chars."""
    cleaned = name.strip()
    if not cleaned or ".." in cleaned or not _SAFE_NAME_PATTERN.match(cleaned):
        raise ValueError(
            f"Invalid profile name '{name}'. Use 1-64 characters: letters, digits, '_', '-', or '.' "
            "(without '..' or path separators)."
        )
    return cleaned


def validate_safe_text(value: str, field_name: str) -> str:
    """Reject NUL bytes and control characters in executable commands/args/paths."""
    if "\x00" in value or "\r" in value or "\n" in value:
        raise ValueError(f"Invalid control characters in {field_name}")
    return value


def validate_title_regex(pattern: str, app_name: str) -> str:
    """Validate regex length, syntax, and reject obvious catastrophic backtracking patterns."""
    validate_safe_text(pattern, f"App '{app_name}' match.title_regex")
    if len(pattern) > MAX_REGEX_LENGTH:
        raise ValueError(
            f"App '{app_name}': match.title_regex exceeds max length of {MAX_REGEX_LENGTH} chars"
        )
    if _NESTED_QUANTIFIER_PATTERN.search(pattern):
        raise ValueError(
            f"App '{app_name}': match.title_regex contains nested quantifiers (potential ReDoS)"
        )
    try:
        re.compile(pattern, flags=re.IGNORECASE)
    except re.error as exc:
        raise ValueError(f"App '{app_name}': invalid match.title_regex: {exc}") from exc
    return pattern


def _bounded_float(
    raw: Any,
    field_name: str,
    *,
    minimum: float,
    maximum: float,
) -> float:
    try:
        val = float(raw)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{field_name} must be a number") from exc
    if not math.isfinite(val) or val < minimum or val > maximum:
        raise ValueError(f"{field_name} must be between {minimum} and {maximum}")
    return val


def expand_env_vars(value: str, env: dict[str, str] | None = None) -> str:
    """Expand both Windows-style (%VAR%) and POSIX-style ($VAR) environment variables."""
    mapping = env if env is not None else os.environ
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

    repo_profiles = Path(__file__).resolve().parents[2] / "profiles"
    if repo_profiles.is_dir():
        return repo_profiles

    cwd_profiles = Path.cwd() / "profiles"
    if cwd_profiles.is_dir():
        return cwd_profiles

    return repo_profiles


def resolve_profile_path(profile_or_path: str, profiles_dir: Path | None = None) -> Path:
    """Resolve either an explicit .json path or a validated profile name inside profiles_dir."""
    validate_safe_text(profile_or_path, "profile path")
    candidate = Path(profile_or_path)
    if candidate.suffix.lower() == ".json" or candidate.is_file():
        return candidate

    safe_name = validate_profile_name(profile_or_path)
    base_dir = (profiles_dir or default_profiles_dir()).resolve()
    named = (base_dir / f"{safe_name}.json").resolve()
    if named.parent != base_dir:
        raise ValueError(f"Profile path escapes profiles directory: {profile_or_path}")

    if named.is_file():
        return named

    if base_dir.is_dir():
        target = f"{safe_name.lower()}.json"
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
            if path.stat().st_size > MAX_PROFILE_BYTES:
                results.append((path.stem, path, "(exceeds max profile size)"))
                continue
            raw = json.loads(path.read_text(encoding="utf-8"))
            name = str(raw.get("name") or path.stem)
            desc = str(raw.get("description") or "")
            results.append((name, path, desc))
        except (OSError, json.JSONDecodeError):
            results.append((path.stem, path, "(invalid JSON)"))
    return results


def parse_profile(data: dict[str, Any], fallback_name: str = "workspace") -> Profile:
    """Parse a JSON dictionary into a strictly validated Profile dataclass."""
    if not isinstance(data, dict):
        raise ValueError("Profile root must be a JSON object")

    apps_raw = data.get("apps", [])
    if not isinstance(apps_raw, list):
        raise ValueError("'apps' must be a JSON array")

    apps: list[AppSpec] = []
    for idx, item in enumerate(apps_raw):
        if not isinstance(item, dict):
            raise ValueError(f"App entry #{idx + 1} must be a JSON object")

        name = validate_safe_text(str(item.get("name") or f"App {idx + 1}"), "app.name")
        command = validate_safe_text(str(item.get("command") or ""), f"App '{name}' command")
        args_raw = item.get("args") or []
        if not isinstance(args_raw, list):
            raise ValueError(f"App '{name}': 'args' must be an array of strings")
        args = [validate_safe_text(str(a), f"App '{name}' args") for a in args_raw]

        working_dir = item.get("working_dir")
        if working_dir is not None:
            working_dir = validate_safe_text(str(working_dir), f"App '{name}' working_dir")

        match_raw = item.get("match") or {}
        if not isinstance(match_raw, dict):
            raise ValueError(f"App '{name}': 'match' must be a JSON object")

        title_regex = match_raw.get("title_regex")
        if title_regex is not None:
            title_regex = validate_title_regex(str(title_regex), name)

        match = MatchSpec(
            process_name=(
                validate_safe_text(str(match_raw["process_name"]), f"App '{name}' process_name")
                if match_raw.get("process_name") is not None
                else None
            ),
            title_contains=(
                validate_safe_text(str(match_raw["title_contains"]), f"App '{name}' title_contains")
                if match_raw.get("title_contains") is not None
                else None
            ),
            title_regex=title_regex,
            class_name=(
                validate_safe_text(str(match_raw["class_name"]), f"App '{name}' class_name")
                if match_raw.get("class_name") is not None
                else None
            ),
            min_width=max(0, int(match_raw.get("min_width", 200))),
            min_height=max(0, int(match_raw.get("min_height", 150))),
        )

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

        app_timeout = (
            _bounded_float(item["timeout"], f"App '{name}' timeout", minimum=0.5, maximum=300.0)
            if item.get("timeout") is not None
            else None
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
                launch_delay=_bounded_float(
                    item.get("launch_delay", 0.0),
                    f"App '{name}' launch_delay",
                    minimum=0.0,
                    maximum=60.0,
                ),
                settle_delay=_bounded_float(
                    item.get("settle_delay", 0.35),
                    f"App '{name}' settle_delay",
                    minimum=0.0,
                    maximum=30.0,
                ),
                timeout=app_timeout,
                focus=bool(item.get("focus", False)),
                enabled=bool(item.get("enabled", True)),
            )
        )

    return Profile(
        name=str(data.get("name") or fallback_name),
        description=str(data.get("description") or ""),
        apps=apps,
        default_timeout=_bounded_float(
            data.get("default_timeout", 20.0), "default_timeout", minimum=0.5, maximum=300.0
        ),
        poll_interval=_bounded_float(
            data.get("poll_interval", 0.25), "poll_interval", minimum=0.05, maximum=5.0
        ),
        compensate_borders=bool(data.get("compensate_borders", True)),
    )


def load_profile(profile_or_path: str, profiles_dir: Path | None = None) -> tuple[Profile, Path]:
    """Load and parse a profile JSON file by name or explicit path."""
    path = resolve_profile_path(profile_or_path, profiles_dir=profiles_dir)
    if not path.is_file():
        raise FileNotFoundError(f"Profile not found: {path}")

    size = path.stat().st_size
    if size > MAX_PROFILE_BYTES:
        raise ValueError(
            f"Profile file '{path}' ({size} bytes) exceeds max allowed size ({MAX_PROFILE_BYTES} bytes)"
        )

    raw = json.loads(path.read_text(encoding="utf-8"))
    return parse_profile(raw, fallback_name=path.stem), path


def save_profile(profile: Profile, destination: Path) -> Path:
    """Atomically write a Profile to disk as JSON, refusing symlink overwrites."""
    if destination.is_symlink():
        raise ValueError(f"Refusing to overwrite symlink destination: {destination}")

    destination.parent.mkdir(parents=True, exist_ok=True)
    payload = json.dumps(profile.to_dict(), indent=2) + "\n"

    fd, tmp_name = tempfile.mkstemp(
        prefix=".wslaunch_", suffix=".tmp", dir=str(destination.parent)
    )
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(payload)
        os.replace(tmp_path, destination)
    except Exception:
        tmp_path.unlink(missing_ok=True)
        raise
    return destination
