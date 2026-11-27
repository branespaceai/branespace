"""Closed OAuth refresh commands on one private, caller-pinned SQL owner.

Fixed commands return a provisional exact receipt without application callbacks.
The existing callback route keeps its precommit confirmation bracketed by the
native mutation witness. Generic observation APIs retain their independent guards.
"""

from contextlib import contextmanager
from dataclasses import dataclass, replace
from threading import get_ident
from types import MethodType

from branespace.data_layer.common.authorization_journal.ceremony.projection.ceremony_records import (
    AuthorizationCurrentFacts,
)
from branespace.data_layer.common.authorization_journal.phase.acquisition import (
    RefreshPhaseFrontier,
    RefreshPhaseReader,
    _pins,
)
from branespace.data_layer.common.transactions.phase import (
    DeferredStorageSession,
    _ClosedWriterExit,
    fixed_read_boundary,
    require_observation,
)
from branespace.kernel.ports.external_authorizations.ceremonies import (
    AuthorizationCeremonyConflict,
    AuthorizationCeremonyUnavailable,
)
from branespace.kernel.ports.substrate.transactions import TransactionScopeError
from branespace.plugin_api.contracts.connection_authorization_oauth_v1._authorization.credentials import (
    OAuthCredentialBundleMetadata,
)
from branespace.plugin_api.contracts.connection_authorization_oauth_v1._authorization.refresh import (
    maintenance_scope,
)
from branespace.plugin_api.contracts.connection_authorization_oauth_v1._authorization.refresh_commands import (
    DispatchRefresh,
    PublishRefreshCandidate,
    ReadRefreshCurrent,
    ReadRefreshReceipt,
    RecordRefreshCustody,
    ReserveRefresh,
    TraceRefresh,
    ValidateRefreshCandidate,
    build_refresh_reservation,
)
from branespace.plugin_api.contracts.connection_authorization_oauth_v1._authorization.refresh_environment import (
    OAuthRefreshEnvironment,
)
from branespace.plugin_api.contracts.connection_authorization_oauth_v1._journals.approval_events import (
    operation_authority,
)
from branespace.plugin_api.contracts.connection_authorization_oauth_v1._journals.effect_events import (
    trace_record,
)

_FACTORY = object()
_COMMANDS = (
    ReserveRefresh,
    DispatchRefresh,
    TraceRefresh,
    RecordRefreshCustody,
    ValidateRefreshCandidate,
    PublishRefreshCandidate,
)


@dataclass(frozen=True, slots=True)
class RefreshReadResult:
    current: AuthorizationCurrentFacts
    facts: object
    operation: object = None
    approval: object = None


@dataclass(frozen=True, slots=True)
class RefreshTransitionResult:
    value: object
    before: AuthorizationCurrentFacts
    reservation: object = None
    receipt: object = None


