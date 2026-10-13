"""One maintenance attempt under the existing authorization writer and exact scoped grant."""

from branespace.data_layer.sqlserver.database.snapshots import decode as decode_json
from branespace.data_layer.sqlserver.governance.permissions.queries import latest_fact
from branespace.data_layer.sqlserver.governance.permissions.scoped import (
    SQLServerScopedPermissionGrantStore,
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
        grant, observed = SQLServerScopedPermissionGrantStore(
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
    row = latest_fact(
        database,
        key,
        (SCOPED_PERMISSION_GRANTED_EVENT_TYPE, SCOPED_PERMISSION_REVOKED_EVENT_TYPE),
        before_sequence=before_sequence,
    )
    if (
        row is None
        or row["sequence"] != revision
        or row["event_type"] != SCOPED_PERMISSION_GRANTED_EVENT_TYPE
        or (row["source"] != SCOPED_PERMISSION_EVENT_SOURCE)
        or (decode_json(row["payload_json"]) != dict(key, authority_scope=authority))
    ):
        raise AuthorizationCeremonyConflict
    return revision
