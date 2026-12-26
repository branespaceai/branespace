"""Set acquisition for historical OAuth choice parents in the caller's snapshot.

Only canonical facts are returned. Historical inspection is not current
eligibility; live publication, permission and recipient checks remain separate.
Scalar keys are unioned before event payload joins, including Oracle CLOBs.
"""

from contextlib import closing
from importlib import import_module
from uuid import UUID, uuid5

from branespace.kernel.domain.substrate.branes import RelationParticipant, RelationTargetType
from branespace.kernel.domain.substrate.connections import (
    CONNECTION_CREATED_EVENT_TYPE,
    CONNECTION_DELETED_EVENT_TYPE,
    CONNECTION_DISABLED_EVENT_TYPE,
    CONNECTION_EVENT_SOURCE,
    CONNECTION_UPDATED_EVENT_TYPE,
    parse_connection_created_payload,
    parse_connection_updated_payload,
)
from branespace.kernel.domain.tools.remote.sources import (
    REMOTE_SOURCE_EVENT_SOURCE,
    REMOTE_SOURCE_EVENTS,
    replay_remote_source_event,
)
from branespace.kernel.ports.external_authorizations.registrations import (
    RegistrationPersistenceUnavailable,
)
from branespace.kernel.ports.external_authorizations.selections import (
    RegistrationSelectionConflict,
    RegistrationSelectionUnavailable,
)
from branespace.kernel.services.connections.oauth import (
    OAUTH_CLIENT_REGISTRATION_SELECTION_RELATION,
    OAUTH_CLIENT_REGISTRATION_SOURCE_RELATION,
)
from branespace.kernel.services.connections.oauth._journals.registration_events import (
    REGISTRATION_EVENT_SOURCE,
    REGISTRATION_EVENTS,
    REGISTRATION_PUBLISHED_EVENT,
)
from branespace.kernel.services.connections.oauth._journals.selection_events import (
    SELECTION_EVENT_SOURCE,
    SELECTION_PUBLISHED_EVENT,
    replay_selection_event,
    selection_source_at_event,
)
from branespace.kernel.services.connections.oauth._protocol.values import parse_protocol_json

from .input_query import _bounded, _constant, _registration_identity

_BATCH = 100


def _bind(dialect, name):
    return ":" + name if dialect in ("sqlite", "oracle") else "%(" + name + ")s"


def _rows(connection, statement, parameters, dialect):
    reader = (
        connection.execute(statement, parameters)
        if dialect in ("sqlite", "postgresql")
        else import_module(f"branespace.data_layer.{dialect}.database.statements").iter_rows(
            connection, statement, parameters
        )
    )
    with closing(reader):
        yield from reader


def registration_relation(registration):
    identity, origin = registration.payload["registration_id"], registration.payload["origin"]
    if origin["origin_class"] != "local_operator":
        return None, None
    relation_id = str(uuid5(UUID(identity), OAUTH_CLIENT_REGISTRATION_SOURCE_RELATION))
    return relation_id, (
        RelationParticipant("registration", RelationTargetType.BRANE, identity, 1),
        RelationParticipant(
            "source", RelationTargetType.BRANE, origin["remote_source_brane_id"], 2
        ),
    )


def publication_relation_mismatch(relation, related, relation_type, participants, event):
    return (
        relation is None
        or related != (relation,)
        or (
            relation.relation_type,
            relation.participants,
            relation.source_event_id,
            relation.schema_version,
            relation.weight,
        )
        != (relation_type, participants, event.id, 1, 1.0)
    )


def selection_relation(selection):
    value = selection.payload
    relation_id = str(
        uuid5(UUID(value["selection_id"]), OAUTH_CLIENT_REGISTRATION_SELECTION_RELATION)
    )
    return relation_id, (
        RelationParticipant("selection", RelationTargetType.BRANE, value["selection_id"], 1),
        RelationParticipant("registration", RelationTargetType.BRANE, value["registration_id"], 2),
    )


def require_selected_registration(value, registration):
    if (
        registration is None
        or registration.digest != value["registration_record_digest"]
        or any(
            registration.payload[name] != value[name]
            for name in (
                "connection_type_id",
                "connection_type_declaration_digest",
                "authorization_profile_id",
                "authorization_profile_digest",
            )
        )
    ):
        raise RegistrationSelectionConflict


