"""Atomic catalog facts and their brane/causal projections; no transport or private seals."""

from __future__ import annotations

import sqlite3
from collections import defaultdict
from contextlib import contextmanager
from dataclasses import asdict
from itertools import permutations

from branespace.data_layer.agent_custody.graph_sets.catalog_bindings import (
    binding_guard_ready,
    current_catalog_authority,
    saved_binding_guard,
)
from branespace.data_layer.agent_custody.graph_sets.catalog_selection import (
    selected_currentness_query,
)
from branespace.data_layer.agent_custody.graph_sets.catalogs import (
    catalog_projection_write,
    catalog_projection_writers,
    latest_catalogs,
    read_catalog_batch,
    read_historical_catalog,
    read_public_saved_binding_facts,
    saved_binding_implementations,
)
from branespace.data_layer.sqlite.database._dependency_memo import _DependencyMemo
from branespace.data_layer.sqlite.governance.connections.recipient_acceptance import (
    RecipientAcceptancePersistenceError,
    SQLiteRecipientAcceptanceStore,
)
from branespace.data_layer.sqlite.governance.connections.remote_client_selections import (
    SQLiteRemoteClientSelectionStore,
)
from branespace.data_layer.sqlite.governance.connections.remote_sources import (
    SQLiteRemoteSourceStore,
)
from branespace.data_layer.sqlite.governance.connections.store import SQLiteConnectionStore
from branespace.data_layer.sqlite.governance.permissions.scoped_store import (
    SQLiteScopedPermissionGrantStore,
)
from branespace.data_layer.sqlite.substrate.branes.store import SQLiteBraneStore, brane_from_row
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore, event_from_row
from branespace.data_layer.sqlite.substrate.relations.store import (
    SQLiteRelationStore,
    relation_from_rows,
)
from branespace.data_layer.sqlite.transactions.native import native_sqlite_connection
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.data_layer.transactions.observations import (
    graph_reader_implementations,
    read_graph_observation,
)
from branespace.kernel.domain.governance.scoped_permissions import (
    SCOPED_PERMISSION_EVENT_SOURCE,
    SCOPED_PERMISSION_GRANTED_EVENT_TYPE,
    ScopedPermissionGrantStatus,
)
from branespace.kernel.domain.substrate.branes import RelationParticipant, RelationTargetType
from branespace.kernel.domain.substrate.connections import (
    CONNECTION_CREATED_EVENT_TYPE,
    CONNECTION_EVENT_SOURCE,
    CONNECTION_UPDATED_EVENT_TYPE,
    connection_binding_digest,
    parse_connection_created_payload,
    parse_connection_updated_payload,
)
from branespace.kernel.domain.tools.agent.values.json_values import parse_bounded_json
from branespace.kernel.domain.tools.agent.values.primitives import require_correlation_id
from branespace.kernel.domain.tools.remote.operations import (
    CATALOG_EVENT_SOURCE,
    CATALOG_EVENTS,
    CATALOG_OPERATION_RELATION,
    CATALOG_OPERATION_SCHEMA_ID,
    CatalogOperation,
    CatalogOperationRecord,
    catalog_dispatch_fact,
    catalog_observed_fact,
    catalog_rejected_fact,
    catalog_reservation_fact,
    replay_catalog_event,
)
from branespace.kernel.domain.tools.remote.recipient_acceptance import (
    static_mcp_recipient_acceptance_id,
)
from branespace.kernel.domain.tools.remote.selection import catalog_selection_matches
from branespace.kernel.ports.tools.catalog_operations import (
    CatalogCompareAndSetLost as CatalogCompareAndSetLost,
)
from branespace.kernel.ports.tools.catalog_operations import (
    CatalogObservationChanged as CatalogObservationChanged,
)
from branespace.kernel.ports.tools.catalog_operations import (
    CatalogPersistenceUnavailable as CatalogPersistenceUnavailable,
)

_catalog_get_memo = _DependencyMemo(
    maximum_queries=4096,
    maximum_entry_bytes=16 * 1024 * 1024,
    maximum_total_bytes=64 * 1024 * 1024,
    maximum_entries=128,
)


_LATEST_RESERVATION = (
    """SELECT payload_json FROM events WHERE source = ? AND event_type = ?
                   AND json_extract(payload_json, '$.record.authority_scope.remote_source_id') = ?
                   AND json_extract(payload_json, '$.record.connection_id') = ?
                   ORDER BY sequence DESC LIMIT 1"""
)


