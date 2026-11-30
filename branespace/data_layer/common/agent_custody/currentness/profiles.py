"""Bounded sets of saved Agent profiles and their canonical witnesses.

The adapter supplies its exact event selector and existing decoders. No allow
decision is retained, and no caller supplies SQL. Listing decodes in order so
unrequested later records cannot change a page's validation behavior.
"""

from importlib import import_module
from sys import modules

from branespace.data_layer.common.transactions.query_parts import statement
from branespace.kernel.domain.agents.presets.composition_presets import (
    AgentRunCompositionPresetValidationError,
    validate_preset_id,
)
from branespace.kernel.domain.agents.presets.sequential_composition_presets import (
    SEQUENTIAL_AGENT_RUN_FUNCTION_TOOL_PRESET_FAMILY,
    SequentialAgentRunCompositionPresetValidationError,
)
from branespace.kernel.domain.agents.presets.sequential_preset_events import (
    require_sequential_preset_record,
)

_BATCH = 16
_COLUMNS = {
    "profile": (
        "preset_id",
        "family",
        "display_name",
        "agent_provider_id",
        "agent_provider_plugin_id",
        "model_provider_id",
        "model_provider_plugin_id",
        "model_id",
        "compaction_provider_id",
        "compaction_provider_plugin_id",
        "memory_mode",
        "memory_plugin_id",
        "memory_recall_provider_id",
        "memory_observe_provider_id",
        "memory_scope_id",
        "computer_resource_reference",
        "computer_selection_id",
        "image_generation_provider_id",
        "image_generation_provider_plugin_id",
        "image_generation_model_id",
        "web_search_provider_id",
        "web_search_provider_plugin_id",
        "web_search_model_id",
        "function_tool_binding_set_digest",
        "function_tool_execution_profile",
        "revision",
        "status",
        "created_at",
        "updated_at",
        "deleted_at",
    ),
    "event": ("id", "sequence", "event_type", "actor_id", "source", "payload_json", "created_at"),
    "binding": (
        "preset_id",
        "preset_revision",
        "preset_family",
        "ordinal",
        "binding_id",
        "source_class",
        "binding_digest",
        "binding_json",
    ),
}


def profile_query_parts(identities, *, dialect, event_match):
    bind = (
        (lambda name: ":" + name)
        if dialect in {"sqlite", "oracle"}
        else (lambda name: f"%({name})s")
    )
    table = (lambda name: "[__core__]." + name) if dialect == "sqlserver" else lambda name: name
    parameters = {"sp_id" + str(index): value for index, value in enumerate(identities)}
    wanted = " UNION ALL ".join(
        "SELECT " + bind(name) + " AS preset_id" + (" FROM dual" if dialect == "oracle" else "")
        for name in parameters
    )
    kinds = {
        "sp_" + kind: "kernel.agent_run.sequential_composition_preset." + kind
        for kind in ("created", "replaced", "deleted")
    }
    event_ctes, event_sets = [], []
    for index, parameter in enumerate(parameters):
        source = "sp_event_tail" + str(index)
        # Preserve the original indexed top-two lookup. Ranking every matching
        # historical event would reduce round trips but replay the full history.
        query = (
            ("SELECT TOP (2) e.*" if dialect == "sqlserver" else "SELECT e.*")
            + f" FROM {table('events')} e WHERE "
            + event_match.replace("w.preset_id", bind(parameter))
            + " AND e.event_type IN ("
            + ",".join(bind(name) for name in kinds)
            + ")"
            + " ORDER BY e.sequence DESC"
            + (
                " FETCH FIRST 2 ROWS ONLY"
                if dialect == "oracle"
                else ""
                if dialect == "sqlserver"
                else " LIMIT 2"
            )
        )
        event_ctes.append(source + " AS (" + query + ")")
        event_sets.append(
            f"SELECT {bind(parameter)} AS selected_preset_id,e.*,ROW_NUMBER() OVER "
            f"(ORDER BY e.sequence DESC) AS evidence_position FROM {source} e"
        )
    event_ctes.append("sp_events AS (" + " UNION ALL ".join(event_sets) + ")")
    parts = [(["sp_wanted AS (" + wanted + ")"], [], [], [], parameters)]
    specifications = (
        (
            "profile",
            "sp_profiles",
            "preset_id",
            "0",
            None,
            [
                f"sp_profiles AS (SELECT p.* FROM {table('agent_run_sequential_composition_presets')} p "
                "JOIN sp_wanted w ON p.preset_id=w.preset_id)"
            ],
            {},
        ),
        ("event", "sp_events", "selected_preset_id", "evidence_position", 2, event_ctes, kinds),
        (
            "binding",
            "sp_bindings",
            "preset_id",
            "evidence_position",
            33,
            [
                "sp_bindings AS (SELECT b.*,ROW_NUMBER() OVER (PARTITION BY b.preset_id ORDER BY b.ordinal) "
                f"AS evidence_position FROM {table('agent_run_function_tool_preset_bindings')} b "
                f"JOIN sp_profiles p ON p.preset_id=b.preset_id WHERE p.family={bind('sp_family')})"
            ],
            {"sp_family": SEQUENTIAL_AGENT_RUN_FUNCTION_TOOL_PRESET_FAMILY},
        ),
    )
    for role, source, key, position, limit, ctes, values in specifications:
        alias = "sp_" + role
        index = f"CAST({position} AS SIGNED)" if dialect == "mysql" else position
        parts.append(
            (
                ctes,
                [
                    f"SELECT '{role}' AS record_role,{key} AS record_key,{index} AS record_position "
                    f"FROM {source}"
                    + ("" if limit is None else f" WHERE evidence_position<={limit}")
                ],
                [f"{alias}.{name} AS {alias}_{name}" for name in _COLUMNS[role]],
                [
                    f"LEFT JOIN {source} {alias} ON k.record_role='{role}' AND {alias}.{key}=k.record_key"
                    + ("" if limit is None else f" AND {alias}.evidence_position=k.record_position")
                ],
                values,
            )
        )
    return tuple(parts)


