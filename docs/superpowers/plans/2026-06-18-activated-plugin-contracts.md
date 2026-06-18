# Activated Plugin Contracts Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Build a read-only activated-contract read model derived from enabled lifecycle state, current activation events, and matching source manifests.

**Architecture:** The kernel gets one inert selector that returns currently activated manifest identities. App services compose filesystem discovery, lifecycle reads, event folding, and existing declared catalog builders into transport-neutral DTOs. HTTP exposes one read-only inspection endpoint through the existing surface protocol pattern.

**Tech Stack:** Python 3.14, dataclasses, unittest, FastAPI TestClient, SQLite data-layer read helpers, existing plugin manifest and activation services.

---

## File Structure

- Create `branespace/kernel/services/plugins/activated_contracts.py`: pure kernel read-model selector over lifecycle records, activation candidates, and folded activation statuses.
- Create `tests/test_activated_plugin_contracts.py`: kernel unit tests for current activation matching, disabled/stale/failure suppression, invalid candidates, and inert capability behavior.
- Create `branespace/app/services/activated_plugin_contracts/__init__.py`: exports the app query and DTO result types.
- Create `branespace/app/services/activated_plugin_contracts/dtos.py`: transport-neutral result dataclasses for activated capabilities, contracts, settings schemas, and diagnostics.
- Create `branespace/app/services/activated_plugin_contracts/queries.py`: app composition that derives activated manifests and builds existing catalog projections from those manifests only.
- Create `tests/test_activated_plugin_contract_queries.py`: integration tests against temporary homes, source manifests, lifecycle rows, and activation events.
- Create `branespace/surfaces/http/contracts/activated_plugin_contracts.py`: HTTP surface protocol and projection dataclasses.
- Create `branespace/app/server/activated_plugin_contracts.py`: app/server adapter from app DTOs to HTTP projection dataclasses.
- Create `branespace/surfaces/http/schemas/activated_plugin_contracts.py`: Pydantic response schema.
- Create `branespace/surfaces/http/routes/activated_plugin_contracts.py`: read-only `GET /api/v1/activated-plugin-contracts`.
- Create `tests/test_http_activated_plugin_contracts.py`: HTTP surface tests for activated-only output and no app-home creation when the database is absent.
- Modify `branespace/app/server/main.py`: wire `AppActivatedPluginContractReader` into `HttpServices`.
- Modify `branespace/surfaces/http/application/asgi.py`: include the new router.
- Modify `branespace/surfaces/http/contracts/services.py`: add optional activated-contract reader protocol field.
- Modify `tests/test_architecture.py`: add guardrails that activated-contract paths do not import runtime code, plugin migrations, or `ActiveCapabilityRegistry`.

---

### Task 1: Kernel Activated Manifest Selector

**Files:**
- Create: `branespace/kernel/services/plugins/activated_contracts.py`
- Test: `tests/test_activated_plugin_contracts.py`

- [ ] **Step 1: Write the failing kernel tests**

Create `tests/test_activated_plugin_contracts.py` with these cases:

