"""One bounded current-input proof, reusable inside a coherent OAuth phase.

The acquisition exposes composable SQL fragments. Validation below consumes
only supplied rows and immutable canonical events; it never calls a getter.
Live plugin, runtime and policy admission remains the caller's responsibility.
"""

from collections import Counter
from contextlib import suppress
from dataclasses import dataclass
from json import loads

from branespace.data_layer.common.authorization_journal.source.current import (
    validate_source_current,
)
from branespace.data_layer.common.authorization_journal.source.input_graph import (
    validate_input_graph,
)
from branespace.data_layer.common.transactions import ImplementationBindings
from branespace.kernel.domain.external_authorizations.registrations import ExternalRegistrationSlot
from branespace.kernel.domain.substrate.connections import (
    CONNECTION_CREATED_EVENT_TYPE,
    CONNECTION_EVENT_SOURCE,
    CONNECTION_UPDATED_EVENT_TYPE,
    ConnectionRecord,
    ConnectionStatus,
    connection_binding_digest,
    parse_connection_created_payload,
    parse_connection_updated_payload,
    validate_connection_id,
)
from branespace.kernel.domain.substrate.json_values import json_object_without_duplicate_keys
from branespace.plugin_api.contracts.connection_authorization_oauth_v1._journals.registration_events import (
    REGISTRATION_EVENT_SOURCE,
    REGISTRATION_PUBLISHED_EVENT,
    registration_head,
    registration_publication,
    replay_registration_event,
)
from branespace.plugin_api.contracts.connection_authorization_oauth_v1._journals.selection_events import (
    SELECTION_EVENT_SOURCE,
    SELECTION_PUBLISHED_EVENT,
    replay_selection_event,
    selection_head,
)
from branespace.plugin_api.contracts.connection_authorization_oauth_v1._protocol.values import (
    identity,
)


class CurrentInputEvidenceUnavailable(RuntimeError):
    """Current inputs are missing, stale or inconsistent with canonical evidence."""


def _invalid():
    raise CurrentInputEvidenceUnavailable("oauth_current_input_evidence_unavailable")


@dataclass(frozen=True)
class InputRoots:
    connection_id: str
    registration_id: str
    selection_id: str
    source_id: str | None = None

    def __post_init__(self):
        validate_connection_id(self.connection_id)
        identity(self.registration_id)
        identity(self.selection_id)
        if self.source_id is not None:
            identity(self.source_id)


@dataclass(frozen=True)
class CurrentSourceInputs:
    source: object
    connection: ConnectionRecord
    connection_revision: int
    registration: object
    selection: object


class InputRecordDecoder:
    """One bounded memo of pure decoding, never a database/currentness cache.

    Every caller supplies newly acquired rows. All fields consumed by the decoder,
    their exact scalar types and multiplicities must match before reuse. Neither
    a source revision nor an event ID alone can establish that equality. Returned
    DTOs are detached from the private memo, including frozen JSON backing.
    """

    __slots__ = ("_memo",)

    def __init__(self):
        self._memo = None

    @staticmethod
    def _key(records):
        from .input_query import INPUT_COLUMNS, ROLE_ALIASES

        if type(records) is not tuple or len(records) > 96:
            return None
        result, size = [], 0
        for row in records:
            if type(row) is not dict:
                return None
            role = row["record_role"]
            if type(role) is not str or role not in INPUT_COLUMNS:
                return None
            alias = ROLE_ALIASES[role]
            values = [role, *(row[alias + "_" + name] for name in INPUT_COLUMNS[role])]
            if any(
                type(value) not in (type(None), str, int, float, bool, bytes) for value in values
            ):
                return None
            size += sum(
                len(value.encode("utf-8"))
                if type(value) is str
                else len(value)
                if type(value) is bytes
                else 8
                for value in values
            )
            if size > 2 * 1024 * 1024:
                return None
            result.append(tuple((type(value), value) for value in values))
        # Standalone and joined queries can return the same rows in different
        # orders. Events carry their sequence, graph rows carry their positions,
        # and the decoder checks multiplicity for both.
        return frozenset(Counter(result).items())

    def decode(self, records, *, roots, event, dialect):
        from branespace.data_layer.common.transactions.observations import (
            UnretainedObservation,
            detached,
            retained_size,
        )

        try:
            try:
                key = self._key(records)
            except KeyError, TypeError, ValueError, AttributeError, RuntimeError:
                key = None
            memo = self._memo
            if (
                key is not None
                and memo is not None
                and (
                    type(roots) is InputRoots
                    and type(dialect) is str
                    and key == memo[0]
                    and roots == memo[1]
                    and event is memo[2]
                    and dialect == memo[3]
                )
            ):
                return detached(memo[4])
            self._memo = None
            value = decode_current_input_records(records, roots=roots, event=event, dialect=dialect)
            if key is not None and type(roots) is InputRoots and type(dialect) is str:
                with suppress(UnretainedObservation):
                    retained = detached(value)
                    if retained_size((key, retained)) <= 4 * 1024 * 1024:
                        self._memo = key, roots, event, dialect, retained
            return value
        except BaseException:
            self._memo = None
            raise


