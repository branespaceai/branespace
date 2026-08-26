from __future__ import annotations

from collections.abc import Mapping, Sequence
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from branespace.app.services.plugin_runtime import PluginRuntimeLoadingResult
from branespace.bootstrap.home.paths import resolve_home
from branespace.data_layer.sqlite.database.manager import (
    DATABASE_OPERATION_ERRORS,
    connect_database,
    database_path,
)
from branespace.data_layer.sqlite.events.store import SQLiteEventStore
from branespace.data_layer.sqlite.permissions.scoped_store import (
    ScopedPermissionGrantReadError,
    SQLiteScopedPermissionGrantStore,
    read_scoped_permission_grant_snapshot,
)
from branespace.data_layer.sqlite.serialization.json_codec import JsonCodecError
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.kernel.domain.agents.agent_run_primitives import (
    AGENT_RUN_EXECUTION_PROFILE,
    agent_run_execution_profile_uses_conversation_history,
)
from branespace.kernel.domain.agents.conversation_history_authority import (
    ConversationHistoryEgressAuthorityScope,
    ConversationHistoryEgressAuthorityValidationError,
)
from branespace.kernel.domain.governance.commands import (
    LOCAL_HTTP_COMMAND_ORIGIN,
    CommandDescriptor,
    CommandRequest,
    CommandValidationError,
)
from branespace.kernel.domain.governance.permissions import PermissionValidationError
from branespace.kernel.domain.governance.scoped_permissions import (
    ScopedPermissionGrant,
    ScopedPermissionGrantRecord,
    ScopedPermissionGrantStatus,
    ScopedPermissionValidationError,
)
from branespace.kernel.domain.models.model_inference import MODEL_INFER_CAPABILITY_NAME
from branespace.kernel.ports.permissions import ScopedPermissionGrantStore
from branespace.kernel.ports.transactions import TransactionOutcomeUnknownError
from branespace.kernel.services.commands import CommandPolicy, CommandPolicyDenied
from branespace.kernel.services.permissions.scoped_grants import (
    ScopedPermissionGrantRequest,
    ScopedPermissionGrantService,
)

from .bindings import (
    AgentRunBindingError,
    PreparedAgentRunBinding,
    prepare_agent_run_surface_binding,
    revalidate_prepared_agent_run_binding,
)
from .dtos import AgentRunModelAuthorityGrantResult, AgentRunModelAuthorityResult

AGENT_RUN_MODEL_AUTHORITY_GRANT_COMMAND = "kernel.agent_runs.model_authority.grant"
AGENT_RUN_MODEL_AUTHORITY_REVOKE_COMMAND = "kernel.agent_runs.model_authority.revoke"

LEAF_MODEL_GRANT_KIND = "leaf_model"
CONVERSATION_HISTORY_GRANT_KIND = "conversation_history"

HOME_NOT_INITIALIZED_REASON = "Branespace home is not initialized."
PROFILE_BINDING_REJECTED_REASON = "Selected Agent Run profile is unavailable."
PROFILE_OWNERSHIP_CHANGED_REASON = "Selected Agent Run profile provider ownership changed."
AUTHORITY_ACTIVE_REASON = "Exact model authorization is active."
AUTHORITY_MISSING_REASON = "Exact model authorization has not been granted."
AUTHORITY_REVOKED_REASON = "Exact model authorization was revoked."
AUTHORITY_GRANT_OUTCOME_UNKNOWN_REASON = (
    "Exact model authorization outcome is unknown; inspect before another command."
)
AUTHORITY_REVOKE_OUTCOME_UNKNOWN_REASON = (
    "Exact model authorization revoke outcome is unknown; inspect before another command."
)
AUTHORITY_SERVICE_UNAVAILABLE_REASON = "Exact model authorization service is unavailable."

