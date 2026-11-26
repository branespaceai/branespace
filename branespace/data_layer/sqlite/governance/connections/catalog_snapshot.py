"""Reconstruct a batch of complete catalog snapshots in the current SQLite transaction."""

from collections import defaultdict

from branespace.data_layer.sqlite.substrate.branes.store import brane_from_row
from branespace.data_layer.sqlite.substrate.relations.store import relation_from_rows
from branespace.kernel.domain.tools.remote.operations import CatalogOperation


def read_large_catalog_snapshot(store, identities, *, memo, reader):
    # Read the same complete inputs as _get_snapshot; index only within this
    # SQLite snapshot. SQL dependency renewal includes all projection rows,
    # not merely a journal head, so same-head corruption also invalidates reuse.
    def fetch(sql, parameters):
        cursor = store._connection.execute(sql, parameters)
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
        parent_sequences.update((rows[0]["connection_revision"], rows[0]["grant_event_revision"]))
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
        current, first, expected_participants = store._replay_lineage(
            identity, lineages[identity], parents=parents
        )
        row = branes.get(identity)
        return store._validated_snapshot(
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
            () if not rows else (rows[0]["connection_revision"], rows[0]["grant_event_revision"])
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
    return memo._read_observed_batch(
        key=(identities[0], reader),
        observations=observations,
        reconstruct=reconstruct,
        retain=lambda result: type(result) is CatalogOperation,
    )