def current_input_program(roots, *, bind, dialect, catalog_coordinate, include_recipient):
    """Compile the same bounded source selection for standalone and joined reads."""
    from branespace.data_layer.common.transactions.query_parts import oracle_keyed_hint

    from .input_query import (
        catalog_coordinate_parts,
        catalog_recipient_parts,
        current_input_query_parts,
    )

    ctes, keys, columns, joins, parameters = current_input_query_parts(
        roots,
        bind=bind,
        dialect=dialect,
    )
    additions = []
    if catalog_coordinate is not None:
        additions.append(catalog_coordinate_parts(bind, dialect))
        if include_recipient:
            additions.append(catalog_recipient_parts(bind, catalog_coordinate[1]))
    for additional in additions:
        ctes, keys, columns, joins = (
            (*original, *added)
            for original, added in zip((ctes, keys, columns, joins), additional[:4], strict=True)
        )
        parameters = parameters | additional[4]
    statement = (
        "WITH "
        + ",".join((*ctes, "input_records AS (" + " UNION ALL ".join(keys) + ")"))
        + " SELECT "
        + (
            oracle_keyed_hint(column.rpartition(" AS ")[0] for column in columns)
            if dialect == "oracle"
            else ""
        )
        + "k.record_role,k.record_key,k.record_position,"
        + ",".join(columns)
        + " FROM input_records k "
        + " ".join(joins)
    )
    maximum = 96 if catalog_coordinate is None else 129 + int(include_recipient)
    return (ctes, keys, columns, joins, parameters), statement, maximum


def catalog_rows_key(dialect, statement, parameters, maximum):
    return "catalog_source_rows", dialect, statement, tuple(sorted(parameters.items())), maximum


def catalog_input_decoder(session):
    """Lend a single exact-content decoder to the prompt's native catalog reads."""
    from branespace.data_layer.common.transactions.canonical_commands import (
        read_prompt_authorization,
    )

    owner = getattr(session, "_prompt_observations", None)
    if owner is None or not _CATALOG_VALIDATORS.current():
        return None
    return read_prompt_authorization(session, owner, ("catalog_input_decoder",), InputRecordDecoder)


