"""Explicit selected-storage observation ownership, never cross-phase reuse."""

from contextlib import contextmanager
from dataclasses import dataclass
from threading import get_ident

from branespace.data_layer.transactions import poison_failed_fragment as poison_failed_fragment
from branespace.data_layer.transactions.admission import (
    CurrentStorageObservation,
    _CurrentPhaseReads,
    _storage_admission_pin,
    fixed_current_read,
    native_visit_observation,
    require_observation,
    retained_writer_confirmation,
)
from branespace.data_layer.transactions.admission import (
    fixed_read_boundary as fixed_read_boundary,
)
from branespace.data_layer.transactions.admission_rows import (
    initial_writer_admission,
    refresh_local_checkpoint,
)
from branespace.data_layer.transactions.admission_rows import (
    read_observed_record as read_observed_record,
)
from branespace.data_layer.transactions.admission_rows import (
    read_observed_set as read_observed_set,
)
from branespace.data_layer.transactions.admission_rows import (
    repository_write as repository_write,
)
from branespace.data_layer.transactions.observations import TransactionObservations
from branespace.kernel.domain.substrate.storage import (
    CoreStorageUnavailable,
    CoreStoreIdentity,
)
from branespace.kernel.ports.substrate.transactions import TransactionScopeError


@dataclass(frozen=True, slots=True)
class _ConfirmedWriterExit:
    issuer: object
    transactions: object
    connection: object
    scope: object
    native_witness: object
    thread: int


class _ClosedWriterExit:
    """Private fixed-executor bookkeeping, never a public callback exemption.

    The fixed owner seals only after checking its final native witness, then
    closes without running application code before the UOW consumes the seal.
    Private host internals are not a sandbox against Python introspection.
    """

    __slots__ = (
        "transactions",
        "connection",
        "scope",
        "thread",
        "_closed",
        "_receipt",
        "_suspended",
        "_command_phase",
        "_pending_writes",
    )

    def __init__(self, transactions, scope, *, command_phase=None):
        self.transactions, self.connection = transactions, transactions._connection
        self.scope, self.thread = scope, get_ident()
        self._closed, self._receipt, self._suspended = False, None, False
        self._command_phase, self._pending_writes = command_phase, False
        self._require_owner()
        if command_phase is not None and (
            type(command_phase) is not StorageObservationPhase
            or command_phase.scope is not scope
            or transactions._storage_phase is not command_phase
        ):
            raise TransactionScopeError("Fixed command belongs to another observation phase.")
        if getattr(transactions, "_closed_writer_lifetime", None) is not None:
            raise TransactionScopeError("A fixed writer lifetime is already registered.")
        transactions._closed_writer_lifetime = self

    def _require_owner(self):
        if (
            self.scope is None
            or self.transactions._connection is not self.connection
            or self.transactions._scope is not self.scope
            or self.scope.manager is not self.transactions
            or self.scope.connection is not self.connection
            or self.scope.thread_id != self.thread
            or self.scope.outcome != "active"
            or self.thread != get_ident()
            or self.transactions._uncertain
            or self._command_phase is not None
            and self.transactions._storage_phase is not self._command_phase
        ):
            raise TransactionScopeError("Closed writer exit belongs to an inactive owner.")

    def seal(self, native_witness):
        self._require_owner()
        if (
            self._closed
            or self._suspended
            or self._receipt is not None
            or native_witness is None
            or self._command_phase is not None
        ):
            raise TransactionScopeError("Closed writer exit cannot be sealed again.")
        receipt = _ConfirmedWriterExit(
            self, self.transactions, self.connection, self.scope, native_witness, self.thread
        )
        self._receipt = self.scope._closed_writer_exit = receipt

    def suspend(self):
        self._require_owner()
        if self._closed or self._suspended:
            raise TransactionScopeError("Fixed writer participant boundary is unavailable.")
        self._suspended = True

    def resume(self):
        self._require_owner()
        if self._closed or not self._suspended:
            raise TransactionScopeError("Fixed writer participant boundary is unavailable.")
        self._suspended = False

    def observe_command(self, checkpoint):
        """Reconcile known repository writes before a callback or command return.

        The supplied checkpoint is freshly acquired by the phase owner. This
        never acknowledges callback work: the lifetime is suspended while a
        participant runs and its before/after witnesses must compare equal.
        """
        self._require_owner()
        phase = self._command_phase
        if (
            phase is None
            or self._closed
            or self._suspended
            or self.transactions._storage_phase is not phase
            or type(checkpoint) is not tuple
            or len(checkpoint) != 2
            or checkpoint[0] is not phase
            or checkpoint[1] is None
        ):
            raise TransactionScopeError("Fixed command observation is unavailable.")
        if not self._pending_writes and checkpoint != phase._accepted:
            raise TransactionScopeError("Fixed command changed outside its repository writes.")
        phase._accepted, self._pending_writes = checkpoint, False

    def close(self):
        self._closed = True
        if getattr(self.transactions, "_closed_writer_lifetime", None) is self:
            self.transactions._closed_writer_lifetime = None


