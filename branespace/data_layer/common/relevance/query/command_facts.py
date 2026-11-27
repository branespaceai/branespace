"""Exact query projection, canonical prefix and private graph in one acquisition."""

from dataclasses import dataclass, fields
from importlib import import_module
from sys import modules as loaded_modules

from branespace.data_layer.common.relevance.current.material import TextMaterialComponents
from branespace.data_layer.common.transactions.fact_readers import (
    FactRowsExceeded,
    installed_fact_components,
)
from branespace.kernel.domain.agents.sessions.deletion import RESTORED_DELETION_EVENT
from branespace.kernel.domain.governance.identity import (
    RESOURCE_OWNERSHIP_RELATION_TYPE,
    PrincipalScope,
    ResourceOwnership,
)
from branespace.kernel.domain.relevance.query_history import (
    QUERY_OPERATION_BRANE,
    QUERY_OPERATION_EVENT,
    QUERY_OPERATION_SOURCE,
    invalid_query_history,
    query_record_from_event,
    require_query_transition,
)
from branespace.kernel.domain.relevance.query_operations import RelevanceQueryOperationRecord
from branespace.kernel.domain.substrate.branes import Brane
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable
from branespace.kernel.ports.relevance.query_commands import QueryOperationCreation

from .authority import _read_admitted_parts

_EVENT = ("sequence", "id", "event_type", "actor_id", "source", "payload_json", "created_at")
_BRANE = ("id", "brane_type", "source_event_id", "created_at")
_RECORD = tuple(field.name for field in fields(RelevanceQueryOperationRecord))
_OWNERSHIP = tuple(field.name for field in fields(ResourceOwnership))


@dataclass(frozen=True)
class QueryCommandFacts:
    record: object
    events: tuple
    head: object