def load_current_inputs(
    roots,
    *,
    read,
    event,
    bind,
    dialect="sqlite",
    catalog_coordinate=None,
    recipient_rows=None,
    decoder=None,
):
    part, statement, maximum = current_input_program(
        roots,
        bind=bind,
        dialect=dialect,
        catalog_coordinate=catalog_coordinate,
        include_recipient=recipient_rows is not None,
    )
    records = read(statement, part[4], maximum)
    if catalog_coordinate is not None:
        from branespace.data_layer.common.authorization_journal.ceremony.acquisition.connection_lookup import (
            authorization_coordinate,
        )

        profile_id, expected = catalog_coordinate
        reservations = [
            {
                key.removeprefix("catalog_ev_"): value
                for key, value in row.items()
                if key.startswith("catalog_ev_")
            }
            for row in records
            if row["record_role"] == "catalog_coordinate"
        ]
        if (
            len(reservations) > 32
            or authorization_coordinate(reservations, profile_id, event) != expected
        ):
            _invalid()
        recipient = [row for row in records if row["record_role"] == "catalog_recipient"]
        records = tuple(
            row
            for row in records
            if row["record_role"] not in {"catalog_coordinate", "catalog_recipient"}
        )
    decode = decode_current_input_records if decoder is None else decoder.decode
    result = decode(records, roots=roots, event=event, dialect=dialect)
    if recipient_rows is not None and catalog_coordinate is not None and len(recipient) == 1:
        row = recipient[0]
        binding = row["recipient_binding"]
        if row["record_key"] == catalog_coordinate[1] and type(binding) is str:
            if row["recipient_rejected"] is None:
                recipient_rows.append((binding, None))
            elif row["recipient_rejected"] == binding:
                recipient_rows.append((binding, {"binding_digest": binding}))
    return result


def decode_current_input_records(records, *, roots, event, dialect="sqlite"):
    """Pure validation of the caller's exact current source and choice snapshot."""
    try:
        return _decode(records, roots=roots, event=event, dialect=dialect)
    except CurrentInputEvidenceUnavailable:
        raise
    except ValueError, TypeError, KeyError, AttributeError, RuntimeError:
        raise CurrentInputEvidenceUnavailable("oauth_current_input_evidence_unavailable") from None


def _decode(records, *, roots, event, dialect):
    from .input_query import INPUT_COLUMNS, ROLE_ALIASES

    if type(roots) is not InputRoots or dialect not in {
        "sqlite",
        "postgresql",
        "mysql",
        "oracle",
        "sqlserver",
    }:
        _invalid()
    groups = {name.removeprefix("input_"): [] for name in INPUT_COLUMNS}
    count = 0
    for raw in records:
        count += 1
        role = raw["record_role"]
        if count > 96 or role not in INPUT_COLUMNS:
            _invalid()
        alias = ROLE_ALIASES[role]
        row = {column: raw[f"{alias}_{column}"] for column in INPUT_COLUMNS[role]}
        name = role.removeprefix("input_")
        # Exact graph probes deliberately include absent optional plugin relations.
        # Missing required identities are rejected by the complete expected set.
        if name in {"branes", "relations"} and row["id"] is None:
            if any(value is not None for value in row.values()):
                _invalid()
            continue
        groups[name].append(row)

    def events(name, maximum):
        rows = groups[name]
        if not 1 <= len(rows) <= maximum:
            _invalid()
        values = tuple(
            sorted((event(row) for row in rows), key=lambda item: item.sequence, reverse=True)
        )
        if len({item.id for item in values}) != len(values) or len(
            {item.sequence for item in values}
        ) != len(values):
            _invalid()
        return values

    registration_event = _one(events("registration_publication", 2))
    registration = _registration(
        roots.registration_id,
        registration_event,
        events("registration_head", 3),
        _one(groups["registration_pointer"]),
    )
    selection_event = _one(events("selection_publication", 2))
    selection = _selection(
        roots.selection_id,
        selection_event,
        events("selection_head", 2),
        _one(groups["selection_pointer"]),
    )
    connection_event = _one(events("connection_head", 1))
    connection_creation = _one(events("connection_creation", 2))
    connection = _connection(
        roots.connection_id,
        _one(groups["connection"]),
        connection_event,
        connection_creation,
    )
    source = source_creation = source_relation_event = None
    if roots.source_id is not None:
        source_creation = _one(events("source_creation", 1))
        source_relation_event = _one(events("source_relation_event", 1))
        source_events = events("source_head", 4)
        source = validate_source_current(
            roots.source_id,
            _one(groups["source_projection"]),
            source_events,
            source_creation,
            source_relation_event,
            connection_creation,
        )
        if source.state != "active" or source_events[0].sequence >= registration_event.sequence:
            _invalid()
    elif any(
        groups[name]
        for name in (
            "source_projection",
            "source_head",
            "source_creation",
            "source_relation_event",
        )
    ):
        _invalid()
    _parents(
        roots,
        source,
        connection,
        connection_event,
        registration,
        registration_event,
        selection,
        selection_event,
    )
    validate_input_graph(
        {name: groups[name] for name in ("branes", "relations", "participants", "adjacency")},
        registration=registration,
        registration_event=registration_event,
        selection=selection,
        selection_event=selection_event,
        source=source,
        source_creation=source_creation,
        source_relation_event=source_relation_event,
        dialect=dialect,
        invalid=_invalid,
    )
    return CurrentSourceInputs(
        source, connection, connection_event.sequence, registration, selection
    )


