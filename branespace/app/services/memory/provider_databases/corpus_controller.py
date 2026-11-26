"""Selected-session custody for one host-admitted Memory operation.

Composition supplies current authority/history checks, not a plugin callback.
Each callback borrows and returns its selected session on the same worker thread.
No native session is held between callbacks, when another thread may revoke custody.
Revocation stops further use/result release but does not promise native driver
interruption. No model calls or DDL belong in this controller.
"""

import inspect
from contextlib import contextmanager, suppress
from dataclasses import dataclass
from threading import Lock, get_ident

from branespace.kernel.ports.memory.corpus import (
    MemoryCorpusOwner,
    MemoryObservationIdentity,
    require_identifier,
)
from branespace.kernel.ports.substrate.transactions import (
    TransactionAdmissionBusy,
    TransactionOutcomeUnknownError,
)

from .corpus_view import SelectedMemoryCorpusView, dispatch_corpus, unavailable
from .dtos import (
    MemoryProviderDatabaseOperationSnapshot,
    MemoryProviderDatabaseSessionSnapshot,
)
from .dtos import (
    MemoryProviderDatabaseSessionMode as Mode,
)
from .dtos import (
    MemoryProviderDatabaseSessionOutcome as Outcome,
)


def synchronous(value):
    if inspect.isawaitable(value) or inspect.isgenerator(value) or inspect.isasyncgen(value):
        close = getattr(value, "close", None)
        if callable(close):
            close()
        raise unavailable()
    return value


class _CorpusContext:
    __slots__ = ("__invoke",)

    def __init__(self, invoke):
        self.__invoke = invoke

    def with_transaction(self, work):
        return self.__invoke(work)

    def __repr__(self):
        return "<scoped Memory corpus context>"


@dataclass(slots=True)
class _ReadCompletion:
    body_completed: bool = False
    owner_closed: bool = False