class _ClosedCommandPhase:
    """One fixed command's exact writer, never a marker for host callbacks."""

    def __init__(self, session, scope, observation, dialect, *, parent=None):
        if parent is not None and (
            type(parent) is not StorageObservationPhase
            or parent.session is not session
            or parent.scope is not scope
            or parent.observation is not observation
            or session.transactions._storage_phase is not parent
        ):
            raise TransactionScopeError("The fixed command requires its enclosing writer.")
        self.parent = parent
        self.session, self.scope, self.observation = session, scope, observation
        self._dialect, self._thread, self._closed = dialect, get_ident(), False
        self._exit_owner = (
            None
            if dialect == "sqlite"
            else _ClosedWriterExit(
                session.transactions,
                scope,
            )
        )

    def require_scope(self, scope):
        transactions = self.session.transactions
        if (
            self._closed
            or scope is not self.scope
            or scope is None
            or self._thread != get_ident()
            or transactions._storage_phase is not self
        ):
            raise TransactionScopeError("Closed resource writer is unavailable.")
        transactions.require_active(scope)

    def finish(self):
        self.require_scope(self.scope)

    def accept_owned_writes(self, scope):
        self.require_scope(scope)

    def witness(self):
        self.finish()
        transactions = self.session.transactions
        value = (
            transactions.mutation_witness()
            if self._dialect == "sqlite"
            else (transactions._callback_witness())
        )
        if value is None:
            raise ValueError("oauth_direct_native_witness_unavailable")
        return value

    def read_checkpoint(self, scope):
        """Witness the original adapter's read-only interval inside this command."""
        from .canonical_commands import FixedPromptObservation

        self.require_scope(scope)
        loan = getattr(self, "_prompt_observation_loan", None)
        if type(loan) is FixedPromptObservation:
            witness = loan._read_witness()
            if witness is not None:
                return self, loan, witness
        return self, None, self.witness()

    def require_read_unchanged(self, scope, checkpoint):
        current = self.read_checkpoint(scope)
        if current == checkpoint:
            return
        # Starting another writer retires prompt reuse process-wide. Its signal
        # can arrive during this SELECT while our native transaction stays fixed.
        # Keep the checkpoints distinct for caching, but accept the fresh native
        # witness for this read when only the prompt generation changed.
        from .canonical_commands import FixedPromptObservation

        loan = getattr(self, "_prompt_observation_loan", None)
        if (
            type(loan) is FixedPromptObservation
            and current[1] is None
            and checkpoint == (self, loan, current[2])
            and loan.active
            and not loan.writing
            and loan.interval.depth == 1
        ):
            proof = loan.proofs.get("authorization")
            if proof is not None and proof.local_owner.prompt_generation != loan.generation:
                return
        raise TransactionScopeError("The native command changed during its read.")

    def close(self):
        self._closed = True
        if self._exit_owner is not None:
            self._exit_owner.close()


def closed_writer_lifetime_active(transactions, scope):
    """Recognize only the registered fixed owner between participant boundaries."""
    issuer = getattr(transactions, "_closed_writer_lifetime", None)
    if issuer is None:
        return False
    if type(issuer) is not _ClosedWriterExit or issuer.transactions is not transactions:
        raise TransactionScopeError("Fixed writer lifetime is invalid.")
    issuer._require_owner()
    if issuer.scope is not scope:
        raise TransactionScopeError("Fixed writer lifetime belongs to another scope.")
    return not issuer._closed and not issuer._suspended and transactions._storage_phase is not None


def _active_command_owner(phase):
    transactions = getattr(phase.session, "transactions", None)
    if not closed_writer_lifetime_active(transactions, phase.scope):
        return None
    issuer = transactions._closed_writer_lifetime
    return issuer if issuer._command_phase is phase else None


def consume_closed_writer_exit(transactions, scope):
    """Consume the exact fixed owner's last check, once, at native UOW exit."""
    receipt = getattr(scope, "_closed_writer_exit", None)
    if receipt is None:
        return False
    scope._closed_writer_exit = None
    if type(receipt) is not _ConfirmedWriterExit or type(receipt.issuer) is not _ClosedWriterExit:
        raise TransactionScopeError("Closed writer exit evidence is invalid.")
    issuer = receipt.issuer
    registered, issuer._receipt = issuer._receipt, None
    issuer._require_owner()
    if (
        registered is not receipt
        or not issuer._closed
        or receipt.transactions is not transactions
        or receipt.connection is not transactions._connection
        or receipt.scope is not scope
        or receipt.thread != get_ident()
        or receipt.native_witness is None
        or transactions._storage_phase is not None
    ):
        raise TransactionScopeError("Closed writer exit evidence belongs to another owner.")
    return True


_VALIDATE_OBSERVATION = require_observation