_COMMAND_POLICY = CommandPolicy(
    descriptors=(
        CommandDescriptor(
            name=AGENT_RUN_MODEL_AUTHORITY_GRANT_COMMAND,
            allowed_origins=(LOCAL_HTTP_COMMAND_ORIGIN,),
        ),
        CommandDescriptor(
            name=AGENT_RUN_MODEL_AUTHORITY_REVOKE_COMMAND,
            allowed_origins=(LOCAL_HTTP_COMMAND_ORIGIN,),
        ),
    )
)


class AgentRunModelAuthorityError(RuntimeError):
    """Base error for exact direct-Agent-Run model authority operations."""


class AgentRunModelAuthorityRejected(AgentRunModelAuthorityError):
    """Raised when the selected composition cannot safely derive exact authority."""


class AgentRunModelAuthorityUnavailable(AgentRunModelAuthorityError):
    """Raised when exact authority state cannot be read or changed safely."""


class AgentRunModelAuthorityOutcomeUnknown(AgentRunModelAuthorityUnavailable):
    """Raised when a mutation may have committed but its outcome is not provable."""


@dataclass(frozen=True, slots=True, repr=False)
class _AuthorityRequirement:
    kind: str
    scope_schema_id: str
    scope: Mapping[str, Any]
    scope_digest: str

    def grant_for(self, prepared: PreparedAgentRunBinding) -> ScopedPermissionGrant:
        return ScopedPermissionGrant(
            caller_plugin_id=prepared.agent_provider_plugin_id,
            capability_name=MODEL_INFER_CAPABILITY_NAME,
            risk_class=prepared.model_provider.risk_class,
            authority_scope_schema_id=self.scope_schema_id,
            authority_scope_digest=self.scope_digest,
        )


@dataclass(frozen=True, slots=True, repr=False)
class _DerivedAgentRunModelAuthority:
    app_home: Path
    prepared: PreparedAgentRunBinding
    requirements: tuple[_AuthorityRequirement, ...]


def inspect_agent_run_model_authority(
    *,
    home: Path | None,
    runtime_snapshot: PluginRuntimeLoadingResult,
    command_origin: str,
    agent_provider_id: str,
    expected_agent_provider_plugin_id: str,
    model_provider_id: str,
    expected_model_provider_plugin_id: str,
    model_id: str,
    execution_profile: str = AGENT_RUN_EXECUTION_PROFILE,
) -> AgentRunModelAuthorityResult:
    derived = _derive_authority(
        home=home,
        runtime_snapshot=runtime_snapshot,
        command_origin=command_origin,
        agent_provider_id=agent_provider_id,
        expected_agent_provider_plugin_id=expected_agent_provider_plugin_id,
        model_provider_id=model_provider_id,
        expected_model_provider_plugin_id=expected_model_provider_plugin_id,
        model_id=model_id,
        execution_profile=execution_profile,
    )
    try:
        records = _read_required_snapshot(derived)
    except AgentRunModelAuthorityError:
        raise
    except (ScopedPermissionGrantReadError, *DATABASE_OPERATION_ERRORS) as exc:
        raise AgentRunModelAuthorityUnavailable(AUTHORITY_SERVICE_UNAVAILABLE_REASON) from exc
    return _result(
        derived,
        operation="inspect",
        state=_conjunction_state(records),
        records=records,
    )


