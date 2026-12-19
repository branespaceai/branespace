from __future__ import annotations

import ast
import functools
import hashlib
import tempfile
from collections import OrderedDict
from collections.abc import Callable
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


def python_source_files(package_root: Path = PACKAGE_ROOT) -> tuple[Path, ...]:
    return tuple(path for path in package_root.rglob("*.py") if "__pycache__" not in path.parts)


def executable_plugin_source_files(project_root: Path = PROJECT_ROOT) -> tuple[Path, ...]:
    return tuple(
        sorted(
            path
            for plugin_root in (
                project_root / "plugins",
                project_root / "tests/fixtures/plugin_catalog",
            )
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


def cached_source_text(path: Path, *, errors: str = "strict") -> str:
    return path.read_text(encoding="utf-8", errors=errors)


def source_digest(source: str) -> bytes:
    return hashlib.sha256(source.encode("utf-8")).digest()


def digest_lru_cache[T](maxsize: int = 8192) -> Callable[[Callable[..., T]], Callable[..., T]]:
    """Cache compact derived results by SHA-256 of the leading source argument."""

    def decorator(func: Callable[..., T]) -> Callable[..., T]:
        cache: OrderedDict[tuple[object, ...], T] = OrderedDict()

        @functools.wraps(func)
        def wrapper(source: str, *extra: object) -> T:
            key = (source_digest(source), *extra)
            if key in cache:
                cache.move_to_end(key)
                return cache[key]
            result = func(source, *extra)
            cache[key] = result
            if len(cache) > maxsize:
                cache.popitem(last=False)
            return result

        return wrapper

    return decorator


@functools.lru_cache(maxsize=32)
def cached_python_ast_and_walk(source: str) -> tuple[ast.Module, tuple[ast.AST, ...]]:
    tree = ast.parse(source)
    return (tree, tuple(ast.walk(tree)))


def cached_python_ast(source: str) -> ast.Module:
    return cached_python_ast_and_walk(source)[0]


def cached_ast_walk(source: str) -> tuple[ast.AST, ...]:
    return cached_python_ast_and_walk(source)[1]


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
