from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, field
from pathlib import Path

from branespace.app.services.extensions.runtime import (
    PluginRuntimeLoadingResult,
    load_plugin_runtime_providers,
)
from branespace.app.services.governance.permissions.storage import (
    runtime_authority_snapshot,
    runtime_authority_transaction,
)
from branespace.app.services.memory.operation_contracts.dtos import (
    MemoryOperationAuthorityCommandResult,
)
from branespace.app.services.memory.operation_coordination.plans.models import (
    MemoryObserveParticipantSelection,
    MemoryOperationPlanError,
    MemoryRecallParticipantSelection,
    PreparedMemoryObserveParticipant,
    PreparedMemoryRecallParticipant,
)
from branespace.app.services.memory.operation_coordination.plans.preparation import (
    prepare_memory_observe_participant,
    prepare_memory_recall_participant,
)
from branespace.bootstrap.home.paths import resolve_home
from branespace.kernel.domain.governance.commands import (
    LOCAL_CLI_COMMAND_ORIGIN,
    LOCAL_HTTP_COMMAND_ORIGIN,
    CommandDescriptor,
    CommandRequest,
    CommandValidationError,
)
from branespace.kernel.domain.governance.permissions import (
    PermissionValidationError,
    RiskClass,
)
from branespace.kernel.domain.governance.scoped_permissions import (
    ScopedPermissionGrant,
    ScopedPermissionGrantStatus,
    ScopedPermissionValidationError,
)
from branespace.kernel.domain.memory.memory_operation_authority import (
    MemoryObserveAuthorityScope,
    MemoryObserveBinding,
    MemoryRecallAuthorityScope,
    MemoryRecallBinding,
)
from branespace.kernel.ports.agents.conversation_storage import ConversationStorageProvider
from branespace.kernel.ports.extensions.runtime_storage import PluginRuntimeStorageProvider
from branespace.kernel.ports.substrate.transactions import TransactionOutcomeUnknownError
from branespace.kernel.services.commands import CommandPolicy, CommandPolicyDenied
from branespace.kernel.services.permissions.scoped_grants import (
    ScopedPermissionGrantRequest,
    ScopedPermissionGrantService,
)

MEMORY_OPERATION_AUTHORITY_GRANT_COMMAND = "kernel.memory_operations.authority.grant"
MEMORY_OPERATION_AUTHORITY_REVOKE_COMMAND = "kernel.memory_operations.authority.revoke"

HOME_NOT_INITIALIZED_REASON = "Branespace home is not initialized; run `branespace init` first."
AUTHORITY_GRANT_OUTCOME_UNKNOWN_REASON = "Memory operation authority grant outcome is unknown."
AUTHORITY_REVOKE_OUTCOME_UNKNOWN_REASON = "Memory operation authority revoke outcome is unknown."
AUTHORITY_GRANT_FAILED_REASON = "Memory operation authority grant failed."
AUTHORITY_REVOKE_FAILED_REASON = "Memory operation authority revoke failed."

MEMORY_OPERATION_AUTHORITY_COMMAND_POLICY = CommandPolicy(
    descriptors=(
        CommandDescriptor(
            name=MEMORY_OPERATION_AUTHORITY_GRANT_COMMAND,
            allowed_origins=(LOCAL_CLI_COMMAND_ORIGIN,),
        ),
        CommandDescriptor(
            name=MEMORY_OPERATION_AUTHORITY_REVOKE_COMMAND,
            allowed_origins=(LOCAL_CLI_COMMAND_ORIGIN,),
        ),
    )
)

# Prepared participants are not caller-selected authority commands. They are
# already-derived, challenge-affine values held behind a profile coordinator,
# so ADR-123 may preserve the verified initiating surface while the generic
# Memory grant/revoke commands remain CLI-only.
_PREPARED_MEMORY_OPERATION_AUTHORITY_COMMAND_POLICY = CommandPolicy(
    descriptors=(
        CommandDescriptor(
            name=MEMORY_OPERATION_AUTHORITY_GRANT_COMMAND,
            allowed_origins=(LOCAL_CLI_COMMAND_ORIGIN, LOCAL_HTTP_COMMAND_ORIGIN),
        ),
        CommandDescriptor(
            name=MEMORY_OPERATION_AUTHORITY_REVOKE_COMMAND,
            allowed_origins=(LOCAL_CLI_COMMAND_ORIGIN, LOCAL_HTTP_COMMAND_ORIGIN),
        ),
    )
)


