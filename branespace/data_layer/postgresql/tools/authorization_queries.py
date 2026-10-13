"""One maintenance attempt under the existing authorization writer and exact scoped grant."""

from branespace.data_layer.postgresql.governance.composition.reads import decode as decode_json
from branespace.data_layer.postgresql.governance.permissions.scoped import (
    PostgreSQLScopedPermissionGrantStore,
)
from branespace.kernel.domain.governance.scoped_permissions import (
    SCOPED_PERMISSION_EVENT_SOURCE,
    SCOPED_PERMISSION_GRANTED_EVENT_TYPE,
    SCOPED_PERMISSION_REVOKED_EVENT_TYPE,
)
from branespace.kernel.ports.external_authorizations.ceremonies import AuthorizationCeremonyConflict
from branespace.plugin_api.contracts.connection_authorization_oauth_v1._authorization.refresh import (
    refresh_grant_key,
)


def require_refresh_grant(
    database, transactions, *, authority, revision=None, before_sequence=None
):
    """Dispatch uses the live registry; replay joins the actual canonical prefix."""
    key = refresh_grant_key(authority)
    if before_sequence is None:
        grant, observed = PostgreSQLScopedPermissionGrantStore(
            database, transactions
        ).get_current_with_event_revision(**key)
        if (
            grant is None
            or grant.status.value != "active"
            or grant.authority_scope != authority
            or (revision is not None and observed != revision)
        ):
            raise AuthorizationCeremonyConflict
        return observed
    row = database.execute(
        "SELECT sequence, event_type, source, payload_json FROM events WHERE sequence < %s "
        "AND event_type IN (%s, %s) AND (payload_json::jsonb->>'caller_plugin_id') COLLATE \"C\" = %s "
        "AND (payload_json::jsonb->>'capability_name') COLLATE \"C\" = %s "
        "AND (payload_json::jsonb->>'risk_class') COLLATE \"C\" = %s "
        "AND (payload_json::jsonb->>'authority_scope_schema_id') COLLATE \"C\" = %s "
        "AND (payload_json::jsonb->>'authority_scope_digest') COLLATE \"C\" = %s "
        "ORDER BY sequence DESC LIMIT 1",
        (
            before_sequence,
            SCOPED_PERMISSION_GRANTED_EVENT_TYPE,
            SCOPED_PERMISSION_REVOKED_EVENT_TYPE,
            *(
                key[k]
                for k in (
                    "caller_plugin_id",
                    "capability_name",
                    "risk_class",
                    "authority_scope_schema_id",
                    "authority_scope_digest",
                )
            ),
        ),
    ).fetchone()
    if (
        row is None
        or row["sequence"] != revision
        or row["event_type"] != SCOPED_PERMISSION_GRANTED_EVENT_TYPE
        or row["source"] != SCOPED_PERMISSION_EVENT_SOURCE
        or decode_json(row["payload_json"]) != dict(key, authority_scope=authority)
    ):
        raise AuthorizationCeremonyConflict
    return revision
