"""One bounded acquisition of captured queued-command rows on each native engine.

This packs inert rows, including missing referenced rows. The command reader
still validates every profile, binding, child order and complete content digest.
"""

import re
from functools import lru_cache

from branespace.data_layer.common.agent_custody.currentness.parents import _read
from branespace.data_layer.common.agent_custody.graph_sets.rowsets import packed_rows
from branespace.data_layer.common.agent_custody.inputs.ordinary_command import command_sources
from branespace.data_layer.common.agent_custody.turns.graph import _Native
from branespace.data_layer.common.transactions.canonical_commands import (
    capture_command_implementations,
)
from branespace.kernel.domain.agents.presets.sequential_composition_presets import (
    SEQUENTIAL_AGENT_RUN_FUNCTION_TOOL_PRESET_FAMILY,
)
from branespace.kernel.domain.agents.sessions.pending_inputs import PERSONAL_INPUT_CONTENT_SCHEMA_ID
from branespace.kernel.domain.models.model_inference_contextual import MAX_CONTEXTUAL_ARTIFACTS
from branespace.kernel.domain.substrate.objects import ObjectStoreIntegrityError

_EVENT = ("sequence", "id", "event_type", "actor_id", "source", "payload_json", "created_at")
_CONTROLS = (
    "computer_allowance",
    "delegation_lifetime_seconds",
    "attachments_present",
    "attachment_egress_confirmed_present",
    "read_requests_present",
    "response_construction_present",
    "surface_present",
    "attachment_egress_confirmed",
    "response_selection_present",
    "authority_scope",
    "shell_origin",
    "presenter_session_id",
)


def _limit(query, maximum, dialect):
    return query + (
        f" OFFSET 0 ROWS FETCH NEXT {maximum} ROWS ONLY"
        if dialect == "sqlserver"
        else f" FETCH FIRST {maximum} ROWS ONLY"
        if dialect == "oracle"
        else f" LIMIT {maximum}"
    )


def _text(column, maximum, dialect):
    return f"{'SUBSTRING' if dialect == 'sqlserver' else 'SUBSTR'}({column},1,{maximum})"


def _candidate_rows(native):
    """Selectors only; the untouched canonical router event remains evidence."""
    dialect = native.dialect
    source = "command_router_events e"
    path = "$.record.document.candidates"
    if dialect == "sqlite":
        source += f",json_each(e.payload_json,'{path}') c"
        position = "CAST(c.key AS INTEGER)+1"
        expression = "json_extract(c.value,'$.{}')"
    elif dialect == "postgresql":
        source += (
            " CROSS JOIN LATERAL jsonb_array_elements(e.payload_json::jsonb->'record'->'document'"
        )
        source += "->'candidates') WITH ORDINALITY AS c(value,ordinality)"
        position = "c.ordinality"
        expression = "(c.value->>'{}') COLLATE \"C\""
    elif dialect in {"oracle", "mysql"}:
        text_type = "VARCHAR2(4000)" if dialect == "oracle" else "VARCHAR(4096)"
        columns = ",".join(
            f"{name} {text_type} PATH '$.{name}' ERROR ON ERROR"
            for name in ("family", "preset_id", "preset_revision")
        )
        # Keep MySQL's JSON_TABLE input typed through CTE merges. This is
        # selector extraction; command_events retains the original event bytes.
        document = "CAST(e.payload_json AS JSON)" if dialect == "mysql" else "e.payload_json"
        source += f",JSON_TABLE({document},'{path}[*]' COLUMNS (candidate_position FOR ORDINALITY,"
        source += columns + ")) c"
        position, expression = "c.candidate_position", "c.{}"
    else:
        source += (
            f" CROSS APPLY OPENJSON(e.payload_json,'{path}') j CROSS APPLY OPENJSON(j.value) WITH ("
        )
        source += (
            ",".join(
                f"{name} NVARCHAR(4000) '$.{name}'"
                for name in ("family", "preset_id", "preset_revision")
            )
            + ") c"
        )
        position, expression = "CAST(j.[key] AS BIGINT)+1", "c.{}"
    query = (
        "SELECT "
        + position
        + " AS candidate_position,"
        + ",".join(
            expression.format(name) + " AS " + name
            for name in ("family", "preset_id", "preset_revision")
        )
        + " FROM "
        + source
        + " WHERE EXISTS (SELECT 1 FROM command_requests) ORDER BY candidate_position"
    )
    return _limit(query, 33, dialect)


