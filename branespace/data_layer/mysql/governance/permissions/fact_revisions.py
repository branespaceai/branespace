"""Fixed private identity/grant head witnesses for one caller-owned snapshot."""

from branespace.kernel.domain.governance.scoped_permissions import ScopedPermissionGrant

_FIELDS = (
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
        raise TypeError("Fact revision selectors are invalid.")
    if not identity and grant is None:
        raise ValueError("A fact revision selector is required.")
    ctes, keys, columns, joins, parameters = [], [], [], [], {}
    if identity:
        ctes.append(
            "retention_identity_head AS (SELECT revision FROM local_identity_fact_state WHERE singleton=1)"
        )
        keys.append(
            "SELECT 'retention_identity' AS record_role,'1' AS record_key,NULL AS record_position"
        )
        columns.append("retention_identity_head.revision AS retention_identity_revision")
        joins.append("LEFT JOIN retention_identity_head ON k.record_role='retention_identity'")
    if grant is not None:
        values = {name: getattr(grant, name) for name in _FIELDS}
        values["risk_class"] = grant.risk_class.value
        parameters = {"retention_grant_" + name: value for name, value in values.items()}
        bindings = tuple("%(retention_grant_" + name + ")s" for name in _FIELDS)
        # UTF-8 byte lengths make the five arbitrary strings unambiguous. This
        # exact expression is also used by the protected source triggers/backfill.
        coordinate = (
            "UNHEX(SHA2(CONCAT("
            + ",".join(f"OCTET_LENGTH({value}),':',{value}" for value in bindings)
            + "),256))"
        )
        ctes.extend(
            (
                "retention_grant_head AS (SELECT "
                + ",".join(_FIELDS)
                + ",revision FROM scoped_grant_fact_state WHERE coordinate_key="
                + coordinate
                + ")",
                "retention_invalid_head AS (SELECT revision FROM scoped_grant_invalid_state WHERE singleton=1)",
            )
        )
        keys.append(
            "SELECT 'retention_grant' AS record_role,'1' AS record_key,NULL AS record_position"
        )
        columns.extend(
            (
                "retention_grant_head.revision AS retention_grant_revision",
                "retention_invalid_head.revision AS retention_invalid_revision",
                *(
                    "retention_grant_head." + name + " AS retention_grant_" + name
                    for name in _FIELDS
                ),
            )
        )
        joins.extend(
            (
                "LEFT JOIN retention_grant_head ON k.record_role='retention_grant'",
                "LEFT JOIN retention_invalid_head ON k.record_role='retention_grant'",
            )
        )
    return tuple(ctes), tuple(keys), tuple(columns), tuple(joins), parameters