def publications(store, identities, *, kind, dialect, event):
    """Every requested identity, including a second publication as conflict evidence."""
    identities = tuple(sorted(set(identities)))
    result = dict.fromkeys(identities)
    registration = kind == "registration"
    expression = _registration_identity(dialect) if registration else "oauth_selection_id"
    unavailable = (
        RegistrationPersistenceUnavailable if registration else RegistrationSelectionUnavailable
    )
    expected = (
        (REGISTRATION_PUBLISHED_EVENT, REGISTRATION_EVENT_SOURCE)
        if registration
        else (SELECTION_PUBLISHED_EVENT, SELECTION_EVENT_SOURCE)
    )
    for offset in range(0, len(identities), _BATCH):
        selected = identities[offset : offset + _BATCH]
        parameters = {f"publication_{index}": value for index, value in enumerate(selected)}
        match = ",".join(_bind(dialect, name) for name in parameters)
        statement = (
            "SELECT * FROM (SELECT events.*, " + expression + " AS publication_identity,"
            "ROW_NUMBER() OVER (PARTITION BY "
            + expression
            + " ORDER BY sequence) AS publication_position "
            "FROM events WHERE " + expression + " IN (" + match + ")) publications "
            "WHERE publication_position <= 2 ORDER BY sequence"
        )
        for raw in _rows(store._connection, statement, parameters, dialect):
            key, fact = raw["publication_identity"], event(raw)
            if (
                key not in result
                or result[key] is not None
                or (fact.event_type, fact.source) != expected
                or (not registration and fact.actor_id != "local.node.operator")
            ):
                raise unavailable
            result[key] = fact
    return result


def historical_registration_records(store, published):
    """Match publications against each distinct parent slot's complete audit."""
    slots, result = {}, {}
    for registration_id, publication in published.items():
        if publication is None:
            raise RegistrationPersistenceUnavailable
        slot = publication.payload["slot_digest"]
        if slot not in slots:
            slots[slot] = store._audit_slot(slot)[1]
        saved = slots[slot].get(registration_id)
        if saved is not None and saved[1] != publication:
            raise RegistrationPersistenceUnavailable
        result[registration_id] = None if saved is None else saved[0]
    return result


def _query(requests, dialect, *, audit):
    parameters, rows = {}, []
    fields = (
        "cutoff",
        "registration_id",
        "slot_digest",
        "connection_revision",
        "connection_id",
        "source_id",
    )
    for index, values in enumerate(requests):
        columns = [f"{index} AS request_ordinal"]
        for field, value in zip(fields, values, strict=True):
            name = f"parent_{index}_{field}"
            parameters[name] = value
            # A typed absent source avoids Oracle/SQL Server inferring a numeric
            # column from an initial NULL bind in the request union.
            bound = _bind(dialect, name)
            if field == "source_id":
                kind = "CHAR(36)" if dialect == "mysql" else "VARCHAR(36)"
                bound = f"CAST({bound} AS {kind})"
            if field not in ("cutoff", "connection_revision"):
                if dialect == "mysql":
                    bound += " COLLATE utf8mb4_0900_bin"
                elif dialect == "postgresql":
                    bound = f'CAST({bound} AS TEXT) COLLATE "C"'
                elif dialect == "sqlserver":
                    bound += " COLLATE Latin1_General_100_BIN2"
            columns.append(bound + " AS " + field)
        rows.append(_constant("SELECT " + ",".join(columns), dialect))
    ctes = ["parent_requests AS (" + " UNION ALL ".join(rows) + ")"]

    def kinds(values):
        return ",".join("'" + value + "'" for value in values)

    def head(where):
        return (
            "("
            + _bounded(
                "SELECT id FROM events WHERE " + where + " ORDER BY sequence DESC", 1, dialect
            )
            + ")"
        )

    registration = _registration_identity(dialect)
    keys = [
        "SELECT r.request_ordinal,'registration' AS parent_role,e.id FROM parent_requests r "
        "JOIN events e ON "
        + registration.replace("event_type", "e.event_type")
        .replace("payload_json", "e.payload_json")
        .replace("oauth_registration_id", "e.oauth_registration_id")
        + "=r.registration_id",
        "SELECT r.request_ordinal,'registration_head',"
        + head(
            "oauth_slot_digest=r.slot_digest AND event_type IN ("
            + kinds(REGISTRATION_EVENTS)
            + ") AND sequence<r.cutoff"
        )
        + " AS id FROM parent_requests r",
        "SELECT r.request_ordinal,'connection',e.id FROM parent_requests r "
        "LEFT JOIN events e ON e.sequence=r.connection_revision",
        "SELECT r.request_ordinal,'connection_head',"
        + head(
            "oauth_connection_id=r.connection_id AND source='"
            + CONNECTION_EVENT_SOURCE
            + "' AND event_type IN ("
            + kinds(
                (
                    CONNECTION_CREATED_EVENT_TYPE,
                    CONNECTION_UPDATED_EVENT_TYPE,
                    CONNECTION_DISABLED_EVENT_TYPE,
                    CONNECTION_DELETED_EVENT_TYPE,
                )
            )
            + ") AND sequence<r.cutoff"
        )
        + " AS id FROM parent_requests r",
    ]
    if audit:
        ctes.append(
            "parent_sources AS (SELECT source_id,MIN(request_ordinal) AS request_ordinal,"
            "MAX(cutoff) AS cutoff FROM parent_requests WHERE source_id IS NOT NULL "
            "GROUP BY source_id)"
        )
        keys.append(
            "SELECT r.request_ordinal,'source',e.id FROM parent_sources r JOIN events e "
            "ON e.remote_source_id=r.source_id AND e.sequence<r.cutoff AND e.event_type IN ("
            + kinds(REMOTE_SOURCE_EVENTS)
            + ")"
        )
    else:
        keys.append(
            "SELECT r.request_ordinal,'source',"
            + head(
                "remote_source_id=r.source_id AND event_type IN ("
                + kinds(REMOTE_SOURCE_EVENTS)
                + ") AND sequence<r.cutoff"
            )
            + " AS id FROM parent_requests r WHERE r.source_id IS NOT NULL"
        )
    ctes.append("parent_keys AS (" + " UNION ALL ".join(keys) + ")")
    return (
        "WITH " + ",".join(ctes) + " SELECT k.request_ordinal,k.parent_role,e.* "
        "FROM parent_keys k LEFT JOIN events e ON e.id=k.id "
        "ORDER BY k.request_ordinal,k.parent_role,e.sequence",
        parameters,
    )


