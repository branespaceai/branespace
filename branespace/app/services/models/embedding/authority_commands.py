from __future__ import annotations

from collections.abc import Iterable
from dataclasses import asdict, dataclass, field
from pathlib import Path

from branespace.app.services.extensions.runtime import (
    PluginRuntimeLoadingResult,
    load_plugin_runtime_providers,
    runtime_admission_unavailable_reason,
)
from branespace.app.services.governance.permissions.storage import (
    permission_read_session,
    require_effective_grant_repeat,
    runtime_authority_transaction,
)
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
    ScopedPermissionGrant,
    ScopedPermissionGrantStatus,
    ScopedPermissionValidationError,
)
from branespace.kernel.domain.models.model_embedding import (
    MODEL_EMBED_CAPABILITY_NAME,
    MODEL_EMBED_REQUIRED_RISK_CLASS,
    MODEL_EMBED_VECTOR_SPACE_SCHEMA_ID,
)
from branespace.kernel.domain.models.model_embedding_authority import (
    MODEL_EMBED_AUTHORITY_SCOPE_SCHEMA_ID,
    ModelEmbeddingAuthorityScope,
    ModelEmbeddingAuthorityValidationError,
)
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable
from branespace.kernel.ports.agents.conversation_storage import (
    ConversationStorageError,
)
from branespace.kernel.ports.extensions.configuration import PluginConfigurationStorageError
from branespace.kernel.ports.extensions.runtime_storage import PluginRuntimeStorageProvider
from branespace.kernel.ports.governance.permissions import (
    ScopedPermissionGrantReadError,
    validate_current_grant_records,
)
from branespace.kernel.ports.substrate.transactions import (
    TransactionError,
    TransactionOutcomeUnknownError,
)
from branespace.kernel.services.capabilities.registry import (
    ActiveCapabilityProviderDescriptor,
)
from branespace.kernel.services.commands import CommandPolicy, CommandPolicyDenied
from branespace.kernel.services.permissions.scoped_grants import (
    ScopedPermissionGrantRequest,
    ScopedPermissionGrantService,
    effective_scoped_grant,
)

from .bindings import (
    ModelEmbeddingOperationBindingContext,
    resolve_model_embedding_operation_binding,
)
from .dtos import ModelEmbeddingAuthorityCommandResult

MODEL_EMBEDDING_AUTHORITY_INSPECT_COMMAND = "kernel.model_embedding.authority.inspect"
MODEL_EMBEDDING_AUTHORITY_GRANT_COMMAND = "kernel.model_embedding.authority.grant"
MODEL_EMBEDDING_AUTHORITY_REVOKE_COMMAND = "kernel.model_embedding.authority.revoke"

PROVIDER_UNAVAILABLE_REASON = "embedding provider is not active for model.embed."
PROVIDER_RISK_MISMATCH_REASON = "embedding provider risk must be high."
AUTHORITY_GRANT_OUTCOME_UNKNOWN_REASON = "Model embedding authority grant outcome is unknown."
AUTHORITY_REVOKE_OUTCOME_UNKNOWN_REASON = "Model embedding authority revoke outcome is unknown."
AUTHORITY_GRANT_FAILED_REASON = "Model embedding authority grant failed."
AUTHORITY_REVOKE_FAILED_REASON = "Model embedding authority revoke failed."

MODEL_EMBEDDING_AUTHORITY_COMMAND_POLICY = CommandPolicy(
    descriptors=(
        CommandDescriptor(
            name=MODEL_EMBEDDING_AUTHORITY_INSPECT_COMMAND,
            allowed_origins=(LOCAL_CLI_COMMAND_ORIGIN,),
        ),
        CommandDescriptor(
            name=MODEL_EMBEDDING_AUTHORITY_GRANT_COMMAND,
            allowed_origins=(LOCAL_CLI_COMMAND_ORIGIN,),
        ),
        CommandDescriptor(
            name=MODEL_EMBEDDING_AUTHORITY_REVOKE_COMMAND,
            allowed_origins=(LOCAL_CLI_COMMAND_ORIGIN,),
        ),
    )
)


class ModelEmbeddingAuthorityCommandError(RuntimeError):
    """Raised when embedding authority grant or revocation cannot be attempted."""


class ModelEmbeddingAuthorityOutcomeUnknown(ModelEmbeddingAuthorityCommandError):
    """The authority transaction or its acknowledgement could not be confirmed."""


