"""Canonical event reads and appends under the selected native owner."""

import json
import math
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import replace
from threading import get_ident

from branespace.kernel.domain.substrate.events import (
    SECRET_LIFECYCLE_PAYLOAD_PARSERS,
    Event,
    EventValidationError,
    require_non_empty,
    validate_event_payload,
    validate_optional_actor_id,
)
from branespace.kernel.domain.substrate.json_values import (
    freeze_json_like,
    json_object_without_duplicate_keys,
    to_json_compatible,
)
from branespace.kernel.domain.substrate.secrets import (
    SECRET_EVENT_SOURCE,
    SecretLifecycleValidationError,
    SecretValueValidationError,
    _validate_no_raw_secret_values,
    is_secret_key,
)
from branespace.kernel.ports.substrate.events import CanonicalEventAppend
from branespace.kernel.ports.substrate.transactions import (
    TransactionCommittedCleanupError,
    TransactionScopeError,
)

from .admission import read_history_pin
from .observations import ContentDecodeMemo
from .phase import (
    DeferredStorageSession,
    _ClosedCommandPhase,
    poison_failed_fragment,
    repository_write,
    require_observation,
)

_event_decoding = ContextVar("stored_event_decoding", default=None)
_EVENT_COLUMNS = ("sequence", "id", "event_type", "actor_id", "source", "payload_json", "created_at")


class _StoredEventDecoding:
    """Only exact bytes, bounded by one storage phase; never an authority cache.

    Adapters also call standalone row decoders from set queries and graph
    readers. The phase lends this pure decoder to those synchronous calls; no
    connection, event selector or permission result is retained in it.
    """

    def __init__(self):
        self._thread, self._closed = get_ident(), False
        self._rows = ContentDecodeMemo(maximum_entries=2048)
        self._keys, self._key_characters = {}, 0
        self._token = _event_decoding.set(self)

    def classify_key(self, key):
        found = self._keys.get(key)
        if found is not None:
            return found
        found = is_secret_key(key)
        if len(self._keys) < 1024 and self._key_characters + len(key) <= 16_384:
            self._keys[key] = found
            self._key_characters += len(key)
        return found

    def close(self):
        if self._closed:
            return
        self._closed = True
        self._rows.clear()
        self._keys.clear()
        self._key_characters = 0
        _event_decoding.reset(self._token)


def begin_stored_event_decoding():
    return _StoredEventDecoding()


def read_stored_event(row):
    """Decode all seven freshly fetched columns, once in the owning phase."""
    columns = tuple(row[name] for name in _EVENT_COLUMNS)
    owner = _event_decoding.get()
    if owner is None or owner._closed or owner._thread != get_ident():
        return _decode_stored_event(columns, is_secret_key)
    return owner._rows.read(columns, lambda: _decode_stored_event(columns, owner.classify_key))


def _finite_float(value):
    result = float(value)
    if not math.isfinite(result):
        raise ValueError
    return result


def _reject_constant(value):
    raise ValueError


def _stored_payload(value):
    try:
        # JSON supplies only inert scalar/container types. Strict parsing and
        # the single freeze walk establish finite numbers, unique string keys
        # and the same depth limit as ordinary Event construction.
        parsed = json.loads(value, object_pairs_hook=json_object_without_duplicate_keys,
                            parse_float=_finite_float, parse_constant=_reject_constant)
        frozen = freeze_json_like(parsed)
    except TypeError, ValueError, RecursionError:
        pass
    else:
        if not isinstance(parsed, dict):
            raise EventValidationError("payload must decode to a JSON object.")
        return frozen
    # Parser exceptions can retain private bytes; never chain them to a caller.
    raise EventValidationError("payload must decode from valid JSON.")


def _decode_stored_event(columns, classify_key):
    sequence, identity, kind, actor, source, encoded, created = columns
    payload = _stored_payload(encoded)
    if isinstance(sequence, bool) or not isinstance(sequence, int):
        raise EventValidationError("sequence must be an integer.")
    if sequence < 1:
        raise EventValidationError("sequence must be positive.")
    identity = require_non_empty("id", identity)
    kind = require_non_empty("event_type", kind)
    actor = validate_optional_actor_id(actor)
    source = require_non_empty("source", source)
    created = require_non_empty("created_at", created)
    parser = SECRET_LIFECYCLE_PAYLOAD_PARSERS.get(kind)
    if source == SECRET_EVENT_SOURCE and parser is not None:
        try:
            parser(payload)
        except SecretLifecycleValidationError as exc:
            raise EventValidationError("secret lifecycle payload is invalid.") from exc
    else:
        try:
            _validate_no_raw_secret_values(payload, classify_key)
        except SecretValueValidationError as exc:
            raise EventValidationError("payload must not contain raw secret values.") from exc
    # Only stored-row readers reach this constructor. Caller Event construction
    # and every append still execute the complete public validation path.
    event = object.__new__(Event)
    for name, value in zip(("sequence", "id", "event_type", "actor_id", "source", "payload", "created_at"),
                           (sequence, identity, kind, actor, source, payload, created), strict=True):
        object.__setattr__(event, name, value)
    return event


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

    def _prompt_event_preserved(self, event_type, source, payload):
        tracked = getattr(self._transactions, "_prompt_write_interval", None)
        return tracked is not None and tracked.event_preserves_history(event_type, source, payload)

    def _prompt_event_write(self, event_type, source, payload):
        from .observations import prompt_history_command
        tracked = getattr(self._transactions, "_prompt_write_interval", None)
        preserved = tracked is not None and (tracked.depth > 0 or
            tracked.event_preserves_history(event_type, source, payload))
        return prompt_history_command(self, preserved=preserved)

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
        history_unchanged = self._prompt_event_preserved(event_type, source, payload)
        with repository_write(self, scope, history_unchanged=history_unchanged):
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


