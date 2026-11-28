"""Canonical event reads and appends under the selected native owner."""

import json
import math
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import replace
from threading import get_ident

from branespace.data_layer.common.transactions.admission import read_history_pin
from branespace.data_layer.common.transactions.observations import ContentDecodeMemo
from branespace.data_layer.common.transactions.phase import (
    DeferredStorageSession,
    _ClosedCommandPhase,
    closed_writer_phase,
    poison_failed_fragment,
    repository_write,
    require_observation,
)
from branespace.kernel.domain.agents.runs import capability_invocation_traces as invocation_traces
from branespace.kernel.domain.memory import memory_operation_invocations as memory_events
from branespace.kernel.domain.models import model_embedding_invocations as embedding_events
from branespace.kernel.domain.models import model_invocations as model_events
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

_event_decoding = ContextVar("stored_event_decoding", default=None)
_event_decode_changes = ContextVar("stored_event_decode_changes", default=None)
_EVENT_COLUMNS = (
    "sequence",
    "id",
    "event_type",
    "actor_id",
    "source",
    "payload_json",
    "created_at",
)


class StoredEventDecodeMemo:
    """Bounded exact-row decoding owned by one prompt or one native phase.

    Every use still supplies all seven freshly fetched columns. This retains
    only pure decoded values, never selectors, permissions or storage authority.
    """

    def __init__(self):
        self._thread, self._closed, self._revision = get_ident(), False, 0
        self._rows = ContentDecodeMemo(maximum_entries=2048)
        self._keys, self._key_characters = {}, 0

    def classify_key(self, key):
        found = self._keys.get(key)
        if found is not None:
            return found
        found = is_secret_key(key)
        if len(self._keys) < 1024 and self._key_characters + len(key) <= 16_384:
            self._keys[key] = found
            self._key_characters += len(key)
        return found

    def clear(self):
        self._revision += 1
        self._rows.clear()
        self._keys.clear()
        self._key_characters = 0

    def close(self):
        self._closed = True
        self.clear()

    def read(self, columns):
        if not _original_stored_event_decoder():
            # A supplied decoder/validator owns its ordinary dispatch, even
            # when its input happens to equal an earlier canonical row.
            self.clear()
            return _decode_stored_event(columns, is_secret_key)
        revision = self._revision
        try:
            return self._rows.read(
                columns, lambda: _decode_stored_event(columns, self.classify_key)
            )
        finally:
            # A local invalidation can arrive during pure materialization. Do
            # not republish its answer beyond the owner's discarded lifetime.
            if self._closed or revision != self._revision:
                self.clear()


class _StoredEventDecoding(StoredEventDecodeMemo):
    """Default adapter-local binding when no explicit prompt lends its memo."""

    def __init__(self):
        super().__init__()
        self._token = _event_decoding.set(self)

    def close(self):
        if not self._closed:
            super().close()
            _event_decoding.reset(self._token)


class _BorrowedStoredEventDecoding:
    """The enclosing prompt binding owns disposal, not this nested native phase."""

    def close(self):
        pass


def _session_decode_changes(session):
    connection = getattr(session, "_connection", None)
    lease = getattr(connection, "_lease", None)
    if lease is None:
        return getattr(getattr(session, "transactions", None), "_local_changes", None)
    return getattr(getattr(lease, "_owner", None), "changes", None)


def begin_stored_event_decoding(session=None):
    current = _event_decoding.get()
    if (
        type(current) is StoredEventDecodeMemo
        and not current._closed
        and current._thread == get_ident()
        and _event_decode_changes.get() is not None
        and _event_decode_changes.get() is _session_decode_changes(session)
    ):
        # The caller lent only pure decoding before native admission. Keep
        # using fresh complete rows; do not shadow that memo with an empty one.
        # Its enclosing binding clears failures and its prompt owns disposal.
        return _BorrowedStoredEventDecoding()
    return _StoredEventDecoding()


