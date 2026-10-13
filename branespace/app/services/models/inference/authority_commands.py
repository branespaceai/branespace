from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, field
from pathlib import Path

from branespace.app.services.extensions.runtime import (
    ModelInferenceProviderAuthorityDescriptor,
    PluginRuntimeLoadingResult,
    load_plugin_runtime_providers,
    runtime_admission_unavailable_reason,
)
from branespace.app.services.governance.permissions.storage import runtime_authority_transaction
from branespace.bootstrap.home.paths import resolve_home
from branespace.kernel.domain.extensions.preparation_changes import (
    ProfilePreparationChangesUnavailable,
)
from branespace.kernel.domain.governance.commands import (
    LOCAL_CLI_COMMAND_ORIGIN,
    CommandDescriptor,
    CommandRequest,
    CommandValidationError,
)
from branespace.kernel.domain.governance.permissions import PermissionValidationError
from branespace.kernel.domain.governance.scoped_permissions import (
    ScopedPermissionGrantStatus,
    ScopedPermissionValidationError,
)
from branespace.kernel.domain.models.model_inference import MODEL_INFER_CAPABILITY_NAME
from branespace.kernel.domain.models.model_inference_authority import (
    ModelInferenceAuthorityScope,
    ModelInferenceAuthorityValidationError,
)
from branespace.kernel.domain.substrate.storage import CoreHistoryAdmission, CoreStorageUnavailable
from branespace.kernel.ports.agents.conversation_storage import (
    ConversationStorageError,
)
from branespace.kernel.ports.extensions.configuration import PluginConfigurationStorageError
from branespace.kernel.ports.extensions.runtime_storage import PluginRuntimeStorageProvider
from branespace.kernel.ports.governance.permissions import ScopedPermissionGrantReadError
from branespace.kernel.ports.substrate.transactions import (
    TransactionError,
    TransactionOutcomeUnknownError,
)
from branespace.kernel.services.capabilities.registry import (
    ActiveCapabilityProviderDescriptor,
)
from branespace.kernel.services.commands import CommandPolicy, CommandPolicyDenied
from branespace.kernel.services.permissions.scoped_grants import (
    ScopedPermissionGrantService,
)

from .dtos import ModelInferenceAuthorityCommandResult

MODEL_INFERENCE_AUTHORITY_GRANT_COMMAND = "kernel.model_inference.authority.grant"
MODEL_INFERENCE_AUTHORITY_REVOKE_COMMAND = "kernel.model_inference.authority.revoke"

CALLER_INACTIVE_REASON = "caller plugin is not active for model inference authority."
CALLER_CAPABILITY_MISSING_REASON = "caller plugin does not require model.infer."
PROVIDER_UNAVAILABLE_REASON = "model provider is not active for model.infer."
PROVIDER_AUTHORITY_MISSING_REASON = "model provider does not declare model inference authority."

MODEL_INFERENCE_AUTHORITY_COMMAND_POLICY = CommandPolicy(
    descriptors=(
        CommandDescriptor(
            name=MODEL_INFERENCE_AUTHORITY_GRANT_COMMAND,
            allowed_origins=(LOCAL_CLI_COMMAND_ORIGIN,),
        ),
        CommandDescriptor(
            name=MODEL_INFERENCE_AUTHORITY_REVOKE_COMMAND,
            allowed_origins=(LOCAL_CLI_COMMAND_ORIGIN,),
        ),
    )
)


class ModelInferenceAuthorityCommandError(RuntimeError):
    """Raised when model authority grant/revoke cannot be attempted."""


class ModelInferenceAuthorityOutcomeUnknown(ModelInferenceAuthorityCommandError):
    """The authority command's durable transaction outcome was not confirmed."""


@dataclass(frozen=True)
class DerivedModelInferenceAuthority:
    app_home: Path
    caller_plugin_id: str
    provider_descriptor: ActiveCapabilityProviderDescriptor
    authority: ModelInferenceProviderAuthorityDescriptor
    model_id: str
    scope: ModelInferenceAuthorityScope
    runtime: PluginRuntimeLoadingResult = field(repr=False)
    storage_provider: PluginRuntimeStorageProvider = field(repr=False)