```python
from __future__ import annotations

import unittest

from branespace.kernel.domain.permissions import RiskClass
from branespace.kernel.domain.plugins import (
    PluginLifecycleRecord,
    PluginLifecycleState,
    PluginManifest,
)
from branespace.kernel.services.plugins.activated_contracts import (
    currently_activated_plugin_manifests,
)
from branespace.kernel.services.plugins.activation import (
    PluginActivationStatus,
    manifest_contract_digest,
)
from branespace.kernel.services.plugins.activation_preflight import (
    ActivationManifestCandidate,
)


class ActivatedPluginContractsTests(unittest.TestCase):
    def test_selects_enabled_plugin_with_current_activation_identity(self) -> None:
        manifest = plugin_manifest(
            "ai.branespace.fixture.chat",
            provides=("fixture.chat.respond",),
            brane_types=("fixture.chat.message",),
        )
        manifest_path = "/fixture/plugins/chat/plugin.json"
        records = currently_activated_plugin_manifests(
            lifecycle_records=(
                lifecycle_record(
                    "ai.branespace.fixture.chat",
                    state=PluginLifecycleState.ENABLED,
                    manifest_path=manifest_path,
                ),
            ),
            activation_candidates=(
                ActivationManifestCandidate(
                    plugin_id="ai.branespace.fixture.chat",
                    manifest_path=manifest_path,
                    manifest=manifest,
                ),
            ),
            activation_statuses={
                "ai.branespace.fixture.chat": activation_status(
                    "ai.branespace.fixture.chat",
                    manifest=manifest,
                    manifest_path=manifest_path,
                    activated=True,
                )
            },
        )

        self.assertEqual(len(records), 1)
        self.assertEqual(records[0].plugin_id, "ai.branespace.fixture.chat")
        self.assertEqual(records[0].manifest, manifest)
        self.assertEqual(records[0].manifest_path, manifest_path)
        self.assertEqual(records[0].manifest_digest, manifest_contract_digest(manifest))

    def test_ignores_disabled_stale_failed_and_invalid_candidates(self) -> None:
        current = plugin_manifest("ai.branespace.fixture.current")
        changed = plugin_manifest(
            "ai.branespace.fixture.changed",
            brane_types=("fixture.changed",),
        )
        stale = plugin_manifest("ai.branespace.fixture.stale")
        failed = plugin_manifest("ai.branespace.fixture.failed")
        invalid_path = "/fixture/plugins/invalid/plugin.json"

        records = currently_activated_plugin_manifests(
            lifecycle_records=(
                lifecycle_record(
                    "ai.branespace.fixture.current",
                    state=PluginLifecycleState.ENABLED,
                    manifest_path="/fixture/plugins/current/plugin.json",
                ),
                lifecycle_record(
                    "ai.branespace.fixture.disabled",
                    state=PluginLifecycleState.DISABLED,
                    manifest_path="/fixture/plugins/disabled/plugin.json",
                ),
                lifecycle_record(
                    "ai.branespace.fixture.changed",
                    state=PluginLifecycleState.ENABLED,
                    manifest_path="/fixture/plugins/changed/plugin.json",
                ),
                lifecycle_record(
                    "ai.branespace.fixture.failed",
                    state=PluginLifecycleState.ENABLED,
                    manifest_path="/fixture/plugins/failed/plugin.json",
                ),
                lifecycle_record(
                    "ai.branespace.fixture.invalid",
                    state=PluginLifecycleState.ENABLED,
                    manifest_path=invalid_path,
                ),
            ),
            activation_candidates=(
                ActivationManifestCandidate(
                    plugin_id="ai.branespace.fixture.current",
                    manifest_path="/fixture/plugins/current/plugin.json",
                    manifest=current,
                ),
                ActivationManifestCandidate(
                    plugin_id="ai.branespace.fixture.disabled",
                    manifest_path="/fixture/plugins/disabled/plugin.json",
                    manifest=plugin_manifest("ai.branespace.fixture.disabled"),
                ),
                ActivationManifestCandidate(
                    plugin_id="ai.branespace.fixture.changed",
                    manifest_path="/fixture/plugins/changed/plugin.json",
                    manifest=changed,
                ),
                ActivationManifestCandidate(
                    plugin_id="ai.branespace.fixture.failed",
                    manifest_path="/fixture/plugins/failed/plugin.json",
                    manifest=failed,
                ),
                ActivationManifestCandidate(
                    plugin_id="ai.branespace.fixture.invalid",
                    manifest_path=invalid_path,
                    validation_error="entrypoints must not be empty.",
                ),
            ),
            activation_statuses={
                "ai.branespace.fixture.current": activation_status(
                    "ai.branespace.fixture.current",
                    manifest=current,
                    manifest_path="/fixture/plugins/current/plugin.json",
                    activated=True,
                ),
                "ai.branespace.fixture.disabled": activation_status(
                    "ai.branespace.fixture.disabled",
                    manifest=plugin_manifest("ai.branespace.fixture.disabled"),
                    manifest_path="/fixture/plugins/disabled/plugin.json",
                    activated=True,
                ),
                "ai.branespace.fixture.changed": activation_status(
                    "ai.branespace.fixture.changed",
                    manifest=stale,
                    manifest_path="/fixture/plugins/changed/plugin.json",
                    activated=True,
                ),
                "ai.branespace.fixture.failed": activation_status(
                    "ai.branespace.fixture.failed",
                    manifest=failed,
                    manifest_path="/fixture/plugins/failed/plugin.json",
                    activated=False,
                    failure_code="activation_manifest_invalid",
                ),
            },
        )

        self.assertEqual(
            [record.plugin_id for record in records],
            ["ai.branespace.fixture.current"],
        )

    def test_multiple_activated_capability_providers_are_only_admitted_manifests(self) -> None:
        first = plugin_manifest("ai.branespace.fixture.openai", provides=("model.infer",))
        second = plugin_manifest("ai.branespace.fixture.ollama", provides=("model.infer",))

        records = currently_activated_plugin_manifests(
            lifecycle_records=(
                lifecycle_record(
                    "ai.branespace.fixture.openai",
                    state=PluginLifecycleState.ENABLED,
                    manifest_path="/fixture/plugins/openai/plugin.json",
                ),
                lifecycle_record(
                    "ai.branespace.fixture.ollama",
                    state=PluginLifecycleState.ENABLED,
                    manifest_path="/fixture/plugins/ollama/plugin.json",
                ),
            ),
            activation_candidates=(
                ActivationManifestCandidate(
                    plugin_id="ai.branespace.fixture.openai",
                    manifest_path="/fixture/plugins/openai/plugin.json",
                    manifest=first,
                ),
                ActivationManifestCandidate(
                    plugin_id="ai.branespace.fixture.ollama",
                    manifest_path="/fixture/plugins/ollama/plugin.json",
                    manifest=second,
                ),
            ),
            activation_statuses={
                "ai.branespace.fixture.openai": activation_status(
                    "ai.branespace.fixture.openai",
                    manifest=first,
                    manifest_path="/fixture/plugins/openai/plugin.json",
                    activated=True,
                ),
                "ai.branespace.fixture.ollama": activation_status(
                    "ai.branespace.fixture.ollama",
                    manifest=second,
                    manifest_path="/fixture/plugins/ollama/plugin.json",
                    activated=True,
                ),
            },
        )

        self.assertEqual(
            [record.plugin_id for record in records],
            ["ai.branespace.fixture.ollama", "ai.branespace.fixture.openai"],
        )


def lifecycle_record(
    plugin_id: str,
    *,
    state: PluginLifecycleState,
    manifest_path: str,
    version: str = "0.1.0",
) -> PluginLifecycleRecord:
    return PluginLifecycleRecord(
        plugin_id=plugin_id,
        name=plugin_id,
        version=version,
        state=state,
        source_root="/fixture/plugins",
        manifest_path=manifest_path,
        installed_at="2026-01-01T00:00:00Z",
        updated_at="2026-01-01T00:00:00Z",
    )


def activation_status(
    plugin_id: str,
    *,
    manifest: PluginManifest,
    manifest_path: str,
    activated: bool,
    failure_code: str | None = None,
) -> PluginActivationStatus:
    return PluginActivationStatus(
        plugin_id=plugin_id,
        activated=activated,
        version="0.1.0",
        manifest_path=manifest_path,
        manifest_digest=manifest_contract_digest(manifest),
        event_id=f"event-{plugin_id}",
        event_sequence=1,
        failure_code=failure_code,
    )


def plugin_manifest(
    plugin_id: str,
    *,
    provides: tuple[str, ...] = (),
    brane_types: tuple[str, ...] = (),
) -> PluginManifest:
    return PluginManifest.from_mapping(
        {
            "id": plugin_id,
            "name": plugin_id,
            "version": "0.1.0",
            "type": "feature",
            "entrypoints": {"python": "fixture.module:Plugin"},
            "capabilities": {
                "provides": [
                    {"name": name, "risk_class": RiskClass.LOW.value} for name in provides
                ],
                "requires": [],
            },
            "brane_types": list(brane_types),
            "relation_types": [],
            "event_types": [],
            "projections": [],
            "streams": [],
            "migrations": [],
            "settings_schema": {},
        }
    )


if __name__ == "__main__":
    unittest.main()
```