class SQLiteCatalogOperationStore:
    def __init__(self, connection: sqlite3.Connection, *, transactions: SQLiteUnitOfWork):
        self._connection, self._transactions = connection, transactions
        self._events = SQLiteEventStore(connection)
        self._branes = SQLiteBraneStore(connection)
        self._relations = SQLiteRelationStore(connection)

    def get(self, operation_id: str) -> CatalogOperation | None:
        require_correlation_id(operation_id)
        with self._read_snapshot():
            if (
                self._memo_eligible()
                and type(native_sqlite_connection(self._connection)) is sqlite3.Connection
                and self._connection.row_factory is sqlite3.Row
                and self._connection.text_factory is str
            ):
                # Match the other native adapters: acquire the complete journal
                # and graph as sets, including every redundant projection check.
                return self.get_many((operation_id,))[0]
            return self._get_snapshot(operation_id)

    def get_many(self, operation_ids: tuple[str, ...]) -> tuple[CatalogOperation | None, ...]:
        """Read at most 64 historical operations with one bounded set of SQL reads.

        This is journal/projection validation only. Current authority and credential
        custody remain the responsibility of their existing live checks.
        """
        if type(operation_ids) is not tuple or len(operation_ids) > 64:
            raise ValueError("catalog batch requires at most 64 operation identities")
        for identity in operation_ids:
            require_correlation_id(identity)
        if not operation_ids:
            return ()
        with self._read_snapshot():
            if not self._memo_eligible() or (
                type(native_sqlite_connection(self._connection)) is not sqlite3.Connection
                or self._connection.row_factory is not sqlite3.Row
                or self._connection.text_factory is not str
            ):
                return tuple(self.get(identity) for identity in operation_ids)

            return read_graph_observation(
                self, operation_ids, lambda: self._get_batch_snapshot(operation_ids),
                participant="catalog_operations", implementations=_GRAPH_READERS,
            )

    def _get_batch_snapshot(self, identities):
        result = read_catalog_batch(self, identities, dialect="sqlite", memo=_catalog_get_memo)
        if result is not NotImplemented:
            return result
        return self._get_large_batch_snapshot(identities)

    def _get_large_batch_snapshot(self, identities):
        # Read the same complete inputs as _get_snapshot; index only within this
        # SQLite snapshot. SQL dependency renewal includes all projection rows,
        # not merely a journal head, so same-head corruption also invalidates reuse.
        def fetch(sql, parameters):
            cursor = self._connection.execute(sql, parameters)
            try:
                return cursor.description, cursor.fetchall()
            finally:
                cursor.close()

        marks = ",".join("?" for _ in identities)
        # Drive the existing expression index once per requested identity. A bulk
        # IN filter otherwise chooses a scan of every catalog event at this size.
        unique_identities = tuple(dict.fromkeys(identities))
        values = ",".join("(?)" for _ in unique_identities)
        lineage_description, lineage_rows = fetch(
            f"""SELECT events.*, json_extract(payload_json, '$.operation_id') AS operation_identity,
                    json_extract(payload_json, '$.record.connection_revision') AS connection_revision,
                    json_extract(payload_json, '$.record.grant_event_revision') AS grant_event_revision
                FROM (VALUES {values}) AS requested CROSS JOIN events
                WHERE event_type IN (
                    'kernel.agent_tool.catalog.reserved', 'kernel.agent_tool.catalog.dispatch_started',
                    'kernel.agent_tool.catalog.observed', 'kernel.agent_tool.catalog.rejected')
                AND json_extract(payload_json, '$.operation_id') = requested.column1
                ORDER BY sequence LIMIT ?""",
            (*unique_identities, len(unique_identities) * 3 + 1),
        )
        lineages, parent_sequences = defaultdict(list), set()
        for row in lineage_rows:
            lineages[row["operation_identity"]].append(row)
        for rows in lineages.values():
            if len(rows) > 3:
                raise ValueError
            parent_sequences.update(
                (rows[0]["connection_revision"], rows[0]["grant_event_revision"])
            )
        parent_marks = ",".join("?" for _ in parent_sequences)
        parent_description, parent_rows = fetch(
            f"SELECT * FROM events WHERE sequence IN ({parent_marks}) ORDER BY sequence",
            tuple(sorted(parent_sequences)),
        )
        parents = {row["sequence"]: row for row in parent_rows}
        brane_description, brane_rows = fetch(
            f"SELECT id, brane_type, source_event_id, created_at FROM branes WHERE id IN ({marks}) ORDER BY id",
            identities,
        )
        branes = {row["id"]: row for row in brane_rows}
        relation_query = f"""SELECT id, relation_type, source_event_id, created_at, weight, schema_version
            FROM relations WHERE id IN ({marks}) OR id IN (
                SELECT relation_id FROM relation_participants
                WHERE target_type = 'brane' AND target_id IN ({marks}))"""
        relation_description, relation_rows = fetch(
            relation_query + " ORDER BY created_at, id", (*identities, *identities)
        )
        relations = {row["id"]: row for row in relation_rows}
        participant_description, participant_rows = fetch(
            f"""SELECT relation_id, role, target_type, target_id, position
                FROM relation_participants WHERE relation_id IN (
                    SELECT id FROM ({relation_query})) ORDER BY relation_id, position""",
            (*identities, *identities),
        )
        participants, adjacency = defaultdict(list), defaultdict(list)
        for row in participant_rows:
            participants[row["relation_id"]].append(row)
        adjacency_description, adjacency_rows = fetch(
            f"SELECT * FROM relation_adjacency WHERE relation_id IN ({marks}) ORDER BY relation_id",
            identities,
        )
        for row in adjacency_rows:
            adjacency[row["relation_id"]].append(row)

        def relation(identity):
            row = relations.get(identity)
            return None if row is None else relation_from_rows(row, participants[identity])

        related_rows = defaultdict(list)
        for row in relation_rows:
            targets = {
                participant["target_id"]
                for participant in participants[row["id"]]
                if participant["target_type"] == "brane"
            }
            for target in targets:
                related_rows[target].append(row["id"])

        def related(identity):
            return tuple(relation(related_id) for related_id in related_rows[identity])

        def reconstruct(identity):
            current, first, expected_participants = self._replay_lineage(
                identity, lineages[identity], parents=parents
            )
            row = branes.get(identity)
            return self._validated_snapshot(
                current,
                first,
                expected_participants,
                None if row is None else brane_from_row(row),
                relation(identity),
                read_related=lambda: related(identity),
                read_adjacency=lambda: adjacency[identity],
            )

        def present(row):
            return () if row is None else (row,)

        observations = []
        for identity in identities:
            rows = lineages[identity]
            parent_ids = (
                ()
                if not rows
                else (rows[0]["connection_revision"], rows[0]["grant_event_revision"])
            )
            observations.append(
                (
                    identity,
                    (
                        (lineage_description, rows),
                        *(
                            (parent_description, present(parents.get(parent_id)))
                            for parent_id in parent_ids
                        ),
                        (brane_description, present(branes.get(identity))),
                        (relation_description, present(relations.get(identity))),
                        (participant_description, participants[identity]),
                        (
                            relation_description,
                            tuple(relations[related_id] for related_id in related_rows[identity]),
                        ),
                        (
                            participant_description,
                            tuple(
                                row
                                for related_id in related_rows[identity]
                                for row in participants[related_id]
                            ),
                        ),
                        (adjacency_description, adjacency[identity]),
                    ),
                )
            )
        return _catalog_get_memo._read_observed_batch(
            key=(identities[0], SQLiteCatalogOperationStore._get_batch_snapshot),
            observations=observations,
            reconstruct=reconstruct,
            retain=lambda result: type(result) is CatalogOperation,
        )

    def _memo_eligible(self):
        # Custom storage readers keep their original execution and dependencies.
        return (
            type(self) is SQLiteCatalogOperationStore
            and set(vars(self))
            == {"_connection", "_transactions", "_events", "_branes", "_relations"}
            and all(
                type(store) is expected
                and set(vars(store)) == (
                    {"_connection", "_transactions"}
                    if expected is SQLiteEventStore else {"_connection"}
                )
                and (expected is not SQLiteEventStore or store._transactions is None)
                and store._connection is self._connection
                for store, expected in (
                    (self._events, SQLiteEventStore),
                    (self._branes, SQLiteBraneStore),
                    (self._relations, SQLiteRelationStore),
                )
            )
        )

    def _get_uncached(self, operation_id: str) -> CatalogOperation | None:
        """Repair and post-write checks always reconstruct inside the same envelope."""
        require_correlation_id(operation_id)
        with self._read_snapshot():
            return self._get_snapshot(operation_id)

    def _get_snapshot(self, operation_id: str) -> CatalogOperation | None:
        current, first, participants = self._lineage(operation_id)
        brane, relation = (
            self._branes.get_brane(operation_id),
            self._relations.get_relation(operation_id),
        )
        return self._validated_snapshot(
            current,
            first,
            participants,
            brane,
            relation,
            read_related=lambda: self._relations.list_relations_for_brane(operation_id),
            read_adjacency=lambda: self._connection.execute(
                "SELECT * FROM relation_adjacency WHERE relation_id = ?", (operation_id,)
            ).fetchall(),
        )

    def _validated_snapshot(
        self, current, first, participants, brane, relation, *, read_related, read_adjacency
    ):
        if current is None:
            if brane is not None or relation is not None:
                raise ValueError
            return None
        self._require_brane(brane, first)
        if relation is None or (
            relation.relation_type,
            relation.participants,
            relation.source_event_id,
            relation.weight,
            relation.schema_version,
        ) != (
            CATALOG_OPERATION_RELATION,
            participants,
            first.id,
            1.0,
            1,
        ):
            raise ValueError
        related = tuple(
            item for item in read_related() if item.relation_type == CATALOG_OPERATION_RELATION
        )
        if related != (relation,):
            raise ValueError
        expected_adjacency = sorted(
            (
                a.target_type.value,
                a.target_id,
                relation.relation_type,
                first.sequence,
                relation.id,
                b.role,
                b.target_type.value,
                b.target_id,
                relation.created_at,
                first.id,
            )
            for a, b in permutations(relation.participants, 2)
        )
        actual_adjacency = read_adjacency()
        if sorted(tuple(row) for row in actual_adjacency) != expected_adjacency:
            raise ValueError
        return current

    def observation_at(self, revision: int) -> CatalogOperation:
        """Resolve one exact canonical observation; never reconstruct its contents."""
        with self._read_snapshot():
            current = self.historical_observation_at(revision)
            current_revision, _ = self._require_loaded_observation_current(current)
            if current_revision != revision:
                raise ValueError
            return current

    def public_saved_binding_facts(
        self, revision, *, source_id, readiness_revision, scope=None, selected_definitions=None,
    ):
        """Complete public metadata in the existing exact read or writer phase."""
        return read_public_saved_binding_facts(
            self, revision, source_id=source_id, readiness_revision=readiness_revision,
            scope=scope, selected_definitions=selected_definitions, dialect='sqlite', implementations=_SAVED_READERS,
        )

    def historical_observation_at(self, revision: int) -> CatalogOperation:
        """Inspect saved lineage only; this establishes no currentness or custody."""
        with self._read_snapshot():
            if type(revision) is not int or not 0 < revision < 2**63:
                raise ValueError
            if (
                self._memo_eligible()
                and type(native_sqlite_connection(self._connection)) is sqlite3.Connection
                and self._connection.row_factory is sqlite3.Row
                and self._connection.text_factory is str
            ):
                result = read_historical_catalog(
                    self, revision, dialect="sqlite", implementations=_GRAPH_READERS,
                    event_decoder=event_from_row, memo=_catalog_get_memo,
                )
                if result is not NotImplemented:
                    return result
            row = self._connection.execute(
                "SELECT * FROM events WHERE sequence = ?", (revision,)
            ).fetchone()
            if row is None:
                raise ValueError
            event = event_from_row(row)
            if (event.source, event.event_type) != (CATALOG_EVENT_SOURCE, CATALOG_EVENTS[2]):
                raise ValueError
            current = self.get(event.payload["operation_id"])
            if (
                current is None
                or current.state != "observed"
                or current.terminal_fact != event.payload
            ):
                raise ValueError
            return current

    def latest_for_source(self, *, source_id: str, connection_id: str):
        return self.latest_for_sources(((source_id, connection_id),))[0]

    def latest_for_sources(self, selectors):
        return latest_catalogs(self, selectors, dialect="sqlite", head_query=_LATEST_RESERVATION)

    def saved_observation_with_readiness(self, revision: int, *, readiness_revision=None, selected_definitions=None):
        original, revision, readiness, _ = self.saved_observation_with_readiness_and_authorization(
            revision, readiness_revision=readiness_revision, selected_definitions=selected_definitions
        )
        return original, revision, readiness

    def saved_observation_lineage(self, revision, *, readiness_revision=None, selected_definitions=None):
        return self.saved_observation_with_readiness_and_authorization(
            revision, readiness_revision=readiness_revision, selected_definitions=selected_definitions,
            _lineage_only=True)[:3]

    def require_saved_observation_authorization(self, original):
        with self._read_snapshot():
            if type(original) is not CatalogOperation or original.state != "observed":
                raise ValueError("Saved catalog lineage is unavailable.")
            return self._require_recipient(original.record, observation=True)

    def can_read_saved_binding_guard(self):
        return binding_guard_ready(self, dialect="sqlite", implementations=_SAVED_READERS)

    def saved_binding_guard(self, original):
        return saved_binding_guard(self, original, dialect="sqlite", implementations=_SAVED_READERS)

    def saved_observation_with_readiness_and_authorization(
        self, revision: int, *, readiness_revision=None, selected_definitions=None, _lineage_only=False
    ):
        """Retain selected lineage and join one equivalent admitted readiness fact.

        A caller without a pinned readiness revision may use the latest observation.
        Rechecking the original first preserves permanent mismatch quarantine even
        when a later catalog changes back. Neither path recovers catalog contents.
        """
        with self._read_snapshot():
            original = self.historical_observation_at(revision)
            original_revision, authorization = self._require_loaded_observation_current(
                original, selected_definitions=selected_definitions, _lineage_only=_lineage_only
            )
            if original_revision != revision:
                raise ValueError
            value = original.record.payload
            if readiness_revision is None:
                # Match the existing partial index predicate for operation-id seeks;
                # the narrower equality alone makes SQLite rescan every reservation.
                row = self._connection.execute(
                    """SELECT later.sequence FROM events AS later JOIN events AS reserved
                       ON reserved.event_type IN (
                           'kernel.agent_tool.catalog.reserved', 'kernel.agent_tool.catalog.dispatch_started',
                           'kernel.agent_tool.catalog.observed', 'kernel.agent_tool.catalog.rejected')
                       AND reserved.event_type = 'kernel.agent_tool.catalog.reserved'
                       AND json_extract(reserved.payload_json, '$.operation_id') =
                           json_extract(later.payload_json, '$.operation_id')
                       WHERE later.event_type = 'kernel.agent_tool.catalog.observed'
                       AND later.sequence >= ?
                       AND json_extract(later.payload_json, '$.source_binding_digest') = ?
                       AND json_extract(later.payload_json, '$.client_binding_digest') = ?
                       AND json_extract(reserved.payload_json, '$.record.connection_id') = ?
                       ORDER BY later.sequence DESC LIMIT 1""",
                    (
                        revision,
                        value["authority_scope"]["remote_source_binding_digest"],
                        value["authority_scope"]["remote_client_binding_digest"],
                        value["connection_id"],
                    ),
                ).fetchone()
                if row is None:
                    raise ValueError
                readiness_revision = row["sequence"]
            if type(readiness_revision) is not int or readiness_revision < revision:
                raise ValueError
            readiness = (
                original
                if readiness_revision == revision
                else self.historical_observation_at(readiness_revision)
            )
            # Original currentness already validates this recipient and every
            # later mismatch in this read snapshot. An exact equivalent witness
            # still needs its own full journal/projections, but no second replay
            # of the same OAuth authorization history or recipient evidence.
            if (
                readiness.record.payload["authority_scope"] != value["authority_scope"]
                or readiness.record.payload["connection_id"] != value["connection_id"]
                or readiness.record.payload["connection_revision"] != value["connection_revision"]
                or readiness.record.grant != original.record.grant
                or not catalog_selection_matches(
                    readiness, selected_definitions, original_catalog_digest=original.terminal_fact["catalog_digest"]
                )
            ):
                raise CatalogPersistenceUnavailable("catalog_observation_changed")
            return original, readiness_revision, readiness, authorization

    def require_observation_current(self, expected: CatalogOperation) -> int:
        revision, _ = self._require_observation_current(expected)
        return revision

    def _require_observation_current(self, expected: CatalogOperation):
        """A detached expected operation needs its own fresh canonical read."""
        with self._read_snapshot():
            if type(expected) is not CatalogOperation or expected.state != "observed":
                raise ValueError
            if self.get(expected.record.payload["operation_id"]) != expected:
                raise ValueError
            return self._require_loaded_observation_current(expected)

    def _require_loaded_observation_current(
        self, expected: CatalogOperation, *, selected_definitions=None, _lineage_only=False,
    ):
        """Check currentness after canonical loading in this same snapshot.

        A later observed mismatch permanently invalidates this observation.

        Compare the same source/client/connection across operation identities,
        including observations by another host owner. A later change back does
        not revive an older catalog. Return its canonical observation event
        sequence; this read performs no refresh or dispatch.
        """
        with self._read_snapshot():
            if type(expected) is not CatalogOperation or expected.state != "observed":
                raise ValueError
            authorization = None if _lineage_only else self._require_recipient(expected.record, observation=True)
            ctes, query, parameters = _currentness_parts(expected, selected_definitions=selected_definitions)
            currentness = self._connection.execute(
                "WITH " + ctes + " " + query, parameters,
            ).fetchone()
            if currentness is None:
                raise ValueError
            if currentness["conflict_payload_json"] is not None:
                fact = parse_bounded_json(currentness["conflict_payload_json"], maximum_bytes=32_768)
                # Validate the conflicting canonical lineage and projections
                # before interpreting it. Corruption also blocks admission.
                current = self.get(fact["operation_id"])
                if current is None or current.state != "observed":
                    raise ValueError
                raise CatalogObservationChanged("catalog_observation_changed")
            return currentness["sequence"], authorization

    def require_dispatch_current(self, expected: CatalogOperation) -> CatalogOperation:
        """Read the exact still-authorized dispatch before credential use or admission."""
        with self._read_snapshot():
            self._require_dispatch(expected)
            self._require_current(expected.record)
            return expected

    def require_oauth_dispatch_current(self, expected: CatalogOperation):
        """Return the canonical OAuth read only after all dispatch checks pass."""
        with self._read_snapshot():
            self._require_dispatch(expected)
            if expected.record.payload["credential_fences"]["credential_revision"] is None:
                raise ValueError
            authorization = self._require_current(expected.record)
            if authorization is None:
                raise ValueError
            snapshot, metadata = authorization
            return expected, snapshot, metadata

    def _require_dispatch(self, expected):
        if type(expected) is not CatalogOperation or expected.state != "dispatch_started":
            raise ValueError
        if self.get(expected.record.payload["operation_id"]) != expected:
            raise ValueError

    def reserve(self, *, scope, record: CatalogOperationRecord) -> CatalogOperation:
        with self._mutation(scope):
            fact = catalog_reservation_fact(record)
            identity = record.payload["operation_id"]
            if self.get(identity) is not None:
                raise CatalogCompareAndSetLost("catalog_operation_identity_reused")
            self._require_current(record)
            event = self._append(CATALOG_EVENTS[0], fact)
            with catalog_projection_write(self, self._branes, _PROJECTION_WRITERS):
                self._branes.create_brane(
                    brane_id=identity, brane_type=CATALOG_OPERATION_SCHEMA_ID, source_event_id=event.id
                )
            self._write_relation(record, event, self._participants(record, event))
            return self._readback(replay_catalog_event(None, event.event_type, fact))

    def mark_dispatch_started(
        self, *, scope, expected: CatalogOperation, dispatched_at_epoch_ms: int
    ):
        return self._transition(
            scope,
            expected,
            CATALOG_EVENTS[1],
            catalog_dispatch_fact(expected, dispatched_at_epoch_ms=dispatched_at_epoch_ms),
            require_current=True,
        )

    def observe(
        self,
        *,
        scope,
        expected: CatalogOperation,
        response,
        observed_at_epoch_ms: int,
        response_admission_digest: str | None,
    ):
        fact = catalog_observed_fact(
            expected,
            response=response,
            observed_at_epoch_ms=observed_at_epoch_ms,
            response_admission_digest=response_admission_digest,
        )
        return self._transition(scope, expected, CATALOG_EVENTS[2], fact, require_current=True)

    def reject(self, *, scope, expected: CatalogOperation, diagnostic_code: str):
        return self._transition(
            scope,
            expected,
            CATALOG_EVENTS[3],
            catalog_rejected_fact(expected, diagnostic_code=diagnostic_code),
            require_current=False,
        )

    def _transition(self, scope, expected, event_type, fact, *, require_current):
        with self._mutation(scope):
            if self.get(expected.record.payload["operation_id"]) != expected:
                raise CatalogCompareAndSetLost("catalog_operation_compare_and_set_lost")
            if require_current:
                self._require_current(expected.record)
            replacement = replay_catalog_event(expected, event_type, fact)
            self._append(event_type, fact)
            return self._readback(replacement)

    def rebuild(self, *, scope, operation_id: str):
        require_correlation_id(operation_id)
        with self._mutation(scope):
            current, first, participants = self._lineage(operation_id)
            if current is None:
                raise ValueError
            brane = self._branes.get_brane(operation_id)
            if brane is None:
                with catalog_projection_write(self, self._branes, _PROJECTION_WRITERS):
                    self._branes.create_brane(
                        brane_id=operation_id,
                        brane_type=CATALOG_OPERATION_SCHEMA_ID,
                        source_event_id=first.id,
                    )
            else:
                self._require_brane(brane, first)
            self._write_relation(current.record, first, participants)
            return self._readback(current)

    def _lineage(self, identity):
        rows = self._connection.execute(
            """SELECT * FROM events WHERE event_type IN (
                   'kernel.agent_tool.catalog.reserved', 'kernel.agent_tool.catalog.dispatch_started',
                   'kernel.agent_tool.catalog.observed', 'kernel.agent_tool.catalog.rejected')
               AND json_extract(payload_json, '$.operation_id') = ? ORDER BY sequence LIMIT 4""",
            (identity,),
        ).fetchall()
        return self._replay_lineage(identity, rows)

    def _replay_lineage(self, identity, rows, *, parents=None):
        if len(rows) > 3:
            raise ValueError
        current = first = participants = None
        for row in rows:
            event = event_from_row(row)
            if event.source != CATALOG_EVENT_SOURCE:
                raise ValueError
            current = replay_catalog_event(
                current,
                event.event_type,
                parse_bounded_json(row["payload_json"], maximum_bytes=32_768),
            )
            if current.record.payload["operation_id"] != identity:
                raise ValueError
            if first is None:
                first = event
                participants = (
                    self._participants(current.record, first)
                    if parents is None
                    else self._participants(current.record, first, parents=parents)
                )
        return current, first, participants

    def _require_current(self, record):
        value, authority = record.payload, record.payload["authority_scope"]
        authorization = self._require_recipient(record)
        facts = current_catalog_authority(self, record, dialect="sqlite", implementations=_SAVED_READERS)
        if facts is NotImplemented:
            connection, connection_revision = SQLiteConnectionStore(
                self._connection
            ).get_active_with_event_revision(value["connection_id"])
            grant, grant_revision = SQLiteScopedPermissionGrantStore(
                self._connection
            ).get_current_with_event_revision(**asdict(record.grant))
        else:
            (connection, connection_revision), (grant, grant_revision) = facts
        if (
            connection_revision != value["connection_revision"]
            or connection_binding_digest(connection) != authority["connection_binding_digest"]
            or grant is None
            or grant_revision != value["grant_event_revision"]
            or grant.status is not ScopedPermissionGrantStatus.ACTIVE
            or grant.authority_scope != authority
        ):
            raise CatalogPersistenceUnavailable("catalog_operation_authority_stale")
        try:
            require_correlation_id(authority["remote_source_id"])
        except ValueError:
            return authorization
        source = SQLiteRemoteSourceStore(self._connection, transactions=self._transactions).get(
            authority["remote_source_id"]
        )
        if (
            source is None
            or source.state != "active"
            or source.connection_id != value["connection_id"]
            or source.binding.digest != authority["remote_source_binding_digest"]
        ):
            raise CatalogPersistenceUnavailable("catalog_operation_source_stale")
        return authorization

    def _require_recipient(self, record, *, observation=False):
        authority = record.payload["authority_scope"]
        if authority["bearer_response_guard_digest"] is None:
            return
        if authority["authorization_binding_digest"] is not None:
            from branespace.data_layer.sqlite.governance.authorizations.resource_use import (
                require_resource_observation,
                require_resource_reservation,
            )

            if observation:
                return require_resource_observation(self._connection, self._transactions, record)
            return require_resource_reservation(
                self._connection, self._transactions, record, kind="catalog"
            )
        store = SQLiteRecipientAcceptanceStore(self._connection, transactions=self._transactions)
        identity = static_mcp_recipient_acceptance_id(
            source_id=authority["remote_source_id"], connection_id=record.payload["connection_id"]
        )
        try:
            acceptance = store.get(identity)
            expected = {
                "source_binding_digest": authority["remote_source_binding_digest"],
                "client_binding_digest": authority["remote_client_binding_digest"],
                "connection_binding_digest": authority["connection_binding_digest"],
                "bearer_response_guard_digest": authority["bearer_response_guard_digest"],
                "connection_revision": record.payload["connection_revision"],
            }
            if (
                acceptance is None
                or acceptance.digest != authority["recipient_confidentiality_acceptance_digest"]
                or any(acceptance.payload[name] != item for name, item in expected.items())
            ):
                raise CatalogPersistenceUnavailable("catalog_recipient_unavailable")
            store.require_current(acceptance)
        except RecipientAcceptancePersistenceError:
            raise CatalogPersistenceUnavailable("catalog_recipient_unavailable") from None

    def _participants(self, record, first, *, parents=None):
        value = record.payload
        parent_events = []
        for revision in (value["connection_revision"], value["grant_event_revision"]):
            row = (
                self._connection.execute(
                    "SELECT * FROM events WHERE sequence = ?", (revision,)
                ).fetchone()
                if parents is None
                else parents.get(revision)
            )
            if row is None or revision >= first.sequence:
                raise ValueError
            parent_events.append(event_from_row(row))
        connection, grant = parent_events
        if connection.source != CONNECTION_EVENT_SOURCE:
            raise ValueError
        if connection.event_type == CONNECTION_CREATED_EVENT_TYPE:
            payload = parse_connection_created_payload(connection.payload)
        elif connection.event_type == CONNECTION_UPDATED_EVENT_TYPE:
            payload = parse_connection_updated_payload(connection.payload)
        else:
            raise ValueError
        if payload["connection_id"] != value["connection_id"] or (
            grant.source,
            grant.event_type,
        ) != (SCOPED_PERMISSION_EVENT_SOURCE, SCOPED_PERMISSION_GRANTED_EVENT_TYPE):
            raise ValueError
        expected_grant = asdict(record.grant) | {"authority_scope": value["authority_scope"]}
        if grant.payload != expected_grant:
            raise ValueError
        return (
            RelationParticipant("operation", RelationTargetType.BRANE, value["operation_id"], 1),
            RelationParticipant("connection", RelationTargetType.EVENT, connection.id, 2),
            RelationParticipant("grant", RelationTargetType.EVENT, grant.id, 3),
            RelationParticipant("reservation", RelationTargetType.EVENT, first.id, 4),
        )

    @staticmethod
    def _require_brane(brane, first):
        if brane is None or (brane.brane_type, brane.source_event_id) != (
            CATALOG_OPERATION_SCHEMA_ID,
            first.id,
        ):
            raise ValueError

    def _write_relation(self, record, first, participants):
        identity = record.payload["operation_id"]
        existing = self._relations.get_relation(identity)
        if existing is not None and existing.relation_type != CATALOG_OPERATION_RELATION:
            raise ValueError
        with catalog_projection_write(self, self._relations, _PROJECTION_WRITERS):
            if existing is not None:
                self._connection.execute("DELETE FROM relations WHERE id = ?", (identity,))
            self._relations.create_relation(
                relation_id=identity,
                relation_type=CATALOG_OPERATION_RELATION,
                participants=participants,
                source_event_id=first.id,
            )

    def _append(self, event_type, fact):
        with catalog_projection_write(self, self._events, _PROJECTION_WRITERS):
            return self._events.append(
                event_type=event_type,
                source=CATALOG_EVENT_SOURCE,
                actor_id="local.node.operator",
                payload=fact,
            )

    def _readback(self, expected):
        read = self._get_uncached if self._memo_eligible() else self.get
        if read(expected.record.payload["operation_id"]) != expected:
            raise CatalogPersistenceUnavailable("catalog_operation_readback_uncertain")
        return expected

    @contextmanager
    def _read_snapshot(self):
        owns_snapshot = not self._connection.in_transaction
        with self._boundary():
            try:
                if owns_snapshot:
                    self._connection.execute("BEGIN")
                yield
            finally:
                if owns_snapshot and self._connection.in_transaction:
                    self._connection.execute("ROLLBACK")

    @contextmanager
    def _boundary(self):
        try:
            yield
        except sqlite3.Error, ValueError, TypeError, KeyError, AttributeError:
            raise CatalogPersistenceUnavailable(
                "catalog_operation_persistence_unavailable"
            ) from None

    @contextmanager
    def _mutation(self, scope):
        self._transactions.require_active_for_connection(scope, connection=self._connection)
        with self._boundary():
            self._connection.execute("SAVEPOINT catalog_operation_mutation")
            try:
                yield
                self._connection.execute("RELEASE SAVEPOINT catalog_operation_mutation")
            except BaseException:
                try:
                    self._connection.execute("ROLLBACK TO SAVEPOINT catalog_operation_mutation")
                    self._connection.execute("RELEASE SAVEPOINT catalog_operation_mutation")
                except BaseException:
                    from branespace.data_layer.sqlite.transactions.unit_of_work import (
                        discard_after_unconfirmed_rollback,
                    )

                    discard_after_unconfirmed_rollback(self._connection, transactions=self._transactions)
                    raise CatalogPersistenceUnavailable(
                        "catalog_operation_rollback_uncertain"
                    ) from None
                raise