@dataclass(frozen=True)
class DerivedModelEmbeddingAuthority:
    app_home: Path
    caller_plugin_id: str
    provider_descriptor: ActiveCapabilityProviderDescriptor
    binding: ModelEmbeddingOperationBindingContext
    vector_space_schema_id: str
    scope: ModelEmbeddingAuthorityScope
    runtime: PluginRuntimeLoadingResult = field(repr=False)
    storage_provider: PluginRuntimeStorageProvider = field(repr=False)


@dataclass(frozen=True, repr=False)
class ModelEmbeddingAuthorityInspection:
    app_home: Path
    caller_plugin_id: str
    authority_scope_digest: str
    event_revision: int
    status: str


def inspect_model_embedding_authority(
    *, home, storage_provider, caller_plugin_id, authority_scope_digest, command_origin
) -> ModelEmbeddingAuthorityInspection:
    """Read the exact text grant and its event together, without resolving a model."""
    require_model_embedding_authority_command_allowed(
        MODEL_EMBEDDING_AUTHORITY_INSPECT_COMMAND, command_origin, None
    )
    try:
        app_home = resolve_home(home)
        key = ScopedPermissionGrant(
            caller_plugin_id,
            MODEL_EMBED_CAPABILITY_NAME,
            MODEL_EMBED_REQUIRED_RISK_CLASS,
            MODEL_EMBED_AUTHORITY_SCOPE_SCHEMA_ID,
            authority_scope_digest,
        )
        with permission_read_session(app_home, storage_provider) as session:
            history = session.history.current()
            pair = session.scoped_permissions.get_current_with_event_revision(**asdict(key))
            validate_current_grant_records((key,), (pair,))
            record, revision = pair
            if record is None:
                raise ValueError
            scope = ModelEmbeddingAuthorityScope.from_payload(record.authority_scope)
            if scope.digest != key.authority_scope_digest:
                raise ValueError
            current = effective_scoped_grant(history, record, revision)
            status = "saved_before_restore" if current is None else current.status.value
    except (OSError, RuntimeError, TypeError, ValueError) as exc:
        raise ModelEmbeddingAuthorityCommandError(
            "Model embedding authority inspection unavailable."
        ) from exc
    return ModelEmbeddingAuthorityInspection(
        app_home, key.caller_plugin_id, key.authority_scope_digest, revision, status
    )


def grant_model_embedding_authority(
    *,
    home: Path | None,
    storage_provider: PluginRuntimeStorageProvider,
    caller_plugin_id: str,
    provider_id: str,
    model_id: str,
    command_origin: str | None,
    plugin_source_roots: Iterable[Path] = (),
    actor_id: str | None = None,
) -> ModelEmbeddingAuthorityCommandResult:
    require_model_embedding_authority_command_allowed(
        MODEL_EMBEDDING_AUTHORITY_GRANT_COMMAND,
        command_origin,
        actor_id,
    )
    derived = derive_model_embedding_authority(
        home=home,
        storage_provider=storage_provider,
        caller_plugin_id=caller_plugin_id,
        provider_id=provider_id,
        model_id=model_id,
        plugin_source_roots=plugin_source_roots,
    )

    try:
        with runtime_authority_transaction(
            home=derived.app_home,
            runtime_loading_result=derived.runtime,
            storage_provider=derived.storage_provider,
        ) as (session, transaction_scope):
            request = ScopedPermissionGrantRequest(
                grant=ScopedPermissionGrant(
                    caller_plugin_id=derived.caller_plugin_id,
                    capability_name=MODEL_EMBED_CAPABILITY_NAME,
                    risk_class=derived.provider_descriptor.risk_class,
                    authority_scope_schema_id=derived.scope.schema_id,
                    authority_scope_digest=derived.scope.digest,
                ),
                authority_scope=derived.scope.payload,
            )
            record, prior = ScopedPermissionGrantService(
                grants=session.scoped_permissions,
                events=session.events,
                transactions=session.transactions,
            ).grant_with_prior_status_in_current_transaction(
                scope=transaction_scope,
                request=request,
                actor_id=actor_id,
                verify_event_revision=True,
            )
            require_effective_grant_repeat(
                session, derived.runtime._publication_metadata.history, request, record, prior
            )
    except TransactionOutcomeUnknownError as exc:
        raise ModelEmbeddingAuthorityOutcomeUnknown(AUTHORITY_GRANT_OUTCOME_UNKNOWN_REASON) from exc
    except (PermissionValidationError, ScopedPermissionValidationError) as exc:
        raise ModelEmbeddingAuthorityCommandError(str(exc)) from exc
    except (
        CoreStorageUnavailable,
        ConversationStorageError,
        ProfilePreparationChangesUnavailable,
        ScopedPermissionGrantReadError,
        TransactionError,
    ) as exc:
        raise ModelEmbeddingAuthorityCommandError(AUTHORITY_GRANT_FAILED_REASON) from exc

    return result_from_derived_authority(
        derived=derived,
        operation="grant",
        status=record.status.value,
        already_granted=prior is ScopedPermissionGrantStatus.ACTIVE,
        reactivated=prior is ScopedPermissionGrantStatus.REVOKED,
    )