- [ ] **Step 2: Run the kernel test and verify it fails**

Run:

```bash
.venv/bin/python -m unittest tests.test_activated_plugin_contracts
```

Expected: `ModuleNotFoundError` for `branespace.kernel.services.plugins.activated_contracts`.

- [ ] **Step 3: Add the kernel selector**

Create `branespace/kernel/services/plugins/activated_contracts.py`:

```python
from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass

from branespace.kernel.domain.plugins import PluginLifecycleRecord, PluginManifest
from branespace.kernel.services.plugins.activation import (
    PluginActivationStatus,
    manifest_contract_digest,
    plugin_is_currently_activated,
)
from branespace.kernel.services.plugins.activation_preflight import (
    ActivationManifestCandidate,
)


@dataclass(frozen=True)
class ActivatedPluginManifest:
    plugin_id: str
    name: str
    version: str
    manifest_path: str
    manifest_digest: str
    manifest: PluginManifest


def currently_activated_plugin_manifests(
    *,
    lifecycle_records: Iterable[PluginLifecycleRecord],
    activation_candidates: Iterable[ActivationManifestCandidate],
    activation_statuses: Mapping[str, PluginActivationStatus],
) -> tuple[ActivatedPluginManifest, ...]:
    candidates_by_plugin_id = {
        candidate.plugin_id: candidate
        for candidate in activation_candidates
        if candidate.manifest is not None and candidate.manifest_path is not None
    }

    activated: list[ActivatedPluginManifest] = []
    for lifecycle_record in lifecycle_records:
        candidate = candidates_by_plugin_id.get(lifecycle_record.plugin_id)
        if candidate is None or candidate.manifest is None or candidate.manifest_path is None:
            continue
        if not plugin_is_currently_activated(
            lifecycle_record=lifecycle_record,
            manifest_path=candidate.manifest_path,
            manifest=candidate.manifest,
            statuses=activation_statuses,
        ):
            continue
        activated.append(
            ActivatedPluginManifest(
                plugin_id=lifecycle_record.plugin_id,
                name=lifecycle_record.name,
                version=lifecycle_record.version,
                manifest_path=candidate.manifest_path,
                manifest_digest=manifest_contract_digest(candidate.manifest),
                manifest=candidate.manifest,
            )
        )

    return tuple(sorted(activated, key=lambda record: record.plugin_id))
```

- [ ] **Step 4: Run the kernel test and verify it passes**

Run:

```bash
.venv/bin/python -m unittest tests.test_activated_plugin_contracts
```

Expected: `Ran 3 tests` and `OK`.

- [ ] **Step 5: Commit Task 1**

Run:

```bash
git add branespace/kernel/services/plugins/activated_contracts.py tests/test_activated_plugin_contracts.py
git commit -m "Add activated plugin manifest selector"
```

---

### Task 2: App Activated Contract Query

**Files:**
- Create: `branespace/app/services/activated_plugin_contracts/__init__.py`
- Create: `branespace/app/services/activated_plugin_contracts/dtos.py`
- Create: `branespace/app/services/activated_plugin_contracts/queries.py`
- Test: `tests/test_activated_plugin_contract_queries.py`

- [ ] **Step 1: Write the failing app-service query tests**

Create `tests/test_activated_plugin_contract_queries.py` with two tests:

```python
from __future__ import annotations

import tempfile
import unittest
from contextlib import closing
from json import dumps, loads
from pathlib import Path

from branespace.bootstrap.home.paths import ensure_home
from branespace.data_layer.sqlite.database.manager import (
    connect_database,
    database_path,
    initialize_database,
)
from branespace.data_layer.sqlite.events.store import SQLiteEventStore
from branespace.data_layer.sqlite.plugins.store import SQLitePluginLifecycleStore
from branespace.kernel.domain.plugins import (
    PLUGIN_ACTIVATION_FAILED_EVENT_TYPE,
    PLUGIN_ACTIVATION_SUCCEEDED_EVENT_TYPE,
    PLUGIN_EVENT_SOURCE,
    PluginLifecycleState,
    PluginManifest,
)
from branespace.kernel.services.plugins.activation import manifest_contract_digest


class ActivatedPluginContractQueryTests(unittest.TestCase):
    def test_lists_only_contracts_from_currently_activated_plugins(self) -> None:
        from branespace.app.services.activated_plugin_contracts import (
            list_activated_plugin_contracts,
        )

        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home = ensure_home(root / ".branespace")
            plugin_source_root = root / "plugins"
            activated_path = write_manifest(
                plugin_source_root / "activated" / "plugin.json",
                plugin_id="ai.branespace.fixture.activated",
                provides=("fixture.answer",),
                requires=("fixture.model",),
                brane_types=("fixture.message",),
                relation_types=("fixture.references",),
                event_types=("fixture.message.created",),
                projections=("fixture.messages",),
                streams=("fixture.tokens",),
                settings_schema={"type": "object", "properties": {"model": {"type": "string"}}},
            )
            disabled_path = write_manifest(
                plugin_source_root / "disabled" / "plugin.json",
                plugin_id="ai.branespace.fixture.disabled",
                event_types=("fixture.disabled",),
            )
            failed_path = write_manifest(
                plugin_source_root / "failed" / "plugin.json",
                plugin_id="ai.branespace.fixture.failed",
                event_types=("fixture.failed",),
            )
            stale_path = write_manifest(
                plugin_source_root / "stale" / "plugin.json",
                plugin_id="ai.branespace.fixture.stale",
                event_types=("fixture.stale.changed",),
            )
            initialize_database(app_home)

            with closing(connect_database(database_path(app_home))) as connection:
                lifecycle = SQLitePluginLifecycleStore(connection)
                events = SQLiteEventStore(connection)
                install_enabled(lifecycle, activated_path)
                install_enabled(lifecycle, failed_path)
                install_enabled(lifecycle, stale_path)
                install_disabled(lifecycle, disabled_path)
                activated_manifest = load_manifest(activated_path)
                disabled_manifest = load_manifest(disabled_path)
                failed_manifest = load_manifest(failed_path)
                stale_old_manifest = plugin_manifest(
                    plugin_id="ai.branespace.fixture.stale",
                    event_types=("fixture.stale.old",),
                )
                append_activation_success(events, activated_path, activated_manifest)
                append_activation_success(events, disabled_path, disabled_manifest)
                append_activation_failure(events, failed_path, failed_manifest)
                append_activation_success(events, stale_path, stale_old_manifest)

            result = list_activated_plugin_contracts(
                home=app_home,
                plugin_source_roots=(plugin_source_root,),
            )

        self.assertIsNone(result.lifecycle_error)
        self.assertIsNone(result.activation_error)
        self.assertEqual(result.activated_plugin_count, 1)
        self.assertEqual(result.declared_contract_count, 5)
        self.assertEqual(result.capability_declared_count, 2)
        self.assertEqual(result.settings_schema_count, 1)
        self.assertEqual(
            [(item.kind, item.contract_name, item.plugin_id) for item in result.contracts],
            [
                ("brane_type", "fixture.message", "ai.branespace.fixture.activated"),
                ("event_type", "fixture.message.created", "ai.branespace.fixture.activated"),
                ("projection", "fixture.messages", "ai.branespace.fixture.activated"),
                ("relation_type", "fixture.references", "ai.branespace.fixture.activated"),
                ("stream", "fixture.tokens", "ai.branespace.fixture.activated"),
            ],
        )
        self.assertEqual(
            [(item.capability_name, item.direction, item.plugin_id) for item in result.capabilities],
            [
                ("fixture.answer", "provides", "ai.branespace.fixture.activated"),
                ("fixture.model", "requires", "ai.branespace.fixture.activated"),
            ],
        )
        self.assertEqual(
            [schema.plugin_id for schema in result.settings_schemas],
            ["ai.branespace.fixture.activated"],
        )

    def test_missing_database_returns_diagnostics_without_creating_home(self) -> None:
        from branespace.app.services.activated_plugin_contracts import (
            list_activated_plugin_contracts,
        )

        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home = root / ".branespace"
            plugin_source_root = root / "plugins"
            write_manifest(
                plugin_source_root / "source-only" / "plugin.json",
                plugin_id="ai.branespace.fixture.source",
                event_types=("fixture.source",),
            )

            result = list_activated_plugin_contracts(
                home=app_home,
                plugin_source_roots=(plugin_source_root,),
            )

            self.assertFalse(app_home.exists())

        self.assertEqual(result.source_discovered_count, 1)
        self.assertEqual(result.activated_plugin_count, 0)
        self.assertEqual(result.lifecycle_error, "database missing")
        self.assertEqual(result.activation_error, "database missing")
```

Append these helpers in the same test file:

```python
def write_manifest(
    path: Path,
    *,
    plugin_id: str,
    provides: tuple[str, ...] = (),
    requires: tuple[str, ...] = (),
    brane_types: tuple[str, ...] = (),
    relation_types: tuple[str, ...] = (),
    event_types: tuple[str, ...] = (),
    projections: tuple[str, ...] = (),
    streams: tuple[str, ...] = (),
    settings_schema: dict[str, object] | None = None,
) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        dumps(
            {
                "id": plugin_id,
                "name": plugin_id,
                "version": "0.1.0",
                "type": "feature",
                "entrypoints": {"python": "fixture.module:Plugin"},
                "capabilities": {
                    "provides": [
                        {"name": capability, "risk_class": "low"} for capability in provides
                    ],
                    "requires": list(requires),
                },
                "brane_types": list(brane_types),
                "relation_types": list(relation_types),
                "event_types": list(event_types),
                "projections": list(projections),
                "streams": list(streams),
                "migrations": [],
                "settings_schema": settings_schema if settings_schema is not None else {},
            }
        ),
        encoding="utf-8",
    )
    return path


def load_manifest(path: Path) -> PluginManifest:
    return PluginManifest.from_mapping(loads(path.read_text(encoding="utf-8")))


def plugin_manifest(
    *,
    plugin_id: str,
    event_types: tuple[str, ...] = (),
) -> PluginManifest:
    return PluginManifest.from_mapping(
        {
            "id": plugin_id,
            "name": plugin_id,
            "version": "0.1.0",
            "type": "feature",
            "entrypoints": {"python": "fixture.module:Plugin"},
            "capabilities": {"provides": [], "requires": []},
            "brane_types": [],
            "relation_types": [],
            "event_types": list(event_types),
            "projections": [],
            "streams": [],
            "migrations": [],
            "settings_schema": {},
        }
    )


def install_enabled(lifecycle: SQLitePluginLifecycleStore, manifest_path: Path) -> None:
    manifest = load_manifest(manifest_path)
    lifecycle.install(
        plugin_id=manifest.id,
        name=manifest.name,
        version=manifest.version,
        source_root=str(manifest_path.parent.parent),
        manifest_path=str(manifest_path),
    )
    lifecycle.update_state(plugin_id=manifest.id, state=PluginLifecycleState.ENABLED)


def install_disabled(lifecycle: SQLitePluginLifecycleStore, manifest_path: Path) -> None:
    manifest = load_manifest(manifest_path)
    lifecycle.install(
        plugin_id=manifest.id,
        name=manifest.name,
        version=manifest.version,
        source_root=str(manifest_path.parent.parent),
        manifest_path=str(manifest_path),
    )


def append_activation_success(
    events: SQLiteEventStore,
    manifest_path: Path,
    manifest: PluginManifest,
) -> None:
    events.append(
        event_type=PLUGIN_ACTIVATION_SUCCEEDED_EVENT_TYPE,
        actor_id=None,
        source=PLUGIN_EVENT_SOURCE,
        payload={
            "plugin_id": manifest.id,
            "name": manifest.name,
            "version": manifest.version,
            "manifest_path": str(manifest_path),
            "manifest_digest": manifest_contract_digest(manifest),
        },
    )


def append_activation_failure(
    events: SQLiteEventStore,
    manifest_path: Path,
    manifest: PluginManifest,
) -> None:
    events.append(
        event_type=PLUGIN_ACTIVATION_FAILED_EVENT_TYPE,
        actor_id=None,
        source=PLUGIN_EVENT_SOURCE,
        payload={
            "plugin_id": manifest.id,
            "name": manifest.name,
            "version": manifest.version,
            "manifest_path": str(manifest_path),
            "manifest_digest": manifest_contract_digest(manifest),
            "failure_code": "activation_manifest_invalid",
            "failure_detail": "fixture failure",
        },
    )
```