class QueryCommandComponents:
    def __init__(self, dialect, *, common=None):
        self.dialect = dialect
        self.common = installed_fact_components(dialect) if common is None else common
        self.material = TextMaterialComponents(dialect)
        prefix = f"branespace.data_layer.{dialect}."
        self.native = import_module(
            prefix + ("relevance.queries.store" if dialect == "sqlite" else "relevance.queries")
        )
        journal = import_module(
            prefix + ("relevance.queries.journal" if dialect == "sqlite" else "relevance.journal")
        )
        self.event = journal.event_from_row if dialect == "sqlite" else journal._event
        self.ownership = loaded_modules[self.material.ownership.__module__]

    def _bind(self, name):
        return ":" + name if self.dialect in ("sqlite", "oracle") else "%(" + name + ")s"

    def _part(self, role, query, columns, values=None, *, ctes=()):
        null = "CAST(NULL AS bigint)" if self.dialect == "postgresql" else "NULL"
        scalar = " FROM dual" if self.dialect == "oracle" else ""
        return (
            [*ctes, role + " AS (" + query + ")"],
            [f"SELECT '{role}' AS record_role,'1' AS record_key,{null} AS record_position{scalar}"],
            [f"{role}.{name} AS {role}_{name}" for name in columns],
            [f"LEFT JOIN {role} ON k.record_role='{role}'"],
            values or {},
        )

    def parts(self, command, *, receipt=False):
        bind, record = self._bind, command.record
        operation = dict(query_operation=record.operation_id)
        owner_values = dict(
            query_focus=record.focus_session_id,
            query_principal=command.principal.principal_id,
            query_space=command.principal.private_space_id,
        )
        if self.dialect == "sqlite":
            identity = "json_extract(payload_json,'$.operation_id')=" + bind("query_operation")
        elif self.dialect == "postgresql":
            identity = "payload_json::jsonb->>'operation_id' COLLATE \"C\"=" + bind(
                "query_operation"
            )
        else:
            native = import_module(f"branespace.data_layer.{self.dialect}.database.event_queries")
            identity = (
                native.query_operation_match("query_operation")
                if self.dialect == "oracle"
                else native.identity_match("operation_id", "query_operation")
            )
        owner_query = (
            "SELECT * FROM resource_ownerships WHERE resource_id="
            + bind("query_focus")
            + " AND principal_id="
            + bind("query_principal")
            + " AND private_space_id="
            + bind("query_space")
        )
        parts = [
            self._part(
                "query_projection",
                "SELECT * FROM relevance_query_operations WHERE operation_id="
                + bind("query_operation"),
                _RECORD,
                operation,
            ),
            self._part(
                "query_events",
                "SELECT * FROM events WHERE (event_type="
                + bind("query_event")
                + " OR source="
                + bind("query_source")
                + ") AND "
                + identity,
                _EVENT,
                dict(query_event=QUERY_OPERATION_EVENT, query_source=QUERY_OPERATION_SOURCE),
            ),
            self._part(
                "query_brane", "SELECT * FROM branes WHERE id=" + bind("query_operation"), _BRANE
            ),
            self._part("query_owner", owner_query, _OWNERSHIP, owner_values),
            self._part(
                "query_exclusions",
                "SELECT CASE WHEN EXISTS (SELECT 1 FROM core_history_deletion_exclusions) "
                "OR EXISTS (SELECT 1 FROM events WHERE event_type="
                + bind("query_exclusion")
                + ") THEN 1 ELSE 0 END AS present"
                + (" FROM dual" if self.dialect == "oracle" else ""),
                ("present",),
                dict(query_exclusion=RESTORED_DELETION_EVENT),
            ),
        ]
        if receipt:
            return tuple(parts[:3])
        # Reuse the native canonical graph plan, replacing only its inert JSON
        # selector with the exact ownership projection in this same acquisition.
        batch = self.ownership._BATCH_QUERY
        start = batch.index("(")
        end = _matching_parenthesis(batch, start)
        wanted = (
            "query_wanted AS (SELECT resource_id,ownership_relation_id AS relation_id,"
            "source_event_id AS event_id FROM query_owner)"
        )
        tail = (
            batch[end + 1 :]
            .replace("wanted", "query_wanted")
            .replace("candidates", "query_candidates")
        )
        tail = tail.replace(":kind", bind("query_kind")).replace("%(kind)s", bind("query_kind"))
        whole = wanted + tail
        position = _top_select(whole)
        ctes, query = whole[:position].strip().rstrip(","), whole[position:].strip()
        query = query.rsplit("ORDER BY n.id", 1)[0].strip()
        columns = tuple(
            alias + "_" + name
            for alias, names in self.ownership._FACT_COLUMNS.items()
            for name in names
        )
        parts.append(
            self._part(
                "query_graph",
                query,
                (*columns, "candidate_count", "candidate_id"),
                dict(query_kind=RESOURCE_OWNERSHIP_RELATION_TYPE),
                ctes=(ctes,),
            )
        )
        if type(command) is QueryOperationCreation:
            private = (
                self.material.private_select
                + " AND b.id="
                + bind("query_focus")
                + " AND own.principal_id="
                + bind("query_principal")
                + " AND own.private_space_id="
                + bind("query_space")
            )
            parts.append(self._part("query_live", private, ("conversation_id",)))
        return tuple(parts)

    def read(self, session, command, *, receipt=False, expected_event=None):
        parts = self.parts(command, receipt=receipt)
        if not receipt:
            parts = (self.common.identity_parts(), *parts)
        streaming = False
        try:
            observation, rows = _read_admitted_parts(
                session, command.expected_history, self.common, parts
            )
        except FactRowsExceeded:
            # Rebinding may produce arbitrarily long valid PREPARED history.
            # Preserve the original streaming journal validator, inside this
            # same native scope and its original witness. Other fact overflows
            # still fail; no partial acquisition or broad error becomes proof.
            bounded = tuple(
                part
                for part in parts
                if not any(cte.startswith("query_events AS (") for cte in part[0])
            )
            observation, rows = _read_admitted_parts(
                session, command.expected_history, self.common, bounded
            )
            streaming = True
        if not receipt:
            identity = self.common.identity_decode(
                tuple(row for row in rows if row["record_role"].startswith("identity_"))
            )
            if (
                identity is None
                or PrincipalScope(identity.principal_id, identity.private_space_id)
                != command.principal
            ):
                raise CoreStorageUnavailable("Query command private owner changed.")
            self._require_owner(session, rows, command)
        projection = _single(rows, "query_projection", _RECORD, "operation_id")
        projection = None if projection is None else self.native._record(projection)
        brane = _single(rows, "query_brane", _BRANE, "id")
        brane = None if brane is None else Brane(**brane)
        if streaming:
            previous, head = session.relevance_queries._journal.read(command.record.operation_id)
            if (
                previous != projection
                or head is not None
                and head.sequence > observation.cursor.sequence
            ):
                invalid_query_history()
            events = ()
            if expected_event is not None:
                exact = session.events.get_event(expected_event.id)
                if (
                    exact != expected_event
                    or head is None
                    or exact.sequence > head.sequence
                    or query_record_from_event(exact).operation_id != command.record.operation_id
                ):
                    invalid_query_history()
                events = (exact,)
            return observation, QueryCommandFacts(projection, events, head)
        events = tuple(
            sorted(
                (self.event(row) for row in _rows(rows, "query_events", _EVENT, "id")),
                key=lambda event: event.sequence,
            )
        )
        previous, head = None, None
        for event in events:
            current = query_record_from_event(event)
            if (
                current.operation_id != command.record.operation_id
                or event.payload["previous_event_id"] != (None if head is None else head.id)
                or head is not None
                and event.sequence <= head.sequence
                or event.sequence > observation.cursor.sequence
            ):
                invalid_query_history()
            require_query_transition(previous, current)
            previous, head = current, event
        if (
            previous != projection
            or (head is None and brane is not None)
            or (
                head is not None
                and (
                    brane is None
                    or brane.brane_type != QUERY_OPERATION_BRANE
                    or brane.source_event_id != events[0].id
                )
            )
        ):
            invalid_query_history()
        return observation, QueryCommandFacts(projection, events, head)

    def _require_owner(self, session, rows, command):
        from branespace.kernel.domain.relevance.query_operations import RelevanceQueryOperationKind

        focus = command.record.focus_session_id
        if focus is None:
            if command.record.operation_kind is not RelevanceQueryOperationKind.READINESS:
                raise CoreStorageUnavailable("Query private conversation is unavailable.")
            return
        excluded = _single(rows, "query_exclusions", ("present",), "present")
        if excluded is None or excluded["present"] not in (0, 1):
            raise CoreStorageUnavailable("Query deletion custody is unavailable.")
        if (excluded["present"] or command.expected_history.transition_event_id is not None) and (
            focus
            in self.ownership.excluded_conversation_ids(session._connection, session.transactions)
        ):
            raise CoreStorageUnavailable("Query private conversation is excluded.")
        owner = _single(rows, "query_owner", _OWNERSHIP, "resource_id")
        if owner is None:
            raise CoreStorageUnavailable("Query private conversation is unavailable.")
        owner = ResourceOwnership(**owner)
        columns = tuple(
            alias + "_" + name
            for alias, names in self.ownership._FACT_COLUMNS.items()
            for name in names
        )
        graph = _rows(rows, "query_graph", (*columns, "candidate_count", "candidate_id"), "n_id")
        graph = sorted(graph, key=lambda row: (row["candidate_id"] or "", row["p_position"] or 0))
        self.material.ownership._require_ownership_records(owner, graph)
        if (
            type(command) is QueryOperationCreation
            and _single(rows, "query_live", ("conversation_id",), "conversation_id") is None
        ):
            raise CoreStorageUnavailable("Query private conversation is unavailable.")


def _rows(rows, role, columns, primary):
    return TextMaterialComponents._rows(rows, role, columns, primary)


def _single(rows, role, columns, primary):
    found = _rows(rows, role, columns, primary)
    if len(found) > 1:
        raise ValueError("Query acquisition has ambiguous records.")
    return None if not found else found[0]


def _matching_parenthesis(text, start):
    depth = 0
    for position in range(start, len(text)):
        depth += (text[position] == "(") - (text[position] == ")")
        if depth == 0:
            return position
    raise ValueError("Native ownership plan is malformed.")


def _top_select(text):
    depth = 0
    for position, character in enumerate(text):
        depth += (character == "(") - (character == ")")
        if depth == 0 and text.startswith("SELECT ", position):
            return position
    raise ValueError("Native ownership plan is malformed.")