class MemoryOperationAuthorityCommandError(RuntimeError):
    """Raised when exact Memory operation authority cannot be changed."""


class MemoryOperationAuthorityOutcomeUnknown(MemoryOperationAuthorityCommandError):
    """The authority transaction or its acknowledgement could not be confirmed."""


@dataclass(frozen=True, slots=True, repr=False)
class _DerivedMemoryOperationAuthority:
    app_home: Path
    prepared: PreparedMemoryObserveParticipant | PreparedMemoryRecallParticipant
    storage_provider: ConversationStorageProvider = field(repr=False)
    runtime: PluginRuntimeLoadingResult = field(repr=False)


def grant_memory_observe_authority(
    *,
    storage_provider: PluginRuntimeStorageProvider,
    home: Path | None,
    caller_plugin_id: str,
    selection: MemoryObserveParticipantSelection,
    command_origin: str | None,
    plugin_source_roots: Iterable[Path] = (),
    actor_id: str | None = None,
) -> MemoryOperationAuthorityCommandResult:
    _require_command_allowed(
        MEMORY_OPERATION_AUTHORITY_GRANT_COMMAND,
        command_origin,
        actor_id,
    )
    return _grant_authority(
        _derive_observe_authority(
            storage_provider=storage_provider,
            home=home,
            caller_plugin_id=caller_plugin_id,
            selection=selection,
            plugin_source_roots=plugin_source_roots,
            failure_reason=AUTHORITY_GRANT_FAILED_REASON,
        ),
        actor_id=actor_id,
    )


def revoke_memory_observe_authority(
    *,
    storage_provider: PluginRuntimeStorageProvider,
    home: Path | None,
    caller_plugin_id: str,
    selection: MemoryObserveParticipantSelection,
    command_origin: str | None,
    plugin_source_roots: Iterable[Path] = (),
    actor_id: str | None = None,
) -> MemoryOperationAuthorityCommandResult:
    _require_command_allowed(
        MEMORY_OPERATION_AUTHORITY_REVOKE_COMMAND,
        command_origin,
        actor_id,
    )
    return _revoke_authority(
        _derive_observe_authority(
            storage_provider=storage_provider,
            home=home,
            caller_plugin_id=caller_plugin_id,
            selection=selection,
            plugin_source_roots=plugin_source_roots,
            failure_reason=AUTHORITY_REVOKE_FAILED_REASON,
        ),
        actor_id=actor_id,
    )


def grant_memory_recall_authority(
    *,
    storage_provider: PluginRuntimeStorageProvider,
    home: Path | None,
    caller_plugin_id: str,
    selection: MemoryRecallParticipantSelection,
    command_origin: str | None,
    plugin_source_roots: Iterable[Path] = (),
    actor_id: str | None = None,
) -> MemoryOperationAuthorityCommandResult:
    _require_command_allowed(
        MEMORY_OPERATION_AUTHORITY_GRANT_COMMAND,
        command_origin,
        actor_id,
    )
    return _grant_authority(
        _derive_recall_authority(
            storage_provider=storage_provider,
            home=home,
            caller_plugin_id=caller_plugin_id,
            selection=selection,
            plugin_source_roots=plugin_source_roots,
            failure_reason=AUTHORITY_GRANT_FAILED_REASON,
        ),
        actor_id=actor_id,
    )


