"""Set predicates for selected catalog definitions, over canonical event payloads.

The selected set is bounded by the catalog contract. Nothing is cached and no
per-definition query is issued. Original/readiness/conflicting journals are
still replayed by their native stores; this predicate only finds conflicts.
"""

import json


def _rows(dialect, source):
    """Return ordinal, exact ASCII digest and strict inventory-member shape."""
    if dialect == "sqlite":
        return (
            "SELECT CAST(i.key AS INTEGER)+1 AS ordinal,i.value COLLATE BINARY AS digest,"
            "CASE WHEN i.type='text' AND length(i.value)=71 AND length(CAST(i.value AS BLOB))=71 "
            "AND substr(i.value,1,7)='sha256:' AND substr(i.value,8) NOT GLOB '*[^0-9a-f]*' "
            f"THEN 1 ELSE 0 END AS valid FROM json_each({source}) i"
        )
    if dialect == "postgresql":
        return (
            "SELECT i.ordinal,(i.item#>>'{}') COLLATE \"C\" AS digest,"
            "CASE WHEN jsonb_typeof(i.item)='string' AND octet_length(i.item#>>'{}')=71 AND "
            "(i.item#>>'{}') ~ '^sha256:[0-9a-f]{64}$' THEN 1 ELSE 0 END AS valid "
            f"FROM jsonb_array_elements({source}) WITH ORDINALITY AS i(item,ordinal)"
        )
    if dialect == "mysql":
        item = f"JSON_EXTRACT({source},CONCAT('$[',i.ordinal-1,']'))"
        return (
            "SELECT i.ordinal,i.digest COLLATE utf8mb4_0900_bin AS digest,"
            f"CASE WHEN JSON_TYPE({item}) COLLATE utf8mb4_0900_bin='STRING' AND OCTET_LENGTH(i.digest)=71 AND "
            "REGEXP_LIKE(i.digest COLLATE utf8mb4_0900_bin,'^sha256:[0-9a-f]{64}$','c') "
            "THEN 1 ELSE 0 END AS valid "
            f"FROM JSON_TABLE({source},'$[*]' COLUMNS(ordinal FOR ORDINALITY,"
            "digest VARCHAR(284) PATH '$' NULL ON ERROR)) i"
        )
    if dialect == "oracle":
        return (
            "SELECT i.ordinal,i.digest,CASE WHEN LENGTHB(i.digest)=71 AND "
            "REGEXP_LIKE(i.digest,'^sha256:[0-9a-f]{64}$','c') THEN 1 ELSE 0 END AS valid "
            f"FROM JSON_TABLE({source},'$[*]' COLUMNS(ordinal FOR ORDINALITY,"
            "digest VARCHAR2(284) PATH '$.stringOnly()' NULL ON ERROR)) i"
        )
    if dialect == "sqlserver":
        return (
            "SELECT CONVERT(int,i.[key])+1 AS ordinal,i.value COLLATE Latin1_General_100_BIN2_UTF8 AS digest,"
            "CASE WHEN i.type=1 AND DATALENGTH(i.value)=142 "
            "AND LEFT(i.value,7) COLLATE Latin1_General_100_BIN2_UTF8='sha256:' "
            "AND SUBSTRING(i.value,8,64) COLLATE Latin1_General_100_BIN2_UTF8 NOT LIKE '%[^0-9a-f]%' "
            f"THEN 1 ELSE 0 END AS valid FROM OPENJSON({source}) i"
        )
    raise ValueError("Unknown catalog storage dialect.")


def _inventory(dialect):
    payload = "later.payload_json"
    if dialect == "sqlite":
        return (f"json_extract({payload},'$.tool_definition_digests')",
                f"json_type({payload},'$.tool_definition_digests')='array'",
                f"json_type({payload},'$.accepted_count')='integer'",
                f"json_extract({payload},'$.accepted_count')")
    if dialect == "postgresql":
        return (f"{payload}::jsonb->'tool_definition_digests'",
                f"jsonb_typeof({payload}::jsonb->'tool_definition_digests')='array'",
                f"({payload}::jsonb->'accepted_count')::text ~ '^(0|[1-9][0-9]{{0,2}})$'",
                f"({payload}::jsonb->>'accepted_count')::integer")
    if dialect == "mysql":
        return (f"JSON_EXTRACT({payload},'$.tool_definition_digests')",
                f"JSON_TYPE(JSON_EXTRACT({payload},'$.tool_definition_digests')) COLLATE utf8mb4_0900_bin='ARRAY'",
                f"JSON_TYPE(JSON_EXTRACT({payload},'$.accepted_count')) COLLATE utf8mb4_0900_bin='INTEGER'",
                f"JSON_EXTRACT({payload},'$.accepted_count')")
    if dialect == "oracle":
        return (f"JSON_QUERY({payload},'$.tool_definition_digests' RETURNING CLOB)",
                f"JSON_EXISTS({payload},'$.tool_definition_digests?(@.type() == \"array\")')",
                (f"REGEXP_LIKE(JSON_QUERY({payload},'$.accepted_count' WITH WRAPPER),"
                 "'^\\[(0|[1-9][0-9]{0,2})\\]$','c')"),
                f"JSON_VALUE({payload},'$.accepted_count.numberOnly()' RETURNING NUMBER)")
    return (f"JSON_QUERY({payload},'$.tool_definition_digests')",
            f"LEFT(LTRIM(JSON_QUERY({payload},'$.tool_definition_digests')),1)='['",
            (f"EXISTS (SELECT 1 FROM OPENJSON({payload}) v WHERE v.[key]='accepted_count' AND v.type=2 "
             "AND v.value=CONVERT(varchar(4),TRY_CONVERT(int,v.value)))"),
            f"TRY_CONVERT(int,JSON_VALUE({payload},'$.accepted_count'))")