def grant_model_inference_authority(
    *,
    home: Path | None,
    caller_plugin_id: str,
    provider_id: str,
    model_id: str,
    command_origin: str | None,
    plugin_source_roots: Iterable[Path] = (),
    actor_id: str | None = None,
    storage_provider: PluginRuntimeStorageProvider,
    expected_history: CoreHistoryAdmission | None = None,
) -> ModelInferenceAuthorityCommandResult:
    require_model_authority_command_allowed(
        MODEL_INFERENCE_AUTHORITY_GRANT_COMMAND,
        command_origin,
        actor_id,
    )
    derived = derive_model_inference_authority(
        home=home,
        caller_plugin_id=caller_plugin_id,
        provider_id=provider_id,
        model_id=model_id,
        plugin_source_roots=plugin_source_roots,
        storage_provider=storage_provider,
        expected_history=expected_history,
    )

    try:
        with runtime_authority_transaction(
            home=derived.app_home,
            runtime_loading_result=derived.runtime,
            storage_provider=derived.storage_provider,
        ) as (session, scope):
            _require_caller_admitted(derived)
            grant_store = session.scoped_permissions
            existing, _ = grant_store.get_current_with_event_revision(
                caller_plugin_id=derived.caller_plugin_id,
                capability_name=MODEL_INFER_CAPABILITY_NAME,
                risk_class=derived.provider_descriptor.risk_class,
                authority_scope_schema_id=derived.scope.schema_id,
                authority_scope_digest=derived.scope.digest,
            )
            already_granted = (
                existing is not None and existing.status is ScopedPermissionGrantStatus.ACTIVE
            )
            reactivated = (
                existing is not None and existing.status is ScopedPermissionGrantStatus.REVOKED
            )
            record = ScopedPermissionGrantService(
                grants=grant_store,
                events=session.events,
                transactions=session.transactions,
            ).grant_in_current_transaction(
                scope=scope,
                caller_plugin_id=derived.caller_plugin_id,
                capability_name=MODEL_INFER_CAPABILITY_NAME,
                risk_class=derived.provider_descriptor.risk_class,
                authority_scope_schema_id=derived.scope.schema_id,
                authority_scope=derived.scope.payload,
                authority_scope_digest=derived.scope.digest,
                actor_id=actor_id,
            )
    except TransactionOutcomeUnknownError:
        raise ModelInferenceAuthorityOutcomeUnknown(
            "model authority command outcome is unknown."
        ) from None
    except (PermissionValidationError, ScopedPermissionValidationError) as exc:
        raise ModelInferenceAuthorityCommandError(str(exc)) from exc
    except (
        CoreStorageUnavailable,
        ConversationStorageError,
        ProfilePreparationChangesUnavailable,
        ScopedPermissionGrantReadError,
        TransactionError,
    ):
        raise ModelInferenceAuthorityCommandError(
            "Model inference authority storage or runtime is unavailable."
        ) from None

    return result_from_derived_authority(
        derived=derived,
        operation="grant",
        status=record.status.value,
        already_granted=already_granted,
        reactivated=reactivated,
    )