@lru_cache(maxsize=5)
def _command_row_parts(dialect):
    """Compile fixed adapter SQL only; no command data is retained."""
    native = _Native(dialect)
    table, bind = native.table, native.bind
    identity = bind("command_identity")
    controlled = (
        "EXISTS (SELECT 1 FROM command_kind WHERE command_kind IN ('function_tools','routing'))"
    )
    ctes = [
        "command_kind AS (SELECT command_kind FROM "
        + table("personal_command_kinds")
        + " WHERE object_id="
        + identity
        + ")",
        "command_reference AS (SELECT r.brane_id,r.schema_id,r.object_id,o.size_bytes FROM "
        + table("structured_content_references")
        + " r LEFT JOIN "
        + table("structured_content_objects")
        + " o ON o.object_id=r.object_id WHERE r.brane_id="
        + bind("command_brane")
        + " AND r.schema_id="
        + bind("command_schema")
        + " AND r.object_id="
        + identity
        + ")",
        "command_controls AS (SELECT "
        + ",".join(_CONTROLS)
        + " FROM "
        + table("personal_execution_controls")
        + " WHERE object_id="
        + identity
        + " AND "
        + controlled
        + ")",
    ]
    for name, kind, profile, key in (
        ("tool", "personal_tool_commands", "captured_sequential_profile_revisions", "preset_id"),
        ("router", "personal_router_commands", "captured_routing_profile_revisions", "profile_id"),
    ):
        expected = "function_tools" if name == "tool" else "routing"
        ctes.append(
            "command_"
            + name
            + "_selection AS (SELECT c.profile_revision,p."
            + key
            + ",p.source_event_id FROM "
            + table(kind)
            + " c LEFT JOIN "
            + table(profile)
            + " p ON p.revision=c.profile_revision WHERE c.object_id="
            + identity
            + " AND EXISTS (SELECT 1 FROM command_kind WHERE command_kind='"
            + expected
            + "'))"
        )
    children = (
        (
            "texts",
            "personal_command_text_blocks",
            "position," + _text("block_text", 16384, dialect) + " AS block_text",
            "position",
            65,
        ),
        (
            "requests",
            "personal_execution_read_requests",
            "position,maximum_call_count",
            "position",
            33,
        ),
        (
            "arguments",
            "personal_execution_read_arguments",
            "request_position,position,"
            + _text("arguments_json", 131072, dialect)
            + " AS arguments_json",
            "request_position,position",
            33,
        ),
        (
            "operators",
            "personal_execution_response_operators",
            "position,provider_id",
            "position",
            33,
        ),
    )
    for name, source, columns, order, maximum in children:
        query = "SELECT " + columns + " FROM " + table(source) + " WHERE object_id=" + identity
        query += ("" if name == "texts" else " AND " + controlled) + " ORDER BY " + order
        ctes.append("command_" + name + " AS (" + _limit(query, maximum, dialect) + ")")
    attachments = (
        "SELECT a.position,v.artifact_id,a.artifact_version_id,v.content_object_id,"
        "a.display_name,a.media_type,o.size_bytes FROM "
        + table("personal_command_attachments")
        + " a LEFT JOIN "
        + table("captured_artifact_versions")
        + " v ON v.artifact_version_id=a.artifact_version_id"
        " LEFT JOIN " + table("captured_file_objects") + " o ON o.object_id=v.content_object_id"
        " WHERE a.object_id=" + identity + " ORDER BY a.position"
    )
    ctes.append(
        "command_attachments AS ("
        + _limit(attachments, MAX_CONTEXTUAL_ARTIFACTS + 1, dialect)
        + ")"
    )
    links = (
        "SELECT l.request_position,l.binding_digest AS requested_binding_digest,b.binding_digest,"
        "b.binding_id,b.source_event_id,b.binding_position FROM "
        + table("personal_execution_read_bindings")
        + " l LEFT JOIN "
        + table("captured_tool_binding_references")
        + " b ON b.binding_digest=l.binding_digest"
        " WHERE l.object_id="
        + identity
        + " AND "
        + controlled
        + " ORDER BY l.request_position,l.binding_digest"
    )
    ctes.append("command_binding_links AS (" + _limit(links, 1025, dialect) + ")")
    ctes.append(
        "command_router_events AS (SELECT e.* FROM "
        + table("events")
        + " e WHERE e.id IN (SELECT source_event_id FROM command_router_selection))"
    )
    ctes.append("command_candidates AS (" + _candidate_rows(native) + ")")
    ctes.append(
        "command_profile_references AS (SELECT p.preset_id,p.revision,p.source_event_id FROM "
        + table("captured_sequential_profile_revisions")
        + " p WHERE p.revision IN ("
        "SELECT profile_revision FROM command_tool_selection UNION SELECT preset_revision FROM command_candidates"
        " WHERE family=" + bind("command_tool_family") + "))"
    )
    ordinary = command_sources(native)
    ctes.extend("command_" + name + " AS (" + sql + ")" for name, sql, _ in ordinary)
    ctes.append(
        "command_events AS (SELECT e.* FROM " + table("events") + " e WHERE e.id IN ("
        "SELECT source_event_id FROM command_tool_selection UNION SELECT source_event_id FROM command_router_selection"
        " UNION SELECT source_event_id FROM command_profile_references"
        " UNION SELECT source_event_id FROM command_binding_links"
        " UNION SELECT source_event_id FROM command_model UNION SELECT source_event_id FROM command_agent))"
    )
    sets = (
        ("reference_rows", "reference", ("brane_id", "schema_id", "object_id", "size_bytes")),
        ("kind_rows", "kind", ("command_kind",)),
        ("controls", "controls", _CONTROLS),
        ("tool_selections", "tool_selection", ("profile_revision", "preset_id", "source_event_id")),
        (
            "router_selections",
            "router_selection",
            ("profile_revision", "profile_id", "source_event_id"),
        ),
        ("texts", "texts", ("position", "block_text")),
        (
            "attachments",
            "attachments",
            (
                "position",
                "artifact_id",
                "artifact_version_id",
                "content_object_id",
                "display_name",
                "media_type",
                "size_bytes",
            ),
        ),
        ("requests", "requests", ("position", "maximum_call_count")),
        ("arguments", "arguments", ("request_position", "position", "arguments_json")),
        (
            "binding_links",
            "binding_links",
            (
                "request_position",
                "requested_binding_digest",
                "binding_digest",
                "binding_id",
                "source_event_id",
                "binding_position",
            ),
        ),
        ("operators", "operators", ("position", "provider_id")),
        ("profile_references", "profile_references", ("preset_id", "revision", "source_event_id")),
        ("events", "events", _EVENT),
    )
    sets += tuple((name, name, columns) for name, _, columns in ordinary)
    return tuple(ctes), tuple(
        (
            name,
            packed_rows(
                tuple((field, "v." + field) for field in fields),
                "command_" + source + " v",
                "1=1",
                dialect=dialect,
            ),
        )
        for name, source, fields in sets
    )


