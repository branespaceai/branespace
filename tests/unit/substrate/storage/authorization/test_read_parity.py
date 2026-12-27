"""All native journal adapters use the same conservative writer replay contract.

Native SQL/driver behavior is covered by the selected-storage integration suites;
these tests exercise adapter wiring, pristine proof and fallback without a server.
"""

import importlib
import importlib.util
import sqlite3
import unittest
from contextlib import contextmanager
from types import SimpleNamespace
from unittest.mock import patch


def bounded_selects(sql):
    import re

    # Translate this fixture's finite SELECTs, including bounded CTEs.
    while top := re.search(r"SELECT TOP \((\d+)\) ", sql):
        depth, quoted, end = 0, False, len(sql)
        for index in range(top.end(), len(sql)):
            char = sql[index]
            if char == "'":
                quoted = not quoted
            elif not quoted:
                if char == "(":
                    depth += 1
                elif char == ")":
                    if depth == 0:
                        end = index
                        break
                    depth -= 1
                elif char == ";" and depth == 0:
                    end = index
                    break
        sql = sql[: top.start()] + "SELECT " + sql[top.end() : end] + " LIMIT " + top[1] + sql[end:]
    return re.sub(r" FETCH FIRST (:\w+|\d+) ROWS ONLY", r" LIMIT \1", sql)


