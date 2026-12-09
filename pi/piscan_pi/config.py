"""Load the Pi's local ``config.toml`` and merge it with CLI overrides.

The config file is intentionally **not** in Git: ``pi/config.example.toml`` is
the template, ``pi/config.toml`` is the machine-local copy on the Pi.

Precedence, highest first:

1. explicit command-line flags
2. ``--config PATH`` / ``$PISCAN_CONFIG``
3. ``pi/config.toml`` in the repository
4. built-in defaults

Only the sections the recorder uses today are interpreted; the sensor, preview
and UI sections are parsed and passed through so later code can use them
without touching this module's callers.
"""

from __future__ import annotations

import os
import tomllib
from dataclasses import dataclass, field
from pathlib import Path

from .contract import repository_root

VALID_SOURCES = ("synthetic", "replay", "live")
LOOPBACK_HOSTS = {"127.0.0.1", "::1", "localhost"}

DEFAULTS = {
    "paths": {"data_root": None},
    "recording": {"source": "synthetic"},
    "api": {"bind": "127.0.0.1", "port": 8787},
}


class ConfigError(ValueError):
    """Raised when a config file is missing, unreadable or contradictory."""


@dataclass(frozen=True)
class Config:
    path: Path | None
    data_root: Path | None
    source: str
    values: dict = field(default_factory=dict)

    @property
    def recording(self) -> dict:
        return self.values.get("recording", {})

    @property
    def api(self) -> dict:
        return self.values.get("api", {})

    @property
    def sensor(self) -> dict:
        return self.values.get("sensor", {})

    @property
    def preview(self) -> dict:
        return self.values.get("preview", {})

    @property
    def ui(self) -> dict:
        return self.values.get("ui", {})

    @property
    def device(self) -> dict:
        return self.values.get("device", {})

    def warnings(self) -> list[str]:
        problems: list[str] = []
        bind = str(self.api.get("bind", ""))
        if bind and bind not in LOOPBACK_HOSTS:
            problems.append(
                f"api.bind is {bind!r}; the Pi must not expose a public listener "
                f"without approval (use 127.0.0.1)"
            )
        port = self.api.get("port")
        if not isinstance(port, int) or not (1 <= port <= 65535):
            problems.append(f"api.port is {port!r}; expected an integer 1-65535")
        if self.data_root is not None and not self.data_root.is_absolute():
            problems.append(f"paths.data_root is relative: {self.data_root}")
        if self.source not in VALID_SOURCES:
            problems.append(f"recording.source is {self.source!r}; expected one of {VALID_SOURCES}")
        return problems


def candidate_paths(explicit: str | os.PathLike[str] | None = None) -> list[Path]:
    if explicit is not None:
        return [Path(explicit).expanduser()]
    if os.environ.get("PISCAN_CONFIG"):
        return [Path(os.environ["PISCAN_CONFIG"]).expanduser()]
    return [
        repository_root() / "pi" / "config.toml",
        Path.cwd() / "pi" / "config.toml",
    ]


def _read(path: Path) -> dict:
    try:
        with open(path, "rb") as handle:
            document = tomllib.load(handle)
    except FileNotFoundError as exc:
        raise ConfigError(f"config file not found: {path}") from exc
    except (OSError, tomllib.TOMLDecodeError) as exc:
        raise ConfigError(f"cannot read {path}: {exc}") from exc
    if not isinstance(document, dict):
        raise ConfigError(f"{path}: expected a TOML table")
    return document


def _merge(document: dict) -> dict:
    merged = {section: dict(values) for section, values in DEFAULTS.items()}
    for section, values in document.items():
        if isinstance(values, dict) and isinstance(merged.get(section), dict):
            merged[section].update(values)
        else:
            merged[section] = values
    return merged


def _pick_data_root(values: dict) -> Path | None:
    raw = values.get("paths", {}).get("data_root")
    if raw is None:
        return None
    if not isinstance(raw, str) or not raw.strip():
        raise ConfigError(f"paths.data_root must be a non-empty string, got {raw!r}")
    return Path(raw).expanduser()


def load(explicit: str | os.PathLike[str] | None = None) -> Config:
    """Load the first existing config. Returns defaults if there is none."""

    paths = candidate_paths(explicit)
    for path in paths:
        if path.is_file():
            values = _merge(_read(path))
            source = values.get("recording", {}).get("source", "synthetic")
            if not isinstance(source, str):
                raise ConfigError(f"recording.source must be a string, got {source!r}")
            return Config(
                path=path.resolve(),
                data_root=_pick_data_root(values),
                source=source,
                values=values,
            )

    if explicit is not None or os.environ.get("PISCAN_CONFIG"):
        raise ConfigError(f"config file not found: {paths[0]}")

    return Config(path=None, data_root=None, source="synthetic", values=_merge({}))