def observed_current_history(reader, *, scope=None):
    """Use the exact reader owner's admitted history only within its live phase.

    This shares the phase's acquisition, not a cache across transactions. The
    owner still verifies mutations and independently confirms current storage
    before releasing its result. Standalone readers acquire their own evidence.
    """
    transactions = reader._transactions
    phase = getattr(transactions, "_storage_phase", None)
    if phase is None:
        return None
    if (
        type(phase) is not StorageObservationPhase
        or type(phase.session.history) is not type(reader)
        or phase.session.history._transactions is not transactions
        or phase.session.history._connection is not reader._connection
        or phase.session.transactions is not transactions
        or phase.session._connection is not reader._connection
        or transactions._connection is not reader._connection
        or scope is not None
        and scope is not phase.scope
    ):
        raise TransactionScopeError("History observation belongs to another storage owner.")
    phase.require_scope(phase.scope)
    history = phase.observation.history
    expected_store_id = getattr(reader, "_expected_store_id", None)
    if expected_store_id is not None and expected_store_id != history.identity.store_id:
        raise CoreStorageUnavailable("History observation belongs to another store.")
    return history


def require_read_observation(transactions, connection, *, allow_writer=False):
    """Join a getter's exact phase owner without repeating its native witness.

    This is a getter lifetime check, never a callback or release checkpoint.
    Those boundaries must still invoke the adapter's fresh native observation.
    Writer getters may opt in; writes and explicit authority checks keep their
    native guards. This shares ownership, never cached records across writes.
    Input acquisition can share only that lifetime, before any admission or
    record is reusable. Ordinary snapshots and closed specialized phases keep
    their guards.
    """
    phase = getattr(transactions, "_storage_phase", None)
    if phase is None:
        phase = getattr(transactions, "_read_acquisition", None)
    if type(phase) is not StorageObservationPhase or phase.scope is not None and not allow_writer:
        return False
    if (
        transactions._connection is not connection
        or phase.session._connection is not connection
        or phase.session.transactions is not transactions
        or transactions._scope is not phase.scope
        or transactions._uncertain
        or getattr(transactions, "_observation_retired", False)
        or getattr(transactions, "_read_retired", False)
    ):
        raise TransactionScopeError("Read observation belongs to an unavailable storage owner.")
    phase.require_scope(phase.scope)
    return True


def observed_preparation_cursor(reader):
    """Lend admission and the event head to the same phase's invalidation reader.

    Changed writers and standalone readers acquire fresh admission. An exact
    immutable cut or unchanged protected writer may lend its entry history.
    """
    transactions = reader._transactions
    if transactions is not None and (
        getattr(transactions, "_connection", None) is not reader._connection
    ):
        raise TransactionScopeError("Preparation observation belongs to another storage owner.")
    phase = getattr(transactions, "_storage_phase", None)
    if phase is None:
        return None
    if (
        type(phase) is not StorageObservationPhase
        or phase.session.preparation_changes is not reader
        or phase.session.transactions is not transactions
        or phase.session._connection is not reader._connection
        or transactions._connection is not reader._connection
    ):
        raise TransactionScopeError("Preparation observation belongs to another storage owner.")
    phase.require_scope(phase.scope)
    observation = phase.observation if phase.scope is None else initial_writer_admission(phase)
    if observation is None:
        return None
    for expected, actual in (
        (getattr(reader, "_expected_identity", None), observation.history.identity),
        (getattr(reader, "_expected_store_id", None), observation.history.identity.store_id),
        (reader._expected_history, observation.history),
        (reader._expected_revision, observation.revision),
    ):
        if expected is not None and expected != actual:
            raise CoreStorageUnavailable("Preparation observation changed its storage admission.")
    return observation


class _AdmittedReadCompletion:
    """Past read-release evidence, never authority for a later effect or phase."""

    def __init__(self):
        self._thread = get_ident()
        self._unchanged = False

    def unchanged(self):
        return self._thread == get_ident() and self._unchanged


