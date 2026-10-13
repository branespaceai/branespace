from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from pathlib import Path

from branespace.app.services.extensions.runtime import (
    PluginRuntimeLoadingResult,
    current_runtime_loading_result,
    load_plugin_runtime_providers,
)
from branespace.app.services.governance.permissions.storage import (
    runtime_authority_snapshot,
    runtime_authority_transaction,
)
from branespace.bootstrap.home.paths import resolve_home
from branespace.kernel.domain.agents.runs.agent_run_primitives import (
    AGENT_RUN_AUTHORITY_GRANT_COMMAND,
    AGENT_RUN_AUTHORITY_REVOKE_COMMAND,
    AGENT_RUN_CAPABILITY_NAME,
)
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
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable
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
from branespace.kernel.services.commands import CommandPolicy, CommandPolicyDenied
from branespace.kernel.services.permissions.scoped_grants import (
    ScopedPermissionGrantService,
)

from .bindings import (
    AgentRunBindingError,
    PreparedAgentRunBinding,
    prepare_agent_run_binding,
)
from .dtos import AgentRunAuthorityCommandResult

AUTHORITY_GRANT_OUTCOME_UNKNOWN_REASON = "Agent run authority grant outcome is unknown."
AUTHORITY_REVOKE_OUTCOME_UNKNOWN_REASON = "Agent run authority revoke outcome is unknown."
AUTHORITY_GRANT_FAILED_REASON = "Agent run authority grant failed."
AUTHORITY_REVOKE_FAILED_REASON = "Agent run authority revoke failed."

AGENT_RUN_AUTHORITY_COMMAND_POLICY = CommandPolicy(
    descriptors=(
        CommandDescriptor(
            name=AGENT_RUN_AUTHORITY_GRANT_COMMAND,
            allowed_origins=(LOCAL_CLI_COMMAND_ORIGIN,),
        ),
        CommandDescriptor(
            name=AGENT_RUN_AUTHORITY_REVOKE_COMMAND,
            allowed_origins=(LOCAL_CLI_COMMAND_ORIGIN,),
        ),
    )
)


class AgentRunAuthorityCommandError(RuntimeError):
    """Raised when exact agent-run authority cannot be granted or revoked."""


class AgentRunAuthorityOutcomeUnknown(AgentRunAuthorityCommandError):
    """The authority transaction or its acknowledgement could not be confirmed."""


@dataclass(frozen=True, slots=True)
class DerivedAgentRunAuthority:
    app_home: Path
    prepared_binding: PreparedAgentRunBinding
    runtime: PluginRuntimeLoadingResult = field(repr=False)
    storage_provider: PluginRuntimeStorageProvider = field(repr=False)


def grant_agent_run_authority(
    *,
    home: Path | None,
    storage_provider: PluginRuntimeStorageProvider,
    caller_plugin_id: str,
    agent_provider_id: str,
    model_provider_id: str,
    model_id: str,
    command_origin: str | None,
    plugin_source_roots: Iterable[Path] = (),
    actor_id: str | None = None,
) -> AgentRunAuthorityCommandResult:
    require_agent_run_authority_command_allowed(
        AGENT_RUN_AUTHORITY_GRANT_COMMAND,
        command_origin,
        actor_id,
    )
    derived = derive_agent_run_authority(
        home=home,
        storage_provider=storage_provider,
        caller_plugin_id=caller_plugin_id,
        agent_provider_id=agent_provider_id,
        model_provider_id=model_provider_id,
        model_id=model_id,
        plugin_source_roots=plugin_source_roots,
    )
    prepared = derived.prepared_binding
    scope = prepared.authority_scope

    try:
        with runtime_authority_transaction(
            home=derived.app_home,
            runtime_loading_result=derived.runtime,
            storage_provider=derived.storage_provider,
        ) as (session, transaction_scope):
            grant_store = session.scoped_permissions
            existing, _ = grant_store.get_current_with_event_revision(
                caller_plugin_id=prepared.caller_plugin_id,
                capability_name=AGENT_RUN_CAPABILITY_NAME,
                risk_class=prepared.agent_provider.risk_class,
                authority_scope_schema_id=scope.schema_id,
                authority_scope_digest=scope.digest,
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
                scope=transaction_scope,
                caller_plugin_id=prepared.caller_plugin_id,
                capability_name=AGENT_RUN_CAPABILITY_NAME,
                risk_class=prepared.agent_provider.risk_class,
                authority_scope_schema_id=scope.schema_id,
                authority_scope=scope.payload,
                authority_scope_digest=scope.digest,
                actor_id=actor_id,
            )
    except TransactionOutcomeUnknownError as exc:
        raise AgentRunAuthorityOutcomeUnknown(AUTHORITY_GRANT_OUTCOME_UNKNOWN_REASON) from exc
    except (PermissionValidationError, ScopedPermissionValidationError) as exc:
        raise AgentRunAuthorityCommandError(str(exc)) from exc
    except (
        CoreStorageUnavailable,
        ConversationStorageError,
        ProfilePreparationChangesUnavailable,
        ScopedPermissionGrantReadError,
        TransactionError,
    ) as exc:
        raise AgentRunAuthorityCommandError(AUTHORITY_GRANT_FAILED_REASON) from exc

    return _result_from_derived_authority(
        derived=derived,
        operation="grant",
        status=record.status.value,
        already_granted=already_granted,
        reactivated=reactivated,
    )


