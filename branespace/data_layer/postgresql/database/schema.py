"""Explicit exact-identity PostgreSQL initialization, never normal startup DDL."""

from __future__ import annotations

import hashlib
import json
import uuid
from contextlib import contextmanager

from psycopg import Connection, sql

from branespace.data_layer.postgresql.database.connection import (
    PostgreSQLDestination,
    _discard_after_custody_failure,
    allow_migration_statements,
    open_connection,
    require_server_version,
)
from branespace.data_layer.postgresql.database.migrations import (
    PostgreSQLMigration,
    load_migrations,
    manifest_digest,
    require_migration_history,
    run_forward_migrations,
)
from branespace.data_layer.postgresql.substrate import events as event_records
from branespace.data_layer.postgresql.substrate import graph as graph_records
from branespace.data_layer.postgresql.substrate.events import PostgreSQLEventStore
from branespace.data_layer.postgresql.substrate.graph import PostgreSQLBraneStore
from branespace.data_layer.postgresql.transactions.unit_of_work import PostgreSQLUnitOfWork
from branespace.kernel.domain.substrate.storage import (
    CORE_STORE_BRANE_TYPE,
    CORE_STORE_EVENT_SOURCE,
    CORE_STORE_INITIALIZED_EVENT,
    CoreStoreIdentity,
)
from branespace.kernel.ports.agents.conversation_storage import ConversationStorageError
from branespace.kernel.services.branes.identity_facts import require_brane_fact
from branespace.kernel.services.runtime.storage_identity import publish_storage_identity

PROOF_PROFILE = "direct-turn-runtime-rd-v5"

# Shared only by this adapter's fresh identity and history observations. Event
# payloads stay text so their strict materializer still detects duplicate keys.
_IDENTITY_OBSERVATION_COLUMNS = (
    "(SELECT jsonb_agg(to_jsonb(i)) FROM "
    "(SELECT * FROM core_storage_identity LIMIT 2) i) AS identity_headers, "
    "(SELECT jsonb_agg(to_jsonb(e)) FROM "
    "(SELECT * FROM events WHERE event_type = %s LIMIT 2) e) AS confirmations, "
    "(SELECT jsonb_build_object('brane', to_jsonb(b), 'creation', to_jsonb(e)) "
    "FROM branes b LEFT JOIN events e ON e.id = b.source_event_id "
    "WHERE b.id = (SELECT store_id FROM core_storage_identity WHERE singleton = 1)) AS graph"
)


def _initialization_lock(connection, namespace, *, shared=False):
    return _custody_lock(connection, "branespace.core-initialization:" + namespace, shared=shared)


@contextmanager
def _custody_lock(connection, key, *, shared=False):
    suffix = "_shared" if shared else ""
    acquired = connection.execute(
        f"SELECT pg_try_advisory_lock{suffix}(hashtextextended(%s, 0)) AS acquired", (key,)
    ).fetchone()["acquired"]
    if not acquired:
        raise ConversationStorageError("PostgreSQL schema operation is already in progress.")

    def release():
        if not connection.closed:
            result = connection.execute(
                f"SELECT pg_advisory_unlock{suffix}(hashtextextended(%s, 0)) AS released", (key,)
            ).fetchone()
            if not result["released"]:
                raise ConversationStorageError("PostgreSQL schema custody was lost.")

    try:
        yield
    except BaseException as primary:
        try:
            release()
        except BaseException:
            # The enclosing dedicated connection is discarded regardless. Its
            # cleanup cannot reclassify an already uncertain initialization.
            _discard_after_custody_failure(connection, primary=primary)
        raise
    else:
        try:
            release()
        except BaseException as error:
            _discard_after_custody_failure(
                connection, primary=error if not isinstance(error, Exception) else None
            )
            if not isinstance(error, Exception):
                raise


