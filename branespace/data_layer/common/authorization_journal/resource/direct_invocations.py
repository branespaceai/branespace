"""Canonical direct-resource prefix replay shared by concrete persistence readers."""

from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime
from functools import partial
from threading import get_ident
from time import time_ns

from branespace.data_layer.common.transactions.canonical_commands import (
    capture_command_implementations,
    command_implementations_current,
)
from branespace.data_layer.common.transactions.observations import prompt_domain_command
from branespace.data_layer.common.transactions.phase import (
    StorageObservationPhase,
    repository_write,
)
from branespace.data_layer.common.transactions.phase import (
    _ClosedCommandPhase as _ClosedResourcePhase,
)
from branespace.kernel.domain.agents.runs.capability_invocation_traces import (
    CAPABILITY_INVOCATION_TRACE_EVENT_SOURCE as SOURCE,
)
from branespace.plugin_api.contracts.connection_authorization_oauth_v1._journals.direct_invocations import (
    DIRECT_TRACE_FIELD,
    direct_resource_dispatch,
    direct_resource_reservation,
    direct_resource_trace,
    parse_direct_resource_trace,
)


@dataclass(frozen=True)
class DirectResourceReservation:
    payload: object

    def __post_init__(self):
        object.__setattr__(self, "payload", direct_resource_reservation(self.payload))


@dataclass(frozen=True)
class DirectResourceInvocation:
    reservation: DirectResourceReservation
    dispatch: object
    settlement: object
    events: tuple

    @property
    def trace(self):
        return self.events[-1].payload


def replay_direct_resource_invocation(events):
    if not events:
        return None
    if len(events) > 3:
        raise ValueError("oauth_direct_prefix_invalid")
    previous, observed = None, []
    for event in events:
        trace = parse_direct_resource_trace(event.payload)
        current = trace[DIRECT_TRACE_FIELD]
        if event.actor_id != trace["caller_plugin_id"] or event.source != SOURCE:
            raise ValueError("oauth_direct_prefix_invalid")
        if previous is None:
            if current["dispatch"] is not None or current["settlement"] is not None:
                raise ValueError("oauth_direct_prefix_invalid")
            # Event timestamps have one-second precision. The live owner
            # enforces the exact monotonic 60-second limit; replay permits
            # only that limit plus the timestamp's fractional remainder.
            issued_ms = int(datetime.fromisoformat(event.created_at).timestamp() * 1000)
            if not 0 < current["reservation"]["deadline_epoch_ms"] - issued_ms < 61_000:
                raise ValueError("oauth_direct_deadline_invalid")
        else:
            if (
                previous["settlement"] is not None
                or previous["reservation"] != current["reservation"]
                or previous["dispatch"] is not None
                and previous["dispatch"] != current["dispatch"]
                or previous == current
                or previous["dispatch"] is None
                and current["dispatch"] is not None
                and current["settlement"] is not None
                or event.created_at < observed[-1].created_at
                or any(
                    trace[key] != observed[-1].payload[key]
                    for key in (
                        "invocation_id",
                        "command_name",
                        "command_origin",
                        "caller_plugin_id",
                        "capability_name",
                        "requested_provider_id",
                        "selected_provider_id",
                        "selected_provider_plugin_id",
                        "selected_capability_name",
                        "selected_risk_class",
                    )
                )
            ):
                raise ValueError("oauth_direct_prefix_invalid")
            if previous["dispatch"] is None and current["dispatch"] is not None:
                dispatched_ms = int(datetime.fromisoformat(event.created_at).timestamp() * 1000)
                if dispatched_ms >= current["reservation"]["deadline_epoch_ms"]:
                    raise ValueError("oauth_direct_deadline_invalid")
        observed.append(event)
        previous = current
    return DirectResourceInvocation(
        DirectResourceReservation(previous["reservation"]),
        previous["dispatch"],
        previous["settlement"],
        tuple(observed),
    )


