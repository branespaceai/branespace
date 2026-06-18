# Plugin Activation Events Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Add the first explicit plugin activation command by appending durable activation phase events and deriving activated status on demand, without adding activation tables, runtime loading, provider registration, plugin SQL execution, or HTTP mutation.

**Architecture:** Activation remains a kernel-mediated phase outcome over enabled plugin contracts. The event ledger is canonical; current activation status is folded from activation events filtered by event type. Application services compose source discovery, lifecycle records, preflight, event reads, transactions, and the kernel activation service; CLI stays thin.

**Tech Stack:** Python 3.14, unittest, SQLite event ledger, existing app-service/CLI patterns, no new dependencies.

---

## Scope Guardrails

Implement only the first activation event slice.

Do not add:

- SQLite schema migrations;
- `plugin_phase_status` table;
- `plugin_lifecycle.projection_phase` or other lifecycle JSON cache;
- SQLite views or CTE-backed phase status;
- generic event middleware;
- plugin runtime imports;
- runtime-loaded state;
- active capability provider registration;
- settings schema enforcement;
- plugin SQL execution;
- plugin-owned database creation;
- plugin migration ledger;
- mutating HTTP routes;
- frontend, chat, model-provider, memory, embedding, scene, stream, channel, device, or robotics behavior.

Activation failures are recorded only when the user runs the explicit activation command for an enabled plugin and the activation phase itself fails. Passive preflight/status checks must not append activation failure events.

Plugins declaring migrations must fail activation in this first slice with `activation_migration_phase_required`, even when preflight has confirmed the migration files exist. This preserves the preflight boundary while refusing activation until a plugin migration phase exists.

## File Structure

- Create `branespace/kernel/services/plugins/activation.py`
  - Pure plugin activation phase service.
  - Computes canonical manifest digests from validated manifest data.
  - Folds activation phase events into an on-demand read model.
  - Appends success/failure activation events through `EventAppender`.
  - Does not scan files, import runtime modules, open SQLite, read migration files, or reference `ActiveCapabilityRegistry`.
- Modify `branespace/kernel/domain/plugins.py`
  - Add activation event type constants beside existing plugin event constants.
- Modify `branespace/data_layer/sqlite/events/store.py`
  - Add read-only `read_events_by_type(...)` helper using the existing `events_event_type_idx`.
  - No schema changes.
- Modify `branespace/app/services/plugins/dtos.py`
  - Add transport-neutral activation result DTO.
- Modify `branespace/app/services/plugins/commands.py`
  - Add `activate_plugin(...)` application command.
  - Compose source discovery, activation candidates, lifecycle records, filtered activation events, kernel activation service, and SQLite transaction.
- Modify `branespace/app/services/plugins/queries.py`
  - Fold activation events into `list_plugins(...)` so activated status is derived from events and current explicit source manifests.
- Modify `branespace/app/services/plugins/__init__.py`
  - Export activation command, DTO, and error type.
- Modify `branespace/app/runtime/status.py`
  - Replace inert `activated_plugins_check()` count with an on-demand event-folded count.
  - Keep `runtime_loaded_plugins_check()` inert at zero.
- Modify `branespace/app/cli/main.py`
  - Add `branespace plugins activate <plugin_id>`.
  - Keep CLI free of SQLite stores, lifecycle services, preflight internals, and event readers.
- Modify `README.md` and `BRANESPACE_PROJECT_BLUEPRINT.md`
  - Document that activation is event-backed contract admission only and still does not load runtime code.
- Test files:
  - Create `tests/test_plugin_activation.py`.
  - Modify `tests/test_events.py`.
  - Modify `tests/test_cli.py`.
  - Modify `tests/test_local_status.py`.
  - Modify `tests/test_architecture.py`.
  - Modify `tests/test_project_metadata.py`.

## Task 1: Kernel Activation Phase Model

**Files:**
- Create: `tests/test_plugin_activation.py`
- Create: `branespace/kernel/services/plugins/activation.py`
- Modify: `branespace/kernel/domain/plugins.py`

- [ ] **Step 1: Add failing tests for manifest digest and activation event folding**

Create `tests/test_plugin_activation.py` with these initial tests and helpers:

