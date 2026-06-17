# Milestone 1 Prelude: Contracts Before Features Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Add inert first-party plugin source discovery and documented Web Shell/source-catalog boundaries without adding plugin behavior or frontend code.

**Architecture:** The kernel validates manifest data and defines catalog/domain objects only. `branespace.app.runtime` performs explicitly supplied filesystem source discovery over `root/*/plugin.json`, then returns inert source catalog records. Declared capabilities live in a separate catalog and never populate `ActiveCapabilityRegistry` unless a future activation step does so explicitly.

**Tech Stack:** Python 3.14, unittest, existing manifest validation, active capability registry, Markdown ADRs/docs.

---

## Scope Guard

Implement only **Milestone 1 Prelude: Contracts Before Features**.

Do not add:

- Vite, SolidJS, TypeScript, or `shell/web/`.
- Runtime plugin code.
- Plugin migrations.
- Chat, models, Three.js, WebSocket/SSE, event bus expansion, or runtime execution.
- Repo-root scanning in `/api/v1/status`.

## File Structure

Create:

```text
docs/adr/ADR-006-web-shell-lives-under-shell-web.md
docs/adr/ADR-007-plugin-source-catalog-is-inert.md
plugins/core.settings/plugin.json
branespace/app/runtime/plugin_sources.py
branespace/kernel/services/capabilities/catalog.py
branespace/kernel/services/plugins/source_catalog.py
tests/test_capability_catalog.py
tests/test_plugin_source_catalog.py
```

Modify:

```text
AGENTS.md
BRANESPACE_PROJECT_BLUEPRINT.md
README.md
branespace/kernel/domain/plugins.py
branespace/kernel/services/plugins/manifest_loader.py
tests/test_architecture.py
tests/test_plugin_manifests.py
```

Do not create:

```text
plugins/__init__.py
shell/web/
branespace/assets/shell/
```

## Task 1: ADRs And Package Boundary Docs

**Files:**
- Create: `docs/adr/ADR-006-web-shell-lives-under-shell-web.md`
- Create: `docs/adr/ADR-007-plugin-source-catalog-is-inert.md`
- Modify: `AGENTS.md`
- Modify: `BRANESPACE_PROJECT_BLUEPRINT.md`
- Modify: `README.md`

- [ ] **Step 1: Verify ADR numbering**

Run:

```sh
find docs/adr -maxdepth 1 -type f -name 'ADR-*.md' | sort
```

Expected: ADR-001 through ADR-005 exist, so ADR-006 and ADR-007 are the next numbers.

- [ ] **Step 2: Create ADR-006**

Create `docs/adr/ADR-006-web-shell-lives-under-shell-web.md` with:

```md
# ADR-006: Web Shell Lives Under `shell/web`

Date: 2026-06-12

## Status

Accepted

## Context

branespace will need a browser frontend, but the frontend must not become the
application core. The existing architecture separates the durable local node
from inbound protocol surfaces such as HTTP. The browser experience needs an
equally explicit source location and vocabulary before Milestone 1 feature work
adds chat, scene, model, artifact, or settings surfaces.

## Decision

Browser frontend source will live under top-level `shell/web/`.

The Web Shell is the human-facing operating shell over the local branespace
substrate. It renders projections and emits user intent. It is not the kernel,
not the application core, and not durable truth.

The backend HTTP protocol surface remains under `branespace/surfaces/http/`.
Later production builds of the Web Shell may be packaged under
`branespace/assets/shell/`, but this ADR does not add those assets.

## Consequences

`shell/web/` is a future source boundary, not part of the Python package.

The shell must not know SQLite schemas, migration internals, Python service
internals, or plugin implementation modules.

The first Web Shell implementation should be a blank status shell. It should
not add chat UI, model calls, memory UI, Three.js, plugin frontend packages, or
frontend state that duplicates durable backend truth.
```

- [ ] **Step 3: Create ADR-007**

Create `docs/adr/ADR-007-plugin-source-catalog-is-inert.md` with:

