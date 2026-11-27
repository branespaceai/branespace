"""Structural admission generation across real native runtime-grant changes."""

import importlib
from dataclasses import replace
from unittest import TestCase
from unittest.mock import patch

from branespace.kernel.ports.agents.conversation_storage import ConversationStorageError
from tests.integration.substrate.restore.mysql.fixture import MySQLRestoreFixture
from tests.integration.substrate.restore.native.fixture import PostgreSQLRestoreFixture
from tests.integration.substrate.restore.oracle.fixture import OracleRestoreFixture
from tests.integration.substrate.restore.sqlserver.fixture import SQLServerRestoreFixture


class NativeProfileGenerationContract:
    def head(self):
        native = importlib.import_module(
            f"branespace.data_layer.{self.dialect}.database.connection"
        )
        statements = importlib.import_module(
            f"branespace.data_layer.{self.dialect}.database.statements"
        )
        with native.open_connection(self.runtime) as connection:
            return statements.row(
                connection, "SELECT revision,complete FROM core_schema_current WHERE singleton=1"
            )

    def test_runtime_grants_invalidate_before_dispatch_and_publish_verified_generation(self):
        privileges = importlib.import_module(
            f"branespace.data_layer.{self.dialect}.runtime.privileges"
        )
        before = self.head()
        execute = privileges.execute
        observed = []

        def dispatch(connection, statement, *args, **kwargs):
            if not observed and statement.startswith(("GRANT ", "REVOKE ")):
                current = self.head()
                observed.append(current)
                self.assertEqual(current, dict(complete=0, revision=before["revision"] + 1))
            return execute(connection, statement, *args, **kwargs)

        with patch.object(privileges, "execute", side_effect=dispatch):
            self.namespace.provision_runtime_access()
        self.assertEqual(len(observed), 1)
        self.assertEqual(self.head(), dict(complete=1, revision=before["revision"] + 2))

    def test_failed_grant_dispatch_leaves_profile_nonready_until_explicit_verified_repair(self):
        privileges = importlib.import_module(
            f"branespace.data_layer.{self.dialect}.runtime.privileges"
        )
        before = self.head()
        execute = privileges.execute

        def fail_before_dispatch(connection, statement, *args, **kwargs):
            if statement.startswith(("GRANT ", "REVOKE ")):
                raise OSError("synthetic failure before native grant dispatch")
            return execute(connection, statement, *args, **kwargs)

        with (
            patch.object(privileges, "execute", side_effect=fail_before_dispatch),
            self.assertRaises((OSError, ConversationStorageError)),
        ):
            self.namespace.provision_runtime_access()
        self.assertEqual(self.head(), dict(complete=0, revision=before["revision"] + 1))
        # The test invokes a fresh explicit maintenance operation. Production
        # never retries a failed/unknown native grant from the failed operation.
        self.namespace.provision_runtime_access()
        self.assertEqual(self.head(), dict(complete=1, revision=before["revision"] + 2))

    def test_excess_runtime_grant_cannot_publish_a_complete_profile(self):
        from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable

        privileges = importlib.import_module(
            f"branespace.data_layer.{self.dialect}.runtime.privileges"
        )
        native = importlib.import_module(
            f"branespace.data_layer.{self.dialect}.database.connection"
        )
        statements = importlib.import_module(
            f"branespace.data_layer.{self.dialect}.database.statements"
        )
        before = self.head()
        attempted = []

        def open_runtime_check(runtime):
            # Inject an excess right after the intended grants but before the
            # mandatory independent runtime audit. Only this generated fixture
            # is changed, while its existing maintenance owner retains custody.
            self.assertEqual(self.head(), dict(complete=0, revision=before["revision"] + 1))
            if self.dialect == "mysql":
                statement = (
                    f"GRANT UPDATE ON `{runtime.database}`.`events` TO "
                    + privileges._account(runtime)
                )
            elif self.dialect == "oracle":
                statement = f'GRANT UPDATE ON "EVENTS" TO "{runtime.user}"'
            else:
                statement = (
                    f"GRANT UPDATE ON OBJECT::[{runtime.namespace}].[events] TO [{runtime.user}]"
                )
            with native.open_connection(self.operator) as operator:
                statements.execute(operator, statement)
            attempted.append(True)
            return native.open_connection(runtime)

        with (
            patch.object(privileges, "open_connection", side_effect=open_runtime_check),
            self.assertRaises(CoreStorageUnavailable),
        ):
            self.namespace.provision_runtime_access()
        self.assertEqual(attempted, [True])
        self.assertEqual(self.head(), dict(complete=0, revision=before["revision"] + 1))

    def test_record_layout_is_nonready_before_ddl_and_ready_after_native_verification(self):
        from branespace.kernel.domain.domain_records.storage import RecordSchemaRequest
        from tests.unit.extensions.test_native_record_fields import PLUGIN, record_declaration

        preparation = importlib.import_module(
            f"branespace.data_layer.{self.dialect}.extensions.record_preparation"
        )
        request = RecordSchemaRequest(
            PLUGIN, "1.0.0", "sha256:" + "a" * 64, None, (record_declaration(),)
        )
        self.namespace.drain()
        before = self.head()
        observed = []
        execute = preparation.execute

        def dispatch(connection, statement, *args, **kwargs):
            if not observed and statement.startswith(("CREATE ", "GRANT ")):
                current = self.head()
                observed.append(current)
                self.assertEqual(current, dict(complete=0, revision=before["revision"] + 1))
            return execute(connection, statement, *args, **kwargs)

        with (
            patch.object(preparation, "execute", side_effect=dispatch),
            self.namespace.maintenance() as custody,
        ):
            receipt = custody.prepare_record_schema(request)
        self.assertIsNotNone(receipt)
        self.assertEqual(len(observed), 1)
        self.assertEqual(self.head(), dict(complete=1, revision=before["revision"] + 2))

    def interrupt_record_preparation(self):
        from branespace.kernel.domain.domain_records.storage import RecordSchemaRequest
        from tests.unit.extensions.test_native_record_fields import PLUGIN, record_declaration

        preparation = importlib.import_module(
            f"branespace.data_layer.{self.dialect}.extensions.record_preparation"
        )
        request = RecordSchemaRequest(
            PLUGIN, "1.0.0", "sha256:" + "a" * 64, None, (record_declaration("unfinished"),)
        )
        self.namespace.drain()
        with (
            patch.object(
                preparation.SchemaJournal, "materialize", side_effect=OSError("interrupted")
            ),
            self.assertRaises((OSError, ConversationStorageError)),
            self.namespace.maintenance() as custody,
        ):
            custody.prepare_record_schema(request)
        self.assertEqual(self.head()["complete"], 0)

    def test_unfinished_record_a_cannot_be_settled_by_unrelated_record_b(self):
        from branespace.kernel.domain.domain_records.storage import RecordSchemaRequest
        from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable
        from tests.unit.extensions.test_native_record_fields import PLUGIN, record_declaration

        self.interrupt_record_preparation()
        before = self.head()
        request = RecordSchemaRequest(
            PLUGIN, "1.0.0", "sha256:" + "b" * 64, None, (record_declaration("unrelated"),)
        )
        with (
            self.assertRaisesRegex(CoreStorageUnavailable, "settled record preparation"),
            self.namespace.maintenance(repair=True) as custody,
        ):
            custody.prepare_record_schema(request)
        self.assertEqual(self.head(), before)

    def test_unfinished_record_a_cannot_be_settled_by_static_grant_refresh(self):
        from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable

        self.interrupt_record_preparation()
        before = self.head()
        with (
            self.assertRaisesRegex(CoreStorageUnavailable, "settled record preparation"),
            self.namespace.maintenance(repair=True) as custody,
        ):
            custody.grant_runtime_access(self.runtime)
        self.assertEqual(self.head(), before)