class DirectResourceInvocationJournal:
    """Existing protocol transitions over adapter-owned writers, fences and reads."""

    def _with_observed_fence(self, operation, facts, phase, checkpoint):
        """Optional adapter-local binding; public journal signatures stay portable."""
        if operation not in ("reserve", "mark_dispatch"):
            raise ValueError("oauth_direct_observation_unavailable")
        return partial(getattr(self, operation), _observed_fence=(facts, phase, checkpoint))

    def _with_observed_transition(self, operation, facts, phase, checkpoint):
        """Reuse the exact writer prefix; committed acknowledgement stays independent."""
        if operation not in ("reserve", "mark_dispatch", "settle"):
            raise ValueError("oauth_direct_observation_unavailable")
        return partial(getattr(self, operation), _observed_transition=(facts, phase, checkpoint))

    @contextmanager
    def _transaction(self):
        phase = self.transactions._storage_phase
        if phase is None:
            with self.transactions.transaction() as scope:
                yield scope
            return
        if (
            type(phase) is not StorageObservationPhase
            or phase.scope is None
            or phase.session.direct_resource_invocations is not self
            or phase.session.transactions is not self.transactions
            or phase.session._connection is not self._connection
            or self.transactions._connection is not self._connection
            or self.transactions._scope is not phase.scope
        ):
            raise ValueError("oauth_direct_transaction_unavailable")
        phase.finish()
        yield phase.scope
        phase.finish()

    def _append_owned(self, trace, scope, *, _projection=None):
        # Only the fixed adapter append is acknowledged. Authority callbacks
        # must finish with their original witness before this boundary opens.
        with repository_write(self, scope):
            return (
                self._append(trace)
                if _projection is None
                else self._append(
                    trace,
                    _resource_projection=_projection,
                )
            )

    def _require_observed(self, identity, observed):
        from .observation import ResourcePhaseFacts
        from .permission_custody import require_writer_origin

        if type(observed) is not tuple or len(observed) != 3:
            raise ValueError("oauth_direct_observation_unavailable")
        facts, phase, checkpoint = observed
        if (
            type(facts) is not ResourcePhaseFacts
            or type(phase) is not StorageObservationPhase
            or phase.scope is None
            or phase.session.direct_resource_invocations is not self
            or phase.session.transactions is not self.transactions
            or phase.session._connection is not self._connection
            or self.transactions._storage_phase is not phase
            or facts.storage_observation.history != phase.observation.history
            or facts.invocation_id != identity
        ):
            raise ValueError("oauth_direct_observation_unavailable")
        facts.require_issued()
        require_writer_origin(
            facts, session=phase.session, scope=phase.scope, checkpoint=checkpoint
        )
        phase.require_unchanged(phase.scope, checkpoint)
        return facts

    def _require_fence(self, reservation, observed):
        if observed is None:
            self.require_oauth_fence(reservation)
            return
        facts = self._require_observed(reservation.payload["invocation_id"], observed)
        _, phase, checkpoint = observed
        if facts.current.disconnect_requested:
            self.require_oauth_fence(reservation)
        else:
            facts.require_oauth_fence(reservation)
        phase.require_unchanged(phase.scope, checkpoint)

    def _current(self, identity, observed):
        return (
            self.get(identity)
            if observed is None
            else self._require_observed(identity, observed).invocation
        )

    def _transition_result(self, identity, before, event, observed, **expected):
        if observed is None:
            return self._require_readback(identity, **expected)
        # This is a provisional result of the acknowledged append, not proof of
        # commit. The operation owner must acquire its independent committed
        # receipt before exposing it or performing another protected effect.
        events = () if before is None else before.events
        current = replay_direct_resource_invocation((*events, event))
        if current is None or current.trace[DIRECT_TRACE_FIELD] != expected:
            raise ValueError("oauth_direct_acknowledgement_unknown")
        return current

    def reserve(
        self,
        *,
        base,
        reservation,
        require_current,
        _observed_fence=None,
        _observed_transition=None,
    ):
        reserved = DirectResourceReservation(reservation)
        identity = reserved.payload["invocation_id"]
        with self._transaction() as scope:
            current = self._current(identity, _observed_transition)
            if current is not None:
                raise ValueError("oauth_direct_invocation_already_reserved")
            require_current()
            self._require_fence(reserved, _observed_transition or _observed_fence)
            event = self._append_owned(
                direct_resource_trace(base, reservation=reserved.payload), scope
            )
        return self._transition_result(
            identity,
            current,
            event,
            _observed_transition,
            reservation=reserved.payload,
            dispatch=None,
            settlement=None,
        )

    def mark_dispatch(
        self,
        *,
        expected,
        base,
        protected_resource_dispatch,
        require_current,
        _observed_fence=None,
        _observed_transition=None,
    ):
        reserved = expected.reservation
        identity = reserved.payload["invocation_id"]
        dispatch = direct_resource_dispatch(reserved.payload, protected_resource_dispatch)
        with self._transaction() as scope:
            if (
                self._current(identity, _observed_transition) != expected
                or expected.dispatch is not None
                or expected.settlement is not None
            ):
                raise ValueError("oauth_direct_dispatch_unavailable")
            require_current()
            self._require_fence(reserved, _observed_transition or _observed_fence)
            event = self._append_owned(
                direct_resource_trace(base, reservation=reserved.payload, dispatch=dispatch), scope
            )
        return self._transition_result(
            identity,
            expected,
            event,
            _observed_transition,
            reservation=reserved.payload,
            dispatch=dispatch,
            settlement=None,
        )

    def settle(self, *, expected, base, settlement, require_evidence, _observed_transition=None):
        identity = expected.reservation.payload["invocation_id"]
        trace = direct_resource_trace(
            base,
            reservation=expected.reservation.payload,
            dispatch=expected.dispatch,
            settlement=settlement,
        )
        with self._transaction() as scope:
            if (
                self._current(identity, _observed_transition) != expected
                or expected.settlement is not None
            ):
                raise ValueError("oauth_direct_settlement_unavailable")
            require_evidence()
            if _observed_transition is not None:
                self._require_observed(identity, _observed_transition)
            event = self._append_owned(trace, scope)
        return self._transition_result(
            identity, expected, event, _observed_transition, **trace[DIRECT_TRACE_FIELD]
        )

    def _require_readback(self, identity, **expected):
        current = self.get(identity)
        if current is None or current.trace[DIRECT_TRACE_FIELD] != expected:
            raise ValueError("oauth_direct_acknowledgement_unknown")
        return current


