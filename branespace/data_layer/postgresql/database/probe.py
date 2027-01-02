"""Read-only pre-adoption authentication and empty-target eligibility checks."""

from branespace.data_layer.postgresql.database.connection import (
    PostgreSQLDestination,
    open_connection,
    require_server_version,
)
from branespace.kernel.ports.agents.conversation_storage import ConversationStorageError


def probe_initialization_credentials(
    operator: PostgreSQLDestination, runtime: PostgreSQLDestination
) -> None:
    """Authenticate both exact roles without creating a namespace, grants or data.

    This is only a preflight. The initializer rechecks the target while holding
    native claim custody; another administrator can change it after this read.
    """
    if type(operator) is not PostgreSQLDestination or type(runtime) is not PostgreSQLDestination:
        raise ConversationStorageError("PostgreSQL setup target is invalid.")
    coordinates = (
        "host",
        "port",
        "database",
        "namespace",
        "tls_ca_certificate",
        "local_tcp",
        "tls_root_certificate",
        "tls_root_sha256",
    )
    if operator.user == runtime.user or any(
        getattr(operator, name) != getattr(runtime, name) for name in coordinates
    ):
        raise ConversationStorageError("PostgreSQL setup requires separate exact-target roles.")
    with open_connection(operator, namespace_required=False, readonly=True) as connection:
        require_server_version(connection)
        eligible = connection.execute(
            "SELECT current_user = %s AS exact_role, "
            "has_database_privilege(current_user, current_database(), 'CREATE') AS can_create, "
            "NOT EXISTS (SELECT 1 FROM pg_namespace WHERE nspname = %s) AS absent",
            (operator.user, operator.namespace),
        ).fetchone()
        if not eligible or not all(eligible.values()):
            raise ConversationStorageError("PostgreSQL setup namespace or operator is unavailable.")
        role = connection.execute(
            "SELECT NOT (rolsuper OR rolcreaterole OR rolcreatedb) AS bounded, "
            "NOT pg_has_role(oid, %s, 'MEMBER') AS independent "
            "FROM pg_roles WHERE rolname = %s AND rolcanlogin",
            (operator.user, runtime.user),
        ).fetchone()
        if not role or not all(role.values()):
            raise ConversationStorageError("PostgreSQL setup runtime role is not bounded.")
    with open_connection(runtime, namespace_required=False, readonly=True) as connection:
        require_server_version(connection)
        if (
            connection.execute(
                "SELECT current_user = %s AS exact_role", (runtime.user,)
            ).fetchone()["exact_role"]
            is not True
        ):
            raise ConversationStorageError("PostgreSQL setup runtime identity differs.")
