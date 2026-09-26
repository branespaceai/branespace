from __future__ import annotations

from dataclasses import dataclass, fields

from branespace.kernel.domain.extensions.plugins import (
    PluginLifecycleState,
    PluginManifest,
)

SOURCE_DISCOVERED_ONLY = frozenset({PluginLifecycleState.SOURCE_DISCOVERED})


def is_source_only_contract_manifest(manifest: PluginManifest) -> bool:
    """Identify inert package stewardship, never a broken executable release.

    This is a catalog fact, not activation admission. Other declarative profiles
    (semantic sources, records, views, connections and skills) keep their own
    activation rules. New manifest fields fail closed until classified here.
    """
    inert_fields = {
        "id",
        "name",
        "version",
        "type",
        "capabilities",
        "brane_types",
        "relation_types",
        "event_types",
        "projections",
        "settings_schema",
        "metadata_facet_schemas",
    }
    return (
        bool(manifest.capabilities.contracts)
        and not manifest.capabilities.provides
        and not manifest.capabilities.requires
        and not manifest.capabilities.contract_requirements
        and not any(
            getattr(manifest, field.name)
            for field in fields(manifest)
            if field.name not in inert_fields
        )
    )


@dataclass(frozen=True)
class SourcePluginRecord:
    source_root: str
    manifest_path: str
    manifest: PluginManifest
    lifecycle_states: frozenset[PluginLifecycleState] = SOURCE_DISCOVERED_ONLY

    def __post_init__(self) -> None:
        object.__setattr__(
            self,
            "source_root",
            require_non_empty("source_root", self.source_root),
        )
        object.__setattr__(
            self,
            "manifest_path",
            require_non_empty("manifest_path", self.manifest_path),
        )
        if not isinstance(self.manifest, PluginManifest):
            raise SourcePluginCatalogError("manifest must be a PluginManifest.")
        object.__setattr__(
            self,
            "lifecycle_states",
            frozenset(validate_lifecycle_state(state) for state in self.lifecycle_states),
        )


@dataclass(frozen=True)
class SourceManifestError:
    source_root: str
    manifest_path: str
    message: str

    def __post_init__(self) -> None:
        object.__setattr__(
            self,
            "source_root",
            require_non_empty("source_root", self.source_root),
        )
        object.__setattr__(
            self,
            "manifest_path",
            require_non_empty("manifest_path", self.manifest_path),
        )
        object.__setattr__(self, "message", require_non_empty("message", self.message))


@dataclass(frozen=True)
class SourceManifestConflict:
    canonical_id: str
    manifest_paths: tuple[str, ...]

    def __post_init__(self) -> None:
        object.__setattr__(
            self,
            "canonical_id",
            require_non_empty("canonical_id", self.canonical_id),
        )
        paths = tuple(require_non_empty("manifest_path", path) for path in self.manifest_paths)
        if len(paths) < 2:
            raise SourcePluginCatalogError("source manifest conflict requires at least two paths.")
        object.__setattr__(self, "manifest_paths", tuple(sorted(paths)))


@dataclass(frozen=True)
class SourcePluginDiscovery:
    records: tuple[SourcePluginRecord, ...] = ()
    errors: tuple[SourceManifestError, ...] = ()
    conflicts: tuple[SourceManifestConflict, ...] = ()


class SourcePluginCatalogError(ValueError):
    """Raised when source plugin catalog data violates invariants."""


def require_non_empty(field_name: str, value: str) -> str:
    if not isinstance(value, str):
        raise SourcePluginCatalogError(f"{field_name} must be a string.")
    if value != value.strip() or not value:
        raise SourcePluginCatalogError(f"{field_name} must not be empty or padded.")
    return value


def validate_lifecycle_state(value: PluginLifecycleState | str) -> PluginLifecycleState:
    if isinstance(value, PluginLifecycleState):
        return value
    if isinstance(value, str):
        try:
            return PluginLifecycleState(value)
        except ValueError as exc:
            raise SourcePluginCatalogError("plugin lifecycle state is not supported.") from exc
    raise SourcePluginCatalogError("plugin lifecycle state must be a string.")
