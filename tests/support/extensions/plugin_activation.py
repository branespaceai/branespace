"""Shared setup values and collaborators for this conformance boundary."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager, nullcontext
from typing import Any

from branespace.kernel.domain.extensions.plugins import (
    PluginLifecycleRecord,
    PluginLifecycleState,
    PluginManifest,
)
from branespace.kernel.domain.substrate.events import Event
from branespace.kernel.services.extensions.plugins.activation import (
    PluginActivationResult,
    PluginActivationService,
    PluginRuntimeArtifactPhaseResult,
    activation_declaration_catalog_capacity_exceeded,
    manifest_contract_digest,
)
from branespace.kernel.services.extensions.plugins.activation_preflight import (
    ActivationManifestCandidate,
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


class RecordingTransactionManager:
    def __init__(self, operations: list[str]) -> None:
        self.active = False
        self._operations = operations

    @contextmanager
    def transaction(self) -> Iterator[None]:
        self._operations.append("begin")
        self.active = True
        try:
            yield
        except Exception:
            self.active = False
            self._operations.append("rollback")
            raise
        else:
            self.active = False
            self._operations.append("commit")


class TransactionObservingEventAppender:
    def __init__(
        self,
        transactions: RecordingTransactionManager,
        operations: list[str],
    ) -> None:
        self._transactions = transactions
        self._operations = operations
        self.events: list[Event] = []

    def append(
        self,
        *,
        event_type: str,
        actor_id: str | None,
        source: str,
        payload: dict[str, Any],
    ) -> Event:
        if not self._transactions.active:
            raise AssertionError("event append must happen inside transaction")
        self._operations.append("append")
        event_record = event(
            sequence=len(self.events) + 1,
            event_type=event_type,
            actor_id=actor_id,
            source=source,
            payload=payload,
        )
        self.events.append(event_record)
        return event_record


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


def feature_manifest_data(plugin_id: str) -> dict[str, object]:
    return {
        "id": plugin_id,
        "name": plugin_id,
        "version": "0.1.0",
        "type": "feature",
        "entrypoints": {},
        "capabilities": {"provides": [], "requires": []},
        "brane_types": [],
        "relation_types": [],
        "event_types": [],
        "projections": [],
        "streams": [],
        "migrations": [],
        "settings_schema": {},
    }


def plugin_manifest(
    plugin_id: str,
    *,
    version: str = "0.1.0",
    provides: tuple[str, ...] = (),
    requires: tuple[str, ...] = (),
    migrations: tuple[str, ...] = (),
    metadata_facet_schemas: tuple[dict[str, object], ...] = (),
    connection_types: tuple[dict[str, object], ...] = (),
    settings_actions: tuple[dict[str, object], ...] = (),
) -> PluginManifest:
    data = feature_manifest_data(plugin_id)
    data["version"] = version
    data["entrypoints"] = {"python": "fixture_runtime:Plugin"}
    data["capabilities"] = {
        "provides": [
            {"name": capability_name, "risk_class": "low"} for capability_name in provides
        ],
        "requires": list(requires),
    }
    data["migrations"] = list(migrations)
    if metadata_facet_schemas:
        data["metadata_facet_schemas"] = list(metadata_facet_schemas)
    if connection_types:
        data["connection_types"] = list(connection_types)
    if settings_actions:
        data["settings_actions"] = list(settings_actions)
    return PluginManifest.from_mapping(data)


def plugin_domain_record_manifest(
    plugin_id: str,
    *,
    version: str,
    schema_max_length: int,
) -> PluginManifest:
    return plugin_domain_record_catalog_manifest(
        plugin_id,
        version=version,
        identity_stem="example.item",
        record_type_count=1,
        schema_max_length=schema_max_length,
    )


def plugin_domain_record_catalog_manifest(
    plugin_id: str,
    *,
    version: str,
    identity_stem: str,
    record_type_count: int,
    schema_max_length: int = 100,
    schema_padding: str | None = None,
) -> PluginManifest:
    declarations: list[dict[str, object]] = []
    brane_types: list[str] = []
    relation_types: list[str] = []
    event_types: list[str] = []
    for index in range(record_type_count):
        record_stem = identity_stem if record_type_count == 1 else f"{identity_stem}{index}"
        stable_brane_type = record_stem
        version_brane_type = f"{record_stem}.version"
        has_version_relation_type = f"{record_stem}.has_version"
        version_content_relation_type = f"{record_stem}.content"
        created_event_type = f"{record_stem}.created"
        replaced_event_type = f"{record_stem}.replaced"
        tombstoned_event_type = f"{record_stem}.tombstoned"
        properties: dict[str, object] = {
            "title": {
                "type": "string",
                "minLength": 1,
                "maxLength": schema_max_length,
            }
        }
        if schema_padding is not None:
            properties["padding"] = {"type": "string", "const": schema_padding}
        record_schema: dict[str, object] = {
            "type": "object",
            "additionalProperties": False,
            "properties": properties,
            "required": ["title"],
        }
        declarations.append(
            {
                "record_type_id": f"{record_stem}.v1",
                "stable_brane_type": stable_brane_type,
                "version_brane_type": version_brane_type,
                "has_version_relation_type": has_version_relation_type,
                "version_content_relation_type": version_content_relation_type,
                "created_event_type": created_event_type,
                "replaced_event_type": replaced_event_type,
                "tombstoned_event_type": tombstoned_event_type,
                "record_schema_id": f"{record_stem}.schema.v1",
                "record_schema": record_schema,
                "display": {"label_field": "/title", "summary_fields": []},
                "semantic_fields": ["/title"],
            }
        )
        brane_types.extend((stable_brane_type, version_brane_type))
        relation_types.extend((has_version_relation_type, version_content_relation_type))
        event_types.extend((created_event_type, replaced_event_type, tombstoned_event_type))

    return PluginManifest.from_mapping(
        {
            "id": plugin_id,
            "name": plugin_id,
            "version": version,
            "type": "feature",
            "entrypoints": {},
            "capabilities": {"provides": [], "requires": []},
            "brane_types": brane_types,
            "relation_types": relation_types,
            "event_types": event_types,
            "projections": [],
            "streams": [],
            "migrations": [],
            "settings_schema": {},
            "domain_record_types": declarations,
        }
    )


def activate_domain_record_manifest(
    manifest: PluginManifest,
    *,
    existing_events: tuple[Event, ...] = (),
) -> tuple[PluginActivationResult, RecordingEventAppender]:
    lifecycle = lifecycle_record(
        manifest.id,
        state=PluginLifecycleState.ENABLED,
        version=manifest.version,
    )
    candidate = ActivationManifestCandidate(
        plugin_id=manifest.id,
        manifest_path=lifecycle.manifest_path,
        manifest=manifest,
    )
    appended = RecordingEventAppender()
    result = PluginActivationService(
        events=appended,
        transactions=NullTransactionManager(),
    ).activate(
        plugin_id=manifest.id,
        read_lifecycle_records=lambda: (lifecycle,),
        activation_candidates=(candidate,),
        source_conflicts=(),
        read_existing_activation_events=lambda: existing_events,
        actor_id="user",
        # This fixture isolates declaration history; native receipt tests use real storage.
        record_schema_validator=lambda _request: True,
    )
    return result, appended


def declaration_catalog_capacity_exceeded_for_candidate(manifest: PluginManifest) -> bool:
    return activation_declaration_catalog_capacity_exceeded(
        lifecycle_records=(),
        activation_candidates=(),
        activation_statuses={},
        candidate_plugin_id=manifest.id,
        candidate_manifest=manifest,
    )


def plugin_view_manifest(*, version: str, operations: tuple[str, ...]) -> PluginManifest:
    return PluginManifest.from_mapping(
        {
            "id": "ai.branespace.fixture",
            "name": "Fixture",
            "version": version,
            "type": "feature",
            "entrypoints": {},
            "capabilities": {"provides": [], "requires": []},
            "brane_types": ["example.item", "example.item.version"],
            "relation_types": ["example.item.has_version", "example.item.content"],
            "event_types": [
                "example.item.created",
                "example.item.replaced",
                "example.item.tombstoned",
            ],
            "projections": [],
            "streams": [],
            "migrations": [],
            "settings_schema": {},
            "runtime_artifacts": ["view.js"],
            "domain_record_types": [
                {
                    "record_type_id": "example.item.v1",
                    "stable_brane_type": "example.item",
                    "version_brane_type": "example.item.version",
                    "has_version_relation_type": "example.item.has_version",
                    "version_content_relation_type": "example.item.content",
                    "created_event_type": "example.item.created",
                    "replaced_event_type": "example.item.replaced",
                    "tombstoned_event_type": "example.item.tombstoned",
                    "record_schema_id": "example.item.schema.v1",
                    "record_schema": {
                        "type": "object",
                        "additionalProperties": False,
                        "properties": {
                            "title": {
                                "type": "string",
                                "minLength": 1,
                                "maxLength": 100,
                            }
                        },
                        "required": ["title"],
                    },
                    "display": {"label_field": "/title", "summary_fields": []},
                    "semantic_fields": ["/title"],
                }
            ],
            "domain_record_presentations": [],
            "view_types": [
                {
                    "view_type_id": "example.manager.v1",
                    "title": "Manager",
                    "description": "Manage example items.",
                    "script_path": "view.js",
                    "record_access": [
                        {
                            "record_type_id": "example.item.v1",
                            "operations": list(operations),
                        }
                    ],
                }
            ],
        }
    )


def runtime_artifact_phase(manifest: PluginManifest) -> PluginRuntimeArtifactPhaseResult:
    return PluginRuntimeArtifactPhaseResult.completed(
        plugin_id=manifest.id,
        manifest_digest=manifest_contract_digest(manifest),
        artifact_paths=manifest.runtime_artifacts,
        runtime_artifact_revision="sha256:" + ("a" * 64),
    )


def valid_settings_action() -> dict[str, object]:
    return {
        "id": "revectorize",
        "label": "Revectorize memories",
        "description": "Rebuild memories using the configured embedding target.",
        "placement": "plugin.settings",
        "operation_contract_reference": {
            "steward_plugin_id": "ai.branespace.core.memory",
            "contract_id": "memory.revectorize.v1",
            "contract_digest": "sha256:" + ("a" * 64),
        },
    }


def valid_metadata_facet_schema() -> dict[str, object]:
    return {
        "name": "model.infer.provider_metadata",
        "schema_id": "model.infer.provider_metadata.v1",
        "subject_type": "provider",
        "schema": {
            "type": "object",
            "additionalProperties": False,
        },
    }


def connection_manifest_data(
    plugin_id: str = "ai.branespace.provider.openai",
    *,
    name: str = "OpenAI Provider",
    connection_types: list[dict[str, object]] | None = None,
) -> dict[str, object]:
    data: dict[str, object] = {
        "id": plugin_id,
        "name": name,
        "version": "0.1.0",
        "type": "provider",
        "entrypoints": {},
        "capabilities": {"provides": [], "requires": []},
        "brane_types": [],
        "relation_types": [],
        "event_types": [],
        "projections": [],
        "streams": [],
        "migrations": [],
        "settings_schema": {},
    }
    if connection_types is not None:
        data["connection_types"] = connection_types
    return data


def valid_connection_type(*, organization_setting: bool = True) -> dict[str, object]:
    return {
        "id": "ai.branespace.provider.openai.connection.account",
        "display_name": "OpenAI",
        "aliases": ["openai"],
        "settings_schema": {
            "type": "object",
            "additionalProperties": False,
            "properties": {"organization_id": {"type": "string"}} if organization_setting else {},
            "required": [],
        },
        "secret_requirements": {
            "api_key": {
                "kind": "api_key",
                "required": True,
                "display_name": "API key",
            }
        },
        "advertised_roles": ["model.infer"],
        "default_recommended": True,
    }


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
