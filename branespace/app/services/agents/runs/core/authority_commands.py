from __future__ import annotations

from collections.abc import Iterable
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path

from branespace.app.services.extensions.runtime import load_plugin_runtime_providers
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
from branespace.kernel.domain.agents.runs.agent_run_primitives import (
    AGENT_RUN_AUTHORITY_GRANT_COMMAND,
    AGENT_RUN_AUTHORITY_REVOKE_COMMAND,
    AGENT_RUN_CAPABILITY_NAME,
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
from branespace.kernel.ports.substrate.transactions import TransactionOutcomeUnknownError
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

HOME_NOT_INITIALIZED_REASON = "Branespace home is not initialized; run `branespace init` first."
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


@dataclass(frozen=True, slots=True)
class DerivedAgentRunAuthority:
    app_home: Path
    prepared_binding: PreparedAgentRunBinding


def grant_agent_run_authority(
    *,
    home: Path | None,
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
        caller_plugin_id=caller_plugin_id,
        agent_provider_id=agent_provider_id,
        model_provider_id=model_provider_id,
        model_id=model_id,
        plugin_source_roots=plugin_source_roots,
    )
    prepared = derived.prepared_binding
    scope = prepared.authority_scope

    try:
        with closing(connect_database(database_path(derived.app_home))) as connection:
            grant_store = SQLiteScopedPermissionGrantStore(connection)
            existing = grant_store.get(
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
                events=SQLiteEventStore(connection),
                transactions=SQLiteUnitOfWork(connection),
            ).grant(
                caller_plugin_id=prepared.caller_plugin_id,
                capability_name=AGENT_RUN_CAPABILITY_NAME,
                risk_class=prepared.agent_provider.risk_class,
                authority_scope_schema_id=scope.schema_id,
                authority_scope=scope.payload,
                authority_scope_digest=scope.digest,
                actor_id=actor_id,
            )
    except TransactionOutcomeUnknownError as exc:
        raise AgentRunAuthorityCommandError(AUTHORITY_GRANT_OUTCOME_UNKNOWN_REASON) from exc
    except (PermissionValidationError, ScopedPermissionValidationError) as exc:
        raise AgentRunAuthorityCommandError(str(exc)) from exc
    except DATABASE_OPERATION_ERRORS as exc:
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
        caller_plugin_id=caller_plugin_id,
        agent_provider_id=agent_provider_id,
        model_provider_id=model_provider_id,
        model_id=model_id,
        plugin_source_roots=plugin_source_roots,
    )
    prepared = derived.prepared_binding
    scope = prepared.authority_scope

    try:
        with closing(connect_database(database_path(derived.app_home))) as connection:
            result = ScopedPermissionGrantService(
                grants=SQLiteScopedPermissionGrantStore(connection),
                events=SQLiteEventStore(connection),
                transactions=SQLiteUnitOfWork(connection),
            ).revoke(
                caller_plugin_id=prepared.caller_plugin_id,
                capability_name=AGENT_RUN_CAPABILITY_NAME,
                risk_class=prepared.agent_provider.risk_class,
                authority_scope_schema_id=scope.schema_id,
                authority_scope_digest=scope.digest,
                actor_id=actor_id,
            )
    except TransactionOutcomeUnknownError as exc:
        raise AgentRunAuthorityCommandError(AUTHORITY_REVOKE_OUTCOME_UNKNOWN_REASON) from exc
    except (PermissionValidationError, ScopedPermissionValidationError) as exc:
        raise AgentRunAuthorityCommandError(str(exc)) from exc
    except DATABASE_OPERATION_ERRORS as exc:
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
    caller_plugin_id: str,
    agent_provider_id: str,
    model_provider_id: str,
    model_id: str,
    plugin_source_roots: Iterable[Path],
) -> DerivedAgentRunAuthority:
    app_home = resolve_home(home)
    db_path = database_path(app_home)
    if not db_path.is_file():
        raise AgentRunAuthorityCommandError(HOME_NOT_INITIALIZED_REASON)

    runtime_snapshot = load_plugin_runtime_providers(
        home=app_home,
        plugin_source_roots=plugin_source_roots,
    )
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
    return DerivedAgentRunAuthority(app_home=app_home, prepared_binding=prepared)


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
