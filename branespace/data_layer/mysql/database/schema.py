"""Atomic MySQL target claim, recoverable DDL receipts and canonical identity."""

from branespace.data_layer.mysql.database.connection import (
    _SUBSTRATE_TABLES,
    _VECTOR_VIEWS,
    allow_migration_statements,
    open_connection,
)
from branespace.data_layer.mysql.database.locks import session_lock
from branespace.data_layer.mysql.database.migrations import (
    load_migrations,
    manifest_digest,
    require_migration_history,
    run_forward_migrations,
)
from branespace.data_layer.mysql.database.statements import execute, row, rows
from branespace.data_layer.mysql.runtime.identity import (
    inspect_core_identity,
    publish_initial_identity,
)
from branespace.data_layer.mysql.transactions.unit_of_work import MySQLUnitOfWork
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable, CoreStoreIdentity

PROOF_PROFILE = "mysql-core-rd-v1"
_RECEIPTS = """CREATE TABLE core_schema_migrations (
    version VARCHAR(16) PRIMARY KEY, name VARCHAR(128) NOT NULL,
    checksum CHAR(64) NOT NULL, outcome VARCHAR(8) NOT NULL CHECK (outcome IN ('started','applied'))
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin"""


def _initialization_lock(connection, database):
    return session_lock(connection, database, "initialization")


def _tables(connection):
    # MySQL lists views in TABLES. A familiar name with the wrong kind is foreign.
    admitted = {"BASE TABLE": _SUBSTRATE_TABLES, "VIEW": _VECTOR_VIEWS}
    objects = rows(
        connection,
        "SELECT TABLE_NAME AS name, TABLE_TYPE AS kind FROM information_schema.TABLES "
        "WHERE TABLE_SCHEMA=DATABASE()",
    )
    if any(item["name"] not in admitted.get(item["kind"], ()) for item in objects):
        raise CoreStorageUnavailable("MySQL initialization contains an unrecognized object.")
    return {item["name"] for item in objects}


def _claim(connection, identity, migrations):
    objects = _tables(connection)
    if not objects:
        # InnoDB's atomic CREATE TABLE AS SELECT publishes the target identity
        # with the first object, eliminating the empty-marker ownership gap.
        fields = identity.to_payload() | {
            "profile": PROOF_PROFILE,
            "migration_checksum": manifest_digest(migrations),
        }
        columns = ",".join(
            f"{key} VARCHAR({len(value)}) NOT NULL" + (" PRIMARY KEY" if key == "store_id" else "")
            for key, value in fields.items()
        )
        projection = ",".join(
            "'" + value.replace("'", "''") + "' AS " + key for key, value in fields.items()
        )
        execute(
            connection,
            "CREATE TABLE core_initialization_intent ("
            + columns
            + (
                ",initial_migration_count BIGINT NOT NULL) ENGINE=InnoDB DEFAULT "
                "CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin AS SELECT "
            )
            + projection
            + f",{len(migrations)} AS initial_migration_count",
        )
    elif "core_initialization_intent" not in objects:
        raise CoreStorageUnavailable("MySQL initialization refuses a foreign database.")
    _require_initial_claim(connection, identity, migrations)
    if "core_schema_migrations" not in objects:
        if objects - {"core_initialization_intent"}:
            raise CoreStorageUnavailable("MySQL initialization metadata requires explicit repair.")
        execute(connection, _RECEIPTS)


def _require_initial_claim(connection, identity, migrations):
    claims = rows(connection, "SELECT * FROM core_initialization_intent LIMIT 2")
    if len(claims) != 1:
        raise CoreStorageUnavailable("MySQL initialization target claim is unavailable.")
    observed = claims[0]
    count = observed["initial_migration_count"]
    if (
        type(count) is not int
        or not 1 <= count <= len(migrations)
        or observed
        != identity.to_payload()
        | {
            "profile": PROOF_PROFILE,
            "migration_checksum": manifest_digest(migrations[:count]),
            "initial_migration_count": count,
        }
    ):
        raise CoreStorageUnavailable("MySQL initialization target differs from its exact claim.")


def initialize_mysql_core(destination, identity):
    if type(identity) is not CoreStoreIdentity:
        raise CoreStorageUnavailable("MySQL initialization requires an exact identity.")
    with (
        open_connection(destination, namespace_required=False) as connection,
        _initialization_lock(connection, destination.database) as lease,
    ):
        allow_migration_statements(connection)
        migrations = load_migrations()
        _claim(connection, identity, migrations)
        if (
            "events" in _tables(connection)
            and row(connection, "SELECT 1 FROM events LIMIT 1") is not None
        ):
            require_migration_history(connection, complete=True, migrations=migrations)
            if (
                inspect_core_identity(
                    connection, MySQLUnitOfWork(connection), expected_store_id=identity.store_id
                )
                != identity
            ):
                raise CoreStorageUnavailable("MySQL canonical initialization differs.")
            return 0
        applied = run_forward_migrations(connection, require_custody=lease.require_held)
        transactions = MySQLUnitOfWork(connection)
        with transactions.transaction() as scope:
            lease.require_held()
            publish_initial_identity(connection, transactions, identity, scope=scope)
        return applied


def inspect_conversation_proof(connection, *, expected_store_id, transactions=None):
    owner = transactions if transactions is not None else MySQLUnitOfWork(connection)
    with owner.coherent_read():
        owner.require_readable(connection)
        require_migration_history(connection, complete=True)
        return inspect_core_identity(
            connection, owner, expected_store_id=expected_store_id
        ).store_id