def grant_agent_run_model_authority(
    *,
    home: Path | None,
    runtime_snapshot: PluginRuntimeLoadingResult,
    command_origin: str,
    actor_id: str,
    agent_provider_id: str,
    expected_agent_provider_plugin_id: str,
    model_provider_id: str,
    expected_model_provider_plugin_id: str,
    model_id: str,
    execution_profile: str = AGENT_RUN_EXECUTION_PROFILE,
) -> AgentRunModelAuthorityResult:
    _require_command_allowed(
        AGENT_RUN_MODEL_AUTHORITY_GRANT_COMMAND,
        command_origin=command_origin,
        actor_id=actor_id,
    )
    derived = _derive_authority(
        home=home,
        runtime_snapshot=runtime_snapshot,
        command_origin=command_origin,
        agent_provider_id=agent_provider_id,
        expected_agent_provider_plugin_id=expected_agent_provider_plugin_id,
        model_provider_id=model_provider_id,
        expected_model_provider_plugin_id=expected_model_provider_plugin_id,
        model_id=model_id,
        execution_profile=execution_profile,
    )
    try:
        with closing(connect_database(database_path(derived.app_home))) as connection:
            grant_store = SQLiteScopedPermissionGrantStore(connection)
            existing = _read_required_from_store(grant_store, derived)
            already_granted = _all_active(existing)
            reactivated = any(
                record is not None and record.status is ScopedPermissionGrantStatus.REVOKED
                for record in existing
            )
            records = ScopedPermissionGrantService(
                grants=grant_store,
                events=SQLiteEventStore(connection),
                transactions=SQLiteUnitOfWork(connection),
            ).grant_many(
                requests=tuple(
                    ScopedPermissionGrantRequest(
                        grant=requirement.grant_for(derived.prepared),
                        authority_scope=requirement.scope,
                    )
                    for requirement in derived.requirements
                ),
                actor_id=actor_id,
            )
    except TransactionOutcomeUnknownError as exc:
        raise AgentRunModelAuthorityOutcomeUnknown(AUTHORITY_GRANT_OUTCOME_UNKNOWN_REASON) from exc
    except (
        ConversationHistoryEgressAuthorityValidationError,
        PermissionValidationError,
        ScopedPermissionValidationError,
    ) as exc:
        raise AgentRunModelAuthorityRejected(PROFILE_BINDING_REJECTED_REASON) from exc
    except (JsonCodecError, *DATABASE_OPERATION_ERRORS) as exc:
        raise AgentRunModelAuthorityUnavailable(AUTHORITY_SERVICE_UNAVAILABLE_REASON) from exc
    return _result(
        derived,
        operation="grant",
        state=_conjunction_state(records),
        records=records,
        already_granted=already_granted,
        reactivated=reactivated,
    )


def revoke_agent_run_model_authority(
    *,
    home: Path | None,
    runtime_snapshot: PluginRuntimeLoadingResult,
    command_origin: str,
    actor_id: str,
    agent_provider_id: str,
    expected_agent_provider_plugin_id: str,
    model_provider_id: str,
    expected_model_provider_plugin_id: str,
    model_id: str,
    execution_profile: str = AGENT_RUN_EXECUTION_PROFILE,
) -> AgentRunModelAuthorityResult:
    _require_command_allowed(
        AGENT_RUN_MODEL_AUTHORITY_REVOKE_COMMAND,
        command_origin=command_origin,
        actor_id=actor_id,
    )
    derived = _derive_authority(
        home=home,
        runtime_snapshot=runtime_snapshot,
        command_origin=command_origin,
        agent_provider_id=agent_provider_id,
        expected_agent_provider_plugin_id=expected_agent_provider_plugin_id,
        model_provider_id=model_provider_id,
        expected_model_provider_plugin_id=expected_model_provider_plugin_id,
        model_id=model_id,
        execution_profile=execution_profile,
    )
    # A history-profile revoke intentionally targets only its added history grant.
    # The legacy operation still targets its sole leaf-model grant.
    target = derived.requirements[-1]
    try:
        with closing(connect_database(database_path(derived.app_home))) as connection:
            grant_store = SQLiteScopedPermissionGrantStore(connection)
            result = ScopedPermissionGrantService(
                grants=grant_store,
                events=SQLiteEventStore(connection),
                transactions=SQLiteUnitOfWork(connection),
            ).revoke(
                caller_plugin_id=derived.prepared.agent_provider_plugin_id,
                capability_name=MODEL_INFER_CAPABILITY_NAME,
                risk_class=derived.prepared.model_provider.risk_class,
                authority_scope_schema_id=target.scope_schema_id,
                authority_scope_digest=target.scope_digest,
                actor_id=actor_id,
            )
            records = _read_required_from_store(grant_store, derived)
    except TransactionOutcomeUnknownError as exc:
        raise AgentRunModelAuthorityOutcomeUnknown(AUTHORITY_REVOKE_OUTCOME_UNKNOWN_REASON) from exc
    except (PermissionValidationError, ScopedPermissionValidationError) as exc:
        raise AgentRunModelAuthorityRejected(PROFILE_BINDING_REJECTED_REASON) from exc
    except (JsonCodecError, *DATABASE_OPERATION_ERRORS) as exc:
        raise AgentRunModelAuthorityUnavailable(AUTHORITY_SERVICE_UNAVAILABLE_REASON) from exc
    return _result(
        derived,
        operation="revoke",
        state="revoked",
        records=records,
        grant_found=result.grant_found,
        already_revoked=result.already_revoked,
    )