def parent_facts(store, records, registrations, *, dialect, event, audit=False):
    """Acquire all cutoffs as a set; walk each audit source prefix only once."""
    records = tuple(records.values())
    result = {}
    for offset in range(0, len(records), _BATCH):
        selected = records[offset : offset + _BATCH]
        requests = []
        for selection, fact in selected:
            value = selection.payload
            binding = value["consumer_binding"].get("remote_source_binding")
            source = (
                binding["source_brane_id"]
                if value["consumer_class"] == "remote_mcp"
                and binding is not None
                and binding["origin_class"] == "custom_brane"
                else None
            )
            requests.append(
                (
                    fact.sequence,
                    value["registration_id"],
                    registrations[value["registration_id"]].payload["slot_digest"],
                    value["connection_revision"],
                    value["connection_id"],
                    source,
                )
            )
        groups = [dict(source=[]) for _ in selected]
        statement, parameters = _query(requests, dialect, audit=audit)
        decoded = {}
        for raw in _rows(store._connection, statement, parameters, dialect):
            index, role = raw["request_ordinal"], raw["parent_role"]
            group = groups[index]
            # Every role joins the same canonical primary-key row in this
            # statement. A shared parent is decoded once, not once per choice.
            if raw["id"] is not None and raw["id"] not in decoded:
                decoded[raw["id"]] = event(raw)
            fact = decoded.get(raw["id"])
            if role == "source":
                if fact is not None:
                    group[role].append(fact)
            elif role in group:
                raise RegistrationSelectionUnavailable
            else:
                group[role] = fact
        if audit:
            _audit_sources(requests, groups)
        else:
            for group in groups:
                facts = group.pop("source")
                group["source"] = None if not facts else _source(facts[0])
        for (selection, _), group in zip(selected, groups, strict=True):
            result[selection.payload["selection_id"]] = group
    return result


def _source(fact, previous=None, *, audit=False):
    if (fact.source, fact.actor_id) != (REMOTE_SOURCE_EVENT_SOURCE, "local.node.operator"):
        raise RegistrationSelectionUnavailable
    return (
        replay_remote_source_event(previous, fact.event_type, fact.payload)
        if audit
        else selection_source_at_event(fact.event_type, fact.payload)
    )


def _audit_sources(requests, groups):
    sources = {}
    for index, request in enumerate(requests):
        if request[-1] is not None:
            sources.setdefault(request[-1], []).append(index)
    for indices in sources.values():
        facts = groups[indices[0]]["source"]
        position, source = 0, None
        for index in sorted(indices, key=lambda index: requests[index][0]):
            while position < len(facts) and facts[position].sequence < requests[index][0]:
                source = _source(facts[position], source, audit=True)
                position += 1
            groups[index]["source"] = source
    for index, request in enumerate(requests):
        if request[-1] is None:
            groups[index]["source"] = None