class MySQLProfileGenerationTests(NativeProfileGenerationContract, MySQLRestoreFixture):
    dialect = "mysql"


class OracleProfileGenerationTests(NativeProfileGenerationContract, OracleRestoreFixture):
    dialect = "oracle"


class SQLServerProfileGenerationTests(NativeProfileGenerationContract, SQLServerRestoreFixture):
    dialect = "sqlserver"


class ProfileSetContract:
    """Public profile reads keep canonical validation and bounded native calls."""

    def create_profiles(self):
        from branespace.kernel.services.composition_presets.sequential_agent_run import (
            SequentialAgentRunCompositionPresetService,
        )
        from tests.integration.agents.function_tools.profiles.test_saved_presets import document

        provider = self.provider()
        with provider.session() as session:
            service = SequentialAgentRunCompositionPresetService(
                presets=session.agent_profile_presets,
                events=session.events,
                transactions=session,
            )
            records = tuple(
                service.create(
                    preset_id="preset_" + str(index) * 32,
                    document=replace(document(), display_name=f"Profile {index} — Žluťoučký"),
                    timestamp="2026-11-02T12:00:00.000Z",
                    command_origin="local.cli",
                    actor_id="local.node.operator",
                ).record
                for index in range(1, 4)
            )
            with session.read_snapshot():
                history = session.history.current()
        return provider, records, history

    def test_profile_sets_bound_reads_and_keep_binding_order(self):
        from pathlib import Path

        from branespace.data_layer.common.agent_custody.currentness import profiles
        from tests.integration.extensions.authorization.costs.portable_driver_calls import (
            PortableDriverCalls,
        )

        provider, expected, history = self.create_profiles()
        meter = PortableDriverCalls(root=Path(__file__).resolve().parents[5])
        with (
            provider.phase_session(readonly=True, expected_history=history) as owner,
            owner.admitted_read() as (session, _),
        ):
            store = session.agent_profile_presets
            with meter.enabled(), meter.measure("single"):
                self.assertEqual(store.get(expected[0].preset_id), expected[0])
            with meter.enabled(), meter.measure("page"):
                actual = store.list_records(limit=3, after_preset_id=None, include_deleted=False)
            self.assertEqual(actual, expected)
            with (
                patch.object(profiles, "_BATCH", 2),
                meter.enabled(),
                meter.measure("bounded_page"),
            ):
                actual = store.list_records(limit=3, after_preset_id=None, include_deleted=False)
            self.assertEqual(actual, expected)
        report = meter.report()
        self.assertTrue(report["valid"])
        # Listing adds one identity-page query. Everything else is one native
        # query per bounded set, including canonical events and binding rows.
        for window, count in (("single", 1), ("page", 2), ("bounded_page", 3)):
            with self.subTest(window=window):
                self.assertEqual(report["windows"][window]["product"].get("execute", 0), count)

    def test_profile_page_validates_only_consumed_records_and_rejects_bad_canonical_tail(self):
        from branespace.kernel.domain.agents.presets.sequential_composition_presets import (
            SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_EVENT_SOURCE,
            SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_REPLACED_EVENT_TYPE,
            SequentialAgentRunCompositionPresetValidationError,
        )

        provider, expected, history = self.create_profiles()
        with provider.session() as session, session.transaction():
            session.events.append(
                event_type=SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_REPLACED_EVENT_TYPE,
                actor_id="local.node.operator",
                source=SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_EVENT_SOURCE,
                payload={"preset_id": expected[2].preset_id},
            )
        with (
            provider.phase_session(readonly=True, expected_history=history) as owner,
            owner.admitted_read() as (session, _),
        ):
            store = session.agent_profile_presets
            self.assertEqual(
                store.list_records(limit=2, after_preset_id=None, include_deleted=False),
                expected[:2],
            )
            with self.assertRaises(SequentialAgentRunCompositionPresetValidationError):
                store.list_records(limit=3, after_preset_id=None, include_deleted=False)
            with self.assertRaises(SequentialAgentRunCompositionPresetValidationError):
                store.get(expected[2].preset_id)