class DeferredStorageSession:
    """Opaque transport owner; ordinary participants are released only after admission.

    Only a trusted, closed host acquisition receives the private session. It may
    read supplied current facts but cannot authorize their release. The native
    observation phase independently validates the previously captured pins.
    """

    __slots__ = (
        "_selection_namespace",
        "_tool_readback_id",
        "_session",
        "_closed",
        "_entered",
        "_oauth_refresh_reader",
        "_refresh_only",
        "_oauth_source_reader",
        "_source_only",
        "_resource_only",
        "_used",
        "_thread",
        "_acquire_current",
        "_confirmation_factory",
        "_current_confirmation",
        "_admission",
        "_private_read",
        "_worker_read",
    )

    def __init__(self, session, *, acquire_current=None, confirmation_factory=None):
        self._session, self._closed, self._entered = session, False, False
        self._oauth_refresh_reader = None
        self._oauth_source_reader = None
        self._source_only = False
        self._resource_only = False
        self._refresh_only = self._used = False
        self._thread = get_ident()
        self._acquire_current = acquire_current
        self._confirmation_factory = confirmation_factory
        self._current_confirmation = None
        self._admission = _storage_admission_pin(session)
        self._private_read = None
        self._worker_read = False
        self._selection_namespace = None
        self._tool_readback_id = None

    def select_context_selection_window(self, conversation_id):
        from branespace.kernel.domain.agents.sessions.session_turns import validate_uuid

        if (
            self._closed
            or self._entered
            or self._used
            or self._refresh_only
            or self._source_only
            or self._resource_only
            or self._thread != get_ident()
        ):
            raise TransactionScopeError("Context selection requires an unopened storage phase.")
        self._selection_namespace = validate_uuid("conversation_id", conversation_id)

    def select_worker_candidates(self):
        if (
            self._closed
            or self._entered
            or self._used
            or self._refresh_only
            or self._source_only
            or self._resource_only
            or self._thread != get_ident()
        ):
            raise TransactionScopeError("Worker candidates require an unopened storage phase.")
        self._worker_read = True

    def select_preparation_conversation(self, request):
        if self._private_read is None:
            self.select_private_conversation(request)

    def select_private_conversation(self, request):
        from branespace.kernel.ports.agents.personal_turns import PersonalConversationRead

        if (
            type(request) is not PersonalConversationRead
            or self._closed
            or self._entered
            or self._used
            or self._refresh_only
            or self._source_only
            or self._resource_only
            or self._thread != get_ident()
        ):
            raise TransactionScopeError("Private conversation requires an unopened storage phase.")
        self._private_read = request

    @contextmanager
    def transaction(self):
        """Admit a generic writer inside its native transaction, without a prior read.

        The ordinary session owns entry/exit admission and native custody. This
        installs no observation or command exemption: repository writes and
        callback checkpoints retain their ordinary transaction semantics.
        """
        if (
            self._closed
            or self._entered
            or self._refresh_only
            or self._source_only
            or self._resource_only
            or self._thread != get_ident()
        ):
            raise TransactionScopeError("Storage writer owner is unavailable or active.")
        if _storage_admission_pin(self._session) != self._admission:
            raise CoreStorageUnavailable("Storage writer changed its captured admission.")
        session = self._session
        self._entered = self._used = True
        try:
            with session.transaction() as scope:
                yield session, scope
                if self._closed:
                    raise TransactionScopeError("Storage writer owner closed before commit.")
                if _storage_admission_pin(self._session) != self._admission:
                    raise CoreStorageUnavailable("Storage writer changed its captured admission.")
        finally:
            self._entered = False

    @contextmanager
    def admitted_read(self, *, runtime_hint=None, profile_hint=None):
        """Share one current admission inside one fresh coherent read snapshot.

        Only the adapter supplies acquisition. Every call opens a fresh phase;
        no observed fact is retained between calls or claimed current at release.
        Observed history never replaces a pin; native guards and cleanup remain.
        """
        with self._admitted_phase(
            writer=False, runtime_hint=runtime_hint, profile_hint=profile_hint
        ) as (
            session,
            _,
            history,
        ):
            yield session, history

    @contextmanager
    def admitted_read_for_runtime_cursor(self, cursor):
        """Share a publication's unmodified runtime suffix with this one read visit."""
        from branespace.data_layer.transactions.admission import runtime_cursor_reader
        from branespace.kernel.domain.extensions.preparation_changes import (
            ProfilePreparationChangeCursor,
        )

        if type(cursor) is not ProfilePreparationChangeCursor or not runtime_cursor_reader(self):
            with self.admitted_read() as result:
                yield result
            return
        with self._admitted_phase(writer=False, runtime_cursor=cursor) as (session, _, history):
            phase = session.transactions._storage_phase
            if (
                type(phase) is not StorageObservationPhase
                or phase.session is not session
                or phase.scope is not None
            ):
                raise TransactionScopeError("Runtime cursor belongs to another read phase.")
            phase._runtime_cursor = (session.preparation_changes, phase.observation, cursor)
            yield session, history

    @contextmanager
    def admitted_read_with_completion(self):
        """Also report whether the committed prefix stayed unchanged at release.

        The completion stays false until independent confirmation and native
        cleanup succeed. It only describes this read's release instant; it must
        not replace current admission or authority checks for subsequent work.
        """
        completion = _AdmittedReadCompletion()
        with self._admitted_phase(writer=False, completion=completion) as (session, _, history):
            yield session, history, completion

    @contextmanager
    def admitted_transaction(self, *, defer_unstarted=False, runtime_hint=None, profile_hint=None):
        """Admit one writer; owned commands acknowledge only their own changes.

        Serialized writer custody protects admission through commit. Final
        storage validation stays in that writer, without a second transport.
        The phase rejects unacknowledged writes, including callback savepoint DML.
        """
        with self._admitted_phase(
            writer=True,
            defer_unstarted=defer_unstarted,
            runtime_hint=runtime_hint,
            profile_hint=profile_hint,
        ) as result:
            yield result

    @contextmanager
    def command_reservation(
        self, now, *, defer_unstarted=False, runtime_hint=None, profile_hint=None
    ):
        """Read due receipt expiry in the reservation writer's ordinary entry statement."""
        with self._admitted_phase(
            writer=True,
            defer_unstarted=defer_unstarted,
            runtime_hint=runtime_hint,
            profile_hint=profile_hint,
            reservation_time=now,
        ) as result:
            yield result

    def select_tool_readback(self, *, grants, catalog, invocation_id=None, approval_id=None):
        """Select the receipt and its direct authorities for this writer's entry."""
        from branespace.data_layer.agent_custody.tool_invocations.readback import (
            tool_readback_selectors,
        )

        if (
            self._entered
            or self._closed
            or self._used
            or self._thread != get_ident()
            or self._tool_readback_id is not None
            or self._resource_only
            or self._source_only
            or self._refresh_only
        ):
            raise TransactionScopeError("Tool receipt requires an unopened storage phase.")
        self._tool_readback_id = tool_readback_selectors(
            invocation_id, grants, catalog, approval_id
        )

    def supports_stable_reads(self, session, scope):
        """An admitted snapshot or excluded writer can reuse reads within its checked interval."""
        from branespace.data_layer.transactions.observations import fixed_writer_reads_excluded

        if (
            self._closed
            or not self._entered
            or self._thread != get_ident()
            or session is not self._session
        ):
            return False
        phase = session.transactions._storage_phase
        return (
            type(phase) is StorageObservationPhase
            and phase.session is session
            and session.transactions._scope is scope
            and phase.scope is scope
            and (scope is None or fixed_writer_reads_excluded(session))
        )

    @contextmanager
    def admitted_readback_transaction(
        self, *, invocation_id=None, grants=(), catalog=None, runtime_hint=None, profile_hint=None
    ):
        """Keep writer exclusion while admitting no writes, including owned ones.

        Independent currentness readers may need the writer gate to remain held.
        The immutable admission witness spans the entire readback; advancing an
        ordinary command's accepted witness cannot authorize a readback mutation.
        """
        if invocation_id is not None:
            self.select_tool_readback(invocation_id=invocation_id, grants=grants, catalog=catalog)
        transaction = (
            self.admitted_transaction(runtime_hint=runtime_hint, profile_hint=profile_hint)
            if runtime_hint is not None or profile_hint is not None
            else self.admitted_transaction()
        )
        try:
            with transaction as (session, scope, history):
                phase = session.transactions._storage_phase
                if (
                    type(phase) is not StorageObservationPhase
                    or phase.session is not session
                    or phase.scope is not scope
                ):
                    raise TransactionScopeError("Readback belongs to another storage phase.")
                original = phase._initial
                yield session, scope, history
                phase.require_unchanged(scope, original)
        finally:
            self._tool_readback_id = None

    @contextmanager
    def _admitted_phase(
        self,
        *,
        writer,
        defer_unstarted=False,
        completion=None,
        runtime_cursor=None,
        runtime_hint=None,
        profile_hint=None,
        reservation_time=None,
    ):
        from branespace.kernel.domain.extensions.preparation_changes import (
            ProfilePreparationChangeCursor,
        )

        if (
            type(defer_unstarted) is not bool
            or reservation_time is not None
            and (not writer or type(reservation_time) is not str)
            or runtime_hint is not None
            and type(runtime_hint) is not ProfilePreparationChangeCursor
            or profile_hint is not None
            and type(profile_hint) is not ProfilePreparationChangeCursor
            or self._closed
            or self._entered
            or self._refresh_only
            or self._source_only
            or self._resource_only
            or self._thread != get_ident()
            or not callable(self._acquire_current)
            or completion is not None
            and not callable(self._confirmation_factory)
        ):
            raise TransactionScopeError("Admitted storage phase is unavailable.")
        if completion is not None and self._current_confirmation is None:
            reader = self._confirmation_factory()
            try:
                restrict = getattr(reader, "restrict_to_current_admission", None)
                if restrict is not None:
                    restrict()
            except BaseException:
                reader.close()
                raise
            self._current_confirmation = reader

        current = _CurrentPhaseReads(
            self,
            writer,
            cursor=runtime_cursor,
            runtime_hint=runtime_hint,
            profile_hint=profile_hint,
            reservation_time=reservation_time,
        )
        with self.observation_phase(
            current,
            current.confirm if writer or completion is not None else None,
            writer=writer,
            defer_unstarted=defer_unstarted,
        ) as result:
            yield result
        if completion is not None:
            completion._unchanged = (
                current.acquired is not None and current.acquired == current.confirmed
            )

    def restrict_to_oauth_refresh(self):
        """Irreversibly withhold the generic callback/session interface."""
        if (
            self._closed
            or self._entered
            or self._used
            or self._source_only
            or self._resource_only
            or self._oauth_refresh_reader is not None
            or self._thread != get_ident()
        ):
            raise TransactionScopeError("An active or used storage owner cannot be restricted.")
        self._refresh_only = True

    def restrict_to_oauth_source_reads(self):
        """Retain only fixed sign-in reads; no session or callback is exposed."""
        if (
            self._closed
            or self._entered
            or self._used
            or self._refresh_only
            or self._resource_only
            or self._thread != get_ident()
        ):
            raise TransactionScopeError("An active or used storage owner cannot be restricted.")
        self._source_only = True

    def restrict_to_oauth_resource(self):
        """Permit only the private typed resource command owner, never callbacks."""
        if (
            self._closed
            or self._entered
            or self._used
            or self._refresh_only
            or self._source_only
            or self._thread != get_ident()
        ):
            raise TransactionScopeError("An active or used storage owner cannot be restricted.")
        self._resource_only = True

    def read_oauth_source_current(self, **selectors):
        from branespace.data_layer.authorization_journal.phase.source_reads import read_current

        if self._resource_only:
            raise TransactionScopeError("A resource command owner cannot read sign-in facts.")
        return read_current(self, **selectors)

    def read_oauth_refresh_current(self, request):
        from branespace.data_layer.authorization_journal.phase.closed import read_current

        if self._resource_only:
            raise TransactionScopeError("A resource command owner cannot read refresh facts.")
        return read_current(self, request)

    def execute_oauth_refresh_transition(self, request, *, environment, confirm=None):
        from branespace.data_layer.authorization_journal.phase.closed import execute_transition

        if self._resource_only:
            raise TransactionScopeError("A resource command owner cannot execute refresh commands.")
        return execute_transition(self, request, environment=environment, confirm=confirm)

    def share_oauth_refresh_selectors(self, other):
        from branespace.data_layer.authorization_journal.phase.closed import share_selectors

        if self._resource_only or getattr(other, "_resource_only", False):
            raise TransactionScopeError("A resource command owner cannot share refresh facts.")
        share_selectors(self, other)

    @contextmanager
    def observation_phase(self, acquire, confirm, *, writer=False, defer_unstarted=False):
        if (
            type(defer_unstarted) is not bool
            or defer_unstarted
            and not writer
            or self._closed
            or self._entered
            or self._refresh_only
            or self._source_only
            or self._resource_only
            or not callable(acquire)
            or self._thread != get_ident()
        ):
            raise TransactionScopeError("Storage observation owner is unavailable or active.")
        if _storage_admission_pin(self._session) != self._admission:
            raise CoreStorageUnavailable("Storage observation changed its captured admission.")
        self._entered = self._used = True
        try:
            options = {"writer": writer}
            if defer_unstarted:
                options["defer_unstarted"] = defer_unstarted
            entry = (
                acquire.acquire
                if type(acquire) is _CurrentPhaseReads and acquire.owner is self
                else lambda scope: acquire(self._session, scope)
            )
            with self._session.observation_phase(entry, confirm, **options) as (scope, facts):
                yield self._session, scope, facts
                if self._closed:
                    raise TransactionScopeError(
                        "Storage observation owner closed during its phase."
                    )
                if _storage_admission_pin(self._session) != self._admission:
                    raise CoreStorageUnavailable(
                        "Storage observation changed its captured admission."
                    )
        finally:
            self._entered = False

    def close(self):
        self._closed = True
        if self._current_confirmation is not None:
            reader, self._current_confirmation = self._current_confirmation, None
            reader.close()


