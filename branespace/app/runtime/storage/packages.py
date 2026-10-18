"""Explicit native infrastructure admission and exact captured factory loading."""

import ast
import tempfile
from functools import lru_cache
from pathlib import Path
from threading import RLock

from branespace.app.runtime.plugins.artifacts import (
    snapshot_plugin_runtime_artifact_stage,
    stage_plugin_runtime_artifacts,
)
from branespace.app.runtime.plugins.manifest_io import _read_bounded_regular_manifest
from branespace.app.runtime.plugins.snapshot_imports import (
    runtime_artifact_entrypoint_module_path,
    runtime_artifact_parent_package_error,
    runtime_entrypoint_target,
)
from branespace.bootstrap.home.paths import ensure_home, resolve_home
from branespace.bootstrap.storage.credential_intents import read_setup_custody
from branespace.bootstrap.storage.files import read_bindings
from branespace.bootstrap.storage.maintenance import read_maintenance
from branespace.bootstrap.storage.packages import (
    list_package_pins,
    publish_package_pin,
    read_package_pin,
)
from branespace.bootstrap.storage.runtime import personal_storage_maintenance
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable
from branespace.plugin_api.infrastructure.core_storage_v1 import (
    CoreStorageContext,
    CoreStorageServices,
)
from branespace.plugin_api.infrastructure.managed_storage_v1 import (
    ManagedCoreStorageContext,
    ManagedCoreStorageServices,
)

from .package_manifest import MANIFEST_NAME, PERSONAL_PROFILE, StoragePackageManifest


def _manifest(snapshot):
    contents = dict(snapshot.contents)
    raw = contents.get(MANIFEST_NAME)
    if raw is None:
        raise CoreStorageUnavailable("Storage package manifest is missing from its artifact.")
    manifest = StoragePackageManifest.from_bytes(raw)
    if set(contents) != {MANIFEST_NAME, *manifest.artifacts}:
        raise CoreStorageUnavailable("Storage package artifact declarations differ from its bytes.")
    module = manifest.factory.partition(":")[0]
    if (
        runtime_artifact_entrypoint_module_path(module, snapshot=snapshot) is None
        or runtime_artifact_parent_package_error(module, snapshot=snapshot) is not None
    ):
        raise CoreStorageUnavailable(
            "Storage package factory is not in its explicit Python package."
        )
    for path, raw in snapshot.contents:
        if not path.endswith(".py"):
            continue
        for node in ast.walk(ast.parse(raw, filename=path)):
            names = ()
            if isinstance(node, ast.Import):
                names = tuple(alias.name for alias in node.names)
            elif isinstance(node, ast.ImportFrom) and node.level == 0:
                names = tuple(f"{node.module}.{alias.name}" for alias in node.names)
            if any(
                (name == "branespace" or name.startswith("branespace."))
                and not name.startswith(("branespace.kernel.", "branespace.plugin_api."))
                and name not in {"branespace.kernel", "branespace.plugin_api"}
                for name in names
            ):
                raise CoreStorageUnavailable("Storage package imports a private Core module.")
    return manifest


def _capture(source: Path, home: Path):
    raw = _read_bounded_regular_manifest(source / MANIFEST_NAME)
    manifest = StoragePackageManifest.from_bytes(raw)
    artifact = stage_plugin_runtime_artifacts(
        app_home=home,
        plugin_id=manifest.provider_id,
        source_root=source,
        artifact_paths=(MANIFEST_NAME, *manifest.artifacts),
    )
    snapshot = snapshot_plugin_runtime_artifact_stage(
        app_home=home,
        plugin_id=artifact.plugin_id,
        runtime_artifact_revision=artifact.runtime_artifact_revision,
    )
    if dict(snapshot.contents)[MANIFEST_NAME] != raw:
        raise CoreStorageUnavailable("Storage package declaration changed during inspection.")
    return _manifest(snapshot), snapshot


def inspect_storage_package(source: Path):
    """Inspect captured inert metadata; never import a candidate or modify a home."""
    try:
        with tempfile.TemporaryDirectory(prefix="branespace-storage-inspection-") as directory:
            manifest, snapshot = _capture(source.absolute(), ensure_home(Path(directory) / "home"))
            return manifest, snapshot.runtime_artifact_revision.removeprefix("sha256:")
    except CoreStorageUnavailable:
        raise
    except Exception:
        raise CoreStorageUnavailable("Storage package inspection failed.") from None