@lru_cache(maxsize=20)
def _batch_query(dialect, count):
    native = _Native(dialect)
    parts, columns = _command_row_parts(dialect)
    ctes, results = [], []
    for index in range(count):

        def scoped(fragment, index=index):
            # Rename CTE references only. command_kind is also a physical column.
            fragment = re.sub(
                r"(FROM |JOIN |^)(command_[a-z_]+)(?= AS \(|[ )]|$)",
                lambda m: m[1] + f"batch{index}_" + m[2],
                fragment,
            )
            for name in ("command_identity", "command_brane"):
                fragment = fragment.replace(native.bind(name), native.bind(f"{name}_{index}"))
            return fragment

        ctes.extend(scoped(part) for part in parts)
        results.extend(scoped(expression) + f" AS b{index}_{name}" for name, expression in columns)
    return (
        "WITH "
        + ",".join(ctes)
        + " SELECT "
        + ",".join(results)
        + (" FROM dual" if dialect == "oracle" else "")
    )


@lru_cache(maxsize=5)
def command_row_query(dialect):
    parts, columns = _command_row_parts(dialect)
    return (
        "WITH "
        + ",".join(parts)
        + " SELECT "
        + ",".join(expr + " AS " + name for name, expr in columns)
        + (" FROM dual" if dialect == "oracle" else "")
    )