def revoke_agent_run_authority(
    *,
    home: Path | None,
    storage_provider: PluginRuntimeStorageProvider,
    caller_plugin_id: str,
    agent_provider_id: str,
    model_provider_id: str,
    model_id: str,
    command_origin: str | None,
    plugin_source_roots: Iterable[Path] = (),
    actor_id: str | None = None,
) -> AgentRunAuthorityCommandResult:
    require_agent_run_authority_command_allowed(
        AGENT_RUN_AUTHORITY_REVOKE_COMMAND,
        command_origin,
        actor_id,
    )
    derived = derive_agent_run_authority(
        home=home,
        storage_provider=storage_provider,
        caller_plugin_id=caller_plugin_id,
        agent_provider_id=agent_provider_id,
        model_provider_id=model_provider_id,
        model_id=model_id,
        plugin_source_roots=plugin_source_roots,
    )
    prepared = derived.prepared_binding
    scope = prepared.authority_scope

    try:
        with runtime_authority_transaction(
            home=derived.app_home,
            runtime_loading_result=derived.runtime,
            storage_provider=derived.storage_provider,
        ) as (session, transaction_scope):
            session.scoped_permissions.get_current_with_event_revision(
                caller_plugin_id=prepared.caller_plugin_id,
                capability_name=AGENT_RUN_CAPABILITY_NAME,
                risk_class=prepared.agent_provider.risk_class,
                authority_scope_schema_id=scope.schema_id,
                authority_scope_digest=scope.digest,
            )
            result = ScopedPermissionGrantService(
                grants=session.scoped_permissions,
                events=session.events,
                transactions=session.transactions,
            ).revoke_in_current_transaction(
                scope=transaction_scope,
                caller_plugin_id=prepared.caller_plugin_id,
                capability_name=AGENT_RUN_CAPABILITY_NAME,
                risk_class=prepared.agent_provider.risk_class,
                authority_scope_schema_id=scope.schema_id,
                authority_scope_digest=scope.digest,
                actor_id=actor_id,
            )
    except TransactionOutcomeUnknownError as exc:
        raise AgentRunAuthorityOutcomeUnknown(AUTHORITY_REVOKE_OUTCOME_UNKNOWN_REASON) from exc
    except (PermissionValidationError, ScopedPermissionValidationError) as exc:
        raise AgentRunAuthorityCommandError(str(exc)) from exc
    except (
        CoreStorageUnavailable,
        ConversationStorageError,
        ProfilePreparationChangesUnavailable,
        ScopedPermissionGrantReadError,
        TransactionError,
    ) as exc:
        raise AgentRunAuthorityCommandError(AUTHORITY_REVOKE_FAILED_REASON) from exc

    status = (
        result.record.status.value
        if result.record is not None
        else ScopedPermissionGrantStatus.REVOKED.value
    )
    return _result_from_derived_authority(
        derived=derived,
        operation="revoke",
        status=status,
        grant_found=result.grant_found,
        already_revoked=result.already_revoked,
    )


def require_agent_run_authority_command_allowed(
    command_name: str,
    command_origin: str | None,
    actor_id: str | None,
) -> None:
    try:
        AGENT_RUN_AUTHORITY_COMMAND_POLICY.require_allowed(
            CommandRequest(command_name=command_name, origin=command_origin, actor_id=actor_id)
        )
    except (CommandValidationError, CommandPolicyDenied) as exc:
        raise AgentRunAuthorityCommandError(str(exc)) from exc