```md
# ADR-007: Plugin Source Catalog Is Inert

Date: 2026-06-12

## Status

Accepted

## Context

Milestone 1 needs first-party plugin contracts before feature behavior. A
checked-out repository can contain plugin source manifests, but source presence
must not imply installation, enablement, activation, runtime loading, or active
capability provider registration.

The existing capability registry represents active providers. Feeding
source-discovered manifests into that registry would make declared capabilities
look invokable before lifecycle and policy checks exist.

## Decision

Top-level `plugins/` is a repo-local source catalog. It is not a Python package,
and it must not contain `plugins/__init__.py`.

Source catalog discovery reads `plugin.json` files as data from explicitly
supplied source roots. For now it discovers only `root/*/plugin.json`, sorts
roots and manifests deterministically, collects invalid manifests as clean
errors, and collects duplicate canonical IDs as conflicts.

Source discovery is not installation, enablement, activation, runtime loading,
or active capability provider registration.

`entrypoints: {}` is valid for source manifest validation. Runtime activation
validation is a separate future phase and may require backend or frontend
entrypoints depending on declared behavior.

The current manifest `type` field is non-authoritative metadata only. It must
not grant permissions, activate a plugin, make capabilities invokable, determine
trust, or replace explicit contracts. A later manifest revision may add plural
metadata such as `facets` or `categories` as catalog/search/UI hints.

## Consequences

`plugins/core.settings/plugin.json` can exist safely before runtime code.

Declared capabilities may be visible in a catalog, but they do not become active
providers and must not affect permission decisions.

Filesystem scanning stays out of the kernel. The kernel may validate manifest
data and define catalog objects; application composition code supplies roots,
scans paths, reads JSON files, and calls kernel validation.
```

- [ ] **Step 4: Update package-boundary docs**

Update `AGENTS.md`, `BRANESPACE_PROJECT_BLUEPRINT.md`, and `README.md` to describe:

```text
branespace/bootstrap/   built-in local startup code required before plugins exist
branespace/surfaces/    inbound protocol/access surfaces such as HTTP
plugins/                repo-local plugin source catalog, not a Python package
shell/                  future human-facing shells such as shell/web
```

Also state:

```text
top-level plugins/ must not contain plugins/__init__.py
branespace source modules must not import plugins or plugins.*
source discovery reads plugin.json files as data and does not import runtime modules
shell/web is future frontend source and is not part of the Python package
```

- [ ] **Step 5: Verify docs mention the new boundaries**

Run:

```sh
rg -n "shell/web|plugins/|source catalog|ADR-006|ADR-007" AGENTS.md README.md BRANESPACE_PROJECT_BLUEPRINT.md docs/adr
```

Expected: matching lines in docs and both new ADRs.

## Task 2: Source Manifest Validation Phase

**Files:**
- Modify: `branespace/kernel/domain/plugins.py`
- Modify: `branespace/kernel/services/plugins/manifest_loader.py`
- Modify: `tests/test_plugin_manifests.py`

- [ ] **Step 1: Write failing tests for source vs activation manifest validation**

Add to `tests/test_plugin_manifests.py`:

```python
    def test_source_manifest_validation_allows_empty_entrypoints(self) -> None:
        data = valid_manifest_data()
        data["id"] = "ai.branespace.core.settings"
        data["entrypoints"] = {}
        data["capabilities"] = {"provides": [], "requires": []}

        manifest = PluginManifest.from_source_mapping(data)

        self.assertEqual(manifest.id, "ai.branespace.core.settings")
        self.assertEqual(manifest.entrypoints, {})

    def test_activation_manifest_validation_still_requires_entrypoints(self) -> None:
        data = valid_manifest_data()
        data["entrypoints"] = {}

        with self.assertRaises(PluginManifestValidationError):
            PluginManifest.from_mapping(data)

    def test_type_is_non_authoritative_metadata(self) -> None:
        data = valid_manifest_data()
        data["type"] = "feature"

        manifest = PluginManifest.from_source_mapping(data)

        self.assertEqual(manifest.type, "feature")
        self.assertEqual(manifest.capabilities.provides[0].name, "conversation.create")
```

- [ ] **Step 2: Run the focused tests and verify failure**

Run:

```sh
.venv/bin/python -m unittest tests.test_plugin_manifests.PluginManifestTests.test_source_manifest_validation_allows_empty_entrypoints tests.test_plugin_manifests.PluginManifestTests.test_activation_manifest_validation_still_requires_entrypoints -v
```

Expected: failure because `PluginManifest.from_source_mapping` does not exist yet.

- [ ] **Step 3: Add validation phase support**

Modify `branespace/kernel/domain/plugins.py`.

Add import:

```python
from enum import StrEnum
```

Add near the existing constants:

```python
class ManifestValidationPhase(StrEnum):
    SOURCE = "source"
    ACTIVATION = "activation"
```

Change `PluginManifest` construction methods to:

```python
    @classmethod
    def from_mapping(cls, value: Mapping[str, Any]) -> PluginManifest:
        return cls.from_mapping_for_phase(value, phase=ManifestValidationPhase.ACTIVATION)

    @classmethod
    def from_source_mapping(cls, value: Mapping[str, Any]) -> PluginManifest:
        return cls.from_mapping_for_phase(value, phase=ManifestValidationPhase.SOURCE)

    @classmethod
    def from_mapping_for_phase(
        cls,
        value: Mapping[str, Any],
        *,
        phase: ManifestValidationPhase,
    ) -> PluginManifest:
        if not isinstance(value, Mapping):
            raise PluginManifestValidationError("plugin manifest must be an object.")

        validate_manifest_fields(value)
        plugin_id = validate_identifier("id", value["id"])
        plugin_name = validate_non_empty_string("name", value["name"])
        plugin_version = validate_version(value["version"])
        plugin_type = validate_identifier("type", value["type"])

        return cls(
            id=plugin_id,
            name=plugin_name,
            version=plugin_version,
            type=plugin_type,
            entrypoints=validate_entrypoints(
                value["entrypoints"],
                allow_empty=phase is ManifestValidationPhase.SOURCE,
            ),
            capabilities=PluginCapabilities.from_value(value["capabilities"]),
            brane_types=validate_identifier_sequence("brane_types", value["brane_types"]),
            relation_types=validate_identifier_sequence(
                "relation_types",
                value["relation_types"],
            ),
            event_types=validate_identifier_sequence("event_types", value["event_types"]),
            projections=validate_identifier_sequence("projections", value["projections"]),
            streams=validate_identifier_sequence("streams", value["streams"]),
            permissions=validate_identifier_sequence("permissions", value["permissions"]),
            migrations=validate_migrations(value["migrations"]),
            settings_schema=validate_settings_schema(value["settings_schema"]),
        )
```

Replace `validate_entrypoints` with:

```python
def validate_entrypoints(value: Any, *, allow_empty: bool = False) -> Mapping[str, str]:
    if not isinstance(value, Mapping):
        raise PluginManifestValidationError("entrypoints must be an object.")
    if not value and not allow_empty:
        raise PluginManifestValidationError("entrypoints must not be empty.")

    entrypoints: dict[str, str] = {}
    for key, target in value.items():
        entrypoint_name = validate_identifier("entrypoints key", key)
        entrypoints[entrypoint_name] = validate_non_empty_string(
            f"entrypoints.{entrypoint_name}",
            target,
        )
    return MappingProxyType(entrypoints)
```

- [ ] **Step 4: Add source loader**

Modify `branespace/kernel/services/plugins/manifest_loader.py` to import `ManifestValidationPhase` and support source validation:

```python
from branespace.kernel.domain.plugins import (
    ManifestValidationPhase,
    PluginManifest,
    PluginManifestValidationError,
)
```

Replace `load_plugin_manifest` with:

```python
def load_plugin_manifest(
    path: str | Path,
    *,
    phase: ManifestValidationPhase = ManifestValidationPhase.ACTIVATION,
) -> PluginManifest:
    manifest_path = Path(path)
    try:
        value = json.loads(manifest_path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise PluginManifestValidationError("plugin manifest must be valid JSON.") from exc

    if not isinstance(value, Mapping):
        raise PluginManifestValidationError("plugin manifest must be a JSON object.")

    if phase is ManifestValidationPhase.SOURCE:
        return PluginManifest.from_source_mapping(dict(value))
    return PluginManifest.from_mapping(dict(value))
```

- [ ] **Step 5: Run focused manifest tests**

Run:

```sh
.venv/bin/python -m unittest tests.test_plugin_manifests -v
```

Expected: all plugin manifest tests pass.

## Task 3: Capability Catalog Separate From Active Registry

**Files:**
- Create: `branespace/kernel/services/capabilities/catalog.py`
- Create: `tests/test_capability_catalog.py`

- [ ] **Step 1: Write failing capability catalog tests**

Create `tests/test_capability_catalog.py`:

```python
from __future__ import annotations

import unittest

from branespace.kernel.domain.permissions import RiskClass
from branespace.kernel.domain.plugins import PluginManifest
from branespace.kernel.services.capabilities.catalog import CapabilityCatalog
from branespace.kernel.services.capabilities.registry import (
    ActiveCapabilityRegistry,
    CapabilityNotFoundError,
)


class CapabilityCatalogTests(unittest.TestCase):
    def test_catalog_lists_declared_capabilities_without_activating_providers(self) -> None:
        manifest = plugin_manifest(
            "ai.branespace.fixture.fake",
            provides=("fixture.fake.run",),
            requires=("fixture.fake.read",),
        )

        catalog = CapabilityCatalog.from_manifests([manifest])
        active_registry = ActiveCapabilityRegistry()

        self.assertEqual(catalog.providers_for("fixture.fake.run"), ("ai.branespace.fixture.fake",))
        self.assertEqual(catalog.required_by("fixture.fake.read"), ("ai.branespace.fixture.fake",))
        self.assertEqual(active_registry.providers_for("fixture.fake.run"), ())
        with self.assertRaises(CapabilityNotFoundError):
            active_registry.provider_for("fixture.fake.run")

    def test_catalog_exposes_declared_provider_metadata(self) -> None:
        manifest = plugin_manifest("ai.branespace.fixture.fake", provides=("fixture.fake.run",))

        catalog = CapabilityCatalog.from_manifests([manifest])
        declarations = catalog.provided_declarations_for("fixture.fake.run")

        self.assertEqual(len(declarations), 1)
        self.assertEqual(declarations[0].capability_name, "fixture.fake.run")
        self.assertEqual(declarations[0].plugin_id, "ai.branespace.fixture.fake")
        self.assertEqual(declarations[0].risk_class, RiskClass.LOW)


def plugin_manifest(
    plugin_id: str,
    *,
    provides: tuple[str, ...] = (),
    requires: tuple[str, ...] = (),
) -> PluginManifest:
    return PluginManifest.from_source_mapping(
        {
            "id": plugin_id,
            "name": plugin_id,
            "version": "0.1.0",
            "type": "feature",
            "entrypoints": {},
            "capabilities": {
                "provides": [
                    {"name": capability_name, "risk_class": RiskClass.LOW.value}
                    for capability_name in provides
                ],
                "requires": list(requires),
            },
            "brane_types": [],
            "relation_types": [],
            "event_types": [],
            "projections": [],
            "streams": [],
            "permissions": [],
            "migrations": [],
            "settings_schema": {},
        }
    )


if __name__ == "__main__":
    unittest.main()
```

- [ ] **Step 2: Run the new tests and verify failure**

Run:

```sh
.venv/bin/python -m unittest tests.test_capability_catalog -v
```

Expected: import failure because `branespace.kernel.services.capabilities.catalog` does not exist.

- [ ] **Step 3: Implement the catalog-only capability service**

Create `branespace/kernel/services/capabilities/catalog.py`:

```python
from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from enum import StrEnum

from branespace.kernel.domain.permissions import RiskClass
from branespace.kernel.domain.plugins import PluginManifest


class CapabilityDeclarationDirection(StrEnum):
    PROVIDES = "provides"
    REQUIRES = "requires"


@dataclass(frozen=True)
class CapabilityDeclaration:
    capability_name: str
    plugin_id: str
    direction: CapabilityDeclarationDirection
    risk_class: RiskClass | None = None

    def __post_init__(self) -> None:
        object.__setattr__(self, "capability_name", require_non_empty("capability_name", self.capability_name))
        object.__setattr__(self, "plugin_id", require_non_empty("plugin_id", self.plugin_id))
        object.__setattr__(self, "direction", validate_direction(self.direction))
        if self.direction is CapabilityDeclarationDirection.PROVIDES and self.risk_class is None:
            raise CapabilityCatalogError("provided capability declarations require risk_class.")
        if self.risk_class is not None and not isinstance(self.risk_class, RiskClass):
            raise CapabilityCatalogError("risk_class must be a RiskClass value.")


class CapabilityCatalogError(ValueError):
    """Raised when declared capability catalog data is invalid."""


class CapabilityCatalog:
    def __init__(self, declarations: Iterable[CapabilityDeclaration] = ()) -> None:
        self._declarations = tuple(declarations)

    @classmethod
    def from_manifests(cls, manifests: Iterable[PluginManifest]) -> CapabilityCatalog:
        declarations: list[CapabilityDeclaration] = []
        for manifest in manifests:
            for provided in manifest.capabilities.provides:
                declarations.append(
                    CapabilityDeclaration(
                        capability_name=provided.name,
                        plugin_id=manifest.id,
                        direction=CapabilityDeclarationDirection.PROVIDES,
                        risk_class=provided.risk_class,
                    )
                )
            for required in manifest.capabilities.requires:
                declarations.append(
                    CapabilityDeclaration(
                        capability_name=required,
                        plugin_id=manifest.id,
                        direction=CapabilityDeclarationDirection.REQUIRES,
                    )
                )
        return cls(declarations)

    def declarations(self) -> tuple[CapabilityDeclaration, ...]:
        return self._declarations

    def provided_declarations_for(self, capability_name: str) -> tuple[CapabilityDeclaration, ...]:
        return tuple(
            sorted(
                (
                    declaration
                    for declaration in self._declarations
                    if declaration.capability_name == capability_name
                    and declaration.direction is CapabilityDeclarationDirection.PROVIDES
                ),
                key=lambda declaration: declaration.plugin_id,
            )
        )

    def providers_for(self, capability_name: str) -> tuple[str, ...]:
        return tuple(
            sorted(
                {
                    declaration.plugin_id
                    for declaration in self.provided_declarations_for(capability_name)
                }
            )
        )

    def required_by(self, capability_name: str) -> tuple[str, ...]:
        return tuple(
            sorted(
                {
                    declaration.plugin_id
                    for declaration in self._declarations
                    if declaration.capability_name == capability_name
                    and declaration.direction is CapabilityDeclarationDirection.REQUIRES
                }
            )
        )


def require_non_empty(field_name: str, value: str) -> str:
    if not isinstance(value, str):
        raise CapabilityCatalogError(f"{field_name} must be a string.")
    if value != value.strip() or not value:
        raise CapabilityCatalogError(f"{field_name} must not be empty or padded.")
    return value


def validate_direction(value: CapabilityDeclarationDirection | str) -> CapabilityDeclarationDirection:
    if isinstance(value, CapabilityDeclarationDirection):
        return value
    if isinstance(value, str):
        try:
            return CapabilityDeclarationDirection(value)
        except ValueError as exc:
            raise CapabilityCatalogError("capability declaration direction is not supported.") from exc
    raise CapabilityCatalogError("capability declaration direction must be a string.")
```

- [ ] **Step 4: Run capability catalog tests**

Run:

```sh
.venv/bin/python -m unittest tests.test_capability_catalog -v
```

Expected: both tests pass.

## Task 4: Source Catalog Domain Objects

**Files:**
- Create: `branespace/kernel/services/plugins/source_catalog.py`
- Test: `tests/test_plugin_source_catalog.py`

- [ ] **Step 1: Create source catalog domain object tests**

Create the first section of `tests/test_plugin_source_catalog.py`:

```python
from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

from branespace.app.runtime.plugin_sources import discover_source_plugins
from branespace.kernel.services.capabilities.registry import ActiveCapabilityRegistry
from branespace.kernel.services.plugins.source_catalog import PluginLifecycleState

PROJECT_ROOT = Path(__file__).resolve().parents[1]


class PluginSourceCatalogTests(unittest.TestCase):
    def test_source_record_is_source_discovered_only(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir) / "plugins"
            write_manifest(root / "core.settings" / "plugin.json", plugin_id="ai.branespace.core.settings")

            discovery = discover_source_plugins([root])

        self.assertEqual(discovery.errors, ())
        self.assertEqual(discovery.conflicts, ())
        self.assertEqual(len(discovery.records), 1)
        record = discovery.records[0]
        self.assertEqual(record.manifest.id, "ai.branespace.core.settings")
        self.assertEqual(record.lifecycle_states, frozenset({PluginLifecycleState.SOURCE_DISCOVERED}))
        self.assertNotIn(PluginLifecycleState.INSTALLED, record.lifecycle_states)
        self.assertNotIn(PluginLifecycleState.ENABLED, record.lifecycle_states)
        self.assertNotIn(PluginLifecycleState.ACTIVATED, record.lifecycle_states)
        self.assertNotIn(PluginLifecycleState.RUNTIME_LOADED, record.lifecycle_states)
```

Append helper functions to the same file:

```python
def write_manifest(
    path: Path,
    *,
    plugin_id: str,
    provides: tuple[str, ...] = (),
    entrypoints: dict[str, str] | None = None,
) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(
            {
                "id": plugin_id,
                "name": plugin_id,
                "version": "0.1.0",
                "type": "feature",
                "entrypoints": entrypoints if entrypoints is not None else {},
                "capabilities": {
                    "provides": [
                        {"name": capability_name, "risk_class": "low"}
                        for capability_name in provides
                    ],
                    "requires": [],
                },
                "brane_types": [],
                "relation_types": [],
                "event_types": [],
                "projections": [],
                "streams": [],
                "permissions": [],
                "migrations": [],
                "settings_schema": {},
            }
        ),
        encoding="utf-8",
    )


if __name__ == "__main__":
    unittest.main()
```

- [ ] **Step 2: Run the new test and verify failure**

Run:

```sh
.venv/bin/python -m unittest tests.test_plugin_source_catalog.PluginSourceCatalogTests.test_source_record_is_source_discovered_only -v
```

Expected: import failure because `branespace.app.runtime.plugin_sources` and `source_catalog` do not exist.

- [ ] **Step 3: Implement source catalog domain objects**

Create `branespace/kernel/services/plugins/source_catalog.py`:

```python
from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum

from branespace.kernel.domain.plugins import PluginManifest


class PluginLifecycleState(StrEnum):
    SOURCE_DISCOVERED = "source_discovered"
    INSTALLED = "installed"
    ENABLED = "enabled"
    ACTIVATED = "activated"
    RUNTIME_LOADED = "runtime_loaded"
    DISABLED = "disabled"
    FAILED = "failed"


SOURCE_DISCOVERED_ONLY = frozenset({PluginLifecycleState.SOURCE_DISCOVERED})


@dataclass(frozen=True)
class SourcePluginRecord:
    source_root: str
    manifest_path: str
    manifest: PluginManifest
    lifecycle_states: frozenset[PluginLifecycleState] = SOURCE_DISCOVERED_ONLY

    def __post_init__(self) -> None:
        object.__setattr__(self, "source_root", require_non_empty("source_root", self.source_root))
        object.__setattr__(self, "manifest_path", require_non_empty("manifest_path", self.manifest_path))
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
        object.__setattr__(self, "source_root", require_non_empty("source_root", self.source_root))
        object.__setattr__(self, "manifest_path", require_non_empty("manifest_path", self.manifest_path))
        object.__setattr__(self, "message", require_non_empty("message", self.message))


@dataclass(frozen=True)
class SourceManifestConflict:
    canonical_id: str
    manifest_paths: tuple[str, ...]

    def __post_init__(self) -> None:
        object.__setattr__(self, "canonical_id", require_non_empty("canonical_id", self.canonical_id))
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
```

- [ ] **Step 4: Implement app-layer source discovery**

Create `branespace/app/runtime/plugin_sources.py`:

```python
from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable
from pathlib import Path

from branespace.kernel.domain.plugins import (
    ManifestValidationPhase,
    PluginManifestValidationError,
)
from branespace.kernel.services.plugins.manifest_loader import load_plugin_manifest
from branespace.kernel.services.plugins.source_catalog import (
    SourceManifestConflict,
    SourceManifestError,
    SourcePluginDiscovery,
    SourcePluginRecord,
)


def discover_source_plugins(source_roots: Iterable[str | Path]) -> SourcePluginDiscovery:
    records: list[SourcePluginRecord] = []
    errors: list[SourceManifestError] = []

    roots = tuple(sorted((Path(root) for root in source_roots), key=lambda path: str(path)))
    for root in roots:
        if not root.is_dir():
            errors.append(
                SourceManifestError(
                    source_root=str(root),
                    manifest_path=str(root),
                    message="source root is not a directory",
                )
            )
            continue

        for manifest_path in source_manifest_paths(root):
            try:
                manifest = load_plugin_manifest(manifest_path, phase=ManifestValidationPhase.SOURCE)
            except (OSError, PluginManifestValidationError) as exc:
                errors.append(
                    SourceManifestError(
                        source_root=str(root),
                        manifest_path=str(manifest_path),
                        message=str(exc),
                    )
                )
                continue

            records.append(
                SourcePluginRecord(
                    source_root=str(root),
                    manifest_path=str(manifest_path),
                    manifest=manifest,
                )
            )

    conflicts = source_manifest_conflicts(records)
    conflict_ids = {conflict.canonical_id for conflict in conflicts}
    unique_records = tuple(record for record in records if record.manifest.id not in conflict_ids)

    return SourcePluginDiscovery(
        records=unique_records,
        errors=tuple(errors),
        conflicts=tuple(conflicts),
    )


def source_manifest_paths(root: Path) -> tuple[Path, ...]:
    return tuple(sorted(root.glob("*/plugin.json"), key=lambda path: str(path)))