def _require_closed_authority(environment, facts):
    from branespace.plugin_api.contracts.connection_authorization_oauth_v1._authorization.credentials import (
        OAuthCredentialBundleMetadata,
    )

    current, inputs = facts.current, facts.inputs
    if inputs is None or facts.history != environment.source.runtime_history:
        raise ValueError("oauth_direct_current_inputs_unavailable")
    facts.require_runtime_cursor(environment.source.runtime_cursor)
    facts.require_permissions_selector(
        environment.caller.plugin_id, environment.provider.capability_name
    )
    environment.require_current_inputs(
        source=inputs.source,
        connection=inputs.connection,
        connection_revision=inputs.connection_revision,
        registration=inputs.registration,
        selection=inputs.selection,
        activations=facts.activations,
    )
    environment.require_policy(facts.permissions)
    if current.binding is None or current.pointer is None or current.disconnect_requested:
        raise ValueError("oauth_direct_current_authority_unavailable")
    (approval,) = (
        a for a in current.approvals if a.digest == current.binding["ceremony_approval_digest"]
    )
    original = approval.payload["operation_id"]
    (operation,) = (o for o in current.operations if o.record.payload["operation_id"] == original)
    (effect,) = (
        e
        for e in current.effects
        if e.record.payload["operation_id"] == original
        and e.pending is not None
        and e.record.kind == "code_exchange"
    )
    (validation,) = (
        v for v in current.validations if v.digest == current.pointer["validation_fact_digest"]
    )
    environment.require_authorization(
        lifecycle=current.lifecycle,
        lease=current.lease,
        binding=current.binding,
        pointer=current.pointer,
        metadata=OAuthCredentialBundleMetadata(validation.payload["candidate_metadata"]),
        approval=approval,
        ceremony_operation=operation,
        ceremony_effect=effect,
        now_epoch_ms=time_ns() // 1_000_000,
    )


