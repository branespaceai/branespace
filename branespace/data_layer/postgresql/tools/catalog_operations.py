"""Catalog facts and normalized causal graph in the selected PostgreSQL session."""

from __future__ import annotations

from collections import defaultdict
from contextlib import contextmanager, nullcontext
from dataclasses import asdict

from psycopg import Error
from psycopg.pq import TransactionStatus

from branespace.data_layer.agent_custody.graph_sets.catalog_bindings import (
    binding_guard_ready,
    current_catalog_authority,
    saved_binding_guard,
)
from branespace.data_layer.agent_custody.graph_sets.catalog_reservations import (
    publish_reservation,
    reservation_participants,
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
from branespace.data_layer.postgresql.governance.connections.store import PostgreSQLConnectionStore
from branespace.data_layer.postgresql.governance.permissions.scoped import (
    PostgreSQLScopedPermissionGrantStore,
)
from branespace.data_layer.postgresql.substrate.events import PostgreSQLEventStore, _event
from branespace.data_layer.postgresql.substrate.graph import (
    PostgreSQLBraneStore,
    PostgreSQLRelationStore,
    _brane,
    _relation,
)
from branespace.data_layer.postgresql.tools.recipient_acceptance import (
    PostgreSQLRecipientAcceptanceStore,
)
from branespace.data_layer.postgresql.tools.remote_client_selections import (
    PostgreSQLRemoteClientSelectionStore,
)
from branespace.data_layer.postgresql.tools.remote_sources import PostgreSQLRemoteSourceStore
from branespace.data_layer.postgresql.transactions.unit_of_work import (
    PostgreSQLUnitOfWork,
    postgresql_read_snapshot,
)
from branespace.data_layer.transactions.observations import (
    graph_reader_implementations,
    read_graph_observation,
)
from branespace.kernel.domain.governance.scoped_permissions import (
    ScopedPermissionGrantStatus,
)
from branespace.kernel.domain.substrate.branes import RelationTargetType
from branespace.kernel.domain.substrate.connections import (
    connection_binding_digest,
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
from branespace.kernel.ports.substrate.transactions import TransactionRollbackOutcomeUnknownError
from branespace.kernel.ports.tools.catalog_operations import (
    CatalogCompareAndSetLost,
    CatalogObservationChanged,
    CatalogPersistenceUnavailable,
)
from branespace.kernel.ports.tools.recipient_acceptance import RecipientAcceptancePersistenceError

_LATEST_RESERVATION = """SELECT payload_json FROM events WHERE source = %s AND event_type = %s
                   AND (payload_json::jsonb #>> '{record,authority_scope,remote_source_id}') COLLATE "C" = %s
                   AND (payload_json::jsonb #>> '{record,connection_id}') COLLATE "C" = %s
                   ORDER BY sequence DESC LIMIT 1"""


class PostgreSQLCatalogOperationStore:
    def __init__(self, connection, *, transactions):
        if (
            type(transactions) is not PostgreSQLUnitOfWork
            or transactions._connection is not connection
        ):
            raise TypeError("catalog_operation_transaction_invalid")
        self._connection, self._transactions = connection, transactions
        self._events = PostgreSQLEventStore(connection, transactions)
        self._branes = PostgreSQLBraneStore(connection, transactions)
        self._relations = PostgreSQLRelationStore(connection, transactions)

    def get(self, operation_id: str) -> CatalogOperation | None:
        return self.get_many((operation_id,))[0]

    def get_many(self, operation_ids: tuple[str, ...]) -> tuple[CatalogOperation | None, ...]:
        """One snapshot, one set acquisition; preserve caller order and repeated identities.

        This validates historical facts and projections, without current authority,
        credential custody, caches or an engine-specific adjacency projection.
        """
        if type(operation_ids) is not tuple or len(operation_ids) > 64:
            raise ValueError("catalog batch requires at most 64 operation identities")
        for identity in operation_ids:
            require_correlation_id(identity)
        if not operation_ids:
            return ()
        with self._read_snapshot():
            return read_graph_observation(
                self,
                operation_ids,
                lambda: self._get_batch_snapshot(operation_ids),
                participant="catalog_operations",
                implementations=_GRAPH_READERS,
            )

    def _get_batch_snapshot(self, identities):
        result = read_catalog_batch(self, identities, dialect="postgresql")
        if result is not NotImplemented:
            return result
        return self._get_large_batch_snapshot(identities)

    def _get_large_batch_snapshot(self, identities):
        requested = list(dict.fromkeys(identities))
        rows = self._connection.execute(
            """SELECT * FROM events WHERE event_type = ANY(%s)
               AND (payload_json::jsonb ->> 'operation_id') COLLATE "C" = ANY(%s)
               ORDER BY sequence LIMIT %s""",
            (list(CATALOG_EVENTS), requested, len(requested) * 3 + 1),
        ).fetchall()
        lineages, parent_sequences = defaultdict(list), set()
        for row in rows:
            fact = parse_bounded_json(row["payload_json"], maximum_bytes=32_768)
            lineages[fact["operation_id"]].append(row)
        for lineage in lineages.values():
            if len(lineage) > 3:
                raise ValueError
            # Validate the record before deriving its exact parent coordinates.
            first = _event(lineage[0])
            value = replay_catalog_event(None, first.event_type, first.payload).record.payload
            parent_sequences.update((value["connection_revision"], value["grant_event_revision"]))
        parents = {
            row["sequence"]: row
            for row in self._connection.execute(
                "SELECT * FROM events WHERE sequence = ANY(%s)", (list(parent_sequences),)
            ).fetchall()
        }
        branes = {
            row["id"]: _brane(row)
            for row in self._connection.execute(
                "SELECT id, brane_type, source_event_id, created_at FROM branes WHERE id = ANY(%s)",
                (requested,),
            ).fetchall()
        }
        relation_rows = self._connection.execute(
            """SELECT * FROM relations WHERE id = ANY(%s) OR id IN (
                   SELECT relation_id FROM relation_participants
                   WHERE target_type = 'brane' AND target_id = ANY(%s))
               ORDER BY created_at, id""",
            (requested, requested),
        ).fetchall()
        participant_rows = self._connection.execute(
            """SELECT relation_id, position, role, target_type, target_id
               FROM relation_participants WHERE relation_id = ANY(%s)
               ORDER BY relation_id, position""",
            ([row["id"] for row in relation_rows],),
        ).fetchall()
        participants, related = defaultdict(list), defaultdict(list)
        for row in participant_rows:
            participants[row["relation_id"]].append(
                {key: value for key, value in row.items() if key != "relation_id"}
            )
        relations = {}
        for row in relation_rows:
            relation = _relation(row, participants[row["id"]])
            relations[relation.id] = relation
            for target in {
                part.target_id
                for part in relation.participants
                if part.target_type is RelationTargetType.BRANE
            }:
                related[target].append(relation)
        result = {}
        for identity in requested:
            current, first, expected = self._replay_lineage(
                identity, lineages[identity], parents=parents
            )
            result[identity] = self._validated_snapshot(
                current,
                first,
                expected,
                branes.get(identity),
                relations.get(identity),
                related=related[identity],
            )
        return tuple(result[identity] for identity in identities)

    def _validated_snapshot(self, current, first, participants, brane, relation, *, related):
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
            item for item in related if item.relation_type == CATALOG_OPERATION_RELATION
        )
        if related != (relation,):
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
        self,
        revision,
        *,
        source_id,
        readiness_revision,
        scope=None,
        selected_definitions=None,
    ):
        """Complete public metadata in the existing exact read or writer phase."""
        return read_public_saved_binding_facts(
            self,
            revision,
            source_id=source_id,
            readiness_revision=readiness_revision,
            scope=scope,
            selected_definitions=selected_definitions,
            dialect="postgresql",
            implementations=_SAVED_READERS,
        )

    def historical_observation_at(self, revision: int) -> CatalogOperation:
        """Inspect saved lineage only; this establishes no currentness or custody."""
        with self._read_snapshot():
            if type(revision) is not int or not 0 < revision < 2**63:
                raise ValueError
            result = read_historical_catalog(
                self,
                revision,
                dialect="postgresql",
                implementations=_GRAPH_READERS,
                event_decoder=_event,
            )
            if result is not NotImplemented:
                return result
            row = self._connection.execute(
                "SELECT * FROM events WHERE sequence = %s", (revision,)
            ).fetchone()
            if row is None:
                raise ValueError
            event = _event(row)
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
        return latest_catalogs(
            self, selectors, dialect="postgresql", head_query=_LATEST_RESERVATION
        )

    def saved_observation_with_readiness(
        self, revision: int, *, readiness_revision=None, selected_definitions=None
    ):
        original, revision, readiness, _ = self.saved_observation_with_readiness_and_authorization(
            revision,
            readiness_revision=readiness_revision,
            selected_definitions=selected_definitions,
        )
        return original, revision, readiness

    def saved_observation_lineage(
        self, revision, *, readiness_revision=None, selected_definitions=None
    ):
        return self.saved_observation_with_readiness_and_authorization(
            revision,
            readiness_revision=readiness_revision,
            selected_definitions=selected_definitions,
            _lineage_only=True,
        )[:3]

    def require_saved_observation_authorization(self, original):
        with self._read_snapshot():
            if type(original) is not CatalogOperation or original.state != "observed":
                raise ValueError("Saved catalog lineage is unavailable.")
            return self._require_recipient(original.record, observation=True)

    def can_read_saved_binding_guard(self):
        return binding_guard_ready(self, dialect="postgresql", implementations=_SAVED_READERS)

    def acquire_client_selection(self, source_id, connection_id, *, include_saved=True):
        from branespace.data_layer.agent_custody.graph_sets.catalog_bindings import (
            acquire_client_selection,
        )

        return acquire_client_selection(
            self,
            source_id,
            connection_id,
            dialect="postgresql",
            implementations=_SAVED_READERS,
            include_saved=include_saved,
        )

    def acquire_client_selection_for_grant(self, source_id, connection_id, grant):
        from branespace.data_layer.agent_custody.graph_sets.catalog_bindings import (
            acquire_client_selection,
        )

        return acquire_client_selection(
            self,
            source_id,
            connection_id,
            dialect="postgresql",
            implementations=_SAVED_READERS,
            grant=grant,
        )

    def acquire_saved_binding_inputs(self, source_id, connection_id):
        from branespace.data_layer.agent_custody.graph_sets.catalog_bindings import (
            acquire_client_selection,
        )

        return acquire_client_selection(
            self,
            source_id,
            connection_id,
            dialect="postgresql",
            implementations=_SAVED_READERS,
            include_binding=True,
        )

    def select_oauth_source_plugins(self, plugin_ids):
        from branespace.data_layer.authorization_journal.source.provenance import (
            catalog_activation_selectors,
        )

        return catalog_activation_selectors(self, plugin_ids)

    def saved_binding_guard(self, original):
        return saved_binding_guard(
            self, original, dialect="postgresql", implementations=_SAVED_READERS
        )

    def saved_observation_with_readiness_and_authorization(
        self,
        revision: int,
        *,
        readiness_revision=None,
        selected_definitions=None,
        _lineage_only=False,
    ):
        """Retain selected lineage and join one equivalent admitted readiness fact.

        A caller without a pinned readiness revision may use the latest observation.
        Rechecking the original first preserves permanent mismatch quarantine even
        when a later catalog changes back. Neither path recovers catalog contents.
        """
        with self._read_snapshot():
            pair = NotImplemented
            if (
                _lineage_only
                and type(readiness_revision) is int
                and type(revision) is int
                and revision < readiness_revision
            ):
                pair = read_historical_catalog(
                    self,
                    revision,
                    dialect="postgresql",
                    implementations=_GRAPH_READERS,
                    event_decoder=_event,
                    readiness_revision=readiness_revision,
                )
            original = (
                self.historical_observation_at(revision) if pair is NotImplemented else pair[0]
            )
            original_revision, authorization = self._require_loaded_observation_current(
                original, selected_definitions=selected_definitions, _lineage_only=_lineage_only
            )
            if original_revision != revision:
                raise ValueError
            value = original.record.payload
            if readiness_revision is None:
                row = self._connection.execute(
                    """SELECT later.sequence FROM events AS later JOIN events AS reserved
                       ON reserved.event_type = 'kernel.agent_tool.catalog.reserved'
                       AND (reserved.payload_json::jsonb ->> 'operation_id') COLLATE "C" =
                           (later.payload_json::jsonb ->> 'operation_id') COLLATE "C"
                       WHERE later.event_type = 'kernel.agent_tool.catalog.observed'
                       AND later.sequence >= %s
                       AND (later.payload_json::jsonb ->> 'source_binding_digest') COLLATE "C" = %s
                       AND (later.payload_json::jsonb ->> 'client_binding_digest') COLLATE "C" = %s
                       AND (reserved.payload_json::jsonb #>> '{record,connection_id}') COLLATE "C" = %s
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
                pair[1]
                if pair is not NotImplemented
                else original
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
                    readiness,
                    selected_definitions,
                    original_catalog_digest=original.terminal_fact["catalog_digest"],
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
        self,
        expected: CatalogOperation,
        *,
        selected_definitions=None,
        _lineage_only=False,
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
            authorization = (
                None
                if _lineage_only
                else self._require_recipient(expected.record, observation=True)
            )
            ctes, query, parameters = _currentness_parts(
                expected, selected_definitions=selected_definitions
            )
            currentness = self._connection.execute(
                "WITH " + ctes + " " + query,
                parameters,
            ).fetchone()
            if currentness is None:
                raise ValueError
            if currentness["conflict_payload_json"] is not None:
                fact = parse_bounded_json(
                    currentness["conflict_payload_json"], maximum_bytes=32_768
                )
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
            published = publish_reservation(
                self, scope, record, fact, dialect="postgresql", implementations=_SAVED_READERS
            )
            if published is not NotImplemented:
                return published
            event = self._append(CATALOG_EVENTS[0], fact)
            with catalog_projection_write(self, self._branes, _PROJECTION_WRITERS):
                self._branes.create_brane(
                    brane_id=identity,
                    brane_type=CATALOG_OPERATION_SCHEMA_ID,
                    source_event_id=event.id,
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
               AND (payload_json::jsonb ->> 'operation_id') COLLATE "C" = %s ORDER BY sequence LIMIT 4""",
            (identity,),
        ).fetchall()
        return self._replay_lineage(identity, rows)

    def _replay_lineage(self, identity, rows, *, parents=None):
        if len(rows) > 3:
            raise ValueError
        current = first = participants = None
        for row in rows:
            event = _event(row)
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
        facts = current_catalog_authority(
            self, record, dialect="postgresql", implementations=_SAVED_READERS
        )
        if facts is NotImplemented:
            connection, connection_revision = PostgreSQLConnectionStore(
                self._connection, self._transactions
            ).get_active_with_event_revision(value["connection_id"])
            grant, grant_revision = PostgreSQLScopedPermissionGrantStore(
                self._connection, self._transactions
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
        source = PostgreSQLRemoteSourceStore(self._connection, transactions=self._transactions).get(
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
            from .authorization_resources import require_catalog_resource

            return require_catalog_resource(
                self._connection, self._transactions, record, observation=observation
            )
        store = PostgreSQLRecipientAcceptanceStore(
            self._connection, transactions=self._transactions
        )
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
                    "SELECT * FROM events WHERE sequence = %s", (revision,)
                ).fetchone()
                if parents is None
                else parents.get(revision)
            )
            if row is None or revision >= first.sequence:
                raise ValueError
            parent_events.append(_event(row))
        return reservation_participants(record, first.id, *parent_events)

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
                self._connection.execute("DELETE FROM relations WHERE id = %s", (identity,))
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
        if self.get(expected.record.payload["operation_id"]) != expected:
            raise CatalogPersistenceUnavailable("catalog_operation_readback_uncertain")
        return expected

    @contextmanager
    def _boundary(self):
        try:
            yield
        except Error, ValueError, TypeError, KeyError, AttributeError, OverflowError:
            raise CatalogPersistenceUnavailable(
                "catalog_operation_persistence_unavailable"
            ) from None

    @contextmanager
    def _read_snapshot(self):
        with (
            self._boundary(),
            (
                postgresql_read_snapshot(self._connection)
                if self._connection.info.transaction_status == TransactionStatus.IDLE
                else nullcontext()
            ),
        ):
            yield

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
                    from branespace.data_layer.postgresql.transactions.unit_of_work import (
                        discard_after_unconfirmed_rollback,
                    )

                    discard_after_unconfirmed_rollback(
                        self._connection, transactions=self._transactions
                    )
                    raise TransactionRollbackOutcomeUnknownError(
                        "catalog_operation_rollback_unknown"
                    ) from None
                raise


