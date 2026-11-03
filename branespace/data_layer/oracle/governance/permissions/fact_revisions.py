"""Exact native full-CLOB dependency heads for retained canonical identity and scoped grant facts."""

from branespace.kernel.domain.governance.scoped_permissions import ScopedPermissionGrant

GRANT_KEYS = (
    "caller_plugin_id",
    "capability_name",
    "risk_class",
    "authority_scope_schema_id",
    "authority_scope_digest",
)


def fact_revision_query_parts(*, identity=False, grant=None):
    if type(identity) is not bool or (
        grant is not None and type(grant) is not ScopedPermissionGrant
    ):
        raise ValueError("Fact revision selectors are invalid.")
    if not identity and grant is None:
        raise ValueError("Fact revision selectors are empty.")
    ctes, keys, columns, joins, parameters = [], [], [], [], {}
    if identity:
        ctes.append(
            "retention_identity_head AS (SELECT revision FROM local_identity_fact_state "
            "WHERE singleton=1)"
        )
        keys.append(
            "SELECT 'retention_identity' AS record_role,'1' AS record_key,NULL AS record_position FROM dual"
        )
        columns.append("retention_identity.revision AS retention_identity_revision")
        joins.append(
            "LEFT JOIN retention_identity_head retention_identity "
            "ON k.record_role='retention_identity'"
        )
    if grant is not None:
        parameters.update(
            {
                "retention_grant_" + name: (
                    grant.risk_class.value if name == "risk_class" else getattr(grant, name)
                )
                for name in GRANT_KEYS
            }
        )
        ctes.extend(
            (
                "retention_grant_head AS (SELECT * FROM scoped_grant_fact_state WHERE "
                + "coordinate_key=scoped_fact_coordinate("
                + ",".join(":retention_grant_" + name for name in GRANT_KEYS)
                + "))",
                "retention_invalid_head AS (SELECT revision FROM scoped_grant_invalid_state "
                "WHERE singleton=1)",
            )
        )
        keys.append(
            "SELECT 'retention_grant' AS record_role,'1' AS record_key,NULL AS record_position FROM dual"
        )
        columns.extend(
            (
                "retention_grant.revision AS retention_grant_revision",
                "retention_invalid.revision AS retention_invalid_revision",
                *("retention_grant." + name + " AS retention_grant_" + name for name in GRANT_KEYS),
            )
        )
        joins.extend(
            (
                "LEFT JOIN retention_grant_head retention_grant ON k.record_role='retention_grant'",
                "LEFT JOIN retention_invalid_head retention_invalid ON k.record_role='retention_grant'",
            )
        )
    return ctes, keys, columns, joins, parameters