```python
from __future__ import annotations

import unittest
from contextlib import nullcontext
from typing import Any

from branespace.kernel.domain.events import Event
from branespace.kernel.domain.plugins import (
    PLUGIN_ACTIVATION_FAILED_EVENT_TYPE,
    PLUGIN_ACTIVATION_SUCCEEDED_EVENT_TYPE,
    PluginLifecycleRecord,
    PluginLifecycleState,
    PluginManifest,
)
from branespace.kernel.services.plugins.activation import (
    ACTIVATION_MIGRATION_PHASE_REQUIRED,
    PluginActivationService,
    activation_statuses_from_events,
    manifest_contract_digest,
    plugin_is_currently_activated,
)
from branespace.kernel.services.plugins.activation_preflight import (
    ActivationManifestCandidate,
    build_activation_preflight_report,
)


class PluginActivationTests(unittest.TestCase):
    def test_manifest_contract_digest_is_stable_for_equivalent_manifest_data(self) -> None:
        first = plugin_manifest("ai.branespace.fixture", provides=("fixture.echo",))
        second = plugin_manifest("ai.branespace.fixture", provides=("fixture.echo",))

        digest = manifest_contract_digest(first)

        self.assertEqual(digest, manifest_contract_digest(second))
        self.assertTrue(digest.startswith("sha256:"))

    def test_activation_status_fold_uses_latest_phase_event_per_plugin(self) -> None:
        success = event(
            sequence=1,
            event_type=PLUGIN_ACTIVATION_SUCCEEDED_EVENT_TYPE,
            payload={
                "plugin_id": "ai.branespace.fixture",
                "version": "0.1.0",
                "manifest_path": "/fixture/plugins/fixture/plugin.json",
                "manifest_digest": "sha256:old",
            },
        )
        failure = event(
            sequence=2,
            event_type=PLUGIN_ACTIVATION_FAILED_EVENT_TYPE,
            payload={
                "plugin_id": "ai.branespace.fixture",
                "version": "0.1.0",
                "manifest_path": "/fixture/plugins/fixture/plugin.json",
                "manifest_digest": "sha256:old",
                "failure_code": "activation_manifest_invalid",
                "failure_detail": "entrypoints must not be empty.",
            },
        )

        statuses = activation_statuses_from_events((success, failure))

        status = statuses["ai.branespace.fixture"]
        self.assertFalse(status.activated)
        self.assertEqual(status.failure_code, "activation_manifest_invalid")
        self.assertEqual(status.event_id, failure.id)

    def test_current_activation_requires_matching_lifecycle_version_and_manifest_digest(self) -> None:
        manifest = plugin_manifest("ai.branespace.fixture")
        lifecycle = lifecycle_record("ai.branespace.fixture", state=PluginLifecycleState.ENABLED)
        success = event(
            sequence=1,
            event_type=PLUGIN_ACTIVATION_SUCCEEDED_EVENT_TYPE,
            payload={
                "plugin_id": "ai.branespace.fixture",
                "version": "0.1.0",
                "manifest_path": "/fixture/plugins/fixture/plugin.json",
                "manifest_digest": manifest_contract_digest(manifest),
            },
        )

        statuses = activation_statuses_from_events((success,))

        self.assertTrue(
            plugin_is_currently_activated(
                lifecycle_record=lifecycle,
                manifest_path="/fixture/plugins/fixture/plugin.json",
                manifest=manifest,
                statuses=statuses,
            )
        )
        self.assertFalse(
            plugin_is_currently_activated(
                lifecycle_record=lifecycle,
                manifest_path="/fixture/plugins/changed/plugin.json",
                manifest=manifest,
                statuses=statuses,
            )
        )


class RecordingEventAppender:
    def __init__(self) -> None:
        self.events: list[Event] = []

    def append(
        self,
        *,
        event_type: str,
        actor_id: str | None,
        source: str,
        payload: dict[str, Any],
    ) -> Event:
        event_record = event(
            sequence=len(self.events) + 1,
            event_type=event_type,
            actor_id=actor_id,
            source=source,
            payload=payload,
        )
        self.events.append(event_record)
        return event_record


class NullTransactionManager:
    def transaction(self):
        return nullcontext()


def lifecycle_record(
    plugin_id: str,
    *,
    state: PluginLifecycleState,
    version: str = "0.1.0",
) -> PluginLifecycleRecord:
    return PluginLifecycleRecord(
        plugin_id=plugin_id,
        name=plugin_id,
        version=version,
        state=state,
        source_root="/fixture/plugins",
        manifest_path=f"/fixture/plugins/{plugin_id.rsplit('.', 1)[-1]}/plugin.json",
        installed_at="2026-06-18T00:00:00.000Z",
        updated_at="2026-06-18T00:00:00.000Z",
    )


def plugin_manifest(
    plugin_id: str,
    *,
    version: str = "0.1.0",
    provides: tuple[str, ...] = (),
    requires: tuple[str, ...] = (),
    migrations: tuple[str, ...] = (),
) -> PluginManifest:
    return PluginManifest.from_mapping(
        {
            "id": plugin_id,
            "name": plugin_id,
            "version": version,
            "type": "feature",
            "entrypoints": {"python": "fixture_runtime:Plugin"},
            "capabilities": {
                "provides": [
                    {"name": capability_name, "risk_class": "low"}
                    for capability_name in provides
                ],
                "requires": list(requires),
            },
            "brane_types": [],
            "relation_types": [],
            "event_types": [],
            "projections": [],
            "streams": [],
            "migrations": list(migrations),
            "settings_schema": {},
        }
    )


def event(
    *,
    sequence: int,
    event_type: str,
    payload: dict[str, Any],
    actor_id: str | None = "system",
    source: str = "kernel.plugins",
) -> Event:
    return Event(
        sequence=sequence,
        id=f"event-{sequence}",
        event_type=event_type,
        actor_id=actor_id,
        source=source,
        payload=payload,
        created_at="2026-06-18T00:00:00.000Z",
    )


if __name__ == "__main__":
    unittest.main()
```

- [ ] **Step 2: Run the new tests and verify they fail**

Run:

```sh
.venv/bin/python -m unittest tests.test_plugin_activation -v
```

Expected: import failures for `PLUGIN_ACTIVATION_SUCCEEDED_EVENT_TYPE`,
`PLUGIN_ACTIVATION_FAILED_EVENT_TYPE`, and `branespace.kernel.services.plugins.activation`.

- [ ] **Step 3: Add activation event constants**

Modify `branespace/kernel/domain/plugins.py` near the existing plugin event constants:

```python
PLUGIN_ACTIVATION_SUCCEEDED_EVENT_TYPE = "kernel.plugin.activation.succeeded"
PLUGIN_ACTIVATION_FAILED_EVENT_TYPE = "kernel.plugin.activation.failed"
```

- [ ] **Step 4: Implement manifest digest and activation status folding**

Create `branespace/kernel/services/plugins/activation.py`:

```python
from __future__ import annotations

import hashlib
import json
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import Any

from branespace.kernel.domain.events import Event
from branespace.kernel.domain.json_values import to_json_compatible
from branespace.kernel.domain.plugins import (
    PLUGIN_ACTIVATION_FAILED_EVENT_TYPE,
    PLUGIN_ACTIVATION_SUCCEEDED_EVENT_TYPE,
    PLUGIN_EVENT_SOURCE,
    PluginLifecycleRecord,
    PluginLifecycleState,
    PluginManifest,
    validate_lifecycle_identifier,
    validate_lifecycle_string,
)

ACTIVATION_MIGRATION_PHASE_REQUIRED = "activation_migration_phase_required"


@dataclass(frozen=True)
class PluginActivationStatus:
    plugin_id: str
    activated: bool
    version: str
    manifest_path: str
    manifest_digest: str
    event_id: str
    event_sequence: int
    failure_code: str | None = None
    failure_detail: str | None = None


def manifest_contract_digest(manifest: PluginManifest) -> str:
    payload_json = json.dumps(
        manifest_contract_payload(manifest),
        allow_nan=False,
        separators=(",", ":"),
        sort_keys=True,
    )
    return "sha256:" + hashlib.sha256(payload_json.encode("utf-8")).hexdigest()


def manifest_contract_payload(manifest: PluginManifest) -> Mapping[str, Any]:
    return {
        "id": manifest.id,
        "name": manifest.name,
        "version": manifest.version,
        "type": manifest.type,
        "entrypoints": dict(manifest.entrypoints),
        "capabilities": {
            "provides": [
                {"name": capability.name, "risk_class": capability.risk_class.value}
                for capability in manifest.capabilities.provides
            ],
            "requires": list(manifest.capabilities.requires),
        },
        "brane_types": list(manifest.brane_types),
        "relation_types": list(manifest.relation_types),
        "event_types": list(manifest.event_types),
        "projections": list(manifest.projections),
        "streams": list(manifest.streams),
        "migrations": list(manifest.migrations),
        "settings_schema": to_json_compatible(manifest.settings_schema),
    }


def activation_statuses_from_events(
    events: Iterable[Event],
) -> dict[str, PluginActivationStatus]:
    statuses: dict[str, PluginActivationStatus] = {}
    for event in sorted(events, key=lambda item: item.sequence):
        if event.event_type not in {
            PLUGIN_ACTIVATION_SUCCEEDED_EVENT_TYPE,
            PLUGIN_ACTIVATION_FAILED_EVENT_TYPE,
        }:
            continue
        plugin_id = validate_lifecycle_identifier("plugin_id", event.payload["plugin_id"])
        status = PluginActivationStatus(
            plugin_id=plugin_id,
            activated=event.event_type == PLUGIN_ACTIVATION_SUCCEEDED_EVENT_TYPE,
            version=validate_lifecycle_string("version", event.payload["version"]),
            manifest_path=validate_lifecycle_string(
                "manifest_path",
                event.payload["manifest_path"],
            ),
            manifest_digest=validate_lifecycle_string(
                "manifest_digest",
                event.payload["manifest_digest"],
            ),
            event_id=event.id,
            event_sequence=event.sequence,
            failure_code=event.payload.get("failure_code"),
            failure_detail=event.payload.get("failure_detail"),
        )
        statuses[plugin_id] = status
    return statuses


def plugin_is_currently_activated(
    *,
    lifecycle_record: PluginLifecycleRecord,
    manifest_path: str,
    manifest: PluginManifest,
    statuses: Mapping[str, PluginActivationStatus],
) -> bool:
    if lifecycle_record.state is not PluginLifecycleState.ENABLED:
        return False
    status = statuses.get(lifecycle_record.plugin_id)
    if status is None or not status.activated:
        return False
    return (
        status.version == lifecycle_record.version
        and status.manifest_path == manifest_path
        and status.manifest_digest == manifest_contract_digest(manifest)
    )
```