def source_manifest_conflicts(
    records: Iterable[SourcePluginRecord],
) -> tuple[SourceManifestConflict, ...]:
    paths_by_id: dict[str, list[str]] = defaultdict(list)
    for record in records:
        paths_by_id[record.manifest.id].append(record.manifest_path)

    return tuple(
        SourceManifestConflict(canonical_id=canonical_id, manifest_paths=tuple(paths))
        for canonical_id, paths in sorted(paths_by_id.items())
        if len(paths) > 1
    )
```

- [ ] **Step 5: Run the lifecycle test**

Run:

```sh
.venv/bin/python -m unittest tests.test_plugin_source_catalog.PluginSourceCatalogTests.test_source_record_is_source_discovered_only -v
```

Expected: pass.

## Task 5: Deterministic Explicit Source Discovery Tests

**Files:**
- Modify: `tests/test_plugin_source_catalog.py`
- Modify: `branespace/app/runtime/plugin_sources.py` if a test exposes a defect

- [ ] **Step 1: Add tests for explicit roots, deterministic order, errors, conflicts, and no runtime imports**

Add these methods to `PluginSourceCatalogTests`:

```python
    def test_discovery_uses_only_explicit_source_roots(self) -> None:
        discovery = discover_source_plugins([])

        self.assertEqual(discovery.records, ())
        self.assertEqual(discovery.errors, ())
        self.assertEqual(discovery.conflicts, ())

    def test_discovery_reads_root_child_plugin_json_only_in_sorted_order(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            first_root = Path(tmpdir) / "b_root"
            second_root = Path(tmpdir) / "a_root"
            write_manifest(first_root / "z.plugin" / "plugin.json", plugin_id="ai.branespace.z")
            write_manifest(first_root / "a.plugin" / "plugin.json", plugin_id="ai.branespace.a")
            write_manifest(second_root / "m.plugin" / "plugin.json", plugin_id="ai.branespace.m")
            write_manifest(
                second_root / "nested" / "ignored.plugin" / "plugin.json",
                plugin_id="ai.branespace.ignored",
            )

            discovery = discover_source_plugins([first_root, second_root])

        self.assertEqual(discovery.errors, ())
        self.assertEqual(discovery.conflicts, ())
        self.assertEqual(
            [record.manifest.id for record in discovery.records],
            ["ai.branespace.m", "ai.branespace.a", "ai.branespace.z"],
        )

    def test_invalid_manifests_are_collected_as_clean_errors(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir) / "plugins"
            invalid_manifest = root / "broken.plugin" / "plugin.json"
            invalid_manifest.parent.mkdir(parents=True)
            invalid_manifest.write_text("[]", encoding="utf-8")

            discovery = discover_source_plugins([root])

        self.assertEqual(discovery.records, ())
        self.assertEqual(discovery.conflicts, ())
        self.assertEqual(len(discovery.errors), 1)
        self.assertEqual(discovery.errors[0].manifest_path, str(invalid_manifest))
        self.assertIn("plugin manifest must be a JSON object", discovery.errors[0].message)

    def test_duplicate_canonical_ids_are_collected_as_conflicts(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir) / "plugins"
            write_manifest(root / "one.plugin" / "plugin.json", plugin_id="ai.branespace.duplicate")
            write_manifest(root / "two.plugin" / "plugin.json", plugin_id="ai.branespace.duplicate")

            discovery = discover_source_plugins([root])

        self.assertEqual(discovery.records, ())
        self.assertEqual(discovery.errors, ())
        self.assertEqual(len(discovery.conflicts), 1)
        self.assertEqual(discovery.conflicts[0].canonical_id, "ai.branespace.duplicate")
        self.assertEqual(len(discovery.conflicts[0].manifest_paths), 2)

    def test_source_discovery_does_not_import_runtime_entrypoints(self) -> None:
        module_name = "fixture_runtime_should_not_import"
        sys.modules.pop(module_name, None)
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir) / "plugins"
            runtime_module = Path(tmpdir) / f"{module_name}.py"
            runtime_module.write_text("raise AssertionError('runtime imported')\n", encoding="utf-8")
            write_manifest(
                root / "runtime.plugin" / "plugin.json",
                plugin_id="ai.branespace.runtime_fixture",
                entrypoints={"python": f"{module_name}:Plugin"},
            )
            sys.path.insert(0, tmpdir)
            try:
                discovery = discover_source_plugins([root])
            finally:
                sys.path.remove(tmpdir)

        self.assertEqual(discovery.errors, ())
        self.assertEqual(discovery.conflicts, ())
        self.assertEqual([record.manifest.id for record in discovery.records], ["ai.branespace.runtime_fixture"])
        self.assertNotIn(module_name, sys.modules)

    def test_declared_source_capabilities_are_not_active_providers(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir) / "plugins"
            write_manifest(
                root / "fake.plugin" / "plugin.json",
                plugin_id="ai.branespace.fixture.fake",
                provides=("fixture.fake.run",),
            )

            discovery = discover_source_plugins([root])

        active_registry = ActiveCapabilityRegistry()
        self.assertEqual(discovery.records[0].manifest.capabilities.provides[0].name, "fixture.fake.run")
        self.assertEqual(active_registry.providers_for("fixture.fake.run"), ())
