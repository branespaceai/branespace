"""Exact set acquisition of record graph facts; no page caller callbacks."""

import json
from collections import defaultdict

from branespace.data_layer.common.domain_record_fields.page_native import chunks
from branespace.kernel.domain.domain_records.storage import RecordFieldsIntegrityError
from branespace.kernel.domain.governance.identity import ResourceOwnership
from branespace.kernel.domain.substrate.branes import Brane, Relation, RelationParticipant
from branespace.kernel.domain.substrate.events import Event, validate_decoded_payload
from branespace.kernel.domain.substrate.json_values import json_object_without_duplicate_keys


def ownerships(native, resource_ids):
    if not resource_ids:
        return ()
    store, principal = native.store, native.store._principal_scope
    if native.engine == "sqlite":
        from branespace.data_layer.sqlite.runtime.exclusions import excluded_conversation_ids
    elif native.engine == "postgresql":
        from branespace.data_layer.postgresql.runtime.exclusions import excluded_conversation_ids
    elif native.engine == "mysql":
        from branespace.data_layer.mysql.runtime.exclusions import excluded_conversation_ids
    elif native.engine == "oracle":
        from branespace.data_layer.oracle.runtime.exclusions import excluded_conversation_ids
    else:
        from branespace.data_layer.sqlserver.runtime.exclusions import excluded_conversation_ids
    if set(resource_ids).intersection(
        excluded_conversation_ids(native.connection, store._transactions)
    ):
        raise RecordFieldsIntegrityError("Private record page contains an excluded resource.")
    rows = native.by_ids(
        "resource_ownerships",
        "resource_id",
        resource_ids,
        extra=f" AND principal_id={native.bind('principal')} AND private_space_id={native.bind('space')}",
        values={"principal": principal.principal_id, "space": principal.private_space_id},
    )
    facts = tuple(ResourceOwnership(**row) for row in rows)
    if {fact.resource_id for fact in facts} != set(resource_ids):
        raise RecordFieldsIntegrityError("Private record page ownership is incomplete.")
    for chunk in chunks(facts):
        store._ownership._require_ownership_facts(chunk)
    return facts


def events(native, ids):
    result = []
    for row in native.by_ids(
        "events",
        "id",
        ids,
        columns=("sequence,id,event_type,actor_id,source,payload_json,created_at"),
    ):
        try:
            payload = validate_decoded_payload(
                json.loads(
                    row.pop("payload_json"), object_pairs_hook=json_object_without_duplicate_keys
                )
            )
        except TypeError, ValueError, RecursionError:
            payload = None
        if payload is None:
            # Do not retain parser exceptions containing private document bytes.
            raise RecordFieldsIntegrityError("Record page event payload is invalid.")
        result.append(Event(**row, payload=payload))
    if {item.id for item in result} != set(ids):
        raise RecordFieldsIntegrityError("Record page lifecycle evidence is incomplete.")
    return tuple(result)


def branes(native, ids):
    result = tuple(Brane(**row) for row in native.by_ids("branes", "id", ids))
    if {item.id for item in result} != set(ids):
        raise RecordFieldsIntegrityError("Record page brane evidence is incomplete.")
    return result


def relation_statement(native, selectors):
    """One indexed, exact and earliest match per selector; no record-history scan."""
    values, branches = {}, []
    relations, participants = native.table("relations"), native.table("relation_participants")
    for index, (kind, wanted) in enumerate(selectors):
        if len(wanted) != 2:
            raise RecordFieldsIntegrityError("Record page requires two-participant relations.")
        prefix = "s" + str(index) + "_"
        values[prefix + "kind"] = kind
        predicate = [f"r.relation_type={native.bind(prefix + 'kind')}"]
        for position, participant in enumerate(wanted):
            terms = []
            for field in ("role", "target_type", "target_id", "position"):
                name = prefix + str(position) + "_" + field
                value = getattr(participant, field)
                values[name] = value.value if field == "target_type" else value
                terms.append(f"p{position}.{field}={native.bind(name)}")
            predicate.append(" AND ".join(terms))
        predicate.append(f"(SELECT COUNT(*) FROM {participants} pc WHERE pc.relation_id=r.id)=2")
        query = (
            f"SELECT r.id FROM {participants} p0 JOIN {relations} r ON r.id=p0.relation_id "
            f"JOIN {participants} p1 ON p1.relation_id=r.id WHERE "
            + " AND ".join(predicate)
            + " ORDER BY r.created_at,r.id"
        )
        branches.append(f"SELECT id FROM ({native.bounded(query, 1)}) chosen{index}")
    sql = (
        f"SELECT r.id,r.relation_type,r.source_event_id,r.created_at,r.weight,r.schema_version,"
        f"p.role,p.target_type,p.target_id,p.position FROM {relations} r "
        f"JOIN {participants} p ON p.relation_id=r.id "
        f"WHERE r.id IN ({' UNION ALL '.join(branches)}) ORDER BY r.id,p.position"
    )
    return sql, values


def relations(native, selectors):
    result = {}
    unique = tuple(dict.fromkeys(selectors))
    for chunk in chunks(unique):
        sql, values = relation_statement(native, chunk)
        grouped = defaultdict(list)
        for row in native.rows(sql, values, limit=2 * len(chunk)):
            grouped[row["id"]].append(row)
        for relation_id, rows in grouped.items():
            metadata = {
                name: rows[0][name]
                for name in (
                    "id",
                    "relation_type",
                    "source_event_id",
                    "created_at",
                    "weight",
                    "schema_version",
                )
            }
            relation = Relation(
                **metadata,
                participants=tuple(
                    RelationParticipant(
                        **{
                            name: row[name]
                            for name in ("role", "target_type", "target_id", "position")
                        }
                    )
                    for row in rows
                ),
            )
            result[relation_id] = relation
    found = {(item.relation_type, item.participants) for item in result.values()}
    if found != set(unique):
        raise RecordFieldsIntegrityError("Record page relation evidence is incomplete.")
    return tuple(result.values())
