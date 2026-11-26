from __future__ import annotations

import hashlib
import json
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, fields, is_dataclass
from enum import Enum
from types import MappingProxyType
from typing import Any

from branespace.kernel.domain.capabilities.contract_manifests import (
    capability_contract_package_manifest_value,
    capability_contract_reference_manifest_value,
    required_capability_contract_requirement_manifest_value,
)
from branespace.kernel.domain.domain_records.storage import RecordSchemaRequest
from branespace.kernel.domain.extensions.domain_record_authorities import (
    domain_record_authority_manifest_value,
)
from branespace.kernel.domain.extensions.domain_records import (
    domain_record_declaration_manifest_value,
    domain_record_presentation_manifest_value,
)
from branespace.kernel.domain.extensions.plugin_views import (
    view_type_declaration_manifest_value,
)
from branespace.kernel.domain.extensions.plugins import (
    PLUGIN_ACTIVATION_FAILED_EVENT_TYPE,
    PLUGIN_ACTIVATION_SUCCEEDED_EVENT_TYPE,
    PLUGIN_EVENT_SOURCE,
    PLUGIN_UNINSTALLED_EVENT_TYPE,
    PluginLifecycleRecord,
    PluginLifecycleState,
    PluginManifest,
    validate_lifecycle_identifier,
    validate_lifecycle_string,
)
from branespace.kernel.domain.extensions.relevance_declarations import (
    MAX_ACTIVATION_LIFECYCLE_REVISION,
    relevance_route_manifest_value,
    semantic_facet_manifest_value,
)
from branespace.kernel.domain.extensions.runtime_artifacts import (
    RuntimeArtifactValidationError,
    validate_runtime_artifact_digest,
    validate_runtime_artifact_paths,
)
from branespace.kernel.domain.substrate.events import Event
from branespace.kernel.domain.substrate.json_values import FrozenJsonArray, to_json_compatible
from branespace.kernel.ports.substrate.events import EventAppender
from branespace.kernel.ports.substrate.transactions import TransactionManager
from branespace.kernel.services.extensions.plugins.activation_preflight import (
    ActivationManifestCandidate,
    PluginActivationPreflightRecord,
    PluginActivationPreflightReport,
    build_activation_preflight_report,
)
from branespace.kernel.services.extensions.plugins.connection_type_catalog import (
    connection_type_contract_payload,
)
from branespace.kernel.services.extensions.plugins.declaration_catalog_capacity import (
    ActivationDeclarationCatalogManifest,
    declaration_catalog_capacity_exceeded,
)
from branespace.kernel.services.extensions.plugins.declaration_identity_history import (
    DeclarationIdentityHistoryError,
    activation_declaration_identity_drifted,
    activation_declaration_identity_payload,
)
from branespace.kernel.services.extensions.plugins.source_catalog import SourceManifestConflict

ACTIVATION_RECORD_SCHEMA_REQUIRED = "activation_record_schema_preparation_required"
ACTIVATION_RUNTIME_ARTIFACT_PHASE_REQUIRED = "activation_runtime_artifact_phase_required"
ACTIVATION_RUNTIME_ARTIFACT_PHASE_FAILED = "activation_runtime_artifact_phase_failed"
ACTIVATION_RUNTIME_ARTIFACT_DRIFT = "activation_runtime_artifact_drift"
ACTIVATION_DECLARATION_IDENTITY_DRIFT = "activation_declaration_identity_drift"
ACTIVATION_DECLARATION_CATALOG_CAPACITY_EXCEEDED = (
    "activation_declaration_catalog_capacity_exceeded"
)
ACTIVATION_MANIFEST_MISSING = "activation_manifest_missing"


@dataclass(frozen=True)
class PluginActivationStatus:
    plugin_id: str
    activated: bool
    version: str
    manifest_path: str
    manifest_digest: str
    event_id: str
    event_sequence: int
    runtime_artifact_revision: str | None = None
    failure_code: str | None = None
    failure_detail: str | None = None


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
    runtime_artifact_revision: str | None = None
    failure_code: str | None = None
    failure_detail: str | None = None


