from __future__ import annotations

import os
from contextlib import contextmanager
from dataclasses import replace
from functools import partial
from unittest.mock import patch
from uuid import uuid4

from branespace.data_layer.sqlite.database.manager import (
    load_migrations,
)


def seed_event(connection) -> str:
    connection.execute(
        """
        INSERT INTO events (id, event_type, source, payload_json)
        VALUES (?, ?, ?, ?)
        """,
        ("event-1", "kernel.test", "test", "{}"),
    )
    return "event-1"


def expected_migration_versions() -> list[str]:
    return [migration.version for migration in load_migrations()]


@contextmanager
def capture_connection_statements(connection):
    """Observe native queries without changing a guarded connection's profile."""
    statements = []
    native_access = getattr(type(connection), "__getattr__", None)
    if native_access is None:
        native_execute = type(connection).execute

        def observe_native(owner, statement, parameters=None, **options):
            if owner is connection:
                statements.append((statement, parameters))
            return native_execute(owner, statement, parameters, **options)

        with patch.object(type(connection), "execute", observe_native):
            yield statements
        return

    def observe(owner, name):
        method = native_access(owner, name)
        if owner is not connection or name != "execute":
            return method

        def execute(statement, parameters=None):
            statements.append((statement, parameters))
            return method(statement) if parameters is None else method(statement, parameters)

        return execute

    with patch.object(type(connection), "__getattr__", observe):
        yield statements


def bind_preparation_test_store(test, home, connection):
    """Admit only an intentionally mutable event-reader fixture, never Core startup."""
    from contextlib import nullcontext
    from types import SimpleNamespace
    from unittest.mock import patch
    from uuid import uuid4

    from branespace.data_layer.sqlite.database.manager import database_path
    from branespace.data_layer.sqlite.extensions.configuration.composition import (
        SQLitePluginConfigurationProvider,
    )
    from branespace.data_layer.sqlite.runtime.initialization import (
        _HEADER_CHECKSUM,
        _HEADER_SQL,
        read_core_storage_header,
    )
    from branespace.kernel.domain.extensions.preparation_changes import (
        ProfilePreparationChangeCursor,
    )
    from branespace.kernel.domain.substrate.storage import CoreHistoryAdmission

    def mutable_event_observation(connection, **pins):
        """Only isolate event parsing; this fixture cannot admit captured authority."""
        if any(value is not None for value in pins.values()):
            raise AssertionError("Mutable event fixtures cannot admit captured storage pins.")
        identity = read_core_storage_header(connection)
        head = connection.execute(
            "SELECT sequence, id, event_type, source FROM events ORDER BY sequence DESC LIMIT 1"
        ).fetchone()
        return SimpleNamespace(
            history=CoreHistoryAdmission(identity, identity.history_id),
            cursor=ProfilePreparationChangeCursor(
                identity.store_id, identity.history_id, *(head or (0, None, None, None))
            ),
        )

    for statement in _HEADER_SQL:
        connection.execute(statement)
    connection.execute(
        "INSERT INTO core_bootstrap_receipt VALUES (1, ?, ?, ?, ?, ?)",
        (str(uuid4()), str(uuid4()), str(uuid4()), "0" * 64, _HEADER_CHECKSUM),
    )
    factory = patch(
        "branespace.app.services.agents.tools.preparation.changes.plugin_configuration_storage_scope",
        side_effect=lambda *_args: nullcontext(
            SQLitePluginConfigurationProvider(database_path(home))
        ),
    )
    factory.start()
    test.addCleanup(factory.stop)
    # These malformed-event/cursor tests intentionally have no canonical Core
    # graph. Real history admission is exercised by the native history contracts.
    history = patch(
        "branespace.data_layer.sqlite.substrate.events.profile_preparation_changes.read_current_admission",
        mutable_event_observation,
    )
    history.start()
    test.addCleanup(history.stop)


def _fixture_secret(name):
    return os.environ[name]


@contextmanager
def process_destination(destination):
    """Serialize no callback closure or password; the child inherits one reference."""
    name = "BRANESPACE_TEST_CHILD_PASSWORD_" + uuid4().hex.upper()
    os.environ[name] = destination.password()
    try:
        yield replace(destination, password=partial(_fixture_secret, name))
    finally:
        del os.environ[name]


def _foreign_statement(
    dialect, kind, destination, store_id, revision, history, statement, parameters, result
):
    """Independent test writer; credential values never enter result diagnostics."""
    from importlib import import_module

    provider = resources = None
    try:
        options = {}
        if dialect == "sqlserver":
            from branespace.data_layer.sqlserver.transactions.ownership import (
                SQLServerRuntimeConnections,
            )

            resources = SQLServerRuntimeConnections(destination)
            options["connections"] = resources
        provider = kind(
            destination, store_id, expected_revision=revision, expected_history=history, **options
        )
        with provider.session() as session, session.transaction():
            if dialect == "postgresql":
                session._connection.execute(statement, parameters).close()
            else:
                import_module(f"branespace.data_layer.{dialect}.database.statements").execute(
                    session._connection,
                    statement,
                    parameters,
                )
        result.put(None)
    except BaseException as error:
        result.put(type(error).__name__)
    finally:
        if resources is not None:
            resources.close()
        if provider is not None and hasattr(provider, "close"):
            provider.close()