def revoke_memory_recall_authority(
    *,
    storage_provider: PluginRuntimeStorageProvider,
    home: Path | None,
    caller_plugin_id: str,
    selection: MemoryRecallParticipantSelection,
    command_origin: str | None,
    plugin_source_roots: Iterable[Path] = (),
    actor_id: str | None = None,
) -> MemoryOperationAuthorityCommandResult:
    _require_command_allowed(
        MEMORY_OPERATION_AUTHORITY_REVOKE_COMMAND,
        command_origin,
        actor_id,
    )
    return _revoke_authority(
        _derive_recall_authority(
            storage_provider=storage_provider,
            home=home,
            caller_plugin_id=caller_plugin_id,
            selection=selection,
            plugin_source_roots=plugin_source_roots,
            failure_reason=AUTHORITY_REVOKE_FAILED_REASON,
        ),
        actor_id=actor_id,
    )


def _grant_prepared_memory_operation_authority(
    *,
    storage_provider: ConversationStorageProvider,
    home: Path | None,
    prepared: PreparedMemoryObserveParticipant | PreparedMemoryRecallParticipant,
    command_origin: str | None,
    actor_id: str | None,
    runtime_snapshot: PluginRuntimeLoadingResult,
    _storage_session=None,
    _transaction_scope=None,
    _existing_pair=None,
) -> MemoryOperationAuthorityCommandResult:
    """Grant one already profile-derived exact Memory participant."""

    _require_prepared_command_allowed(
        MEMORY_OPERATION_AUTHORITY_GRANT_COMMAND,
        command_origin,
        actor_id,
    )
    derived = _derived_prepared_authority(
        storage_provider=storage_provider, home=home, prepared=prepared,
        failure_reason=AUTHORITY_GRANT_FAILED_REASON, runtime_snapshot=runtime_snapshot,
    )
    if _existing_pair is not None:
        if type(_existing_pair) is not _ActiveMemoryGrantPair or _transaction_scope is not None:
            raise MemoryOperationAuthorityCommandError(AUTHORITY_GRANT_FAILED_REASON)
        with runtime_authority_snapshot(
            home=derived.app_home, runtime_loading_result=derived.runtime,
            storage_provider=derived.storage_provider, storage_session=_storage_session,
        ) as session:
            _existing_pair.require(session, prepared)
        return _authority_result(
            derived=derived, operation="grant", status=ScopedPermissionGrantStatus.ACTIVE.value,
            already_granted=True, reactivated=False,
        )
    return _grant_authority(derived, actor_id=actor_id, storage_session=_storage_session,
                            transaction_scope=_transaction_scope)


def _prepared_grant_request(prepared):
    binding, scope = _binding_and_scope(prepared, failure_reason=AUTHORITY_GRANT_FAILED_REASON)
    selector = ScopedPermissionGrant(
        binding.caller_plugin_id, binding.capability_name, RiskClass.HIGH, scope.schema_id, scope.digest,
    )
    return ScopedPermissionGrantRequest(selector, scope.payload)


class _ActiveMemoryGrantPair:
    """Two raw canonical receipts, usable only in the snapshot that selected them."""

    def __init__(self, session, recall, observe):
        from branespace.kernel.ports.governance.permissions import validate_current_grant_records

        session.require_coherent_read()
        self.session = session
        requests = _prepared_grant_request(recall), _prepared_grant_request(observe)
        selectors = tuple(request.grant for request in requests)
        records = session.scoped_permissions.get_current_set_with_event_revisions(grants=selectors)
        validate_current_grant_records(selectors, records)
        self._receipts = tuple(zip((recall, observe), requests, (row for row, _ in records), strict=True))

    def active(self):
        return self.session is not None and all(request.already_active(record) for _, request, record in self._receipts)

    def require(self, session, prepared):
        if self.session is None or session is not self.session:
            raise MemoryOperationAuthorityCommandError(AUTHORITY_GRANT_FAILED_REASON)
        session.require_coherent_read()
        selected = _prepared_grant_request(prepared)
        if not any(candidate is prepared and request == selected and request.already_active(record)
                   for candidate, request, record in self._receipts):
            raise MemoryOperationAuthorityCommandError(AUTHORITY_GRANT_FAILED_REASON)

    def close(self):
        self.session, self._receipts = None, ()