class ClosedRefreshPhase:
    """A fixed executor's private lifetime; never a callable's purity marker."""

    def __init__(self, factory, session, scope, observation, dialect):
        if factory is not _FACTORY:
            raise AuthorizationCeremonyUnavailable
        self.session, self.scope, self.observation = session, scope, observation
        self._dialect, self._thread = dialect, get_ident()
        self._closed, self._confirming, self._participants = False, False, None
        self._whole_command, self._command_failed = False, False
        self._exit_owner = (
            _ClosedWriterExit(session.transactions, scope)
            if scope is not None and dialect != "sqlite"
            else None
        )

    def require_scope(self, scope):
        if (
            self._closed
            or self._command_failed
            or scope is not self.scope
            or get_ident() != self._thread
            or self.session.transactions._storage_phase is not self
        ):
            raise TransactionScopeError("Closed refresh ownership is no longer active.")
        if scope is not None:
            if self._dialect == "sqlserver":
                # This fixed owner's native checkpoint separately verifies the
                # transaction identity. Its pure local scope checks do not need
                # the generic callback participant's extra native query.
                self.session.transactions._require_active_local(scope)
            else:
                self.session.transactions.require_active(scope)
        elif _statement_read_context(self.session, self._dialect, phase=self):
            pass
        elif self._dialect == "sqlite":
            if not self.session._connection.in_transaction:
                raise TransactionScopeError("Closed refresh snapshot ended early.")
        elif self._dialect == "postgresql":
            from psycopg.pq import TransactionStatus

            if self.session._connection.info.transaction_status != TransactionStatus.INTRANS:
                raise TransactionScopeError("Closed refresh snapshot ended early.")
        else:
            # Generic require_readable also checks native transaction identity:
            # it protects arbitrary participants. This fixed reader calls no
            # participant and never releases its transport. The owning snapshot
            # enforces its boundary checks; repeated pure getters need only the
            # exact owner's local lifetime here.
            transactions, connection = self.session.transactions, self.session._connection
            if (
                transactions._connection is not connection
                or transactions._uncertain
                or not transactions._reading
                or transactions._read_thread != self._thread
            ):
                raise TransactionScopeError("Closed refresh snapshot ended early.")
            if self._dialect == "oracle" and (
                connection.autocommit or not connection.transaction_in_progress
            ):
                raise TransactionScopeError("Closed refresh snapshot ended early.")
            if self._dialect == "mysql":
                from pymysql.constants.SERVER_STATUS import SERVER_STATUS_IN_TRANS

                if not connection.get_autocommit() or not (
                    connection.server_status & SERVER_STATUS_IN_TRANS
                ):
                    raise TransactionScopeError("Closed refresh snapshot ended early.")
            if self._dialect == "sqlserver" and not connection.autocommit:
                raise TransactionScopeError("Closed refresh snapshot ended early.")

    def finish(self):
        # The fixed executor never yields between commands. There is no opaque
        # participant here whose DML could be confused with these known writes.
        self.require_scope(self.scope)

    def accept_owned_writes(self, scope):
        self.require_scope(scope)
        if scope is None or self._confirming:
            raise TransactionScopeError("Closed refresh cannot acknowledge participant writes.")

    def checkpoint(self, scope):
        self.require_scope(scope)
        transactions = self.session.transactions
        value = (
            transactions.mutation_witness()
            if self._dialect == "sqlite"
            else transactions._callback_witness()
        )
        if value is None:
            raise TransactionScopeError("Closed refresh confirmation has no mutation witness.")
        return self, value

    def require_unchanged(self, scope, checkpoint):
        if type(checkpoint) is not tuple or len(checkpoint) != 2 or checkpoint[0] is not self:
            raise TransactionScopeError("Closed refresh confirmation belongs to another phase.")
        current = self.checkpoint(scope)
        if current != checkpoint:
            raise TransactionScopeError("Closed refresh confirmation changed its transaction.")
        return current[1]

    def run_internal(self, scope, callback, args, kwargs):
        self.require_scope(scope)
        if (
            self._confirming
            or type(callback) is not MethodType
            or callback.__self__ is not self._participants
            or callback.__func__
            not in (
                _Participants.parents,
                _Participants.effect_current,
                _Participants.reserve_current,
                _Participants.denied,
            )
        ):
            raise AuthorizationCeremonyUnavailable
        return callback(*args, **kwargs)

    def close(self):
        self._closed, self._participants = True, None
        if self._exit_owner is not None:
            self._exit_owner.close()


def closed_phase(value):
    return type(value) is ClosedRefreshPhase


def owns_whole_command(journal, scope):
    """Only the callback-free executor may replace a fragment with whole abort."""
    phase = journal._transactions._storage_phase
    if not closed_phase(phase) or not phase._whole_command:
        return False
    phase.require_scope(scope)
    if (
        scope is None
        or phase._confirming
        or type(phase._participants) is not _Participants
        or phase._participants.store is not journal
        or phase.session.transactions is not journal._transactions
        or phase.session._connection is not journal._db
        or journal._projection._observed_phase is not phase
        or journal._projection._journal is not journal
    ):
        raise TransactionScopeError("Fixed refresh mutation belongs to another command.")
    return True