def require_parent_facts(selection, event, registration, facts):
    """The original historical-parent decisions over explicit canonical rows."""
    value = selection.payload
    publication, head = facts.get("registration"), facts.get("registration_head")
    if (
        publication is None
        or publication.event_type != REGISTRATION_PUBLISHED_EVENT
        or publication.sequence >= event.sequence
        or head is None
        or head.event_type != REGISTRATION_PUBLISHED_EVENT
        or head.payload["registration_id"] != value["registration_id"]
    ):
        raise RegistrationSelectionUnavailable
    parent, last_connection = facts.get("connection"), facts.get("connection_head")
    parser = (
        None
        if parent is None
        else {
            CONNECTION_CREATED_EVENT_TYPE: parse_connection_created_payload,
            CONNECTION_UPDATED_EVENT_TYPE: parse_connection_updated_payload,
        }.get(parent.event_type)
    )
    if (
        parent is None
        or last_connection is None
        or last_connection.sequence != parent.sequence
        or parent.source != CONNECTION_EVENT_SOURCE
        or parent.sequence >= event.sequence
        or parser is None
    ):
        raise RegistrationSelectionUnavailable
    connection = parser(parent.payload)
    if any(
        connection[key] != value[field]
        for key, field in (
            ("connection_id", "connection_id"),
            ("connection_type_id", "connection_type_id"),
            ("connection_type_digest", "connection_type_declaration_digest"),
        )
    ):
        raise RegistrationSelectionUnavailable
    if value["consumer_class"] == "remote_mcp":
        binding = value["consumer_binding"]["remote_source_binding"]
        if binding["origin_class"] == "custom_brane":
            source, origin = facts["source"], registration.payload["origin"]
            if (
                source is None
                or source.state != "active"
                or source.binding.payload != binding
                or source.connection_id != value["connection_id"]
                or any(
                    origin[key] != binding[field]
                    for key, field in (
                        ("remote_source_brane_id", "source_brane_id"),
                        ("source_revision", "source_revision"),
                        ("source_content_digest", "source_content_digest"),
                        ("source_relation_digest", "source_relation_digest"),
                    )
                )
                or origin["origin_class"] != "local_operator"
            ):
                raise RegistrationSelectionUnavailable


def selected_registration(self, selection, *, registrations=None):
    value = selection.payload
    if registrations is None:
        registration = self._registrations.get_registration(value["registration_id"])
    else:
        registration = registrations.get(value["registration_id"])
    require_selected_registration(value, registration)
    return registration


def require_selection_parents(
    store, selection, event, registrations, parents, paired_registration, *, dialect, decode
):
    known = registrations
    if (
        paired_registration is not None
        and paired_registration.payload["registration_id"] == selection.payload["registration_id"]
    ):
        known = {selection.payload["registration_id"]: paired_registration}
    registration = store._registration(selection, registrations=known)
    if parents is None:
        parents = parent_facts(
            store,
            {selection.payload["selection_id"]: (selection, event)},
            {selection.payload["registration_id"]: registration},
            dialect=dialect,
            event=decode,
            audit=registrations is not None,
        )
    require_parent_facts(selection, event, registration, parents[selection.payload["selection_id"]])


def replay_selection_row(current, records, row, event):
    if (event.source, event.actor_id) != (
        SELECTION_EVENT_SOURCE,
        "local.node.operator",
    ):
        raise RegistrationSelectionUnavailable
    payload = parse_protocol_json(row["payload_json"].encode("utf-8"), maximum_bytes=65536)
    current, selection = replay_selection_event(current, event.event_type, payload)
    if selection is not None:
        selected_id = selection.payload["selection_id"]
        if selected_id in records:
            raise RegistrationSelectionUnavailable
        records[selected_id] = (selection, event)
    return current


def require_selection_lineage(store, records, *, dialect, decode):
    """Check all publications before validating their shared registration history."""
    published = store._publications(records)
    if any(published[identity] != fact for identity, (_, fact) in records.items()):
        raise RegistrationSelectionUnavailable
    registrations = store._registrations._historical_records(
        {record.payload["registration_id"] for record, _ in records.values()}
    )
    for record, _ in records.values():
        store._registration(record, registrations=registrations)
    parents = parent_facts(
        store,
        records,
        registrations,
        dialect=dialect,
        event=decode,
        audit=True,
    )
    for record, fact in records.values():
        store._require_historical_parents(
            record, fact, registrations=registrations, parents=parents
        )