def _closed_trace(command, environment, facts):
    from branespace.plugin_api.contracts.connection_authorization_oauth_v1._authorization.direct_commands import (
        DispatchDirectResource,
        ReserveDirectResource,
        SettleDirectResource,
    )
    from branespace.plugin_api.contracts.connection_authorization_oauth_v1._authorization.response_custody import (
        typed_response_binding,
    )
    from branespace.plugin_api.contracts.connection_authorization_oauth_v1._protocol.selections import (
        consumer_binding_digest,
    )
    from branespace.plugin_api.contracts.connection_authorization_oauth_v1._protocol.values import (
        value_digest,
    )

    current = facts.invocation
    if type(command) is ReserveDirectResource:
        if current is not None:
            raise ValueError("oauth_direct_invocation_already_reserved")
        fields = command.reservation_fields
        reservation = fields | {"oauth_fences": facts.prepare_oauth_fences(fields)}
        dispatch = settlement = None
    else:
        expected = replay_direct_resource_invocation(command.expected_events)
        if current != expected or current is None or current.settlement is not None:
            raise ValueError("oauth_direct_current_receipt_changed")
        reservation = current.reservation.payload
        facts.require_oauth_fence(current.reservation)
        settlement = None
        if type(command) is DispatchDirectResource:
            if current.dispatch is not None:
                raise ValueError("oauth_direct_dispatch_unavailable")
            dispatch = direct_resource_dispatch(reservation, command.protected_resource_dispatch)
        elif type(command) is SettleDirectResource:
            dispatch = current.dispatch
            if dispatch is None or command.prepared_response.reflection_blocked:
                raise ValueError("oauth_direct_success_settlement_unavailable")
        else:
            raise ValueError("oauth_direct_command_unavailable")
    environment.require_invocation(
        base=command.base,
        reservation=reservation,
        now_epoch_ms=time_ns() // 1_000_000,
    )
    if type(command) is SettleDirectResource:
        admitted = command.prepared_response.consume(
            expected_binding=typed_response_binding(
                operation_id=environment.invocation_id,
                source_binding_digest=consumer_binding_digest(environment.source.selection.payload),
                recipient_acceptance_digest=reservation["authority_scope"][
                    "recipient_confidentiality_acceptance_digest"
                ],
                dispatch_fence_digest=dispatch["dispatch_fence_digest"],
                protected_resource_dispatch_digest=value_digest(
                    "connection.authorization.oauth.protected_resource_dispatch.v1",
                    dispatch["protected_resource_dispatch"],
                ),
                **reservation["oauth_fences"],
            )
        )
        settlement = {
            "state": "succeeded",
            "diagnostic_code": None,
            "response_admission_digest": admitted,
        }
    return direct_resource_trace(
        command.base, reservation=reservation, dispatch=dispatch, settlement=settlement
    )


