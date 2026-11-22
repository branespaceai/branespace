"""Typed text selectors for native canonical event payloads."""


def event_text(dialect, field, *, value="payload_json"):
    """Read a string field without narrowing it to a UUID or coercing other types."""
    if dialect == "sqlite":
        return f"CASE WHEN json_type({value},'$.{field}')='text' THEN json_extract({value},'$.{field}') END"
    if dialect == "postgresql":
        return f"CASE WHEN jsonb_typeof({value}::jsonb->'{field}')='string' THEN {value}::jsonb->>'{field}' END"
    if dialect == "mysql":
        return (
            f"CASE WHEN JSON_TYPE(JSON_EXTRACT({value},'$.{field}')) "
            f"COLLATE utf8mb4_0900_bin='STRING' THEN JSON_UNQUOTE(JSON_EXTRACT({value},'$.{field}')) "
            "COLLATE utf8mb4_0900_bin END"
        )
    if dialect == "oracle":
        return (
            f'CASE WHEN JSON_EXISTS({value}, \'$?(@.{field}.type() == "string")\') THEN '
            f"JSON_VALUE({value},'$.{field}' RETURNING VARCHAR2(4000) NULL ON ERROR) END"
        )
    if dialect == "sqlserver":
        return (
            f"CASE WHEN [__core__].core_json_type({value},N'$',N'{field}')=1 "
            f"THEN [__core__].core_json_scalar({value},N'$',N'{field}',N'1') END"
        )
    raise ValueError("Unknown event storage dialect.")