def _version(dialect, value):
    payload = "later.payload_json"
    if dialect == "sqlite":
        return (f"json_type({payload},'$.schema_version')='integer' "
                f"AND json_extract({payload},'$.schema_version')={value}")
    if dialect == "postgresql":
        return f"({payload}::jsonb->'schema_version')::text='{value}'"
    if dialect == "mysql":
        return (f"JSON_TYPE(JSON_EXTRACT({payload},'$.schema_version')) COLLATE utf8mb4_0900_bin='INTEGER' "
                f"AND JSON_EXTRACT({payload},'$.schema_version')={value}")
    if dialect == "oracle":
        return f"JSON_QUERY({payload},'$.schema_version' WITH WRAPPER)='[{value}]'"
    return (f"EXISTS (SELECT 1 FROM OPENJSON({payload}) v WHERE v.[key]='schema_version' "
            f"AND v.type=2 AND v.value='{value}')")


def selected_currentness_query(query, parameters, *, selected_definitions, dialect):
    """Add one bounded selected-set predicate to the existing lineage query."""
    if selected_definitions is None:
        return query, parameters
    parameters = dict(parameters) if isinstance(parameters, dict) else {
        str(index): value for index, value in enumerate(parameters, 1)
    }
    parameters["sc_selected"] = json.dumps(
        sorted({digest for _, digest in selected_definitions}), separators=(",", ":"),
    )
    bind = ":sc_selected" if dialect in {"sqlite", "oracle"} else "%(sc_selected)s"
    if dialect == "oracle" and len(parameters["sc_selected"]) > 4000:
        # The finite 128-hash set can exceed an ordinary SQL VARCHAR2 bind.
        # Compose it from short value binds without opening temporary LOBs.
        encoded = parameters.pop("sc_selected")
        names = []
        for offset in range(0, len(encoded), 4000):
            name = f"sc_selected_{len(names)}"
            parameters[name] = encoded[offset:offset + 4000]
            names.append(":" + name)
        bind = "TO_CLOB(" + names[0] + ")" + "".join("||" + name for name in names[1:])
    source, array, count_type, count = _inventory(dialect)
    expected = _rows(dialect, bind + ("::jsonb" if dialect == "postgresql" else ""))
    actual = _rows(dialect, source)
    valid = (
        f"{_version(dialect, 2)} AND {array} AND {count_type} AND {count} BETWEEN 0 AND 128 "
        f"AND (SELECT count(*) FROM ({actual}) ci)={count} "
        f"AND NOT EXISTS (SELECT 1 FROM (SELECT ci.*,LAG(digest) OVER (ORDER BY ordinal) AS previous_digest "
        f"FROM ({actual}) ci) ordered_inventory WHERE valid=0 OR previous_digest>=digest) "
        f"AND NOT EXISTS (SELECT 1 FROM ({expected}) selected_inventory WHERE NOT EXISTS "
        f"(SELECT 1 FROM ({actual}) observed_inventory WHERE observed_inventory.digest=selected_inventory.digest))"
    )
    marker = "ORDER BY later.sequence"
    # Each owner's existing query has one first-conflict ORDER BY. Keep its
    # exact source/client/connection joins, seek predicates and row bound.
    if query.count(marker) != 1:
        raise ValueError("Catalog currentness query is not the pinned shape.")
    order = query.index(marker)
    start = query.rfind("AND coalesce", 0, order)
    if start < 0:
        raise ValueError("Catalog currentness digest predicate is not the pinned shape.")
    whole_catalog_changed = query[start + 4:order].strip()
    predicate = (f"AND (CASE WHEN ({_version(dialect, 1)}) AND NOT ({whole_catalog_changed}) THEN 0 "
                 f"WHEN {valid} THEN 0 ELSE 1 END)=1 ")
    return query[:start] + predicate + query[order:], parameters