def execute_fixed_resource(owner, command, *, environment, request):
    """Acquire, validate and append inside one callback-free native writer."""
    from branespace.data_layer.common.authorization_journal.phase.acquisition import _pins
    from branespace.data_layer.common.transactions.phase import (
        DeferredStorageSession,
        require_observation,
    )
    from branespace.kernel.ports.external_authorizations.resources import OAuthResourceReadRequest
    from branespace.kernel.ports.substrate.transactions import TransactionScopeError
    from branespace.plugin_api.contracts.connection_authorization_oauth_v1._authorization.direct_commands import (
        DirectResourceCompletionRequired,
        DispatchDirectResource,
        ReserveDirectResource,
        SettleDirectResource,
    )
    from branespace.plugin_api.contracts.connection_authorization_oauth_v1._authorization.direct_environment import (
        OAuthDirectEnvironment,
    )

    if (
        type(owner) is not DeferredStorageSession
        or owner._closed
        or owner._entered
        or owner._used
        or not owner._resource_only
        or owner._refresh_only
        or owner._source_only
        or owner._thread != get_ident()
        or type(environment) is not OAuthDirectEnvironment
        or type(command)
        not in (ReserveDirectResource, DispatchDirectResource, SettleDirectResource)
    ):
        raise TransactionScopeError("Fixed resource command owner is unavailable.")
    if type(request) is not OAuthResourceReadRequest or request != OAuthResourceReadRequest(
        connection_type_id=environment.source.registration.payload["connection_type_id"],
        invocation_id=environment.invocation_id,
        caller_plugin_id=environment.caller.plugin_id,
        capability_name=environment.provider.capability_name,
        plugin_ids=environment.source.publication_plugin_ids,
        runtime_cursor=environment.source.runtime_cursor,
    ):
        raise TransactionScopeError("Fixed resource command changed its exact selectors.")
    owner._entered = owner._used = True
    session, reader = owner._session, None
    try:
        session._require_read_participants()
        if session.transactions._storage_phase is not None:
            raise TransactionScopeError("Fixed resource command requires a fresh native owner.")
        reader = session.oauth_resource_reader()
        with session.transactions.transaction() as scope:
            # Read acquisition has no owned mutation to acknowledge. Bind its
            # original native transaction before fetching any facts.
            original = session.transactions.phase_checkpoint(scope)
            observation, facts = reader.acquire(
                session,
                connection_type_id=request.connection_type_id,
                invocation_id=request.invocation_id,
                caller_plugin_id=request.caller_plugin_id,
                capability_name=request.capability_name,
                plugin_ids=request.plugin_ids,
                runtime_cursor=request.runtime_cursor,
                _projection=True,
            )
            identity, revision, history = _pins(session)
            require_observation(observation, identity=identity, revision=revision, history=history)
            if type(command) is SettleDirectResource and facts.current.disconnect_requested:
                session.transactions.require_phase_unchanged(scope, original)
                raise DirectResourceCompletionRequired("oauth_direct_completion_fence_required")
            _require_closed_authority(environment, facts)
            session.transactions.require_phase_unchanged(scope, original)
            # Ticket consumption follows fresh authority and the original
            # read-only witness. All remaining calls belong to this executor.
            trace = _closed_trace(command, environment, facts)
            phase = _ClosedResourcePhase(
                session, scope, observation, reader._reader._components.dialect
            )
            session.transactions._storage_phase = phase
            try:
                from .current_projection import _DirectProjectionWitness

                journal = session.direct_resource_invocations
                projection = _DirectProjectionWitness(phase, facts, trace)
                # This fixed append changes invocation custody only. Source,
                # ceremony, connection and grant facts are outside its write set.
                with prompt_domain_command(
                    session.transactions,
                    preserved=_direct_append_preserved(journal),
                    fragments=(journal,),
                ):
                    event = journal._append_owned(trace, scope, _projection=projection)
                projection.require_consumed(event)
                prefix = () if facts.invocation is None else facts.invocation.events
                result = replay_direct_resource_invocation((*prefix, event))
                if result is None or result.trace[DIRECT_TRACE_FIELD] != trace[DIRECT_TRACE_FIELD]:
                    raise ValueError("oauth_direct_append_acknowledgement_unknown")
                session._require_read_participants()
                final_witness = phase.witness()
                if owner._closed:
                    raise TransactionScopeError("Fixed resource owner closed before commit.")
                if phase._exit_owner is not None:
                    phase._exit_owner.seal(final_witness)
            finally:
                session.transactions._storage_phase = None
                phase.close()
        return result
    except BaseException:
        if session._idle_proof is not None:
            session._idle_proof.fail()
        raise
    finally:
        owner._entered = False
        if reader is not None:
            reader.close()


def capture_direct_append_implementations(namespace, journal_type, event_type, *, dialect):
    """Pin this adapter's complete append implementation at native import."""
    from importlib import import_module
    from sys import modules

    from branespace.data_layer.common.authorization_journal.ceremony.projection import access
    from branespace.data_layer.common.transactions.canonical_commands import event_commands

    from . import current_facts, current_projection

    namespaces = (
        namespace,
        globals(),
        vars(modules[event_type.__module__]),
        vars(current_projection),
        vars(current_facts),
        vars(access),
        vars(event_commands),
    )
    if dialect in ("mysql", "oracle", "sqlserver"):
        namespaces += (vars(import_module(f"branespace.data_layer.{dialect}.database.statements")),)
    return journal_type, tuple(
        binding for item in namespaces for binding in capture_command_implementations(item)
    )


def _direct_append_preserved(journal):
    from sys import modules

    module = modules.get(type(journal).__module__)
    captured = None if module is None else vars(module).get("_DIRECT_APPEND_IMPLEMENTATIONS")
    if (
        captured is None
        or type(journal) is not captured[0]
        or not command_implementations_current(captured[1], participants=(journal,))
    ):
        return ()
    return ("catalog", "authorization")