@contextmanager
def bind_stored_event_decoding(memo, *, changes=None, session=None):
    """Lend pure decoding, scoped to its prompt's rollback notification owner.

    An absent memo suspends an enclosing loan for an unsupported provider.
    A supplied session must share the exact invalidation owner before borrowing.
    Neither identity comparison is an admission or a native transaction proof.
    """
    if memo is not None and (
        type(memo) is not StoredEventDecodeMemo or memo._closed or memo._thread != get_ident()
    ):
        raise TransactionScopeError("Stored-event decoding belongs to another owner.")
    if session is not None and (changes is None or changes is not _session_decode_changes(session)):
        memo = None
    token = _event_decoding.set(memo)
    changes_token = _event_decode_changes.set(changes if memo is not None else None)
    try:
        yield
    except BaseException:
        if memo is not None:
            memo.clear()
        raise
    finally:
        _event_decoding.reset(token)
        _event_decode_changes.reset(changes_token)


def read_stored_event(row):
    """Decode exact fresh columns; explicit prompt ownership may reuse the parse."""
    columns = tuple(row[name] for name in _EVENT_COLUMNS)
    owner = _event_decoding.get()
    if owner is None or owner._closed or owner._thread != get_ident():
        return _decode_stored_event(columns, is_secret_key)
    return owner.read(columns)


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
        parsed = json.loads(
            value,
            object_pairs_hook=json_object_without_duplicate_keys,
            parse_float=_finite_float,
            parse_constant=_reject_constant,
        )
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
    for name, value in zip(
        ("sequence", "id", "event_type", "actor_id", "source", "payload", "created_at"),
        (sequence, identity, kind, actor, source, payload, created),
        strict=True,
    ):
        object.__setattr__(event, name, value)
    return event


_EVENT_DECODER_PROGRAM = tuple(
    (name, globals()[name])
    for name in (
        "_decode_stored_event",
        "_stored_payload",
        "_finite_float",
        "_reject_constant",
        "json_object_without_duplicate_keys",
        "freeze_json_like",
        "require_non_empty",
        "validate_optional_actor_id",
        "_validate_no_raw_secret_values",
        "is_secret_key",
        "Event",
        "SECRET_EVENT_SOURCE",
        "SECRET_LIFECYCLE_PAYLOAD_PARSERS",
    )
)
_EVENT_JSON_LOADS = json.loads
_EVENT_SECRET_PARSERS = tuple(SECRET_LIFECYCLE_PAYLOAD_PARSERS.items())


def _original_stored_event_decoder():
    namespace = globals()
    try:
        return (
            all(namespace.get(name) is value for name, value in _EVENT_DECODER_PROGRAM)
            and json.loads is _EVENT_JSON_LOADS
            and len(SECRET_LIFECYCLE_PAYLOAD_PARSERS) == len(_EVENT_SECRET_PARSERS)
            and all(
                name is original_name and parser is original_parser
                for (name, parser), (original_name, original_parser) in zip(
                    SECRET_LIFECYCLE_PAYLOAD_PARSERS.items(), _EVENT_SECRET_PARSERS, strict=True
                )
            )
        )
    except RuntimeError, ValueError:
        return False


