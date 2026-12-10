"""Plugin manifests, activation phases and staged runtime-artifact test fixtures."""

from __future__ import annotations

import json
from contextlib import closing, nullcontext
from pathlib import Path
from typing import Any

from branespace.app.runtime.storage.selection import initialize_selected_core
from branespace.app.services.extensions.management.lifecycle.commands import (
    enable_plugin,
    install_plugin,
)
from branespace.bootstrap.home.paths import ensure_home
from branespace.data_layer.sqlite.database.manager import (
    connect_database,
    database_path,
)
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from branespace.kernel.domain.extensions.plugins import (
    PLUGIN_ACTIVATION_FAILED_EVENT_TYPE,
    PLUGIN_ACTIVATION_SUCCEEDED_EVENT_TYPE,
    PluginLifecycleRecord,
    PluginLifecycleState,
    PluginManifest,
)
from branespace.kernel.domain.governance.commands import LOCAL_CLI_COMMAND_ORIGIN
from branespace.kernel.domain.substrate.events import Event
from branespace.kernel.services.extensions.plugins.activation import (
    PluginActivationService,
    PluginRuntimeArtifactPhaseResult,
    manifest_contract_digest,
)
from branespace.kernel.services.extensions.plugins.activation_preflight import (
    ActivationManifestCandidate,
)
from tests.support.substrate.home import initialized_home as _pooled_initialized_home

PLUGIN_ID = "ai.branespace.fixture.runtime_artifacts"
MANIFEST_PATH = "/fixture/plugins/runtime-artifacts/plugin.json"
REVISION_A = "sha256:" + "a" * 64
REVISION_B = "sha256:" + "b" * 64
OMITTED = object()


class RecordingEventAppender:
    def __init__(self, *, next_sequence: int = 1) -> None:
        self._next_sequence = next_sequence
        self.events: list[Event] = []

    def append(
        self,
        *,
        event_type: str,
        actor_id: str | None,
        source: str,
        payload: dict[str, Any],
    ) -> Event:
        record = Event(
            sequence=self._next_sequence,
            id=f"event-{self._next_sequence}",
            event_type=event_type,
            actor_id=actor_id,
            source=source,
            payload=payload,
            created_at="2026-07-11T00:00:00.000Z",
        )
        self._next_sequence += 1
        self.events.append(record)
        return record


class NullTransactionManager:
    def transaction(self):
        return nullcontext()


def plugin_manifest(
    *,
    version: str = "0.1.0",
    runtime_artifacts: object = OMITTED,
    provider_runtime_artifacts: object = OMITTED,
    provided_capabilities: object = OMITTED,
) -> PluginManifest:
    data: dict[str, object] = {
        "id": PLUGIN_ID,
        "name": PLUGIN_ID,
        "version": version,
        "type": "provider",
        "entrypoints": {"python": "runtime:register"},
        "capabilities": {
            "provides": [] if provided_capabilities is OMITTED else provided_capabilities,
            "requires": [],
        },
        "brane_types": [],
        "relation_types": [],
        "event_types": [],
        "projections": [],
        "streams": [],
        "migrations": [],
        "settings_schema": {},
    }
    if runtime_artifacts is not OMITTED:
        data["runtime_artifacts"] = runtime_artifacts
    if provider_runtime_artifacts is not OMITTED:
        data["provider_runtime_artifacts"] = provider_runtime_artifacts
    return PluginManifest.from_mapping(data)


def lifecycle_record(*, version: str = "0.1.0") -> PluginLifecycleRecord:
    return PluginLifecycleRecord(
        plugin_id=PLUGIN_ID,
        name=PLUGIN_ID,
        version=version,
        state=PluginLifecycleState.ENABLED,
        source_root="/fixture/plugins",
        manifest_path=MANIFEST_PATH,
        installed_at="2026-07-11T00:00:00.000Z",
        updated_at="2026-07-11T00:00:00.000Z",
    )


def artifact_phase(
    manifest: PluginManifest,
    revision: str,
) -> PluginRuntimeArtifactPhaseResult:
    return PluginRuntimeArtifactPhaseResult.completed(
        plugin_id=PLUGIN_ID,
        manifest_digest=manifest_contract_digest(manifest),
        artifact_paths=manifest.runtime_artifacts,
        runtime_artifact_revision=revision,
    )