- [ ] **Step 2: Run the app-service tests and verify they fail**

Run:

```bash
.venv/bin/python -m unittest tests.test_activated_plugin_contract_queries
```

Expected: `ModuleNotFoundError` for `branespace.app.services.activated_plugin_contracts`.

- [ ] **Step 3: Add transport-neutral DTOs**

Create `branespace/app/services/activated_plugin_contracts/dtos.py`:

```python
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any


@dataclass(frozen=True)
class ActivatedContractSourceErrorResult:
    manifest_path: str
    message: str


@dataclass(frozen=True)
class ActivatedContractSourceConflictResult:
    canonical_id: str
    manifest_paths: tuple[str, ...]


@dataclass(frozen=True)
class ActivatedPluginResult:
    plugin_id: str
    name: str
    version: str
    manifest_path: str
    manifest_digest: str


@dataclass(frozen=True)
class ActivatedCapabilityDeclarationResult:
    capability_name: str
    plugin_id: str
    direction: str
    risk_class: str | None


@dataclass(frozen=True)
class ActivatedPluginContractDeclarationResult:
    kind: str
    contract_name: str
    plugin_id: str


@dataclass(frozen=True)
class ActivatedPluginSettingsSchemaResult:
    plugin_id: str
    schema: dict[str, Any]


@dataclass(frozen=True)
class ActivatedPluginContractCatalogResult:
    source_roots: tuple[Path, ...]
    source_discovered_count: int
    source_error_count: int
    source_conflict_count: int
    source_errors: tuple[ActivatedContractSourceErrorResult, ...]
    source_conflicts: tuple[ActivatedContractSourceConflictResult, ...]
    lifecycle_record_count: int
    lifecycle_error: str | None
    activation_error: str | None
    activated_plugin_count: int
    activated_plugins: tuple[ActivatedPluginResult, ...]
    declared_contract_count: int
    brane_type_count: int
    relation_type_count: int
    event_type_count: int
    projection_count: int
    stream_count: int
    contracts: tuple[ActivatedPluginContractDeclarationResult, ...]
    capability_declared_count: int
    capability_provided_count: int
    capability_required_count: int
    capabilities: tuple[ActivatedCapabilityDeclarationResult, ...]
    settings_schema_count: int
    settings_schemas: tuple[ActivatedPluginSettingsSchemaResult, ...]
```

- [ ] **Step 4: Add the app query implementation**

Create `branespace/app/services/activated_plugin_contracts/queries.py`:

```python
from __future__ import annotations

from collections.abc import Iterable
from pathlib import Path

from branespace.app.runtime.plugin_sources import (
    discover_activation_manifest_candidates,
    discover_source_plugins,
)
from branespace.app.services.plugins.queries import (
    activation_statuses_for_home,
    lifecycle_records_for_home,
)
from branespace.bootstrap.home.paths import resolve_home
from branespace.kernel.services.capabilities.catalog import (
    CapabilityCatalog,
    CapabilityDeclarationDirection,
)
from branespace.kernel.services.plugins.activated_contracts import (
    ActivatedPluginManifest,
    currently_activated_plugin_manifests,
)
from branespace.kernel.services.plugins.contract_catalog import (
    DeclaredPluginContract,
    DeclaredPluginContractCatalog,
    PluginContractKind,
)
from branespace.kernel.services.plugins.settings_schema_catalog import (
    DeclaredPluginSettingsSchemaCatalog,
)
from branespace.kernel.services.plugins.source_catalog import (
    SourceManifestConflict,
    SourceManifestError,
)

from .dtos import (
    ActivatedCapabilityDeclarationResult,
    ActivatedContractSourceConflictResult,
    ActivatedContractSourceErrorResult,
    ActivatedPluginContractCatalogResult,
    ActivatedPluginContractDeclarationResult,
    ActivatedPluginResult,
    ActivatedPluginSettingsSchemaResult,
)


def list_activated_plugin_contracts(
    *,
    home: Path | None,
    plugin_source_roots: Iterable[Path],
) -> ActivatedPluginContractCatalogResult:
    app_home = resolve_home(home)
    source_roots = tuple(plugin_source_roots)
    discovery = discover_source_plugins(source_roots)
    lifecycle_records, lifecycle_error = lifecycle_records_for_home(app_home)
    activation_statuses, activation_error = activation_statuses_for_home(app_home)
    activation_candidates = discover_activation_manifest_candidates(discovery)

    activated_manifests: tuple[ActivatedPluginManifest, ...] = ()
    if lifecycle_error is None and activation_error is None:
        activated_manifests = currently_activated_plugin_manifests(
            lifecycle_records=lifecycle_records,
            activation_candidates=activation_candidates,
            activation_statuses=activation_statuses,
        )

    manifests = tuple(record.manifest for record in activated_manifests)
    capability_catalog = CapabilityCatalog.from_manifests(manifests)
    contract_catalog = DeclaredPluginContractCatalog.from_manifests(manifests)
    settings_schema_catalog = DeclaredPluginSettingsSchemaCatalog.from_manifests(manifests)
    contracts = tuple(sorted(contract_catalog.declarations(), key=contract_sort_key))
    capabilities = tuple(sorted(capability_catalog.declarations(), key=capability_sort_key))

    return ActivatedPluginContractCatalogResult(
        source_roots=source_roots,
        source_discovered_count=len(discovery.records),
        source_error_count=len(discovery.errors),
        source_conflict_count=len(discovery.conflicts),
        source_errors=source_error_results(discovery.errors),
        source_conflicts=source_conflict_results(discovery.conflicts),
        lifecycle_record_count=len(lifecycle_records),
        lifecycle_error=lifecycle_error,
        activation_error=activation_error,
        activated_plugin_count=len(activated_manifests),
        activated_plugins=tuple(
            ActivatedPluginResult(
                plugin_id=record.plugin_id,
                name=record.name,
                version=record.version,
                manifest_path=record.manifest_path,
                manifest_digest=record.manifest_digest,
            )
            for record in activated_manifests
        ),
        declared_contract_count=len(contracts),
        brane_type_count=contract_catalog.count_for_kind(PluginContractKind.BRANE_TYPE),
        relation_type_count=contract_catalog.count_for_kind(PluginContractKind.RELATION_TYPE),
        event_type_count=contract_catalog.count_for_kind(PluginContractKind.EVENT_TYPE),
        projection_count=contract_catalog.count_for_kind(PluginContractKind.PROJECTION),
        stream_count=contract_catalog.count_for_kind(PluginContractKind.STREAM),
        contracts=tuple(contract_result(item) for item in contracts),
        capability_declared_count=len(capabilities),
        capability_provided_count=sum(
            1
            for declaration in capabilities
            if declaration.direction is CapabilityDeclarationDirection.PROVIDES
        ),
        capability_required_count=sum(
            1
            for declaration in capabilities
            if declaration.direction is CapabilityDeclarationDirection.REQUIRES
        ),
        capabilities=tuple(capability_result(item) for item in capabilities),
        settings_schema_count=settings_schema_catalog.count(),
        settings_schemas=tuple(
            ActivatedPluginSettingsSchemaResult(
                plugin_id=schema.plugin_id,
                schema=dict(schema.schema),
            )
            for schema in settings_schema_catalog.schemas()
        ),
    )


def contract_sort_key(declaration: DeclaredPluginContract) -> tuple[str, str, str]:
    return (declaration.kind.value, declaration.contract_name, declaration.plugin_id)


def capability_sort_key(declaration) -> tuple[str, str, str]:
    return (
        declaration.capability_name,
        declaration.direction.value,
        declaration.plugin_id,
    )


def contract_result(
    declaration: DeclaredPluginContract,
) -> ActivatedPluginContractDeclarationResult:
    return ActivatedPluginContractDeclarationResult(
        kind=declaration.kind.value,
        contract_name=declaration.contract_name,
        plugin_id=declaration.plugin_id,
    )


def capability_result(declaration) -> ActivatedCapabilityDeclarationResult:
    return ActivatedCapabilityDeclarationResult(
        capability_name=declaration.capability_name,
        plugin_id=declaration.plugin_id,
        direction=declaration.direction.value,
        risk_class=None if declaration.risk_class is None else declaration.risk_class.value,
    )


def source_error_results(
    errors: Iterable[SourceManifestError],
) -> tuple[ActivatedContractSourceErrorResult, ...]:
    return tuple(
        ActivatedContractSourceErrorResult(
            manifest_path=error.manifest_path,
            message=error.message,
        )
        for error in errors
    )


def source_conflict_results(
    conflicts: Iterable[SourceManifestConflict],
) -> tuple[ActivatedContractSourceConflictResult, ...]:
    return tuple(
        ActivatedContractSourceConflictResult(
            canonical_id=conflict.canonical_id,
            manifest_paths=conflict.manifest_paths,
        )
        for conflict in conflicts
    )
```

Create `branespace/app/services/activated_plugin_contracts/__init__.py`:

```python
from branespace.app.services.activated_plugin_contracts.dtos import (
    ActivatedCapabilityDeclarationResult,
    ActivatedContractSourceConflictResult,
    ActivatedContractSourceErrorResult,
    ActivatedPluginContractCatalogResult,
    ActivatedPluginContractDeclarationResult,
    ActivatedPluginResult,
    ActivatedPluginSettingsSchemaResult,
)
from branespace.app.services.activated_plugin_contracts.queries import (
    list_activated_plugin_contracts,
)

__all__ = [
    "ActivatedCapabilityDeclarationResult",
    "ActivatedContractSourceConflictResult",
    "ActivatedContractSourceErrorResult",
    "ActivatedPluginContractCatalogResult",
    "ActivatedPluginContractDeclarationResult",
    "ActivatedPluginResult",
    "ActivatedPluginSettingsSchemaResult",
    "list_activated_plugin_contracts",
]
```

- [ ] **Step 5: Run app-service tests and focused kernel tests**

Run:

```bash
.venv/bin/python -m unittest tests.test_activated_plugin_contracts tests.test_activated_plugin_contract_queries
```

Expected: both test modules pass.

- [ ] **Step 6: Commit Task 2**

Run:

```bash
git add branespace/app/services/activated_plugin_contracts tests/test_activated_plugin_contract_queries.py
git commit -m "Add activated plugin contract query service"
```