class SQLiteProfileSetTests(ProfileSetContract, TestCase):
    from tests.integration.substrate.restore.native.test_history import SQLiteStorageHistoryTests

    setUp = SQLiteStorageHistoryTests.setUp
    provider = SQLiteStorageHistoryTests.provider

    def test_profile_event_read_does_not_replay_version_history(self):
        import json
        import sqlite3
        from contextlib import closing

        from branespace.data_layer.common.agent_custody.currentness.profiles import (
            _COLUMNS,
            profile_query_parts,
        )
        from branespace.data_layer.common.transactions.query_parts import statement

        identity = "preset_" + "1" * 32
        with closing(sqlite3.connect(":memory:")) as connection:
            for role, table in (
                ("profile", "agent_run_sequential_composition_presets"),
                ("binding", "agent_run_function_tool_preset_bindings"),
                ("event", "events"),
            ):
                fields = ",".join(
                    name + (" INTEGER" if name in {"sequence", "ordinal"} else " TEXT")
                    for name in _COLUMNS[role]
                )
                connection.execute(f"CREATE TABLE {table} ({fields})")
            connection.execute(
                "CREATE INDEX profile_history ON events(json_extract(payload_json,'$.preset_id'),sequence DESC)"
            )
            connection.execute(
                "INSERT INTO agent_run_sequential_composition_presets(preset_id,family) VALUES(?,?)",
                (identity, "ordinary"),
            )
            sql, parameters = statement(
                profile_query_parts(
                    (identity,),
                    dialect="sqlite",
                    event_match="json_extract(payload_json,'$.preset_id') = w.preset_id",
                ),
                dialect="sqlite",
                maximum_rows=36,
            )
            work = []
            for start, end in ((0, 20), (20, 5000)):
                connection.executemany(
                    "INSERT INTO events(sequence,id,event_type,payload_json) VALUES(?,?,?,?)",
                    (
                        (
                            index,
                            str(index),
                            "kernel.agent_run.sequential_composition_preset.replaced",
                            json.dumps({"preset_id": identity}),
                        )
                        for index in range(start, end)
                    ),
                )
                steps = [0]

                def progress(counter=steps):
                    counter[0] += 1

                connection.set_progress_handler(progress, 1)
                try:
                    self.assertEqual(len(connection.execute(sql, parameters).fetchall()), 3)
                finally:
                    connection.set_progress_handler(None, 0)
                work.append(steps[0])
            self.assertLessEqual(work[1], work[0] * 3)


class PostgreSQLProfileSetTests(ProfileSetContract, PostgreSQLRestoreFixture):
    pass


class MySQLProfileSetTests(ProfileSetContract, MySQLRestoreFixture):
    pass


class OracleProfileSetTests(ProfileSetContract, OracleRestoreFixture):
    pass


class SQLServerProfileSetTests(ProfileSetContract, SQLServerRestoreFixture):
    pass