class NativeRegistrationCurrentReadParityTests(unittest.TestCase):
    """Run native read algorithms on shared real facts; no native-engine claim.

    Only placeholder/row-limit syntax and graph access are adapted to disposable
    SQLite. Native integration suites retain transaction and engine qualification.
    """

    engines = (
        ("oracle", "Oracle", "oracledb"),
        ("mysql", "MySQL", "pymysql"),
        ("sqlserver", "SQLServer", "pyodbc"),
    )

    @classmethod
    def setUpClass(cls):
        from tests.integration.extensions.authorization.registration.test_selection_journal import (
            RegistrationSelectionJournalTests,
        )

        cls.scenario_class = RegistrationSelectionJournalTests
        cls.scenario_class.setUpClass()
        cls.addClassCleanup(cls.scenario_class.doClassCleanups)

    def setUp(self):
        self.scenario = self.scenario_class()
        self.scenario.setUp()
        self.addCleanup(self.scenario.doCleanups)

    @contextmanager
    def native(self, engine, prefix, driver):
        import re
        from contextlib import ExitStack

        if importlib.util.find_spec(driver) is None:
            self.skipTest(f"requires optional {driver} driver")
        modules = {
            name: importlib.import_module(f"branespace.data_layer.{engine}.tools.{name}")
            for name in ("registrations", "registration_selections")
        }
        database = self.scenario.database
        statements = []

        def rows(connection, statement, parameters=()):
            self.assertIs(connection, database)
            if engine == "oracle":
                expression = "(" + modules["registrations"].REGISTRATION_ID_EXPRESSION + ")"
                qualified = expression.replace("event_type", "e.event_type").replace(
                    "payload_json", "e.payload_json"
                )
                statement = statement.replace(expression, "oauth_registration_id").replace(
                    qualified, "e.oauth_registration_id"
                )
            statement = re.sub(
                r"COLLATE (utf8mb4_0900_bin|Latin1_General_100_BIN2)", "COLLATE BINARY", statement
            )
            statement = bounded_selects(statement).replace(" FROM dual", "")
            statement = re.sub(r"OFFSET 0 ROWS FETCH NEXT (\d+) ROWS ONLY", r"LIMIT \1", statement)
            statement = re.sub(r"%\(\d+\)s|:\d+", "?", statement)
            statement = re.sub(r"%\((\w+)\)s", r":\1", statement)
            result = [dict(row) for row in database.execute(statement, parameters)]
            statements.append(result)
            return result

        def row(connection, statement, parameters=()):
            found = rows(connection, statement, parameters)
            return None if not found else found[0]

        registration = object.__new__(
            getattr(modules["registrations"], prefix + "AuthorizationRegistrationStore")
        )
        registration.__dict__.update(vars(self.scenario.registrations))
        registration._snapshot = registration._boundary
        selection = object.__new__(
            getattr(
                modules["registration_selections"],
                prefix + "AuthorizationRegistrationSelectionStore",
            )
        )
        selection.__dict__.update(vars(self.scenario.store))
        selection._registrations = registration
        selection._snapshot = selection._boundary
        with ExitStack() as stack:
            native_statements = importlib.import_module(
                f"branespace.data_layer.{engine}.database.statements"
            )
            stack.enter_context(
                patch.object(
                    native_statements, "iter_rows", lambda *args: (value for value in rows(*args))
                )
            )
            for module in modules.values():
                stack.enter_context(patch.object(module, "native_rows", rows))
                stack.enter_context(patch.object(module, "native_row", row))
                stack.enter_context(
                    patch.object(module, "iter_rows", lambda *a: (value for value in rows(*a)))
                )
            yield registration, selection, statements

    def test_cold_current_reads_return_bounded_records_after_repeated_replacement(self):
        from uuid import uuid4

        from branespace.plugin_api.contracts.connection_authorization_oauth_v1 import (
            OAuthClientRegistration,
        )

        first_counts = {}
        for version in range(1, 11):
            if version > 1:
                self.scenario.registration = OAuthClientRegistration(
                    dict(self.scenario.registration.payload) | {"registration_id": str(uuid4())}
                )
                with self.scenario.transactions.transaction() as scope:
                    self.scenario.registrations.publish(
                        scope=scope,
                        expected=self.scenario.registrations.get_slot(
                            self.scenario.registration.payload["slot_digest"]
                        ),
                        registration=self.scenario.registration,
                        actor_id="local.node.operator",
                    )
            selected = self.scenario.record(revision=version)
            self.scenario.publish(
                selected, self.scenario.store.get_slot(selected.payload["slot_digest"])
            )
            if version not in (1, 10):
                continue
            for engine, prefix, driver in self.engines:
                with (
                    self.subTest(engine=engine, version=version),
                    self.native(engine, prefix, driver) as (registration, selection, statements),
                ):
                    with (
                        patch.object(
                            registration,
                            "_lineage",
                            side_effect=AssertionError("current read replayed history"),
                        ),
                        patch.object(
                            selection,
                            "_lineage",
                            side_effect=AssertionError("current read replayed history"),
                        ),
                    ):
                        self.assertEqual(
                            selection.get_current(selected.payload["slot_digest"]), selected
                        )
                    for rows in statements:
                        if rows and "parent_role" in rows[0]:
                            # The combined parent query returns one row per role at each cutoff.
                            roles = {(row["request_ordinal"], row["parent_role"]) for row in rows}
                            self.assertEqual(len(roles), len(rows))
                            self.assertLessEqual(len({ordinal for ordinal, _ in roles}), 3)
                            self.assertLessEqual(
                                {role for _, role in roles},
                                {
                                    "registration",
                                    "registration_head",
                                    "connection",
                                    "connection_head",
                                    "source",
                                },
                            )
                        else:
                            self.assertLessEqual(len(rows), 3)
                    if version == 1:
                        first_counts[engine] = len(statements)
                    else:
                        self.assertEqual(len(statements), first_counts[engine])

    def test_historical_corruption_is_inspectable_without_blocking_healthy_current_record(self):
        from uuid import UUID, uuid5

        from branespace.kernel.ports.external_authorizations.selections import (
            RegistrationSelectionUnavailable,
        )
        from branespace.plugin_api.contracts.connection_authorization_oauth_v1 import (
            OAUTH_CLIENT_REGISTRATION_SELECTION_RELATION,
        )

        first = self.scenario.publish(self.scenario.record())
        slot = self.scenario.store.get_slot(first.payload["slot_digest"])
        second = self.scenario.publish(self.scenario.record(revision=2), slot)
        relation_id = str(
            uuid5(UUID(first.payload["selection_id"]), OAUTH_CLIENT_REGISTRATION_SELECTION_RELATION)
        )
        self.scenario.database.execute("DELETE FROM relations WHERE id=?", (relation_id,))
        for engine, prefix, driver in self.engines:
            with (
                self.subTest(engine=engine),
                self.native(engine, prefix, driver) as (_, selection, _),
            ):
                self.assertEqual(selection.get_current(slot.slot_digest), second)
                with self.assertRaises(RegistrationSelectionUnavailable):
                    selection.get_selection(first.payload["selection_id"])
                with self.assertRaises(RegistrationSelectionUnavailable):
                    selection.audit(slot.slot_digest)

    def test_projection_mismatch_is_rejected_in_all_native_current_read_algorithms(self):
        from branespace.kernel.ports.external_authorizations.selections import (
            RegistrationSelectionUnavailable,
        )

        selected = self.scenario.publish(self.scenario.record())
        self.scenario.database.execute(
            "UPDATE external_authorization_registration_selection_slots SET revision=revision+1 "
            "WHERE slot_digest=?",
            (selected.payload["slot_digest"],),
        )
        for engine, prefix, driver in self.engines:
            with (
                self.subTest(engine=engine),
                self.native(engine, prefix, driver) as (_, selection, _),
                self.assertRaises(RegistrationSelectionUnavailable),
            ):
                selection.get_current(selected.payload["slot_digest"])

    def test_native_heads_preserve_retirement_clear_and_exact_historical_records(self):
        selected = self.scenario.publish(self.scenario.record())
        with self.scenario.transactions.transaction() as scope:
            registration_slot = self.scenario.registrations.retire(
                scope=scope,
                expected=self.scenario.registrations.get_slot(
                    self.scenario.registration.payload["slot_digest"]
                ),
                actor_id="local.node.operator",
            )
            selection_slot = self.scenario.store.clear(
                scope=scope, expected=self.scenario.store.get_slot(selected.payload["slot_digest"])
            )
        for engine, prefix, driver in self.engines:
            with (
                self.subTest(engine=engine),
                self.native(engine, prefix, driver) as (registration, selection, _),
            ):
                self.assertEqual(
                    registration.get_slot(registration_slot.slot_digest), registration_slot
                )
                self.assertIsNone(registration.get_current(registration_slot.slot_digest))
                self.assertEqual(
                    registration.get_registration(
                        self.scenario.registration.payload["registration_id"]
                    ),
                    self.scenario.registration,
                )
                self.assertEqual(selection.get_slot(selection_slot.slot_digest), selection_slot)
                self.assertIsNone(selection.get_current(selection_slot.slot_digest))
                self.assertEqual(
                    selection.get_selection(selected.payload["selection_id"]), selected
                )

    def test_skipped_tail_revision_is_rejected_even_with_a_matching_projected_pointer(self):
        from uuid import uuid4

        from branespace.kernel.domain.external_authorizations.registrations import (
            ExternalRegistrationSlot,
        )
        from branespace.kernel.ports.external_authorizations.registrations import (
            RegistrationPersistenceUnavailable,
        )
        from branespace.kernel.ports.external_authorizations.selections import (
            RegistrationSelectionUnavailable,
        )
        from branespace.kernel.services.connections.oauth._journals.registration_events import (
            REGISTRATION_EVENT_SOURCE,
            REGISTRATION_PUBLISHED_EVENT,
            publication_event,
            registration_publication,
        )
        from branespace.kernel.services.connections.oauth._journals.selection_events import (
            SELECTION_EVENT_SOURCE,
            selection_event,
            selection_head,
        )
        from branespace.plugin_api.contracts.connection_authorization_oauth_v1 import (
            OAuthClientRegistration,
        )

        selected = self.scenario.publish(self.scenario.record())
        actual_slot = self.scenario.store.get_slot(selected.payload["slot_digest"])
        candidate = self.scenario.record(revision=5)
        forged_previous = ExternalRegistrationSlot(actual_slot.slot_digest, 4, actual_slot.current)
        kind, payload = selection_event(forged_previous, candidate)
        with self.scenario.transactions.transaction():
            event = self.scenario.events.append(
                event_type=kind,
                source=SELECTION_EVENT_SOURCE,
                actor_id="local.node.operator",
                payload=payload,
            )
            self.scenario.store._ensure_graph(candidate, event, rebuild=False)
            self.scenario.store._write_pointer(selection_head(kind, payload)[0], event.id)
        for engine, prefix, driver in self.engines:
            with (
                self.subTest(engine=engine, kind="selection"),
                self.native(engine, prefix, driver) as (_, selection, _),
                self.assertRaises(RegistrationSelectionUnavailable),
            ):
                selection.get_current(actual_slot.slot_digest)

        original = self.scenario.registration
        actual_slot = self.scenario.registrations.get_slot(original.payload["slot_digest"])
        replacement = OAuthClientRegistration(
            dict(original.payload) | {"registration_id": str(uuid4())}
        )
        forged_previous = ExternalRegistrationSlot(actual_slot.slot_digest, 4, actual_slot.current)
        payload = publication_event(forged_previous, replacement)
        with self.scenario.transactions.transaction():
            event = self.scenario.events.append(
                event_type=REGISTRATION_PUBLISHED_EVENT,
                source=REGISTRATION_EVENT_SOURCE,
                actor_id="local.node.operator",
                payload=payload,
            )
            self.scenario.registrations._ensure_graph(replacement, event, rebuild=False)
            self.scenario.registrations._write_pointer(
                registration_publication(payload)[0], event.id
            )
        for engine, prefix, driver in self.engines:
            with (
                self.subTest(engine=engine, kind="registration"),
                self.native(engine, prefix, driver) as (registration, _, _),
                self.assertRaises(RegistrationPersistenceUnavailable),
            ):
                registration.get_current(actual_slot.slot_digest)

    @contextmanager
    def native_source(self, engine, prefix, driver):
        import re
        from contextlib import ExitStack

        if importlib.util.find_spec(driver) is None:
            self.skipTest(f"requires optional {driver} driver")
        module = importlib.import_module(f"branespace.data_layer.{engine}.tools.remote_sources")
        store = object.__new__(getattr(module, prefix + "RemoteSourceStore"))
        store.__dict__.update(vars(self.scenario.sources))
        store._read_boundary = self.scenario.sources._read_boundary
        database, statements = self.scenario.database, []

        def execute(connection, statement, parameters=()):
            self.assertIs(connection, database)
            statement = re.sub(r"FETCH FIRST (\d+) ROWS ONLY", r"LIMIT \1", statement)
            statement = re.sub(r"OFFSET 0 ROWS FETCH NEXT (\d+) ROWS ONLY", r"LIMIT \1", statement)
            if isinstance(parameters, dict):
                statement = re.sub(r"%\((\w+)\)s", r":\1", statement)
            else:
                statement = re.sub(r"%\(\d+\)s|:\d+", "?", statement)
            return database.execute(statement, parameters)

        def rows(*args):
            values = [dict(row) for row in execute(*args)]
            statements.append((args[1], len(values)))
            return values

        def row(*args):
            values = rows(*args)
            return values[0] if values else None

        with ExitStack() as stack:
            stack.enter_context(patch.object(module, "native_rows", rows))
            stack.enter_context(patch.object(module, "native_row", row))
            stack.enter_context(
                patch.object(module, "native_execute", lambda *a: execute(*a).rowcount)
            )
            stack.enter_context(
                patch.object(module, "iter_rows", lambda *a: (value for value in rows(*a)))
            )
            yield store, statements

    def test_native_source_current_reads_are_bounded_and_never_replay_older_updates(self):
        from dataclasses import replace

        source = self.scenario.source
        counts = {}
        for revision in range(1, 101):
            if revision > 1:
                replacement = replace(source, revision=revision)
                with self.scenario.transactions.transaction() as scope:
                    self.scenario.sources.compare_and_set(
                        scope=scope, expected=source, replacement=replacement
                    )
                source = replacement
            if revision not in (1, 100):
                continue
            for engine, prefix, driver in self.engines:
                with (
                    self.subTest(engine=engine, revision=revision),
                    self.native_source(engine, prefix, driver) as (store, statements),
                ):
                    with patch.object(
                        store,
                        "_lineage",
                        side_effect=AssertionError("current read replayed source history"),
                    ):
                        self.assertEqual(store.get(source.source_brane_id), source)
                    self.assertTrue(all(rows <= 4 for _, rows in statements))
                    if revision == 1:
                        counts[engine] = len(statements)
                    else:
                        self.assertEqual(len(statements), counts[engine])

    def test_native_source_projection_writes_and_terminal_reads_preserve_relation_evidence(self):
        from dataclasses import replace

        source = self.scenario.source
        for state in ("active", "disabled", "deleted"):
            if state != "active":
                replacement = replace(source, revision=source.revision + 1, state=state)
                with self.scenario.transactions.transaction() as scope:
                    self.scenario.sources.compare_and_set(
                        scope=scope, expected=source, replacement=replacement
                    )
                source = replacement
            event_id = self.scenario.database.execute(
                "SELECT source_event_id FROM agent_tool_remote_sources WHERE source_brane_id=?",
                (source.source_brane_id,),
            ).fetchone()[0]
            for engine, prefix, driver in self.engines:
                with (
                    self.subTest(engine=engine, state=state),
                    self.native_source(engine, prefix, driver) as (store, _),
                ):
                    with self.scenario.transactions.transaction():
                        store._write_projection(source, event_id)
                    self.assertEqual(store.get(source.source_brane_id), source)
                    self.assertEqual(store.audit(source.source_brane_id), source)

    def test_native_source_rejects_a_projection_with_unrelated_relation_evidence(self):
        from branespace.kernel.ports.tools.remote_sources import RemoteSourcePersistenceError

        source = self.scenario.source
        self.scenario.database.execute(
            "UPDATE agent_tool_remote_sources SET relation_event_id=? WHERE source_brane_id=?",
            (source.connection_created_event_id, source.source_brane_id),
        )
        for engine, prefix, driver in self.engines:
            with (
                self.subTest(engine=engine),
                self.native_source(engine, prefix, driver) as (store, _),
            ):
                with self.assertRaises(RemoteSourcePersistenceError):
                    store.get(source.source_brane_id)
                with self.assertRaises(RemoteSourcePersistenceError):
                    store.audit(source.source_brane_id)


