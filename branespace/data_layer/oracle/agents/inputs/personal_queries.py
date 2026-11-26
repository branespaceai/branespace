"""Streaming native inventories; canonical lifecycle checks precede omission."""

from contextlib import closing
from itertools import chain, groupby

from branespace.data_layer.oracle.database.event_queries import (
    EXECUTION_LOOKUPS,
    execution_identity_match,
    identity_key,
)
from branespace.data_layer.oracle.database.statements import iter_rows, rows
from branespace.data_layer.oracle.substrate.events import _event
from branespace.kernel.domain.agents.routing.attempts import ROUTING_ATTEMPT_EVENT
from branespace.kernel.domain.agents.sessions.pending_inputs import (
    INPUT_EVENT,
    INPUT_SOURCE,
    PendingInput,
    PendingInputConflict,
    require_personal_input_facts,
)

_FIELDS = tuple(PendingInput.__dataclass_fields__)
ROUTE_FIELDS = (
    "attempt_id",
    "conversation_id",
    "request_key_digest",
    "state",
    "revision",
    "turn_id",
    "latest_event_id",
    "payload_json",
)


def _indexed_match(field, parameter=None):
    return execution_identity_match(field, parameter or field)


def _history_keys(field):
    # A correlated IN (identity, '?') in an outer join makes Oracle scan the
    # entire locator index. Two scalar lookup rows permit equality range seeks.
    # Union only keys; acquire canonical CLOB payloads once by event sequence.
    locator = EXECUTION_LOOKUPS[field].replace("payload_json", "f.payload_json")
    exact = identity_key(field).replace("payload_json", "f.payload_json")
    return (
        f", lookup_keys AS (SELECT {field} AS candidate_id,{field} AS lookup_key FROM candidates "
        f"UNION ALL SELECT {field},'?' FROM candidates), history_keys AS ("
        f"SELECT /*+ MATERIALIZE LEADING(k f) USE_NL(f) INDEX(f events_correlation_{field}) */ "
        "k.candidate_id,f.sequence FROM lookup_keys k JOIN events f "
        f"ON ({locator})=k.lookup_key AND f.event_type=:kind AND {exact}=k.candidate_id) "
    )


def input_events(connection, input_id):
    return iter_rows(
        connection,
        "SELECT * FROM events WHERE event_type=:kind AND "
        + _indexed_match("input_id")
        + " ORDER BY sequence",
        {"kind": INPUT_EVENT, "input_id": input_id},
    )


def candidate_inputs(connection, *, session_id=None, active=True, work_only=False, input_ids=None):
    # Select all memberships first, then load complete histories only for those
    # identities. A later foreign-session fact must still reach the validator.
    selected = ":session_id IS NULL" if session_id is None else _indexed_match("session_id")
    hint = (
        "/*+ INDEX(events events_event_type_idx) */ "
        if session_id is None
        else "/*+ INDEX(events events_correlation_session_id) */ "
    )
    parameters = {"kind": INPUT_EVENT, "session_id": session_id}
    candidates = (
        "WITH candidates AS (SELECT "
        + hint
        + identity_key("input_id")
        + " AS input_id FROM events WHERE event_type=:kind AND "
        + selected
        + " UNION SELECT input_id FROM conversation_pending_inputs WHERE "
        + (":session_id IS NULL" if session_id is None else "session_id=:session_id")
        + ")"
    )
    if input_ids is not None:
        parameters = {
            "kind": INPUT_EVENT,
            **{f"input_{i}": identity for i, identity in enumerate(input_ids)},
        }
        candidates = (
            "WITH candidates AS ("
            + " UNION ALL ".join(
                f"SELECT :input_{i} AS input_id FROM dual" for i in range(len(input_ids))
            )
            + ") "
        )
    query = (
        candidates
        + _history_keys("input_id")
        + "SELECT /*+ LEADING(c h e p) USE_NL(e p) INDEX(e) */ "
        "c.input_id AS candidate_id,p.latest_event_id AS projected_event_id, "
        + ", ".join(f'p."{field.upper()}" AS projected_{field}' for field in _FIELDS)
        + ", e.* FROM candidates c LEFT JOIN history_keys h ON h.candidate_id=c.input_id "
        "LEFT JOIN events e ON e.sequence=h.sequence"
        + " LEFT JOIN conversation_pending_inputs p ON p.input_id=c.input_id "
        "ORDER BY c.input_id NULLS FIRST,e.sequence"
    )
    with closing(iter_rows(connection, query, parameters)) as stream:
        for identity, grouped in groupby(stream, key=lambda record: record["candidate_id"]):
            first = next(grouped)
            if (
                active
                and (
                    first["projected_state"] in {"completed", "removed"}
                    or work_only
                    and first["projected_state"] == "held"
                )
                and first["source"] == INPUT_SOURCE
                and first["actor_id"] == "local.node.operator"
            ):
                record = PendingInput(**{field: first["projected_" + field] for field in _FIELDS})
                facts = (_event(item) for item in chain((first,), grouped))
                _, latest = require_personal_input_facts(record, facts)
                if (
                    first["projected_event_id"] != latest.id
                    or record.input_id != identity
                    or (session_id is not None and record.session_id != session_id)
                ):
                    raise PendingInputConflict("Personal input inventory is unavailable.")
                continue
            yield identity


def route_rows(connection, session_id):
    query = (
        "WITH candidates AS (SELECT /*+ INDEX(events events_correlation_session_id) */ "
        + identity_key("attempt_id")
        + " AS attempt_id FROM events WHERE event_type=:kind AND "
        + _indexed_match("session_id")
        + " UNION SELECT attempt_id FROM conversation_routing_attempts WHERE conversation_id=:session_id)"
        + _history_keys("attempt_id")
        + "SELECT /*+ LEADING(c h e p) USE_NL(e p) INDEX(e) */ "
        "c.attempt_id AS candidate_id,e.*, "
        + ", ".join("p." + field + " AS projected_" + field for field in ROUTE_FIELDS)
        + " FROM candidates c LEFT JOIN history_keys h ON h.candidate_id=c.attempt_id "
        "LEFT JOIN events e ON e.sequence=h.sequence"
        + " LEFT JOIN conversation_routing_attempts p ON p.attempt_id=c.attempt_id "
        "ORDER BY c.attempt_id NULLS FIRST,e.sequence"
    )
    return iter_rows(connection, query, {"kind": ROUTING_ATTEMPT_EVENT, "session_id": session_id})


def latest_route_ids(connection, session_id):
    return rows(
        connection,
        "WITH canonical AS (SELECT "
        + identity_key("attempt_id")
        + " AS attempt_id FROM events WHERE event_type=:kind AND "
        + _indexed_match("session_id")
        + " ORDER BY sequence DESC FETCH FIRST 1 ROW ONLY), projected AS ("
        "SELECT r.attempt_id FROM conversation_routing_attempts r LEFT JOIN events e ON e.id=r.latest_event_id "
        "WHERE r.conversation_id=:session_id ORDER BY COALESCE(e.sequence,9223372036854775807) DESC "
        "FETCH FIRST 1 ROW ONLY) SELECT attempt_id FROM canonical UNION SELECT attempt_id FROM projected",
        {"kind": ROUTING_ATTEMPT_EVENT, "session_id": session_id},
    )