def _reader(owner):
    if owner._oauth_refresh_reader is None:
        owner._oauth_refresh_reader = owner._session.oauth_refresh_reader()
    if type(owner._oauth_refresh_reader) is not RefreshPhaseReader:
        raise AuthorizationCeremonyUnavailable
    return owner._oauth_refresh_reader


def share_selectors(owner, other):
    """Share only immutable query coordinates, never acquired facts or grants."""
    if (
        type(owner) is not DeferredStorageSession
        or type(other) is not DeferredStorageSession
        or owner is other
        or owner._closed
        or other._closed
        or owner._source_only
        or other._source_only
        or owner._resource_only
        or other._resource_only
        or owner._entered
        or other._entered
        or owner._thread != get_ident()
        or other._thread != get_ident()
    ):
        raise AuthorizationCeremonyUnavailable
    target, source = _reader(owner), _reader(other)
    if (
        target._pins != source._pins
        or target._components.dialect != source._components.dialect
        or target._components.namespace_pin != source._components.namespace_pin
    ):
        raise AuthorizationCeremonyUnavailable
    if target._coordinate not in (None, source._coordinate):
        raise AuthorizationCeremonyUnavailable
    if target._roots is not None and target._roots != source._roots:
        raise AuthorizationCeremonyUnavailable
    target._coordinate, target._roots, target._planned = (
        source._coordinate,
        source._roots,
        source._planned,
    )


@contextmanager
def _owned(owner):
    if (
        type(owner) is not DeferredStorageSession
        or owner._closed
        or owner._entered
        or owner._source_only
        or owner._resource_only
        or owner._thread != get_ident()
    ):
        raise TransactionScopeError("Closed refresh owner is unavailable or active.")
    owner._entered = owner._used = True
    try:
        owner._session._require_read_participants()
        if owner._session.transactions._storage_phase is not None:
            raise TransactionScopeError("Closed refresh requires a fresh storage phase.")
        yield owner._session, _reader(owner)
        if owner._closed:
            raise TransactionScopeError("Closed refresh owner closed during work.")
        owner._session._require_read_participants()
    except BaseException:
        if owner._session._idle_proof is not None:
            owner._session._idle_proof.fail()
        raise
    finally:
        owner._entered = False


@contextmanager
def _bound_phase(session, scope, observation, dialect):
    identity, revision, history = _pins(session)
    require_observation(observation, identity=identity, revision=revision, history=history)
    phase = ClosedRefreshPhase(_FACTORY, session, scope, observation, dialect)
    session.transactions._storage_phase = phase
    session._preparation_snapshot_active = scope is None
    try:
        yield phase
        phase.finish()
    finally:
        session._preparation_snapshot_active = False
        session.transactions._storage_phase = None
        phase.close()


def _statement_read_context(session, dialect, *, phase=None):
    if dialect == "sqlite":
        from branespace.data_layer.sqlite.transactions.fixed_reads import (
            _ResourceSession,
            require_statement_context,
        )
    elif dialect == "postgresql":
        from branespace.data_layer.postgresql.transactions.fixed_reads import (
            _ResourceSession,
            require_statement_context,
        )
    else:
        return False
    if type(session) is not _ResourceSession:
        return False
    require_statement_context(session, phase=phase)
    return True


def read_current(owner, request):
    if type(request) not in (ReadRefreshCurrent, ReadRefreshReceipt):
        raise AuthorizationCeremonyConflict
    with _owned(owner) as (session, reader):
        proof = session._idle_proof
        if proof is not None:
            proof.begin_snapshot()
        if owner._refresh_only and _statement_read_context(session, reader._components.dialect):
            result = _read_current_facts(session, reader, request)
            _statement_read_context(session, reader._components.dialect)
        elif reader._components.dialect == "oracle" and owner._refresh_only:
            from branespace.data_layer.oracle.transactions.refresh_reads import read_current

            result = read_current(owner, request)
        elif reader._components.dialect == "mysql" and owner._refresh_only:
            from branespace.data_layer.mysql.transactions.refresh_reads import read_current

            result = read_current(owner, request)
        elif reader._components.dialect == "sqlserver" and owner._refresh_only:
            from branespace.data_layer.sqlserver.transactions.refresh_reads import read_current

            result = read_current(owner, request)
        else:
            with fixed_read_boundary(session, reader._components.dialect):
                result = _read_current_facts(session, reader, request)
        if proof is not None:
            proof.settle_snapshot()
        return result


