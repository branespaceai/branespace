"""Fixed canonical event appends under the selected native owner."""

from contextlib import contextmanager
from dataclasses import replace
from threading import get_ident

from branespace.kernel.domain.substrate.events import (
    Event,
    require_non_empty,
    validate_event_payload,
    validate_optional_actor_id,
)
from branespace.kernel.domain.substrate.json_values import to_json_compatible
from branespace.kernel.ports.substrate.events import CanonicalEventAppend
from branespace.kernel.ports.substrate.transactions import (
    TransactionCommittedCleanupError,
    TransactionScopeError,
)

from .admission import read_history_pin
from .phase import (
    DeferredStorageSession,
    _ClosedCommandPhase,
    poison_failed_fragment,
    repository_write,
    require_observation,
)


class ObservedEventCommands:
    """Share event persistence with an admitted writer without admitting raw writes.

    Materialize caller values before the fixed write boundary. A caller mapping
    cannot smuggle unrelated mutations into the append's acknowledgement.
    Ordinary append remains unchanged for existing composed domain commands.
    """

    def _projection_boundary(self, witness, ordinary):
        """Use whole-command abort only for its explicitly registered appenders."""
        if witness is not None:
            from branespace.data_layer.authorization_journal.resource.current_projection import (
                direct_projection_command,
            )

            return direct_projection_command(witness)
        transactions = self._transactions
        phase = getattr(transactions, "_storage_phase", None)
        if type(phase) is _ClosedCommandPhase and any(
            self is owner for owner in getattr(phase, "_event_appenders", ())
        ):
            phase.require_scope(phase.scope)
            if (phase.session.transactions is not transactions
                    or phase.session._connection is not self._connection):
                raise TransactionScopeError("Event fragment changed its complete command owner.")
            return poison_failed_fragment(phase)
        return ordinary()

    def append_in_current_transaction(self, *, scope, event_type, actor_id, source, payload):
        event_type = str.__str__(require_non_empty("event_type", event_type))
        source = str.__str__(require_non_empty("source", source))
        actor_id = validate_optional_actor_id(actor_id)
        actor_id = None if actor_id is None else str.__str__(actor_id)
        payload = to_json_compatible(payload)
        validate_event_payload(event_type, source, payload)
        if self._transactions is None:
            raise TransactionScopeError("Event append has no selected transaction owner.")
        self._transactions.require_active_for_connection(scope, connection=self._connection)
        with repository_write(self, scope):
            return self.append(
                event_type=event_type, actor_id=actor_id, source=source, payload=payload
            )


def append_canonical_event(provider, command, *, dialect, wait_for_locks=True):
    """One transaction returns its exact event after commit and scope cleanup."""
    if type(command) is not CanonicalEventAppend or type(wait_for_locks) is not bool:
        raise ValueError("Canonical event append requires its exact command.")
    # Materialization and validation precede native acquisition. No supplied
    # mapping implementation can execute under the closed writer.
    command = CanonicalEventAppend(
        command.expected_history, command.event_type, command.actor_id,
        command.source, command.payload,
    )
    history = read_history_pin(provider.expected_history, command.expected_history)
    selected = provider if provider.expected_history == history else replace(provider, expected_history=history)
    committed = False
    try:
        with _writer(selected, wait_for_locks=wait_for_locks) as owner:
            written = _append(owner, command, dialect=dialect)
            committed = True
        _require_physical_completion(owner)
        return written
    except TransactionCommittedCleanupError:
        raise
    except Exception as error:
        if committed:
            raise TransactionCommittedCleanupError(
                "Canonical event committed; writer cleanup is unconfirmed."
            ) from error
        raise


def _require_physical_completion(owner):
    cleanup = getattr(owner._session, "_fact_cleanup_receipt", None)
    if cleanup is None or cleanup.confirmed is not True:
        raise TransactionCommittedCleanupError(
            "Canonical event committed; physical completion is unconfirmed."
        )


@contextmanager
def _writer(provider, *, wait_for_locks):
    # The closed command owns the phase and permits no caller callback. Reuse
    # its ordinary transport profile: extra timeout profiles would evict warm
    # readers from the selected owner's bounded pool.
    with provider.phase_session(wait_for_locks=wait_for_locks) as owner:
        yield owner


def _enter(owner, expected_history):
    if (
        type(owner) is not DeferredStorageSession or owner._closed or owner._entered
        or owner._used or owner._thread != get_ident()
        or owner._refresh_only or owner._source_only or owner._resource_only
    ):
        raise TransactionScopeError("Canonical event owner is unavailable.")
    session = owner._session
    session._require_read_participants()
    if (
        session._expected_history != expected_history
        or session.transactions._storage_phase is not None
    ):
        raise TransactionScopeError("Canonical event requires a fresh native owner.")
    owner._entered = owner._used = True
    return session


def _acquire(owner, *, dialect, expected_history):
    session = owner._session
    history, revision = expected_history, session._expected_revision
    if session._expected_history != history:
        raise TransactionScopeError("Canonical event changed its captured history.")
    if owner._acquire_current is not None:
        observation = owner._acquire_current()
    elif dialect == "sqlite":
        from branespace.data_layer.sqlite.runtime.history import read_current_admission

        observation = read_current_admission(
            session._connection, expected_identity=history.identity,
            expected_revision=revision, expected_history=history,
        )
    else:
        raise TransactionScopeError("Canonical event admission is unavailable.")
    require_observation(observation, identity=history.identity, revision=revision, history=history)
    return observation


def _append(owner, command, *, dialect):
    session = _enter(owner, command.expected_history)
    try:
        with session.transactions.transaction() as scope:
            original = session.transactions.phase_checkpoint(scope)
            observation = _acquire(owner, dialect=dialect, expected_history=command.expected_history)
            session.transactions.require_phase_unchanged(scope, original)
            phase = _ClosedCommandPhase(session, scope, observation, dialect)
            session.transactions._storage_phase = phase
            try:
                event = session.events.append_in_current_transaction(
                    scope=scope, event_type=command.event_type, actor_id=command.actor_id,
                    source=command.source, payload=command.payload,
                )
                if type(event) is not Event or event.sequence <= observation.cursor.sequence or (
                    event.event_type, event.actor_id, event.source, event.payload
                ) != (command.event_type, command.actor_id, command.source, command.payload):
                    raise ValueError("Canonical event append returned different facts.")
                session._require_read_participants()
                witness = phase.witness()
                if owner._closed:
                    raise TransactionScopeError("Canonical event owner closed before commit.")
                if phase._exit_owner is not None:
                    phase._exit_owner.seal(witness)
            finally:
                session.transactions._storage_phase = None
                phase.close()
        return event
    except BaseException:
        if session._idle_proof is not None:
            session._idle_proof.fail()
        raise
    finally:
        owner._entered = False