def require_prepared_agent_run_conversation_history_authority_in_transaction(
    *,
    grants: ScopedPermissionGrantStore,
    runtime_snapshot: PluginRuntimeLoadingResult,
    prepared: PreparedAgentRunBinding,
) -> None:
    """Revalidate both exact grants through the caller's current transaction.

    The caller owns the transaction. Conversation-history selection invokes this
    function with a grant store bound to the same transaction used for candidate
    selection, materialization, handle issuance, and the durable selection fact.
    """

    current = _revalidate_history_prepared_binding(
        runtime_snapshot=runtime_snapshot,
        prepared=prepared,
    )
    derived = _derived_from_prepared(app_home=Path("."), prepared=current)
    try:
        records = _read_required_from_store(grants, derived)
    except AgentRunModelAuthorityError:
        raise
    except (JsonCodecError, PermissionValidationError, ScopedPermissionValidationError) as exc:
        raise AgentRunModelAuthorityUnavailable(AUTHORITY_SERVICE_UNAVAILABLE_REASON) from exc
    except DATABASE_OPERATION_ERRORS as exc:
        raise AgentRunModelAuthorityUnavailable(AUTHORITY_SERVICE_UNAVAILABLE_REASON) from exc
    if not _all_active(records):
        raise AgentRunModelAuthorityRejected(AUTHORITY_MISSING_REASON)


def require_prepared_agent_run_conversation_history_authority(
    *,
    home: Path | None,
    runtime_snapshot: PluginRuntimeLoadingResult,
    prepared: PreparedAgentRunBinding,
) -> None:
    """Revalidate both exact grants in one fresh snapshot before model custody."""

    app_home = resolve_home(home)
    if not database_path(app_home).is_file():
        raise AgentRunModelAuthorityUnavailable(HOME_NOT_INITIALIZED_REASON)
    current = _revalidate_history_prepared_binding(
        runtime_snapshot=runtime_snapshot,
        prepared=prepared,
    )
    derived = _derived_from_prepared(app_home=app_home, prepared=current)
    try:
        records = _read_required_snapshot(derived)
    except AgentRunModelAuthorityError:
        raise
    except (ScopedPermissionGrantReadError, *DATABASE_OPERATION_ERRORS) as exc:
        raise AgentRunModelAuthorityUnavailable(AUTHORITY_SERVICE_UNAVAILABLE_REASON) from exc
    if not _all_active(records):
        raise AgentRunModelAuthorityRejected(AUTHORITY_MISSING_REASON)


def _require_command_allowed(
    command_name: str,
    *,
    command_origin: str,
    actor_id: str,
) -> None:
    try:
        _COMMAND_POLICY.require_allowed(
            CommandRequest(
                command_name=command_name,
                origin=command_origin,
                actor_id=actor_id,
            )
        )
    except (CommandValidationError, CommandPolicyDenied) as exc:
        raise AgentRunModelAuthorityRejected(PROFILE_BINDING_REJECTED_REASON) from exc


