"""Catalog journal reads and transitions inside each native storage scope."""

from __future__ import annotations

from collections import defaultdict

from branespace.data_layer.common.transactions.observations import read_graph_observation
from branespace.kernel.domain.governance.scoped_permissions import ScopedPermissionGrantStatus
from branespace.kernel.domain.substrate.branes import RelationTargetType
from branespace.kernel.domain.substrate.connections import connection_binding_digest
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
    CatalogCompareAndSetLost,
    CatalogPersistenceUnavailable,
)
from branespace.kernel.ports.tools.recipient_acceptance import RecipientAcceptancePersistenceError


def has_catalog_projection(store, current, first, participants, brane, relation, kind):
    if current is None:
        if brane is not None or relation is not None:
            raise ValueError
        return False
    store._require_brane(brane, first)
    if relation is None or (
        relation.relation_type,
        relation.participants,
        relation.source_event_id,
        relation.weight,
        relation.schema_version,
    ) != (kind, participants, first.id, 1.0, 1):
        raise ValueError
    return True


def validated_server_snapshot(self, current, first, participants, brane, relation, *, related):
    if not has_catalog_projection(
        self, current, first, participants, brane, relation, CATALOG_OPERATION_RELATION
    ):
        return None
    related = tuple(item for item in related if item.relation_type == CATALOG_OPERATION_RELATION)
    if related != (relation,):
        raise ValueError
    return current


def readiness_mismatch(original, value, readiness, selected_definitions):
    return (
        readiness.record.payload["authority_scope"] != value["authority_scope"]
        or readiness.record.payload["connection_id"] != value["connection_id"]
        or readiness.record.payload["connection_revision"] != value["connection_revision"]
        or readiness.record.grant != original.record.grant
        or not catalog_selection_matches(
            readiness,
            selected_definitions,
            original_catalog_digest=original.terminal_fact["catalog_digest"],
        )
    )


def observation_conflict(store, currentness, parse):
    if currentness is None:
        raise ValueError
    if currentness["conflict_payload_json"] is None:
        return False
    fact = parse(currentness["conflict_payload_json"], maximum_bytes=32_768)
    # Validate the conflicting canonical lineage and projections before
    # interpreting it. Corruption also blocks admission.
    current = store.get(fact["operation_id"])
    if current is None or current.state != "observed":
        raise ValueError
    return True


def observation_at(self, revision: int) -> CatalogOperation:
    """Resolve one exact canonical observation; never reconstruct its contents."""
    with self._read_snapshot():
        current = self.historical_observation_at(revision)
        current_revision, _ = self._require_loaded_observation_current(current)
        if current_revision != revision:
            raise ValueError
        return current


def latest_for_source(self, *, source_id: str, connection_id: str):
    return self.latest_for_sources(((source_id, connection_id),))[0]


def saved_observation_with_readiness(
    self, revision: int, *, readiness_revision=None, selected_definitions=None
):
    original, revision, readiness, _ = self.saved_observation_with_readiness_and_authorization(
        revision,
        readiness_revision=readiness_revision,
        selected_definitions=selected_definitions,
    )
    return (original, revision, readiness)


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
        return (expected, snapshot, metadata)


def require_dispatch(self, expected):
    if type(expected) is not CatalogOperation or expected.state != "dispatch_started":
        raise ValueError
    if self.get(expected.record.payload["operation_id"]) != expected:
        raise ValueError


def mark_dispatch_started(self, *, scope, expected: CatalogOperation, dispatched_at_epoch_ms: int):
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


def transition(self, scope, expected, event_type, fact, *, require_current):
    with self._mutation(scope):
        if self.get(expected.record.payload["operation_id"]) != expected:
            raise CatalogCompareAndSetLost("catalog_operation_compare_and_set_lost")
        if require_current:
            self._require_current(expected.record)
        replacement = replay_catalog_event(expected, event_type, fact)
        self._append(event_type, fact)
        return self._readback(replacement)


def reserve(self, *, scope, record: CatalogOperationRecord) -> CatalogOperation:
    with self._mutation(scope):
        fact = catalog_reservation_fact(record)
        identity = record.payload["operation_id"]
        if self.get(identity) is not None:
            raise CatalogCompareAndSetLost("catalog_operation_identity_reused")
        self._require_current(record)
        published = self._publish_reservation(scope, record, fact)
        if published is not NotImplemented:
            return published
        event = self._append(CATALOG_EVENTS[0], fact)
        self._create_brane(identity, event)
        self._write_relation(record, event, self._participants(record, event))
        return self._readback(replay_catalog_event(None, event.event_type, fact))


def rebuild(self, *, scope, operation_id: str):
    require_correlation_id(operation_id)
    with self._mutation(scope):
        current, first, participants = self._lineage(operation_id)
        if current is None:
            raise ValueError
        brane = self._branes.get_brane(operation_id)
        if brane is None:
            self._create_brane(operation_id, first)
        else:
            self._require_brane(brane, first)
        self._write_relation(current.record, first, participants)
        return self._readback(current)


def create_catalog_brane(store, identity, event):
    store._branes.create_brane(
        brane_id=identity,
        brane_type=CATALOG_OPERATION_SCHEMA_ID,
        source_event_id=event.id,
    )


def create_catalog_relation(store, identity, first, participants):
    store._relations.create_relation(
        relation_id=identity,
        relation_type=CATALOG_OPERATION_RELATION,
        participants=participants,
        source_event_id=first.id,
    )


def append_catalog_event(store, event_type, fact):
    return store._events.append(
        event_type=event_type,
        source=CATALOG_EVENT_SOURCE,
        actor_id="local.node.operator",
        payload=fact,
    )


