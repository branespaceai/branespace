"""Atomic SQLServer target claim, recoverable DDL receipts and canonical identity."""

from branespace.data_layer.sqlserver.database.connection import (
    _SUBSTRATE_TABLES,
    allow_migration_statements,
    open_connection,
)
from branespace.data_layer.sqlserver.database.locks import session_lock
from branespace.data_layer.sqlserver.database.migrations import (
    load_migrations,
    manifest_digest,
    require_migration_history,
    run_forward_migrations,
)
from branespace.data_layer.sqlserver.database.statements import execute, row, rows
from branespace.data_layer.sqlserver.runtime.identity import (
    inspect_core_identity,
    publish_initial_identity,
)
from branespace.data_layer.sqlserver.transactions.unit_of_work import SQLServerUnitOfWork
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable, CoreStoreIdentity

PROOF_PROFILE = "sqlserver-core-rd-v1"
_RECEIPTS = """CREATE TABLE core_schema_migrations (
    version nvarchar(16) COLLATE Latin1_General_100_BIN2_UTF8 PRIMARY KEY NONCLUSTERED,
    name nvarchar(128) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    checksum nchar(64) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    outcome nvarchar(8) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL
        CHECK (outcome IN ('started','applied'))
)"""


def _initialization_lock(connection, database):
    return session_lock(connection, database, "initialization")


def _tables(connection):
    return {
        r["name"]
        for r in rows(
            connection, "SELECT name FROM sys.objects WHERE schema_id=SCHEMA_ID() AND type='U'"
        )
    }


def _claim(connection, identity, migrations):
    objects = _tables(connection)
    if not objects:
        fields = identity.to_payload() | {
            "profile": PROOF_PROFILE,
            "migration_checksum": manifest_digest(migrations),
        }
        columns = ",".join(
            key
            + " nvarchar(128) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL"
            + (" PRIMARY KEY NONCLUSTERED" if key == "store_id" else "")
            for key in fields
        )
        execute(connection, "BEGIN TRANSACTION")
        try:
            execute(
                connection,
                "CREATE TABLE core_initialization_intent ("
                + columns
                + ",initial_migration_count bigint NOT NULL)",
            )
            values = fields | {"initial_migration_count": len(migrations)}
            execute(
                connection,
                "INSERT INTO core_initialization_intent ("
                + ",".join(values)
                + ") VALUES ("
                + ",".join("%(" + key + ")s" for key in values)
                + ")",
                values,
            )
            execute(connection, "COMMIT TRANSACTION")
        except BaseException:
            # Transactional DDL leaves either the entire target claim or none.
            # Unknown acknowledgement is inspected on the next explicit attempt.
            execute(connection, "IF @@TRANCOUNT>0 ROLLBACK TRANSACTION")
            raise
    elif "core_initialization_intent" not in objects:
        raise CoreStorageUnavailable("SQLServer initialization refuses a foreign database.")
    _require_initial_claim(connection, identity, migrations)
    if objects - _SUBSTRATE_TABLES:
        raise CoreStorageUnavailable("SQLServer initialization contains an unrecognized object.")
    if "core_schema_migrations" not in objects:
        if objects - {"core_initialization_intent"}:
            raise CoreStorageUnavailable(
                "SQLServer initialization metadata requires explicit repair."
            )
        execute(connection, _RECEIPTS)


def _require_initial_claim(connection, identity, migrations):
    claims = rows(connection, "SELECT TOP (2) * FROM core_initialization_intent")
    if len(claims) != 1:
        raise CoreStorageUnavailable("SQLServer initialization target claim is unavailable.")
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
        raise CoreStorageUnavailable(
            "SQLServer initialization target differs from its exact claim."
        )


def initialize_sqlserver_core(destination, identity):
    if type(identity) is not CoreStoreIdentity:
        raise CoreStorageUnavailable("SQLServer initialization requires an exact identity.")
    with (
        open_connection(destination, namespace_required=False) as connection,
        _initialization_lock(connection, destination.namespace) as lease,
    ):
        allow_migration_statements(connection)
        migrations = load_migrations()
        _claim(connection, identity, migrations)
        if (
            "events" in _tables(connection)
            and row(connection, "SELECT TOP (1) 1 FROM events") is not None
        ):
            require_migration_history(connection, complete=True, migrations=migrations)
            if (
                inspect_core_identity(
                    connection, SQLServerUnitOfWork(connection), expected_store_id=identity.store_id
                )
                != identity
            ):
                raise CoreStorageUnavailable("SQLServer canonical initialization differs.")
            return 0
        applied = run_forward_migrations(connection, require_custody=lease.require_held)
        transactions = SQLServerUnitOfWork(connection)
        with transactions.transaction() as scope:
            lease.require_held()
            publish_initial_identity(connection, transactions, identity, scope=scope)
        return applied


def inspect_conversation_proof(connection, *, expected_store_id, transactions=None):
    owner = transactions if transactions is not None else SQLServerUnitOfWork(connection)
    with owner.coherent_read():
        owner.require_readable(connection)
        require_migration_history(connection, complete=True)
        return inspect_core_identity(
            connection, owner, expected_store_id=expected_store_id
        ).store_id
