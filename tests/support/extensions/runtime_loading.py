from __future__ import annotations

import asyncio
import sys
import tempfile
from collections.abc import Iterator
from contextlib import ExitStack, closing, contextmanager, nullcontext
from json import dumps, loads
from pathlib import Path
from typing import TYPE_CHECKING

from branespace.app.runtime.storage.selection import initialize_selected_core
from branespace.bootstrap.home.paths import ensure_home
from branespace.data_layer.sqlite.database.manager import (
    connect_database,
    database_path,
)
from branespace.data_layer.sqlite.extensions.plugins.store import SQLitePluginLifecycleStore
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from branespace.kernel.domain.extensions.plugins import (
    PLUGIN_ACTIVATION_SUCCEEDED_EVENT_TYPE,
    PLUGIN_EVENT_SOURCE,
    PluginLifecycleState,
    PluginManifest,
)
from branespace.kernel.services.extensions.plugins.activation import manifest_contract_digest

if TYPE_CHECKING:
    from branespace.app.services.extensions.runtime import PluginRuntimeLoadingResult


def write_runtime_module(plugin_dir: Path, module_name: str, source: str) -> Path:
    plugin_dir.mkdir(parents=True, exist_ok=True)
    module_path = plugin_dir / f"{module_name}.py"
    module_path.write_text(source, encoding="utf-8")
    return module_path


def write_runtime_package(
    plugin_dir: Path,
    package_name: str,
    module_name: str,
    source: str,
) -> Path:
    package_dir = plugin_dir / package_name
    package_dir.mkdir(parents=True, exist_ok=True)
    (package_dir / "__init__.py").write_text("", encoding="utf-8")
    module_path = package_dir / f"{module_name}.py"
    module_path.write_text(source, encoding="utf-8")
    return module_path


def activate_plugins(app_home: Path, *manifest_paths: Path) -> None:
    with closing(connect_database(database_path(app_home))) as connection:
        lifecycle = SQLitePluginLifecycleStore(connection)
        events = SQLiteEventStore(connection)
        for manifest_path in manifest_paths:
            install_enabled(lifecycle, manifest_path)
            append_activation_success(events, manifest_path, load_manifest(manifest_path))


def load_runtime(
    app_home: Path, plugin_root: Path, cleanup: ExitStack
) -> PluginRuntimeLoadingResult:
    from branespace.app.services.extensions.runtime import load_plugin_runtime_providers

    result = load_plugin_runtime_providers(home=app_home, plugin_source_roots=(plugin_root,))
    cleanup.callback(result.close)
    return result


@contextmanager
def mount_handoff(mounted):
    """Stop a new fixture mount only if setup fails before the caller takes custody."""
    try:
        yield
    except BaseException as error:
        try:
            asyncio.run(mounted.stop())
        except BaseException:
            error.add_note("Stopping the fixture mount also failed.")
        raise


@contextmanager
def borrowed_mount(owner, *, home, loading_result, source_roots):
    from branespace.app.services.extensions.runtime import mount_plugin_runtime

    if owner._owned_storage is None or loading_result._owned_storage is not owner._owned_storage:
        raise AssertionError("Expected a second mount of the original storage selection.")
    mounted = mount_plugin_runtime(
        home=home, loading_result=loading_result, source_roots=source_roots
    )
    # Identity tests require the exact snapshot. Only its original owner closes storage.
    mounted._owned_storage = None
    try:
        yield mounted
    finally:
        asyncio.run(mounted.stop())


@contextmanager
def mounted_fixture(build, root=None, **options):
    with tempfile.TemporaryDirectory() if root is None else nullcontext(root) as directory:
        fixture = build(Path(directory), **options)
        try:
            yield fixture
        finally:
            asyncio.run(fixture.mounted_runtime.stop())