def _one(values):
    if len(values) != 1:
        _invalid()
    return values[0]


def _registration_actor(record, event):
    allowed = (
        ("local.node.operator",)
        if record.payload["origin"]["origin_class"] == "local_operator"
        else (None, "local.node.operator")
    )
    if event.source != REGISTRATION_EVENT_SOURCE or event.actor_id not in allowed:
        _invalid()


def _registration(registration_id, publication, heads, pointer):
    head = heads[0]
    if head != publication or head.event_type != REGISTRATION_PUBLISHED_EVENT:
        _invalid()
    slot, registration = registration_publication(head.payload)
    _registration_actor(registration, head)
    previous = ExternalRegistrationSlot(slot.slot_digest)
    if len(heads) > 1:
        prior = heads[1]
        previous, prior_record = registration_head(
            prior.event_type,
            prior.payload,
            None if len(heads) < 3 else (heads[2].event_type, heads[2].payload),
        )
        if prior_record is not None:
            _registration_actor(prior_record, prior)
        else:
            if (prior.source, prior.actor_id) != (
                REGISTRATION_EVENT_SOURCE,
                "local.node.operator",
            ) or len(heads) < 3:
                _invalid()
            before_prior = heads[2]
            if before_prior.event_type != REGISTRATION_PUBLISHED_EVENT:
                _invalid()
            _registration_actor(registration_publication(before_prior.payload)[1], before_prior)
    if (
        replay_registration_event(previous, head.event_type, head.payload) != (slot, registration)
        or registration.payload["registration_id"] != registration_id
        or type(pointer["revision"]) is not int
        or pointer
        != {
            "slot_digest": slot.slot_digest,
            "revision": slot.revision,
            "registration_id": registration_id,
            "record_digest": registration.digest,
            "last_event_id": head.id,
        }
    ):
        _invalid()
    return registration


def _selection(selection_id, publication, heads, pointer):
    head = heads[0]
    if head != publication or head.event_type != SELECTION_PUBLISHED_EVENT:
        _invalid()
    slot, selection = selection_head(head.event_type, head.payload)
    previous = ExternalRegistrationSlot(slot.slot_digest)
    for observed in heads:
        if (observed.source, observed.actor_id) != (SELECTION_EVENT_SOURCE, "local.node.operator"):
            _invalid()
    if len(heads) > 1:
        previous, _ = selection_head(heads[1].event_type, heads[1].payload)
    if (
        replay_selection_event(previous, head.event_type, head.payload) != (slot, selection)
        or selection.payload["selection_id"] != selection_id
        or type(pointer["revision"]) is not int
        or pointer
        != {
            "slot_digest": slot.slot_digest,
            "revision": slot.revision,
            "selection_id": selection_id,
            "record_digest": selection.digest,
            "last_event_id": head.id,
        }
    ):
        _invalid()
    return selection