@dataclass(frozen=True)
class PluginRuntimeArtifactPhaseResult:
    plugin_id: str
    manifest_digest: str
    succeeded: bool
    artifact_paths: tuple[str, ...] = ()
    runtime_artifact_revision: str | None = None
    failure_detail: str | None = None

    def __post_init__(self) -> None:
        object.__setattr__(
            self,
            "plugin_id",
            validate_lifecycle_identifier("plugin_id", self.plugin_id),
        )
        object.__setattr__(
            self,
            "manifest_digest",
            validate_activation_runtime_artifact_digest("manifest_digest", self.manifest_digest),
        )
        if type(self.succeeded) is not bool:
            raise PluginActivationError("runtime artifact phase succeeded must be a boolean.")
        try:
            artifact_paths = validate_runtime_artifact_paths(self.artifact_paths)
        except RuntimeArtifactValidationError as exc:
            raise PluginActivationError(str(exc)) from exc
        object.__setattr__(self, "artifact_paths", artifact_paths)
        if not artifact_paths:
            raise PluginActivationError("runtime artifact phase requires artifact paths.")
        if self.succeeded:
            if self.runtime_artifact_revision is None:
                raise PluginActivationError(
                    "successful runtime artifact phase requires a revision."
                )
            object.__setattr__(
                self,
                "runtime_artifact_revision",
                validate_activation_runtime_artifact_digest(
                    "runtime_artifact_revision", self.runtime_artifact_revision
                ),
            )
            if self.failure_detail is not None:
                raise PluginActivationError(
                    "successful runtime artifact phase cannot contain a failure detail."
                )
        else:
            if self.runtime_artifact_revision is not None:
                raise PluginActivationError(
                    "failed runtime artifact phase cannot contain a revision."
                )
            if self.failure_detail is None:
                raise PluginActivationError(
                    "failed runtime artifact phase requires a failure detail."
                )
            object.__setattr__(
                self,
                "failure_detail",
                validate_lifecycle_string("failure_detail", self.failure_detail),
            )

    @classmethod
    def completed(
        cls,
        *,
        plugin_id: str,
        manifest_digest: str,
        runtime_artifact_revision: str,
        artifact_paths: tuple[str, ...],
    ) -> PluginRuntimeArtifactPhaseResult:
        return cls(
            plugin_id=plugin_id,
            manifest_digest=manifest_digest,
            succeeded=True,
            artifact_paths=artifact_paths,
            runtime_artifact_revision=runtime_artifact_revision,
        )

    @classmethod
    def failed(
        cls,
        *,
        plugin_id: str,
        manifest_digest: str,
        artifact_paths: tuple[str, ...],
        failure_detail: str,
    ) -> PluginRuntimeArtifactPhaseResult:
        return cls(
            plugin_id=plugin_id,
            manifest_digest=manifest_digest,
            succeeded=False,
            artifact_paths=artifact_paths,
            failure_detail=failure_detail,
        )


def _manifest_witness(value):
    kind = type(value)
    if value is None or kind in (str, int, bool, float) or isinstance(value, Enum):
        return kind, value
    if kind in (dict, MappingProxyType):
        return kind, tuple((key, _manifest_witness(item)) for key, item in value.items())
    if kind in (tuple, FrozenJsonArray):
        return kind, tuple(_manifest_witness(item) for item in value)
    if is_dataclass(value) and not isinstance(value, type):
        return kind, tuple(
            (item.name, _manifest_witness(getattr(value, item.name))) for item in fields(value)
        )
    raise TypeError("Manifest witness contains unsupported metadata.")


def _manifest_matches(witness, value):
    kind, expected = witness
    if type(value) is not kind:
        return False
    if value is None or kind in (str, int, bool, float) or isinstance(value, Enum):
        return value == expected
    if kind in (dict, MappingProxyType):
        return len(value) == len(expected) and all(
            key in value and _manifest_matches(item, value[key]) for key, item in expected
        )
    if kind in (tuple, FrozenJsonArray):
        actual = value if kind is tuple else object.__getattribute__(value, "_values")
        return (
            type(actual) is tuple
            and len(actual) == len(expected)
            and all(
                _manifest_matches(item, other) for item, other in zip(expected, actual, strict=True)
            )
        )
    return all(
        _manifest_matches(item, object.__getattribute__(value, name)) for name, item in expected
    )