def owned_storage_phase(transactions, scope):
    """Select this manager's admitted phase without another native observation.

    Its checkpoint validates the live native owner. A read phase has no writer
    scope; that does not permit borrowing a phase from another manager.
    """
    phase = transactions._storage_phase
    if phase is None:
        return None
    if (
        type(phase) is not StorageObservationPhase
        or phase.scope is not scope
        or transactions._scope is not scope
    ):
        raise TransactionScopeError("Storage observation belongs to another transaction owner.")
    if scope is not None:
        require_active = getattr(transactions, "_require_active_local", transactions.require_active)
        require_active(scope)
    elif (
        phase.session.transactions is not transactions
        or phase.session._connection is not transactions._connection
    ):
        raise TransactionScopeError("Read observation belongs to another transaction owner.")
    return phase


class StorageObservationPhase:
    """One exact owner; only the command owner acknowledges its known writes.

    Policy/evidence participants must bracket every callback with checkpoint and
    require_unchanged. Callback writes, including rolled-back savepoints, are not
    owner writes and cannot be acknowledged. No observation survives close().
    Native witnesses belong to visit entry/exit, completed owned write fragments
    and explicit callback boundaries. Fixed adapter reads share that visit's
    local checkpoint; they never turn a getter into another native round trip.
    ``active`` validates owner-only access, not permission or change evidence.
    """

    def __init__(self, *, session, scope, observation, observe, active, _acquired_witness=None):
        self.session, self.scope, self.observation = session, scope, observation
        self._admission = _storage_admission_pin(session)
        if (
            type(observation) is CurrentStorageObservation
            and observation.schema_revision is not None
        ):
            require_structure = getattr(session.transactions, "_require_structure_revision", None)
            if require_structure is not None:
                require_structure(observation.schema_revision)
        previous = getattr(session.transactions, "_storage_phase", None)
        if type(previous) is StorageObservationPhase:
            if previous.session is not session:
                raise TransactionScopeError("Nested graph readers changed their storage owner.")
            previous._require_lifetime(previous.scope)
            self._graph_participants = dict(previous._graph_participants)
        else:
            self._graph_participants = {
                name: getattr(session, name, None)
                for name in (
                    "catalog_operations",
                    "remote_client_selections",
                    "remote_sources",
                )
            }
        if any(
            getattr(session, name, None) is not original
            for name, original in self._graph_participants.items()
        ):
            raise TransactionScopeError("Nested graph readers changed a registered participant.")
        self._observe, self._active = observe, active
        self._thread = get_ident()
        self._closed = False
        self._visit_epoch = self._write_epoch = 0
        self._entry_visit = None
        self._repository_write_depth = 0
        self._read_records = TransactionObservations(self._read_record_witness)
        self._record_checkpoint = _acquired_witness
        if _acquired_witness is None:
            self._accepted = self.checkpoint(scope)
        else:
            # Native phases compare this witness across acquisition. A fixed,
            # callback-free read may instead bind its entry witness here and
            # compare it before releasing any facts. Direct callers without an
            # acquired witness still obtain their own initial checkpoint.
            self._require_lifetime(scope)
            self._accepted = self, _acquired_witness
        self._initial = self._accepted
        from .event_commands import begin_stored_event_decoding

        self._event_decoding = begin_stored_event_decoding(session)

    def _require_lifetime(self, scope):
        if self._closed or get_ident() != self._thread or scope is not self.scope:
            raise TransactionScopeError("Storage observation is outside its owned phase.")
        if _storage_admission_pin(self.session) != self._admission:
            raise TransactionScopeError("Storage observation changed its captured admission.")

    def graph_participant(self, name):
        """Resolve only a named graph facet captured before caller exposure."""
        self._require_lifetime(self.scope)
        original = self._graph_participants.get(name)
        if original is None or getattr(self.session, name, None) is not original:
            raise TransactionScopeError("Graph facts changed their registered participant.")
        return original

    def _read_record_witness(self):
        return self.read_checkpoint(self.scope), self._write_epoch

    def clock_segment(self):
        """An unchanged fixed-read segment; no authority or cross-visit witness."""
        self.read_checkpoint(self.scope)
        return self, self._visit_epoch

    def read_checkpoint(self, scope):
        """Borrow the last boundary check only inside a fixed adapter read."""
        self.require_scope(scope)
        refresh_local_checkpoint(self)
        if self._record_checkpoint is None:
            raise TransactionScopeError("The storage visit has no native checkpoint.")
        return self, self._record_checkpoint

    def require_read_unchanged(self, scope, checkpoint):
        if self.read_checkpoint(scope) != checkpoint:
            self._read_records.invalidate()
            raise TransactionScopeError("A fixed read changed its storage visit.")

    def require_scope(self, scope):
        self._require_lifetime(scope)
        if not self._active():
            raise TransactionScopeError("Storage observation is outside its owned phase.")

    def checkpoint(self, scope):
        self._require_lifetime(scope)
        self._visit_epoch += 1
        try:
            value = self._observe()
        except BaseException:
            self._record_checkpoint = None
            self._read_records.invalidate()
            raise
        if value is None or value != self._record_checkpoint:
            self._read_records.clear()
        self._record_checkpoint = value
        if value is None:
            raise TransactionScopeError("The storage phase has no trustworthy write witness.")
        return self, value

    def require_unchanged(self, scope, checkpoint):
        self._require_lifetime(scope)
        if (
            type(checkpoint) is not tuple
            or len(checkpoint) != 2
            or checkpoint[0] is not self
            or checkpoint[1] is None
            or self.checkpoint(scope) != checkpoint
        ):
            self._read_records.invalidate()
            raise TransactionScopeError("A storage participant changed the observed phase.")

    def accept_owned_writes(self, scope, *, _checked=None):
        if scope is None:
            raise TransactionScopeError("A read observation cannot acknowledge writes.")
        self._require_lifetime(scope)
        self._visit_epoch += 1
        self._read_records.clear()
        if (owner := _active_command_owner(self)) is not None:
            owner._pending_writes = True
            return
        if _checked is None:
            self._accepted = self.checkpoint(scope)
        else:
            self.require_scope(scope)
            self._record_checkpoint = _checked
            self._accepted = self, _checked

    def finish(self):
        if _active_command_owner(self) is not None:
            self.require_scope(self.scope)
            return
        self.require_unchanged(self.scope, self._accepted)
        return self._record_checkpoint

    def close(self):
        self._closed = True
        self._visit_epoch += 1
        self._read_records.invalidate()
        self._graph_participants.clear()
        self._event_decoding.close()