def _connection(connection_id, row, head, creation):
    value = {
        key: item for key, item in row.items() if key not in {"settings_json", "secret_refs_json"}
    }
    value["settings"] = loads(
        row["settings_json"], object_pairs_hook=json_object_without_duplicate_keys
    )
    value["secret_refs"] = loads(
        row["secret_refs_json"], object_pairs_hook=json_object_without_duplicate_keys
    )
    connection = ConnectionRecord(**value)
    parser = {
        CONNECTION_CREATED_EVENT_TYPE: parse_connection_created_payload,
        CONNECTION_UPDATED_EVENT_TYPE: parse_connection_updated_payload,
    }.get(head.event_type)
    if (
        connection.connection_id != connection_id
        or connection.status is not ConnectionStatus.ACTIVE
        or head.source != CONNECTION_EVENT_SOURCE
        or parser is None
        or (creation.event_type, creation.source)
        != (CONNECTION_CREATED_EVENT_TYPE, CONNECTION_EVENT_SOURCE)
        or parse_connection_created_payload(creation.payload)["connection_id"] != connection_id
        or not 0 < creation.sequence <= head.sequence < 2**63
        or (head.event_type == CONNECTION_CREATED_EVENT_TYPE and head != creation)
    ):
        _invalid()
    canonical = parser(head.payload)
    if any(
        getattr(connection, name) != canonical[name]
        for name in (
            "connection_id",
            "display_name",
            "connection_type_id",
            "declaring_plugin_id",
            "connection_type_digest",
            "settings",
            "secret_refs",
        )
    ):
        _invalid()
    return connection


def _parents(
    roots,
    source,
    connection,
    connection_event,
    registration,
    registration_event,
    selection,
    selection_event,
):
    value = selection.payload
    if (
        value["connection_id"] != roots.connection_id
        or value["registration_id"] != roots.registration_id
        or value["registration_record_digest"] != registration.digest
        or (
            value["connection_revision"],
            value["connection_binding_digest"],
            value["connection_type_id"],
            value["connection_type_declaration_digest"],
        )
        != (
            connection_event.sequence,
            connection_binding_digest(connection),
            connection.connection_type_id,
            connection.connection_type_digest,
        )
        or registration_event.sequence >= selection_event.sequence
        or connection_event.sequence >= selection_event.sequence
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
        _invalid()
    origin = registration.payload["origin"]
    binding = value["consumer_binding"].get("remote_source_binding")
    custom = binding is not None and binding["origin_class"] == "custom_brane"
    if custom != (source is not None) or (origin["origin_class"] == "local_operator") != custom:
        _invalid()
    if custom and (
        value["consumer_class"] != "remote_mcp"
        or source.binding.payload != binding
        or source.binding.digest != value["consumer_binding"]["remote_source_binding_digest"]
        or source.connection_id != connection.connection_id
        or any(
            origin[name] != binding[field]
            for name, field in (
                ("remote_source_brane_id", "source_brane_id"),
                ("source_revision", "source_revision"),
                ("source_content_digest", "source_content_digest"),
                ("source_relation_digest", "source_relation_digest"),
            )
        )
        or any(
            source.content.payload[name] != value[name]
            for name in (
                "connection_type_id",
                "connection_type_declaration_digest",
                "authorization_profile_id",
                "authorization_profile_digest",
            )
        )
    ):
        _invalid()


# A substituted validator runs on each catalog read even if the rows match.
_CATALOG_VALIDATORS = ImplementationBindings(
    (globals(), check.__name__, check)
    for check in (
        decode_current_input_records,
        _decode,
        _one,
        _registration,
        _registration_actor,
        _selection,
        _connection,
        _parents,
        validate_source_current,
        validate_input_graph,
    )
)