class ObservedEventCommands:
    """Share event persistence with an admitted writer without admitting raw writes.

    Materialize caller values before the fixed write boundary. A caller mapping
    cannot smuggle unrelated mutations into the append's acknowledgement.
    Ordinary append remains unchanged for existing composed domain commands.
    """

    def _projection_boundary(self, witness, ordinary):
        """Use whole-command abort only for its explicitly registered appenders."""
        if witness is not None:
            from branespace.data_layer.common.authorization_journal.resource.current_projection import (
                direct_projection_command,
            )

            return direct_projection_command(witness)
        transactions = self._transactions
        phase = getattr(transactions, "_storage_phase", None)
        if type(phase) is _ClosedCommandPhase and any(
            self is owner for owner in getattr(phase, "_event_appenders", ())
        ):
            phase.require_scope(phase.scope)
            if (
                phase.session.transactions is not transactions
                or phase.session._connection is not self._connection
            ):
                raise TransactionScopeError("Event fragment changed its complete command owner.")
            return poison_failed_fragment(phase)
        return ordinary()

    def _prompt_event_preserved(self, event_type, source, payload):
        tracked = getattr(self._transactions, "_prompt_write_interval", None)
        return (
            frozenset()
            if tracked is None
            else tracked.preserved
            if tracked.depth
            else event_preserved_domains(tracked.session, event_type, source, payload)
        )

    def _prompt_event_write(self, event_type, source, payload):
        from branespace.data_layer.common.transactions.observations import prompt_domain_command

        # A fixed enclosing command owns these event/projection fragments. An
        # independently nested repository command still supplies its own domain set.
        preserved = self._prompt_event_preserved(event_type, source, payload)
        return prompt_domain_command(self._transactions, preserved=preserved)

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
        preserved = self._prompt_event_preserved(event_type, source, payload)
        with repository_write(self, scope, prompt_unchanged=preserved):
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
        command.expected_history,
        command.event_type,
        command.actor_id,
        command.source,
        command.payload,
    )
    history = read_history_pin(provider.expected_history, command.expected_history)
    selected = (
        provider
        if provider.expected_history == history
        else replace(provider, expected_history=history)
    )
    committed = False
    try:
        with _writer(selected, wait_for_locks=wait_for_locks) as owner:
            written = _append(owner, command, dialect=dialect, defer_unstarted=not wait_for_locks)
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
    with closed_writer_phase(provider.phase_session(wait_for_locks=wait_for_locks)) as owner:
        yield owner


def _enter(owner, expected_history):
    if (
        type(owner) is not DeferredStorageSession
        or owner._closed
        or owner._entered
        or owner._used
        or owner._thread != get_ident()
        or owner._refresh_only
        or owner._source_only
        or owner._resource_only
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
            session._connection,
            expected_identity=history.identity,
            expected_revision=revision,
            expected_history=history,
        )
    else:
        raise TransactionScopeError("Canonical event admission is unavailable.")
    require_observation(observation, identity=history.identity, revision=revision, history=history)
    return observation


def _append(owner, command, *, dialect, defer_unstarted):
    session = _enter(owner, command.expected_history)
    try:
        with session.transactions.transaction(defer_unstarted=defer_unstarted) as scope:
            original = session.transactions.phase_checkpoint(scope)
            observation = _acquire(
                owner, dialect=dialect, expected_history=command.expected_history
            )
            session.transactions.require_phase_unchanged(scope, original)
            phase = _ClosedCommandPhase(session, scope, observation, dialect)
            session.transactions._storage_phase = phase
            try:
                event = session.events.append_in_current_transaction(
                    scope=scope,
                    event_type=command.event_type,
                    actor_id=command.actor_id,
                    source=command.source,
                    payload=command.payload,
                )
                if (
                    type(event) is not Event
                    or event.sequence <= observation.cursor.sequence
                    or (event.event_type, event.actor_id, event.source, event.payload)
                    != (command.event_type, command.actor_id, command.source, command.payload)
                ):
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


def _event_preserves_history(session, event_type, source, payload):
    from branespace.kernel.domain.agents.sessions.session_turns import (
        AGENT_SESSION_TURN_CONTEXT_SELECTED_EVENT_TYPE,
        AGENT_SESSION_TURN_EVENT_SOURCE,
        AgentSessionTurnState,
    )
    from branespace.kernel.domain.governance.scoped_permissions import (
        SCOPED_PERMISSION_GRANTED_EVENT_TYPE,
        SCOPED_PERMISSION_REVOKED_EVENT_TYPE,
    )
    from branespace.kernel.domain.tools.agent.authority.initial_consent import (
        FUNCTION_TOOL_TURN_RUN_BOUND_EVENT_TYPE,
    )

    if event_type in {SCOPED_PERMISSION_GRANTED_EVENT_TYPE, SCOPED_PERMISSION_REVOKED_EVENT_TYPE}:
        return True  # Direct grants are still read fresh at every exit.
    if source != AGENT_SESSION_TURN_EVENT_SOURCE:
        return False
    if event_type == AGENT_SESSION_TURN_CONTEXT_SELECTED_EVENT_TYPE:
        return True
    if event_type == FUNCTION_TOOL_TURN_RUN_BOUND_EVENT_TYPE:
        payload = json.loads(payload) if type(payload) is str else payload
        # The composed reader supplies native identity/history participants;
        # the raw graph helper alone cannot validate a native turn cohort.
        facts = session.function_tool_turns.by_id(payload["turn_id"])
        # A nonterminal turn is absent from every eligible history. Verify
        # canonical lifecycle, rather than trusting its mutable projection.
        return facts is not None and facts.turn.state is AgentSessionTurnState.RUNNING
    return False


