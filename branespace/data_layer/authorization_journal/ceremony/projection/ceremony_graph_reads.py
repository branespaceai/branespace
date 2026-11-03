"""Snapshot-local graph batching shared by native authorization journals.

The caller owns the snapshot, native statements/bindings and row decoding.
Selectors and rows are physically chunked; customized graphs retain ordinary reads.
"""

from collections import defaultdict
from uuid import UUID, uuid5

from branespace.kernel.domain.substrate.branes import Brane


def ordinary_graph(graph, graph_type, brane_type, relation_type):
    return (
        type(graph) is graph_type
        and set(vars(graph)) == {"_db", "_transactions", "_branes", "_relations"}
        and type(graph._branes) is brane_type
        and type(graph._relations) is relation_type
        and all(
            set(vars(store)) == {"_connection", "_transactions"}
            and store._connection is graph._db
            and store._transactions is graph._transactions
            for store in (graph._branes, graph._relations)
        )
    )


class ReplayGraph:
    """Share an already checked authorization anchor within one pure replay."""

    def __init__(self, database, transactions):
        super().__init__(database, transactions)
        self._authorization_proof = None

    def _authorization(self, value, authorization_event, repair):
        proof = (value["authorization_id"], value["connection_id"], authorization_event, repair)
        if self._authorization_proof == proof:
            return
        super()._authorization(value, authorization_event, repair)
        self._authorization_proof = proof


_MAX_GRAPH_KEYS = 4096
_MAX_GRAPH_ROWS = 32768
_BIND_BATCH = 900


def prefetch_graph(graph, *, branes, relations, repair, replay_type, read, decode, bind):
    """Reuse only this replay's graph reads under its existing snapshot or writer.

    Customized graphs retain ordinary reads. This changes neither
    canonical replay nor live source, permission and effect-admission checks.
    """
    if type(graph) is not replay_type:
        return
    branes = tuple(sorted(set(branes)))
    anchors = tuple(sorted({identity for identity, _ in relations}))
    expected = tuple(sorted(str(uuid5(UUID(identity), schema)) for identity, schema in relations))
    batch = _GraphReadBatch(graph, branes, anchors, expected, read, decode, bind)
    if batch.load():
        graph._batch = batch
        graph._branes = graph._relations = batch


def _predicate(column, keys, parameters, prefix, bind):
    if not keys:
        return "1=0"
    names = tuple(f"{prefix}_{index}" for index in range(len(keys)))
    parameters.update(zip(names, keys, strict=True))
    return column + " IN (" + ",".join(bind(name) for name in names) + ")"


def registration_graph_keys(store, records, identity_field):
    """The complete expected and touching graph for one registration/choice lineage."""
    branes, anchors, relations = set(), set(), set()
    for record, _ in records.values():
        identity = record.payload[identity_field]
        branes.add(identity)
        anchors.add(identity)
        relation_id, participants = store._relation(record)
        if relation_id is not None:
            relations.add(relation_id)
            branes.update(p.target_id for p in participants if p.target_type.value == "brane")
    return tuple(sorted(branes)), tuple(sorted(anchors)), tuple(sorted(relations))


def ordinary_registration_graph(store, brane_type, relation_type):
    return all(
        type(participant) is expected
        and vars(participant)
        == {"_connection": store._connection, "_transactions": store._transactions}
        for participant, expected in (
            (store._branes, brane_type),
            (store._relations, relation_type),
        )
    )


def read_registration_graph(store, records, identity_field, *, read, decode, bind):
    """One replay-local batch; no currentness or permission result survives this call."""
    keys = registration_graph_keys(store, records, identity_field)
    if sum(map(len, keys)) > _MAX_GRAPH_KEYS:
        return None
    batch = _GraphReadBatch(store, *keys, read, decode, bind)
    return batch if batch.load() else None