def _model_preset_query(preset_id, dialect, head, kinds):
    from branespace.data_layer.common.agent_custody.context_currentness.parts import (
        EVENT_FIELDS,
        MODEL_PRESET_FIELDS,
    )
    from branespace.data_layer.common.agent_custody.turns.graph import _Native

    native = _Native(dialect)
    names = ("created", "replaced", "deleted", "preset_id")
    values = {"mp_" + key: value for key, value in zip(names, (*kinds, preset_id), strict=True)}
    for name in names:
        old = (
            ("?" if dialect == "sqlite" else "%s")
            if dialect in ("sqlite", "postgresql")
            else native.bind(name)
        )
        head = head.replace(old, native.bind("mp_" + name), 1)
    columns = [f"p.{field} AS preset_{field}" for field in MODEL_PRESET_FIELDS]
    columns.extend(f"e.{field} AS event_{field}" for field in EVENT_FIELDS)
    seed = "SELECT 1 AS marker" + (" FROM dual" if dialect == "oracle" else "")
    query = (
        "SELECT "
        + ",".join(columns)
        + " FROM ("
        + seed
        + ") a LEFT JOIN "
        + native.table("agent_run_model_only_composition_presets")
        + " p ON p.preset_id="
        + native.bind("mp_preset_id")
        + " LEFT JOIN mp_event e ON 1=1"
    )
    return "mp_event AS (" + head + ")", query, values


def model_preset_visit(store, preset_id, dialect):
    if preset_id is None:
        return None
    try:
        preset_id = validate_preset_id(preset_id)
    except AgentRunCompositionPresetValidationError:
        return None
    module = modules.get(type(store).__module__)
    readers = vars(module).get("_MODEL_PRESET_READERS") if module is not None else None
    if (
        readers is None
        or getattr(store.get, "__func__", None) is not readers[0]
        or getattr(store.latest_event, "__func__", None) is not readers[1]
    ):
        return None
    kinds = (
        module._MUTATION_TYPES
        if dialect in ("sqlite", "postgresql")
        else tuple(module._KINDS[key] for key in ("created", "replaced", "deleted"))
    )
    cte, selection, values = _model_preset_query(
        preset_id, dialect, module._LATEST_PRESET_EVENT, kinds
    )
    from branespace.data_layer.common.agent_custody.context_currentness.parts import (
        EVENT_FIELDS,
        MODEL_PRESET_FIELDS,
    )

    fields = tuple("preset_" + key for key in MODEL_PRESET_FIELDS) + tuple(
        "event_" + key for key in EVENT_FIELDS
    )
    part = (
        (cte, "mp_selected AS (" + selection + ")"),
        (
            "SELECT 'visit_model_preset' AS record_role,'1' AS record_key,0 AS record_position FROM mp_selected",
        ),
        tuple(f"mp.{key} AS mp_{key}" for key in fields),
        ("LEFT JOIN mp_selected mp ON k.record_role='visit_model_preset'",),
        values,
    )
    return fields, part


