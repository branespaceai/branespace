from __future__ import annotations

import hashlib
import json
from collections.abc import Callable, Mapping
from collections.abc import Mapping as MappingABC
from contextlib import closing
from dataclasses import dataclass, replace
from pathlib import Path
from threading import RLock, get_ident
from typing import Any

from branespace.app.runtime.plugin_sources import discover_source_plugins
from branespace.app.services.agent_runs.model_child import (
    append_model_started_event,
    append_model_terminal_event,
    append_strict_event,
    validate_model_result,
)
from branespace.app.services.capability_invocation_traces.commands import (
    trace_payload_from_result,
)
from branespace.app.services.capability_invocations.queries import (
    _invoke_untyped_prepared_capability_provider,
)
from branespace.app.services.model_inference.commands import (
    prepare_model_inference_provider_invocation,
)
from branespace.app.services.model_inference.invocation_events import (
    model_invocation_context_from_prepared,
    terminal_metadata_from_result,
)
from branespace.app.services.plugin_runtime.commands import PluginRuntimeLoadingResult
from branespace.app.services.plugin_runtime.dtos import (
    ActivatedPluginManifestDigest,
    ModelInferenceProviderAuthorityDescriptor,
    ProviderContractSidecarResult,
    ProviderHandlerReference,
)
from branespace.bootstrap.home.paths import ensure_home
from branespace.data_layer.sqlite.branes.store import SQLiteBraneStore
from branespace.data_layer.sqlite.database.manager import (
    connect_database,
    database_path,
    initialize_database,
)
from branespace.data_layer.sqlite.events.store import SQLiteEventStore
from branespace.data_layer.sqlite.permissions.scoped_store import (
    SQLiteScopedPermissionGrantStore,
    read_scoped_permission_grant_snapshot,
)
from branespace.data_layer.sqlite.relations.store import SQLiteRelationStore
from branespace.data_layer.sqlite.runtime.store import SQLiteRuntimeStore
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.kernel.domain.branes import RelationParticipant, RelationTargetType
from branespace.kernel.domain.capability_contracts import (
    CapabilityContractPackage,
    CapabilityContractReferenceDirection,
    CapabilityContractSchema,
    CapabilityContractSchemaRole,
    CapabilityContractSemanticProfile,
    capability_contract_digest,
    capability_contract_schema_digest,
    capability_semantic_profile_digest,
)
from branespace.kernel.domain.capability_invocation_traces import (
    CAPABILITY_INVOCATION_TRACE_EVENT_SOURCE,
    CAPABILITY_INVOCATION_TRACED_EVENT_TYPE,
)
from branespace.kernel.domain.commands import LOCAL_CLI_COMMAND_ORIGIN
from branespace.kernel.domain.events import Event
from branespace.kernel.domain.json_values import freeze_json_like, to_json_compatible
from branespace.kernel.domain.model_inference import (
    MODEL_INFER_CAPABILITY_NAME,
    ModelInferenceResponse,
)
from branespace.kernel.domain.model_inference_authority import (
    DATA_EGRESS_CLASS_NONE,
    MODEL_INFER_AUTHORITY_SCOPE_SCHEMA_ID,
    PROVIDER_CLASS_DETERMINISTIC_TEST,
    ModelInferenceAuthorityScope,
)
from branespace.kernel.domain.model_invocations import (
    MODEL_INVOCATION_COMPLETED_EVENT_TYPE,
    MODEL_INVOCATION_EVENT_SOURCE,
    MODEL_INVOCATION_FAILED_EVENT_TYPE,
    MODEL_INVOCATION_RESPONSE_INVALID_EVENT_TYPE,
    MODEL_INVOCATION_STARTED_EVENT_TYPE,
)
from branespace.kernel.domain.permissions import RiskClass
from branespace.kernel.domain.runtime import JobState, Move, MoveState, RunState
from branespace.kernel.domain.scoped_permissions import (
    ScopedPermissionGrant,
    ScopedPermissionGrantRecord,
    ScopedPermissionGrantStatus,
    scoped_authority_scope_digest,
)
from branespace.kernel.ports.transactions import (
    TransactionOutcomeUnknownError,
    TransactionScope,
    TransactionScopeError,
)
from branespace.kernel.services.branes.service import BraneRegistryService
from branespace.kernel.services.capabilities.registry import (
    ActiveCapabilityProviderDescriptor,
    ActiveCapabilityRegistry,
    ActivePluginDescriptor,
)
from branespace.kernel.services.permissions.scoped_grants import ScopedPermissionGrantService
from branespace.kernel.services.plugins.activation import manifest_contract_digest
from branespace.kernel.services.plugins.capability_contract_catalog import (
    DeclaredCapabilityContractCatalog,
    DeclaredCapabilityContractPackage,
    DeclaredCapabilityContractReference,
)
from branespace.kernel.services.runtime.service import RuntimeService

DYNAMIC_AGENT_CALLBACK_UNAVAILABLE_REASON = "dynamic agent callback unavailable."
TEST_DYNAMIC_AGENT_SOURCE = "tests.dynamic_agent_callback"
TEST_DYNAMIC_AGENT_OPERATION_SCOPE_SCHEMA_ID = "tests.dynamic_agent_callback.authority_scope.v1"
TEST_DYNAMIC_AGENT_CALLER_PLUGIN_ID = "tests.dynamic_agent_callback.caller"
TEST_DYNAMIC_AGENT_PLUGIN_ID = "tests.dynamic_agent_callback.agent"
TEST_MODEL_PROVIDER_PLUGIN_ID = "tests.dynamic_agent_callback.model_provider_a"
TEST_MODEL_PROVIDER_ID = "tests.dynamic_agent_callback.model_provider_a.default"
TEST_SECOND_MODEL_PROVIDER_PLUGIN_ID = "tests.dynamic_agent_callback.model_provider_b"
TEST_SECOND_MODEL_PROVIDER_ID = "tests.dynamic_agent_callback.model_provider_b.default"
TEST_MODEL_ID = "tests.dynamic_agent_callback.model"
MODEL_CONTRACT_STEWARD_PLUGIN_ID = "ai.branespace.core.models"
MODEL_CONTRACT_ID = "model.infer.v1"
TEST_MODEL_RUNTIME_REVISION = "sha256:" + ("a" * 64)
TEST_SECOND_MODEL_RUNTIME_REVISION = "sha256:" + ("b" * 64)
PREPARATION_DENIED_REASON = "dynamic agent operation preparation denied."

PROOF_JOB_TYPE = "tests.dynamic_agent_callback.job"
PROOF_MOVE_TYPE = "tests.dynamic_agent_callback.move"
PROOF_EVENT_SOURCE = "tests.dynamic_agent_callback"
PROOF_INTENT_EVENT_TYPE = "tests.dynamic_agent_callback.model_intent"
PROOF_COMPLETION_EVENT_TYPE = "tests.dynamic_agent_callback.completed"
PROOF_FAILURE_EVENT_TYPE = "tests.dynamic_agent_callback.failed"
PROOF_RELATION_TYPE = "tests.dynamic_agent_callback.move_model_chain"

PROOF_COMPLETED_REASON = "dynamic callback proof completed."
PROOF_FAILED_REASON = "dynamic callback proof failed."
PROOF_OUTCOME_UNKNOWN_REASON = "dynamic callback proof outcome unknown."
PROOF_UNAVAILABLE_REASON = "dynamic callback proof unavailable."
PROOF_ADMISSION_DENIED_REASON = "dynamic callback proof admission denied."

_MODEL_TERMINAL_STATES = frozenset({"succeeded", "provider_failed", "response_invalid"})


class DynamicAgentOperationPreparationDenied(RuntimeError):
    """Raised when the private test operation cannot prove exact admission."""


@dataclass(frozen=True, slots=True)
class DynamicAgentOperationSelection:
    caller_plugin_id: str
    agent_plugin_id: str
    model_provider_id: str
    model_provider_plugin_id: str
    model_id: str
    steward_plugin_id: str
    contract_id: str
    contract_digest: str
    steward_manifest_digest: str
    agent_manifest_digest: str
    model_provider_manifest_digest: str
    model_provider_runtime_artifact_revision: str
    provider_class: str
    data_egress_class: str
    connection_type_id: str | None


@dataclass(frozen=True, slots=True)
class DynamicAgentAuthorityRequirements:
    caller_operation_grant: ScopedPermissionGrant
    caller_operation_scope: MappingABC[str, Any]
    agent_model_grant: ScopedPermissionGrant
    agent_model_scope: MappingABC[str, Any]

    def __post_init__(self) -> None:
        object.__setattr__(
            self,
            "caller_operation_scope",
            freeze_json_like(to_json_compatible(self.caller_operation_scope)),
        )
        object.__setattr__(
            self,
            "agent_model_scope",
            freeze_json_like(to_json_compatible(self.agent_model_scope)),
        )

    @property
    def grants(self) -> tuple[ScopedPermissionGrant, ScopedPermissionGrant]:
        return self.caller_operation_grant, self.agent_model_grant


@dataclass(frozen=True, slots=True)
class DynamicAgentAuthoritySnapshot:
    caller_operation: ScopedPermissionGrantRecord
    agent_model: ScopedPermissionGrantRecord

    @property
    def records(self) -> tuple[ScopedPermissionGrantRecord, ScopedPermissionGrantRecord]:
        return self.caller_operation, self.agent_model


@dataclass(frozen=True, slots=True)
class _DynamicAgentOperationEvidence:
    selection: DynamicAgentOperationSelection
    binding_digest: str
    contract_package: DeclaredCapabilityContractPackage
    agent_contract_reference: DeclaredCapabilityContractReference
    provider_contract_reference: DeclaredCapabilityContractReference
    provider_descriptor: ActiveCapabilityProviderDescriptor
    provider_handler: ProviderHandlerReference
    provider_authority: ModelInferenceProviderAuthorityDescriptor
    provider_sidecar: ProviderContractSidecarResult
    agent_activation: ActivatedPluginManifestDigest
    provider_activation: ActivatedPluginManifestDigest
    model_authority_scope: ModelInferenceAuthorityScope


@dataclass(frozen=True, slots=True)
class PreparedDynamicAgentOperation:
    selection: DynamicAgentOperationSelection
    binding_digest: str
    contract_package: DeclaredCapabilityContractPackage
    agent_contract_reference: DeclaredCapabilityContractReference
    provider_contract_reference: DeclaredCapabilityContractReference
    provider_descriptor: ActiveCapabilityProviderDescriptor
    provider_handler: ProviderHandlerReference
    provider_authority: ModelInferenceProviderAuthorityDescriptor
    provider_sidecar: ProviderContractSidecarResult
    agent_activation: ActivatedPluginManifestDigest
    provider_activation: ActivatedPluginManifestDigest
    model_authority_scope: ModelInferenceAuthorityScope
    authority_requirements: DynamicAgentAuthorityRequirements
    authority_snapshot: DynamicAgentAuthoritySnapshot
    runtime_snapshot: PluginRuntimeLoadingResult


@dataclass(frozen=True, slots=True)
class DynamicAgentPreparationFixture:
    app_home: Path
    source_root: Path
    runtime_snapshot: PluginRuntimeLoadingResult
    caller_plugin_id: str
    agent_plugin_id: str
    model_provider_id: str
    model_provider_plugin_id: str
    model_id: str
    model_provider_manifest_path: Path


def dynamic_agent_operation_binding_digest(selection: DynamicAgentOperationSelection) -> str:
    if not isinstance(selection, DynamicAgentOperationSelection):
        raise TypeError("selection must be a DynamicAgentOperationSelection.")
    payload = {
        field_name: getattr(selection, field_name) for field_name in selection.__dataclass_fields__
    }
    encoded = json.dumps(payload, allow_nan=False, separators=(",", ":"), sort_keys=True)
    return "sha256:" + hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def prepare_fixture_operation(
    fixture: DynamicAgentPreparationFixture,
    *,
    runtime_snapshot: PluginRuntimeLoadingResult | None = None,
) -> PreparedDynamicAgentOperation:
    return prepare_dynamic_agent_operation(
        app_home=fixture.app_home,
        source_root=fixture.source_root,
        runtime_snapshot=runtime_snapshot or fixture.runtime_snapshot,
        caller_plugin_id=fixture.caller_plugin_id,
        agent_plugin_id=fixture.agent_plugin_id,
        model_provider_id=fixture.model_provider_id,
        model_provider_plugin_id=fixture.model_provider_plugin_id,
        model_id=fixture.model_id,
    )