def mutate_native_from_process(case, provider, *, dialect, statement, parameters):
    """Run one fixture mutation outside the parent's invalidation channel."""
    import multiprocessing

    process = multiprocessing.get_context("spawn")
    results = process.Queue()
    with process_destination(provider.destination) as destination:
        child = process.Process(
            target=_foreign_statement,
            args=(
                dialect,
                type(provider),
                destination,
                provider.expected_store_id,
                provider.expected_revision,
                provider.expected_history,
                statement,
                parameters,
                results,
            ),
        )
        child.start()
    try:
        child.join(45)
        if child.is_alive():
            child.terminate()
            child.join(10)
            case.fail("Independent fixture mutation timed out")
        case.assertEqual(child.exitcode, 0)
        case.assertIsNone(results.get(timeout=5))
    finally:
        results.close()


_SOURCE_CORRUPTION_DIALECTS = {"oracle", "postgresql", "sqlserver"}


def _source_corruption_rows(connection, statement, parameters, dialect):
    from importlib import import_module

    if dialect == "postgresql":
        with connection.execute(statement, parameters) as cursor:
            return tuple(cursor.fetchall())
    return import_module(f"branespace.data_layer.{dialect}.database.statements").rows(
        connection, statement, parameters
    )


def _foreign_source_corruption(dialect, destination, store_id, relation_id, result):
    """Commit one exact graph defect; return no credentials or driver error text."""
    from importlib import import_module

    try:
        if dialect not in _SOURCE_CORRUPTION_DIALECTS:
            raise ValueError("Unsupported raw fixture writer")
        connect = import_module(
            f"branespace.data_layer.{dialect}.database.connection"
        ).open_connection
        token = {"oracle": ":relation", "postgresql": "%(relation)s", "sqlserver": "%(relation)s"}[
            dialect
        ]
        count = "SELECT COUNT(*) AS n FROM relation_participants WHERE relation_id=" + token
        delete = "DELETE FROM relation_participants WHERE relation_id=" + token
        parameters = {"relation": relation_id}
        with connect(destination) as connection:
            identity = _source_corruption_rows(
                connection,
                "SELECT store_id FROM core_storage_identity WHERE singleton=1",
                None,
                dialect,
            )
            if identity != ({"store_id": store_id},):
                raise AssertionError("Raw fixture writer reached another Core store")
            before = _source_corruption_rows(connection, count, parameters, dialect)
            if before != ({"n": 2},):
                raise AssertionError("Source relation does not have its two participants")
            # No provider/session/UnitOfWork writer: that would wait for the parent
            # Core serialization lock instead of exercising an out-of-band write.
            if dialect == "postgresql":
                with connection.execute(delete, parameters) as cursor:
                    deleted = cursor.rowcount
            else:
                deleted = import_module(
                    f"branespace.data_layer.{dialect}.database.statements"
                ).execute(connection, delete, parameters)
            if deleted != 2:
                raise AssertionError("Raw fixture writer did not remove exactly two participants")
            if dialect == "oracle":
                connection.commit()
            # PostgreSQL and SQL Server openers use native autocommit. Keep all
            # ordinary mutation triggers and the database change counter intact.
        with connect(destination) as reader:
            after = _source_corruption_rows(reader, count, parameters, dialect)
            if after != ({"n": 0},):
                raise AssertionError("Raw fixture corruption was not independently committed")
        result.put(("committed", 2, deleted, 0))
    except BaseException as error:
        result.put(("failed", type(error).__name__))


def corrupt_source_participants_from_process(case, provider, *, dialect, destination, relation_id):
    """Use only the operator destination retained by this test's disposable fixture."""
    import multiprocessing
    from dataclasses import fields

    case.assertIn(dialect, _SOURCE_CORRUPTION_DIALECTS)
    case.assertIs(type(destination), type(provider.destination))
    # Owner/runtime may use different principals and password references. Every
    # other physical coordinate and TLS/custody option must be the same fixture.
    case.assertTrue(
        all(
            getattr(destination, item.name) == getattr(provider.destination, item.name)
            for item in fields(destination)
            if item.name not in {"user", "password"}
        ),
        "Raw corruption destination differs from the selected disposable fixture",
    )
    process = multiprocessing.get_context("spawn")
    results = process.Queue()
    child = None
    try:
        with process_destination(destination) as child_destination:
            child = process.Process(
                target=_foreign_source_corruption,
                args=(dialect, child_destination, provider.expected_store_id, relation_id, results),
            )
            child.start()
        child.join(45)
        if child.is_alive():
            child.terminate()
            child.join(10)
            case.fail("Independent raw source corruption timed out")
        case.assertEqual(child.exitcode, 0)
        case.assertEqual(results.get(timeout=5), ("committed", 2, 2, 0))
    finally:
        if child is not None and child.pid is not None:
            if child.is_alive():
                child.terminate()
                child.join(10)
            if not child.is_alive():
                child.close()
        results.close()
        results.join_thread()