def revoke_model_inference_authority(
    *,
    home: Path | None,
    caller_plugin_id: str,
    provider_id: str,
    model_id: str,
    command_origin: str | None,
    plugin_source_roots: Iterable[Path] = (),
    actor_id: str | None = None,
    storage_provider: PluginRuntimeStorageProvider,
    expected_history: CoreHistoryAdmission | None = None,
) -> ModelInferenceAuthorityCommandResult:
    require_model_authority_command_allowed(
        MODEL_INFERENCE_AUTHORITY_REVOKE_COMMAND,
        command_origin,
        actor_id,
    )
    derived = derive_model_inference_authority(
        home=home,
        caller_plugin_id=caller_plugin_id,
        provider_id=provider_id,
        model_id=model_id,
        plugin_source_roots=plugin_source_roots,
        storage_provider=storage_provider,
        expected_history=expected_history,
    )

    try:
        with runtime_authority_transaction(
            home=derived.app_home,
            runtime_loading_result=derived.runtime,
            storage_provider=derived.storage_provider,
        ) as (session, scope):
            _require_caller_admitted(derived)
            session.scoped_permissions.get_current_with_event_revision(
                caller_plugin_id=derived.caller_plugin_id,
                capability_name=MODEL_INFER_CAPABILITY_NAME,
                risk_class=derived.provider_descriptor.risk_class,
                authority_scope_schema_id=derived.scope.schema_id,
                authority_scope_digest=derived.scope.digest,
            )
            result = ScopedPermissionGrantService(
                grants=session.scoped_permissions,
                events=session.events,
                transactions=session.transactions,
            ).revoke_in_current_transaction(
                scope=scope,
                caller_plugin_id=derived.caller_plugin_id,
                capability_name=MODEL_INFER_CAPABILITY_NAME,
                risk_class=derived.provider_descriptor.risk_class,
                authority_scope_schema_id=derived.scope.schema_id,
                authority_scope_digest=derived.scope.digest,
                actor_id=actor_id,
            )
    except TransactionOutcomeUnknownError:
        raise ModelInferenceAuthorityOutcomeUnknown(
            "model authority command outcome is unknown."
        ) from None
    except (PermissionValidationError, ScopedPermissionValidationError) as exc:
        raise ModelInferenceAuthorityCommandError(str(exc)) from exc
    except (
        CoreStorageUnavailable,
        ConversationStorageError,
        ProfilePreparationChangesUnavailable,
        ScopedPermissionGrantReadError,
        TransactionError,
    ):
        raise ModelInferenceAuthorityCommandError(
            "Model inference authority storage or runtime is unavailable."
        ) from None

    status = (
        result.record.status.value
        if result.record is not None
        else ScopedPermissionGrantStatus.REVOKED.value
    )
    return result_from_derived_authority(
        derived=derived,
        operation="revoke",
        status=status,
        grant_found=result.grant_found,
        already_revoked=result.already_revoked,
    )


def inspect_model_inference_authority(**arguments):
    """Inspect one exact derived scope using its selected current runtime."""
    derived = derive_model_inference_authority(**arguments)
    with runtime_authority_transaction(
        home=derived.app_home,
        runtime_loading_result=derived.runtime,
        storage_provider=derived.storage_provider,
    ) as (session, scope):
        _require_caller_admitted(derived)
        record, _ = session.scoped_permissions.get_current_with_event_revision(
            caller_plugin_id=derived.caller_plugin_id,
            capability_name=MODEL_INFER_CAPABILITY_NAME,
            risk_class=derived.provider_descriptor.risk_class,
            authority_scope_schema_id=derived.scope.schema_id,
            authority_scope_digest=derived.scope.digest,
        )
    return result_from_derived_authority(
        derived=derived,
        operation="inspect",
        status="absent" if record is None else record.status.value,
        already_granted=record is not None and record.status is ScopedPermissionGrantStatus.ACTIVE,
        reactivated=False,
        grant_found=record is not None,
    )


def require_model_authority_command_allowed(
    command_name: str,
    command_origin: str | None,
    actor_id: str | None,
) -> None:
    try:
        MODEL_INFERENCE_AUTHORITY_COMMAND_POLICY.require_allowed(
            CommandRequest(command_name=command_name, origin=command_origin, actor_id=actor_id)
        )
    except (CommandValidationError, CommandPolicyDenied) as exc:
        raise ModelInferenceAuthorityCommandError(str(exc)) from exc