```

- [ ] **Step 2: Run source catalog tests**

Run:

```sh
.venv/bin/python -m unittest tests.test_plugin_source_catalog -v
```

Expected: all source catalog tests pass.

## Task 6: First Inert Core Settings Source Manifest

**Files:**
- Create: `plugins/core.settings/plugin.json`
- Modify: `tests/test_plugin_source_catalog.py`

- [ ] **Step 1: Add the inert manifest**

Create `plugins/core.settings/plugin.json`:

```json
{
  "id": "ai.branespace.core.settings",
  "name": "Core Settings",
  "version": "0.1.0",
  "type": "feature",
  "entrypoints": {},
  "capabilities": {
    "provides": [],
    "requires": []
  },
  "brane_types": [],
  "relation_types": [],
  "event_types": [],
  "projections": [],
  "streams": [],
  "permissions": [],
  "migrations": [],
  "settings_schema": {}
}
```

- [ ] **Step 2: Add repository fixture discovery test**

Add to `PluginSourceCatalogTests`:

```python
    def test_repository_core_settings_manifest_is_source_discoverable(self) -> None:
        discovery = discover_source_plugins([PROJECT_ROOT / "plugins"])

        discovered_ids = {record.manifest.id for record in discovery.records}

        self.assertIn("ai.branespace.core.settings", discovered_ids)
        self.assertEqual(discovery.errors, ())
        self.assertEqual(discovery.conflicts, ())