def event_preserved_domains(session, event_type, source, payload):
    from branespace.kernel.domain.agents.sessions import session_turns as turns
    from branespace.kernel.domain.governance.scoped_permissions import (
        SCOPED_PERMISSION_GRANTED_EVENT_TYPE,
        SCOPED_PERMISSION_REVOKED_EVENT_TYPE,
    )

    model_domains = _model_event_preserved_domains(event_type, source, payload)
    if model_domains and _native_event_program_current(session):
        return model_domains
    if event_type in {SCOPED_PERMISSION_GRANTED_EVENT_TYPE, SCOPED_PERMISSION_REVOKED_EVENT_TYPE}:
        return frozenset({"history", "catalog"})
    if _event_preserves_history(session, event_type, source, payload):
        return frozenset({"history", "catalog", "authorization"})
    if source == turns.AGENT_SESSION_TURN_EVENT_SOURCE and event_type in {
        turns.AGENT_SESSION_TURN_ACCEPTED_EVENT_TYPE,
        turns.AGENT_SESSION_TURN_DISPATCH_STARTED_EVENT_TYPE,
        turns.AGENT_SESSION_TURN_CANCELLATION_REQUESTED_EVENT_TYPE,
        turns.AGENT_SESSION_TURN_CANCELLED_EVENT_TYPE,
        turns.AGENT_SESSION_TURN_COMPLETED_EVENT_TYPE,
        turns.AGENT_SESSION_TURN_FAILED_EVENT_TYPE,
        turns.AGENT_SESSION_TURN_OUTCOME_UNKNOWN_EVENT_TYPE,
    }:
        return frozenset({"catalog", "authorization"})
    return frozenset()


def capture_event_implementations(namespace, *, dialect):
    """Pin the native append program and its fixed projection helpers at import."""
    from importlib import import_module

    from branespace.data_layer.common.authorization_journal.ceremony.projection import access
    from branespace.data_layer.common.authorization_journal.resource import (
        current_facts,
        current_projection,
    )
    from branespace.data_layer.common.transactions import ImplementationBindings
    from branespace.data_layer.common.transactions.canonical_commands import (
        capture_command_implementations,
    )

    namespaces = (
        namespace,
        globals(),
        vars(model_events),
        vars(invocation_traces),
        vars(embedding_events),
        vars(memory_events),
        vars(current_projection),
        vars(current_facts),
        vars(access),
    )
    if dialect in ("mysql", "oracle", "sqlserver"):
        namespaces += (vars(import_module(f"branespace.data_layer.{dialect}.database.statements")),)
    return ImplementationBindings(
        binding for item in namespaces for binding in capture_command_implementations(item)
    )


def _embedding_event_preserves_connections(event_type, source, payload):
    """Only complete embedding facts are independent of connection authority."""
    from branespace.kernel.domain.models import model_embedding_invocations as embedding

    if source != embedding.MODEL_EMBEDDING_EVENT_SOURCE:
        return False
    plain = {
        embedding.MODEL_EMBEDDING_STARTED_EVENT_TYPE: None,
        embedding.MODEL_EMBEDDING_COMPLETED_EVENT_TYPE: "completed",
        embedding.MODEL_EMBEDDING_FAILED_EVENT_TYPE: "failed",
        embedding.MODEL_EMBEDDING_RESPONSE_INVALID_EVENT_TYPE: "response_invalid",
    }
    multimodal = {
        key.replace(".embedding.", ".embedding.multimodal."): value for key, value in plain.items()
    }
    if event_type not in plain and event_type not in multimodal:
        return False
    terminal = (plain if event_type in plain else multimodal)[event_type]
    try:
        if event_type in multimodal:
            parsed = embedding.model_multimodal_projection_fact_payload(
                terminal=terminal is not None, **payload
            )
        else:
            parsed = (
                embedding.parse_model_embedding_started_payload(payload)
                if terminal is None
                else embedding.parse_model_embedding_terminal_payload(payload)
            )
        return terminal is None or parsed["terminal_state"] == terminal
    except TypeError, ValueError, KeyError:
        return False