def manifest_contract_digest(manifest: PluginManifest) -> str:
    # The cache belongs to this inert value, not a process-global authority map.
    # Witness comparison detects even frozen DTO/backing-array mutation; callers
    # cannot make an old digest describe different declarations.
    memo = getattr(manifest, "_contract_digest_memo", None)
    if type(memo) is tuple and len(memo) == 2 and _manifest_matches(memo[0], manifest):
        return memo[1]
    payload_json = json.dumps(
        manifest_contract_payload(manifest),
        allow_nan=False,
        separators=(",", ":"),
        sort_keys=True,
    )
    result = "sha256:" + hashlib.sha256(payload_json.encode("utf-8")).hexdigest()
    if type(manifest) is PluginManifest:
        object.__setattr__(manifest, "_contract_digest_memo", (_manifest_witness(manifest), result))
    return result


def manifest_contract_payload(manifest: PluginManifest) -> Mapping[str, Any]:
    provided_capabilities: list[dict[str, Any]] = []
    for capability in manifest.capabilities.provides:
        provided_payload: dict[str, Any] = {
            "name": capability.name,
            "risk_class": capability.risk_class.value,
        }
        if capability.contract_references:
            provided_payload["contract_references"] = [
                capability_contract_reference_manifest_value(reference)
                for reference in capability.contract_references
            ]
        provided_capabilities.append(provided_payload)

    capabilities_payload: dict[str, Any] = {
        "provides": provided_capabilities,
        "requires": list(manifest.capabilities.requires),
    }
    if manifest.capabilities.contracts:
        capabilities_payload["contracts"] = [
            capability_contract_package_manifest_value(package)
            for package in manifest.capabilities.contracts
        ]
    if manifest.capabilities.contract_requirements:
        capabilities_payload["contract_requirements"] = [
            required_capability_contract_requirement_manifest_value(requirement)
            for requirement in manifest.capabilities.contract_requirements
        ]

    payload: dict[str, Any] = {
        "id": manifest.id,
        "name": manifest.name,
        "version": manifest.version,
        "type": manifest.type,
        "entrypoints": dict(manifest.entrypoints),
        "capabilities": capabilities_payload,
        "brane_types": list(manifest.brane_types),
        "relation_types": list(manifest.relation_types),
        "event_types": list(manifest.event_types),
        "projections": list(manifest.projections),
        "streams": list(manifest.streams),
        "migrations": list(manifest.migrations),
        "settings_schema": to_json_compatible(manifest.settings_schema),
    }
    if manifest.settings_actions:
        payload["settings_actions"] = [
            {
                "id": action.id,
                "label": action.label,
                "description": action.description,
                "placement": action.placement,
                "operation_contract_reference": (
                    capability_contract_reference_manifest_value(
                        action.operation_contract_reference
                    )
                ),
            }
            for action in manifest.settings_actions
        ]
    if manifest.runtime_artifacts:
        payload["runtime_artifacts"] = list(manifest.runtime_artifacts)
    if manifest.skills:
        payload["skills"] = [skill.as_mapping() for skill in manifest.skills]
    provider_runtime_artifacts = _provider_runtime_artifact_values(manifest)
    if provider_runtime_artifacts:
        payload["provider_runtime_artifacts"] = provider_runtime_artifacts
    if manifest.metadata_facet_schemas:
        payload["metadata_facet_schemas"] = [
            {
                "name": schema.name,
                "schema_id": schema.schema_id,
                "subject_type": schema.subject_type,
                "schema": to_json_compatible(schema.schema),
            }
            for schema in manifest.metadata_facet_schemas
        ]
    if manifest.connection_types:
        payload["connection_types"] = [
            connection_type_contract_payload(connection_type)
            for connection_type in manifest.connection_types
        ]
    if manifest.connection_authorization_declarations:
        payload["connection_authorization_declarations"] = [
            to_json_compatible(item) for item in manifest.connection_authorization_declarations
        ]
    if manifest.domain_record_types:
        payload["domain_record_types"] = [
            domain_record_declaration_manifest_value(declaration)
            for declaration in manifest.domain_record_types
        ]
    if manifest.domain_record_authority is not None:
        payload["domain_record_authority"] = domain_record_authority_manifest_value(
            manifest.domain_record_authority
        )
    if manifest.semantic_facets:
        payload["semantic_facets"] = [
            semantic_facet_manifest_value(declaration) for declaration in manifest.semantic_facets
        ]
    if manifest.relevance_routes:
        payload["relevance_routes"] = [
            relevance_route_manifest_value(declaration) for declaration in manifest.relevance_routes
        ]
    if manifest.domain_record_presentations:
        payload["domain_record_presentations"] = [
            domain_record_presentation_manifest_value(declaration)
            for declaration in manifest.domain_record_presentations
        ]
    if manifest.view_types:
        payload["view_types"] = [
            view_type_declaration_manifest_value(declaration) for declaration in manifest.view_types
        ]
    return payload