@contextmanager
def single_activated_plugin_runtime(
    *,
    runtime_source: str,
    provides: tuple[str, ...],
    requires: tuple[str, ...] = (),
    risk_class: str = "low",
    plugin_id: str = "ai.branespace.fixture.activated",
) -> Iterator[PluginRuntimeLoadingResult]:
    from branespace.app.services.extensions.runtime import load_plugin_runtime_providers

    with tempfile.TemporaryDirectory() as tmpdir:
        root = Path(tmpdir)
        app_home = ensure_home(root / ".branespace")
        plugin_root = root / "plugins"
        plugin_dir = plugin_root / "activated"
        write_runtime_module(plugin_dir, "activated_runtime", runtime_source)
        manifest_path = write_manifest(
            plugin_dir / "plugin.json",
            plugin_id=plugin_id,
            entrypoint="activated_runtime:register",
            provides=provides,
            requires=requires,
            risk_class=risk_class,
        )
        initialize_selected_core(app_home)
        with closing(connect_database(database_path(app_home))) as connection:
            lifecycle = SQLitePluginLifecycleStore(connection)
            events = SQLiteEventStore(connection)
            install_enabled(lifecycle, manifest_path)
            append_activation_success(events, manifest_path, load_manifest(manifest_path))

        with load_plugin_runtime_providers(
            home=app_home,
            plugin_source_roots=(plugin_root,),
        ) as runtime:
            yield runtime


def write_manifest(
    path: Path,
    *,
    plugin_id: str,
    entrypoint: str | None,
    provides: tuple[str, ...] = (),
    requires: tuple[str, ...] = (),
    risk_class: str = "low",
) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    entrypoints = {"web": "fixture.web:mount"} if entrypoint is None else {"python": entrypoint}
    path.write_text(
        dumps(
            {
                "id": plugin_id,
                "name": plugin_id,
                "version": "0.1.0",
                "type": "feature",
                "entrypoints": entrypoints,
                "capabilities": {
                    "provides": [
                        {"name": capability_name, "risk_class": risk_class}
                        for capability_name in provides
                    ],
                    "requires": list(requires),
                },
                "brane_types": [],
                "relation_types": [],
                "event_types": [],
                "projections": [],
                "streams": [],
                "migrations": [],
                "settings_schema": {},
            }
        ),
        encoding="utf-8",
    )
    return path


def load_manifest(path: Path) -> PluginManifest:
    return PluginManifest.from_mapping(loads(path.read_text(encoding="utf-8")))


def assert_no_plugin_origin_modules(
    module_names: tuple[str, ...],
    plugin_dirs: tuple[Path, ...],
) -> None:
    plugin_roots = tuple(path.resolve() for path in plugin_dirs)
    for module_name in module_names:
        module = sys.modules.get(module_name)
        if module is None:
            continue
        module_file = getattr(module, "__file__", None)
        if module_file is None:
            continue
        module_path = Path(module_file).resolve()
        for plugin_root in plugin_roots:
            try:
                module_path.relative_to(plugin_root)
            except ValueError:
                continue
            raise AssertionError(f"{module_name} remains loaded from {plugin_root}")


def install_enabled(lifecycle: SQLitePluginLifecycleStore, manifest_path: Path) -> None:
    manifest_path = manifest_path.resolve(strict=True)
    manifest = load_manifest(manifest_path)
    lifecycle.install(
        plugin_id=manifest.id,
        name=manifest.name,
        version=manifest.version,
        source_root=str(manifest_path.parent.parent),
        manifest_path=str(manifest_path),
    )
    lifecycle.update_state(plugin_id=manifest.id, state=PluginLifecycleState.ENABLED)


def append_activation_success(
    events: SQLiteEventStore,
    manifest_path: Path,
    manifest: PluginManifest,
    *,
    runtime_artifact_revision: str | None = None,
) -> None:
    manifest_path = manifest_path.resolve(strict=True)
    payload = {
        "plugin_id": manifest.id,
        "name": manifest.name,
        "version": manifest.version,
        "manifest_path": str(manifest_path),
        "manifest_digest": manifest_contract_digest(manifest),
    }
    if runtime_artifact_revision is not None:
        payload["runtime_artifact_revision"] = runtime_artifact_revision
    events.append(
        event_type=PLUGIN_ACTIVATION_SUCCEEDED_EVENT_TYPE,
        actor_id=None,
        source=PLUGIN_EVENT_SOURCE,
        payload=payload,
    )