def _memory_event_preserves_connections(event_type, source, payload):
    """A parsed Memory operation fact does not publish a connection decision."""
    from branespace.kernel.domain.memory import memory_operation_invocations as memory

    if source != memory.MEMORY_OPERATION_EVENT_SOURCE:
        return False
    parsers = {
        memory.MEMORY_OPERATION_INTENT_RECORDED_EVENT_TYPE: memory.parse_memory_operation_intent_payload,
        memory.MEMORY_OPERATION_OUTCOME_RECORDED_EVENT_TYPE: memory.parse_memory_operation_outcome_payload,
    }
    parser = parsers.get(event_type)
    if parser is None:
        return False
    try:
        parser(payload)
    except TypeError, ValueError, KeyError:
        return False
    return True


def _native_event_program_current(session):
    from importlib import import_module

    from branespace.data_layer.common.transactions.canonical_commands import (
        command_implementations_current,
    )

    dialect = session.transactions._prompt_write_interval.dialect
    module = import_module(
        f"branespace.data_layer.{dialect}"
        + (".substrate.events.store" if dialect == "sqlite" else ".substrate.events")
    )
    prefix = {
        "sqlite": "SQLite",
        "postgresql": "PostgreSQL",
        "mysql": "MySQL",
        "oracle": "Oracle",
        "sqlserver": "SQLServer",
    }[dialect]
    return type(session.events) is getattr(
        module, prefix + "EventStore"
    ) and command_implementations_current(
        module._EVENT_COMMAND_IMPLEMENTATIONS, participants=(session.events,)
    )


def _model_event_preserved_domains(event_type, source, payload):
    # An exact event schema cannot smuggle another operation's correlation
    # fields. Unknown/malformed records keep ordinary appending and invalidate.
    try:
        value = json.loads(payload) if type(payload) is str else payload
        if source == model_events.MODEL_INVOCATION_EVENT_SOURCE:
            if event_type == model_events.MODEL_INVOCATION_STARTED_EVENT_TYPE:
                model_events.parse_model_invocation_started_payload(value)
                return frozenset({"catalog", "authorization"})
            if event_type in {
                model_events.MODEL_INVOCATION_COMPLETED_EVENT_TYPE,
                model_events.MODEL_INVOCATION_FAILED_EVENT_TYPE,
                model_events.MODEL_INVOCATION_RESPONSE_INVALID_EVENT_TYPE,
            }:
                parsed = model_events.parse_model_invocation_terminal_payload(value)
                if parsed["terminal_state"] == event_type.rsplit(".", 1)[-1]:
                    return frozenset({"catalog", "authorization"})
        from branespace.kernel.domain.model_context.persistence import (
            CONTEXT_EVENT_SOURCE,
            CONTEXT_GENERATION_USED,
        )

        if (
            source == CONTEXT_EVENT_SOURCE
            and event_type == CONTEXT_GENERATION_USED
            and (
                set(value)
                == {
                    "operation_id",
                    "generation_id",
                    "invocation_id",
                    "terminal_event_id",
                    "request_digest",
                }
                and all(type(item) is str and item for item in value.values())
            )
        ):
            return frozenset({"catalog", "authorization"})
        if _embedding_event_preserves_connections(
            event_type, source, value
        ) or _memory_event_preserves_connections(event_type, source, value):
            return frozenset({"catalog", "authorization"})
        if (
            source == invocation_traces.CAPABILITY_INVOCATION_TRACE_EVENT_SOURCE
            and event_type == invocation_traces.CAPABILITY_INVOCATION_TRACED_EVENT_TYPE
        ):
            invocation_traces.parse_capability_invocation_trace_payload_union(value)
            # Authorization checks select traces by invocation_id even when
            # another operation supplied the id. Preserve only catalog facts.
            return frozenset({"catalog"})
    except ValueError, TypeError, KeyError:
        pass
    return frozenset()