def _claim(connection, destination, identity):
    with connection.transaction():
        existing = connection.execute(
            "SELECT oid FROM pg_namespace WHERE nspname = %s", (destination.namespace,)
        ).fetchone()
        if existing is not None:
            actual = _read_identity_header(connection, expected_store_id=identity.store_id)
            if actual != identity:
                raise ConversationStorageError("PostgreSQL initialization identity differs.")
            return
        migrations = load_migrations()
        connection.execute(
            sql.SQL("CREATE SCHEMA {}").format(sql.Identifier(destination.namespace))
        )
        connection.execute(
            "CREATE TABLE core_storage_identity (singleton INTEGER PRIMARY KEY CHECK (singleton = 1), "
            "store_id TEXT NOT NULL, history_id TEXT NOT NULL, initialization_id TEXT NOT NULL, "
            "bootstrap_digest TEXT NOT NULL, profile TEXT NOT NULL, migration_checksum TEXT NOT NULL, "
            "initial_migration_count INTEGER NOT NULL CHECK (initial_migration_count > 0))"
        )
        connection.execute(
            "CREATE TABLE core_schema_migrations (version TEXT PRIMARY KEY, name TEXT NOT NULL, "
            "checksum TEXT NOT NULL)"
        )
        connection.execute(
            "INSERT INTO core_storage_identity VALUES (1, %s, %s, %s, %s, %s, %s, %s)",
            (
                *identity.to_payload().values(),
                PROOF_PROFILE,
                manifest_digest(migrations),
                len(migrations),
            ),
        )


def _finish_initialization(connection, identity):
    applied = run_forward_migrations(connection)
    transactions = PostgreSQLUnitOfWork(connection)
    with transactions.transaction() as scope:
        if connection.execute("SELECT 1 FROM events LIMIT 1").fetchone() is None:
            publish_storage_identity(
                identity,
                branes=PostgreSQLBraneStore(connection, transactions),
                events=PostgreSQLEventStore(connection, transactions),
                transactions=transactions,
                scope=scope,
            )
            from branespace.data_layer.common.transactions.schema_current.maintenance import (
                complete,
            )

            confirmation = PostgreSQLEventStore(connection, transactions).list_events_by_type(
                event_types=(CORE_STORE_INITIALIZED_EVENT,), limit=2
            )
            if len(confirmation) != 1:
                raise ConversationStorageError(
                    "PostgreSQL initialization confirmation is unavailable."
                )
            complete(
                connection,
                dialect="postgresql",
                identity=identity,
                source_event_id=confirmation[0].id,
                transactions=transactions,
                scope=scope,
            )
        actual = inspect_core_identity(connection, expected_store_id=identity.store_id)
        if actual != identity:
            raise ConversationStorageError("PostgreSQL canonical initialization identity differs.")
    return applied


def initialize_postgresql_core(
    destination: PostgreSQLDestination, identity: CoreStoreIdentity
) -> int:
    """Claim an absent namespace or settle this exact staged initialization.

    Every migration and its checksum receipt commit together. An existing
    namespace can only resume its original immutable initialization identity.
    Provider upgrades use the managed maintenance barrier, never this entry.
    """
    with (
        open_connection(destination, namespace_required=False) as connection,
        _initialization_lock(connection, destination.namespace),
    ):
        require_server_version(connection)
        allow_migration_statements(connection)
        _claim(connection, destination, identity)
        # An already canonical store cannot use initialization as maintenance.
        events_exist = connection.execute("SELECT to_regclass('events') AS name").fetchone()["name"]
        if events_exist and connection.execute("SELECT 1 FROM events LIMIT 1").fetchone():
            inspect_conversation_proof(connection, expected_store_id=identity.store_id)
            if inspect_core_identity(connection, expected_store_id=identity.store_id) != identity:
                raise ConversationStorageError("PostgreSQL initialization identity differs.")
            return 0
        return _finish_initialization(connection, identity)


def initialize_conversation_proof(destination: PostgreSQLDestination) -> str:
    """Disposable adapter fixture: create its identity or reopen its exact schema.

    Operational initialization uses a separately staged identity and must call
    initialize_postgresql_core; this helper never performs existing-store upgrades.
    """
    with (
        open_connection(destination, namespace_required=False) as connection,
        _initialization_lock(connection, destination.namespace),
    ):
        existing = connection.execute(
            "SELECT oid FROM pg_namespace WHERE nspname = %s", (destination.namespace,)
        ).fetchone()
        if existing is not None:
            return inspect_conversation_proof(connection, expected_store_id=None)
        identity = CoreStoreIdentity(
            str(uuid.uuid4()),
            str(uuid.uuid4()),
            str(uuid.uuid4()),
            hashlib.sha256(
                json.dumps(
                    {
                        "profile": PROOF_PROFILE,
                        "checksum": manifest_digest(),
                        "namespace": destination.namespace,
                    },
                    sort_keys=True,
                ).encode()
            ).hexdigest(),
        )
        _claim(connection, destination, identity)
        _finish_initialization(connection, identity)
        return identity.store_id