def revoke_model_embedding_authority(
    *,
    home: Path | None,
    storage_provider: PluginRuntimeStorageProvider,
    caller_plugin_id: str,
    provider_id: str,
    model_id: str,
    command_origin: str | None,
    plugin_source_roots: Iterable[Path] = (),
    actor_id: str | None = None,
) -> ModelEmbeddingAuthorityCommandResult:
    require_model_embedding_authority_command_allowed(
        MODEL_EMBEDDING_AUTHORITY_REVOKE_COMMAND,
        command_origin,
        actor_id,
    )
    derived = derive_model_embedding_authority(
        home=home,
        storage_provider=storage_provider,
        caller_plugin_id=caller_plugin_id,
        provider_id=provider_id,
        model_id=model_id,
        plugin_source_roots=plugin_source_roots,
    )

    try:
        with runtime_authority_transaction(
            home=derived.app_home,
            runtime_loading_result=derived.runtime,
            storage_provider=derived.storage_provider,
        ) as (session, transaction_scope):
            session.scoped_permissions.get_current_with_event_revision(
                caller_plugin_id=derived.caller_plugin_id,
                capability_name=MODEL_EMBED_CAPABILITY_NAME,
                risk_class=derived.provider_descriptor.risk_class,
                authority_scope_schema_id=derived.scope.schema_id,
                authority_scope_digest=derived.scope.digest,
            )
            result = ScopedPermissionGrantService(
                grants=session.scoped_permissions,
                events=session.events,
                transactions=session.transactions,
            ).revoke_in_current_transaction(
                scope=transaction_scope,
                caller_plugin_id=derived.caller_plugin_id,
                capability_name=MODEL_EMBED_CAPABILITY_NAME,
                risk_class=derived.provider_descriptor.risk_class,
                authority_scope_schema_id=derived.scope.schema_id,
                authority_scope_digest=derived.scope.digest,
                actor_id=actor_id,
            )
    except TransactionOutcomeUnknownError as exc:
        raise ModelEmbeddingAuthorityOutcomeUnknown(
            AUTHORITY_REVOKE_OUTCOME_UNKNOWN_REASON
        ) from exc
    except (PermissionValidationError, ScopedPermissionValidationError) as exc:
        raise ModelEmbeddingAuthorityCommandError(str(exc)) from exc
    except (
        CoreStorageUnavailable,
        ConversationStorageError,
        ProfilePreparationChangesUnavailable,
        ScopedPermissionGrantReadError,
        TransactionError,
    ) as exc:
        raise ModelEmbeddingAuthorityCommandError(AUTHORITY_REVOKE_FAILED_REASON) from exc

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


def require_model_embedding_authority_command_allowed(
    command_name: str,
    command_origin: str | None,
    actor_id: str | None,
) -> None:
    try:
        MODEL_EMBEDDING_AUTHORITY_COMMAND_POLICY.require_allowed(
            CommandRequest(
                command_name=command_name,
                origin=command_origin,
                actor_id=actor_id,
            )
        )
    except (CommandValidationError, CommandPolicyDenied) as exc:
        raise ModelEmbeddingAuthorityCommandError(str(exc)) from exc


