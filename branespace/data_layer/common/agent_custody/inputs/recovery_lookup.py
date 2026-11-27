"""Indexed canonical ownership candidates, never a substitute for validation.

A normal three-part ownership relation has one resource key. Every other
shape enters a searchable fallback bucket, so malformed extra resource claims
and duplicates cannot disappear behind the locator. Readers keep their exact
array predicate and unchanged canonical decoder.
"""

from branespace.kernel.domain.governance.identity import RESOURCE_OWNERSHIP_RELATION_TYPE


def expression(dialect):
    kind = RESOURCE_OWNERSHIP_RELATION_TYPE
    if dialect == "sqlite":

        def value(path):
            return f"json_extract(payload_json,'$.{path}')"

        checks = [
            "json_type(payload_json,'$.participants')='array'",
            "json_array_length(payload_json,'$.participants')=3",
            "json_type(payload_json,'$.participants[0].target_id')='text'",
            "length(" + value("participants[0].target_id") + ")=36",
        ]
    elif dialect == "postgresql":

        def value(path):
            if path.startswith("participants["):
                index, field = path[len("participants[") :].split("].")
                return f"(payload_json::jsonb->'participants'->{index}->>'{field}') COLLATE \"C\""
            return f"(payload_json::jsonb->>'{path}') COLLATE \"C\""

        checks = [
            "jsonb_typeof(payload_json::jsonb->'participants')='array'",
            "CASE WHEN jsonb_typeof(payload_json::jsonb->'participants')='array' "
            "THEN jsonb_array_length(payload_json::jsonb->'participants') END=3",
            "jsonb_typeof(payload_json::jsonb->'participants'->0->'target_id')='string'",
            "length(" + value("participants[0].target_id") + ")=36",
        ]
    elif dialect == "oracle":

        def value(path):
            return (
                f"JSON_VALUE(payload_json,'$.{path}.stringOnly()' "
                "RETURNING VARCHAR2(512) NULL ON ERROR)"
            )

        checks = [
            "JSON_EXISTS(payload_json,'$.participants?(@.type() == \"array\" && @.size() == 3)')",
            "LENGTH(" + value("participants[0].target_id") + ")=36",
        ]
    elif dialect == "mysql":

        def value(path):
            return f"(JSON_UNQUOTE(JSON_EXTRACT(payload_json,'$.{path}')) COLLATE utf8mb4_0900_bin)"

        checks = [
            "JSON_TYPE(JSON_EXTRACT(payload_json,'$.participants'))='ARRAY'",
            "JSON_LENGTH(JSON_EXTRACT(payload_json,'$.participants'))=3",
            "JSON_TYPE(JSON_EXTRACT(payload_json,'$.participants[0].target_id'))='STRING'",
            "CHAR_LENGTH(" + value("participants[0].target_id") + ")=36",
        ]
    elif dialect == "sqlserver":

        def value(path):
            parent, separator, key = path.rpartition(".")
            parent = "$." + parent if separator else "$"
            key = key if separator else path
            # Use the same typed scalar as the exact predicate. JSON_VALUE
            # alone could conceal ambiguous duplicate member names.
            return (
                f"([__core__].core_json_scalar(payload_json,N'{parent}',N'{key}',N'1') "
                "COLLATE Latin1_General_100_BIN2_UTF8)"
            )

        # Exact reconstruction proves there are precisely three array members.
        # Other whitespace layouts safely use the fallback; this requires no
        # additional JSON cardinality function in the computed column.
        array = "CONVERT(varbinary(max),JSON_QUERY(payload_json,N'$.participants'))"
        members = [f"JSON_QUERY(payload_json,N'$.participants[{n}]')" for n in range(3)]
        forms = [
            "CONVERT(varbinary(max),N'['+" + ("+N'" + separator + "'+").join(members) + "+N']')"
            for separator in (",", ", ")
        ]
        checks = [
            "(" + " OR ".join(array + "=" + form for form in forms) + ")",
            "DATALENGTH(" + value("participants[0].target_id") + ")=72",
        ]
    else:
        raise ValueError("Unknown recovery lookup dialect.")
    checks.extend(
        value(f"participants[{n}].role") + "='" + role + "'"
        for n, role in enumerate(("resource", "owner", "space"))
    )
    selected = (
        "CASE WHEN "
        + value("relation_type")
        + "='"
        + kind
        + "' THEN CASE WHEN "
        + " AND ".join(checks)
        + " THEN "
        + value("participants[0].target_id")
        + " ELSE '?' END END"
    )
    if dialect == "oracle":
        selected = (
            "CASE WHEN payload_json IS JSON WITH UNIQUE KEYS THEN " + selected + " ELSE '?' END"
        )
    return "CASE WHEN event_type='kernel.relation.created' THEN " + selected + " END"


def locator(dialect):
    if dialect in {"mysql", "sqlserver"}:
        return "ownership_resource_candidate"
    return "(" + expression(dialect) + ")"