class _GraphReadBatch:
    def __init__(self, graph, branes, anchors, expected, read, decode, bind, *, adjacency=False):
        self._read_rows, self._decode, self._bind = read, decode, bind
        self._graph, self._active, self._with_adjacency = graph, True, adjacency
        self._ordinary_branes, self._ordinary_relations = graph._branes, graph._relations
        self.known_branes, self.anchors = frozenset(branes), frozenset(anchors)
        self.expected_relations = frozenset(expected)
        self._keys = branes, anchors, expected
        self._relations = {}

    def _pages(self, statement, parameters, order):
        """Consume every row using bounded physical pages under the owner's snapshot."""
        after = None
        while True:
            values = dict(parameters)
            predicate = ""
            if after is not None:
                terms = []
                for index, name in enumerate(order):
                    values[f"page_{index}"] = after[index]
                    prefix = [
                        f"{previous}={self._bind(f'page_{offset}')}"
                        for offset, previous in enumerate(order[:index])
                    ]
                    terms.append("(" + " AND ".join([
                        *prefix, f"{name}>{self._bind(f'page_{index}')}"
                    ]) + ")")
                predicate = " WHERE " + " OR ".join(terms)
            rows = self._read_rows(
                "SELECT * FROM (" + statement + ") graph_page" + predicate
                + " ORDER BY " + ",".join(order), values, _MAX_GRAPH_ROWS,
            )
            yield from rows
            if len(rows) < _MAX_GRAPH_ROWS:
                return
            following = tuple(rows[-1][name] for name in order)
            if following == after:
                raise ValueError("Graph page did not advance.")
            after = following

    def load(self):
        branes, anchors, expected = self._keys
        self.branes, self.relation_rows = {}, {}
        for offset in range(0, len(branes), _BIND_BATCH):
            parameters = {}
            predicate = _predicate(
                "id", branes[offset : offset + _BIND_BATCH], parameters, "b", self._bind
            )
            records = self._pages(
                "SELECT id,brane_type,source_event_id,created_at FROM branes WHERE " + predicate,
                parameters, ("id",),
            )
            self.branes.update((row["id"], row) for row in records)
        for offset in range(0, max(len(anchors), len(expected)), _BIND_BATCH):
            parameters = {}
            selected = _predicate(
                "id", expected[offset : offset + _BIND_BATCH], parameters, "r", self._bind
            )
            touching = _predicate(
                "p.target_id", anchors[offset : offset + _BIND_BATCH], parameters, "a", self._bind
            )
            records = self._pages(
                "SELECT r.* FROM (SELECT id FROM relations WHERE "
                + selected
                + " UNION SELECT p.relation_id FROM relation_participants p "
                + "WHERE p.target_type='brane' AND "
                + touching
                + ") matched JOIN relations r ON r.id=matched.id",
                parameters, ("created_at", "id"),
            )
            self.relation_rows.update((row["id"], row) for row in records)
        self.participants, self.touching, self.adjacency = (
            defaultdict(list) for _ in range(3)
        )
        ids = tuple(sorted(self.relation_rows))
        for offset in range(0, len(ids), _BIND_BATCH):
            parameters = {}
            predicate = _predicate(
                "relation_id", ids[offset : offset + _BIND_BATCH], parameters, "p", self._bind
            )
            records = self._pages(
                "SELECT relation_id,position,role,target_type,target_id FROM relation_participants WHERE "
                + predicate, parameters, ("relation_id", "position"),
            )
            for row in records:
                self.participants[row["relation_id"]].append(
                    {key: value for key, value in row.items() if key != "relation_id"}
                )
        for row in sorted(
            self.relation_rows.values(), key=lambda value: (value["created_at"], value["id"])
        ):
            targets = {
                participant["target_id"]
                for participant in self.participants[row["id"]]
                if participant["target_type"] == "brane"
                and participant["target_id"] in self.anchors
            }
            for identity in targets:
                self.touching[identity].append(row["id"])
        if self._with_adjacency:
            for offset in range(0, len(expected), _BIND_BATCH):
                parameters = {}
                predicate = _predicate(
                    "relation_id", expected[offset : offset + _BIND_BATCH],
                    parameters, "a", self._bind,
                )
                # SQLite's physical row identity also pages malformed duplicate
                # rows without assuming the expected two-row projection shape.
                records = self._pages(
                    "SELECT rowid AS adjacency_rowid,* FROM relation_adjacency WHERE "
                    + predicate, parameters, ("adjacency_rowid",),
                )
                for row in records:
                    self.adjacency[row["relation_id"]].append(
                        tuple(value for key, value in row.items() if key != "adjacency_rowid")
                    )
        return True

    def invalidate(self):
        """Retire every row before the first graph repair mutates native state."""
        self._active = False
        self._graph._branes = self._ordinary_branes
        self._graph._relations = self._ordinary_relations
        self._graph._batch = None
        self._graph._authorization_proof = None
        self.branes.clear()
        self.relation_rows.clear()
        self.participants.clear()
        self.touching.clear()
        self.adjacency.clear()
        self._relations.clear()

    def get_brane(self, identity):
        if not self._active or identity not in self.known_branes:
            return self._ordinary_branes.get_brane(identity)
        row = self.branes.get(identity)
        return None if row is None else Brane(**row)

    def get_relation(self, identity):
        if not self._active or (
            identity not in self.expected_relations and identity not in self.relation_rows
        ):
            return self._ordinary_relations.get_relation(identity)
        if identity not in self._relations:
            row = self.relation_rows.get(identity)
            self._relations[identity] = (
                None if row is None else self._decode(row, self.participants[identity])
            )
        return self._relations[identity]

    def list_relations_for_brane(self, identity):
        if not self._active or identity not in self.anchors:
            return self._ordinary_relations.list_relations_for_brane(identity)
        # Materialize every touching relation before the original schema filter.
        # A malformed foreign relation must remain a rejected graph.
        return tuple(self.get_relation(key) for key in self.touching[identity])


def invalidate_graph_batch(graph):
    batch = vars(graph).get("_batch")
    if type(batch) is _GraphReadBatch:
        batch.invalidate()