def prepare_dynamic_agent_operation(
    *,
    app_home: Path,
    source_root: Path,
    runtime_snapshot: PluginRuntimeLoadingResult,
    caller_plugin_id: str,
    agent_plugin_id: str,
    model_provider_id: str,
    model_provider_plugin_id: str,
    model_id: str,
) -> PreparedDynamicAgentOperation:
    try:
        evidence = _derive_dynamic_agent_operation_evidence(
            source_root=source_root,
            runtime_snapshot=runtime_snapshot,
            caller_plugin_id=caller_plugin_id,
            agent_plugin_id=agent_plugin_id,
            model_provider_id=model_provider_id,
            model_provider_plugin_id=model_provider_plugin_id,
            model_id=model_id,
        )
        requirements = _authority_requirements(evidence)
        authority_snapshot = _read_exact_authority_snapshot(
            app_home=app_home,
            requirements=requirements,
        )
    except DynamicAgentOperationPreparationDenied:
        raise
    except (OSError, RuntimeError, TypeError, ValueError) as exc:
        raise DynamicAgentOperationPreparationDenied(PREPARATION_DENIED_REASON) from exc
    return PreparedDynamicAgentOperation(
        **{
            field_name: getattr(evidence, field_name)
            for field_name in evidence.__dataclass_fields__
        },
        authority_requirements=requirements,
        authority_snapshot=authority_snapshot,
        runtime_snapshot=replace(
            runtime_snapshot,
            source_error_count=0,
            source_conflict_count=0,
            lifecycle_error=None,
            activation_error=None,
        ),
    )


def grant_dynamic_agent_operation_authorities(
    fixture: DynamicAgentPreparationFixture,
) -> DynamicAgentAuthorityRequirements:
    try:
        evidence = _derive_dynamic_agent_operation_evidence(
            source_root=fixture.source_root,
            runtime_snapshot=fixture.runtime_snapshot,
            caller_plugin_id=fixture.caller_plugin_id,
            agent_plugin_id=fixture.agent_plugin_id,
            model_provider_id=fixture.model_provider_id,
            model_provider_plugin_id=fixture.model_provider_plugin_id,
            model_id=fixture.model_id,
        )
        requirements = _authority_requirements(evidence)
        with closing(connect_database(database_path(fixture.app_home))) as connection:
            service = ScopedPermissionGrantService(
                grants=SQLiteScopedPermissionGrantStore(connection),
                events=SQLiteEventStore(connection),
                transactions=SQLiteUnitOfWork(connection),
            )
            service.grant(
                caller_plugin_id=requirements.caller_operation_grant.caller_plugin_id,
                capability_name=requirements.caller_operation_grant.capability_name,
                risk_class=requirements.caller_operation_grant.risk_class,
                authority_scope_schema_id=(
                    requirements.caller_operation_grant.authority_scope_schema_id
                ),
                authority_scope=requirements.caller_operation_scope,
                authority_scope_digest=(requirements.caller_operation_grant.authority_scope_digest),
                actor_id="test-host",
            )
            service.grant(
                caller_plugin_id=requirements.agent_model_grant.caller_plugin_id,
                capability_name=requirements.agent_model_grant.capability_name,
                risk_class=requirements.agent_model_grant.risk_class,
                authority_scope_schema_id=requirements.agent_model_grant.authority_scope_schema_id,
                authority_scope=requirements.agent_model_scope,
                authority_scope_digest=requirements.agent_model_grant.authority_scope_digest,
                actor_id="test-host",
            )
        return requirements
    except DynamicAgentOperationPreparationDenied:
        raise
    except (OSError, RuntimeError, TypeError, ValueError) as exc:
        raise DynamicAgentOperationPreparationDenied(PREPARATION_DENIED_REASON) from exc


def revoke_dynamic_agent_operation_authority(
    *,
    app_home: Path,
    grant: ScopedPermissionGrant,
) -> None:
    with closing(connect_database(database_path(app_home))) as connection:
        ScopedPermissionGrantService(
            grants=SQLiteScopedPermissionGrantStore(connection),
            events=SQLiteEventStore(connection),
            transactions=SQLiteUnitOfWork(connection),
        ).revoke(
            caller_plugin_id=grant.caller_plugin_id,
            capability_name=grant.capability_name,
            risk_class=grant.risk_class,
            authority_scope_schema_id=grant.authority_scope_schema_id,
            authority_scope_digest=grant.authority_scope_digest,
            actor_id="test-host",
        )


def revalidate_dynamic_agent_operation_authorities(
    *,
    app_home: Path,
    prepared: PreparedDynamicAgentOperation,
) -> DynamicAgentAuthoritySnapshot:
    try:
        return _read_exact_authority_snapshot(
            app_home=app_home,
            requirements=prepared.authority_requirements,
        )
    except DynamicAgentOperationPreparationDenied:
        raise
    except (OSError, RuntimeError, TypeError, ValueError) as exc:
        raise DynamicAgentOperationPreparationDenied(PREPARATION_DENIED_REASON) from exc


def revalidate_dynamic_agent_operation(
    *,
    app_home: Path,
    prepared: PreparedDynamicAgentOperation,
) -> DynamicAgentAuthoritySnapshot:
    """Revalidate only the sealed operation value and its two exact grants."""

    try:
        if not isinstance(prepared, PreparedDynamicAgentOperation):
            raise DynamicAgentOperationPreparationDenied(PREPARATION_DENIED_REASON)
        if dynamic_agent_operation_binding_digest(prepared.selection) != prepared.binding_digest:
            raise DynamicAgentOperationPreparationDenied(PREPARATION_DENIED_REASON)
        selection = prepared.selection
        if (
            not _contract_package_integrity_matches(prepared.contract_package)
            or prepared.contract_package.declared_steward_plugin_id != selection.steward_plugin_id
            or prepared.contract_package.contract_id != selection.contract_id
            or prepared.contract_package.capability_name != MODEL_INFER_CAPABILITY_NAME
            or prepared.contract_package.contract_digest != selection.contract_digest
            or not _contract_reference_matches(
                prepared.agent_contract_reference,
                direction=CapabilityContractReferenceDirection.REQUIRES,
                declaring_plugin_id=selection.agent_plugin_id,
                selection=selection,
            )
            or not _contract_reference_matches(
                prepared.provider_contract_reference,
                direction=CapabilityContractReferenceDirection.PROVIDES,
                declaring_plugin_id=selection.model_provider_plugin_id,
                selection=selection,
            )
        ):
            raise DynamicAgentOperationPreparationDenied(PREPARATION_DENIED_REASON)
        if (
            prepared.provider_descriptor.provider_id != selection.model_provider_id
            or prepared.provider_descriptor.provider_plugin_id != selection.model_provider_plugin_id
            or prepared.provider_handler.provider_id != selection.model_provider_id
            or prepared.provider_handler.provider_plugin_id != selection.model_provider_plugin_id
            or prepared.provider_handler.capability_name != MODEL_INFER_CAPABILITY_NAME
            or prepared.provider_authority.provider_id != selection.model_provider_id
            or prepared.provider_authority.provider_plugin_id != selection.model_provider_plugin_id
            or prepared.provider_authority.provider_class != selection.provider_class
            or prepared.provider_authority.data_egress_class != selection.data_egress_class
            or prepared.provider_authority.connection_type_id != selection.connection_type_id
            or prepared.provider_sidecar.provider_id != selection.model_provider_id
            or prepared.provider_sidecar.provider_plugin_id != selection.model_provider_plugin_id
            or prepared.provider_sidecar.capability_name != MODEL_INFER_CAPABILITY_NAME
            or prepared.provider_sidecar.steward_plugin_id != selection.steward_plugin_id
            or prepared.provider_sidecar.contract_id != selection.contract_id
            or prepared.provider_sidecar.contract_digest != selection.contract_digest
            or prepared.provider_sidecar.activated_manifest_digest
            != selection.model_provider_manifest_digest
            or prepared.provider_sidecar.runtime_artifact_revision
            != selection.model_provider_runtime_artifact_revision
            or prepared.provider_activation.plugin_id != selection.model_provider_plugin_id
            or prepared.provider_activation.manifest_digest
            != selection.model_provider_manifest_digest
            or prepared.provider_activation.runtime_artifact_revision
            != selection.model_provider_runtime_artifact_revision
            or prepared.agent_activation.plugin_id != selection.agent_plugin_id
            or prepared.agent_activation.manifest_digest != selection.agent_manifest_digest
            or prepared.provider_descriptor.capability_name != MODEL_INFER_CAPABILITY_NAME
            or prepared.provider_descriptor.risk_class is not RiskClass.HIGH
        ):
            raise DynamicAgentOperationPreparationDenied(PREPARATION_DENIED_REASON)
        expected_scope = ModelInferenceAuthorityScope.from_parts(
            provider_id=selection.model_provider_id,
            provider_plugin_id=selection.model_provider_plugin_id,
            provider_class=selection.provider_class,
            model_id=selection.model_id,
            data_egress_class=selection.data_egress_class,
            connection_type_id=selection.connection_type_id,
        )
        if prepared.model_authority_scope != expected_scope:
            raise DynamicAgentOperationPreparationDenied(PREPARATION_DENIED_REASON)
        runtime = prepared.runtime_snapshot
        if (
            runtime.source_error_count != 0
            or runtime.source_conflict_count != 0
            or runtime.lifecycle_error is not None
            or runtime.activation_error is not None
            or not runtime.active_capabilities.sealed
            or not runtime.active_capabilities.has_plugin(selection.agent_plugin_id)
            or not runtime.active_capabilities.plugin_requires(
                selection.agent_plugin_id,
                MODEL_INFER_CAPABILITY_NAME,
            )
        ):
            raise DynamicAgentOperationPreparationDenied(PREPARATION_DENIED_REASON)
        if (
            _exact_one(
                item
                for item in runtime.active_capabilities.descriptors_for(MODEL_INFER_CAPABILITY_NAME)
                if item.provider_id == selection.model_provider_id
                and item.provider_plugin_id == selection.model_provider_plugin_id
            )
            != prepared.provider_descriptor
        ):
            raise DynamicAgentOperationPreparationDenied(PREPARATION_DENIED_REASON)
        exact_runtime_values = (
            (
                runtime.provider_handlers,
                prepared.provider_handler,
                lambda item: item.provider_id == selection.model_provider_id,
            ),
            (
                runtime.model_inference_authorities,
                prepared.provider_authority,
                lambda item: item.provider_id == selection.model_provider_id,
            ),
            (
                runtime.provider_contract_sidecars,
                prepared.provider_sidecar,
                lambda item: item.provider_id == selection.model_provider_id,
            ),
            (
                runtime.activated_manifest_digests,
                prepared.provider_activation,
                lambda item: item.plugin_id == selection.model_provider_plugin_id,
            ),
            (
                runtime.activated_manifest_digests,
                prepared.agent_activation,
                lambda item: item.plugin_id == selection.agent_plugin_id,
            ),
        )
        for values, expected, predicate in exact_runtime_values:
            if _exact_one(item for item in values if predicate(item)) != expected:
                raise DynamicAgentOperationPreparationDenied(PREPARATION_DENIED_REASON)
        evidence = _DynamicAgentOperationEvidence(
            selection=selection,
            binding_digest=prepared.binding_digest,
            contract_package=prepared.contract_package,
            agent_contract_reference=prepared.agent_contract_reference,
            provider_contract_reference=prepared.provider_contract_reference,
            provider_descriptor=prepared.provider_descriptor,
            provider_handler=prepared.provider_handler,
            provider_authority=prepared.provider_authority,
            provider_sidecar=prepared.provider_sidecar,
            agent_activation=prepared.agent_activation,
            provider_activation=prepared.provider_activation,
            model_authority_scope=prepared.model_authority_scope,
        )
        if _authority_requirements(evidence) != prepared.authority_requirements:
            raise DynamicAgentOperationPreparationDenied(PREPARATION_DENIED_REASON)
        return _read_exact_authority_snapshot(
            app_home=app_home,
            requirements=prepared.authority_requirements,
        )
    except DynamicAgentOperationPreparationDenied:
        raise
    except (OSError, RuntimeError, TypeError, ValueError) as exc:
        raise DynamicAgentOperationPreparationDenied(PREPARATION_DENIED_REASON) from exc