def _derive_authority(
    *,
    home: Path | None,
    runtime_snapshot: PluginRuntimeLoadingResult,
    command_origin: str,
    agent_provider_id: str,
    expected_agent_provider_plugin_id: str,
    model_provider_id: str,
    expected_model_provider_plugin_id: str,
    model_id: str,
    execution_profile: str,
) -> _DerivedAgentRunModelAuthority:
    app_home = resolve_home(home)
    if not database_path(app_home).is_file():
        raise AgentRunModelAuthorityUnavailable(HOME_NOT_INITIALIZED_REASON)
    try:
        prepared = prepare_agent_run_surface_binding(
            runtime_snapshot=runtime_snapshot,
            command_origin=command_origin,
            agent_provider_id=agent_provider_id,
            model_provider_id=model_provider_id,
            model_id=model_id,
            execution_profile=execution_profile,
        )
    except AgentRunBindingError as exc:
        raise AgentRunModelAuthorityRejected(PROFILE_BINDING_REJECTED_REASON) from exc
    if (
        prepared.agent_provider_plugin_id != expected_agent_provider_plugin_id
        or prepared.model_provider_plugin_id != expected_model_provider_plugin_id
    ):
        raise AgentRunModelAuthorityRejected(PROFILE_OWNERSHIP_CHANGED_REASON)
    return _derived_from_prepared(app_home=app_home, prepared=prepared)


def _derived_from_prepared(
    *,
    app_home: Path,
    prepared: PreparedAgentRunBinding,
) -> _DerivedAgentRunModelAuthority:
    requirements = [
        _AuthorityRequirement(
            kind=LEAF_MODEL_GRANT_KIND,
            scope_schema_id=prepared.model_authority_scope.schema_id,
            scope=prepared.model_authority_scope.payload,
            scope_digest=prepared.model_authority_scope.digest,
        )
    ]
    if agent_run_execution_profile_uses_conversation_history(prepared.execution_profile):
        try:
            history_scope = ConversationHistoryEgressAuthorityScope.from_parts(
                execution_profile=prepared.execution_profile,
                agent_provider_id=prepared.agent_provider_id,
                agent_provider_plugin_id=prepared.agent_provider_plugin_id,
                model_authority_scope=prepared.model_authority_scope,
                agent_run_binding=prepared.binding,
            )
        except ConversationHistoryEgressAuthorityValidationError as exc:
            raise AgentRunModelAuthorityRejected(PROFILE_BINDING_REJECTED_REASON) from exc
        requirements.append(
            _AuthorityRequirement(
                kind=CONVERSATION_HISTORY_GRANT_KIND,
                scope_schema_id=history_scope.schema_id,
                scope=history_scope.payload,
                scope_digest=history_scope.digest,
            )
        )
    return _DerivedAgentRunModelAuthority(
        app_home=app_home,
        prepared=prepared,
        requirements=tuple(requirements),
    )


def _revalidate_history_prepared_binding(
    *,
    runtime_snapshot: PluginRuntimeLoadingResult,
    prepared: PreparedAgentRunBinding,
) -> PreparedAgentRunBinding:
    if not agent_run_execution_profile_uses_conversation_history(prepared.execution_profile):
        raise AgentRunModelAuthorityRejected(PROFILE_BINDING_REJECTED_REASON)
    try:
        return revalidate_prepared_agent_run_binding(
            runtime_snapshot=runtime_snapshot,
            prepared=prepared,
        )
    except AgentRunBindingError as exc:
        raise AgentRunModelAuthorityRejected(PROFILE_BINDING_REJECTED_REASON) from exc


def _read_required_snapshot(
    derived: _DerivedAgentRunModelAuthority,
) -> tuple[ScopedPermissionGrantRecord | None, ...]:
    records = read_scoped_permission_grant_snapshot(
        database_path(derived.app_home),
        grants=tuple(
            requirement.grant_for(derived.prepared) for requirement in derived.requirements
        ),
    )
    _validate_record_scopes(records, requirements=derived.requirements)
    return records