def activation_statuses_from_events(
    events: Iterable[Event],
) -> dict[str, PluginActivationStatus]:
    statuses: dict[str, PluginActivationStatus] = {}
    for event in sorted(events, key=lambda item: item.sequence):
        if (
            event.event_type == PLUGIN_UNINSTALLED_EVENT_TYPE
            and event.source == PLUGIN_EVENT_SOURCE
        ):
            statuses.pop(
                validate_lifecycle_identifier("plugin_id", event.payload.get("plugin_id")), None
            )
            continue
        if event.event_type not in {
            PLUGIN_ACTIVATION_SUCCEEDED_EVENT_TYPE,
            PLUGIN_ACTIVATION_FAILED_EVENT_TYPE,
        }:
            continue
        plugin_id = validate_lifecycle_identifier("plugin_id", event.payload["plugin_id"])
        statuses[plugin_id] = PluginActivationStatus(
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
            runtime_artifact_revision=(
                validate_activation_runtime_artifact_digest(
                    "runtime_artifact_revision",
                    event.payload["runtime_artifact_revision"],
                )
                if event.payload.get("runtime_artifact_revision") is not None
                else None
            ),
            failure_code=event.payload.get("failure_code"),
            failure_detail=event.payload.get("failure_detail"),
        )
    return statuses


