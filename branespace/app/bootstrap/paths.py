from __future__ import annotations

from collections.abc import Iterable
from pathlib import Path

APP_HOME_DIRNAME = ".branespace"

BRANESPACE_HOME_DIRS = (
    "config",
    "data",
    "objects",
    "plugins",
    "plugins/installed",
    "plugins/enabled",
    "runs",
    "secrets",
    "logs",
)


def default_home() -> Path:
    """Return the default local-first Branespace home directory."""
    return Path.home() / APP_HOME_DIRNAME


def resolve_home(home: Path | None = None) -> Path:
    selected = home if home is not None else default_home()
    return selected.expanduser().resolve()


def expected_directories(home: Path) -> Iterable[Path]:
    for relative_dir in BRANESPACE_HOME_DIRS:
        yield home / relative_dir


def ensure_home(home: Path | None = None) -> Path:
    app_home = resolve_home(home)
    app_home.mkdir(parents=True, exist_ok=True)
    for directory in expected_directories(app_home):
        directory.mkdir(parents=True, exist_ok=True)
    return app_home
