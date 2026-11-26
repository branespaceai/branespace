"""Bounded native parts; relevant changes defer to the original full reader."""

from importlib import import_module

_ACTIVATION_COLUMNS = (
    "plugin_id",
    "name",
    "version",
    "state",
    "source_root",
    "manifest_path",
    "installed_at",
    "updated_at",
    "activation_event_id",
    "activation_event_sequence",
    "activation_projection_complete",
    *(
        "activation_e_" + name
        for name in (
            "sequence",
            "id",
            "event_type",
            "actor_id",
            "source",
            "payload_json",
            "created_at",
        )
    ),
)


def frontiers(request):
    result = tuple((cursor, True) for cursor in request.authority.runtime_cursors)
    if len(result) == 2:
        result += ((request.embedding_metadata_cursor, False),)
    return result


def activation_part(request, *, dialect):
    module = import_module(
        f"branespace.data_layer.{dialect}.extensions."
        + ("plugins.store" if dialect == "sqlite" else "plugins")
    )
    columns = _ACTIVATION_COLUMNS + (
        ("plugin_key",) if dialect in {"mysql", "oracle", "sqlserver"} else ()
    )
    sql, parameters = module.activation_facts_query(
        plugin_ids=request.authority.settings_plugin_ids
    )
    key = "SELECT 'memory_activation' AS record_role,'1' AS record_key,"
    key += "CAST(NULL AS bigint)" if dialect == "postgresql" else "NULL"
    key += " AS record_position" + (" FROM dual" if dialect == "oracle" else "")
    return (
        (
            ["memory_activation AS (" + sql + ")"],
            [key],
            ["a." + name + " AS memory_activation_" + name for name in columns],
            ["LEFT JOIN memory_activation a ON k.record_role='memory_activation'"],
            parameters,
        ),
        module,
        columns,
    )


def decode_activation(rows, *, request, module, columns):
    if len(rows) != 1 or (rows[0]["record_key"], rows[0]["record_position"]) != ("1", None):
        raise ValueError("Memory activation evidence is missing or ambiguous.")
    row = {name: rows[0]["memory_activation_" + name] for name in columns}
    if row["plugin_id"] is None:
        if any(value is not None for value in row.values()):
            raise ValueError("Memory activation absence is contradictory.")
        records = ()
    else:
        records = (row,)
    return module.decode_activation_facts(records, plugin_ids=request.authority.settings_plugin_ids)