- [ ] **Step 5: Run the tests and verify the initial activation model passes**

Run:

```sh
.venv/bin/python -m unittest tests.test_plugin_activation -v
```

Expected: the three tests from Step 1 pass.

- [ ] **Step 6: Add tests for activation service success, idempotency, blockers, and migrations**

Extend `tests/test_plugin_activation.py`:

```python
    def test_activate_enabled_eligible_plugin_appends_success_event(self) -> None:
        manifest = plugin_manifest("ai.branespace.fixture")
        lifecycle = lifecycle_record("ai.branespace.fixture", state=PluginLifecycleState.ENABLED)
        candidate = ActivationManifestCandidate(
            plugin_id="ai.branespace.fixture",
            manifest_path="/fixture/plugins/fixture/plugin.json",
            manifest=manifest,
        )
        report = build_activation_preflight_report(
            lifecycle_records=(lifecycle,),
            activation_candidates=(candidate,),
            source_conflicts=(),
        )
        events = RecordingEventAppender()
        service = PluginActivationService(events=events, transactions=NullTransactionManager())

        result = service.activate(
            plugin_id="ai.branespace.fixture",
            lifecycle_records=(lifecycle,),
            preflight_report=report,
            activation_candidates=(candidate,),
            existing_activation_events=(),
            actor_id="user",
        )

        self.assertTrue(result.activated)
        self.assertFalse(result.already_activated)
        self.assertTrue(result.event_appended)
        self.assertEqual(result.failure_code, None)
        self.assertEqual(len(events.events), 1)
        event_record = events.events[0]
        self.assertEqual(event_record.event_type, PLUGIN_ACTIVATION_SUCCEEDED_EVENT_TYPE)
        self.assertEqual(event_record.payload["plugin_id"], "ai.branespace.fixture")
        self.assertEqual(event_record.payload["manifest_digest"], manifest_contract_digest(manifest))

    def test_activate_same_manifest_is_idempotent_without_duplicate_event(self) -> None:
        manifest = plugin_manifest("ai.branespace.fixture")
        lifecycle = lifecycle_record("ai.branespace.fixture", state=PluginLifecycleState.ENABLED)
        candidate = ActivationManifestCandidate(
            plugin_id="ai.branespace.fixture",
            manifest_path="/fixture/plugins/fixture/plugin.json",
            manifest=manifest,
        )
        existing = event(
            sequence=1,
            event_type=PLUGIN_ACTIVATION_SUCCEEDED_EVENT_TYPE,
            payload={
                "plugin_id": "ai.branespace.fixture",
                "version": "0.1.0",
                "manifest_path": "/fixture/plugins/fixture/plugin.json",
                "manifest_digest": manifest_contract_digest(manifest),
            },
        )
        report = build_activation_preflight_report(
            lifecycle_records=(lifecycle,),
            activation_candidates=(candidate,),
            source_conflicts=(),
        )
        events = RecordingEventAppender()
        service = PluginActivationService(events=events, transactions=NullTransactionManager())

        result = service.activate(
            plugin_id="ai.branespace.fixture",
            lifecycle_records=(lifecycle,),
            preflight_report=report,
            activation_candidates=(candidate,),
            existing_activation_events=(existing,),
            actor_id="user",
        )

        self.assertTrue(result.activated)
        self.assertTrue(result.already_activated)
        self.assertFalse(result.event_appended)
        self.assertEqual(events.events, [])

    def test_activate_blocked_enabled_plugin_appends_failed_event(self) -> None:
        lifecycle = lifecycle_record("ai.branespace.fixture", state=PluginLifecycleState.ENABLED)
        candidate = ActivationManifestCandidate(
            plugin_id="ai.branespace.fixture",
            manifest_path="/fixture/plugins/fixture/plugin.json",
            validation_error="entrypoints must not be empty.",
        )
        report = build_activation_preflight_report(
            lifecycle_records=(lifecycle,),
            activation_candidates=(candidate,),
            source_conflicts=(),
        )
        events = RecordingEventAppender()
        service = PluginActivationService(events=events, transactions=NullTransactionManager())

        result = service.activate(
            plugin_id="ai.branespace.fixture",
            lifecycle_records=(lifecycle,),
            preflight_report=report,
            activation_candidates=(candidate,),
            existing_activation_events=(),
            actor_id="user",
        )

        self.assertFalse(result.activated)
        self.assertTrue(result.event_appended)
        self.assertEqual(result.failure_code, "activation_manifest_invalid")
        self.assertEqual(events.events[0].event_type, PLUGIN_ACTIVATION_FAILED_EVENT_TYPE)
        self.assertEqual(
            events.events[0].payload["failure_detail"],
            "entrypoints must not be empty.",
        )

    def test_activate_plugin_with_declared_migrations_fails_until_migration_phase_exists(
        self,
    ) -> None:
        manifest = plugin_manifest(
            "ai.branespace.fixture",
            migrations=("migrations/001_init.sql",),
        )
        lifecycle = lifecycle_record("ai.branespace.fixture", state=PluginLifecycleState.ENABLED)
        candidate = ActivationManifestCandidate(
            plugin_id="ai.branespace.fixture",
            manifest_path="/fixture/plugins/fixture/plugin.json",
            manifest=manifest,
        )
        report = build_activation_preflight_report(
            lifecycle_records=(lifecycle,),
            activation_candidates=(candidate,),
            source_conflicts=(),
        )
        events = RecordingEventAppender()
        service = PluginActivationService(events=events, transactions=NullTransactionManager())

        result = service.activate(
            plugin_id="ai.branespace.fixture",
            lifecycle_records=(lifecycle,),
            preflight_report=report,
            activation_candidates=(candidate,),
            existing_activation_events=(),
            actor_id="user",
        )

        self.assertFalse(result.activated)
        self.assertEqual(result.failure_code, ACTIVATION_MIGRATION_PHASE_REQUIRED)
        self.assertEqual(events.events[0].event_type, PLUGIN_ACTIVATION_FAILED_EVENT_TYPE)
```