def derive_model_embedding_authority(
    *,
    home: Path | None,
    storage_provider: PluginRuntimeStorageProvider,
    caller_plugin_id: str,
    provider_id: str,
    model_id: str,
    plugin_source_roots: Iterable[Path],
) -> DerivedModelEmbeddingAuthority:
    if storage_provider is None:
        raise TypeError("Authority commands require startup-supplied storage.")
    app_home = resolve_home(home)
    source_roots = tuple(plugin_source_roots)
    try:
        runtime = load_plugin_runtime_providers(
            home=app_home,
            plugin_source_roots=source_roots,
            storage_provider=storage_provider,
        )
    except CoreStorageUnavailable, ConversationStorageError, PluginConfigurationStorageError:
        raise ModelEmbeddingAuthorityCommandError(
            "Selected authority storage is unavailable."
        ) from None
    _require_runtime_available(runtime, caller_plugin_id=caller_plugin_id)

    try:
        binding = resolve_model_embedding_operation_binding(
            home=app_home,
            plugin_source_roots=source_roots,
            runtime_snapshot=runtime,
            storage_provider=storage_provider,
            caller_plugin_id=caller_plugin_id,
            provider_id=provider_id,
            model_id=model_id,
        )
    except (RuntimeError, ValueError) as exc:
        raise ModelEmbeddingAuthorityCommandError(str(exc)) from exc

    provider_descriptor = _exact_provider_descriptor(runtime, binding=binding)
    vector_space_schema_id = _vector_space_schema_id(binding)
    try:
        scope = ModelEmbeddingAuthorityScope.from_parts(
            provider_id=binding.provider_id,
            provider_plugin_id=binding.provider_plugin_id,
            provider_class=binding.provider_class,
            model_id=binding.model_id,
            vector_space_digest=binding.vector_space_digest,
            data_egress_class=binding.data_egress_class,
            connection_type_id=binding.connection_type_id,
        )
    except ModelEmbeddingAuthorityValidationError as exc:
        raise ModelEmbeddingAuthorityCommandError(str(exc)) from exc

    return DerivedModelEmbeddingAuthority(
        app_home=app_home,
        caller_plugin_id=binding.caller_plugin_id,
        provider_descriptor=provider_descriptor,
        binding=binding,
        vector_space_schema_id=vector_space_schema_id,
        scope=scope,
        runtime=runtime,
        storage_provider=storage_provider,
    )


def result_from_derived_authority(
    *,
    derived: DerivedModelEmbeddingAuthority,
    operation: str,
    status: str,
    already_granted: bool = False,
    reactivated: bool = False,
    grant_found: bool = False,
    already_revoked: bool = False,
) -> ModelEmbeddingAuthorityCommandResult:
    binding = derived.binding
    return ModelEmbeddingAuthorityCommandResult(
        app_home=derived.app_home,
        operation=operation,
        caller_plugin_id=derived.caller_plugin_id,
        capability_name=MODEL_EMBED_CAPABILITY_NAME,
        risk_class=derived.provider_descriptor.risk_class.value,
        provider_id=binding.provider_id,
        provider_plugin_id=binding.provider_plugin_id,
        provider_class=binding.provider_class,
        model_id=binding.model_id,
        data_egress_class=binding.data_egress_class,
        connection_type_id=binding.connection_type_id,
        vector_space_schema_id=derived.vector_space_schema_id,
        vector_space_digest=binding.vector_space_digest,
        authority_scope_schema_id=derived.scope.schema_id,
        authority_scope_digest=derived.scope.digest,
        status=status,
        already_granted=already_granted,
        reactivated=reactivated,
        grant_found=grant_found,
        already_revoked=already_revoked,
    )


def _require_runtime_available(
    runtime: PluginRuntimeLoadingResult,
    *,
    caller_plugin_id: str,
) -> None:
    reason = runtime_admission_unavailable_reason(
        runtime,
        caller_plugin_id=caller_plugin_id,
    )
    if reason is not None:
        raise ModelEmbeddingAuthorityCommandError(reason)


def _exact_provider_descriptor(
    runtime: PluginRuntimeLoadingResult,
    *,
    binding: ModelEmbeddingOperationBindingContext,
) -> ActiveCapabilityProviderDescriptor:
    matches = tuple(
        descriptor
        for descriptor in runtime.active_capabilities.descriptors_for(MODEL_EMBED_CAPABILITY_NAME)
        if descriptor.provider_id == binding.provider_id
        and descriptor.provider_plugin_id == binding.provider_plugin_id
    )
    if len(matches) != 1:
        raise ModelEmbeddingAuthorityCommandError(PROVIDER_UNAVAILABLE_REASON)
    descriptor = matches[0]
    if descriptor.risk_class is not MODEL_EMBED_REQUIRED_RISK_CLASS:
        raise ModelEmbeddingAuthorityCommandError(PROVIDER_RISK_MISMATCH_REASON)
    return descriptor


def _vector_space_schema_id(binding: ModelEmbeddingOperationBindingContext) -> str:
    schema_id = binding.vector_space.payload.get("schema_id")
    if schema_id != MODEL_EMBED_VECTOR_SPACE_SCHEMA_ID:
        raise ModelEmbeddingAuthorityCommandError(
            "embedding binding vector-space schema is unsupported."
        )
    return schema_id
