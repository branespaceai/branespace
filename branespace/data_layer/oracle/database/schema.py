"""Owner-only Oracle initialization with an atomic target claim and explicit DDL receipts."""

from branespace.data_layer.oracle.database.connection import (
    allow_migration_statements,
    open_connection,
    require_server_version,
)
from branespace.data_layer.oracle.database.locks import session_lock
from branespace.data_layer.oracle.database.migrations import (
    load_migrations,
    manifest_digest,
    require_migration_history,
    run_forward_migrations,
)
from branespace.data_layer.oracle.database.statements import execute, row, rows
from branespace.data_layer.oracle.runtime.identity import (
    inspect_core_identity,
    publish_initial_identity,
)
from branespace.data_layer.oracle.transactions.unit_of_work import OracleUnitOfWork
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable, CoreStoreIdentity

PROOF_PROFILE = "oracle-core-rd-v1"

_RECEIPTS = """CREATE TABLE core_schema_migrations (
    version VARCHAR2(16 BYTE) PRIMARY KEY,
    name VARCHAR2(128 BYTE) NOT NULL,
    checksum VARCHAR2(64 BYTE) NOT NULL,
    outcome VARCHAR2(8 BYTE) NOT NULL CHECK (outcome IN ('started','applied'))
)"""


def _literal(value):
    # Only the already-validated, nonsecret identity/profile/digest reaches DDL.
    return "'" + value.replace("'", "''") + "'"


def _initialization_lock(connection, namespace):
    return session_lock(connection, namespace, "initialization")


def _claim(connection, identity, migrations):
    objects = rows(connection, "SELECT object_name, object_type FROM user_objects")
    if not objects:
        # CREATE TABLE AS SELECT atomically publishes both the object and its
        # exact initialization claim. A separate CREATE then INSERT leaves a
        # crash window in which an empty marker has no provable owner.
        fields = {
            **identity.to_payload(),
            "profile": PROOF_PROFILE,
            "migration_checksum": manifest_digest(migrations),
        }
        projection = ", ".join(
            f"CAST({_literal(value)} AS VARCHAR2({len(value)} BYTE)) AS {name}"
            for name, value in fields.items()
        )
        execute(
            connection,
            "CREATE TABLE core_initialization_intent ("
            + ", ".join(
                name
                + (
                    " CONSTRAINT core_initialization_pk PRIMARY KEY"
                    if name == "store_id"
                    else " NOT NULL"
                )
                for name in fields
            )
            + ", initial_migration_count NOT NULL) AS SELECT "
            + projection
            + f", {len(migrations)} AS initial_migration_count FROM dual",
        )
    elif not any(
        item["object_name"] == "CORE_INITIALIZATION_INTENT" and item["object_type"] == "TABLE"
        for item in objects
    ):
        raise CoreStorageUnavailable("Oracle initialization refuses a foreign namespace.")
    _require_initial_claim(connection, identity, migrations)
    if (
        row(connection, "SELECT 1 FROM user_tables WHERE table_name='CORE_SCHEMA_MIGRATIONS'")
        is None
    ):
        # Only the exact atomic claim may exist before receipt creation.
        if any(
            (item["object_name"], item["object_type"])
            not in {
                ("CORE_INITIALIZATION_INTENT", "TABLE"),
                ("CORE_INITIALIZATION_PK", "INDEX"),
            }
            for item in objects
        ):
            raise CoreStorageUnavailable("Oracle initialization metadata requires explicit repair.")
        execute(connection, _RECEIPTS)


def _require_initial_claim(connection, identity, migrations):
    claims = rows(connection, "SELECT * FROM core_initialization_intent FETCH FIRST 2 ROWS ONLY")
    if len(claims) != 1:
        raise CoreStorageUnavailable("Oracle initialization target claim is unavailable.")
    observed = claims[0]
    count = observed["initial_migration_count"]
    if (
        type(count) is not int
        or not 1 <= count <= len(migrations)
        or observed
        != {
            **identity.to_payload(),
            "profile": PROOF_PROFILE,
            "migration_checksum": manifest_digest(migrations[:count]),
            "initial_migration_count": count,
        }
    ):
        raise CoreStorageUnavailable("Oracle initialization target differs from its exact claim.")


def initialize_oracle_core(destination, identity):
    if type(identity) is not CoreStoreIdentity or destination.user != destination.namespace:
        raise CoreStorageUnavailable(
            "Oracle initialization requires an exact identity and schema owner."
        )
    with (
        open_connection(destination, namespace_required=False) as connection,
        _initialization_lock(connection, destination.namespace) as lease,
    ):
        require_server_version(connection)
        allow_migration_statements(connection)
        migrations = load_migrations()
        _claim(connection, identity, migrations)
        has_events = (
            row(connection, "SELECT 1 FROM user_tables WHERE table_name='EVENTS'") is not None
        )
        if (
            has_events
            and row(connection, "SELECT 1 FROM events FETCH FIRST 1 ROW ONLY") is not None
        ):
            # Canonical instances can only upgrade through explicit maintenance.
            require_migration_history(connection, complete=True, migrations=migrations)
            actual = inspect_core_identity(
                connection, OracleUnitOfWork(connection), expected_store_id=identity.store_id
            )
            if actual != identity:
                raise CoreStorageUnavailable("Oracle canonical initialization differs.")
            return 0
        applied = run_forward_migrations(connection, require_custody=lease.require_held)
        transactions = OracleUnitOfWork(connection)
        with transactions.transaction() as scope:
            lease.require_held()
            publish_initial_identity(connection, transactions, identity, scope=scope)
        return applied


def inspect_conversation_proof(connection, *, expected_store_id, transactions=None):
    owner = transactions if transactions is not None else OracleUnitOfWork(connection)
    with owner.coherent_read():
        owner.require_readable(connection)
        require_migration_history(connection, complete=True)
        return inspect_core_identity(
            connection, owner, expected_store_id=expected_store_id
        ).store_id