def activate_with_service(
    *,
    manifest: PluginManifest,
    runtime_artifact_phase_result: PluginRuntimeArtifactPhaseResult | None = None,
    existing_events: tuple[Event, ...] = (),
    next_event_sequence: int = 1,
    runtime_artifact_phase_valid: bool = True,
):
    lifecycle = lifecycle_record(version=manifest.version)
    candidate = ActivationManifestCandidate(
        plugin_id=PLUGIN_ID,
        manifest_path=MANIFEST_PATH,
        manifest=manifest,
    )
    appender = RecordingEventAppender(next_sequence=next_event_sequence)
    service = PluginActivationService(
        events=appender,
        transactions=NullTransactionManager(),
    )
    result = service.activate(
        plugin_id=PLUGIN_ID,
        read_lifecycle_records=lambda: (lifecycle,),
        activation_candidates=(candidate,),
        source_conflicts=(),
        read_existing_activation_events=lambda: existing_events,
        actor_id="test-user",
        runtime_artifact_phase_result=runtime_artifact_phase_result,
        runtime_artifact_phase_validator=lambda phase: runtime_artifact_phase_valid,
    )
    return result, tuple(appender.events)


def activation_event(
    *,
    sequence: int,
    manifest: PluginManifest,
    revision: object,
) -> Event:
    return Event(
        sequence=sequence,
        id=f"event-{sequence}",
        event_type=PLUGIN_ACTIVATION_SUCCEEDED_EVENT_TYPE,
        actor_id="test-user",
        source="kernel.plugins",
        payload={
            "plugin_id": PLUGIN_ID,
            "name": PLUGIN_ID,
            "version": manifest.version,
            "manifest_path": MANIFEST_PATH,
            "manifest_digest": manifest_contract_digest(manifest),
            "runtime_artifact_revision": revision,
        },
        created_at="2026-07-11T00:00:00.000Z",
    )


def initialized_home(root: Path) -> Path:
    from tests.support.substrate import home as substrate_home

    if (
        ensure_home is substrate_home._ORIGINAL_ENSURE_HOME
        and initialize_selected_core is substrate_home._ORIGINAL_INITIALIZE_SELECTED_CORE
    ):
        return _pooled_initialized_home(root)
    app_home = ensure_home(root / ".branespace")
    initialize_selected_core(app_home)
    return app_home


def write_plugin_release(
    source_root: Path,
    *,
    version: str,
    artifact_contents: dict[str, bytes],
    declared_paths: tuple[str, ...],
    extra_files: dict[str, bytes] | None = None,
) -> Path:
    plugin_root = source_root / "runtime-artifacts"
    plugin_root.mkdir(parents=True, exist_ok=True)
    for relative_path, content in {**artifact_contents, **(extra_files or {})}.items():
        artifact_path = plugin_root / relative_path
        artifact_path.parent.mkdir(parents=True, exist_ok=True)
        artifact_path.write_bytes(content)
    manifest_path = plugin_root / "plugin.json"
    manifest_path.write_text(
        json.dumps(
            {
                "id": PLUGIN_ID,
                "name": PLUGIN_ID,
                "version": version,
                "type": "provider",
                "entrypoints": {"python": "runtime:register"},
                "runtime_artifacts": list(reversed(declared_paths)),
                "capabilities": {"provides": [], "requires": []},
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
    return manifest_path


def install_enable(app_home: Path, source_root: Path) -> None:
    install_plugin(
        home=app_home,
        plugin_id=PLUGIN_ID,
        plugin_source_roots=(source_root,),
        command_origin=LOCAL_CLI_COMMAND_ORIGIN,
        actor_id="test-user",
    )
    enable_plugin(
        home=app_home,
        plugin_id=PLUGIN_ID,
        command_origin=LOCAL_CLI_COMMAND_ORIGIN,
        actor_id="test-user",
    )


def all_events(app_home: Path) -> tuple[Event, ...]:
    with closing(connect_database(database_path(app_home))) as connection:
        return SQLiteEventStore(connection).list_events()


def activation_events(app_home: Path) -> tuple[Event, ...]:
    with closing(connect_database(database_path(app_home))) as connection:
        return SQLiteEventStore(connection).list_events_by_type(
            event_types=(
                PLUGIN_ACTIVATION_SUCCEEDED_EVENT_TYPE,
                PLUGIN_ACTIVATION_FAILED_EVENT_TYPE,
            )
        )


def required_revision(value: str | None) -> str:
    if value is None:
        raise AssertionError("activation did not return a runtime artifact revision")
    return value