def _revoke_prepared_memory_operation_authority(
    *,
    storage_provider: ConversationStorageProvider,
    home: Path | None,
    prepared: PreparedMemoryObserveParticipant | PreparedMemoryRecallParticipant,
    command_origin: str | None,
    actor_id: str | None,
    runtime_snapshot: PluginRuntimeLoadingResult,
) -> MemoryOperationAuthorityCommandResult:
    """Revoke one already profile-derived exact Memory participant."""

    _require_prepared_command_allowed(
        MEMORY_OPERATION_AUTHORITY_REVOKE_COMMAND,
        command_origin,
        actor_id,
    )
    return _revoke_authority(
        _derived_prepared_authority(
            storage_provider=storage_provider,
            home=home,
            prepared=prepared,
            failure_reason=AUTHORITY_REVOKE_FAILED_REASON,
            runtime_snapshot=runtime_snapshot,
        ),
        actor_id=actor_id,
    )


def _require_command_allowed(
    command_name: str,
    command_origin: str | None,
    actor_id: str | None,
) -> None:
    try:
        MEMORY_OPERATION_AUTHORITY_COMMAND_POLICY.require_allowed(
            CommandRequest(
                command_name=command_name,
                origin=command_origin,
                actor_id=actor_id,
            )
        )
    except (CommandValidationError, CommandPolicyDenied) as exc:
        raise MemoryOperationAuthorityCommandError(str(exc)) from exc


def _require_prepared_command_allowed(
    command_name: str,
    command_origin: str | None,
    actor_id: str | None,
) -> None:
    try:
        _PREPARED_MEMORY_OPERATION_AUTHORITY_COMMAND_POLICY.require_allowed(
            CommandRequest(
                command_name=command_name,
                origin=command_origin,
                actor_id=actor_id,
            )
        )
    except (CommandValidationError, CommandPolicyDenied) as exc:
        raise MemoryOperationAuthorityCommandError(str(exc)) from exc


def _derived_prepared_authority(
    *,
    storage_provider: ConversationStorageProvider,
    home: Path | None,
    prepared: PreparedMemoryObserveParticipant | PreparedMemoryRecallParticipant,
    failure_reason: str,
    runtime_snapshot: PluginRuntimeLoadingResult,
) -> _DerivedMemoryOperationAuthority:
    app_home = resolve_home(home)
    _binding_and_scope(prepared, failure_reason=failure_reason)
    return _DerivedMemoryOperationAuthority(
        app_home=app_home,
        prepared=prepared,
        storage_provider=storage_provider,
        runtime=runtime_snapshot,
    )


def _derive_observe_authority(
    *,
    storage_provider: PluginRuntimeStorageProvider,
    home: Path | None,
    caller_plugin_id: str,
    selection: MemoryObserveParticipantSelection,
    plugin_source_roots: Iterable[Path],
    failure_reason: str,
) -> _DerivedMemoryOperationAuthority:
    try:
        app_home, source_roots = _authority_derivation_context(
            storage_provider=storage_provider,
            home=home,
            plugin_source_roots=plugin_source_roots,
        )
        runtime = load_plugin_runtime_providers(
            storage_provider=storage_provider,
            home=app_home,
            plugin_source_roots=source_roots,
        )
        prepared = prepare_memory_observe_participant(
            home=app_home,
            runtime_snapshot=runtime,
            plugin_source_roots=source_roots,
            caller_plugin_id=caller_plugin_id,
            selection=selection,
        )
    except MemoryOperationAuthorityCommandError:
        raise
    except MemoryOperationPlanError as exc:
        raise MemoryOperationAuthorityCommandError(str(exc)) from exc
    except Exception as exc:
        raise MemoryOperationAuthorityCommandError(failure_reason) from exc
    return _derived_prepared_authority(
        storage_provider=storage_provider,
        home=app_home,
        prepared=prepared,
        failure_reason=failure_reason,
        runtime_snapshot=runtime,
    )


