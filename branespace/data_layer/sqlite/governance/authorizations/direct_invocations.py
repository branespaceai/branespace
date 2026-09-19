"""Direct resource use projected from the existing capability trace family."""

from dataclasses import dataclass
from datetime import datetime

from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore, event_from_row
from branespace.kernel.domain.agents.runs.capability_invocation_traces import (
    CAPABILITY_INVOCATION_TRACE_EVENT_SOURCE as SOURCE,
)
from branespace.kernel.domain.agents.runs.capability_invocation_traces import (
    CAPABILITY_INVOCATION_TRACED_EVENT_TYPE as EVENT,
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


class SQLiteDirectResourceInvocationStore:
    def __init__(self, connection, *, transactions):
        self.connection, self.transactions = connection, transactions

    def get_if_direct(self, invocation_id):
        row = self.connection.execute(
            "SELECT 1 FROM events WHERE event_type = ? AND "
            "json_extract(payload_json, '$.invocation_id') = ? AND "
            "json_extract(payload_json, '$.schema_version') = 3 LIMIT 1",
            (EVENT, invocation_id),
        ).fetchone()
        return None if row is None else self.get(invocation_id)

    def get(self, invocation_id):
        rows = self.connection.execute(
            "SELECT * FROM events WHERE event_type = ? AND "
            "json_extract(payload_json, '$.invocation_id') = ? ORDER BY sequence LIMIT 4",
            (EVENT, invocation_id),
        ).fetchall()
        if not rows:
            return None
        if len(rows) > 3:
            raise ValueError("oauth_direct_prefix_invalid")
        previous, events = None, []
        for row in rows:
            event = event_from_row(row)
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
                    or event.created_at < events[-1].created_at
                    or any(
                        trace[key] != events[-1].payload[key]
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
            events.append(event)
            previous = current
        return DirectResourceInvocation(
            DirectResourceReservation(previous["reservation"]),
            previous["dispatch"],
            previous["settlement"],
            tuple(events),
        )

    def reserve(self, *, base, reservation, require_current):
        from .resource_use import require_resource_reservation

        reserved = DirectResourceReservation(reservation)
        identity = reserved.payload["invocation_id"]
        with self.transactions.transaction():
            if self.get(identity) is not None:
                raise ValueError("oauth_direct_invocation_already_reserved")
            require_current()
            require_resource_reservation(
                self.connection, self.transactions, reserved, kind="capability"
            )
            self._append(direct_resource_trace(base, reservation=reserved.payload))
        return self._require_readback(
            identity, reservation=reserved.payload, dispatch=None, settlement=None
        )

    def mark_dispatch(self, *, expected, base, protected_resource_dispatch, require_current):
        from .resource_use import require_resource_reservation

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
            require_resource_reservation(
                self.connection, self.transactions, reserved, kind="capability"
            )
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

    def _append(self, trace):
        return SQLiteEventStore(self.connection).append(
            event_type=EVENT,
            source=SOURCE,
            actor_id=trace["caller_plugin_id"],
            payload=trace,
        )

    def _require_readback(self, identity, **expected):
        current = self.get(identity)
        if current is None or current.trace[DIRECT_TRACE_FIELD] != expected:
            raise ValueError("oauth_direct_acknowledgement_unknown")
        return current