def _currentness_parts(expected, *, selected_definitions=None):
    """The ordinary complete observed-sequence/permanent-conflict query."""
    value = expected.record.payload
    parts = (
        (
            "selected_observation AS (\n                   SELECT sequence FROM events WHERE "
            "event_type IN (\n                       'kernel.agent_tool.catalog.reserved', "
            "'kernel.agent_tool.catalog.dispatch_started',\n                       "
            "'kernel.agent_tool.catalog.observed', "
            "'kernel.agent_tool.catalog.rejected')\n                   AND (payload_json::jsonb ->> "
            "'operation_id') COLLATE \"C\" = %(sc_operation)s\n                   AND event_type = "
            "'kernel.agent_tool.catalog.observed'\n                   ), later_conflict AS "
            "(\n                   SELECT later.payload_json FROM events AS later JOIN events AS "
            "reserved\n                   ON reserved.event_type = "
            "'kernel.agent_tool.catalog.reserved'\n                   AND "
            "(reserved.payload_json::jsonb ->> 'operation_id') COLLATE \"C\" =\n                       "
            "(later.payload_json::jsonb ->> 'operation_id') COLLATE \"C\"\n                   WHERE "
            "later.event_type = 'kernel.agent_tool.catalog.observed'\n                   AND "
            "later.sequence > (SELECT sequence FROM selected_observation)\n                   AND "
            "(later.payload_json::jsonb ->> 'source_binding_digest') COLLATE \"C\" = "
            "%(sc_source)s\n                   AND (later.payload_json::jsonb ->> "
            "'client_binding_digest') COLLATE \"C\" = %(sc_client)s\n                   AND "
            "(reserved.payload_json::jsonb #>> '{record,connection_id}') COLLATE \"C\" = "
            "%(sc_connection)s\n                   AND coalesce((later.payload_json::jsonb ->> "
            "'catalog_digest') COLLATE \"C\", '') != %(sc_digest)s\n                   ORDER BY "
            "later.sequence LIMIT 1\n                   )"
        ),
        (
            "SELECT selected_observation.sequence,\n                       "
            "later_conflict.payload_json AS conflict_payload_json\n                   FROM "
            "selected_observation LEFT JOIN later_conflict ON 1 = 1"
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
        expected,
        selected_definitions,
        original_catalog_digest=expected.terminal_fact["catalog_digest"],
    ):
        raise ValueError("Selected definitions do not belong to the saved observation.")
    ctes, query, parameters = parts
    ctes, parameters = selected_currentness_query(
        ctes,
        parameters,
        selected_definitions=selected_definitions,
        dialect="postgresql",
    )
    return ctes, query, parameters


_GRAPH_READERS = graph_reader_implementations(
    PostgreSQLCatalogOperationStore,
    PostgreSQLEventStore,
    PostgreSQLBraneStore,
    PostgreSQLRelationStore,
)

_PROJECTION_WRITERS = catalog_projection_writers(_GRAPH_READERS)

_SAVED_READERS = saved_binding_implementations(
    PostgreSQLCatalogOperationStore,
    PostgreSQLRemoteClientSelectionStore,
    PostgreSQLConnectionStore,
    PostgreSQLEventStore,
    PostgreSQLBraneStore,
    PostgreSQLRelationStore,
)