def _derive_recall_authority(
    *,
    storage_provider: PluginRuntimeStorageProvider,
    home: Path | None,
    caller_plugin_id: str,
    selection: MemoryRecallParticipantSelection,
    plugin_source_roots: Iterable[Path],
    failure_reason: str,
) -> _DerivedMemoryOperationAuthority:
    try:
        app_home, source_roots = _authority_derivation_context(
            storage_provider=storage_provider,
            home=home,
            plugin_source_roots=plugin_source_roots,
        )
        runtime = load_plugin_runtime_providers(
            storage_provider=storage_provider,
            home=app_home,
            plugin_source_roots=source_roots,
        )
        prepared = prepare_memory_recall_participant(
            home=app_home,
            runtime_snapshot=runtime,
            plugin_source_roots=source_roots,
            caller_plugin_id=caller_plugin_id,
            selection=selection,
        )
    except MemoryOperationAuthorityCommandError:
        raise
    except MemoryOperationPlanError as exc:
        raise MemoryOperationAuthorityCommandError(str(exc)) from exc
    except Exception as exc:
        raise MemoryOperationAuthorityCommandError(failure_reason) from exc
    return _derived_prepared_authority(
        storage_provider=storage_provider,
        home=app_home,
        prepared=prepared,
        failure_reason=failure_reason,
        runtime_snapshot=runtime,
    )


def _authority_derivation_context(
    *,
    storage_provider: PluginRuntimeStorageProvider,
    home: Path | None,
    plugin_source_roots: Iterable[Path],
) -> tuple[Path, tuple[Path, ...]]:
    if storage_provider is None:
        raise MemoryOperationAuthorityCommandError(HOME_NOT_INITIALIZED_REASON)
    return resolve_home(home), tuple(plugin_source_roots)


def _grant_authority(
    derived: _DerivedMemoryOperationAuthority,
    *,
    actor_id: str | None,
    storage_session=None,
    transaction_scope=None,
) -> MemoryOperationAuthorityCommandResult:
    binding, scope = _binding_and_scope(
        derived.prepared,
        failure_reason=AUTHORITY_GRANT_FAILED_REASON,
    )
    try:
        if (storage_session is None) != (transaction_scope is None):
            raise TypeError("Memory authority requires the caller's active writer.")
        owned = runtime_authority_transaction(
            home=derived.app_home,
            runtime_loading_result=derived.runtime,
            storage_provider=derived.storage_provider,
        ) if storage_session is None else runtime_authority_snapshot(
            home=derived.app_home, runtime_loading_result=derived.runtime,
            storage_provider=derived.storage_provider,
            storage_session=storage_session, transaction_scope=transaction_scope,
        )
        with owned as acquired:
            session, transaction = (acquired if storage_session is None else
                                    (acquired, transaction_scope))
            grant_store = session.scoped_permissions
            existing = grant_store.get(
                caller_plugin_id=binding.caller_plugin_id,
                capability_name=binding.capability_name,
                risk_class=RiskClass.HIGH,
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
                transactions=session,
            ).grant_in_current_transaction(
                scope=transaction,
                caller_plugin_id=binding.caller_plugin_id,
                capability_name=binding.capability_name,
                risk_class=RiskClass.HIGH,
                authority_scope_schema_id=scope.schema_id,
                authority_scope=scope.payload,
                authority_scope_digest=scope.digest,
                actor_id=actor_id,
            )
    except TransactionOutcomeUnknownError as exc:
        raise MemoryOperationAuthorityOutcomeUnknown(
            AUTHORITY_GRANT_OUTCOME_UNKNOWN_REASON
        ) from exc
    except (PermissionValidationError, ScopedPermissionValidationError) as exc:
        raise MemoryOperationAuthorityCommandError(str(exc)) from exc
    except Exception as exc:
        raise MemoryOperationAuthorityCommandError(AUTHORITY_GRANT_FAILED_REASON) from exc
    return _authority_result(
        derived=derived,
        operation="grant",
        status=record.status.value,
        already_granted=already_granted,
        reactivated=reactivated,
    )