def _contract_package_integrity_matches(
    package: DeclaredCapabilityContractPackage,
) -> bool:
    try:
        semantic_profile = CapabilityContractSemanticProfile(
            profile_id=package.profile_id,
            media_type=package.media_type,
            document=package.semantic_profile_document,
        )
        request_schema = CapabilityContractSchema(
            schema_id=package.request_schema_id,
            schema_language=package.request_schema_language,
            schema=package.request_schema,
        )
        response_schema = CapabilityContractSchema(
            schema_id=package.response_schema_id,
            schema_language=package.response_schema_language,
            schema=package.response_schema,
        )
        declared_package = CapabilityContractPackage(
            contract_id=package.contract_id,
            capability_name=package.capability_name,
            semantic_profile=semantic_profile,
            request_schema=request_schema,
            response_schema=response_schema,
        )
        return (
            package.semantic_profile_digest
            == capability_semantic_profile_digest(
                steward_plugin_id=package.declared_steward_plugin_id,
                capability_name=package.capability_name,
                profile=semantic_profile,
            )
            and package.request_schema_digest
            == capability_contract_schema_digest(
                steward_plugin_id=package.declared_steward_plugin_id,
                capability_name=package.capability_name,
                schema_role=CapabilityContractSchemaRole.REQUEST,
                schema=request_schema,
            )
            and package.response_schema_digest
            == capability_contract_schema_digest(
                steward_plugin_id=package.declared_steward_plugin_id,
                capability_name=package.capability_name,
                schema_role=CapabilityContractSchemaRole.RESPONSE,
                schema=response_schema,
            )
            and package.contract_digest
            == capability_contract_digest(
                steward_plugin_id=package.declared_steward_plugin_id,
                package=declared_package,
            )
        )
    except AttributeError, TypeError, ValueError:
        return False


def _contract_reference_matches(
    reference: DeclaredCapabilityContractReference,
    *,
    direction: CapabilityContractReferenceDirection,
    declaring_plugin_id: str,
    selection: DynamicAgentOperationSelection,
) -> bool:
    return (
        reference.declaring_plugin_id == declaring_plugin_id
        and reference.direction is direction
        and reference.capability_name == MODEL_INFER_CAPABILITY_NAME
        and reference.declared_steward_plugin_id == selection.steward_plugin_id
        and reference.contract_id == selection.contract_id
        and reference.declared_contract_digest == selection.contract_digest
        and reference.available_contract_digest == selection.contract_digest
        and reference.reference_resolved
        and reference.failure_codes == ()
    )


def _derive_dynamic_agent_operation_evidence(
    *,
    source_root: Path,
    runtime_snapshot: PluginRuntimeLoadingResult,
    caller_plugin_id: str,
    agent_plugin_id: str,
    model_provider_id: str,
    model_provider_plugin_id: str,
    model_id: str,
) -> _DynamicAgentOperationEvidence:
    if not isinstance(runtime_snapshot, PluginRuntimeLoadingResult):
        raise DynamicAgentOperationPreparationDenied(PREPARATION_DENIED_REASON)
    discovery = discover_source_plugins((source_root,))
    selected_ids = (
        MODEL_CONTRACT_STEWARD_PLUGIN_ID,
        agent_plugin_id,
        model_provider_plugin_id,
    )
    selected_records = []
    for plugin_id in selected_ids:
        matches = tuple(record for record in discovery.records if record.manifest.id == plugin_id)
        if len(matches) != 1:
            raise DynamicAgentOperationPreparationDenied(PREPARATION_DENIED_REASON)
        selected_records.append(matches[0])
    steward_record, agent_record, provider_record = selected_records
    if agent_record.manifest.entrypoints or agent_record.manifest.runtime_artifacts:
        raise DynamicAgentOperationPreparationDenied(PREPARATION_DENIED_REASON)

    catalog = DeclaredCapabilityContractCatalog.from_source_records(selected_records)
    if not catalog.structurally_valid():
        raise DynamicAgentOperationPreparationDenied(PREPARATION_DENIED_REASON)
    package = _exact_one(
        package
        for package in catalog.packages()
        if package.declared_steward_plugin_id == MODEL_CONTRACT_STEWARD_PLUGIN_ID
        and package.contract_id == MODEL_CONTRACT_ID
        and package.capability_name == MODEL_INFER_CAPABILITY_NAME
    )
    agent_reference = _exact_one(
        reference
        for reference in catalog.references()
        if reference.declaring_plugin_id == agent_plugin_id
        and reference.direction is CapabilityContractReferenceDirection.REQUIRES
        and reference.capability_name == MODEL_INFER_CAPABILITY_NAME
        and reference.declared_steward_plugin_id == MODEL_CONTRACT_STEWARD_PLUGIN_ID
        and reference.contract_id == MODEL_CONTRACT_ID
    )
    provider_reference = _exact_one(
        reference
        for reference in catalog.references()
        if reference.declaring_plugin_id == model_provider_plugin_id
        and reference.direction is CapabilityContractReferenceDirection.PROVIDES
        and reference.capability_name == MODEL_INFER_CAPABILITY_NAME
        and reference.declared_steward_plugin_id == MODEL_CONTRACT_STEWARD_PLUGIN_ID
        and reference.contract_id == MODEL_CONTRACT_ID
    )
    if (
        not agent_reference.reference_resolved
        or not provider_reference.reference_resolved
        or agent_reference.declared_contract_digest != package.contract_digest
        or provider_reference.declared_contract_digest != package.contract_digest
    ):
        raise DynamicAgentOperationPreparationDenied(PREPARATION_DENIED_REASON)

    registry = runtime_snapshot.active_capabilities
    if not registry.sealed or not registry.has_plugin(agent_plugin_id):
        raise DynamicAgentOperationPreparationDenied(PREPARATION_DENIED_REASON)
    if not registry.plugin_requires(agent_plugin_id, MODEL_INFER_CAPABILITY_NAME):
        raise DynamicAgentOperationPreparationDenied(PREPARATION_DENIED_REASON)
    descriptor = _exact_one(
        item
        for item in registry.descriptors_for(MODEL_INFER_CAPABILITY_NAME)
        if item.provider_id == model_provider_id
        and item.provider_plugin_id == model_provider_plugin_id
    )
    if descriptor.risk_class is not RiskClass.HIGH:
        raise DynamicAgentOperationPreparationDenied(PREPARATION_DENIED_REASON)
    handler = _exact_one(
        item
        for item in runtime_snapshot.provider_handlers
        if item.provider_id == model_provider_id
        and item.provider_plugin_id == model_provider_plugin_id
        and item.capability_name == MODEL_INFER_CAPABILITY_NAME
    )
    authority = _exact_one(
        item
        for item in runtime_snapshot.model_inference_authorities
        if item.provider_id == model_provider_id
        and item.provider_plugin_id == model_provider_plugin_id
    )
    if any(
        item.provider_id == model_provider_id
        for item in runtime_snapshot.model_inference_downstream_requirements
    ):
        raise DynamicAgentOperationPreparationDenied(PREPARATION_DENIED_REASON)
    agent_activation = _exact_one(
        item
        for item in runtime_snapshot.activated_manifest_digests
        if item.plugin_id == agent_plugin_id
    )
    provider_activation = _exact_one(
        item
        for item in runtime_snapshot.activated_manifest_digests
        if item.plugin_id == model_provider_plugin_id
    )
    if (
        agent_activation.manifest_digest != manifest_contract_digest(agent_record.manifest)
        or agent_activation.runtime_artifact_revision is not None
        or provider_activation.manifest_digest != manifest_contract_digest(provider_record.manifest)
        or provider_activation.runtime_artifact_revision is None
    ):
        raise DynamicAgentOperationPreparationDenied(PREPARATION_DENIED_REASON)
    sidecar = _exact_one(
        item
        for item in runtime_snapshot.provider_contract_sidecars
        if item.provider_id == model_provider_id
        and item.provider_plugin_id == model_provider_plugin_id
        and item.capability_name == MODEL_INFER_CAPABILITY_NAME
    )
    if (
        sidecar.activated_manifest_digest != provider_activation.manifest_digest
        or sidecar.runtime_artifact_revision != provider_activation.runtime_artifact_revision
        or sidecar.steward_plugin_id != package.declared_steward_plugin_id
        or sidecar.contract_id != package.contract_id
        or sidecar.contract_digest != package.contract_digest
    ):
        raise DynamicAgentOperationPreparationDenied(PREPARATION_DENIED_REASON)

    selection = DynamicAgentOperationSelection(
        caller_plugin_id=_required_text(caller_plugin_id),
        agent_plugin_id=_required_text(agent_plugin_id),
        model_provider_id=_required_text(model_provider_id),
        model_provider_plugin_id=_required_text(model_provider_plugin_id),
        model_id=_required_text(model_id),
        steward_plugin_id=package.declared_steward_plugin_id,
        contract_id=package.contract_id,
        contract_digest=package.contract_digest,
        steward_manifest_digest=manifest_contract_digest(steward_record.manifest),
        agent_manifest_digest=agent_activation.manifest_digest,
        model_provider_manifest_digest=provider_activation.manifest_digest,
        model_provider_runtime_artifact_revision=(provider_activation.runtime_artifact_revision),
        provider_class=authority.provider_class,
        data_egress_class=authority.data_egress_class,
        connection_type_id=authority.connection_type_id,
    )
    model_scope = ModelInferenceAuthorityScope.from_parts(
        provider_id=selection.model_provider_id,
        provider_plugin_id=selection.model_provider_plugin_id,
        provider_class=selection.provider_class,
        model_id=selection.model_id,
        data_egress_class=selection.data_egress_class,
        connection_type_id=selection.connection_type_id,
    )
    return _DynamicAgentOperationEvidence(
        selection=selection,
        binding_digest=dynamic_agent_operation_binding_digest(selection),
        contract_package=package,
        agent_contract_reference=agent_reference,
        provider_contract_reference=provider_reference,
        provider_descriptor=descriptor,
        provider_handler=handler,
        provider_authority=authority,
        provider_sidecar=sidecar,
        agent_activation=agent_activation,
        provider_activation=provider_activation,
        model_authority_scope=model_scope,
    )


def _authority_requirements(
    evidence: _DynamicAgentOperationEvidence,
) -> DynamicAgentAuthorityRequirements:
    selection = evidence.selection
    caller_scope = {
        "schema_version": 1,
        "binding_digest": evidence.binding_digest,
        "caller_plugin_id": selection.caller_plugin_id,
        "agent_plugin_id": selection.agent_plugin_id,
        "model_provider_id": selection.model_provider_id,
        "model_provider_plugin_id": selection.model_provider_plugin_id,
        "model_id": selection.model_id,
    }
    caller_scope_digest = scoped_authority_scope_digest(caller_scope)
    return DynamicAgentAuthorityRequirements(
        caller_operation_grant=ScopedPermissionGrant(
            caller_plugin_id=selection.caller_plugin_id,
            capability_name=TEST_DYNAMIC_AGENT_SOURCE,
            risk_class=RiskClass.HIGH,
            authority_scope_schema_id=TEST_DYNAMIC_AGENT_OPERATION_SCOPE_SCHEMA_ID,
            authority_scope_digest=caller_scope_digest,
        ),
        caller_operation_scope=caller_scope,
        agent_model_grant=ScopedPermissionGrant(
            caller_plugin_id=selection.agent_plugin_id,
            capability_name=MODEL_INFER_CAPABILITY_NAME,
            risk_class=RiskClass.HIGH,
            authority_scope_schema_id=MODEL_INFER_AUTHORITY_SCOPE_SCHEMA_ID,
            authority_scope_digest=evidence.model_authority_scope.digest,
        ),
        agent_model_scope=evidence.model_authority_scope.payload,
    )


def _read_exact_authority_snapshot(
    *,
    app_home: Path,
    requirements: DynamicAgentAuthorityRequirements,
) -> DynamicAgentAuthoritySnapshot:
    records = read_scoped_permission_grant_snapshot(
        database_path(app_home),
        grants=requirements.grants,
    )
    if len(records) != 2 or any(record is None for record in records):
        raise DynamicAgentOperationPreparationDenied(PREPARATION_DENIED_REASON)
    caller_record, model_record = records
    assert caller_record is not None
    assert model_record is not None
    if (
        caller_record.status is not ScopedPermissionGrantStatus.ACTIVE
        or model_record.status is not ScopedPermissionGrantStatus.ACTIVE
        or caller_record.authority_scope != requirements.caller_operation_scope
        or model_record.authority_scope != requirements.agent_model_scope
    ):
        raise DynamicAgentOperationPreparationDenied(PREPARATION_DENIED_REASON)
    return DynamicAgentAuthoritySnapshot(
        caller_operation=caller_record,
        agent_model=model_record,
    )