def plugin_is_currently_activated(
    *,
    lifecycle_record: PluginLifecycleRecord,
    manifest_path: str,
    manifest: PluginManifest,
    statuses: Mapping[str, PluginActivationStatus],
) -> bool:
    if lifecycle_record.state is not PluginLifecycleState.ENABLED or manifest.migrations:
        return False
    status = statuses.get(lifecycle_record.plugin_id)
    if status is None or not status.activated:
        return False
    return (
        status.version == lifecycle_record.version
        and status.manifest_path == manifest_path
        and status.manifest_digest == manifest_contract_digest(manifest)
        and bool(status.runtime_artifact_revision) == bool(manifest.runtime_artifacts)
    )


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
        read_lifecycle_records: Callable[[], Iterable[PluginLifecycleRecord]],
        activation_candidates: Iterable[ActivationManifestCandidate],
        source_conflicts: Iterable[SourceManifestConflict],
        read_existing_activation_events: Callable[[], Iterable[Event]],
        actor_id: str | None,
        runtime_artifact_phase_result: PluginRuntimeArtifactPhaseResult | None = None,
        record_schema_validator: Callable[[RecordSchemaRequest], bool] | None = None,
        runtime_artifact_phase_validator: (
            Callable[[PluginRuntimeArtifactPhaseResult], bool] | None
        ) = None,
    ) -> PluginActivationResult:
        normalized_plugin_id = validate_lifecycle_identifier("plugin_id", plugin_id)
        activation_candidates = tuple(activation_candidates)
        source_conflicts = tuple(source_conflicts)

        with self._transactions.transaction():
            lifecycle_records = tuple(read_lifecycle_records())
            lifecycle_record = lifecycle_record_for(normalized_plugin_id, lifecycle_records)
            if lifecycle_record.state is not PluginLifecycleState.ENABLED:
                raise PluginActivationError(
                    f"plugin must be enabled before activation: {normalized_plugin_id}."
                )

            preflight_report = build_activation_preflight_report(
                lifecycle_records=lifecycle_records,
                activation_candidates=activation_candidates,
                source_conflicts=source_conflicts,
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
                    failure_code=ACTIVATION_MANIFEST_MISSING,
                    failure_detail=f"activation manifest missing for {normalized_plugin_id}.",
                    actor_id=actor_id,
                )

            if candidate_manifest_path is None:
                raise PluginActivationError(
                    f"plugin has no activation manifest candidate: {normalized_plugin_id}."
                )

            runtime_artifact_revision = None
            if manifest.runtime_artifacts:
                artifact_failure = runtime_artifact_phase_failure(
                    plugin_id=normalized_plugin_id,
                    manifest_digest=manifest_digest,
                    artifact_paths=manifest.runtime_artifacts,
                    runtime_artifact_phase_result=runtime_artifact_phase_result,
                )
                if artifact_failure is not None:
                    failure_code, failure_detail = artifact_failure
                    return self._record_failure(
                        lifecycle_record=lifecycle_record,
                        manifest_path=candidate_manifest_path,
                        manifest_digest=manifest_digest,
                        failure_code=failure_code,
                        failure_detail=failure_detail,
                        actor_id=actor_id,
                    )
                assert runtime_artifact_phase_result is not None
                runtime_artifact_revision = runtime_artifact_phase_result.runtime_artifact_revision

            existing_activation_events = tuple(read_existing_activation_events())
            statuses = activation_statuses_from_events(existing_activation_events)
            if activation_declaration_catalog_capacity_exceeded(
                lifecycle_records=lifecycle_records,
                activation_candidates=activation_candidates,
                activation_statuses=statuses,
                candidate_plugin_id=normalized_plugin_id,
                candidate_manifest=manifest,
                candidate_runtime_artifact_revision=runtime_artifact_revision,
            ):
                return self._record_failure(
                    lifecycle_record=lifecycle_record,
                    manifest_path=candidate_manifest_path,
                    manifest_digest=manifest_digest,
                    failure_code=ACTIVATION_DECLARATION_CATALOG_CAPACITY_EXCEEDED,
                    failure_detail=(
                        "Activation would exceed a bounded installed declaration catalog."
                    ),
                    actor_id=actor_id,
                )
            try:
                declaration_identity_drifted = activation_declaration_identity_drifted(
                    events=tuple(
                        event
                        for event in existing_activation_events
                        if event.event_type == PLUGIN_ACTIVATION_SUCCEEDED_EVENT_TYPE
                    ),
                    manifest=manifest,
                )
            except DeclarationIdentityHistoryError:
                declaration_identity_drifted = True
            if declaration_identity_drifted:
                return self._record_failure(
                    lifecycle_record=lifecycle_record,
                    manifest_path=candidate_manifest_path,
                    manifest_digest=manifest_digest,
                    failure_code=ACTIVATION_DECLARATION_IDENTITY_DRIFT,
                    failure_detail=(
                        "A versioned plugin declaration identity changed or became ambiguous."
                    ),
                    actor_id=actor_id,
                )
            if runtime_artifact_revision_changed_for_release(
                events=existing_activation_events,
                lifecycle_record=lifecycle_record,
                manifest_path=candidate_manifest_path,
                runtime_artifact_revision=runtime_artifact_revision,
            ):
                return self._record_failure(
                    lifecycle_record=lifecycle_record,
                    manifest_path=candidate_manifest_path,
                    manifest_digest=manifest_digest,
                    failure_code=ACTIVATION_RUNTIME_ARTIFACT_DRIFT,
                    failure_detail=(
                        "runtime artifact identity changed without a new plugin release identity."
                    ),
                    actor_id=actor_id,
                )
            artifact_revalidation_failure = runtime_artifact_phase_revalidation_failure(
                manifest=manifest,
                runtime_artifact_phase_result=runtime_artifact_phase_result,
                runtime_artifact_phase_validator=runtime_artifact_phase_validator,
            )
            if artifact_revalidation_failure is not None:
                failure_code, failure_detail = artifact_revalidation_failure
                return self._record_failure(
                    lifecycle_record=lifecycle_record,
                    manifest_path=candidate_manifest_path,
                    manifest_digest=manifest_digest,
                    failure_code=failure_code,
                    failure_detail=failure_detail,
                    actor_id=actor_id,
                )
            if manifest.domain_record_types:
                request = RecordSchemaRequest(
                    manifest.id,
                    manifest.version,
                    manifest_digest,
                    runtime_artifact_revision,
                    manifest.domain_record_types,
                )
                if record_schema_validator is None or not record_schema_validator(request):
                    return self._record_failure(
                        lifecycle_record=lifecycle_record,
                        manifest_path=candidate_manifest_path,
                        manifest_digest=manifest_digest,
                        failure_code=ACTIVATION_RECORD_SCHEMA_REQUIRED,
                        failure_detail="Native record schema preparation is required before activation.",
                        actor_id=actor_id,
                        runtime_artifact_revision=runtime_artifact_revision,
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
                    runtime_artifact_revision=runtime_artifact_revision,
                )

            success_payload = {
                "plugin_id": lifecycle_record.plugin_id,
                "name": lifecycle_record.name,
                "version": lifecycle_record.version,
                "manifest_path": candidate_manifest_path,
                "manifest_digest": manifest_digest,
            }
            if runtime_artifact_revision is not None:
                success_payload["runtime_artifact_revision"] = runtime_artifact_revision
            success_payload["provider_runtime_artifacts"] = _provider_runtime_artifact_values(
                manifest
            )
            success_payload.update(activation_declaration_identity_payload(manifest))
            event = self._events.append(
                event_type=PLUGIN_ACTIVATION_SUCCEEDED_EVENT_TYPE,
                actor_id=actor_id,
                source=PLUGIN_EVENT_SOURCE,
                payload=success_payload,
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
            runtime_artifact_revision=runtime_artifact_revision,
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
        runtime_artifact_revision: str | None = None,
    ) -> PluginActivationResult:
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
                "failure_code": validate_lifecycle_string("failure_code", failure_code),
                "failure_detail": validate_lifecycle_string("failure_detail", failure_detail),
                **(
                    {"runtime_artifact_revision": runtime_artifact_revision}
                    if runtime_artifact_revision is not None
                    else {}
                ),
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
            runtime_artifact_revision=runtime_artifact_revision,
        )