@contextmanager
def _read_acquisition_scope(session, *, scope, witness, initial, active):
    """Lend only native getter ownership while trusted host inputs are acquired.

    Admission/history and record reuse remain unavailable until acquisition is
    validated. The native owner brackets this entire scope with fresh witnesses;
    a changed transaction, callback DML or replaced participant cannot release
    its result. The handle is never retained across acquisitions or snapshots.
    """
    transactions = session.transactions
    if getattr(transactions, "_read_acquisition", None) is not None:
        raise TransactionScopeError("A read acquisition owner is already active.")
    owner = StorageObservationPhase(
        session=session,
        scope=scope,
        observation=None,
        observe=witness,
        active=active,
        _acquired_witness=initial,
    )
    transactions._read_acquisition = owner
    try:
        yield
    finally:
        transactions._read_acquisition = None
        owner.close()


@contextmanager
def native_observation_phase(
    session, acquire, confirm, *, writer, boundary, read_active, write_active
):
    """Use a native owner's real transaction and its verified mutation witness.

    Read boundaries must enforce immutability in the database or expose a
    mutation witness. Writer boundaries use a counter that survives savepoints.
    ``write_active`` checks the adapter's local owner lifetime for pure getters;
    it does not replace the fresh native witness at acquisition, command,
    callback and exit boundaries. No phase result is released before exit.
    The caller's previously captured revision/history is mandatory; facts never
    supply the expected identity for their own admission.
    """
    transactions, connection = session.transactions, session._connection
    revision, history = session._expected_revision, session._expected_history
    identity = (
        revision.identity
        if revision is not None
        else (history.identity if history is not None else None)
    )
    if (
        type(identity) is not CoreStoreIdentity
        or transactions._storage_phase is not None
        or type(writer) is not bool
        or not callable(acquire)
        or (writer or confirm is not None)
        and not callable(confirm)
        or not callable(write_active)
    ):
        raise TransactionScopeError("Storage observation requires a fresh owned admission.")
    session._require_read_participants()
    expected = dict(identity=identity, revision=revision, history=history)

    def confirmed(observation):
        result = confirm(observation.cursor)
        require_observation(result, **expected)
        if result.cursor.sequence < observation.cursor.sequence:
            raise TransactionScopeError("Committed storage observation moved backwards.")

    phase = None
    if not writer and session._idle_proof is not None:
        session._idle_proof.begin_snapshot()
    try:
        with boundary() as scope:
            native_witness = (
                transactions._callback_witness if writer else transactions._observation_witness
            )

            def require_owner():
                if (
                    session.transactions is not transactions
                    or session._connection is not connection
                    or transactions._connection is not connection
                    or transactions._scope is not scope
                    or not writer
                    and not read_active()
                ):
                    raise TransactionScopeError("Storage observation lost its native owner.")

            def witness():
                # Bind native transaction and mutation evidence to this phase's owner.
                require_owner()
                return native_witness()

            def active():
                require_owner()
                if writer:
                    write_active(scope)
                    return True
                return read_active()

            entry = getattr(transactions, "_phase_entry_witness", None)
            initial = NotImplemented if entry is None else entry(boundary, scope)
            fixed_boundary = initial is not NotImplemented
            initial = witness() if not fixed_boundary else initial
            require_owner()
            if initial is None:
                raise TransactionScopeError("Storage observation has no trustworthy write witness.")
            with _read_acquisition_scope(
                session, scope=scope, witness=witness, initial=initial, active=active
            ):
                closed_acquisition = (
                    fixed_boundary
                    and require_observation is _VALIDATE_OBSERVATION
                    and fixed_current_read(session, acquire, writer=writer)
                )
                observation, facts = acquire(scope)
                require_observation(observation, **expected)
                if not (
                    closed_acquisition and fixed_current_read(session, acquire, writer=writer)
                ) and (witness() != initial):
                    raise TransactionScopeError("Storage acquisition changed its own observation.")

            phase = StorageObservationPhase(
                session=session,
                scope=scope,
                observation=observation,
                observe=witness,
                active=active,
                _acquired_witness=initial,
            )
            phase._entry_visit = native_visit_observation(acquire, session, observation)
            if writer and phase._entry_visit is observation:
                phase._receipt_reader = acquire.__self__
            if writer and fixed_boundary and phase._entry_visit is observation:
                phase._entry_writer_check = witness, native_witness
            transactions._storage_phase = phase
            session._preparation_snapshot_active = not writer
            try:
                yield scope, facts
                session._require_read_participants()
                private_confirm = (
                    writer
                    and fixed_boundary
                    and require_observation is _VALIDATE_OBSERVATION
                    and fixed_current_read(session, confirm, writer=True, confirmation=True)
                )
                if not private_confirm:
                    phase.finish()
                if fixed_boundary and not writer:
                    transactions._seal_phase_read_exit(phase)
                if writer:
                    if not (private_confirm and retained_writer_confirmation(phase, confirm)):
                        confirmed(observation)
                    session._require_read_participants()
                    phase.finish()
                    if fixed_boundary:
                        exit_owner = _ClosedWriterExit(transactions, scope)
                        try:
                            exit_owner.seal(phase._record_checkpoint)
                        finally:
                            exit_owner.close()
            finally:
                session._preparation_snapshot_active = False
                transactions._storage_phase = None
                phase.close()
        if not writer and confirm is not None:
            confirmed(observation)
    except BaseException as error:
        if session._idle_proof is not None:
            session._idle_proof.fail(error)
        raise
    else:
        if not writer and session._idle_proof is not None:
            session._idle_proof.settle_snapshot()