def build_dynamic_agent_preparation_fixture(
    root: Path,
    *,
    model_handler: Callable[[Any], Any] | None = None,
) -> DynamicAgentPreparationFixture:
    app_home = ensure_home(root / ".branespace")
    initialize_database(app_home)
    source_root = root / "plugins"
    source_root.mkdir(parents=True)
    project_root = Path(__file__).resolve().parents[1]
    steward_payload = json.loads(
        (project_root / "plugins/core.models/plugin.json").read_text(encoding="utf-8")
    )
    _write_manifest(source_root / "steward", steward_payload)
    steward_discovery = discover_source_plugins((source_root,))
    steward_catalog = DeclaredCapabilityContractCatalog.from_source_records(
        steward_discovery.records
    )
    contract_package = _exact_one(
        package
        for package in steward_catalog.packages()
        if package.contract_id == MODEL_CONTRACT_ID
    )
    contract_reference = {
        "steward_plugin_id": MODEL_CONTRACT_STEWARD_PLUGIN_ID,
        "contract_id": MODEL_CONTRACT_ID,
        "contract_digest": contract_package.contract_digest,
    }
    agent_payload = _base_manifest(
        plugin_id=TEST_DYNAMIC_AGENT_PLUGIN_ID,
        plugin_type="feature",
        capabilities={
            "provides": [],
            "requires": [MODEL_INFER_CAPABILITY_NAME],
            "contract_requirements": [
                {"name": MODEL_INFER_CAPABILITY_NAME, "accepts": [contract_reference]}
            ],
        },
    )
    _write_manifest(source_root / "agent", agent_payload)
    selected_provider_path = _write_manifest(
        source_root / "provider_a",
        _provider_manifest(TEST_MODEL_PROVIDER_PLUGIN_ID, contract_reference),
    )
    _write_manifest(
        source_root / "provider_b",
        _provider_manifest(TEST_SECOND_MODEL_PROVIDER_PLUGIN_ID, contract_reference),
    )
    _write_manifest(
        source_root / "unrelated_stale",
        _provider_manifest(
            "tests.dynamic_agent_callback.unrelated_stale",
            contract_reference | {"contract_digest": "sha256:" + ("f" * 64)},
        ),
    )
    malformed = source_root / "unrelated_malformed"
    malformed.mkdir()
    (malformed / "plugin.json").write_text("{", encoding="utf-8")

    discovery = discover_source_plugins((source_root,))
    record_by_id = {record.manifest.id: record for record in discovery.records}
    agent_manifest_digest = manifest_contract_digest(
        record_by_id[TEST_DYNAMIC_AGENT_PLUGIN_ID].manifest
    )
    selected_manifest_digest = manifest_contract_digest(
        record_by_id[TEST_MODEL_PROVIDER_PLUGIN_ID].manifest
    )
    second_manifest_digest = manifest_contract_digest(
        record_by_id[TEST_SECOND_MODEL_PROVIDER_PLUGIN_ID].manifest
    )
    registry = ActiveCapabilityRegistry.from_descriptors(
        active_plugins=(
            ActivePluginDescriptor(
                plugin_id=TEST_DYNAMIC_AGENT_PLUGIN_ID,
                required_capabilities=(MODEL_INFER_CAPABILITY_NAME,),
            ),
            ActivePluginDescriptor(plugin_id=TEST_MODEL_PROVIDER_PLUGIN_ID),
            ActivePluginDescriptor(plugin_id=TEST_SECOND_MODEL_PROVIDER_PLUGIN_ID),
        ),
        providers=(
            ActiveCapabilityProviderDescriptor(
                provider_id=TEST_MODEL_PROVIDER_ID,
                provider_plugin_id=TEST_MODEL_PROVIDER_PLUGIN_ID,
                capability_name=MODEL_INFER_CAPABILITY_NAME,
                risk_class=RiskClass.HIGH,
            ),
            ActiveCapabilityProviderDescriptor(
                provider_id=TEST_SECOND_MODEL_PROVIDER_ID,
                provider_plugin_id=TEST_SECOND_MODEL_PROVIDER_PLUGIN_ID,
                capability_name=MODEL_INFER_CAPABILITY_NAME,
                risk_class=RiskClass.HIGH,
            ),
        ),
    )
    registry.seal()
    selected_handler = model_handler or _default_model_handler
    runtime = PluginRuntimeLoadingResult(
        plugin_results=(),
        active_capabilities=registry,
        activated_manifest_digests=(
            ActivatedPluginManifestDigest(
                plugin_id=TEST_DYNAMIC_AGENT_PLUGIN_ID,
                manifest_digest=agent_manifest_digest,
            ),
            ActivatedPluginManifestDigest(
                plugin_id=TEST_MODEL_PROVIDER_PLUGIN_ID,
                manifest_digest=selected_manifest_digest,
                runtime_artifact_revision=TEST_MODEL_RUNTIME_REVISION,
            ),
            ActivatedPluginManifestDigest(
                plugin_id=TEST_SECOND_MODEL_PROVIDER_PLUGIN_ID,
                manifest_digest=second_manifest_digest,
                runtime_artifact_revision=TEST_SECOND_MODEL_RUNTIME_REVISION,
            ),
        ),
        provider_handlers=(
            ProviderHandlerReference(
                provider_id=TEST_MODEL_PROVIDER_ID,
                provider_plugin_id=TEST_MODEL_PROVIDER_PLUGIN_ID,
                capability_name=MODEL_INFER_CAPABILITY_NAME,
                handler=selected_handler,
            ),
            ProviderHandlerReference(
                provider_id=TEST_SECOND_MODEL_PROVIDER_ID,
                provider_plugin_id=TEST_SECOND_MODEL_PROVIDER_PLUGIN_ID,
                capability_name=MODEL_INFER_CAPABILITY_NAME,
                handler=_default_model_handler,
            ),
        ),
        provider_contract_sidecars=(
            ProviderContractSidecarResult(
                provider_id=TEST_MODEL_PROVIDER_ID,
                provider_plugin_id=TEST_MODEL_PROVIDER_PLUGIN_ID,
                capability_name=MODEL_INFER_CAPABILITY_NAME,
                activated_manifest_digest=selected_manifest_digest,
                runtime_artifact_revision=TEST_MODEL_RUNTIME_REVISION,
                steward_plugin_id=MODEL_CONTRACT_STEWARD_PLUGIN_ID,
                contract_id=MODEL_CONTRACT_ID,
                contract_digest=contract_package.contract_digest,
            ),
            ProviderContractSidecarResult(
                provider_id=TEST_SECOND_MODEL_PROVIDER_ID,
                provider_plugin_id=TEST_SECOND_MODEL_PROVIDER_PLUGIN_ID,
                capability_name=MODEL_INFER_CAPABILITY_NAME,
                activated_manifest_digest=second_manifest_digest,
                runtime_artifact_revision=TEST_SECOND_MODEL_RUNTIME_REVISION,
                steward_plugin_id=MODEL_CONTRACT_STEWARD_PLUGIN_ID,
                contract_id=MODEL_CONTRACT_ID,
                contract_digest=contract_package.contract_digest,
            ),
        ),
        model_inference_authorities=(
            ModelInferenceProviderAuthorityDescriptor(
                provider_id=TEST_MODEL_PROVIDER_ID,
                provider_plugin_id=TEST_MODEL_PROVIDER_PLUGIN_ID,
                provider_class=PROVIDER_CLASS_DETERMINISTIC_TEST,
                data_egress_class=DATA_EGRESS_CLASS_NONE,
            ),
            ModelInferenceProviderAuthorityDescriptor(
                provider_id=TEST_SECOND_MODEL_PROVIDER_ID,
                provider_plugin_id=TEST_SECOND_MODEL_PROVIDER_PLUGIN_ID,
                provider_class=PROVIDER_CLASS_DETERMINISTIC_TEST,
                data_egress_class=DATA_EGRESS_CLASS_NONE,
            ),
        ),
        source_error_count=len(discovery.errors),
    )
    return DynamicAgentPreparationFixture(
        app_home=app_home,
        source_root=source_root,
        runtime_snapshot=runtime,
        caller_plugin_id=TEST_DYNAMIC_AGENT_CALLER_PLUGIN_ID,
        agent_plugin_id=TEST_DYNAMIC_AGENT_PLUGIN_ID,
        model_provider_id=TEST_MODEL_PROVIDER_ID,
        model_provider_plugin_id=TEST_MODEL_PROVIDER_PLUGIN_ID,
        model_id=TEST_MODEL_ID,
        model_provider_manifest_path=selected_provider_path,
    )


def _base_manifest(
    *,
    plugin_id: str,
    plugin_type: str,
    capabilities: MappingABC[str, Any],
) -> dict[str, Any]:
    return {
        "id": plugin_id,
        "name": plugin_id,
        "version": "0.1.0",
        "type": plugin_type,
        "entrypoints": {},
        "capabilities": capabilities,
        "brane_types": [],
        "relation_types": [],
        "event_types": [],
        "projections": [],
        "streams": [],
        "migrations": [],
        "settings_schema": {},
    }


def _provider_manifest(
    plugin_id: str,
    contract_reference: MappingABC[str, Any],
) -> dict[str, Any]:
    payload = _base_manifest(
        plugin_id=plugin_id,
        plugin_type="provider",
        capabilities={
            "provides": [
                {
                    "name": MODEL_INFER_CAPABILITY_NAME,
                    "risk_class": "high",
                    "contract_references": [dict(contract_reference)],
                }
            ],
            "requires": [],
        },
    )
    payload["entrypoints"] = {"python": "runtime:register"}
    payload["runtime_artifacts"] = ["runtime.py"]
    return payload


def _write_manifest(directory: Path, payload: MappingABC[str, Any]) -> Path:
    directory.mkdir(parents=True)
    path = directory / "plugin.json"
    path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    return path


def _default_model_handler(payload: Any) -> Any:
    del payload
    return {
        "schema_version": 1,
        "output": [{"type": "text", "text": ""}],
        "stop_reason": "complete",
        "usage": {},
    }


def _exact_one(values) -> Any:
    snapshot = tuple(values)
    if len(snapshot) != 1:
        raise DynamicAgentOperationPreparationDenied(PREPARATION_DENIED_REASON)
    return snapshot[0]


def _required_text(value: str) -> str:
    if not isinstance(value, str) or not value or value != value.strip():
        raise DynamicAgentOperationPreparationDenied(PREPARATION_DENIED_REASON)
    return value


class DynamicAgentCallbackUnavailable(RuntimeError):
    """Raised when the test-only callback is outside its active scope."""


@dataclass(frozen=True, slots=True)
class DynamicAgentCallbackResult:
    callback_ordinal: int
    value: Any
    fatal: bool = False

    def __post_init__(self) -> None:
        if type(self.callback_ordinal) is not int or self.callback_ordinal < 1:
            raise ValueError("callback_ordinal must be a positive integer.")
        if type(self.fatal) is not bool:
            raise TypeError("fatal must be a bool.")


@dataclass(frozen=True, slots=True)
class DynamicAgentCallbackSnapshot:
    callback_attempt_count: int
    callback_completed_count: int
    poisoned: bool
    results: tuple[DynamicAgentCallbackResult, ...]


class DynamicAgentCallbackController:
    """Owns repeated callbacks within one test-composed agent invocation."""

    __slots__ = (
        "_active",
        "_attempt_count",
        "_completed_count",
        "_frozen_snapshot",
        "_host_callback",
        "_in_flight",
        "_lock",
        "_owner_thread_id",
        "_poisoned",
        "_results",
    )

    def __init__(
        self,
        host_callback: Callable[[int, Any], DynamicAgentCallbackResult],
    ) -> None:
        if not callable(host_callback):
            raise TypeError("host_callback must be callable.")
        self._active = True
        self._attempt_count = 0
        self._completed_count = 0
        self._frozen_snapshot: DynamicAgentCallbackSnapshot | None = None
        self._host_callback = host_callback
        self._in_flight = False
        self._lock = RLock()
        self._owner_thread_id = get_ident()
        self._poisoned = False
        self._results: list[DynamicAgentCallbackResult] = []

    def invoke(self, payload: Any) -> DynamicAgentCallbackResult:
        with self._lock:
            if not self._active:
                raise _unavailable()
            if get_ident() != self._owner_thread_id or self._in_flight:
                self._poison_and_revoke_locked()
                raise _unavailable()
            self._attempt_count += 1
            callback_ordinal = self._attempt_count
            self._in_flight = True
            host_callback = self._host_callback

        try:
            result = host_callback(callback_ordinal, payload)
        except Exception:
            with self._lock:
                self._in_flight = False
                self._poison_and_revoke_locked()
            raise _unavailable() from None

        with self._lock:
            self._in_flight = False
            if not self._active or self._poisoned:
                raise _unavailable()
            if (
                not isinstance(result, DynamicAgentCallbackResult)
                or result.callback_ordinal != callback_ordinal
            ):
                self._poison_and_revoke_locked()
                raise _unavailable()
            self._completed_count += 1
            self._results.append(result)
            if result.fatal:
                self._poison_and_revoke_locked()
            return result

    def revalidate_in_flight(self, callback_ordinal: int) -> None:
        """Fail closed if the host no longer owns this exact active callback."""

        with self._lock:
            if (
                type(callback_ordinal) is not int
                or callback_ordinal < 1
                or get_ident() != self._owner_thread_id
                or not self._active
                or self._poisoned
                or not self._in_flight
                or self._attempt_count != callback_ordinal
            ):
                self._poison_and_revoke_locked()
                raise _unavailable()

    def freeze_and_revoke(self) -> DynamicAgentCallbackSnapshot:
        with self._lock:
            if self._frozen_snapshot is None:
                self._active = False
                self._host_callback = _revoked_host_callback
                self._frozen_snapshot = DynamicAgentCallbackSnapshot(
                    callback_attempt_count=self._attempt_count,
                    callback_completed_count=self._completed_count,
                    poisoned=self._poisoned,
                    results=tuple(self._results),
                )
            return self._frozen_snapshot

    def _poison_and_revoke_locked(self) -> None:
        self._active = False
        self._poisoned = True
        self._host_callback = _revoked_host_callback


