"""One positive exemption shared by native runtime fences and suffix readers."""

from functools import lru_cache

from branespace.kernel.domain.extensions.plugins import (
    PLUGIN_ACTIVATION_SUCCEEDED_EVENT_TYPE,
    PLUGIN_EVENT_SOURCE,
)
from branespace.kernel.domain.extensions.preparation_changes import SKILL_LIFECYCLE_EVENTS


@lru_cache
def runtime_event_guard(dialect):
    """Only the lifecycle writer can annotate a successful managed transition.

    A missing field (SQL NULL), mismatched activation digest, or unknown event
    must still invalidate the publication. All literals are kernel constants.
    """
    scalar = {
        "sqlite": "json_extract(payload_json,'$.{}')",
        "postgresql": "(payload_json::jsonb->>'{}')",
        "mysql": "(JSON_UNQUOTE(JSON_EXTRACT(payload_json,'$.{}')) COLLATE utf8mb4_0900_bin)",
        "oracle": "JSON_VALUE(payload_json,'$.{}')",
        "sqlserver": "JSON_VALUE(payload_json,'$.{}')",
    }[dialect]
    digest = scalar.format("managed_skill_manifest_digest")
    plugin = scalar.format("plugin_id")
    manifest = scalar.format("manifest_digest")

    def token(field, prefix, digits):
        size = len(prefix) + digits
        if dialect == "sqlite":
            return (
                f"length(CAST({field} AS BLOB))={size} AND {field} GLOB '{prefix}"
                + "[0-9a-f]" * digits
                + "'"
            )
        if dialect == "sqlserver":
            return (
                f"DATALENGTH({field})={2 * size} AND {field} LIKE N'{prefix}"
                + "[0-9a-f]" * digits
                + "'"
            )
        pattern = f"^{prefix.replace('.', '[.]')}[0-9a-f]{{{digits}}}$"
        if dialect == "postgresql":
            return f"{field} ~ '{pattern}'"
        return f"LENGTH({field})={size} AND REGEXP_LIKE({field},'{pattern}','c')"

    # SQL Server pads even binary string equality with spaces. Require exact
    # NVARCHAR byte lengths for both pins and reject padded canonical kinds.
    canonical = ""
    if dialect == "sqlserver":
        canonical = (
            " AND DATALENGTH(source)=DATALENGTH(RTRIM(source))"
            " AND DATALENGTH(event_type)=DATALENGTH(RTRIM(event_type))"
        )
        manifest = f"CONVERT(varbinary(max),{manifest})"
        activation_digest = f"CONVERT(varbinary(max),{digest})"
    else:
        activation_digest = digest
    eligible = ",".join(f"'{kind}'" for kind in sorted(SKILL_LIFECYCLE_EVENTS))
    return (
        f" AND CASE WHEN source='{PLUGIN_EVENT_SOURCE}' AND event_type IN ({eligible}){canonical}"
        f" AND {token(plugin, 'local.skills.s', 32)} AND {token(digest, 'sha256:', 64)}"
        f" AND (event_type<>'{PLUGIN_ACTIVATION_SUCCEEDED_EVENT_TYPE}' OR {manifest}={activation_digest})"
        " THEN 0 ELSE 1 END=1 "
    )