def _currentness_parts(expected, *, selected_definitions=None):
    """The ordinary complete observed-sequence/permanent-conflict query."""
    value = expected.record.payload
    parts = (
        (
            'selected_observation AS (\n                   SELECT sequence FROM events WHERE '
            "event_type IN (\n                       'kernel.agent_tool.catalog.reserved', "
            "'kernel.agent_tool.catalog.dispatch_started',\n                       "
            "'kernel.agent_tool.catalog.observed', "
            "'kernel.agent_tool.catalog.rejected')\n                   AND json_extract(payload_json, "
            "'$.operation_id') = :sc_operation\n                   AND event_type = "
            "'kernel.agent_tool.catalog.observed'\n                   ), later_conflict AS "
            '(\n                   SELECT later.payload_json FROM events AS later JOIN events AS '
            'reserved\n                   ON reserved.event_type IN (\n                       '
            "'kernel.agent_tool.catalog.reserved', "
            "'kernel.agent_tool.catalog.dispatch_started',\n                       "
            "'kernel.agent_tool.catalog.observed', "
            "'kernel.agent_tool.catalog.rejected')\n                   AND reserved.event_type = "
            "'kernel.agent_tool.catalog.reserved'\n                   AND "
            "json_extract(reserved.payload_json, '$.operation_id') =\n                       "
            "json_extract(later.payload_json, '$.operation_id')\n                   WHERE "
            "later.event_type = 'kernel.agent_tool.catalog.observed'\n                   AND "
            'later.sequence > (SELECT sequence FROM selected_observation)\n                   AND '
            "json_extract(later.payload_json, '$.source_binding_digest') = "
            ':sc_source\n                   AND json_extract(later.payload_json, '
            "'$.client_binding_digest') = :sc_client\n                   AND "
            "json_extract(reserved.payload_json, '$.record.connection_id') = "
            ':sc_connection\n                   AND coalesce(json_extract(later.payload_json, '
            "'$.catalog_digest'), '') != :sc_digest\n                   ORDER BY later.sequence LIMIT "
            '1\n                   )'
        ),
        (
            'SELECT selected_observation.sequence,\n                       '
            'later_conflict.payload_json AS conflict_payload_json\n                   FROM '
            'selected_observation LEFT JOIN later_conflict ON 1 = 1'
        ),
        {
            "sc_operation": value["operation_id"],
            "sc_source": value["authority_scope"]["remote_source_binding_digest"],
            "sc_client": value["authority_scope"]["remote_client_binding_digest"],
            "sc_connection": value["connection_id"],
            "sc_digest": expected.terminal_fact["catalog_digest"],
        },
    )

    if selected_definitions is not None and not catalog_selection_matches(
        expected, selected_definitions, original_catalog_digest=expected.terminal_fact["catalog_digest"],
    ):
        raise ValueError("Selected definitions do not belong to the saved observation.")
    ctes, query, parameters = parts
    ctes, parameters = selected_currentness_query(
        ctes, parameters, selected_definitions=selected_definitions, dialect="sqlite",
    )
    return ctes, query, parameters


_GRAPH_READERS = graph_reader_implementations(
    SQLiteCatalogOperationStore, SQLiteEventStore, SQLiteBraneStore, SQLiteRelationStore,
)

_PROJECTION_WRITERS = catalog_projection_writers(_GRAPH_READERS)

_SAVED_READERS = saved_binding_implementations(
    SQLiteCatalogOperationStore, SQLiteRemoteClientSelectionStore, SQLiteConnectionStore,
    SQLiteEventStore, SQLiteBraneStore, SQLiteRelationStore,
)