def derive_agent_run_authority(
    *,
    home: Path | None,
    storage_provider: PluginRuntimeStorageProvider,
    caller_plugin_id: str,
    agent_provider_id: str,
    model_provider_id: str,
    model_id: str,
    plugin_source_roots: Iterable[Path],
) -> DerivedAgentRunAuthority:
    if storage_provider is None:
        raise TypeError("Authority commands require startup-supplied storage.")
    app_home = resolve_home(home)
    try:
        runtime_snapshot = load_plugin_runtime_providers(
            home=app_home,
            plugin_source_roots=plugin_source_roots,
            storage_provider=storage_provider,
        )
    except CoreStorageUnavailable, ConversationStorageError, PluginConfigurationStorageError:
        raise AgentRunAuthorityCommandError("Selected authority storage is unavailable.") from None
    try:
        prepared = prepare_agent_run_binding(
            runtime_snapshot=runtime_snapshot,
            caller_plugin_id=caller_plugin_id,
            agent_provider_id=agent_provider_id,
            model_provider_id=model_provider_id,
            model_id=model_id,
        )
    except AgentRunBindingError as exc:
        raise AgentRunAuthorityCommandError(str(exc)) from exc
    return DerivedAgentRunAuthority(
        app_home=app_home,
        prepared_binding=prepared,
        runtime=runtime_snapshot,
        storage_provider=storage_provider,
    )


def _result_from_derived_authority(
    *,
    derived: DerivedAgentRunAuthority,
    operation: str,
    status: str,
    already_granted: bool = False,
    reactivated: bool = False,
    grant_found: bool = False,
    already_revoked: bool = False,
) -> AgentRunAuthorityCommandResult:
    prepared = derived.prepared_binding
    return AgentRunAuthorityCommandResult(
        app_home=derived.app_home,
        operation=operation,
        caller_plugin_id=prepared.caller_plugin_id,
        capability_name=AGENT_RUN_CAPABILITY_NAME,
        risk_class=prepared.agent_provider.risk_class.value,
        agent_provider_id=prepared.agent_provider_id,
        agent_provider_plugin_id=prepared.agent_provider_plugin_id,
        model_provider_id=prepared.model_provider_id,
        model_provider_plugin_id=prepared.model_provider_plugin_id,
        selected_model_id=prepared.selected_model_id,
        execution_profile=prepared.execution_profile,
        binding_digest=prepared.binding.digest,
        authority_scope_schema_id=prepared.authority_scope.schema_id,
        authority_scope_digest=prepared.authority_scope.digest,
        model_authority_scope_schema_id=prepared.model_authority_scope.schema_id,
        model_authority_scope_digest=prepared.model_authority_scope.digest,
        status=status,
        already_granted=already_granted,
        reactivated=reactivated,
        grant_found=grant_found,
        already_revoked=already_revoked,
    )


def read_current_scoped_grants(store, grants):
    """Validate each current row against its canonical event in the caller's snapshot."""
    return tuple(
        store.get_current_with_event_revision(
            caller_plugin_id=grant.caller_plugin_id,
            capability_name=grant.capability_name,
            risk_class=grant.risk_class,
            authority_scope_schema_id=grant.authority_scope_schema_id,
            authority_scope_digest=grant.authority_scope_digest,
        )[0]
        for grant in grants
    )


def read_required_from_store(store, derived):
    records = read_current_scoped_grants(
        store, tuple(requirement.grant() for requirement in derived.requirements)
    )
    validate_record_scopes(records, requirements=derived.requirements)
    return records


def read_required_snapshot(derived, *, runtime_snapshot, storage_provider):
    with runtime_authority_snapshot(
        home=derived.app_home,
        storage_provider=storage_provider,
        runtime_loading_result=current_runtime_loading_result(runtime_snapshot),
    ) as session:
        return read_required_from_store(session.scoped_permissions, derived)


def validate_record_scopes(records: Sequence, *, requirements: Sequence):
    if len(records) != len(requirements) or any(
        record is not None and record.authority_scope != requirement.scope
        for record, requirement in zip(records, requirements, strict=True)
    ):
        raise ScopedPermissionGrantReadError("Exact authority state is unavailable.")
