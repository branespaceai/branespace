from __future__ import annotations

from collections.abc import Iterable
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path

from branespace.app.services.extensions.runtime import (
    ModelInferenceProviderAuthorityDescriptor,
    load_plugin_runtime_providers,
    runtime_admission_unavailable_reason,
)
from branespace.bootstrap.home.paths import resolve_home
from branespace.data_layer.sqlite.database.manager import (
    DATABASE_OPERATION_ERRORS,
    connect_database,
    database_path,
)
from branespace.data_layer.sqlite.governance.permissions.scoped_store import (
    SQLiteScopedPermissionGrantStore,
)
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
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

HOME_NOT_INITIALIZED_REASON = "Branespace home is not initialized; run `branespace init` first."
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


@dataclass(frozen=True)
class DerivedModelInferenceAuthority:
    app_home: Path
    caller_plugin_id: str
    provider_descriptor: ActiveCapabilityProviderDescriptor
    authority: ModelInferenceProviderAuthorityDescriptor
    model_id: str
    scope: ModelInferenceAuthorityScope


def grant_model_inference_authority(
    *,
    home: Path | None,
    caller_plugin_id: str,
    provider_id: str,
    model_id: str,
    command_origin: str | None,
    plugin_source_roots: Iterable[Path] = (),
    actor_id: str | None = None,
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
    )

    try:
        with closing(connect_database(database_path(derived.app_home))) as connection:
            grant_store = SQLiteScopedPermissionGrantStore(connection)
            existing = grant_store.get(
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
                events=SQLiteEventStore(connection),
                transactions=SQLiteUnitOfWork(connection),
            ).grant(
                caller_plugin_id=derived.caller_plugin_id,
                capability_name=MODEL_INFER_CAPABILITY_NAME,
                risk_class=derived.provider_descriptor.risk_class,
                authority_scope_schema_id=derived.scope.schema_id,
                authority_scope=derived.scope.payload,
                authority_scope_digest=derived.scope.digest,
                actor_id=actor_id,
            )
    except (PermissionValidationError, ScopedPermissionValidationError) as exc:
        raise ModelInferenceAuthorityCommandError(str(exc)) from exc
    except DATABASE_OPERATION_ERRORS as exc:
        raise ModelInferenceAuthorityCommandError(
            f"Model inference authority grant failed: {exc}"
        ) from exc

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
    )

    try:
        with closing(connect_database(database_path(derived.app_home))) as connection:
            result = ScopedPermissionGrantService(
                grants=SQLiteScopedPermissionGrantStore(connection),
                events=SQLiteEventStore(connection),
                transactions=SQLiteUnitOfWork(connection),
            ).revoke(
                caller_plugin_id=derived.caller_plugin_id,
                capability_name=MODEL_INFER_CAPABILITY_NAME,
                risk_class=derived.provider_descriptor.risk_class,
                authority_scope_schema_id=derived.scope.schema_id,
                authority_scope_digest=derived.scope.digest,
                actor_id=actor_id,
            )
    except (PermissionValidationError, ScopedPermissionValidationError) as exc:
        raise ModelInferenceAuthorityCommandError(str(exc)) from exc
    except DATABASE_OPERATION_ERRORS as exc:
        raise ModelInferenceAuthorityCommandError(
            f"Model inference authority revoke failed: {exc}"
        ) from exc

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
) -> DerivedModelInferenceAuthority:
    app_home = resolve_home(home)
    db_path = database_path(app_home)
    if not db_path.is_file():
        raise ModelInferenceAuthorityCommandError(HOME_NOT_INITIALIZED_REASON)

    runtime = load_plugin_runtime_providers(
        home=app_home,
        plugin_source_roots=plugin_source_roots,
    )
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
    )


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
