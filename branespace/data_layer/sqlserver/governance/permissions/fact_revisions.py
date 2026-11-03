"""Fixed protected revision evidence for retained canonical identity/grant facts."""

from branespace.kernel.domain.governance.scoped_permissions import ScopedPermissionGrant

_KEYS = (
    "caller_plugin_id",
    "capability_name",
    "risk_class",
    "authority_scope_schema_id",
    "authority_scope_digest",
)

# Migration0028 owns this private native index. Full returned selector bytes
# remain authority evidence; the digest selects candidates only.
_COORDINATE = (
    "[__core__].core_scoped_grant_coordinate("
    + ",".join("%(retention_grant_" + name + ")s" for name in _KEYS)
    + ")"
)


def fact_revision_query_parts(*, identity=False, grant=None):
    """Return only the closed identity/grant head roles requested by this reader."""
    if type(identity) is not bool or (
        grant is not None and type(grant) is not ScopedPermissionGrant
    ):
        raise TypeError("Retained fact selectors are invalid.")
    if not identity and grant is None:
        raise ValueError("Retained fact selectors are empty.")
    ctes, keys, columns, joins, parameters = [], [], [], [], {}
    if identity:
        ctes.append(
            "retention_identity_head AS (SELECT TOP (2) revision FROM local_identity_fact_state "
            "WHERE singleton=1)"
        )
        keys.append(
            "SELECT 'retention_identity' AS record_role,'1' AS record_key,"
            "CAST(NULL AS bigint) AS record_position"
        )
        columns.append("retention_identity_head.revision AS retention_identity_revision")
        joins.append(
            "LEFT JOIN retention_identity_head ON k.record_role='retention_identity' "
            "AND k.record_key='1' AND k.record_position IS NULL"
        )
    if grant is not None:
        ctes.extend(
            (
                "retention_grant_head AS (SELECT TOP (2) "
                + ",".join(_KEYS)
                + ",revision FROM scoped_grant_fact_state WHERE coordinate_key="
                + _COORDINATE
                + ")",
                "retention_invalid_head AS (SELECT TOP (2) revision FROM scoped_grant_invalid_state "
                "WHERE singleton=1)",
            )
        )
        keys.append(
            "SELECT 'retention_grant' AS record_role,'1' AS record_key,"
            "CAST(NULL AS bigint) AS record_position"
        )
        columns.extend(f"retention_grant_head.{name} AS retention_grant_{name}" for name in _KEYS)
        columns.extend(
            (
                "retention_grant_head.revision AS retention_grant_revision",
                "retention_invalid_head.revision AS retention_invalid_revision",
            )
        )
        joins.extend(
            "LEFT JOIN " + name + " ON k.record_role='retention_grant' "
            "AND k.record_key='1' AND k.record_position IS NULL"
            for name in ("retention_grant_head", "retention_invalid_head")
        )
        parameters.update(
            (
                "retention_grant_" + name,
                grant.risk_class.value if name == "risk_class" else getattr(grant, name),
            )
            for name in _KEYS
        )
    return tuple(ctes), tuple(keys), tuple(columns), tuple(joins), parameters