def _read_current_facts(session, reader, request):
    """Fixed acquisition and pure joins inside the adapter's owned snapshot."""
    receipt = request.expected_event if type(request) is ReadRefreshReceipt else None
    if receipt is not None:
        request = request.current
    observation, facts = reader.acquire(
        session,
        connection_id=request.connection_id,
        profile_id=request.profile_id,
        operation_id=request.operation_id,
        plugin_ids=request.plugin_ids,
        runtime_cursor=request.runtime_cursor,
        live=receipt is None,
        planned_operation_id=request.planned_operation_id,
        planned_effect_id=request.planned_effect_id,
        fresh_after_epoch_ms=request.fresh_after_epoch_ms,
        _receipt=receipt,
    )
    with _bound_phase(session, None, observation, reader._components.dialect) as phase:
        current = AuthorizationCurrentFacts.from_state(
            facts.ceremony.authorization_id, facts.ceremony.state
        )
        result = RefreshReadResult(current, facts)
        if request.expected_effect is not None:
            participants = _Participants(phase, None, facts, current, None, None)
            store = participants.open_store()
            with store.observe_current_facts(facts.ceremony):
                effects = store.metadata_effects(
                    require_effect_current=participants.denied,
                    require_result=participants.denied,
                )
                current, operation, approval = effects.inspect_current(
                    expected=request.expected_effect
                )
                if operation.record != request.expected_operation:
                    raise AuthorizationCeremonyConflict
                result = RefreshReadResult(current, facts, operation, approval)
        return result


class _Participants:
    """Only fixed validators selected internally by the closed command owner."""

    def __init__(self, phase, environment, facts, before, operation, invocation):
        self.phase, self.environment, self.facts, self.before = phase, environment, facts, before
        self.operation, self.invocation, self.store = operation, invocation, None
        phase._participants = self
        self.approval = self.ceremony_operation = self.ceremony_effect = None
        if before.binding is not None:
            self.approval = next(
                a
                for a in before.approvals
                if a.digest == before.binding["ceremony_approval_digest"]
            )
            original_id = self.approval.payload["operation_id"]
            self.ceremony_operation = next(
                o for o in before.operations if o.record.payload["operation_id"] == original_id
            )
            self.ceremony_effect = next(
                e
                for e in before.effects
                if e.record.payload["operation_id"] == original_id
                and e.pending is not None
                and e.record.kind == "code_exchange"
            )

    def open_store(self):
        self.store = self.phase.session.authorization_ceremony_store(
            require_parents_current=self.parents,
            require_presenter_decision=self.denied,
            require_coordinator_start=self.denied,
        )
        return self.store

    def denied(self, *args, **kwargs):
        raise AuthorizationCeremonyUnavailable

    def parents(self, operation, approval, scope):
        self.phase.require_scope(scope)
        if operation != self.operation or approval != self.approval:
            raise AuthorizationCeremonyConflict
        self.environment.require_parents(
            operation=self.ceremony_operation.record,
            approval=approval,
            pending=self.ceremony_effect.pending,
        )
        self.store.require_recipient_current(self.before.pointer["binding_digest"])
        self.store.require_refresh_grant(
            authority=self.invocation.payload["authority_scope"],
            revision=self.invocation.payload["grant_event_revision"],
        )

    def reserve_current(self, invocation, operation, approval, scope):
        self.phase.require_scope(scope)
        if (
            invocation != self.invocation
            or operation.record != self.operation
            or approval != self.approval
        ):
            raise AuthorizationCeremonyConflict
        self.environment.require_policy()

    def effect_current(self, invocation, operation, approval, lease, scope):
        self.reserve_current(invocation, operation, approval, scope)
        if lease.operation_id != self.operation.payload["operation_id"]:
            raise AuthorizationCeremonyConflict

    def current(self):
        current = self.store.get_current_operation(self.operation.payload["operation_id"])
        if current is None or current.authorization_id != self.before.authorization_id:
            raise AuthorizationCeremonyConflict
        operation = next((o for o in current.operations if o.record == self.operation), None)
        if (
            operation is None
            or operation.state.stage != "refreshing"
            or current.lease.operation_id != self.operation.payload["operation_id"]
            or current.lease.unresolved
        ):
            raise AuthorizationCeremonyConflict
        return (
            current,
            operation,
            operation_authority(current.approvals, operation, current.binding),
        )