def _unavailable() -> DynamicAgentCallbackUnavailable:
    return DynamicAgentCallbackUnavailable(DYNAMIC_AGENT_CALLBACK_UNAVAILABLE_REASON)


def _revoked_host_callback(
    _callback_ordinal: int,
    _payload: Any,
) -> DynamicAgentCallbackResult:
    raise _unavailable()


class DynamicAgentProofKnownFailure(RuntimeError):
    """Classifies a test-only failure whose preceding write rolled back."""


class DynamicAgentProofOutcomeUnknown(RuntimeError):
    """Classifies a write whose durable outcome cannot be inferred safely."""


@dataclass(frozen=True, slots=True)
class DynamicAgentProofLifecycle:
    job_id: str
    run_id: str


@dataclass(frozen=True, slots=True)
class DynamicAgentProofChildAttempt:
    move: Move
    child_invocation_id: str
    intent_event: Event
    started_event: Event
    terminal_event: Event
    trace_event: Event
    provider_result: Any
    validated: bool = False
    relation_id: str | None = None


@dataclass(frozen=True, slots=True)
class DynamicAgentProofInvocationResult:
    app_home: Path
    invocation_state: str
    invocation_reason: str
    job_id: str | None
    run_id: str | None
    move_ids: tuple[str, ...]
    completed_move_count: int

    def __post_init__(self) -> None:
        if self.invocation_state not in {
            "completed",
            "failed",
            "outcome_unknown",
            "unavailable",
            "admission_denied",
        }:
            raise ValueError("invocation_state is not supported by the proof fixture.")
        if type(self.completed_move_count) is not int or self.completed_move_count < 0:
            raise ValueError("completed_move_count must be a non-negative integer.")


class DynamicAgentProofContext:
    """The only host power visible to the test-composed agent callable."""

    __slots__ = ("_controller",)

    def __init__(self, controller: DynamicAgentCallbackController) -> None:
        self._controller = controller

    def invoke_bound_model_inference(self, payload: Any) -> Mapping[str, Any]:
        result = self._controller.invoke(payload)
        if result.fatal:
            raise _unavailable()
        if not isinstance(result.value, Mapping):
            raise _unavailable()
        return result.value


DynamicAgentProofFaultHook = Callable[[str, int | None], None]