def derive_model_inference_authority(
    *,
    home: Path | None,
    caller_plugin_id: str,
    provider_id: str,
    model_id: str,
    plugin_source_roots: Iterable[Path],
    storage_provider: PluginRuntimeStorageProvider,
    expected_history: CoreHistoryAdmission | None = None,
) -> DerivedModelInferenceAuthority:
    if storage_provider is None:
        raise TypeError("Authority commands require startup-supplied storage.")
    app_home = resolve_home(home)
    provider = storage_provider
    try:
        runtime = load_plugin_runtime_providers(
            home=app_home,
            plugin_source_roots=plugin_source_roots,
            storage_provider=provider,
            expected_history=expected_history,
        )
    except CoreStorageUnavailable, ConversationStorageError, PluginConfigurationStorageError:
        raise ModelInferenceAuthorityCommandError(
            "selected model authority storage is unavailable."
        ) from None
    runtime_unavailable_reason = runtime_admission_unavailable_reason(
        runtime,
        caller_plugin_id=caller_plugin_id,
    )
    if runtime_unavailable_reason is not None:
        raise ModelInferenceAuthorityCommandError(runtime_unavailable_reason)
    registry = runtime.active_capabilities
    if not registry.has_plugin(caller_plugin_id):
        raise ModelInferenceAuthorityCommandError(CALLER_INACTIVE_REASON)
    if not registry.plugin_requires(caller_plugin_id, MODEL_INFER_CAPABILITY_NAME):
        raise ModelInferenceAuthorityCommandError(CALLER_CAPABILITY_MISSING_REASON)

    provider_descriptor = next(
        (
            descriptor
            for descriptor in registry.descriptors_for(MODEL_INFER_CAPABILITY_NAME)
            if descriptor.provider_id == provider_id
        ),
        None,
    )
    if provider_descriptor is None:
        raise ModelInferenceAuthorityCommandError(PROVIDER_UNAVAILABLE_REASON)

    authority = next(
        (
            descriptor
            for descriptor in runtime.model_inference_authorities
            if descriptor.provider_id == provider_descriptor.provider_id
            and descriptor.provider_plugin_id == provider_descriptor.provider_plugin_id
        ),
        None,
    )
    if authority is None:
        raise ModelInferenceAuthorityCommandError(PROVIDER_AUTHORITY_MISSING_REASON)

    try:
        scope = ModelInferenceAuthorityScope.from_parts(
            provider_id=provider_descriptor.provider_id,
            provider_plugin_id=provider_descriptor.provider_plugin_id,
            provider_class=authority.provider_class,
            model_id=model_id,
            data_egress_class=authority.data_egress_class,
            connection_type_id=authority.connection_type_id,
        )
    except ModelInferenceAuthorityValidationError as exc:
        raise ModelInferenceAuthorityCommandError(str(exc)) from exc

    return DerivedModelInferenceAuthority(
        app_home=app_home,
        caller_plugin_id=caller_plugin_id,
        provider_descriptor=provider_descriptor,
        authority=authority,
        model_id=model_id,
        scope=scope,
        runtime=runtime,
        storage_provider=provider,
    )


def _require_caller_admitted(derived):
    if (
        runtime_admission_unavailable_reason(
            derived.runtime, caller_plugin_id=derived.caller_plugin_id
        )
        is not None
    ):
        raise ModelInferenceAuthorityCommandError("model authority runtime is no longer current.")


def result_from_derived_authority(
    *,
    derived: DerivedModelInferenceAuthority,
    operation: str,
    status: str,
    already_granted: bool = False,
    reactivated: bool = False,
    grant_found: bool = False,
    already_revoked: bool = False,
) -> ModelInferenceAuthorityCommandResult:
    return ModelInferenceAuthorityCommandResult(
        app_home=derived.app_home,
        operation=operation,
        caller_plugin_id=derived.caller_plugin_id,
        capability_name=MODEL_INFER_CAPABILITY_NAME,
        risk_class=derived.provider_descriptor.risk_class.value,
        provider_id=derived.provider_descriptor.provider_id,
        provider_plugin_id=derived.provider_descriptor.provider_plugin_id,
        provider_class=derived.authority.provider_class,
        model_id=derived.model_id,
        data_egress_class=derived.authority.data_egress_class,
        connection_type_id=derived.authority.connection_type_id,
        authority_scope_schema_id=derived.scope.schema_id,
        authority_scope_digest=derived.scope.digest,
        status=status,
        already_granted=already_granted,
        reactivated=reactivated,
        grant_found=grant_found,
        already_revoked=already_revoked,
    )