```

- [ ] **Step 3: Run repository fixture test**

Run:

```sh
.venv/bin/python -m unittest tests.test_plugin_source_catalog.PluginSourceCatalogTests.test_repository_core_settings_manifest_is_source_discoverable -v
```

Expected: pass.

## Task 7: Architecture Boundary Tests

**Files:**
- Modify: `tests/test_architecture.py`

- [ ] **Step 1: Add tests for top-level plugin boundary**

Add to `ArchitectureBoundaryTests`:

```python
    def test_top_level_plugins_is_source_catalog_not_python_package(self) -> None:
        plugins_path = PROJECT_ROOT / "plugins"
        self.assertTrue(plugins_path.is_dir())
        self.assertFalse((plugins_path / "__init__.py").exists())

    def test_branespace_source_does_not_import_top_level_plugins(self) -> None:
        offenders = []
        for path in python_source_files():
            for imported_name in imported_module_names(path):
                if imported_name == "plugins" or imported_name.startswith("plugins."):
                    offenders.append(f"{path.relative_to(PACKAGE_ROOT)} imports {imported_name}")

        self.assertEqual(offenders, [])
```

In `test_http_surface_does_not_import_concrete_layers`, extend `forbidden_prefixes` with `"plugins"` by checking both exact and dotted names:

```python
                if imported_name == "plugins" or imported_name.startswith(forbidden_prefixes):
                    offenders.append(f"{path.relative_to(PACKAGE_ROOT)} imports {imported_name}")
