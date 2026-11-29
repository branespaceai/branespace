"""Lend a selected storage session until its caller proves lifetime and authority."""

from contextlib import contextmanager
from threading import get_ident

from branespace.data_layer.common.transactions.admission import (
    _CurrentPhaseReads,
    _storage_admission_pin,
)
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable
from branespace.kernel.ports.substrate.transactions import (
    TransactionAdmissionBusy,
    TransactionScopeError,
)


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

    def select_cancellation_writer(self):
        if (
            self._closed
            or self._entered
            or self._used
            or self._refresh_only
            or self._source_only
            or self._resource_only
            or self._thread != get_ident()
        ):
            raise TransactionScopeError("Cancellation requires an unopened storage phase.")
        select = getattr(type(self._session), "select_cancellation_writer", None)
        if select is not None:
            select(self._session)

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
        from branespace.data_layer.common.transactions.admission import runtime_cursor_reader
        from branespace.kernel.domain.extensions.preparation_changes import (
            ProfilePreparationChangeCursor,
        )

        from . import StorageObservationPhase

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
        from branespace.data_layer.common.agent_custody.tool_invocations.readback import (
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
        from branespace.data_layer.common.transactions.observations import (
            fixed_writer_reads_excluded,
        )

        from . import StorageObservationPhase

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
        from . import StorageObservationPhase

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
        from branespace.data_layer.common.authorization_journal.phase.source_reads import (
            read_current,
        )

        if self._resource_only:
            raise TransactionScopeError("A resource command owner cannot read sign-in facts.")
        return read_current(self, **selectors)

    def read_oauth_refresh_current(self, request):
        from branespace.data_layer.common.authorization_journal.phase.closed import read_current

        if self._resource_only:
            raise TransactionScopeError("A resource command owner cannot read refresh facts.")
        return read_current(self, request)

    def execute_oauth_refresh_transition(self, request, *, environment, confirm=None):
        from branespace.data_layer.common.authorization_journal.phase.closed import (
            execute_transition,
        )

        if self._resource_only:
            raise TransactionScopeError("A resource command owner cannot execute refresh commands.")
        return execute_transition(self, request, environment=environment, confirm=confirm)

    def share_oauth_refresh_selectors(self, other):
        from branespace.data_layer.common.authorization_journal.phase.closed import share_selectors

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

    def writer_admission_refused(self, error: BaseException) -> bool:
        """Identify a first-writer refusal from this manager before releasing its lease."""
        return (
            type(error) is TransactionAdmissionBusy
            and self._thread == get_ident()
            and self._used
            and not self._entered
            and not self._closed
            and getattr(self._session.transactions, "_write_generation", None) == 0
            and getattr(self._session.transactions, "_unstarted_refusal", None) is error
        )

    @property
    def closed_cleanup_confirmed(self) -> bool:
        """Report native cleanup of this finished owner without exposing its session."""
        if not self._closed or self._entered or self._thread != get_ident():
            return False
        receipt = getattr(self._session, "_fact_cleanup_receipt", None)
        return getattr(receipt, "confirmed", False) is True

    def close(self):
        self._closed = True
        if self._current_confirmation is not None:
            reader, self._current_confirmation = self._current_confirmation, None
            reader.close()