class _SelectedMemoryTransactionController:
    """Shared transaction custody for corpus and manager views; host-only."""

    def __init__(
        self, *, storage_provider, mode, require_authority, require_session_authority=None
    ):
        if (
            type(mode) is not Mode
            or not callable(require_authority)
            or (require_session_authority is not None and not callable(require_session_authority))
        ):
            raise unavailable()
        self._provider, self._authority = storage_provider, require_authority
        self._session_authority = require_session_authority
        self._mode = mode
        self._lock, self._thread = Lock(), get_ident()
        self._busy, self._active, self._entered = False, False, False
        self._session_manager, self._session = None, None
        self._sessions, self._snapshot = [], None
        self.provider_context = _CorpusContext(self.with_transaction)

    def __enter__(self):
        if self._entered or get_ident() != self._thread:
            raise unavailable()
        self._entered = True
        try:
            self._check_authority(before_acquisition=True)
            self._active = True
            return self
        except Exception:
            self._close_session()
            raise unavailable() from None
        except BaseException:
            self._close_session()
            raise

    def _check_authority(self, *, session=None, scope=None, before_acquisition=False):
        from .commands import _MemoryProviderSessionAuthority

        try:
            if (
                before_acquisition
                and type(self._session_authority) is _MemoryProviderSessionAuthority
            ):
                result = self._session_authority.require_selected_provider(self._provider)
            elif (
                session is not None
                and type(self._session_authority) is _MemoryProviderSessionAuthority
            ):
                result = self._session_authority(session, scope)
            else:
                result = (
                    self._authority()
                    if session is None or self._session_authority is None
                    else self._session_authority(session)
                )
            if synchronous(result) is not None:
                raise unavailable()
        except BaseException as error:
            with self._lock:
                self._active = False
                busy = self._busy
            if not busy:
                self._close_session()
            if not isinstance(error, Exception):
                raise
            raise unavailable() from None

    def _require_live(self):
        with self._lock:
            if not self._active or get_ident() != self._thread:
                raise unavailable()

    def require_outside_transaction(self):
        self._require_live()
        with self._lock:
            if self._busy:
                raise unavailable()

    def _has_admitted_read(self):
        from .commands import _MemoryProviderSessionAuthority

        return (
            self._mode is Mode.READ
            and type(self._session_authority) is _MemoryProviderSessionAuthority
        )

    def _has_owned_writer(self):
        from .commands import _MemoryProviderSessionAuthority

        return (
            self._mode is Mode.WRITE
            and type(self._session_authority) is _MemoryProviderSessionAuthority
        )

    @contextmanager
    def _transaction(self, read_completion):
        if self._has_admitted_read():
            with self._session_authority.read_session(
                self._provider, completion=read_completion
            ) as session:
                self._session = session
                yield None
                read_completion.body_completed = True
            return
        if self._has_owned_writer():
            self._session_manager = self._session_authority.session_owner(
                self._provider, readonly=False
            )
            owner = self._session_manager.__enter__()
            with owner.transaction() as (session, scope):
                self._session = session
                yield scope
            return
        self._session_manager = self._provider.session(readonly=self._mode is Mode.READ)
        self._session = self._session_manager.__enter__()
        transaction = (
            self._session.transaction()
            if self._mode is Mode.WRITE
            else self._session.read_snapshot()
        )
        with transaction as scope:
            yield scope

    def with_transaction(self, work):
        self.require_outside_transaction()
        if (
            not callable(work)
            or inspect.iscoroutinefunction(work)
            or inspect.isgeneratorfunction(work)
        ):
            raise unavailable()
        # Only the closed host check can defer its SQL until the selected
        # transaction below. Generic callbacks retain their original guard.
        self._check_authority(before_acquisition=True)
        with self._lock:
            if not self._active or self._busy:
                raise unavailable()
            self._busy = True
        scope, entered, completed, view_active = None, False, False, False
        failed = False
        cleanup_confirmed = False
        read_completion = _ReadCompletion()
        outcome = Outcome.OUTCOME_UNKNOWN
        try:
            with self._transaction(read_completion) as scope:
                entered, view_active = True, True
                self._require_live()
                self._check_authority(session=self._session, scope=scope)

                def dispatch(action, **kwargs):
                    if not view_active:
                        raise unavailable()
                    self._require_live()
                    return self._dispatch(self._session, scope, action, **kwargs)

                try:
                    result = synchronous(work(self._view_type(dispatch)))
                    self._require_live()
                    # The admitted read owns its authority observation. Its
                    # callback has already consumed those facts in this snapshot;
                    # returning them adds no independent runtime observation.
                    if not self._has_admitted_read():
                        # The selected writer excludes competing Core authority
                        # changes until commit. Recheck local lifetime here;
                        # authority was read after native admission above.
                        self._check_authority(before_acquisition=self._has_owned_writer())
                finally:
                    view_active = False
            if self._has_admitted_read():
                self._require_live()
                self._check_authority(before_acquisition=True)
            completed = True
            outcome = Outcome.KNOWN_COMMITTED if self._mode is Mode.WRITE else Outcome.KNOWN_READ
            if not self._has_admitted_read():
                try:
                    self._close_session(strict=True)
                    cleanup_confirmed = True
                except BaseException as error:
                    if not isinstance(error, Exception):
                        raise
                    raise TransactionOutcomeUnknownError(
                        "Memory database session release is unconfirmed."
                    ) from error
                self._require_live()
                self._check_authority(before_acquisition=self._has_owned_writer())
            return result
        except BaseException as error:
            failed = True
            if isinstance(error, TransactionAdmissionBusy) and not entered:
                outcome = Outcome.KNOWN_ROLLED_BACK
            if not completed and entered:
                if self._mode is Mode.READ and not isinstance(
                    error, TransactionOutcomeUnknownError
                ):
                    outcome = Outcome.KNOWN_ROLLED_BACK
                elif not isinstance(error, TransactionOutcomeUnknownError):
                    try:
                        self._session.require_rolled_back(scope)
                    except Exception:
                        pass
                    else:
                        outcome = Outcome.KNOWN_ROLLED_BACK
            if read_completion.body_completed and not read_completion.owner_closed:
                outcome = Outcome.OUTCOME_UNKNOWN
            with self._lock:
                self._active = False
            if not isinstance(error, Exception):
                raise
            raise unavailable() from None
        finally:
            view_active = False
            try:
                releasing = self._session_manager is not None
                self._close_session(strict=True)
                if releasing:
                    cleanup_confirmed = True
                if self._has_admitted_read():
                    cleanup_confirmed = read_completion.owner_closed
            except BaseException:
                cleanup_confirmed = False
                if not failed:
                    raise
            finally:
                with self._lock:
                    # Include failed admission and unconfirmed physical cleanup.
                    self._sessions.append(
                        MemoryProviderDatabaseSessionSnapshot(
                            len(self._sessions) + 1, self._mode, outcome, cleanup_confirmed
                        )
                    )
                    self._busy = False

    def freeze_and_revoke(self):
        with self._lock:
            self._active = False
            if self._snapshot is None:
                sessions = tuple(self._sessions)
                if self._busy:
                    sessions += (
                        MemoryProviderDatabaseSessionSnapshot(
                            len(sessions) + 1, self._mode, Outcome.OUTCOME_UNKNOWN, False
                        ),
                    )
                self._snapshot = MemoryProviderDatabaseOperationSnapshot(
                    sessions, True, any(s.outcome is Outcome.OUTCOME_UNKNOWN for s in sessions)
                )
            busy = self._busy
        if not busy and get_ident() == self._thread:
            self._close_session()
        return self._snapshot

    interrupt_and_revoke = freeze_and_revoke

    def _close_session(self, *, strict=False):
        manager, self._session_manager = self._session_manager, None
        session, self._session = self._session, None
        if manager is None:
            return
        if not strict:
            # Preserve an existing body exception; this path releases no result.
            with suppress(Exception):
                manager.__exit__(None, None, None)
            return
        manager.__exit__(None, None, None)
        cleanup = getattr(session, "_fact_cleanup_receipt", None)
        if cleanup is not None and cleanup.confirmed is not True:
            raise TransactionOutcomeUnknownError("Memory database cleanup is unconfirmed.")

    def __exit__(self, *_exc):
        self.freeze_and_revoke()


