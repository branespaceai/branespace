"""Closed selectors for canonical context-operation candidate acquisition."""

from branespace.kernel.domain.model_context.budgets import ModelContextTarget
from branespace.kernel.domain.substrate.events import require_non_empty


def context_operation_parameters(
    *,
    conversation_id,
    model_target,
    compaction_provider_id,
    compaction_revision,
    profile_revision,
    before_sequence=None,
    limit=100,
    prefer_summary_candidates=False,
):
    if type(prefer_summary_candidates) is not bool:
        raise ValueError("context summary selector is invalid")
    if type(model_target) is not ModelContextTarget:
        raise ValueError("context model target is invalid")
    if type(limit) is not int or not 1 <= limit <= 100:
        raise ValueError("context candidate limit is invalid")
    if before_sequence is not None and (
        type(before_sequence) is not int or not 1 <= before_sequence < 2**63
    ):
        raise ValueError("context candidate cursor is invalid")
    if compaction_revision is not None:
        require_non_empty("compaction_revision", compaction_revision)
    return {
        "context_conversation": require_non_empty("conversation_id", conversation_id),
        "context_provider": model_target.provider_id,
        "context_connection": model_target.connection_id,
        "context_model": model_target.model_id,
        "context_revision": model_target.revision,
        "context_compactor": require_non_empty("compaction_provider_id", compaction_provider_id),
        "context_compaction_revision": compaction_revision,
        "selected_profile_revision": require_non_empty("profile_revision", profile_revision),
        "context_before": before_sequence,
        "context_limit": limit,
        "context_summaries": prefer_summary_candidates,
    }


ORACLE_SUMMARY_LOOKUP = """CASE WHEN event_type='kernel.context.unit.recorded'
AND (payload_json IS NOT JSON WITH UNIQUE KEYS OR
NOT JSON_EXISTS(payload_json, '$?(@.summary_id.type() == "null")'))
THEN CASE WHEN payload_json IS JSON WITH UNIQUE KEYS
THEN COALESCE(JSON_VALUE(payload_json, '$.operation_id.stringOnly()'
RETURNING VARCHAR2(512) NULL ON ERROR), '?') ELSE '?' END END"""