def _read_required_from_store(
    store: ScopedPermissionGrantStore,
    derived: _DerivedAgentRunModelAuthority,
) -> tuple[ScopedPermissionGrantRecord | None, ...]:
    records = tuple(
        store.get(
            caller_plugin_id=derived.prepared.agent_provider_plugin_id,
            capability_name=MODEL_INFER_CAPABILITY_NAME,
            risk_class=derived.prepared.model_provider.risk_class,
            authority_scope_schema_id=requirement.scope_schema_id,
            authority_scope_digest=requirement.scope_digest,
        )
        for requirement in derived.requirements
    )
    _validate_record_scopes(records, requirements=derived.requirements)
    return records


def _validate_record_scopes(
    records: Sequence[ScopedPermissionGrantRecord | None],
    *,
    requirements: Sequence[_AuthorityRequirement],
) -> None:
    if len(records) != len(requirements):
        raise AgentRunModelAuthorityUnavailable(AUTHORITY_SERVICE_UNAVAILABLE_REASON)
    if any(
        record is not None and record.authority_scope != requirement.scope
        for record, requirement in zip(records, requirements, strict=True)
    ):
        raise AgentRunModelAuthorityUnavailable(AUTHORITY_SERVICE_UNAVAILABLE_REASON)


def _all_active(records: Sequence[ScopedPermissionGrantRecord | None]) -> bool:
    return bool(records) and all(
        record is not None and record.status is ScopedPermissionGrantStatus.ACTIVE
        for record in records
    )


def _conjunction_state(records: Sequence[ScopedPermissionGrantRecord | None]) -> str:
    if _all_active(records):
        return "active"
    if any(record is None for record in records):
        return "missing"
    return "revoked"


def _result(
    derived: _DerivedAgentRunModelAuthority,
    *,
    operation: str,
    state: str,
    records: Sequence[ScopedPermissionGrantRecord | None],
    already_granted: bool = False,
    reactivated: bool = False,
    grant_found: bool = False,
    already_revoked: bool = False,
) -> AgentRunModelAuthorityResult:
    prepared = derived.prepared
    reason = {
        "active": AUTHORITY_ACTIVE_REASON,
        "missing": AUTHORITY_MISSING_REASON,
        "revoked": AUTHORITY_REVOKED_REASON,
    }[state]
    required_grants = tuple(
        AgentRunModelAuthorityGrantResult(
            kind=requirement.kind,
            state=("missing" if record is None else record.status.value),
            authority_scope_schema_id=requirement.scope_schema_id,
            authority_scope_digest=requirement.scope_digest,
        )
        for requirement, record in zip(derived.requirements, records, strict=True)
    )
    return AgentRunModelAuthorityResult(
        app_home=derived.app_home,
        operation=operation,
        state=state,
        reason=reason,
        agent_provider_id=prepared.agent_provider_id,
        agent_provider_plugin_id=prepared.agent_provider_plugin_id,
        model_provider_id=prepared.model_provider_id,
        model_provider_plugin_id=prepared.model_provider_plugin_id,
        model_id=prepared.selected_model_id,
        provider_class=prepared.model_authority.provider_class,
        data_egress_class=prepared.model_authority.data_egress_class,
        connection_type_id=prepared.model_authority.connection_type_id,
        caller_plugin_id=prepared.agent_provider_plugin_id,
        capability_name=MODEL_INFER_CAPABILITY_NAME,
        risk_class=prepared.model_provider.risk_class.value,
        execution_profile=prepared.execution_profile,
        binding_digest=prepared.binding.digest,
        required_grants=required_grants,
        conjunction_active=_all_active(records),
        already_granted=already_granted,
        reactivated=reactivated,
        grant_found=grant_found,
        already_revoked=already_revoked,
    )
