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


def assert_postgresql_event_indexes(test, connection, query, params, expected):
    """Require each event identity and type in the same index condition."""
    row = connection.execute("EXPLAIN (FORMAT JSON) " + query, params).fetchone()
    nodes = [row["QUERY PLAN"][0]["Plan"]]
    scans = []
    while nodes:
        node = nodes.pop()
        nodes.extend(node.get("Plans", ()))
        if "Index Name" in node:
            scans.append((node["Index Name"], node.get("Index Cond", "")))

    for field, names in expected.items():
        with test.subTest(field=field):
            test.assertTrue(
                any(
                    name in names and f"'{field}'" in cond and "event_type" in cond
                    for name, cond in scans
                ),
                [name for name, _ in scans],
            )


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