def summary_candidate_predicate(dialect):
    """Candidate metadata only; canonical generation/source validation stays live.

    Missing or malformed summary identities stay visible. Duplicate JSON keys
    must not hide a summary or a competing operation identity. Oracle's sparse
    locator retains an ambiguity/oversize bucket before its full comparison.
    """
    outer, unit = "context_operation.payload_json", "summary_unit.payload_json"
    kind = "summary_unit.event_type='kernel.context.unit.recorded'"
    if dialect == "sqlite":
        unknown = f"json_type({outer}, '$.operation_id') IS NOT 'text' OR json_extract({outer}, '$.operation_id')=''"
        unknown += f" OR json_type({outer}, '$.compaction_revision') IS NULL"
        # The append-maintained locator includes every operation key, including
        # duplicates, and missing/malformed summary identities. It is candidate
        # metadata only; generation readback still validates canonical events.
        legacy = (
            f"(context_operation.source!='kernel.context' OR ({unknown}) OR "
            f"EXISTS (SELECT 1 FROM json_each({outer}) o "
            "JOIN context_summary_candidates c ON c.operation_id=o.value COLLATE BINARY "
            "WHERE o.key='operation_id' AND o.type='text'))"
        )
        return "(" + legacy + " OR " + _published_summaries(dialect) + ")"
    elif dialect == "oracle":
        unknown = (
            f"{outer} IS NOT JSON WITH UNIQUE KEYS OR "
            f"JSON_VALUE({outer}, '$.operation_id.stringOnly()' "
            "RETURNING VARCHAR2(512) NULL ON ERROR) IS NULL OR "
            f"NOT JSON_EXISTS({outer}, '$.compaction_revision')"
        )
        lookup = ORACLE_SUMMARY_LOOKUP.replace("event_type", "summary_unit.event_type").replace(
            "payload_json", unit
        )
        outer_scalar = f"JSON_VALUE({outer}, '$.operation_id' RETURNING CLOB NULL ON ERROR)"
        match = (
            f"({lookup}) IN (COALESCE(JSON_VALUE({outer}, '$.operation_id.stringOnly()' "
            f"RETURNING VARCHAR2(512) NULL ON ERROR), '?'), '?') AND "
            f"({unit} IS NOT JSON WITH UNIQUE KEYS OR (JSON_EXISTS({unit}, "
            "'$?(@.operation_id.type() == \"string\")') AND DBMS_LOB.COMPARE("
            f"JSON_VALUE({unit}, '$.operation_id' RETURNING CLOB NULL ON ERROR), {outer_scalar})=0))"
        )
        summary = (
            f"{unit} IS NOT JSON WITH UNIQUE KEYS OR "
            f"NOT JSON_EXISTS({unit}, '$?(@.summary_id.type() == \"null\")')"
        )
    elif dialect in {"postgresql", "mysql", "sqlserver"}:
        from branespace.data_layer.common.agent_custody.turns.graph import _Native

        native = _Native(dialect)
        operation = native.identity("operation_id").replace("e.payload_json", outer)
        match = (
            native.match("operation_id", value=operation)
            .replace("e.payload_json", unit)
            .replace("e.correlation_", "summary_unit.correlation_")
        )
        # Native scalar extraction can normalize duplicate operation names.
        # Keep ambiguous raw records, just as Oracle's ambiguity bucket does.
        match = "(" + match + ") OR " + _uncertain_field(unit, "operation_id", "string", dialect)
        unknown = (
            _uncertain_field(outer, "operation_id", "string", dialect)
            + " OR "
            + _uncertain_field(outer, "compaction_revision", "present", dialect)
        )
        summary = _uncertain_field(unit, "summary_id", "null", dialect)
    else:
        raise ValueError("context summary dialect is unavailable")
    legacy = (
        f"(context_operation.source!='kernel.context' OR ({unknown}) OR "
        f"EXISTS (SELECT 1 FROM events summary_unit WHERE {kind} AND ({match}) AND ({summary})))"
    )
    return "(" + legacy + " OR " + _published_summaries(dialect) + ")"


def _published_summaries(dialect):
    from branespace.data_layer.common.agent_custody.turns.graph import _Native

    native = _Native(dialect)
    operation = native.identity("operation_id").replace(
        "e.payload_json", "context_operation.payload_json"
    )
    match = native.match("operation_id", value=operation)
    if dialect in {"postgresql", "mysql", "sqlserver"}:
        match = (
            "("
            + match
            + ") OR "
            + _uncertain_field("e.payload_json", "operation_id", "string", dialect)
        )
    if dialect == "sqlite":
        modern = (
            "json_type(e.payload_json,'$.record') IS NOT NULL OR "
            "json_type(e.payload_json,'$.has_summary_units') IS NOT NULL"
        )
        ambiguous = (
            "EXISTS (SELECT 1 FROM json_each(e.payload_json) GROUP BY key HAVING COUNT(*)>1)"
        )
        summary = (
            "json_type(e.payload_json,'$.has_summary_units') IS NOT 'false' OR "
            "(SELECT COUNT(*) FROM json_each(e.payload_json) WHERE key='has_summary_units')<>1"
        )
    elif dialect in {"postgresql", "mysql", "sqlserver"}:
        if dialect == "postgresql":
            modern = (
                "EXISTS (SELECT 1 FROM json_each(e.payload_json::json) v "
                "WHERE v.key IN ('record','has_summary_units'))"
            )
        elif dialect == "mysql":
            modern = "JSON_CONTAINS_PATH(e.payload_json,'one','$.record','$.has_summary_units')=1"
        else:
            modern = (
                "EXISTS (SELECT 1 FROM OPENJSON(e.payload_json) v "
                "WHERE v.[key] IN (N'record',N'has_summary_units'))"
            )
        ambiguous = _uncertain_field("e.payload_json", "operation_id", "string", dialect)
        summary = _uncertain_field("e.payload_json", "has_summary_units", "false", dialect)
    else:
        modern = "JSON_EXISTS(e.payload_json,'$.record') OR JSON_EXISTS(e.payload_json,'$.has_summary_units')"
        ambiguous = "e.payload_json IS NOT JSON WITH UNIQUE KEYS"
        summary = (
            "e.payload_json IS NOT JSON WITH UNIQUE KEYS OR NOT JSON_EXISTS(e.payload_json, "
            "'$?(@.has_summary_units.type() == \"boolean\" && @.has_summary_units == false)')"
        )
    # Legacy full publications express summary membership in unit events above.
    # Only modern change records carry the membership flag; its absence on an
    # old publication must not reopen every earlier generation. Ambiguous or
    # foreign canonical evidence remains a candidate for ordinary validation.
    summary = f"e.source!='kernel.context' OR ({ambiguous}) OR (({modern}) AND ({summary}))"
    return (
        "EXISTS (SELECT 1 FROM events e WHERE e.event_type='kernel.context.generation.published' "
        "AND (" + match + ") AND (" + summary + "))"
    )