def list_storage_packages(home: Path):
    """Inspect native pins without loading code or requiring a working database."""
    return list_package_pins(resolve_home(home))


def admit_storage_package(home: Path, source: Path, expected_artifact: str):
    """Only a stopped home can pin explicitly reviewed infrastructure bytes."""
    try:
        home = ensure_home(resolve_home(home))
        with personal_storage_maintenance(home) as custody:
            manifest, snapshot = _capture(source.absolute(), home)
            digest = snapshot.runtime_artifact_revision.removeprefix("sha256:")
            if digest != expected_artifact:
                raise CoreStorageUnavailable("Storage package differs from the reviewed artifact.")
            manifest.require_compatible()
            setup = read_setup_custody(home).active
            if (
                setup is not None
                and setup.state != "published"
                and setup.binding.provider_id == manifest.provider_id
                and setup.binding.artifact_digest != digest
            ):
                raise CoreStorageUnavailable(
                    "Retain the exact package for unresolved native setup."
                )
            staged, current = read_bindings(home, initializing=True)
            retained = current or staged
            if (
                retained is not None
                and retained.provider_id == manifest.provider_id
                and retained.profile != manifest.profile
            ):
                raise CoreStorageUnavailable("Retain the selected provider's exact profile.")
            if (
                staged is not None
                and current is None
                and staged.provider_id == manifest.provider_id
                and staged.artifact_digest != digest
            ):
                raise CoreStorageUnavailable(
                    "Settle initialization with its exact admitted package."
                )
            pending = read_maintenance(home)
            if (
                pending is not None
                and pending.after != current
                and pending.after.provider_id == manifest.provider_id
                and pending.after.artifact_digest != digest
            ):
                raise CoreStorageUnavailable("Retain the exact package for pending maintenance.")
            pin = manifest.pin(digest)
            publish_package_pin(home, pin, custody=custody)
            return pin
    except CoreStorageUnavailable:
        raise
    except Exception:
        raise CoreStorageUnavailable(
            "Storage package admission failed; inspect its retained pin."
        ) from None


class _CapturedPackage:
    def __init__(self, manifest, snapshot):
        self.manifest = manifest
        self.snapshot = snapshot
        self._factory = None
        self._lock = RLock()

    def compose(self, context):
        try:
            context_type, services_type = (
                (CoreStorageContext, CoreStorageServices)
                if self.manifest.profile == PERSONAL_PROFILE
                else (ManagedCoreStorageContext, ManagedCoreStorageServices)
            )
            if type(context) is not context_type:
                raise TypeError
            with self._lock:
                if self._factory is None:
                    with runtime_entrypoint_target(
                        self.manifest.factory,
                        manifest_path=str(self.snapshot.root_path / MANIFEST_NAME),
                        runtime_artifact_snapshot=self.snapshot,
                    ) as (factory, _):
                        self._factory = factory
            result = self._factory(context)
            if type(result) is not services_type:
                raise TypeError
            return result
        except Exception:
            raise CoreStorageUnavailable(
                "Admitted storage package factory is unavailable."
            ) from None


@lru_cache(maxsize=4)
def _captured_package(home, pin):
    """Keep loaded release bytes; a fresh process verifies the artifact again."""
    try:
        snapshot = snapshot_plugin_runtime_artifact_stage(
            app_home=home,
            plugin_id=pin.provider_id,
            runtime_artifact_revision="sha256:" + pin.artifact_digest,
        )
        manifest = _manifest(snapshot)
        if manifest.pin(pin.artifact_digest) != pin:
            raise CoreStorageUnavailable("Storage package metadata differs from its admission.")
        manifest.require_compatible()
        return _CapturedPackage(manifest, snapshot)
    except CoreStorageUnavailable:
        raise
    except Exception:
        raise CoreStorageUnavailable("Admitted storage package artifact is unavailable.") from None


def admitted_package(home: Path, provider_id: str, *, fresh: bool = False):
    pin = read_package_pin(home, provider_id)
    loaded = (_captured_package.__wrapped__ if fresh else _captured_package)(home, pin)
    return loaded.manifest.descriptor(pin.artifact_digest), loaded.compose


def admitted_package_manifest(home: Path, provider_id: str) -> StoragePackageManifest:
    """Read compatible admitted metadata without importing provider code."""
    return _captured_package(home, read_package_pin(home, provider_id)).manifest
