from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping as MappingABC
from contextlib import closing
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

from branespace.app.runtime.plugins.sources import discover_source_plugins
from branespace.app.services.extensions.runtime.loading.dtos import (
    ActivatedPluginManifestDigest,
    ModelInferenceProviderAuthorityDescriptor,
    ProviderContractSidecarResult,
    ProviderHandlerReference,
)
from branespace.app.services.extensions.runtime.loading.queries import PluginRuntimeLoadingResult
from branespace.data_layer.sqlite.database.manager import (
    connect_database,
    database_path,
)
from branespace.data_layer.sqlite.governance.permissions.scoped_store import (
    SQLiteScopedPermissionGrantStore,
    read_scoped_permission_grant_snapshot,
)
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.kernel.domain.capabilities.contract_declarations import (
    CapabilityContractPackage,
    CapabilityContractSchema,
    CapabilityContractSemanticProfile,
)
from branespace.kernel.domain.capabilities.contract_manifests import (
    capability_contract_digest,
    capability_contract_schema_digest,
    capability_semantic_profile_digest,
)
from branespace.kernel.domain.capabilities.contract_primitives import (
    CapabilityContractReferenceDirection,
    CapabilityContractSchemaRole,
)
from branespace.kernel.domain.governance.permissions import RiskClass
from branespace.kernel.domain.governance.scoped_permissions import (
    ScopedPermissionGrant,
    ScopedPermissionGrantRecord,
    ScopedPermissionGrantStatus,
    scoped_authority_scope_digest,
)
from branespace.kernel.domain.models.model_inference import (
    MODEL_INFER_CAPABILITY_NAME,
)
from branespace.kernel.domain.models.model_inference_authority import (
    MODEL_INFER_AUTHORITY_SCOPE_SCHEMA_ID,
    ModelInferenceAuthorityScope,
)
from branespace.kernel.domain.substrate.json_values import (
    freeze_json_like,
    to_json_compatible,
)
from branespace.kernel.services.capabilities.registry import (
    ActiveCapabilityProviderDescriptor,
)
from branespace.kernel.services.extensions.plugins.activation import manifest_contract_digest
from branespace.kernel.services.extensions.plugins.capability_contract_catalog import (
    DeclaredCapabilityContractCatalog,
    DeclaredCapabilityContractPackage,
    DeclaredCapabilityContractReference,
)
from branespace.kernel.services.permissions.scoped_grants import ScopedPermissionGrantService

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


def _exact_one(values) -> Any:
    snapshot = tuple(values)
    if len(snapshot) != 1:
        raise DynamicAgentOperationPreparationDenied(PREPARATION_DENIED_REASON)
    return snapshot[0]


def _required_text(value: str) -> str:
    if not isinstance(value, str) or not value or value != value.strip():
        raise DynamicAgentOperationPreparationDenied(PREPARATION_DENIED_REASON)
    return value