def require_brane(brane, first):
    if brane is None or (brane.brane_type, brane.source_event_id) != (
        CATALOG_OPERATION_SCHEMA_ID,
        first.id,
    ):
        raise ValueError


def server_readback(self, expected):
    if self.get(expected.record.payload["operation_id"]) != expected:
        raise CatalogPersistenceUnavailable("catalog_operation_readback_uncertain")
    return expected


def read_server_batch(self, operation_ids, implementations, *, retain_writer=True):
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
            implementations=implementations,
            retain_writer=retain_writer,
        )


def replay_lineage(self, identity, rows, parents, decode_event):
    if len(rows) > 3:
        raise ValueError
    current = first = participants = None
    for row in rows:
        event = decode_event(row)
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
    return (current, first, participants)


def catalog_lineages(rows, decode_event):
    lineages, parent_sequences = defaultdict(list), set()
    for row in rows:
        fact = parse_bounded_json(row["payload_json"], maximum_bytes=32_768)
        lineages[fact["operation_id"]].append(row)
    for lineage in lineages.values():
        if len(lineage) > 3:
            raise ValueError
        # Validate the record before deriving its exact parent coordinates.
        first = decode_event(lineage[0])
        value = replay_catalog_event(None, first.event_type, first.payload).record.payload
        parent_sequences.update((value["connection_revision"], value["grant_event_revision"]))
    return lineages, parent_sequences


def catalog_relations(relation_rows, participant_rows, decode_relation):
    participants, related = defaultdict(list), defaultdict(list)
    for row in participant_rows:
        participants[row["relation_id"]].append(
            {key: value for key, value in row.items() if key != "relation_id"}
        )
    relations = {}
    for row in relation_rows:
        relation = decode_relation(row, participants[row["id"]])
        relations[relation.id] = relation
        for target in {
            part.target_id
            for part in relation.participants
            if part.target_type is RelationTargetType.BRANE
        }:
            related[target].append(relation)
    return relations, related


def validate_server_batch(
    store, identities, requested, *, lineages, parents, branes, relations, related
):
    result = {}
    for identity in requested:
        current, first, expected = store._replay_lineage(
            identity, lineages[identity], parents=parents
        )
        result[identity] = store._validated_snapshot(
            current,
            first,
            expected,
            branes.get(identity),
            relations.get(identity),
            related=related[identity],
        )
    return tuple(result[identity] for identity in identities)


def acquire_client_selection(self, source_id, connection_id, *, include_saved=True):
    return self._acquire_client_selection(source_id, connection_id, include_saved=include_saved)


def acquire_client_selection_for_grant(self, source_id, connection_id, grant):
    return self._acquire_client_selection(source_id, connection_id, grant=grant)


def acquire_saved_binding_inputs(self, source_id, connection_id):
    return self._acquire_client_selection(source_id, connection_id, include_binding=True)


def select_oauth_source_plugins(self, plugin_ids):
    from branespace.data_layer.common.authorization_journal.source.provenance import (
        catalog_activation_selectors,
    )

    return catalog_activation_selectors(self, plugin_ids)


def historical_observation_at(self, revision: int) -> CatalogOperation:
    """Inspect saved lineage only; this establishes no currentness or custody."""
    with self._read_snapshot():
        if type(revision) is not int or not 0 < revision < 2**63:
            raise ValueError
        result = self._read_catalog_history(revision)
        if result is not NotImplemented:
            return result
        event = self._observation_event(revision)
        if (event.source, event.event_type) != (CATALOG_EVENT_SOURCE, CATALOG_EVENTS[2]):
            raise ValueError
        current = self.get(event.payload["operation_id"])
        if current is None or current.state != "observed" or current.terminal_fact != event.payload:
            raise ValueError
        return current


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
            pair = self._read_catalog_history(revision, readiness_revision=readiness_revision)
        original = self.historical_observation_at(revision) if pair is NotImplemented else pair[0]
        original_revision, authorization = self._require_loaded_observation_current(
            original, selected_definitions=selected_definitions, _lineage_only=_lineage_only
        )
        if original_revision != revision:
            raise ValueError
        value = original.record.payload
        if readiness_revision is None:
            readiness_revision = self._latest_readiness_revision(revision, value)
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
        if readiness_mismatch(original, value, readiness, selected_definitions):
            raise CatalogPersistenceUnavailable("catalog_observation_changed")
        return original, readiness_revision, readiness, authorization


def require_catalog_authority(
    value, authority, connection, connection_revision, grant, grant_revision
):
    if (
        connection_revision != value["connection_revision"]
        or connection_binding_digest(connection) != authority["connection_binding_digest"]
        or grant is None
        or grant_revision != value["grant_event_revision"]
        or grant.status is not ScopedPermissionGrantStatus.ACTIVE
        or grant.authority_scope != authority
    ):
        raise CatalogPersistenceUnavailable("catalog_operation_authority_stale")


def require_catalog_source(value, authority, source):
    if (
        source is None
        or source.state != "active"
        or source.connection_id != value["connection_id"]
        or source.binding.digest != authority["remote_source_binding_digest"]
    ):
        raise CatalogPersistenceUnavailable("catalog_operation_source_stale")


def require_static_recipient(store, record, authority):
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
            or any((acceptance.payload[name] != item for name, item in expected.items()))
        ):
            raise CatalogPersistenceUnavailable("catalog_recipient_unavailable")
        store.require_current(acceptance)
    except RecipientAcceptancePersistenceError:
        raise CatalogPersistenceUnavailable("catalog_recipient_unavailable") from None