class SelectedMemoryCorpusController(_SelectedMemoryTransactionController):
    """Host-only corpus controller; only its scoped view reaches the plugin."""

    _view_type = SelectedMemoryCorpusView

    def __init__(
        self,
        *,
        storage_provider,
        owner,
        purpose,
        generation_pin,
        causal_exclusion_id,
        observation=None,
        require_authority,
        require_session_authority=None,
    ):
        if (
            type(owner) is not MemoryCorpusOwner
            or purpose not in {"observe", "recall", "pin"}
            or not callable(require_authority)
            or (purpose == "observe" and type(observation) is not MemoryObservationIdentity)
            or (purpose != "observe" and observation is not None)
        ):
            raise unavailable()
        require_identifier(causal_exclusion_id)
        if generation_pin is not None:
            require_identifier(generation_pin)
        if observation is not None and observation.causal_exclusion_id != causal_exclusion_id:
            raise unavailable()
        self.owner, self.purpose = owner, purpose
        self.generation_pin, self.causal_exclusion_id = generation_pin, causal_exclusion_id
        self.observation, self.high_water = observation, None
        super().__init__(
            storage_provider=storage_provider,
            mode=Mode.WRITE if purpose == "observe" else Mode.READ,
            require_authority=require_authority,
            require_session_authority=require_session_authority,
        )

    def _dispatch(self, session, scope, action, **kwargs):
        return dispatch_corpus(self, session, scope, action, **kwargs)