def _require_inputs(environment, facts):
    inputs = facts.inputs
    if inputs is None or environment.runtime_history != facts.frontier.storage_observation.history:
        raise AuthorizationCeremonyUnavailable
    environment.require_current_inputs(
        source=inputs.source,
        connection=inputs.connection,
        connection_revision=inputs.connection_revision,
        registration=inputs.registration,
        selection=inputs.selection,
        activations=facts.activations,
    )


def _execute(request, participants, observed):
    store, scope, before = participants.store, participants.phase.scope, participants.before
    if type(request) is ReserveRefresh:
        validation = next(
            v for v in before.validations if v.digest == before.pointer["validation_fact_digest"]
        )
        metadata = OAuthCredentialBundleMetadata(validation.payload["candidate_metadata"])
        authority = maintenance_scope(binding=before.binding, approval=participants.approval)
        plan = build_refresh_reservation(
            request,
            lifecycle=before.lifecycle,
            lease=before.lease,
            binding=before.binding,
            pointer=before.pointer,
            metadata=metadata,
            approval=participants.approval,
            ceremony_operation=participants.ceremony_operation,
            ceremony_effect=participants.ceremony_effect,
            grant_event_revision=store.require_refresh_grant(authority=authority),
            activated_manifest_digest=participants.environment.activated_manifest_digest,
            runtime_artifact_revision=participants.environment.runtime_artifact_revision,
        )
        if plan is None:
            return RefreshTransitionResult(before, before)
        participants.operation, participants.invocation = plan.operation, plan.invocation
        result = store.reserve_refresh(
            scope=scope,
            expected=before,
            operation=plan.operation,
            invocation=plan.invocation,
            require_current=participants.reserve_current,
        )
        return RefreshTransitionResult(result, before, plan)
    current, operation, _ = participants.current()
    required_result = participants.denied
    if type(request) is TraceRefresh:
        required_result = observed.result_evidence(
            request.invocation, request.result_commitment_digest
        )
    effects = store.metadata_effects(
        require_effect_current=participants.effect_current, require_result=required_result
    )
    if type(request) is DispatchRefresh:
        result = effects.dispatch(scope=scope, expected=request.expected_effect)
    elif type(request) is TraceRefresh:
        result = effects.trace(
            scope=scope,
            expected=request.expected_effect,
            trace=trace_record(
                request.expected_effect, result_commitment_digest=request.result_commitment_digest
            ),
        )
    elif type(request) in (RecordRefreshCustody, ValidateRefreshCandidate):
        entries = tuple(
            entry
            for entry in current.custody
            if entry.record["operation_id"] == request.operation.payload["operation_id"]
            and entry.record["bundle_kind"] == "credential"
        )
        if len(entries) != 1 or entries[0].state.status != "reserved":
            raise AuthorizationCeremonyConflict
        selected = entries[0]
        if type(request) is ValidateRefreshCandidate:
            from branespace.data_layer.common.authorization_journal.ceremony.commands.completion_write import (
                validate_refresh_candidate,
            )

            # Vault I/O already completed. Record its exact evidence and the
            # existing candidate validation atomically, before the separate
            # publication transaction. A rejected validation keeps neither.
            result = validate_refresh_candidate(
                store,
                scope=scope,
                current=current,
                operation=operation,
                expected=selected,
                metadata=request.metadata,
                evidence_digest=request.evidence_digest,
                observed=observed,
            )
        else:
            result = store.observe_custody(
                scope=scope,
                expected=selected,
                successor="written",
                operation_id=request.operation.payload["operation_id"],
                evidence_digest=request.evidence_digest,
                require_evidence=observed.custody_evidence(
                    selected, "written", request.evidence_digest
                ),
            )
    else:
        from branespace.data_layer.common.authorization_journal.ceremony.commands.completion_write import (
            publish_refresh_candidate,
        )

        result = publish_refresh_candidate(
            store,
            scope=scope,
            current=current,
            operation=operation,
            validation=request.validation,
            metadata=request.metadata,
            evidence_digest=request.evidence_digest,
            observed=observed,
        )
    return RefreshTransitionResult(result, before)