def _read_identity_header(
    connection: Connection,
    *,
    expected_store_id: str | None,
    migrations: tuple[PostgreSQLMigration, ...] | None = None,
) -> CoreStoreIdentity:
    return _identity_from_headers(
        connection.execute("SELECT * FROM core_storage_identity LIMIT 2").fetchall(),
        expected_store_id=expected_store_id,
        migrations=migrations,
    )


def _identity_from_headers(rows, *, expected_store_id, migrations=None) -> CoreStoreIdentity:
    row = None if len(rows) != 1 else rows[0]
    migrations = load_migrations() if migrations is None else migrations
    if (
        row is None
        or row["singleton"] != 1
        or row["profile"] != PROOF_PROFILE
        or type(row["initial_migration_count"]) is not int
        or not 1 <= row["initial_migration_count"] <= len(migrations)
        or row["migration_checksum"]
        != manifest_digest(migrations[: row["initial_migration_count"]])
        or (expected_store_id is not None and row["store_id"] != expected_store_id)
    ):
        raise ConversationStorageError("PostgreSQL proof identity or schema is incompatible.")
    try:
        return CoreStoreIdentity(
            row["store_id"], row["history_id"], row["initialization_id"], row["bootstrap_digest"]
        )
    except ValueError, TypeError, AttributeError:
        raise ConversationStorageError("PostgreSQL proof identity is invalid.") from None


def inspect_core_identity(
    connection: Connection,
    *,
    expected_store_id: str | None,
    migrations: tuple[PostgreSQLMigration, ...] | None = None,
) -> CoreStoreIdentity:
    observation = connection.execute(
        "SELECT " + _IDENTITY_OBSERVATION_COLUMNS,
        (CORE_STORE_INITIALIZED_EVENT,),
    ).fetchone()
    return _identity_from_observation(
        observation, expected_store_id=expected_store_id, migrations=migrations
    )


def _identity_from_observation(observation, *, expected_store_id, migrations=None):
    identity = _identity_from_headers(
        observation["identity_headers"] or (),
        expected_store_id=expected_store_id,
        migrations=migrations,
    )
    confirmations = observation["confirmations"] or []
    if len(confirmations) != 1:
        raise ConversationStorageError("PostgreSQL canonical namespace identity is unavailable.")
    graph = observation["graph"] or {"brane": None, "creation": None}
    try:
        # The envelope batches reads only. payload_json remains original text,
        # decoded by the same strict event materializer as every other read.
        event = event_records._event(confirmations[0])
        brane = None if graph["brane"] is None else graph_records._brane(graph["brane"])
        creation = None if graph["creation"] is None else event_records._event(graph["creation"])
        require_brane_fact(brane, creation, brane_type=CORE_STORE_BRANE_TYPE)
    except ValueError, TypeError, RecursionError:
        raise ConversationStorageError("PostgreSQL namespace provenance is invalid.") from None
    if (
        event is None
        or event.source != CORE_STORE_EVENT_SOURCE
        or event.actor_id != "local.node.operator"
        or event.payload != identity.to_payload()
    ):
        raise ConversationStorageError("PostgreSQL namespace confirmation contradicts its receipt.")
    if creation.actor_id != "local.node.operator" or creation.sequence >= event.sequence:
        raise ConversationStorageError("PostgreSQL namespace confirmation precedes its store.")
    return identity


def inspect_conversation_proof(connection: Connection, *, expected_store_id: str | None) -> str:
    migrations = load_migrations()
    require_migration_history(connection, complete=True, migrations=migrations)
    return inspect_core_identity(
        connection, expected_store_id=expected_store_id, migrations=migrations
    ).store_id
