from __future__ import annotations

import tempfile
from pathlib import Path

from tools.repository_paths import REPOSITORY_ROOT as PROJECT_ROOT

PACKAGE_ROOT = PROJECT_ROOT / "branespace"

HTTP_SURFACE_ROOT = PACKAGE_ROOT / "surfaces/http"

HTTP_APPLICATION_ROOT = HTTP_SURFACE_ROOT / "application"

HTTP_FEATURES_ROOT = HTTP_SURFACE_ROOT / "features"

HTTP_TRANSPORT_ROOT = HTTP_SURFACE_ROOT / "transport"

ADMIN_CLI_FILENAMES = ("administration.py", "main.py", "rendering_admin.py")

ADMIN_CLI_PATHS = tuple(PACKAGE_ROOT / f"app/cli/{name}" for name in ADMIN_CLI_FILENAMES)


def python_source_and_plugin_manifest_files_under(root: Path) -> tuple[Path, ...]:
    if not root.exists():
        return ()
    return tuple(
        sorted(
            path
            for path in root.rglob("*")
            if path.is_file()
            and "__pycache__" not in path.parts
            and (path.suffix == ".py" or path.name == "plugin.json")
        )
    )


def http_route_source_paths(*, package_root: Path = PACKAGE_ROOT) -> tuple[Path, ...]:
    return tuple(sorted((package_root / "surfaces/http/features").rglob("*routes.py")))


def http_contract_source_paths(*, package_root: Path = PACKAGE_ROOT) -> tuple[Path, ...]:
    feature_contracts = tuple(
        sorted((package_root / "surfaces/http/features").rglob("*contracts.py"))
    )
    return (package_root / "surfaces/http/application/services.py", *feature_contracts)


def http_schema_source_paths(*, package_root: Path = PACKAGE_ROOT) -> tuple[Path, ...]:
    return tuple(sorted((package_root / "surfaces/http/features").rglob("*schemas.py")))


def http_transport_source_paths(*, package_root: Path = PACKAGE_ROOT) -> tuple[Path, ...]:
    return tuple(sorted((package_root / "surfaces/http/transport").glob("*.py")))


def python_source(*lines: str) -> str:
    return "\n".join(lines)


def python_source_files() -> tuple[Path, ...]:
    return tuple(path for path in PACKAGE_ROOT.rglob("*.py") if "__pycache__" not in path.parts)


def executable_plugin_source_files() -> tuple[Path, ...]:
    plugin_root = PROJECT_ROOT / "plugins"
    if not plugin_root.exists():
        return ()
    return tuple(
        sorted(
            path
            for path in plugin_root.rglob("*.py")
            if path.is_file() and "__pycache__" not in path.parts
        )
    )


def relative_display_path(path: Path, root: Path) -> str:
    try:
        return str(path.relative_to(root))
    except ValueError:
        return display_path(path)


def display_path(path: Path) -> str:
    try:
        return str(path.relative_to(PACKAGE_ROOT))
    except ValueError:
        return path.name


def write_temporary_source(source: str) -> Path:
    path = Path(tempfile.gettempdir()) / "architecture_helper_fixture.py"
    path.write_text(source, encoding="utf-8")
    return path
