from __future__ import annotations

import tempfile
from pathlib import Path

from tools.repository.architecture_guard import git_owned_paths
from tools.repository.repository_paths import REPOSITORY_ROOT as PROJECT_ROOT

PACKAGE_ROOT = PROJECT_ROOT / "branespace"

HTTP_SURFACE_ROOT = PACKAGE_ROOT / "surfaces/http"

HTTP_APPLICATION_ROOT = HTTP_SURFACE_ROOT / "application"

HTTP_FEATURES_ROOT = HTTP_SURFACE_ROOT / "features"

HTTP_TRANSPORT_ROOT = HTTP_SURFACE_ROOT / "transport"

ADMIN_CLI_PATHS = (
    PACKAGE_ROOT / "app/cli/commands/common/administration.py",
    PACKAGE_ROOT / "app/cli/main/__init__.py",
    PACKAGE_ROOT / "app/cli/presenters/rendering_admin.py",
)

PLUGIN_SOURCE_ROOTS = (
    PROJECT_ROOT / "plugins",
    PROJECT_ROOT / "tests" / "fixtures" / "plugin_catalog",
)


def repository_source_and_plugin_manifest_files(
    *, project_root: Path = PROJECT_ROOT
) -> tuple[Path, ...]:
    """Inspect owned tracked and visible untracked sources, not ignored checkouts."""
    return tuple(
        path
        for relative in git_owned_paths(project_root)
        if (path := project_root / relative).is_file()
        and (path.suffix == ".py" or path.name == "plugin.json")
    )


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
    return tuple(
        sorted(
            path
            for plugin_root in PLUGIN_SOURCE_ROOTS
            if plugin_root.exists()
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


def app_service_package_paths() -> tuple[Path, ...]:
    """Keep layout and DTO checks on the composed service packages."""
    services = PACKAGE_ROOT / "app/services"
    parents = (services, *(services / group for group in ("agents", "extensions", "governance")))
    return tuple(
        sorted(
            {
                *(
                    path
                    for parent in parents
                    for path in parent.iterdir()
                    if path.is_dir()
                    and path.name != "__pycache__"
                    and (any(path.glob("*.py")) or any(path.glob("*/__init__.py")))
                ),
                services / "models/embedding_presets",
                services / "relevance/spatial_neighborhoods",
                services / "relevance/record_neighborhoods",
            }
        )
    )