def _revoke_authority(
    derived: _DerivedMemoryOperationAuthority,
    *,
    actor_id: str | None,
) -> MemoryOperationAuthorityCommandResult:
    binding, scope = _binding_and_scope(
        derived.prepared,
        failure_reason=AUTHORITY_REVOKE_FAILED_REASON,
    )
    try:
        with runtime_authority_transaction(
            home=derived.app_home,
            runtime_loading_result=derived.runtime,
            storage_provider=derived.storage_provider,
        ) as (session, transaction):
            result = ScopedPermissionGrantService(
                grants=session.scoped_permissions,
                events=session.events,
                transactions=session,
            ).revoke_in_current_transaction(
                scope=transaction,
                caller_plugin_id=binding.caller_plugin_id,
                capability_name=binding.capability_name,
                risk_class=RiskClass.HIGH,
                authority_scope_schema_id=scope.schema_id,
                authority_scope_digest=scope.digest,
                actor_id=actor_id,
            )
    except TransactionOutcomeUnknownError as exc:
        raise MemoryOperationAuthorityOutcomeUnknown(
            AUTHORITY_REVOKE_OUTCOME_UNKNOWN_REASON
        ) from exc
    except (PermissionValidationError, ScopedPermissionValidationError) as exc:
        raise MemoryOperationAuthorityCommandError(str(exc)) from exc
    except Exception as exc:
        raise MemoryOperationAuthorityCommandError(AUTHORITY_REVOKE_FAILED_REASON) from exc
    status = (
        result.record.status.value
        if result.record is not None
        else ScopedPermissionGrantStatus.REVOKED.value
    )
    return _authority_result(
        derived=derived,
        operation="revoke",
        status=status,
        grant_found=result.grant_found,
        already_revoked=result.already_revoked,
    )


def _binding_and_scope(
    prepared: PreparedMemoryObserveParticipant | PreparedMemoryRecallParticipant,
    *,
    failure_reason: str,
) -> tuple[
    MemoryObserveBinding | MemoryRecallBinding,
    MemoryObserveAuthorityScope | MemoryRecallAuthorityScope,
]:
    if type(prepared) is PreparedMemoryObserveParticipant:
        if (
            type(prepared.binding) is not MemoryObserveBinding
            or type(prepared.authority_scope) is not MemoryObserveAuthorityScope
        ):
            raise MemoryOperationAuthorityCommandError(failure_reason)
    elif type(prepared) is PreparedMemoryRecallParticipant:
        if (
            type(prepared.binding) is not MemoryRecallBinding
            or type(prepared.authority_scope) is not MemoryRecallAuthorityScope
        ):
            raise MemoryOperationAuthorityCommandError(failure_reason)
    else:
        raise MemoryOperationAuthorityCommandError(failure_reason)
    if prepared.provider.risk_class is not RiskClass.HIGH:
        raise MemoryOperationAuthorityCommandError(failure_reason)
    return prepared.binding, prepared.authority_scope


def _authority_result(
    *,
    derived: _DerivedMemoryOperationAuthority,
    operation: str,
    status: str,
    already_granted: bool = False,
    reactivated: bool = False,
    grant_found: bool = False,
    already_revoked: bool = False,
) -> MemoryOperationAuthorityCommandResult:
    failure_reason = (
        AUTHORITY_GRANT_FAILED_REASON if operation == "grant" else AUTHORITY_REVOKE_FAILED_REASON
    )
    binding, scope = _binding_and_scope(
        derived.prepared,
        failure_reason=failure_reason,
    )
    selection = derived.prepared.selection
    return MemoryOperationAuthorityCommandResult(
        app_home=derived.app_home,
        operation=operation,
        caller_plugin_id=binding.caller_plugin_id,
        capability_name=binding.capability_name,
        risk_class=RiskClass.HIGH.value,
        provider_id=binding.provider_id,
        provider_plugin_id=binding.provider_plugin_id,
        participant_ordinal=selection.participant_ordinal,
        participant_required=selection.participant_required,
        binding_schema_id=binding.schema_id,
        binding_digest=binding.digest,
        authority_scope_schema_id=scope.schema_id,
        authority_scope_digest=scope.digest,
        status=status,
        already_granted=already_granted,
        reactivated=reactivated,
        grant_found=grant_found,
        already_revoked=already_revoked,
    )