def activation_declaration_catalog_capacity_exceeded(
    *,
    lifecycle_records: Iterable[PluginLifecycleRecord],
    activation_candidates: Iterable[ActivationManifestCandidate],
    activation_statuses: Mapping[str, PluginActivationStatus],
    candidate_plugin_id: str,
    candidate_manifest: PluginManifest,
    candidate_runtime_artifact_revision: str | None = None,
) -> bool:
    candidates_by_plugin_id = {
        candidate.plugin_id: candidate
        for candidate in activation_candidates
        if candidate.manifest is not None and candidate.manifest_path is not None
    }
    active_manifests: list[tuple[str, PluginManifest, str, str | None, int]] = []
    candidate_lifecycle_record: PluginLifecycleRecord | None = None
    for lifecycle_record in lifecycle_records:
        if lifecycle_record.plugin_id == candidate_plugin_id:
            candidate_lifecycle_record = lifecycle_record
            continue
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
        status = activation_statuses.get(lifecycle_record.plugin_id)
        if status is None:
            continue
        active_manifests.append(
            (
                lifecycle_record.plugin_id,
                candidate.manifest,
                manifest_contract_digest(candidate.manifest),
                status.runtime_artifact_revision,
                status.event_sequence,
            )
        )

    candidate_lifecycle_revision = MAX_ACTIVATION_LIFECYCLE_REVISION
    candidate = candidates_by_plugin_id.get(candidate_plugin_id)
    candidate_status = activation_statuses.get(candidate_plugin_id)
    if (
        candidate_lifecycle_record is not None
        and candidate is not None
        and candidate.manifest is candidate_manifest
        and candidate_status is not None
        and candidate_status.runtime_artifact_revision == candidate_runtime_artifact_revision
        and plugin_is_currently_activated(
            lifecycle_record=candidate_lifecycle_record,
            manifest_path=candidate.manifest_path,
            manifest=candidate_manifest,
            statuses=activation_statuses,
        )
    ):
        candidate_lifecycle_revision = candidate_status.event_sequence
    active_manifests.append(
        (
            candidate_plugin_id,
            candidate_manifest,
            manifest_contract_digest(candidate_manifest),
            candidate_runtime_artifact_revision,
            candidate_lifecycle_revision,
        )
    )

    return declaration_catalog_capacity_exceeded(
        ActivationDeclarationCatalogManifest(
            plugin_id=plugin_id,
            manifest=manifest,
            manifest_digest=manifest_digest,
            runtime_artifact_revision=runtime_artifact_revision,
            activation_lifecycle_revision=activation_lifecycle_revision,
        )
        for (
            plugin_id,
            manifest,
            manifest_digest,
            runtime_artifact_revision,
            activation_lifecycle_revision,
        ) in active_manifests
    )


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
) -> PluginActivationPreflightRecord:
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