class DynamicAgentProofHost:
    """Test-owned composition of existing Core primitives for one invocation."""

    __slots__ = (
        "_active_move",
        "_attempts",
        "_controller",
        "_fault_hook",
        "_fatal_state",
        "_prepared",
        "app_home",
        "lifecycle",
    )

    def __init__(
        self,
        *,
        app_home: Path,
        prepared: PreparedDynamicAgentOperation,
        fault_hook: DynamicAgentProofFaultHook | None,
    ) -> None:
        self.app_home = app_home
        self._prepared = prepared
        self._fault_hook = fault_hook
        self._controller: DynamicAgentCallbackController | None = None
        self._active_move: Move | None = None
        self._attempts: list[DynamicAgentProofChildAttempt] = []
        self._fatal_state: str | None = None
        self.lifecycle: DynamicAgentProofLifecycle | None = None

    @property
    def attempts(self) -> tuple[DynamicAgentProofChildAttempt, ...]:
        return tuple(self._attempts)

    @property
    def fatal_state(self) -> str | None:
        return self._fatal_state

    def bind_controller(self, controller: DynamicAgentCallbackController) -> None:
        if self._controller is not None:
            raise RuntimeError("dynamic callback controller was already bound.")
        self._controller = controller

    def initialize(self) -> None:
        lifecycle: DynamicAgentProofLifecycle | None = None
        with closing(connect_database(database_path(self.app_home))) as connection:
            runtime_store = SQLiteRuntimeStore(connection)
            events = SQLiteEventStore(connection)
            transactions = SQLiteUnitOfWork(connection)
            runtime = RuntimeService(
                runtime=runtime_store,
                events=events,
                transactions=transactions,
            )
            scope: TransactionScope | None = None
            try:
                with transactions.transaction() as scope:
                    job = runtime.create_job_in_current_transaction(
                        scope=scope,
                        job_type=PROOF_JOB_TYPE,
                        payload=_proof_job_payload(self._prepared),
                        actor_id=self._prepared.selection.caller_plugin_id,
                    )
                    runtime.transition_job_in_current_transaction(
                        scope=scope,
                        job_id=job.id,
                        state=JobState.RUNNING,
                        actor_id=self._prepared.selection.caller_plugin_id,
                    )
                    run = runtime.create_run_in_current_transaction(
                        scope=scope,
                        job_id=job.id,
                        actor_id=self._prepared.selection.caller_plugin_id,
                    )
                    runtime.transition_run_in_current_transaction(
                        scope=scope,
                        run_id=run.id,
                        state=RunState.RUNNING,
                        actor_id=self._prepared.selection.caller_plugin_id,
                    )
                    lifecycle = DynamicAgentProofLifecycle(job_id=job.id, run_id=run.id)
                    self._fault("initialize_body", None)
            except TransactionOutcomeUnknownError as exc:
                self.lifecycle = lifecycle
                raise DynamicAgentProofOutcomeUnknown(PROOF_OUTCOME_UNKNOWN_REASON) from exc
            except Exception as exc:
                _require_confirmed_rollback(transactions, scope)
                self.lifecycle = None
                raise DynamicAgentProofKnownFailure(PROOF_UNAVAILABLE_REASON) from exc

        self.lifecycle = lifecycle
        if lifecycle is None:
            raise DynamicAgentProofKnownFailure(PROOF_UNAVAILABLE_REASON)
        self._after_commit_fault("initialize_after_commit", None)
        try:
            self._readback_fault("initialize_readback", None)
            self._require_initialized_readback()
        except DynamicAgentProofOutcomeUnknown:
            raise
        except Exception as exc:
            raise DynamicAgentProofOutcomeUnknown(PROOF_OUTCOME_UNKNOWN_REASON) from exc

    def host_callback(
        self,
        callback_ordinal: int,
        payload: Any,
    ) -> DynamicAgentCallbackResult:
        try:
            value = self._execute_callback(callback_ordinal, payload)
        except DynamicAgentProofOutcomeUnknown:
            self._fatal_state = "outcome_unknown"
            return DynamicAgentCallbackResult(
                callback_ordinal=callback_ordinal,
                value={"status": "outcome_unknown"},
                fatal=True,
            )
        except Exception:
            self._fatal_state = "failed"
            return DynamicAgentCallbackResult(
                callback_ordinal=callback_ordinal,
                value={"status": "failed"},
                fatal=True,
            )
        return DynamicAgentCallbackResult(
            callback_ordinal=callback_ordinal,
            value=value,
        )

    def finalize_success(self) -> None:
        lifecycle = self._required_lifecycle()
        self._require_completed_prefix()
        self._fault("before_finalization", None)
        revalidate_dynamic_agent_operation(
            app_home=self.app_home,
            prepared=self._prepared,
        )
        with closing(connect_database(database_path(self.app_home))) as connection:
            runtime_store = SQLiteRuntimeStore(connection)
            events = SQLiteEventStore(connection)
            transactions = SQLiteUnitOfWork(connection)
            runtime = RuntimeService(
                runtime=runtime_store,
                events=events,
                transactions=transactions,
            )
            scope: TransactionScope | None = None
            try:
                with transactions.transaction() as scope:
                    events.append(
                        event_type=PROOF_COMPLETION_EVENT_TYPE,
                        actor_id=self._prepared.selection.agent_plugin_id,
                        source=PROOF_EVENT_SOURCE,
                        payload=_proof_closure_payload(
                            lifecycle,
                            reason=PROOF_COMPLETED_REASON,
                        ),
                    )
                    self._fault("completion_fact_body", None)
                    runtime.transition_run_in_current_transaction(
                        scope=scope,
                        run_id=lifecycle.run_id,
                        state=RunState.COMPLETED,
                        actor_id=self._prepared.selection.agent_plugin_id,
                    )
                    self._fault("run_completion_body", None)
                    runtime.transition_job_in_current_transaction(
                        scope=scope,
                        job_id=lifecycle.job_id,
                        state=JobState.COMPLETED,
                        actor_id=self._prepared.selection.agent_plugin_id,
                    )
                    self._fault("job_completion_body", None)
            except TransactionOutcomeUnknownError as exc:
                raise DynamicAgentProofOutcomeUnknown(PROOF_OUTCOME_UNKNOWN_REASON) from exc
            except Exception as exc:
                _require_confirmed_rollback(transactions, scope)
                raise DynamicAgentProofKnownFailure(PROOF_FAILED_REASON) from exc

        self._after_commit_fault("success_after_commit", None)
        self._readback_fault("success_readback", None)
        self._require_terminal_readback(
            job_state=JobState.COMPLETED,
            run_state=RunState.COMPLETED,
            closure_event_type=PROOF_COMPLETION_EVENT_TYPE,
        )

    def finalize_failure(self) -> None:
        lifecycle = self._required_lifecycle()
        try:
            self._require_failure_prefix()
            with closing(connect_database(database_path(self.app_home))) as connection:
                runtime_store = SQLiteRuntimeStore(connection)
                events = SQLiteEventStore(connection)
                relations = SQLiteRelationStore(connection)
                transactions = SQLiteUnitOfWork(connection)
                runtime = RuntimeService(
                    runtime=runtime_store,
                    events=events,
                    transactions=transactions,
                )
                branes = BraneRegistryService(
                    branes=SQLiteBraneStore(connection),
                    relations=relations,
                    events=events,
                    transactions=transactions,
                )
                scope: TransactionScope | None = None
                try:
                    with transactions.transaction() as scope:
                        run = runtime_store.get_run(lifecycle.run_id)
                        job = runtime_store.get_job(lifecycle.job_id)
                        prior_closures = events.list_events_by_type(
                            event_types=(
                                PROOF_COMPLETION_EVENT_TYPE,
                                PROOF_FAILURE_EVENT_TYPE,
                            )
                        )
                        if (
                            run is None
                            or job is None
                            or run.job_id != job.id
                            or run.state is not RunState.RUNNING
                            or job.state is not JobState.RUNNING
                            or any(
                                event.payload.get("job_id") == lifecycle.job_id
                                and event.payload.get("run_id") == lifecycle.run_id
                                for event in prior_closures
                            )
                        ):
                            raise DynamicAgentProofOutcomeUnknown(PROOF_OUTCOME_UNKNOWN_REASON)
                        active_move = (
                            None
                            if self._active_move is None
                            else runtime_store.get_move(self._active_move.id)
                        )
                        attempt = self._attempt_for_move(active_move)
                        existing_relation = (
                            ()
                            if active_move is None
                            else relations.list_relations_for_target_by_types(
                                target_type=RelationTargetType.MOVE.value,
                                target_id=active_move.id,
                                relation_types=(PROOF_RELATION_TYPE,),
                                limit=2,
                            )
                        )
                        if (
                            active_move is not None
                            and active_move.state is MoveState.RUNNING
                            and attempt is not None
                            and attempt.validated
                            and attempt.relation_id is None
                            and not existing_relation
                        ):
                            relation = branes.create_relation_in_current_transaction(
                                scope=scope,
                                relation_type=PROOF_RELATION_TYPE,
                                participants=_proof_relation_participants(attempt),
                                actor_id=self._prepared.selection.agent_plugin_id,
                            )
                            self._replace_attempt_relation(attempt, relation.id)
                            self._fault("failure_relation_body", active_move.sequence)
                        if active_move is not None and active_move.state is MoveState.RUNNING:
                            runtime.transition_move_in_current_transaction(
                                scope=scope,
                                move_id=active_move.id,
                                state=MoveState.FAILED,
                                actor_id=self._prepared.selection.agent_plugin_id,
                            )
                            self._fault("failure_move_body", active_move.sequence)
                        events.append(
                            event_type=PROOF_FAILURE_EVENT_TYPE,
                            actor_id=self._prepared.selection.agent_plugin_id,
                            source=PROOF_EVENT_SOURCE,
                            payload=_proof_closure_payload(
                                lifecycle,
                                reason=PROOF_FAILED_REASON,
                            ),
                        )
                        self._fault("failure_fact_body", None)
                        runtime.transition_run_in_current_transaction(
                            scope=scope,
                            run_id=run.id,
                            state=RunState.FAILED,
                            actor_id=self._prepared.selection.agent_plugin_id,
                        )
                        self._fault("failure_run_body", None)
                        runtime.transition_job_in_current_transaction(
                            scope=scope,
                            job_id=job.id,
                            state=JobState.FAILED,
                            actor_id=self._prepared.selection.agent_plugin_id,
                        )
                        self._fault("failure_job_body", None)
                except TransactionOutcomeUnknownError as exc:
                    raise DynamicAgentProofOutcomeUnknown(PROOF_OUTCOME_UNKNOWN_REASON) from exc
                except Exception as exc:
                    _require_confirmed_rollback(transactions, scope)
                    raise DynamicAgentProofOutcomeUnknown(PROOF_OUTCOME_UNKNOWN_REASON) from exc

            self._after_commit_fault("failure_after_commit", None)
            self._readback_fault("failure_readback", None)
            self._require_failure_prefix()
            self._require_terminal_readback(
                job_state=JobState.FAILED,
                run_state=RunState.FAILED,
                closure_event_type=PROOF_FAILURE_EVENT_TYPE,
            )
        except DynamicAgentProofOutcomeUnknown:
            raise
        except Exception as exc:
            raise DynamicAgentProofOutcomeUnknown(PROOF_OUTCOME_UNKNOWN_REASON) from exc

    def result(self, *, state: str, reason: str) -> DynamicAgentProofInvocationResult:
        lifecycle = self.lifecycle
        try:
            moves = self._read_moves() if lifecycle is not None else ()
        except Exception:
            if state not in {"outcome_unknown", "unavailable"}:
                raise
            moves = ()
        return DynamicAgentProofInvocationResult(
            app_home=self.app_home,
            invocation_state=state,
            invocation_reason=reason,
            job_id=None if lifecycle is None else lifecycle.job_id,
            run_id=None if lifecycle is None else lifecycle.run_id,
            move_ids=tuple(move.id for move in moves),
            completed_move_count=sum(move.state is MoveState.COMPLETED for move in moves),
        )

    def _execute_callback(
        self,
        callback_ordinal: int,
        payload: Any,
    ) -> Mapping[str, Any]:
        controller = self._required_controller()
        controller.revalidate_in_flight(callback_ordinal)
        self._fault("before_callback", callback_ordinal)
        controller.revalidate_in_flight(callback_ordinal)
        revalidate_dynamic_agent_operation(
            app_home=self.app_home,
            prepared=self._prepared,
        )
        move = self._allocate_move(callback_ordinal)
        request_payload = _bound_model_request_payload(
            payload,
            model_id=self._prepared.selection.model_id,
        )
        controller.revalidate_in_flight(callback_ordinal)
        self._fault("after_move_started", callback_ordinal)
        controller.revalidate_in_flight(callback_ordinal)
        revalidate_dynamic_agent_operation(
            app_home=self.app_home,
            prepared=self._prepared,
        )

        prepared_model = prepare_model_inference_provider_invocation(
            home=self.app_home,
            caller_plugin_id=self._prepared.selection.agent_plugin_id,
            command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            payload=request_payload,
            provider_id=self._prepared.selection.model_provider_id,
            plugin_source_roots=(),
            runtime_loading_result=self._prepared.runtime_snapshot,
        )
        if prepared_model.preparation.preparation_state != "ready":
            raise DynamicAgentProofKnownFailure(PROOF_FAILED_REASON)
        context = model_invocation_context_from_prepared(prepared_model)
        if context is None or context.invocation_id == "":
            raise DynamicAgentProofKnownFailure(PROOF_FAILED_REASON)

        try:
            intent = append_strict_event(
                app_home=self.app_home,
                event_type=PROOF_INTENT_EVENT_TYPE,
                actor_id=self._prepared.selection.agent_plugin_id,
                source=PROOF_EVENT_SOURCE,
                payload={
                    "schema_version": 1,
                    "job_id": self._required_lifecycle().job_id,
                    "run_id": self._required_lifecycle().run_id,
                    "move_id": move.id,
                    "callback_ordinal": callback_ordinal,
                    "child_model_invocation_id": context.invocation_id,
                    "payload_persisted": False,
                    "response_data_persisted": False,
                },
            )
        except TransactionOutcomeUnknownError as exc:
            raise DynamicAgentProofOutcomeUnknown(PROOF_OUTCOME_UNKNOWN_REASON) from exc
        except Exception as exc:
            raise DynamicAgentProofKnownFailure(PROOF_FAILED_REASON) from exc

        controller.revalidate_in_flight(callback_ordinal)
        revalidate_dynamic_agent_operation(
            app_home=self.app_home,
            prepared=self._prepared,
        )
        try:
            started = append_model_started_event(app_home=self.app_home, context=context)
        except TransactionOutcomeUnknownError as exc:
            raise DynamicAgentProofOutcomeUnknown(PROOF_OUTCOME_UNKNOWN_REASON) from exc
        except Exception as exc:
            raise DynamicAgentProofKnownFailure(PROOF_FAILED_REASON) from exc

        self._fault("before_provider", callback_ordinal)

        def pre_handler_check() -> str | None:
            try:
                controller.revalidate_in_flight(callback_ordinal)
                revalidate_dynamic_agent_operation(
                    app_home=self.app_home,
                    prepared=self._prepared,
                )
            except DynamicAgentOperationPreparationDenied as exc:
                return "unavailable" if exc.__cause__ is not None else "authority_denied"
            except Exception:
                return "unavailable"
            return None

        provider_result = _invoke_untyped_prepared_capability_provider(
            prepared_model,
            revalidate=False,
            pre_handler_check=pre_handler_check,
        )
        if provider_result.invocation_state not in _MODEL_TERMINAL_STATES:
            raise DynamicAgentProofKnownFailure(PROOF_FAILED_REASON)
        provider_result, terminal_reason = validate_model_result(provider_result)
        metadata = terminal_metadata_from_result(
            provider_result,
            terminal_reason=terminal_reason,
        )
        try:
            terminal = append_model_terminal_event(
                app_home=self.app_home,
                context=context,
                terminal_state=metadata.terminal_state,
                terminal_reason=metadata.terminal_reason,
                provider_error_type=metadata.provider_error_type,
                provider_error_reason=metadata.provider_error_reason,
                response_error=metadata.response_error,
            )
            trace = append_strict_event(
                app_home=self.app_home,
                event_type=CAPABILITY_INVOCATION_TRACED_EVENT_TYPE,
                actor_id=context.caller_plugin_id,
                source=CAPABILITY_INVOCATION_TRACE_EVENT_SOURCE,
                payload=trace_payload_from_result(provider_result),
            )
        except TransactionOutcomeUnknownError as exc:
            raise DynamicAgentProofOutcomeUnknown(PROOF_OUTCOME_UNKNOWN_REASON) from exc
        except Exception as exc:
            raise DynamicAgentProofKnownFailure(PROOF_FAILED_REASON) from exc

        attempt = DynamicAgentProofChildAttempt(
            move=move,
            child_invocation_id=context.invocation_id,
            intent_event=intent,
            started_event=started,
            terminal_event=terminal,
            trace_event=trace,
            provider_result=provider_result,
        )
        self._attempts.append(attempt)
        self._fault("after_child_before_validation", callback_ordinal)
        self._require_exact_child_attempt(attempt)
        attempt = self._mark_attempt_validated(attempt)
        terminal_move_state = (
            MoveState.COMPLETED
            if provider_result.invocation_state == "succeeded"
            else MoveState.FAILED
        )
        self._relate_and_terminalize_move(
            attempt,
            terminal_move_state=terminal_move_state,
        )
        if terminal_move_state is MoveState.FAILED:
            raise DynamicAgentProofKnownFailure(PROOF_FAILED_REASON)
        return _sanitized_model_result(provider_result)

    def _allocate_move(self, callback_ordinal: int) -> Move:
        lifecycle = self._required_lifecycle()
        move: Move | None = None
        with closing(connect_database(database_path(self.app_home))) as connection:
            runtime_store = SQLiteRuntimeStore(connection)
            events = SQLiteEventStore(connection)
            transactions = SQLiteUnitOfWork(connection)
            runtime = RuntimeService(
                runtime=runtime_store,
                events=events,
                transactions=transactions,
            )
            scope: TransactionScope | None = None
            try:
                with transactions.transaction() as scope:
                    job = runtime_store.get_job(lifecycle.job_id)
                    run = runtime_store.get_run(lifecycle.run_id)
                    if (
                        job is None
                        or run is None
                        or job.state is not JobState.RUNNING
                        or run.state is not RunState.RUNNING
                    ):
                        raise DynamicAgentProofKnownFailure(PROOF_FAILED_REASON)
                    move = runtime.create_move_in_current_transaction(
                        scope=scope,
                        run_id=lifecycle.run_id,
                        move_type=PROOF_MOVE_TYPE,
                        payload={
                            "schema_version": 1,
                            "callback_ordinal": callback_ordinal,
                            "binding_digest": self._prepared.binding_digest,
                            "payload_persisted": False,
                            "response_data_persisted": False,
                        },
                        actor_id=self._prepared.selection.agent_plugin_id,
                    )
                    if move.sequence != callback_ordinal:
                        raise DynamicAgentProofKnownFailure(PROOF_FAILED_REASON)
                    runtime.transition_move_in_current_transaction(
                        scope=scope,
                        move_id=move.id,
                        state=MoveState.RUNNING,
                        actor_id=self._prepared.selection.agent_plugin_id,
                    )
                    self._fault("move_allocation_body", callback_ordinal)
            except TransactionOutcomeUnknownError as exc:
                self._active_move = move
                raise DynamicAgentProofOutcomeUnknown(PROOF_OUTCOME_UNKNOWN_REASON) from exc
            except Exception as exc:
                _require_confirmed_rollback(transactions, scope)
                self._active_move = None
                raise DynamicAgentProofKnownFailure(PROOF_FAILED_REASON) from exc

        if move is None:
            raise DynamicAgentProofKnownFailure(PROOF_FAILED_REASON)
        self._active_move = move
        self._after_commit_fault("move_allocation_after_commit", callback_ordinal)
        try:
            self._readback_fault("move_allocation_readback", callback_ordinal)
            readback = self._read_move(move.id)
            if readback != replace(move, state=MoveState.RUNNING, updated_at=readback.updated_at):
                raise DynamicAgentProofOutcomeUnknown(PROOF_OUTCOME_UNKNOWN_REASON)
        except DynamicAgentProofOutcomeUnknown:
            raise
        except Exception as exc:
            raise DynamicAgentProofOutcomeUnknown(PROOF_OUTCOME_UNKNOWN_REASON) from exc
        return readback

    def _relate_and_terminalize_move(
        self,
        attempt: DynamicAgentProofChildAttempt,
        *,
        terminal_move_state: MoveState,
    ) -> None:
        relation_id: str | None = None
        with closing(connect_database(database_path(self.app_home))) as connection:
            runtime_store = SQLiteRuntimeStore(connection)
            events = SQLiteEventStore(connection)
            relations = SQLiteRelationStore(connection)
            transactions = SQLiteUnitOfWork(connection)
            runtime = RuntimeService(
                runtime=runtime_store,
                events=events,
                transactions=transactions,
            )
            branes = BraneRegistryService(
                branes=SQLiteBraneStore(connection),
                relations=relations,
                events=events,
                transactions=transactions,
            )
            scope: TransactionScope | None = None
            try:
                with transactions.transaction() as scope:
                    move = runtime_store.get_move(attempt.move.id)
                    if move is None or move.state is not MoveState.RUNNING:
                        raise DynamicAgentProofKnownFailure(PROOF_FAILED_REASON)
                    existing = relations.list_relations_for_target_by_types(
                        target_type=RelationTargetType.MOVE.value,
                        target_id=move.id,
                        relation_types=(PROOF_RELATION_TYPE,),
                        limit=2,
                    )
                    if existing:
                        raise DynamicAgentProofKnownFailure(PROOF_FAILED_REASON)
                    relation = branes.create_relation_in_current_transaction(
                        scope=scope,
                        relation_type=PROOF_RELATION_TYPE,
                        participants=_proof_relation_participants(attempt),
                        actor_id=self._prepared.selection.agent_plugin_id,
                    )
                    relation_id = relation.id
                    self._fault("relation_body", move.sequence)
                    runtime.transition_move_in_current_transaction(
                        scope=scope,
                        move_id=move.id,
                        state=terminal_move_state,
                        actor_id=self._prepared.selection.agent_plugin_id,
                    )
                    self._fault("move_transition_body", move.sequence)
            except TransactionOutcomeUnknownError as exc:
                raise DynamicAgentProofOutcomeUnknown(PROOF_OUTCOME_UNKNOWN_REASON) from exc
            except Exception as exc:
                _require_confirmed_rollback(transactions, scope)
                raise DynamicAgentProofKnownFailure(PROOF_FAILED_REASON) from exc

        self._after_commit_fault("relation_after_commit", attempt.move.sequence)
        try:
            self._readback_fault("relation_readback", attempt.move.sequence)
            if relation_id is None:
                raise DynamicAgentProofOutcomeUnknown(PROOF_OUTCOME_UNKNOWN_REASON)
            self._replace_attempt_relation(attempt, relation_id)
            self._require_relation_and_move_readback(
                attempt,
                relation_id=relation_id,
                terminal_move_state=terminal_move_state,
            )
        except DynamicAgentProofOutcomeUnknown:
            raise
        except Exception as exc:
            raise DynamicAgentProofOutcomeUnknown(PROOF_OUTCOME_UNKNOWN_REASON) from exc
        self._active_move = None if terminal_move_state is MoveState.COMPLETED else attempt.move

    def _require_initialized_readback(self) -> None:
        lifecycle = self._required_lifecycle()
        with closing(connect_database(database_path(self.app_home))) as connection:
            runtime = SQLiteRuntimeStore(connection)
            job = runtime.get_job(lifecycle.job_id)
            run = runtime.get_run(lifecycle.run_id)
            moves = runtime.list_moves_for_run(lifecycle.run_id)
        if (
            job is None
            or run is None
            or job.job_type != PROOF_JOB_TYPE
            or job.state is not JobState.RUNNING
            or job.payload != _proof_job_payload(self._prepared)
            or run.job_id != job.id
            or run.state is not RunState.RUNNING
            or moves
        ):
            raise DynamicAgentProofOutcomeUnknown(PROOF_OUTCOME_UNKNOWN_REASON)

    def _require_exact_child_attempt(
        self,
        attempt: DynamicAgentProofChildAttempt,
    ) -> None:
        if not (
            attempt.intent_event.sequence
            < attempt.started_event.sequence
            < attempt.terminal_event.sequence
            < attempt.trace_event.sequence
        ):
            raise DynamicAgentProofKnownFailure(PROOF_FAILED_REASON)
        lifecycle = self._required_lifecycle()
        expected_terminal_event_type = {
            "succeeded": MODEL_INVOCATION_COMPLETED_EVENT_TYPE,
            "provider_failed": MODEL_INVOCATION_FAILED_EVENT_TYPE,
            "response_invalid": MODEL_INVOCATION_RESPONSE_INVALID_EVENT_TYPE,
        }.get(attempt.provider_result.invocation_state)
        expected_terminal_state = {
            "succeeded": "completed",
            "provider_failed": "failed",
            "response_invalid": "response_invalid",
        }.get(attempt.provider_result.invocation_state)
        selection = self._prepared.selection
        expected_authority = {
            "authority_scope_schema_id": self._prepared.model_authority_scope.schema_id,
            "authority_scope_digest": self._prepared.model_authority_scope.digest,
            "provider_class": selection.provider_class,
            "data_egress_class": selection.data_egress_class,
            "connection_type_id": selection.connection_type_id,
        }
        if (
            attempt.intent_event.event_type != PROOF_INTENT_EVENT_TYPE
            or attempt.intent_event.source != PROOF_EVENT_SOURCE
            or attempt.intent_event.actor_id != selection.agent_plugin_id
            or attempt.intent_event.payload
            != {
                "schema_version": 1,
                "job_id": lifecycle.job_id,
                "run_id": lifecycle.run_id,
                "move_id": attempt.move.id,
                "callback_ordinal": attempt.move.sequence,
                "child_model_invocation_id": attempt.child_invocation_id,
                "payload_persisted": False,
                "response_data_persisted": False,
            }
            or attempt.intent_event.payload.get("child_model_invocation_id")
            != attempt.child_invocation_id
            or attempt.started_event.event_type != MODEL_INVOCATION_STARTED_EVENT_TYPE
            or attempt.started_event.source != MODEL_INVOCATION_EVENT_SOURCE
            or attempt.started_event.actor_id != selection.agent_plugin_id
            or attempt.started_event.payload.get("invocation_id") != attempt.child_invocation_id
            or attempt.started_event.payload.get("caller_plugin_id") != selection.agent_plugin_id
            or attempt.started_event.payload.get("capability_name") != MODEL_INFER_CAPABILITY_NAME
            or attempt.started_event.payload.get("selected_provider_id")
            != selection.model_provider_id
            or attempt.started_event.payload.get("selected_provider_plugin_id")
            != selection.model_provider_plugin_id
            or attempt.started_event.payload.get("selected_model_id") != selection.model_id
            or any(
                attempt.started_event.payload.get(key) != value
                for key, value in expected_authority.items()
            )
            or attempt.terminal_event.event_type != expected_terminal_event_type
            or attempt.terminal_event.source != MODEL_INVOCATION_EVENT_SOURCE
            or attempt.terminal_event.actor_id != selection.agent_plugin_id
            or attempt.terminal_event.payload.get("invocation_id") != attempt.child_invocation_id
            or attempt.terminal_event.payload.get("caller_plugin_id") != selection.agent_plugin_id
            or attempt.terminal_event.payload.get("terminal_state") != expected_terminal_state
            or attempt.terminal_event.payload.get("capability_name") != MODEL_INFER_CAPABILITY_NAME
            or attempt.terminal_event.payload.get("selected_provider_id")
            != selection.model_provider_id
            or attempt.terminal_event.payload.get("selected_provider_plugin_id")
            != selection.model_provider_plugin_id
            or attempt.terminal_event.payload.get("selected_model_id") != selection.model_id
            or any(
                attempt.terminal_event.payload.get(key) != value
                for key, value in expected_authority.items()
            )
            or attempt.trace_event.event_type != CAPABILITY_INVOCATION_TRACED_EVENT_TYPE
            or attempt.trace_event.source != CAPABILITY_INVOCATION_TRACE_EVENT_SOURCE
            or attempt.trace_event.actor_id != selection.agent_plugin_id
            or attempt.trace_event.payload.get("invocation_id") != attempt.child_invocation_id
            or attempt.trace_event.payload.get("caller_plugin_id") != selection.agent_plugin_id
            or attempt.trace_event.payload.get("capability_name") != MODEL_INFER_CAPABILITY_NAME
            or attempt.trace_event.payload.get("selected_capability_name")
            != MODEL_INFER_CAPABILITY_NAME
            or attempt.trace_event.payload.get("selected_provider_id")
            != selection.model_provider_id
            or attempt.trace_event.payload.get("selected_provider_plugin_id")
            != selection.model_provider_plugin_id
            or attempt.trace_event.payload.get("selected_risk_class") != RiskClass.HIGH.value
            or attempt.trace_event.payload.get("invocation_state")
            != attempt.provider_result.invocation_state
            or attempt.trace_event.payload.get("invocation_reason")
            != attempt.provider_result.invocation_reason
            or any(
                event.payload.get("payload_persisted", False) is not False
                or event.payload.get("response_data_persisted", False) is not False
                for event in (
                    attempt.intent_event,
                    attempt.started_event,
                    attempt.terminal_event,
                    attempt.trace_event,
                )
            )
        ):
            raise DynamicAgentProofKnownFailure(PROOF_FAILED_REASON)
        with closing(connect_database(database_path(self.app_home))) as connection:
            events = SQLiteEventStore(connection)
            event_types = (
                PROOF_INTENT_EVENT_TYPE,
                MODEL_INVOCATION_STARTED_EVENT_TYPE,
                MODEL_INVOCATION_COMPLETED_EVENT_TYPE,
                MODEL_INVOCATION_FAILED_EVENT_TYPE,
                MODEL_INVOCATION_RESPONSE_INVALID_EVENT_TYPE,
                CAPABILITY_INVOCATION_TRACED_EVENT_TYPE,
            )
            candidates = events.list_events_by_type(event_types=event_types)
            exact = {
                attempt.intent_event.id: attempt.intent_event,
                attempt.started_event.id: attempt.started_event,
                attempt.terminal_event.id: attempt.terminal_event,
                attempt.trace_event.id: attempt.trace_event,
            }
            if any(events.get_event(event_id) != event for event_id, event in exact.items()):
                raise DynamicAgentProofKnownFailure(PROOF_FAILED_REASON)
        intents = tuple(
            event
            for event in candidates
            if event.event_type == PROOF_INTENT_EVENT_TYPE
            and event.payload.get("child_model_invocation_id") == attempt.child_invocation_id
        )
        started = tuple(
            event
            for event in candidates
            if event.event_type == MODEL_INVOCATION_STARTED_EVENT_TYPE
            and event.payload.get("invocation_id") == attempt.child_invocation_id
        )
        terminal = tuple(
            event
            for event in candidates
            if event.event_type
            in {
                MODEL_INVOCATION_COMPLETED_EVENT_TYPE,
                MODEL_INVOCATION_FAILED_EVENT_TYPE,
                MODEL_INVOCATION_RESPONSE_INVALID_EVENT_TYPE,
            }
            and event.payload.get("invocation_id") == attempt.child_invocation_id
        )
        traces = tuple(
            event
            for event in candidates
            if event.event_type == CAPABILITY_INVOCATION_TRACED_EVENT_TYPE
            and event.payload.get("invocation_id") == attempt.child_invocation_id
        )
        if (
            intents != (attempt.intent_event,)
            or started != (attempt.started_event,)
            or terminal != (attempt.terminal_event,)
            or traces != (attempt.trace_event,)
        ):
            raise DynamicAgentProofKnownFailure(PROOF_FAILED_REASON)

    def _require_relation_and_move_readback(
        self,
        attempt: DynamicAgentProofChildAttempt,
        *,
        relation_id: str,
        terminal_move_state: MoveState,
    ) -> None:
        with closing(connect_database(database_path(self.app_home))) as connection:
            runtime = SQLiteRuntimeStore(connection)
            relations = SQLiteRelationStore(connection)
            move = runtime.get_move(attempt.move.id)
            relation = relations.get_relation(relation_id)
            cardinality = relations.list_relations_for_target_by_types(
                target_type=RelationTargetType.MOVE.value,
                target_id=attempt.move.id,
                relation_types=(PROOF_RELATION_TYPE,),
                limit=2,
            )
        if (
            move is None
            or move.state is not terminal_move_state
            or relation is None
            or relation.relation_type != PROOF_RELATION_TYPE
            or relation.participants != _proof_relation_participants(attempt)
            or cardinality != (relation,)
        ):
            raise DynamicAgentProofOutcomeUnknown(PROOF_OUTCOME_UNKNOWN_REASON)

    def _require_completed_prefix(self) -> None:
        moves = self._read_moves()
        if tuple(move.sequence for move in moves) != tuple(range(1, len(moves) + 1)):
            raise DynamicAgentProofKnownFailure(PROOF_FAILED_REASON)
        if any(move.state is not MoveState.COMPLETED for move in moves):
            raise DynamicAgentProofKnownFailure(PROOF_FAILED_REASON)
        if len(moves) != len(self._attempts):
            raise DynamicAgentProofKnownFailure(PROOF_FAILED_REASON)
        for move, attempt in zip(moves, self._attempts, strict=True):
            if move.id != attempt.move.id or not attempt.validated or attempt.relation_id is None:
                raise DynamicAgentProofKnownFailure(PROOF_FAILED_REASON)
            self._require_exact_child_attempt(attempt)
            self._require_relation_and_move_readback(
                attempt,
                relation_id=attempt.relation_id,
                terminal_move_state=MoveState.COMPLETED,
            )

    def _require_failure_prefix(self) -> None:
        moves = self._read_moves()
        if tuple(move.sequence for move in moves) != tuple(range(1, len(moves) + 1)):
            raise DynamicAgentProofKnownFailure(PROOF_FAILED_REASON)
        non_completed = tuple(move for move in moves if move.state is not MoveState.COMPLETED)
        if len(non_completed) > 1 or (non_completed and non_completed[0] != moves[-1]):
            raise DynamicAgentProofKnownFailure(PROOF_FAILED_REASON)
        attempts_by_move = {attempt.move.id: attempt for attempt in self._attempts}
        if len(attempts_by_move) != len(self._attempts):
            raise DynamicAgentProofKnownFailure(PROOF_FAILED_REASON)
        for move in moves:
            attempt = attempts_by_move.get(move.id)
            if move.state is MoveState.COMPLETED:
                if attempt is None or not attempt.validated or attempt.relation_id is None:
                    raise DynamicAgentProofKnownFailure(PROOF_FAILED_REASON)
                self._require_exact_child_attempt(attempt)
                self._require_relation_and_move_readback(
                    attempt,
                    relation_id=attempt.relation_id,
                    terminal_move_state=MoveState.COMPLETED,
                )
            elif attempt is not None and attempt.validated:
                self._require_exact_child_attempt(attempt)
                if move.state is MoveState.FAILED:
                    if attempt.relation_id is None:
                        raise DynamicAgentProofKnownFailure(PROOF_FAILED_REASON)
                    self._require_relation_and_move_readback(
                        attempt,
                        relation_id=attempt.relation_id,
                        terminal_move_state=MoveState.FAILED,
                    )

    def _require_terminal_readback(
        self,
        *,
        job_state: JobState,
        run_state: RunState,
        closure_event_type: str,
    ) -> None:
        lifecycle = self._required_lifecycle()
        with closing(connect_database(database_path(self.app_home))) as connection:
            runtime = SQLiteRuntimeStore(connection)
            events = SQLiteEventStore(connection)
            job = runtime.get_job(lifecycle.job_id)
            run = runtime.get_run(lifecycle.run_id)
            closures = tuple(
                event
                for event in events.list_events_by_type(event_types=(closure_event_type,))
                if event.payload.get("job_id") == lifecycle.job_id
                and event.payload.get("run_id") == lifecycle.run_id
            )
            opposite_event_type = (
                PROOF_FAILURE_EVENT_TYPE
                if closure_event_type == PROOF_COMPLETION_EVENT_TYPE
                else PROOF_COMPLETION_EVENT_TYPE
            )
            opposite_closures = tuple(
                event
                for event in events.list_events_by_type(event_types=(opposite_event_type,))
                if event.payload.get("job_id") == lifecycle.job_id
                and event.payload.get("run_id") == lifecycle.run_id
            )
        expected_reason = (
            PROOF_COMPLETED_REASON
            if closure_event_type == PROOF_COMPLETION_EVENT_TYPE
            else PROOF_FAILED_REASON
        )
        if (
            job is None
            or run is None
            or job.job_type != PROOF_JOB_TYPE
            or job.state is not job_state
            or run.job_id != job.id
            or run.state is not run_state
            or len(closures) != 1
            or opposite_closures
            or closures[0].event_type != closure_event_type
            or closures[0].source != PROOF_EVENT_SOURCE
            or closures[0].payload != _proof_closure_payload(lifecycle, reason=expected_reason)
        ):
            raise DynamicAgentProofOutcomeUnknown(PROOF_OUTCOME_UNKNOWN_REASON)

    def _read_move(self, move_id: str) -> Move:
        with closing(connect_database(database_path(self.app_home))) as connection:
            move = SQLiteRuntimeStore(connection).get_move(move_id)
        if move is None:
            raise DynamicAgentProofOutcomeUnknown(PROOF_OUTCOME_UNKNOWN_REASON)
        return move

    def _read_moves(self) -> tuple[Move, ...]:
        lifecycle = self._required_lifecycle()
        with closing(connect_database(database_path(self.app_home))) as connection:
            return SQLiteRuntimeStore(connection).list_moves_for_run(lifecycle.run_id)

    def _required_lifecycle(self) -> DynamicAgentProofLifecycle:
        if self.lifecycle is None:
            raise DynamicAgentProofKnownFailure(PROOF_UNAVAILABLE_REASON)
        return self.lifecycle

    def _required_controller(self) -> DynamicAgentCallbackController:
        if self._controller is None:
            raise DynamicAgentProofKnownFailure(PROOF_UNAVAILABLE_REASON)
        return self._controller

    def _attempt_for_move(
        self,
        move: Move | None,
    ) -> DynamicAgentProofChildAttempt | None:
        if move is None:
            return None
        matches = tuple(attempt for attempt in self._attempts if attempt.move.id == move.id)
        return matches[0] if len(matches) == 1 else None

    def _replace_attempt_relation(
        self,
        attempt: DynamicAgentProofChildAttempt,
        relation_id: str,
    ) -> None:
        replacement = replace(attempt, relation_id=relation_id)
        for index, candidate in enumerate(self._attempts):
            if candidate is attempt:
                self._attempts[index] = replacement
                return
        raise DynamicAgentProofKnownFailure(PROOF_FAILED_REASON)

    def _mark_attempt_validated(
        self,
        attempt: DynamicAgentProofChildAttempt,
    ) -> DynamicAgentProofChildAttempt:
        replacement = replace(attempt, validated=True)
        for index, candidate in enumerate(self._attempts):
            if candidate is attempt:
                self._attempts[index] = replacement
                return replacement
        raise DynamicAgentProofKnownFailure(PROOF_FAILED_REASON)

    def _fault(self, stage: str, callback_ordinal: int | None) -> None:
        if self._fault_hook is not None:
            self._fault_hook(stage, callback_ordinal)

    def _after_commit_fault(self, stage: str, callback_ordinal: int | None) -> None:
        try:
            self._fault(stage, callback_ordinal)
        except Exception as exc:
            raise DynamicAgentProofOutcomeUnknown(PROOF_OUTCOME_UNKNOWN_REASON) from exc

    def _readback_fault(self, stage: str, callback_ordinal: int | None) -> None:
        try:
            self._fault(stage, callback_ordinal)
        except Exception as exc:
            raise DynamicAgentProofOutcomeUnknown(PROOF_OUTCOME_UNKNOWN_REASON) from exc