- [ ] **Step 7: Implement `PluginActivationService.activate(...)`**

Extend `branespace/kernel/services/plugins/activation.py`:

```python
from branespace.kernel.ports.events import EventAppender
from branespace.kernel.ports.transactions import TransactionManager
from branespace.kernel.services.plugins.activation_preflight import (
    ActivationManifestCandidate,
    PluginActivationPreflightReport,
)


class PluginActivationError(ValueError):
    """Raised when an activation command cannot start for a plugin."""


@dataclass(frozen=True)
class PluginActivationResult:
    plugin_id: str
    name: str
    version: str
    manifest_path: str | None
    manifest_digest: str | None
    activated: bool
    event_appended: bool
    already_activated: bool
    failure_code: str | None = None
    failure_detail: str | None = None


class PluginActivationService:
    def __init__(
        self,
        *,
        events: EventAppender,
        transactions: TransactionManager,
    ) -> None:
        self._events = events
        self._transactions = transactions

    def activate(
        self,
        *,
        plugin_id: str,
        lifecycle_records: Iterable[PluginLifecycleRecord],
        preflight_report: PluginActivationPreflightReport,
        activation_candidates: Iterable[ActivationManifestCandidate],
        existing_activation_events: Iterable[Event],
        actor_id: str | None,
    ) -> PluginActivationResult:
        normalized_plugin_id = validate_lifecycle_identifier("plugin_id", plugin_id)
        lifecycle_record = lifecycle_record_for(normalized_plugin_id, lifecycle_records)
        if lifecycle_record.state is not PluginLifecycleState.ENABLED:
            raise PluginActivationError(
                f"plugin must be enabled before activation: {normalized_plugin_id}."
            )

        preflight_record = preflight_record_for(normalized_plugin_id, preflight_report)
        candidate = activation_candidate_for(normalized_plugin_id, activation_candidates)
        manifest = None if candidate is None else candidate.manifest
        candidate_manifest_path = None if candidate is None else candidate.manifest_path
        manifest_digest = None if manifest is None else manifest_contract_digest(manifest)

        if preflight_record.blockers:
            blocker = preflight_record.blockers[0]
            return self._record_failure(
                lifecycle_record=lifecycle_record,
                manifest_path=preflight_record.manifest_path or candidate_manifest_path,
                manifest_digest=manifest_digest,
                failure_code=blocker.code,
                failure_detail=blocker.detail,
                actor_id=actor_id,
            )

        if manifest is None:
            return self._record_failure(
                lifecycle_record=lifecycle_record,
                manifest_path=candidate_manifest_path,
                manifest_digest=None,
                failure_code="activation_manifest_missing",
                failure_detail=f"activation manifest missing for {normalized_plugin_id}.",
                actor_id=actor_id,
            )

        if manifest.migrations:
            return self._record_failure(
                lifecycle_record=lifecycle_record,
                manifest_path=candidate_manifest_path,
                manifest_digest=manifest_digest,
                failure_code=ACTIVATION_MIGRATION_PHASE_REQUIRED,
                failure_detail=(
                    f"plugin {normalized_plugin_id} declares migrations; "
                    "plugin migration phase is not implemented."
                ),
                actor_id=actor_id,
            )

        statuses = activation_statuses_from_events(existing_activation_events)
        if candidate_manifest_path is None:
            raise PluginActivationError(
                f"plugin has no activation manifest candidate: {normalized_plugin_id}."
            )
        if plugin_is_currently_activated(
            lifecycle_record=lifecycle_record,
            manifest_path=candidate_manifest_path,
            manifest=manifest,
            statuses=statuses,
        ):
            return PluginActivationResult(
                plugin_id=lifecycle_record.plugin_id,
                name=lifecycle_record.name,
                version=lifecycle_record.version,
                manifest_path=candidate_manifest_path,
                manifest_digest=manifest_digest,
                activated=True,
                event_appended=False,
                already_activated=True,
            )

        with self._transactions.transaction():
            event = self._events.append(
                event_type=PLUGIN_ACTIVATION_SUCCEEDED_EVENT_TYPE,
                actor_id=actor_id,
                source=PLUGIN_EVENT_SOURCE,
                payload={
                    "plugin_id": lifecycle_record.plugin_id,
                    "name": lifecycle_record.name,
                    "version": lifecycle_record.version,
                    "manifest_path": candidate_manifest_path,
                    "manifest_digest": manifest_digest,
                },
            )

        return PluginActivationResult(
            plugin_id=lifecycle_record.plugin_id,
            name=lifecycle_record.name,
            version=lifecycle_record.version,
            manifest_path=candidate_manifest_path,
            manifest_digest=manifest_digest,
            activated=True,
            event_appended=bool(event.id),
            already_activated=False,
        )

    def _record_failure(
        self,
        *,
        lifecycle_record: PluginLifecycleRecord,
        manifest_path: str | None,
        manifest_digest: str | None,
        failure_code: str,
        failure_detail: str,
        actor_id: str | None,
    ) -> PluginActivationResult:
        with self._transactions.transaction():
            event = self._events.append(
                event_type=PLUGIN_ACTIVATION_FAILED_EVENT_TYPE,
                actor_id=actor_id,
                source=PLUGIN_EVENT_SOURCE,
                payload={
                    "plugin_id": lifecycle_record.plugin_id,
                    "name": lifecycle_record.name,
                    "version": lifecycle_record.version,
                    "manifest_path": manifest_path or lifecycle_record.manifest_path,
                    "manifest_digest": manifest_digest or "none",
                    "failure_code": failure_code,
                    "failure_detail": failure_detail,
                },
            )
        return PluginActivationResult(
            plugin_id=lifecycle_record.plugin_id,
            name=lifecycle_record.name,
            version=lifecycle_record.version,
            manifest_path=manifest_path,
            manifest_digest=manifest_digest,
            activated=False,
            event_appended=bool(event.id),
            already_activated=False,
            failure_code=failure_code,
            failure_detail=failure_detail,
        )
```

Add helper functions in the same file:

```python
def lifecycle_record_for(
    plugin_id: str,
    records: Iterable[PluginLifecycleRecord],
) -> PluginLifecycleRecord:
    for record in records:
        if record.plugin_id == plugin_id:
            return record
    raise PluginActivationError(f"plugin is not installed: {plugin_id}.")


def preflight_record_for(
    plugin_id: str,
    report: PluginActivationPreflightReport,
):
    for record in report.records:
        if record.plugin_id == plugin_id:
            return record
    raise PluginActivationError(f"plugin has no activation preflight record: {plugin_id}.")


def activation_candidate_for(
    plugin_id: str,
    candidates: Iterable[ActivationManifestCandidate],
) -> ActivationManifestCandidate | None:
    for candidate in candidates:
        if candidate.plugin_id == plugin_id:
            return candidate
    return None
```

- [ ] **Step 8: Run kernel activation tests**

Run:

```sh
.venv/bin/python -m unittest tests.test_plugin_activation -v
```

Expected: all tests in `tests.test_plugin_activation` pass.

## Task 2: Filtered Activation Event Reads

**Files:**
- Modify: `tests/test_events.py`
- Modify: `branespace/data_layer/sqlite/events/store.py`

- [ ] **Step 1: Add failing event read tests**

Add imports in `tests/test_events.py`:

```python
from branespace.data_layer.sqlite.events.store import read_events_by_type
```

Add this test:

```python
    def test_read_events_by_type_returns_only_matching_events_in_sequence_order(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = ensure_home(Path(tmpdir) / ".branespace")
            initialize_database(app_home)
            db_path = database_path(app_home)
            with closing(connect_database(db_path)) as connection:
                repository = SQLiteEventStore(connection)
                repository.append(
                    event_type="kernel.plugin.activation.failed",
                    actor_id="system",
                    source="test",
                    payload={"plugin_id": "ai.branespace.a"},
                )
                repository.append(
                    event_type="kernel.unrelated",
                    actor_id="system",
                    source="test",
                    payload={},
                )
                repository.append(
                    event_type="kernel.plugin.activation.succeeded",
                    actor_id="system",
                    source="test",
                    payload={"plugin_id": "ai.branespace.b"},
                )

            events = read_events_by_type(
                db_path,
                event_types=(
                    "kernel.plugin.activation.succeeded",
                    "kernel.plugin.activation.failed",
                ),
            )

        self.assertEqual(
            [event.event_type for event in events],
            [
                "kernel.plugin.activation.failed",
                "kernel.plugin.activation.succeeded",
            ],
        )
```

- [ ] **Step 2: Run the specific test and verify it fails**

Run:

```sh
.venv/bin/python -m unittest tests.test_events.EventRepositoryTests.test_read_events_by_type_returns_only_matching_events_in_sequence_order -v
```

Expected: import error for `read_events_by_type`.

- [ ] **Step 3: Implement `read_events_by_type(...)`**

Add to `branespace/data_layer/sqlite/events/store.py` after `read_events_after(...)`:

```python
def read_events_by_type(
    path: Path,
    *,
    event_types: tuple[str, ...],
) -> tuple[Event, ...]:
    if not event_types:
        return ()
    for event_type in event_types:
        require_non_empty("event_type", event_type)

    database_file = path.expanduser().resolve()
    placeholders = ", ".join("?" for _ in event_types)
    try:
        connection = sqlite3.connect(
            f"file:{database_file}?mode=ro",
            uri=True,
            isolation_level=None,
        )
        connection.row_factory = sqlite3.Row
        try:
            rows = connection.execute(
                f"""
                SELECT sequence, id, event_type, actor_id, source, payload_json, created_at
                FROM events
                WHERE event_type IN ({placeholders})
                ORDER BY sequence
                """,
                event_types,
            ).fetchall()
        finally:
            connection.close()
    except sqlite3.Error as exc:
        raise EventReadError(str(exc)) from exc
    return tuple(event_from_row(row) for row in rows)
```

- [ ] **Step 4: Run event tests**

Run:

```sh
.venv/bin/python -m unittest tests.test_events -v
```

Expected: all event tests pass.

## Task 3: Application Activation Command

**Files:**
- Modify: `branespace/app/services/plugins/dtos.py`
- Modify: `branespace/app/services/plugins/commands.py`
- Modify: `branespace/app/services/plugins/__init__.py`
- Test: `tests/test_cli.py`

- [ ] **Step 1: Add failing CLI activation tests**

Add these tests to `tests/test_cli.py` near the existing plugin lifecycle CLI tests:

```python
    def test_plugins_activate_appends_success_event_without_runtime_loading(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home = root / ".branespace"
            plugin_source_root = root / "plugin-sources"
            manifest_path = plugin_source_root / "fixture.provider" / "plugin.json"
            write_manifest(
                manifest_path,
                plugin_id="ai.branespace.fixture.provider",
                name="Fixture Provider",
                entrypoints={"python": "fixture_runtime:Plugin"},
            )
            self.run_cli(["init", "--home", str(app_home)])
            install_lifecycle_record(
                app_home,
                plugin_id="ai.branespace.fixture.provider",
                name="Fixture Provider",
                state=PluginLifecycleState.ENABLED,
                source_root=str(plugin_source_root),
                manifest_path=str(manifest_path),
            )

            code, stdout, stderr = self.run_cli(
                [
                    "plugins",
                    "activate",
                    "ai.branespace.fixture.provider",
                    "--home",
                    str(app_home),
                    "--plugin-source-root",
                    str(plugin_source_root),
                ]
            )

            self.assertEqual(code, 0)
            self.assertEqual(stderr, "")
            self.assertIn("Activated plugin: ai.branespace.fixture.provider", stdout)
            self.assertIn("runtime_loaded: no", stdout)
            _, event_types = lifecycle_records_and_event_types(app_home)
            self.assertEqual(event_types, ("kernel.plugin.activation.succeeded",))

    def test_plugins_activate_is_idempotent_for_same_manifest_digest(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home = root / ".branespace"
            plugin_source_root = root / "plugin-sources"
            manifest_path = plugin_source_root / "fixture.provider" / "plugin.json"
            write_manifest(
                manifest_path,
                plugin_id="ai.branespace.fixture.provider",
                entrypoints={"python": "fixture_runtime:Plugin"},
            )
            self.run_cli(["init", "--home", str(app_home)])
            install_lifecycle_record(
                app_home,
                plugin_id="ai.branespace.fixture.provider",
                state=PluginLifecycleState.ENABLED,
                source_root=str(plugin_source_root),
                manifest_path=str(manifest_path),
            )

            first_code, _, first_stderr = self.run_cli(
                [
                    "plugins",
                    "activate",
                    "ai.branespace.fixture.provider",
                    "--home",
                    str(app_home),
                    "--plugin-source-root",
                    str(plugin_source_root),
                ]
            )
            second_code, second_stdout, second_stderr = self.run_cli(
                [
                    "plugins",
                    "activate",
                    "ai.branespace.fixture.provider",
                    "--home",
                    str(app_home),
                    "--plugin-source-root",
                    str(plugin_source_root),
                ]
            )

            self.assertEqual(first_code, 0)
            self.assertEqual(first_stderr, "")
            self.assertEqual(second_code, 0)
            self.assertEqual(second_stderr, "")
            self.assertIn(
                "Plugin already activated: ai.branespace.fixture.provider",
                second_stdout,
            )
            _, event_types = lifecycle_records_and_event_types(app_home)
            self.assertEqual(event_types, ("kernel.plugin.activation.succeeded",))

    def test_plugins_activate_blocked_enabled_plugin_appends_failed_event(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home = root / ".branespace"
            plugin_source_root = root / "plugin-sources"
            manifest_path = plugin_source_root / "fixture.blocked" / "plugin.json"
            write_manifest(
                manifest_path,
                plugin_id="ai.branespace.fixture.blocked",
                entrypoints={},
            )
            self.run_cli(["init", "--home", str(app_home)])
            install_lifecycle_record(
                app_home,
                plugin_id="ai.branespace.fixture.blocked",
                state=PluginLifecycleState.ENABLED,
                source_root=str(plugin_source_root),
                manifest_path=str(manifest_path),
            )

            code, stdout, stderr = self.run_cli(
                [
                    "plugins",
                    "activate",
                    "ai.branespace.fixture.blocked",
                    "--home",
                    str(app_home),
                    "--plugin-source-root",
                    str(plugin_source_root),
                ]
            )

            self.assertEqual(code, 1)
            self.assertEqual(stderr, "")
            self.assertIn("Plugin activation failed: ai.branespace.fixture.blocked", stdout)
            self.assertIn("failure_code: activation_manifest_invalid", stdout)
            _, event_types = lifecycle_records_and_event_types(app_home)
            self.assertEqual(event_types, ("kernel.plugin.activation.failed",))
```