---

### Task 3: Read-Only HTTP Inspection

**Files:**
- Create: `branespace/surfaces/http/contracts/activated_plugin_contracts.py`
- Create: `branespace/app/server/activated_plugin_contracts.py`
- Create: `branespace/surfaces/http/schemas/activated_plugin_contracts.py`
- Create: `branespace/surfaces/http/routes/activated_plugin_contracts.py`
- Modify: `branespace/surfaces/http/contracts/services.py`
- Modify: `branespace/surfaces/http/application/asgi.py`
- Modify: `branespace/app/server/main.py`
- Test: `tests/test_http_activated_plugin_contracts.py`

- [ ] **Step 1: Write the failing HTTP tests**

Create `tests/test_http_activated_plugin_contracts.py` with a FastAPI `TestClient` test that:

```python
def test_activated_plugin_contracts_endpoint_projects_only_activated_contracts(self) -> None:
    from branespace.app.server.main import create_server_app

    with tempfile.TemporaryDirectory() as tmpdir:
        root = Path(tmpdir)
        app_home = ensure_home(root / ".branespace")
        plugin_source_root = root / "plugins"
        manifest_path = write_manifest(
            plugin_source_root / "activated" / "plugin.json",
            plugin_id="ai.branespace.fixture.activated",
            provides=("fixture.answer",),
            requires=("fixture.model",),
            event_types=("fixture.message.created",),
            settings_schema={"type": "object"},
        )
        write_manifest(
            plugin_source_root / "source-only" / "plugin.json",
            plugin_id="ai.branespace.fixture.source",
            event_types=("fixture.source",),
        )
        initialize_database(app_home)
        with closing(connect_database(database_path(app_home))) as connection:
            lifecycle = SQLitePluginLifecycleStore(connection)
            lifecycle.install(
                plugin_id="ai.branespace.fixture.activated",
                name="ai.branespace.fixture.activated",
                version="0.1.0",
                source_root=str(plugin_source_root),
                manifest_path=str(manifest_path),
            )
            lifecycle.update_state(
                plugin_id="ai.branespace.fixture.activated",
                state=PluginLifecycleState.ENABLED,
            )
            manifest = load_manifest(manifest_path)
            SQLiteEventStore(connection).append(
                event_type=PLUGIN_ACTIVATION_SUCCEEDED_EVENT_TYPE,
                actor_id=None,
                source=PLUGIN_EVENT_SOURCE,
                payload={
                    "plugin_id": manifest.id,
                    "name": manifest.name,
                    "version": manifest.version,
                    "manifest_path": str(manifest_path),
                    "manifest_digest": manifest_contract_digest(manifest),
                },
            )

        response = TestClient(
            create_server_app(
                app_home=app_home,
                plugin_source_roots=(plugin_source_root,),
            )
        ).get("/api/v1/activated-plugin-contracts")

    self.assertEqual(response.status_code, 200)
    body = response.json()
    self.assertEqual(body["source_discovered_count"], 2)
    self.assertEqual(body["activated_plugin_count"], 1)
    self.assertEqual(body["declared_contract_count"], 1)
    self.assertEqual(body["capability_declared_count"], 2)
    self.assertEqual(body["settings_schema_count"], 1)
    self.assertEqual(
        body["contracts"],
        [
            {
                "kind": "event_type",
                "contract_name": "fixture.message.created",
                "plugin_id": "ai.branespace.fixture.activated",
            }
        ],
    )
```

Add a second test for missing database:

```python
def test_activated_plugin_contracts_endpoint_is_read_only_when_database_is_missing(self) -> None:
    from branespace.app.server.main import create_server_app

    with tempfile.TemporaryDirectory() as tmpdir:
        root = Path(tmpdir)
        app_home = root / ".branespace"
        plugin_source_root = root / "plugins"
        write_manifest(
            plugin_source_root / "source-only" / "plugin.json",
            plugin_id="ai.branespace.fixture.source",
            event_types=("fixture.source",),
        )

        response = TestClient(
            create_server_app(
                app_home=app_home,
                plugin_source_roots=(plugin_source_root,),
            )
        ).get("/api/v1/activated-plugin-contracts")

        self.assertFalse(app_home.exists())

    self.assertEqual(response.status_code, 200)
    body = response.json()
    self.assertEqual(body["activated_plugin_count"], 0)
    self.assertEqual(body["lifecycle_error"], "database missing")
    self.assertEqual(body["activation_error"], "database missing")
```

Append `write_manifest` and `load_manifest` helpers to the HTTP test file with
the same implementation shown in Task 2, keeping the imports local to this test
file.

- [ ] **Step 2: Run the HTTP test and verify it fails**

Run:

```bash
.venv/bin/python -m unittest tests.test_http_activated_plugin_contracts
```

Expected: `404` for `/api/v1/activated-plugin-contracts` or import failure for the new route.

- [ ] **Step 3: Add HTTP contracts and app/server adapter**

Create `branespace/surfaces/http/contracts/activated_plugin_contracts.py` with projection dataclasses matching the app DTO names and an `ActivatedPluginContractReader` protocol:

```python
class ActivatedPluginContractReader(Protocol):
    def list_activated_plugin_contracts(self) -> ActivatedPluginContractCatalogProjection: ...
```

Create `branespace/app/server/activated_plugin_contracts.py` with:

```python
class AppActivatedPluginContractReader:
    def __init__(self, *, app_home: Path, plugin_source_roots: Iterable[str | Path]) -> None:
        self._app_home = app_home
        self._plugin_source_roots = tuple(Path(root) for root in plugin_source_roots)

    def list_activated_plugin_contracts(self) -> ActivatedPluginContractCatalogProjection:
        return activated_plugin_contract_projection_from_result(
            list_activated_plugin_contracts(
                home=self._app_home,
                plugin_source_roots=self._plugin_source_roots,
            )
        )
```

