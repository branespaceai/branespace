"""Read an event-backed setting and its latest canonical event in the same database observation."""

from functools import lru_cache
from importlib import import_module

from branespace.data_layer.common.agent_custody.currentness.parents import _read
from branespace.data_layer.common.agent_custody.turns.graph import _Native
from branespace.kernel.domain.substrate.json_values import to_json_compatible
from branespace.kernel.domain.substrate.settings import SETTING_EVENT_SOURCE, SETTING_EVENT_TYPE

_COORDINATE_FIELDS = ("scope_type", "scope_id", "key")
_SETTING = (*_COORDINATE_FIELDS, "value_json", "created_at", "updated_at")
_EVENT = ("sequence", "id", "event_type", "actor_id", "source", "payload_json", "created_at")
_SLOTS = {
    ("capability_policy", "agent.run", "execution.v1"): "agent_run_policy",
    ("capability_policy", "computer.execute", "run_delegated.v1"): "computer_delegation_policy",
    ("app", "response_construction", "selection.v1"): "response_construction_selection",
}


def setting_sources(native):
    """Use the native coordinate index and the canonical event independently."""
    dialect, bind, table = native.dialect, native.bind, native.table
    if dialect in ("sqlite", "postgresql"):
        setting_match = " AND ".join(
            name + "=" + bind("claim_" + name) for name in _COORDINATE_FIELDS
        )
        setting_fields = _SETTING
        if dialect == "sqlite":

            def compare(name):
                return "json_extract(payload_json,'$." + name + "')=" + bind("claim_" + name)
        else:

            def compare(name):
                return (
                    "(payload_json::jsonb->>'" + name + '\') COLLATE "C"=' + bind("claim_" + name)
                )
    else:
        setting_match = "coordinate_key=" + bind("claim_coordinate")
        setting_fields = tuple("setting_key" if name == "key" else name for name in _SETTING)
        setting_fields += ("scope_key", "document_key")
        lookup = import_module(f"branespace.data_layer.{dialect}.database.event_queries")

        def compare(name):
            return lookup.identity_match(name, "claim_" + name)

    ctes = [
        "claim_setting AS (SELECT "
        + ",".join(setting_fields)
        + " FROM "
        + table("settings")
        + " WHERE "
        + setting_match
        + ")"
    ]
    current = (
        "SELECT * FROM "
        + table("events")
        + " WHERE event_type="
        + bind("claim_setting_type")
        + " AND "
        + " AND ".join(compare(name) for name in _COORDINATE_FIELDS)
        + " ORDER BY sequence DESC"
    )
    limit = (
        " OFFSET 0 ROWS FETCH NEXT 1 ROWS ONLY"
        if dialect == "sqlserver"
        else " FETCH FIRST 1 ROWS ONLY"
        if dialect == "oracle"
        else " LIMIT 1"
    )
    ctes.append("claim_policy_event AS (" + current + limit + ")")
    return ctes, setting_fields


@lru_cache(maxsize=5)
def _setting_query(dialect):
    sources, settings = setting_sources(_Native(dialect))
    fields = [f"s.{field} AS setting_{field}" for field in settings]
    fields += [f"e.{field} AS fact_{field}" for field in _EVENT]
    anchor = "(SELECT 1 AS anchor" + (" FROM dual" if dialect == "oracle" else "") + ") a"
    query = (
        "WITH "
        + ",".join(sources)
        + " SELECT "
        + ",".join(fields)
        + " FROM "
        + anchor
        + " LEFT JOIN claim_setting s ON 1=1 LEFT JOIN claim_policy_event e ON 1=1"
    )
    return query, settings


def read_setting_rows(connection, coordinate, dialect):
    values = tuple(coordinate[name] for name in _COORDINATE_FIELDS)
    parameters = {
        "claim_" + name: value for name, value in zip(_COORDINATE_FIELDS, values, strict=True)
    }
    parameters["claim_setting_type"] = SETTING_EVENT_TYPE
    native = None
    if dialect not in ("sqlite", "postgresql"):
        native = import_module(f"branespace.data_layer.{dialect}.substrate.settings")
        parameters["claim_coordinate"] = native._key(values)
    query, settings = _setting_query(dialect)
    (row,) = _read(connection, query, parameters, dialect=dialect, bound=1)
    record = (
        None
        if row["setting_scope_type"] is None
        else {key: row["setting_" + key] for key in settings}
    )
    event = None if row["fact_id"] is None else {key: row["fact_" + key] for key in _EVENT}
    if native is not None and record is not None:
        native._require_coordinate(record, values)
    return record, event


def current_setting(store, coordinate, *, dialect, decode_setting, decode_event, encode):
    """Return the checked setting and revision from the slot owner's current cut."""
    from branespace.data_layer.common.transactions.admission_rows import read_observed_record
    from branespace.data_layer.common.transactions.phase import StorageObservationPhase

    name = _SLOTS.get(tuple(coordinate[field] for field in _COORDINATE_FIELDS))
    if name is None:
        return NotImplemented

    def read():
        record, fact = read_setting_rows(store._connection, coordinate, dialect)
        if record is None and fact is None:
            return None, None
        if record is None or fact is None:
            raise ValueError("canonical_setting_projection_unavailable")
        setting, event = decode_setting(record), decode_event(fact)
        if (
            event.source != SETTING_EVENT_SOURCE
            or event.actor_id != "local.node.operator"
            or not 1 <= event.sequence <= 2**53 - 1
            or encode(to_json_compatible(event.payload))
            != encode(coordinate | {"value": to_json_compatible(setting.value)})
        ):
            raise ValueError("canonical_setting_projection_unavailable")
        return setting, event.sequence

    phase = getattr(store._transactions, "_storage_phase", None)
    if type(phase) is StorageObservationPhase and getattr(phase.session, name, None) is store:
        return read_observed_record(
            store, participant=name, key=("current_setting", tuple(coordinate.values())), read=read
        )
    return read()