- [ ] **Step 2: Run the first CLI activation test and verify it fails**

Run:

```sh
.venv/bin/python -m unittest tests.test_cli.CliTests.test_plugins_activate_appends_success_event_without_runtime_loading -v
```

Expected: argparse error because `plugins activate` is not registered.

- [ ] **Step 3: Add activation DTOs and error exports**

Modify `branespace/app/services/plugins/dtos.py`:

```python
@dataclass(frozen=True)
class PluginActivationCommandResult:
    plugin_id: str
    name: str
    version: str
    activated: bool
    already_activated: bool
    event_appended: bool
    manifest_path: str | None
    manifest_digest: str | None
    failure_code: str | None = None
    failure_detail: str | None = None
```

Modify `branespace/app/services/plugins/__init__.py` to import/export:

```python
PluginActivationCommandError,
activate_plugin,
PluginActivationCommandResult,
```

- [ ] **Step 4: Implement `activate_plugin(...)` app service**

Modify `branespace/app/services/plugins/commands.py` imports:

```python
from branespace.app.runtime.plugin_sources import (
    discover_activation_manifest_candidates,
    discover_source_plugins,
)
from branespace.data_layer.sqlite.events.store import read_events_by_type
from branespace.kernel.domain.plugins import (
    PLUGIN_ACTIVATION_FAILED_EVENT_TYPE,
    PLUGIN_ACTIVATION_SUCCEEDED_EVENT_TYPE,
)
from branespace.kernel.services.plugins.activation import (
    PluginActivationError,
    PluginActivationService,
)
from branespace.kernel.services.plugins.activation_preflight import (
    build_activation_preflight_report,
)
```

Add app-service error and command:

```python
class PluginActivationCommandError(RuntimeError):
    """Raised when a plugin activation command cannot be attempted."""


def activate_plugin(
    *,
    home: Path | None,
    plugin_id: str,
    plugin_source_roots: Iterable[Path],
    actor_id: str | None = None,
) -> PluginActivationCommandResult:
    app_home = resolve_home(home)
    db_path = database_path(app_home)
    if not db_path.is_file():
        raise PluginActivationCommandError(
            "Branespace home is not initialized; run `branespace init` first."
        )

    discovery = discover_source_plugins(plugin_source_roots)
    activation_candidates = discover_activation_manifest_candidates(discovery)
    existing_activation_events = read_events_by_type(
        db_path,
        event_types=(
            PLUGIN_ACTIVATION_SUCCEEDED_EVENT_TYPE,
            PLUGIN_ACTIVATION_FAILED_EVENT_TYPE,
        ),
    )

    try:
        with closing(connect_database(db_path)) as connection:
            lifecycle_records = SQLitePluginLifecycleStore(connection).list_records()
            report = build_activation_preflight_report(
                lifecycle_records=lifecycle_records,
                activation_candidates=activation_candidates,
                source_conflicts=discovery.conflicts,
            )
            service = PluginActivationService(
                events=SQLiteEventStore(connection),
                transactions=SQLiteUnitOfWork(connection),
            )
            result = service.activate(
                plugin_id=plugin_id,
                lifecycle_records=lifecycle_records,
                preflight_report=report,
                activation_candidates=activation_candidates,
                existing_activation_events=existing_activation_events,
                actor_id=actor_id,
            )
    except (PluginLifecycleValidationError, PluginActivationError) as exc:
        raise PluginActivationCommandError(str(exc)) from exc

    return PluginActivationCommandResult(
        plugin_id=result.plugin_id,
        name=result.name,
        version=result.version,
        activated=result.activated,
        already_activated=result.already_activated,
        event_appended=result.event_appended,
        manifest_path=result.manifest_path,
        manifest_digest=result.manifest_digest,
        failure_code=result.failure_code,
        failure_detail=result.failure_detail,
    )
```

- [ ] **Step 5: Add CLI parser and output**

Modify `branespace/app/cli/main.py` imports from `branespace.app.services.plugins`:

```python
PluginActivationCommandError,
PluginActivationCommandResult,
activate_plugin,
```

Add parser setup after `plugins_preflight_parser`:

```python
    plugins_activate_parser = plugin_subcommands.add_parser(
        "activate",
        help="Record durable activation of an enabled plugin's contracts.",
    )
    plugins_activate_parser.add_argument("plugin_id", help="Canonical plugin id to activate.")
    add_home_argument(plugins_activate_parser)
    add_plugin_source_roots_argument(plugins_activate_parser)
    plugins_activate_parser.set_defaults(func=run_plugins_activate)
```

Add command handler:

```python
def run_plugins_activate(args: argparse.Namespace) -> int:
    try:
        result = activate_plugin(
            home=args.home,
            plugin_id=args.plugin_id,
            plugin_source_roots=plugin_source_roots_from_args(args),
        )
    except PluginActivationCommandError as exc:
        print(str(exc), file=sys.stderr)
        return 1

    print_plugin_activation_result(result)
    return 0 if result.activated else 1
```

Add printer:

```python
def print_plugin_activation_result(result: PluginActivationCommandResult) -> None:
    if result.activated and result.already_activated:
        print(f"Plugin already activated: {result.plugin_id}")
    elif result.activated:
        print(f"Activated plugin: {result.plugin_id}")
    else:
        print(f"Plugin activation failed: {result.plugin_id}")
    print(f"name: {result.name}")
    print(f"version: {result.version}")
    activated = "yes" if result.activated else "no"
    print(f"activated: {activated}")
    print("runtime_loaded: no")
    print(f"manifest: {result.manifest_path or 'none'}")
    print(f"manifest_digest: {result.manifest_digest or 'none'}")
    if result.failure_code is not None:
        print(f"failure_code: {result.failure_code}")
    if result.failure_detail is not None:
        print(f"failure_detail: {result.failure_detail}")
```

- [ ] **Step 6: Run CLI activation tests**

Run:

```sh
.venv/bin/python -m unittest tests.test_cli.CliTests.test_plugins_activate_appends_success_event_without_runtime_loading tests.test_cli.CliTests.test_plugins_activate_is_idempotent_for_same_manifest_digest tests.test_cli.CliTests.test_plugins_activate_blocked_enabled_plugin_appends_failed_event -v
```

Expected: all three tests pass.

## Task 4: Derived Activated Status In Queries And Doctor

**Files:**
- Modify: `branespace/app/services/plugins/queries.py`
- Modify: `branespace/app/runtime/status.py`
- Modify: `tests/test_cli.py`
- Modify: `tests/test_local_status.py`

- [ ] **Step 1: Add failing list/status tests for derived activation**

Add to `tests/test_cli.py`:

```python
    def test_plugins_list_reports_current_activation_from_events_and_source_digest(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home = root / ".branespace"
            plugin_source_root = root / "plugin-sources"
            manifest_path = plugin_source_root / "fixture.provider" / "plugin.json"
            write_manifest(
                manifest_path,
                plugin_id="ai.branespace.fixture.provider",
                entrypoints={"python": "fixture_runtime:Plugin"},
            )
            self.run_cli(["init", "--home", str(app_home)])
            install_lifecycle_record(
                app_home,
                plugin_id="ai.branespace.fixture.provider",
                state=PluginLifecycleState.ENABLED,
                source_root=str(plugin_source_root),
                manifest_path=str(manifest_path),
            )
            self.run_cli(
                [
                    "plugins",
                    "activate",
                    "ai.branespace.fixture.provider",
                    "--home",
                    str(app_home),
                    "--plugin-source-root",
                    str(plugin_source_root),
                ]
            )

            code, stdout, stderr = self.run_cli(
                [
                    "plugins",
                    "list",
                    "--home",
                    str(app_home),
                    "--plugin-source-root",
                    str(plugin_source_root),
                ]
            )

        self.assertEqual(code, 0)
        self.assertEqual(stderr, "")
        self.assertIn("ai.branespace.fixture.provider", stdout)
        self.assertIn("  activated: yes", stdout)
        self.assertIn("  runtime_loaded: no", stdout)
```

Add to `tests/test_local_status.py`:

```python
    def test_status_reports_activated_plugins_from_matching_activation_events(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home = ensure_home(root / ".branespace")
            initialize_database(app_home)
            plugin_source_root = root / "plugin-sources"
            manifest_path = plugin_source_root / "fixture.provider" / "plugin.json"
            write_manifest(
                manifest_path,
                plugin_id="ai.branespace.fixture.provider",
                entrypoints={"python": "fixture_runtime:Plugin"},
            )

            with closing(connect_database(database_path(app_home))) as connection:
                store = SQLitePluginLifecycleStore(connection)
                store.install(
                    plugin_id="ai.branespace.fixture.provider",
                    name="Fixture Provider",
                    version="0.1.0",
                    source_root=str(plugin_source_root),
                    manifest_path=str(manifest_path),
                )
                store.update_state(
                    plugin_id="ai.branespace.fixture.provider",
                    state=PluginLifecycleState.ENABLED,
                )

            from branespace.app.services.plugins import activate_plugin

            activate_plugin(
                home=app_home,
                plugin_id="ai.branespace.fixture.provider",
                plugin_source_roots=(plugin_source_root,),
            )

            status = local_kernel_status(app_home, plugin_source_roots=[plugin_source_root])
            activated_plugins = check_named(status.checks, "activated plugins")
            runtime_loaded_plugins = check_named(status.checks, "runtime-loaded plugins")

        self.assertEqual(activated_plugins.state, StatusState.PASS)
        self.assertEqual(activated_plugins.detail, "1 activated")
        self.assertEqual(runtime_loaded_plugins.detail, "0 runtime loaded")
```

- [ ] **Step 2: Run the new query/status tests and verify they fail**

Run:

```sh
.venv/bin/python -m unittest tests.test_cli.CliTests.test_plugins_list_reports_current_activation_from_events_and_source_digest tests.test_local_status.LocalNodeStatusProbeTests.test_status_reports_activated_plugins_from_matching_activation_events -v
```

Expected: list/status still report `0 activated` or `activated: no`.

- [ ] **Step 3: Update `list_plugins(...)` to fold activation events**

Modify `branespace/app/services/plugins/queries.py` imports:

```python
from branespace.data_layer.sqlite.events.store import read_events_by_type
from branespace.kernel.domain.plugins import (
    PLUGIN_ACTIVATION_FAILED_EVENT_TYPE,
    PLUGIN_ACTIVATION_SUCCEEDED_EVENT_TYPE,
)
from branespace.kernel.services.plugins.activation import (
    activation_statuses_from_events,
    plugin_is_currently_activated,
)
```

In `list_plugins(...)`, after lifecycle records are loaded, read activation events only when the database exists:

```python
    activation_statuses = {}
    if lifecycle_error is None:
        activation_events = read_events_by_type(
            database_path(app_home),
            event_types=(
                PLUGIN_ACTIVATION_SUCCEEDED_EVENT_TYPE,
                PLUGIN_ACTIVATION_FAILED_EVENT_TYPE,
            ),
        )
        activation_statuses = activation_statuses_from_events(activation_events)
```

Pass `activation_statuses` into `plugin_list_entry(...)`, then compute `activated`:

```python
        activated=(
            lifecycle_record is not None
            and source_record is not None
            and plugin_is_currently_activated(
                lifecycle_record=lifecycle_record,
                manifest_path=source_record.manifest_path,
                manifest=source_record.manifest,
                statuses=activation_statuses,
            )
        ),
```