```

If that expression becomes unclear, use a helper:

```python
def imports_forbidden_prefix(imported_name: str, forbidden_prefixes: tuple[str, ...]) -> bool:
    return any(
        imported_name == prefix or imported_name.startswith(f"{prefix}.")
        for prefix in forbidden_prefixes
    )
```

- [ ] **Step 2: Run architecture tests**

Run:

```sh
.venv/bin/python -m unittest tests.test_architecture -v
```

Expected: all architecture tests pass.

## Task 8: Full Verification

**Files:**
- No source edits unless verification exposes a defect.

- [ ] **Step 1: Run full unit test suite**

Run:

```sh
.venv/bin/python -m unittest discover -s tests -v
```

Expected: all tests pass.

- [ ] **Step 2: Run Ruff lint**

Run:

```sh
.venv/bin/python -m ruff check .
```

Expected: `All checks passed!`

- [ ] **Step 3: Run Ruff format check**

Run:

```sh
.venv/bin/python -m ruff format --check .
```

Expected: all files already formatted.

- [ ] **Step 4: Run dependency check**

Run:

```sh
.venv/bin/python -m pip check
```

Expected: no broken requirements.

- [ ] **Step 5: Run whitespace diff check**

Run:

```sh
git diff --check
```

Expected: no output and exit code 0.

- [ ] **Step 6: Inspect final diff**

Run:

```sh
git status --short
git diff --stat
```

Expected: only the planned docs, plugin manifest, source catalog, capability catalog, and tests changed.

## Task 9: Optional Version-Control Checkpoint

**Files:**
- All files modified by Tasks 1-8.

- [ ] **Step 1: Stage files only if the user asks for a commit**

Run:

```sh
git add AGENTS.md BRANESPACE_PROJECT_BLUEPRINT.md README.md docs/adr/ADR-006-web-shell-lives-under-shell-web.md docs/adr/ADR-007-plugin-source-catalog-is-inert.md plugins/core.settings/plugin.json branespace/kernel/domain/plugins.py branespace/kernel/services/plugins/manifest_loader.py branespace/kernel/services/plugins/source_catalog.py branespace/kernel/services/capabilities/catalog.py branespace/app/runtime/plugin_sources.py tests/test_architecture.py tests/test_plugin_manifests.py tests/test_plugin_source_catalog.py tests/test_capability_catalog.py
```

- [ ] **Step 2: Commit only if the user asks for a commit**

Run:

```sh
git commit -m "feat: add inert plugin source catalog"
```

Expected: commit succeeds after full verification.

## Self-Review Checklist

- The plan keeps filesystem scanning out of the kernel.
- The plan keeps source-discovered manifests out of `ActiveCapabilityRegistry`.
- The plan preserves activation validation by keeping `PluginManifest.from_mapping(...)` strict.
- The plan uses `PluginManifest.from_source_mapping(...)` for inert source manifests.
- The plan does not add frontend tooling or shell scaffold.
- The plan does not add runtime plugin code or migrations.
- The plan documents `type` as non-authoritative metadata and does not add `facets` in this slice.