def admitted_model_preset(store, preset_id):
    from branespace.data_layer.common.transactions.admission_rows import initial_writer_admission
    from branespace.data_layer.common.transactions.phase import StorageObservationPhase

    phase = getattr(getattr(store, "_transactions", None), "_storage_phase", None)
    if (
        type(phase) is not StorageObservationPhase
        or phase._entry_visit is not phase.observation
        or phase.session.presets is not store
        or store._connection is not phase.session._connection
    ):
        return None
    observed = phase.observation.model_preset
    if observed is None or observed[0] != preset_id:
        return None
    phase.require_scope(phase.scope)
    if phase.scope is not None and initial_writer_admission(phase) is None:
        return None
    return observed[1]


def _preset_projection(row, projection):
    from branespace.data_layer.common.agent_custody.context_currentness.parts import (
        MODEL_PRESET_FIELDS,
    )

    return (
        None
        if row["preset_preset_id"] is None
        else projection({f: row["preset_" + f] for f in MODEL_PRESET_FIELDS})
    )


def admitted_preset_projection(store, preset_id, projection):
    row = admitted_model_preset(store, preset_id)
    return NotImplemented if row is None else _preset_projection(row, projection)


def model_preset_with_event(store, preset_id, *, dialect, head, kinds, projection, event, readers):
    """Acquire independent projection and event rows, including either orphan."""
    from branespace.data_layer.common.agent_custody.context_currentness.parts import EVENT_FIELDS

    if (
        getattr(store.get, "__func__", None) is not readers[0]
        or getattr(store.latest_event, "__func__", None) is not readers[1]
    ):
        return store.get(preset_id), store.latest_event(preset_id)
    preset_id = validate_preset_id(preset_id)
    row = admitted_model_preset(store, preset_id)
    if row is None:
        cte, selection, values = _model_preset_query(preset_id, dialect, head, kinds)
        (row,) = _read(store._connection, "WITH " + cte + " " + selection, values, dialect)
    latest = (
        None if row["event_id"] is None else event({f: row["event_" + f] for f in EVENT_FIELDS})
    )
    return _preset_projection(row, projection), latest


def _read(connection, sql, parameters, dialect):
    if dialect in {"sqlite", "postgresql"}:
        cursor = connection.execute(sql, parameters)
        try:
            return tuple(dict(row) for row in cursor)
        finally:
            cursor.close()
    return import_module(f"branespace.data_layer.{dialect}.database.statements").rows(
        connection,
        sql,
        parameters,
    )


def iter_current_profiles(store, identities, *, dialect, event_match, event_decoder):
    """Yield canonical records in selector order, one bounded read per batch."""
    identities = tuple(identities)
    offset = 0
    while offset < len(identities):
        selected = []
        for value in identities[offset : offset + _BATCH]:
            try:
                selected.append(validate_preset_id(value))
            except AgentRunCompositionPresetValidationError:
                # Preserve lazy page validation: the caller may finish before
                # this candidate. It becomes an error only when requested.
                if not selected:
                    raise
                break
        if len(set(selected)) != len(selected):
            raise SequentialAgentRunCompositionPresetValidationError("Duplicate profile selectors.")
        sql, parameters = statement(
            profile_query_parts(tuple(selected), dialect=dialect, event_match=event_match),
            dialect=dialect,
            maximum_rows=36 * len(selected),
        )
        records = _read(store._connection, sql, parameters, dialect)
        yield from decode_current_profiles(
            store, tuple(selected), records, event_decoder=event_decoder
        )
        offset += len(selected)


def decode_current_profiles(store, identities, records, *, event_decoder):
    """Decode the same bounded evidence in standalone or composed acquisition."""
    if len(records) > 36 * len(identities):
        raise SequentialAgentRunCompositionPresetValidationError(
            "Profile evidence exceeds its bound."
        )
    grouped = {identity: {role: [] for role in _COLUMNS} for identity in identities}
    for record in records:
        identity, role = record["record_key"], record["record_role"]
        if identity not in grouped or role not in _COLUMNS:
            raise SequentialAgentRunCompositionPresetValidationError(
                "Profile evidence has a foreign owner."
            )
        payload = {name: record["sp_" + role + "_" + name] for name in _COLUMNS[role]}
        grouped[identity][role].append((record["record_position"], payload))
    for identity in identities:
        groups = {
            role: [row for _, row in sorted(values, key=lambda item: item[0])]
            for role, values in grouped[identity].items()
        }
        if len(groups["profile"]) > 1 or len(groups["event"]) > 2 or len(groups["binding"]) > 33:
            raise SequentialAgentRunCompositionPresetValidationError(
                "Profile evidence is ambiguous."
            )
        projection = (
            None
            if not groups["profile"]
            else store._projection_from_row(
                groups["profile"][0],
                binding_rows=groups["binding"],
            )
        )
        events = tuple(event_decoder(row) for row in groups["event"])
        yield identity, require_sequential_preset_record(projection, events)