def invoke_dynamic_agent_callback_proof(
    fixture: DynamicAgentPreparationFixture,
    *,
    agent_handler: Callable[[Any, DynamicAgentProofContext], Any],
    request: Any = None,
    prepared: PreparedDynamicAgentOperation | None = None,
    fault_hook: DynamicAgentProofFaultHook | None = None,
) -> DynamicAgentProofInvocationResult:
    """Run one explicit, test-only dynamic callback proof operation."""

    app_home = fixture.app_home
    try:
        if not callable(agent_handler):
            raise DynamicAgentOperationPreparationDenied(PREPARATION_DENIED_REASON)
        operation = prepared or prepare_fixture_operation(fixture)
        revalidate_dynamic_agent_operation(app_home=app_home, prepared=operation)
    except Exception:
        return DynamicAgentProofInvocationResult(
            app_home=app_home,
            invocation_state="admission_denied",
            invocation_reason=PROOF_ADMISSION_DENIED_REASON,
            job_id=None,
            run_id=None,
            move_ids=(),
            completed_move_count=0,
        )

    host = DynamicAgentProofHost(
        app_home=app_home,
        prepared=operation,
        fault_hook=fault_hook,
    )
    try:
        host.initialize()
    except DynamicAgentProofOutcomeUnknown:
        return host.result(state="outcome_unknown", reason=PROOF_OUTCOME_UNKNOWN_REASON)
    except Exception:
        return host.result(state="unavailable", reason=PROOF_UNAVAILABLE_REASON)

    controller = DynamicAgentCallbackController(host.host_callback)
    host.bind_controller(controller)
    context = DynamicAgentProofContext(controller)
    handler_failed = False
    final_result: Any = None
    try:
        final_result = agent_handler(request, context)
    except Exception:
        handler_failed = True
    snapshot = controller.freeze_and_revoke()

    if host.fatal_state == "outcome_unknown":
        return host.result(state="outcome_unknown", reason=PROOF_OUTCOME_UNKNOWN_REASON)
    fatal_result = any(result.fatal for result in snapshot.results)
    valid_final_result = (
        isinstance(final_result, Mapping)
        and set(final_result) == {"status"}
        and final_result.get("status") == "completed"
    )
    if (
        handler_failed
        or snapshot.poisoned
        or fatal_result
        or snapshot.callback_attempt_count != snapshot.callback_completed_count
        or not valid_final_result
    ):
        try:
            host.finalize_failure()
        except DynamicAgentProofOutcomeUnknown:
            return host.result(state="outcome_unknown", reason=PROOF_OUTCOME_UNKNOWN_REASON)
        return host.result(state="failed", reason=PROOF_FAILED_REASON)

    try:
        host.finalize_success()
    except DynamicAgentProofOutcomeUnknown:
        return host.result(state="outcome_unknown", reason=PROOF_OUTCOME_UNKNOWN_REASON)
    except DynamicAgentProofKnownFailure:
        try:
            host.finalize_failure()
        except DynamicAgentProofOutcomeUnknown:
            return host.result(state="outcome_unknown", reason=PROOF_OUTCOME_UNKNOWN_REASON)
        return host.result(state="failed", reason=PROOF_FAILED_REASON)
    except Exception:
        try:
            host.finalize_failure()
        except DynamicAgentProofOutcomeUnknown:
            return host.result(state="outcome_unknown", reason=PROOF_OUTCOME_UNKNOWN_REASON)
        return host.result(state="failed", reason=PROOF_FAILED_REASON)
    return host.result(state="completed", reason=PROOF_COMPLETED_REASON)


