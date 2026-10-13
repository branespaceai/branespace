"""Canonical direct-resource prefix replay shared by concrete persistence readers."""

from dataclasses import dataclass
from datetime import datetime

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

    def reserve(self, *, base, reservation, require_current):
        reserved = DirectResourceReservation(reservation)
        identity = reserved.payload["invocation_id"]
        with self.transactions.transaction():
            if self.get(identity) is not None:
                raise ValueError("oauth_direct_invocation_already_reserved")
            require_current()
            self.require_oauth_fence(reserved)
            self._append(direct_resource_trace(base, reservation=reserved.payload))
        return self._require_readback(
            identity, reservation=reserved.payload, dispatch=None, settlement=None
        )

    def mark_dispatch(self, *, expected, base, protected_resource_dispatch, require_current):
        reserved = expected.reservation
        identity = reserved.payload["invocation_id"]
        dispatch = direct_resource_dispatch(reserved.payload, protected_resource_dispatch)
        with self.transactions.transaction():
            if (
                self.get(identity) != expected
                or expected.dispatch is not None
                or expected.settlement is not None
            ):
                raise ValueError("oauth_direct_dispatch_unavailable")
            require_current()
            self.require_oauth_fence(reserved)
            self._append(
                direct_resource_trace(base, reservation=reserved.payload, dispatch=dispatch)
            )
        return self._require_readback(
            identity, reservation=reserved.payload, dispatch=dispatch, settlement=None
        )

    def settle(self, *, expected, base, settlement, require_evidence):
        identity = expected.reservation.payload["invocation_id"]
        trace = direct_resource_trace(
            base,
            reservation=expected.reservation.payload,
            dispatch=expected.dispatch,
            settlement=settlement,
        )
        with self.transactions.transaction():
            if self.get(identity) != expected or expected.settlement is not None:
                raise ValueError("oauth_direct_settlement_unavailable")
            require_evidence()
            self._append(trace)
        return self._require_readback(identity, **trace[DIRECT_TRACE_FIELD])

    def _require_readback(self, identity, **expected):
        current = self.get(identity)
        if current is None or current.trace[DIRECT_TRACE_FIELD] != expected:
            raise ValueError("oauth_direct_acknowledgement_unknown")
        return current