def acquire_command_batch(connection, selectors, *, dialect):
    if len(selectors) == 1:
        brane, obj = selectors[0]
        return (
            acquire_command_rows(connection, identity=obj.value, brane_id=brane, dialect=dialect),
        )
    _, columns = _command_row_parts(dialect)
    results = []
    for start in range(0, len(selectors), 4):
        group = selectors[start : start + 4]
        values = {
            "command_schema": PERSONAL_INPUT_CONTENT_SCHEMA_ID,
            "command_tool_family": SEQUENTIAL_AGENT_RUN_FUNCTION_TOOL_PRESET_FAMILY,
        }
        for index, (brane, obj) in enumerate(group):
            values.update({f"command_brane_{index}": brane, f"command_identity_{index}": obj.value})
        rows = _read(
            connection, _batch_query(dialect, len(group)), values, dialect=dialect, bound=1
        )
        if len(rows) != 1:
            raise ObjectStoreIntegrityError("Captured command rowset is unavailable.")
        results.extend(
            {name: rows[0][f"b{index}_{name}"] for name, _ in columns}
            for index in range(len(group))
        )
    return tuple(results)


def command_parameters(brane_id, identity):
    return {
        "command_identity": identity,
        "command_brane": brane_id,
        "command_schema": PERSONAL_INPUT_CONTENT_SCHEMA_ID,
        "command_tool_family": SEQUENTIAL_AGENT_RUN_FUNCTION_TOOL_PRESET_FAMILY,
    }


@lru_cache(maxsize=5)
def claim_command_parts(dialect):
    """Add the first queued command's normalized fields to its current inventory."""
    native = _Native(dialect)

    def p(name):
        return 'p."' + name.upper() + '"' if dialect == "oracle" else "p." + name

    candidate = _limit(
        "SELECT p.input_id,p.command_object_id FROM "
        + native.table("conversation_pending_inputs")
        + " p JOIN rel_set_inputs s ON s.input_id=p.input_id WHERE "
        + p("mode")
        + "='queue' AND "
        + p("state")
        + "='pending' ORDER BY "
        + p("position")
        + ",p.input_id",
        1,
        dialect,
    )
    defs, columns = _command_row_parts(dialect)

    def from_candidate(fragment):
        for name, field in (
            ("command_identity", "command_object_id"),
            ("command_brane", "input_id"),
        ):
            fragment = fragment.replace(
                native.bind(name), "(SELECT " + field + " FROM claim_candidate)"
            )
        return fragment

    ctes = ("claim_candidate AS (" + candidate + ")", *(from_candidate(part) for part in defs))
    fields = tuple(from_candidate(express) + " AS " + name for name, express in columns)
    ctes += (
        "claim_command AS (SELECT c.input_id AS claim_id,"
        + ",".join(fields)
        + " FROM claim_candidate c)",
    )
    return ctes, tuple(name for name, _ in columns)


def observed_command_rows(owner, dialect, selectors, read):
    """A checked native input and its decoder can share raw rows until the next mutation."""
    from branespace.data_layer.common.transactions.admission_rows import phase_record_observations
    from branespace.data_layer.common.transactions.observations import fixed_writer_reads_excluded
    from branespace.data_layer.common.transactions.phase import StorageObservationPhase

    transactions = owner._transactions
    phase = getattr(transactions, "_storage_phase", None)
    if (
        type(phase) is not StorageObservationPhase
        or phase.session._connection is not owner._connection
        or phase.scope is not transactions._scope
        or phase.scope is not None
        and not fixed_writer_reads_excluded(phase.session)
    ):
        return read(selectors)
    seen = phase_record_observations(phase)
    if seen is None:
        return read(selectors)
    keys = tuple(("personal_command_rows", dialect, brane, obj) for brane, obj in selectors)
    return seen.read_many(keys, lambda missing: read(tuple((key[2], key[3]) for key in missing)))


def acquire_command_rows(connection, *, identity, brane_id, dialect):
    """Return one raw rowset envelope without authorizing or reconstructing intent."""
    rows = _read(
        connection,
        command_row_query(dialect),
        command_parameters(brane_id, identity),
        dialect=dialect,
        bound=1,
    )
    if len(rows) != 1:
        raise ObjectStoreIntegrityError("Captured command rowset is unavailable.")
    return rows[0]


COMMAND_ROW_PROGRAM = capture_command_implementations(globals())