def _uncertain_field(document, field, expected, dialect):
    """Only one exact native JSON value permits omission; ambiguity stays visible."""
    if dialect == "postgresql":
        kind = "boolean" if expected == "false" else expected
        test = "1=1" if expected == "present" else f"json_typeof(v.value)='{kind}'"
        if expected == "false":
            test += " AND v.value::text='false'"
        count = f"(SELECT COUNT(*) FROM json_each({document}::json) v WHERE v.key='{field}')"
        exact = (
            f"(SELECT COUNT(*) FROM json_each({document}::json) v WHERE v.key='{field}' AND {test})"
        )
    elif dialect == "mysql":
        # Runtime accounts cannot execute the trigger owner's JSON scanner.
        # Raw repeated names or Unicode escapes conservatively retain a
        # candidate; the canonical decoder still decides its validity.
        token = '"' + field + '"'
        count = (
            f"((OCTET_LENGTH({document})-OCTET_LENGTH(REPLACE({document},'{token}','')))"
            f"/{len(token)})"
        )
        kind = "BOOLEAN" if expected == "false" else expected.upper()
        value = f"JSON_EXTRACT({document},'$.{field}')"
        test = (
            f"JSON_CONTAINS_PATH({document},'one','$.{field}')=1"
            if expected == "present"
            else (f"JSON_TYPE({value}) COLLATE utf8mb4_0900_bin='{kind}'")
        )
        if expected == "false":
            test += f" AND JSON_UNQUOTE({value}) COLLATE utf8mb4_0900_bin='false'"
        exact = "(CASE WHEN " + test + " THEN 1 ELSE 0 END)"
        return f"(LOCATE(CONCAT(CHAR(92),'u'),{document})>0 OR {count}<>1 OR {exact}<>1)"
    else:
        kind = {"null": 0, "string": 1, "false": 3, "present": -1}[expected]
        test = ("1=1" if expected == "present" else f"v.[type]={kind}") + (
            " AND v.[value]=N'false'" if expected == "false" else ""
        )
        count = (
            f"(SELECT COUNT(*) FROM OPENJSON({document}) v WHERE v.[key]=N'{field}' "
            f"AND DATALENGTH(v.[key])={2 * len(field)})"
        )
        exact = (
            f"(SELECT COUNT(*) FROM OPENJSON({document}) v WHERE v.[key]=N'{field}' "
            f"AND DATALENGTH(v.[key])={2 * len(field)} AND {test})"
        )
    return f"({count}<>1 OR {exact}<>1)"