- [ ] **Step 4: Update status activated count from event fold**

Modify `branespace/app/runtime/status.py` imports as in Step 3. In `LocalNodeStatusProbe.checks(...)`, after lifecycle records load, read activation events and statuses only when the DB is available:

```python
        activation_statuses = {}
        if db.exists and db.reachable and lifecycle_error is None:
            activation_statuses = activation_statuses_from_events(
                read_events_by_type(
                    db_path,
                    event_types=(
                        PLUGIN_ACTIVATION_SUCCEEDED_EVENT_TYPE,
                        PLUGIN_ACTIVATION_FAILED_EVENT_TYPE,
                    ),
                )
            )
```

Change `activated_plugins_check()` to accept lifecycle records, source discovery, and statuses:

```python
def activated_plugins_check(
    lifecycle_records: Iterable[PluginLifecycleRecord],
    source_discovery: SourcePluginDiscovery,
    activation_statuses: Mapping[str, PluginActivationStatus],
) -> StatusCheck:
    source_by_id = {record.manifest.id: record for record in source_discovery.records}
    activated_count = 0
    for lifecycle_record in lifecycle_records:
        source_record = source_by_id.get(lifecycle_record.plugin_id)
        if source_record is None:
            continue
        if plugin_is_currently_activated(
            lifecycle_record=lifecycle_record,
            manifest_path=source_record.manifest_path,
            manifest=source_record.manifest,
            statuses=activation_statuses,
        ):
            activated_count += 1
    return StatusCheck(
        name="activated plugins",
        state=StatusState.PASS,
        detail=f"{activated_count} {activated_word(activated_count)}",
    )


def activated_word(count: int) -> str:
    return "activated" if count == 1 else "activated"
```

The word helper is deliberately boring because the existing status text is `0 activated`.

- [ ] **Step 5: Run query/status tests**

Run:

```sh
.venv/bin/python -m unittest tests.test_cli.CliTests.test_plugins_list_reports_current_activation_from_events_and_source_digest tests.test_local_status.LocalNodeStatusProbeTests.test_status_reports_activated_plugins_from_matching_activation_events -v
```

Expected: both tests pass.

## Task 5: Architecture And Documentation Guards

**Files:**
- Modify: `tests/test_architecture.py`
- Modify: `tests/test_project_metadata.py`
- Modify: `README.md`
- Modify: `BRANESPACE_PROJECT_BLUEPRINT.md`

- [ ] **Step 1: Add architecture guards**

Add to `tests/test_architecture.py`:

```python
    def test_activation_paths_do_not_populate_active_capability_registry_or_load_runtime(
        self,
    ) -> None:
        activation_paths = (
            PACKAGE_ROOT / "kernel" / "services" / "plugins" / "activation.py",
            PACKAGE_ROOT / "app" / "services" / "plugins" / "commands.py",
        )
        forbidden_symbols = (
            "ActiveCapabilityRegistry",
            "from_active_manifests",
            "register_active_manifest",
            "__import__",
            "importlib",
            "runpy",
            "subprocess",
        )
        offenders = []
        for path in activation_paths:
            text = path.read_text(encoding="utf-8")
            for forbidden_symbol in forbidden_symbols:
                if forbidden_symbol in text:
                    offenders.append(
                        f"{path.relative_to(PACKAGE_ROOT)} references {forbidden_symbol}"
                    )

        self.assertEqual(offenders, [])

    def test_no_plugin_phase_projection_table_or_lifecycle_phase_cache_is_declared(self) -> None:
        migration_text = "\n".join(
            path.read_text(encoding="utf-8")
            for path in (PACKAGE_ROOT / "data_layer" / "sqlite" / "migrations").glob("*.sql")
        )

        self.assertNotIn("plugin_phase_status", migration_text)
        self.assertNotIn("projection_phase", migration_text)
```

- [ ] **Step 2: Add ADR metadata guard**

Extend `tests/test_project_metadata.py`:

```python
    def test_plugin_activation_adr_rejects_phase_status_table_and_runtime_loading(self) -> None:
        adr = (
            PROJECT_ROOT
            / "docs/adr/ADR-012-plugin-activation-is-separate-from-runtime-loading.md"
        ).read_text(encoding="utf-8")
        normalized = " ".join(adr.split())

        self.assertIn("must not add a physical `plugin_phase_status` table", normalized)
        self.assertIn("must not execute against the branespace kernel database", normalized)
        self.assertIn("must not be populated during source discovery", normalized)
```

- [ ] **Step 3: Update README and blueprint wording**

In `README.md`, update the current architecture/status paragraph to mention:

```markdown
Activation is event-backed contract admission only. It appends activation
phase events and derives current activation status from those events plus
explicit source manifests. It does not load runtime code, register active
capability providers, execute plugin SQL, grant permissions, enforce settings
schemas, or create a phase-status table.
```

In `BRANESPACE_PROJECT_BLUEPRINT.md`, update the source package boundary section near the existing activation preflight paragraph with the same boundary, adapted to project prose.

- [ ] **Step 4: Run architecture and metadata tests**

Run:

```sh
.venv/bin/python -m unittest tests.test_architecture tests.test_project_metadata -v
```

Expected: all tests pass.

## Task 6: Final Verification

**Files:**
- No new files beyond those already listed.

- [ ] **Step 1: Run focused plugin/event/status/CLI tests**

Run:

```sh
.venv/bin/python -m unittest \
  tests.test_plugin_activation \
  tests.test_events \
  tests.test_cli \
  tests.test_local_status \
  tests.test_architecture \
  tests.test_project_metadata \
  -v
```

Expected: all selected tests pass.

- [ ] **Step 2: Run full unit test suite**

Run:

```sh
.venv/bin/python -m unittest discover -s tests -v
```

Expected: all tests pass.

- [ ] **Step 3: Run lint and formatting checks**

Run:

```sh
.venv/bin/ruff check .
.venv/bin/ruff format --check .
git diff --check
```

Expected: all commands exit 0.

- [ ] **Step 4: Inspect final diff for forbidden scope**

Run:

```sh
git diff --stat
git diff -- branespace plugins shell docs/adr README.md BRANESPACE_PROJECT_BLUEPRINT.md tests
```

Expected:

- no SQLite migration file added;
- no `plugin_phase_status`;
- no `projection_phase`;
- no mutating HTTP route;
- no plugin runtime import;
- no `ActiveCapabilityRegistry` use in activation/preflight/source/catalog paths;
- no frontend changes;
- no plugin SQL execution.

- [ ] **Step 5: Commit**

Use a commit message that names the boundary:

```sh
git add -A
git commit -m "Add event-backed plugin activation command"
```