class NativeRecipientProjectionTests(unittest.TestCase):
    """Adapter wiring over a transactional fake, not native SQL qualification."""

    engines = (
        ("postgresql", "PostgreSQL", "psycopg"),
        ("oracle", "Oracle", "oracledb"),
        ("mysql", "MySQL", "pymysql"),
        ("sqlserver", "SQLServer", "pyodbc"),
    )

    @contextmanager
    def fixture(self, engine, name, driver):
        import re
        from contextlib import ExitStack
        from pathlib import Path

        from branespace.data_layer.common.authorization_journal.ceremony.projection import access
        from branespace.data_layer.common.authorization_journal.resource.current_projection import (
            complete_projection,
        )
        from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
        from branespace.kernel.domain.tools.remote.operations import (
            CATALOG_EVENTS,
            catalog_dispatch_fact,
            catalog_rejected_fact,
            catalog_reservation_fact,
        )
        from tests.contract.tools.remote.test_catalog_operations import dispatch, reservation

        if importlib.util.find_spec(driver) is None:
            self.skipTest(f"requires optional {driver} driver")
        module = importlib.import_module(f"branespace.data_layer.{engine}.substrate.events")
        reserved = reservation("oauth_bearer")
        rejected = catalog_rejected_fact(
            dispatch(reserved), diagnostic_code="credential_reflection_blocked"
        )
        relational = sqlite3.connect(":memory:", isolation_level=None)
        relational.row_factory = sqlite3.Row
        self.addCleanup(relational.close)
        relational.executescript(
            "CREATE TABLE events(sequence INTEGER PRIMARY KEY AUTOINCREMENT,id TEXT UNIQUE,"
            "event_type TEXT,actor_id TEXT,source TEXT,payload_json TEXT,created_at TEXT "
            "DEFAULT '2026-10-27T10:00:00.000Z');"
            "CREATE TABLE dual(dummy TEXT); INSERT INTO dual VALUES('X');"
        )
        migrations = Path("branespace/data_layer/sqlite/migrations/oauth")
        for migration in ("0015_oauth_recipient_index.sql", "0021_oauth_resource_current.sql"):
            relational.executescript((migrations / migration).read_text())
        command = migrations.parent / "commands/0072_oauth_resource_projection.sql"
        relational.executescript(command.read_text())
        complete_projection(relational, dialect="sqlite")
        for kind, payload in (
            (CATALOG_EVENTS[0], catalog_reservation_fact(reserved.record)),
            (CATALOG_EVENTS[1], catalog_dispatch_fact(reserved, dispatched_at_epoch_ms=1_000_001)),
        ):
            SQLiteEventStore(relational).append(
                event_type=kind,
                actor_id="local.node.operator",
                source="kernel.agent_tools",
                payload=payload,
            )

        class Database:
            def __init__(self):
                self.calls = []
                self.parents = [
                    dict(relational.execute("SELECT * FROM events WHERE sequence=1").fetchone())
                ]
                self.fail_projection = False

            @property
            def events(self):
                return [
                    dict(row) for row in relational.execute("SELECT * FROM events WHERE sequence>2")
                ]

            @property
            def rejections(self):
                return [
                    tuple(row)
                    for row in relational.execute("SELECT * FROM oauth_recipient_rejections")
                ]

            def resource_rows(self):
                return tuple(
                    tuple(tuple(row) for row in relational.execute("SELECT * FROM " + table))
                    for table in (
                        "oauth_resource_use_current",
                        "oauth_resource_use_bindings",
                        "oauth_resource_use_global",
                    )
                )

            def execute(self, statement, arguments=()):
                self.calls.append((statement, arguments))
                if "oauth_resource_identity" in statement:
                    return SimpleNamespace(fetchall=lambda: list(self.parents))
                if (
                    self.fail_projection is True
                    and statement.startswith("INSERT INTO oauth_recipient_rejections")
                    or self.fail_projection == "resource"
                    and statement.startswith("UPDATE oauth_resource_use_bindings")
                ):
                    raise RuntimeError("projection failure")
                sql = re.sub(r"%\((\w+)\)s", r":\1", statement).replace("%s", "?")
                sql = re.sub(r":\d+", "?", sql)
                sql = bounded_selects(sql)
                # SQL Server returns the trigger's persisted row in one native batch.
                for part in sql.split(";"):
                    if part.strip():
                        cursor = relational.execute(part, arguments)
                return cursor

        database = Database()

        class Transactions:
            def require_writable(self, connection):
                if connection is not database:
                    raise AssertionError("foreign connection")

            @contextmanager
            def savepoint(self):
                relational.execute("SAVEPOINT native_event_projection")
                try:
                    yield
                except BaseException:
                    relational.execute("ROLLBACK TO SAVEPOINT native_event_projection")
                    raise
                finally:
                    relational.execute("RELEASE SAVEPOINT native_event_projection")

        def read_rows(db, sql, args, *, clob_parameters=()):
            self.assertEqual(clob_parameters, ())
            return [dict(row) for row in db.execute(sql, args).fetchall()]

        with ExitStack() as stack:
            # This fake executes the portable compare-and-set statements individually.
            # Native procedure execution is covered by the disposable database suites.
            projection = access.ProjectionAccess
            stack.enter_context(
                patch.object(projection, "write", autospec=True, side_effect=projection.write)
            )
            if engine != "postgresql":
                statements = importlib.import_module(
                    f"branespace.data_layer.{engine}.database.statements"
                )
                # Patching the driver module leaks its fakes into lazy imports.
                native_statements = access._native_statements

                def projection_statements(dialect):
                    self.assertIs(native_statements(dialect), statements)
                    return module

                stack.enter_context(
                    patch.object(access, "_native_statements", projection_statements)
                )
                stack.enter_context(
                    patch.multiple(
                        module,
                        execute=lambda db, sql, args: db.execute(sql, args).rowcount,
                        row=lambda db, sql, args: db.execute(sql, args).fetchone(),
                        rows=read_rows,
                    )
                )
                if engine == "oracle":

                    def returning(db, sql, args, *, outputs):
                        result = db.execute(sql.split(" INTO :returned_")[0], args).fetchone()
                        return {name: result[index] for index, (name, _) in enumerate(outputs)}

                    stack.enter_context(patch.object(module, "execute_returning", returning))
            store = getattr(module, name + "EventStore")(database, Transactions())
            yield module, store, database, CATALOG_EVENTS[3], rejected, reserved

    def test_negative_fact_is_projected_in_the_same_writer(self):
        for args in self.engines:
            with (
                self.subTest(engine=args[0]),
                self.fixture(*args) as (_, store, database, kind, fact, reserved),
            ):
                event = store.append(
                    event_type=kind,
                    actor_id="local.node.operator",
                    source="kernel.agent_tools",
                    payload=fact,
                )
                self.assertEqual(
                    database.rejections,
                    [
                        (
                            reserved.record.payload["authority_scope"][
                                "authorization_binding_digest"
                            ],
                            event.id,
                        )
                    ],
                )
                reads = [sql for sql, _ in database.calls if "oauth_resource_identity" in sql]
                self.assertEqual(len(reads), 1)
                self.assertIn("event_type", reads[0])
                self.assertIn("2", reads[0])
                current, bindings, frontier = database.resource_rows()
                self.assertEqual(current[0][-4:], (event.id, event.sequence, 1, 0))
                self.assertEqual(
                    bindings[0][2:4] + bindings[0][-2:], (event.id, event.sequence, 1, 0)
                )
                self.assertEqual(frontier, ((1, event.id, event.sequence),))

    def test_projection_failure_cannot_leave_a_committable_event(self):
        for args in self.engines:
            for failure in (True, "resource"):
                with (
                    self.subTest(engine=args[0], failure=failure),
                    self.fixture(*args) as (_, store, database, kind, fact, _),
                ):
                    before = database.resource_rows()
                    database.fail_projection = failure
                    with self.assertRaisesRegex(RuntimeError, "projection failure"):
                        store.append(
                            event_type=kind,
                            actor_id="local.node.operator",
                            source="kernel.agent_tools",
                            payload=fact,
                        )
                    self.assertEqual(database.events, [])
                    self.assertEqual(database.rejections, [])
                    self.assertEqual(database.resource_rows(), before)
                    if failure == "resource":
                        self.assertTrue(
                            any(
                                sql.startswith("UPDATE oauth_resource_use_current")
                                for sql, _ in database.calls
                            )
                        )

    def test_foreign_source_or_ambiguous_parent_cannot_become_absence(self):
        for args in self.engines:
            for fault in ("source", "missing", "duplicate"):
                with (
                    self.subTest(engine=args[0], fault=fault),
                    self.fixture(*args) as (_, store, database, kind, fact, _),
                ):
                    source = "foreign" if fault == "source" else "kernel.agent_tools"
                    if fault == "missing":
                        database.parents.clear()
                    if fault == "duplicate":
                        database.parents *= 2
                    with self.assertRaises(ValueError):
                        store.append(
                            event_type=kind,
                            actor_id="local.node.operator",
                            source=source,
                            payload=fact,
                        )
                    self.assertEqual(database.events, [])
                    self.assertEqual(database.rejections, [])

    def test_unrelated_append_has_no_projection_reads_or_savepoint(self):
        for args in self.engines:
            with self.subTest(engine=args[0]), self.fixture(*args) as (_, store, database, _, _, _):
                store.append(
                    event_type="test.observed", actor_id=None, source="test", payload={"value": 1}
                )
                self.assertEqual(len(database.calls), 2 if args[0] == "mysql" else 1)
                self.assertFalse(
                    any("oauth_" in sql or "SAVEPOINT" in sql for sql, _ in database.calls)
                )

    def test_current_check_reads_one_exact_projection_without_resource_replay(self):
        from contextlib import nullcontext

        from branespace.data_layer.common.authorization_journal.resource.resource_custody import (
            OAuthResourceUseUnavailable,
        )

        for args in self.engines:
            for blocked in (False, True):
                with (
                    self.subTest(engine=args[0], blocked=blocked),
                    self.fixture(*args) as (_, store, database, kind, fact, reserved),
                ):
                    module = importlib.import_module(
                        f"branespace.data_layer.{args[0]}.tools.authorization_resources"
                    )
                    binding = reserved.record.payload["authority_scope"][
                        "authorization_binding_digest"
                    ]
                    if blocked:
                        store.append(
                            event_type=kind,
                            actor_id="local.node.operator",
                            source="kernel.agent_tools",
                            payload=fact,
                        )
                    database.calls.clear()
                    with (
                        patch.object(module, "_snapshot", return_value=nullcontext()),
                        patch.object(module, "resource_uses") as histories,
                    ):
                        reader = (
                            nullcontext()
                            if args[0] == "postgresql"
                            else patch.object(
                                module,
                                "native_row",
                                side_effect=lambda db, sql, params: db.execute(
                                    sql, params
                                ).fetchone(),
                            )
                        )
                        with reader:
                            if blocked:
                                with self.assertRaises(OAuthResourceUseUnavailable):
                                    module.require_recipient_current(database, None, binding)
                            else:
                                module.require_recipient_current(database, None, binding)
                    histories.assert_not_called()
                    self.assertEqual(len(database.calls), 1)
                    self.assertIn("WHERE binding_digest", database.calls[0][0])