Implement the projection converter as a direct field mapping from
`ActivatedPluginContractCatalogResult` to
`ActivatedPluginContractCatalogProjection`. It must map:
`source_roots`, source diagnostics, `lifecycle_record_count`,
`lifecycle_error`, `activation_error`, `activated_plugin_count`,
`activated_plugins`, all contract counts and declarations, all capability
counts and declarations, and all settings schema entries. The converter must
not read files, open SQLite connections, call source discovery, or call
activation status helpers.

- [ ] **Step 4: Add response schema and route**

Create `branespace/surfaces/http/schemas/activated_plugin_contracts.py` with
Pydantic response classes for source errors, source conflicts, activated
plugins, capability declarations, contract declarations, settings schemas, and
the catalog response. Settings schema responses use `dict[str, Any]` for the
`schema` field.

Create `branespace/surfaces/http/routes/activated_plugin_contracts.py`:

```python
from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException

from branespace.surfaces.http.application.dependencies import get_http_services
from branespace.surfaces.http.contracts.services import HttpServices
from branespace.surfaces.http.schemas.activated_plugin_contracts import (
    ActivatedPluginContractCatalogResponse,
)

router = APIRouter(prefix="/api/v1", tags=["activated-plugin-contracts"])


@router.get(
    "/activated-plugin-contracts",
    response_model=ActivatedPluginContractCatalogResponse,
)
def get_activated_plugin_contracts(
    services: Annotated[HttpServices, Depends(get_http_services)],
) -> ActivatedPluginContractCatalogResponse:
    reader = services.activated_plugin_contract_reader
    if reader is None:
        raise HTTPException(
            status_code=503,
            detail="Activated plugin contract service was not configured.",
        )
    return ActivatedPluginContractCatalogResponse.from_projection(
        reader.list_activated_plugin_contracts()
    )
```

Modify `branespace/surfaces/http/contracts/services.py` to add:

```python
from branespace.surfaces.http.contracts.activated_plugin_contracts import (
    ActivatedPluginContractReader,
)

activated_plugin_contract_reader: ActivatedPluginContractReader | None = None
```

Modify `branespace/surfaces/http/application/asgi.py` to import and include the new router before the declared plugin catalog routes:

```python
from branespace.surfaces.http.routes.activated_plugin_contracts import (
    router as activated_plugin_contracts_router,
)

app.include_router(activated_plugin_contracts_router)
```

Modify `branespace/app/server/main.py` to import `AppActivatedPluginContractReader` and pass it into `HttpServices` with `app_home` and `source_roots`.

- [ ] **Step 5: Run HTTP and focused app tests**

Run:

```bash
.venv/bin/python -m unittest tests.test_http_activated_plugin_contracts tests.test_activated_plugin_contract_queries
```

Expected: both modules pass.

- [ ] **Step 6: Commit Task 3**

Run:

```bash
git add branespace/app/server branespace/surfaces/http tests/test_http_activated_plugin_contracts.py
git commit -m "Expose activated plugin contracts over HTTP"
```

---

### Task 4: Guardrails And Full Verification

**Files:**
- Modify: `tests/test_architecture.py`

- [ ] **Step 1: Add architecture guardrails**

Add a new test to `tests/test_architecture.py`:

```python
def test_activated_contract_paths_do_not_populate_active_providers_or_load_runtime(self) -> None:
    activated_contract_paths = (
        PACKAGE_ROOT / "kernel" / "services" / "plugins" / "activated_contracts.py",
        PACKAGE_ROOT / "app" / "services" / "activated_plugin_contracts" / "queries.py",
        PACKAGE_ROOT / "app" / "server" / "activated_plugin_contracts.py",
    )
    forbidden_symbols = (
        "ActiveCapabilityRegistry",
        "from_active_manifests",
        "register_active_manifest",
        "__import__",
        "importlib",
        "runpy",
        "subprocess",
        "connect_plugin_database",
        "load_plugin_migrations",
        "run_plugin_migrations",
    )
    offenders = []

    for path in activated_contract_paths:
        text = path.read_text(encoding="utf-8")
        for forbidden_symbol in forbidden_symbols:
            if forbidden_symbol in text:
                offenders.append(f"{path.relative_to(PACKAGE_ROOT)} references {forbidden_symbol}")

    self.assertEqual(offenders, [])
```

Extend `test_no_plugin_phase_projection_table_or_lifecycle_phase_cache_is_declared` so `forbidden_symbols` also contains `"activated_plugin_contracts"` and `"activated_contracts"`.

- [ ] **Step 2: Run architecture tests**

Run:

```bash
.venv/bin/python -m unittest tests.test_architecture
```

Expected: architecture tests pass.

- [ ] **Step 3: Run the complete verification set**

Run:

```bash
.venv/bin/python -m unittest
.venv/bin/python -m ruff check .
.venv/bin/python -m ruff format --check .
git diff --check
```

Expected:

- unittest reports all tests pass;
- ruff check reports `All checks passed!`;
- ruff format reports all files already formatted;
- `git diff --check` prints no output.

- [ ] **Step 4: Commit Task 4**

Run:

```bash
git add tests/test_architecture.py
git commit -m "Guard activated contract boundary"
```

---

## Self-Review

- ADR-014 requires the read model to derive from lifecycle, source manifests, and activation events; Tasks 1 and 2 implement that derivation.
- ADR-014 requires no physical projection table, JSON phase cache, view, or middleware; Task 4 guards migrations against those names.
- ADR-014 requires capability declarations to stay separate from `ActiveCapabilityRegistry`; Tasks 1 and 4 test and guard that boundary.
- ADR-014 allows read-only HTTP inspection; Task 3 adds a read-only endpoint through the existing protocol/projection pattern.
- ADR-014 excludes runtime loading, provider routing, grants, settings validation, projection runners, streams, migrations, and frontend work; the plan creates none of those systems and adds a guardrail against runtime and migration symbols.