def execute_transition(owner, request, *, environment, confirm=None):
    if (
        type(request) not in _COMMANDS
        or type(environment) is not OAuthRefreshEnvironment
        or confirm is not None
        and not callable(confirm)
        or confirm is None
        and (type(owner) is not DeferredStorageSession or not owner._refresh_only)
    ):
        raise AuthorizationCeremonyConflict
    if type(request) is not ReserveRefresh and (
        request.operation.payload["connection_id"] != environment.connection_id
        or request.operation.payload["authorization_profile_id"] != environment.profile_id
    ):
        raise AuthorizationCeremonyConflict
    with _owned(owner) as (session, reader):
        with session.transactions.transaction() as scope:
            original = session.transactions.phase_checkpoint(scope) if confirm is None else None
            reserve, live = (
                type(request) is ReserveRefresh,
                type(request) is not RecordRefreshCustody,
            )
            observation, facts = reader.acquire(
                session,
                connection_id=environment.connection_id,
                profile_id=environment.profile_id,
                operation_id=None if reserve else request.operation.payload["operation_id"],
                plugin_ids=environment.plugin_ids if live else (),
                runtime_cursor=environment.runtime_cursor if live else None,
                planned_operation_id=request.operation_id if reserve else None,
                planned_effect_id=request.effect_id if reserve else None,
                live=live,
            )
            if live:
                _require_inputs(environment, facts)
            if confirm is None:
                session.transactions.require_phase_unchanged(scope, original)
            with _bound_phase(session, scope, observation, reader._components.dialect) as phase:
                phase._whole_command = confirm is None
                before = AuthorizationCurrentFacts.from_state(
                    facts.ceremony.authorization_id, facts.ceremony.state
                )
                participants = _Participants(
                    phase,
                    environment,
                    facts,
                    before,
                    None if reserve else request.operation,
                    None if reserve else request.invocation,
                )
                store = participants.open_store()
                with store.observe_current_facts(facts.ceremony) as observed:
                    result = _execute(request, participants, observed)
                    if confirm is None:
                        from .receipts import final_event

                        result = replace(result, receipt=final_event(store, before))
                checkpoint = phase.checkpoint(scope)
                confirmed_witness = checkpoint[1]
                if confirm is not None:
                    phase._confirming = True
                    if phase._exit_owner is not None:
                        phase._exit_owner.suspend()
                    try:
                        current = confirm(facts)
                    finally:
                        confirmed_witness = phase.require_unchanged(scope, checkpoint)
                        phase._confirming = False
                        if phase._exit_owner is not None:
                            phase._exit_owner.resume()
                    identity, revision, history = _pins(session)
                    if type(
                        current
                    ) is not RefreshPhaseFrontier or not facts.frontier.same_dependencies(current):
                        raise AuthorizationCeremonyUnavailable
                    require_observation(
                        current.storage_observation,
                        identity=identity,
                        revision=revision,
                        history=history,
                    )
                    if current.storage_observation.cursor.sequence < observation.cursor.sequence:
                        raise AuthorizationCeremonyUnavailable
                if owner._closed:
                    raise TransactionScopeError("Closed refresh owner closed before commit.")
                session._require_read_participants()
                # No application code runs after this seal: the private phase
                # closes and its native UOW immediately resumes to COMMIT. Its
                # generic normal-exit path otherwise reads a fresh identity.
                if phase._exit_owner is not None:
                    phase._exit_owner.seal(confirmed_witness)
        return result