def validate_activation_runtime_artifact_digest(field_name: str, value: Any) -> str:
    try:
        return validate_runtime_artifact_digest(value, field_name=field_name)
    except RuntimeArtifactValidationError as exc:
        raise PluginActivationError(str(exc)) from exc


def runtime_artifact_revision_changed_for_release(
    *,
    events: Iterable[Event],
    lifecycle_record: PluginLifecycleRecord,
    manifest_path: str,
    runtime_artifact_revision: str | None,
) -> bool:
    for event in events:
        if event.event_type != PLUGIN_ACTIVATION_SUCCEEDED_EVENT_TYPE:
            continue
        event_plugin_id = validate_lifecycle_identifier("plugin_id", event.payload["plugin_id"])
        raw_event_name = event.payload.get("name")
        event_name = (
            validate_lifecycle_string("name", raw_event_name)
            if raw_event_name is not None
            else lifecycle_record.name
        )
        event_version = validate_lifecycle_string("version", event.payload["version"])
        event_manifest_path = validate_lifecycle_string(
            "manifest_path", event.payload["manifest_path"]
        )
        if (
            event_plugin_id != lifecycle_record.plugin_id
            or event_name != lifecycle_record.name
            or event_version != lifecycle_record.version
            or event_manifest_path != manifest_path
        ):
            continue
        prior_revision = (
            validate_activation_runtime_artifact_digest(
                "runtime_artifact_revision",
                event.payload["runtime_artifact_revision"],
            )
            if event.payload.get("runtime_artifact_revision") is not None
            else None
        )
        if prior_revision != runtime_artifact_revision:
            return True
    return False


def _provider_runtime_artifact_values(
    manifest: PluginManifest,
) -> list[dict[str, str | list[str]]]:
    return [
        {
            "provider_id": declaration.provider_id,
            "capability_name": declaration.capability_name,
            "artifact_paths": list(declaration.artifact_paths),
        }
        for declaration in manifest.provider_runtime_artifacts
    ]


def runtime_artifact_phase_failure(
    *,
    plugin_id: str,
    manifest_digest: str | None,
    artifact_paths: tuple[str, ...],
    runtime_artifact_phase_result: PluginRuntimeArtifactPhaseResult | None,
) -> tuple[str, str] | None:
    if (
        runtime_artifact_phase_result is None
        or manifest_digest is None
        or runtime_artifact_phase_result.plugin_id != plugin_id
        or runtime_artifact_phase_result.manifest_digest != manifest_digest
        or runtime_artifact_phase_result.artifact_paths != artifact_paths
    ):
        return (
            ACTIVATION_RUNTIME_ARTIFACT_PHASE_REQUIRED,
            f"plugin {plugin_id} declares runtime artifacts; staging phase is not current.",
        )
    if not runtime_artifact_phase_result.succeeded:
        return (
            ACTIVATION_RUNTIME_ARTIFACT_PHASE_FAILED,
            runtime_artifact_phase_result.failure_detail
            or f"runtime artifact staging failed: {plugin_id}.",
        )
    if runtime_artifact_phase_result.runtime_artifact_revision is None:
        return (
            ACTIVATION_RUNTIME_ARTIFACT_PHASE_FAILED,
            f"runtime artifact staging produced no revision: {plugin_id}.",
        )
    return None


def runtime_artifact_phase_revalidation_failure(
    *,
    manifest: PluginManifest,
    runtime_artifact_phase_result: PluginRuntimeArtifactPhaseResult | None,
    runtime_artifact_phase_validator: (Callable[[PluginRuntimeArtifactPhaseResult], bool] | None),
) -> tuple[str, str] | None:
    if not manifest.runtime_artifacts:
        return None
    if runtime_artifact_phase_result is None or runtime_artifact_phase_validator is None:
        return (
            ACTIVATION_RUNTIME_ARTIFACT_PHASE_REQUIRED,
            "runtime artifact staging requires final host verification.",
        )
    try:
        valid = runtime_artifact_phase_validator(runtime_artifact_phase_result)
    except Exception:
        valid = False
    if type(valid) is not bool or not valid:
        return (
            ACTIVATION_RUNTIME_ARTIFACT_PHASE_FAILED,
            "runtime artifact stage failed final host verification.",
        )
    return None