def _proof_job_payload(prepared: PreparedDynamicAgentOperation) -> Mapping[str, Any]:
    return {
        "schema_version": 1,
        "caller_plugin_id": prepared.selection.caller_plugin_id,
        "agent_plugin_id": prepared.selection.agent_plugin_id,
        "model_provider_id": prepared.selection.model_provider_id,
        "model_provider_plugin_id": prepared.selection.model_provider_plugin_id,
        "model_id": prepared.selection.model_id,
        "steward_plugin_id": prepared.selection.steward_plugin_id,
        "contract_id": prepared.selection.contract_id,
        "contract_digest": prepared.selection.contract_digest,
        "agent_manifest_digest": prepared.selection.agent_manifest_digest,
        "model_provider_manifest_digest": (prepared.selection.model_provider_manifest_digest),
        "model_provider_runtime_artifact_revision": (
            prepared.selection.model_provider_runtime_artifact_revision
        ),
        "provider_class": prepared.selection.provider_class,
        "data_egress_class": prepared.selection.data_egress_class,
        "connection_type_id": prepared.selection.connection_type_id,
        "binding_digest": prepared.binding_digest,
        "operation_authority_scope_schema_id": (
            prepared.authority_requirements.caller_operation_grant.authority_scope_schema_id
        ),
        "operation_authority_scope_digest": (
            prepared.authority_requirements.caller_operation_grant.authority_scope_digest
        ),
        "model_authority_scope_schema_id": prepared.model_authority_scope.schema_id,
        "model_authority_scope_digest": prepared.model_authority_scope.digest,
        "payload_persisted": False,
        "response_data_persisted": False,
    }


def _proof_closure_payload(
    lifecycle: DynamicAgentProofLifecycle,
    *,
    reason: str,
) -> Mapping[str, Any]:
    return {
        "schema_version": 1,
        "job_id": lifecycle.job_id,
        "run_id": lifecycle.run_id,
        "reason": reason,
        "payload_persisted": False,
        "response_data_persisted": False,
    }


def _bound_model_request_payload(payload: Any, *, model_id: str) -> Mapping[str, Any]:
    if not isinstance(payload, Mapping):
        raise DynamicAgentProofKnownFailure(PROOF_FAILED_REASON)
    if "model" in payload:
        raise DynamicAgentProofKnownFailure(PROOF_FAILED_REASON)
    request_payload = dict(payload)
    request_payload["model"] = {"requested_model_id": model_id}
    return request_payload


def _sanitized_model_result(provider_result: Any) -> Mapping[str, Any]:
    response_envelope = provider_result.response_envelope
    if provider_result.invocation_state != "succeeded" or response_envelope is None:
        raise DynamicAgentProofKnownFailure(PROOF_FAILED_REASON)
    response = ModelInferenceResponse.from_payload(response_envelope.data)
    return freeze_json_like(
        {
            "status": "succeeded",
            "output": tuple(response.text_outputs),
            "stop_reason": response.payload.get("stop_reason"),
        }
    )


def _proof_relation_participants(
    attempt: DynamicAgentProofChildAttempt,
) -> tuple[RelationParticipant, ...]:
    return (
        RelationParticipant(
            role="move",
            target_type=RelationTargetType.MOVE,
            target_id=attempt.move.id,
            position=1,
        ),
        RelationParticipant(
            role="intent",
            target_type=RelationTargetType.EVENT,
            target_id=attempt.intent_event.id,
            position=2,
        ),
        RelationParticipant(
            role="started",
            target_type=RelationTargetType.EVENT,
            target_id=attempt.started_event.id,
            position=3,
        ),
        RelationParticipant(
            role="terminal",
            target_type=RelationTargetType.EVENT,
            target_id=attempt.terminal_event.id,
            position=4,
        ),
        RelationParticipant(
            role="trace",
            target_type=RelationTargetType.EVENT,
            target_id=attempt.trace_event.id,
            position=5,
        ),
    )


def _require_confirmed_rollback(
    transactions: SQLiteUnitOfWork,
    scope: TransactionScope | None,
) -> None:
    try:
        transactions.require_rolled_back(scope)
    except TransactionScopeError as exc:
        raise DynamicAgentProofOutcomeUnknown(PROOF_OUTCOME_UNKNOWN_REASON) from exc
