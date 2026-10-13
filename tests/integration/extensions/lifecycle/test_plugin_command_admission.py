from __future__ import annotations

import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from json import dumps
from pathlib import Path
from threading import Event
from unittest.mock import Mock

from branespace.app.runtime.storage.selection import initialize_selected_core, select_core_storage
from branespace.app.services.extensions.management.lifecycle.activity import (
    selected_agent_activity_reader,
)
from branespace.app.services.extensions.management.lifecycle.admission import (
    PluginLifecycleAdmission,
    PluginLifecycleAdmissionUnavailable,
    PluginLifecycleAgentActivity,
)
from branespace.app.services.extensions.management.lifecycle.commands import (
    activate_plugin,
    disable_plugin,
    enable_plugin,
    install_plugin,
)
from branespace.bootstrap.home.paths import ensure_home
from branespace.data_layer.sqlite.database.manager import (
    connect_database,
    database_path,
)
from branespace.data_layer.sqlite.extensions.plugins.agent_activity import (
    has_pending_agent_activity,
)
from branespace.data_layer.sqlite.extensions.plugins.migrations import plugin_database_path
from branespace.data_layer.sqlite.extensions.plugins.store import SQLitePluginLifecycleStore
from branespace.data_layer.sqlite.extensions.runtime.store import SQLiteRuntimeStore
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.kernel.domain.agents.runs.agent_run_primitives import AGENT_RUN_JOB_TYPE
from branespace.kernel.domain.agents.sessions.session_turns import new_worker_generation_id
from branespace.kernel.domain.extensions.plugins import PluginLifecycleState
from branespace.kernel.domain.extensions.runtime import RunState
from branespace.kernel.services.extensions.runtime.service import RuntimeService
from tests.integration.substrate.persistence import test_personal_turn_storage as turn_fixture
from tests.integration.substrate.restore.native import fixture as postgres_fixture
from tests.support.agents.runs.session_service import (
    AUTHORITY_SCOPE,
    configured_service,
    create_and_submit,
)

PLUGIN_ID = "ai.branespace.fixture.provider"
HTTP_ORIGIN = "local.http"


class PluginCommandAdmissionTests(unittest.TestCase):
    def test_process_admission_refuses_before_persistence_and_releases_after_failure(self):
        gate = PluginLifecycleAdmission()
        mutation = Mock()
        with self.assertRaisesRegex(ValueError, "fixture"), gate.agent_activity():
            with self.assertRaises(PluginLifecycleAgentActivity):
                gate.change_plugin(mutation)
            mutation.assert_not_called()
            raise ValueError("fixture")
        gate.change_plugin(mutation)
        mutation.assert_called_once_with()

    def test_reverse_race_admits_agent_only_after_complete_plugin_command(self):
        gate = PluginLifecycleAdmission()
        changing, release, attempting = Event(), Event(), Event()
        order = []

        def mutation():
            changing.set()
            self.assertTrue(release.wait(3))
            order.append("publication and readback")

        def agent():
            attempting.set()
            gate.run_agent(lambda: order.append("agent admission"))

        with ThreadPoolExecutor(max_workers=2) as pool:
            change = pool.submit(gate.change_plugin, mutation)
            try:
                self.assertTrue(changing.wait(3))
                run = pool.submit(agent)
                self.assertTrue(attempting.wait(3))
                self.assertFalse(run.done())
            finally:
                release.set()
            change.result(timeout=3)
            run.result(timeout=3)
        self.assertEqual(order, ["publication and readback", "agent admission"])

    def test_unreadable_activity_refuses_without_dispatch_and_recovers(self):
        reader = Mock(side_effect=[ValueError("private fixture"), False])
        gate = PluginLifecycleAdmission(has_pending_activity=reader)
        mutation = Mock()
        with self.assertRaises(PluginLifecycleAdmissionUnavailable) as error:
            gate.change_plugin(mutation)
        self.assertNotIn("private fixture", str(error.exception))
        mutation.assert_not_called()
        gate.change_plugin(mutation)
        mutation.assert_called_once_with()

    def test_queued_running_cancelling_turns_block_until_restart_settlement(self):
        with tempfile.TemporaryDirectory() as temporary:
            service, preset_id, revision = configured_service(Path(temporary))
            gate = PluginLifecycleAdmission(
                has_pending_activity=lambda: has_pending_agent_activity(
                    database_path(service.app_home)
                )
            )
            mutation = Mock()
            turn = create_and_submit(
                service, preset_id=preset_id, preset_revision=revision, suffix="lifecycle"
            )
            with self.assertRaises(PluginLifecycleAgentActivity):
                gate.change_plugin(mutation)
            service.claim_next_turn(generation_id=new_worker_generation_id())
            with self.assertRaises(PluginLifecycleAgentActivity):
                gate.change_plugin(mutation)
            service.cancel_turn(
                session_id=turn.session_id,
                turn_id=turn.turn_id,
                command_origin=HTTP_ORIGIN,
                authority_scope=AUTHORITY_SCOPE,
                idempotency_key="cancel-for-lifecycle",
            )
            with self.assertRaises(PluginLifecycleAgentActivity):
                gate.change_plugin(mutation)
            mutation.assert_not_called()
            recovered = service.reconcile_interrupted_turns()
            self.assertEqual(recovered.outcome_unknown_turn_ids, (turn.turn_id,))
            gate.change_plugin(mutation)
            mutation.assert_called_once_with()

    def test_historic_interrupted_run_is_not_live_activity_or_rewritten(self):
        with tempfile.TemporaryDirectory() as temporary:
            home = initialized_home(Path(temporary))
            path = database_path(home)
            with closing(connect_database(path)) as connection:
                store = SQLiteRuntimeStore(connection)
                events = SQLiteEventStore(connection)
                runtime = RuntimeService(
                    runtime=store,
                    events=events,
                    transactions=SQLiteUnitOfWork(connection),
                )
                job = runtime.create_job(job_type=AGENT_RUN_JOB_TYPE, payload={}, actor_id=None)
                run = runtime.create_run(job_id=job.id, actor_id=None)
                runtime.transition_run(run_id=run.id, state=RunState.RUNNING, actor_id=None)
                before = events.list_events()
                gate = PluginLifecycleAdmission(
                    has_pending_activity=lambda: has_pending_agent_activity(path)
                )
                mutation = Mock()
                gate.change_plugin(mutation)
                mutation.assert_called_once_with()
                self.assertEqual(store.get_run(run.id).state, RunState.RUNNING)
                self.assertEqual(events.list_events(), before)

    def test_plugin_command_constants_are_exported(self) -> None:
        import branespace.app.services.extensions.management.lifecycle as plugins

        self.assertEqual(plugins.PLUGIN_INSTALL_COMMAND, "kernel.plugins.install")
        self.assertEqual(plugins.PLUGIN_ENABLE_COMMAND, "kernel.plugins.enable")
        self.assertEqual(plugins.PLUGIN_DISABLE_COMMAND, "kernel.plugins.disable")
        self.assertEqual(plugins.PLUGIN_ACTIVATE_COMMAND, "kernel.plugins.activate")

    def test_install_admits_http_origin_through_the_existing_command(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home = initialized_home(root)
            initialization_events = event_types(app_home)
            plugin_source_root = root / "plugin-sources"
            write_manifest(
                plugin_source_root / "fixture.provider" / "plugin.json",
                plugin_id=PLUGIN_ID,
            )

            result = install_plugin(
                home=app_home,
                plugin_id=PLUGIN_ID,
                plugin_source_roots=(plugin_source_root,),
                command_origin=HTTP_ORIGIN,
            )

            self.assertEqual(result.plugin_id, PLUGIN_ID)
            self.assertEqual(
                lifecycle_states(app_home), {PLUGIN_ID: PluginLifecycleState.INSTALLED}
            )
            self.assertEqual(
                event_types(app_home), initialization_events + ("kernel.plugin.installed",)
            )

    def test_enable_admits_http_origin_through_the_existing_command(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home = initialized_home(root)
            initialization_events = event_types(app_home)
            plugin_source_root = root / "plugin-sources"
            manifest_path = write_manifest(
                plugin_source_root / "fixture.provider" / "plugin.json",
                plugin_id=PLUGIN_ID,
            )
            install_lifecycle_record(
                app_home=app_home,
                source_root=plugin_source_root,
                manifest_path=manifest_path,
                state=PluginLifecycleState.INSTALLED,
            )

            result = enable_plugin(
                home=app_home,
                plugin_id=PLUGIN_ID,
                command_origin=HTTP_ORIGIN,
            )

            self.assertEqual(lifecycle_states(app_home), {PLUGIN_ID: PluginLifecycleState.ENABLED})
            self.assertTrue(result.changed)
            self.assertEqual(
                event_types(app_home), initialization_events + ("kernel.plugin.enabled",)
            )

    def test_disable_admits_http_origin_through_the_existing_command(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home = initialized_home(root)
            initialization_events = event_types(app_home)
            plugin_source_root = root / "plugin-sources"
            manifest_path = write_manifest(
                plugin_source_root / "fixture.provider" / "plugin.json",
                plugin_id=PLUGIN_ID,
            )
            install_lifecycle_record(
                app_home=app_home,
                source_root=plugin_source_root,
                manifest_path=manifest_path,
                state=PluginLifecycleState.ENABLED,
            )

            result = disable_plugin(
                home=app_home,
                plugin_id=PLUGIN_ID,
                command_origin=HTTP_ORIGIN,
            )

            self.assertEqual(lifecycle_states(app_home), {PLUGIN_ID: PluginLifecycleState.DISABLED})
            self.assertTrue(result.changed)
            self.assertEqual(
                event_types(app_home), initialization_events + ("kernel.plugin.disabled",)
            )

    def test_activate_admits_http_origin_through_the_existing_command(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home = initialized_home(root)
            initialization_events = event_types(app_home)
            plugin_source_root = root / "plugin-sources"
            manifest_path = write_manifest(
                plugin_source_root / "fixture.provider" / "plugin.json",
                plugin_id=PLUGIN_ID,
                migrations=("migrations/0001_init.sql",),
            )
            migration_path = manifest_path.parent / "migrations" / "0001_init.sql"
            migration_path.parent.mkdir(parents=True)
            migration_path.write_text(
                """
                CREATE TABLE plugin_notes (
                    id TEXT PRIMARY KEY,
                    body TEXT NOT NULL
                );
                """,
                encoding="utf-8",
            )
            install_lifecycle_record(
                app_home=app_home,
                source_root=plugin_source_root,
                manifest_path=manifest_path,
                state=PluginLifecycleState.ENABLED,
            )
            plugin_db_path = plugin_database_path(app_home, plugin_id=PLUGIN_ID)

            result = activate_plugin(
                home=app_home,
                plugin_id=PLUGIN_ID,
                plugin_source_roots=(plugin_source_root,),
                command_origin=HTTP_ORIGIN,
            )

            self.assertTrue(result.activated)
            self.assertTrue(plugin_db_path.exists())
            self.assertEqual(lifecycle_states(app_home), {PLUGIN_ID: PluginLifecycleState.ENABLED})
            self.assertEqual(
                event_types(app_home),
                initialization_events
                + (
                    "kernel.plugin.migration.succeeded",
                    "kernel.plugin.activation.succeeded",
                ),
            )


def initialized_home(root: Path) -> Path:
    app_home = ensure_home(root / ".branespace")
    initialize_selected_core(app_home)
    return app_home


def write_manifest(
    path: Path,
    *,
    plugin_id: str,
    migrations: tuple[str, ...] = (),
) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        dumps(
            {
                "id": plugin_id,
                "name": "Fixture Provider",
                "version": "0.1.0",
                "type": "feature",
                "entrypoints": {"python": "fixture_runtime:Plugin"},
                "capabilities": {
                    "provides": [],
                    "requires": [],
                },
                "brane_types": [],
                "relation_types": [],
                "event_types": [],
                "projections": [],
                "streams": [],
                "migrations": list(migrations),
                "settings_schema": {},
            }
        ),
        encoding="utf-8",
    )
    return path


def install_lifecycle_record(
    *,
    app_home: Path,
    source_root: Path,
    manifest_path: Path,
    state: PluginLifecycleState,
) -> None:
    source_root = source_root.resolve(strict=True)
    manifest_path = manifest_path.resolve(strict=True)
    if not manifest_path.is_file() or not manifest_path.is_relative_to(source_root):
        raise ValueError("fixture manifest must be a file inside its source root")
    with closing(connect_database(database_path(app_home))) as connection:
        store = SQLitePluginLifecycleStore(connection)
        store.install(
            plugin_id=PLUGIN_ID,
            name="Fixture Provider",
            version="0.1.0",
            source_root=str(source_root),
            manifest_path=str(manifest_path),
        )
        if state is not PluginLifecycleState.INSTALLED:
            store.update_state(plugin_id=PLUGIN_ID, state=state)


def lifecycle_records(app_home: Path):
    with closing(connect_database(database_path(app_home))) as connection:
        return SQLitePluginLifecycleStore(connection).list_records()


def lifecycle_states(app_home: Path) -> dict[str, PluginLifecycleState]:
    return {record.plugin_id: record.state for record in lifecycle_records(app_home)}


def event_types(app_home: Path) -> tuple[str, ...]:
    with closing(connect_database(database_path(app_home))) as connection:
        return tuple(event.event_type for event in SQLiteEventStore(connection).list_events())


class SelectedActivityContract:
    args = turn_fixture.PersonalTurnContract.args

    def test_projection_and_canonical_active_union_includes_other_profiles(self):
        turn_fixture.PersonalTurnContract.initialize(self)
        turn_fixture.PersonalTurnContract.create(self, profile=turn_fixture.DIRECT)
        reader = selected_agent_activity_reader(self.home, storage_provider=self.storage)
        self.assertTrue(reader())
        with self.storage.session() as session, session.transaction():
            session._connection.execute("DELETE FROM conversation_agent_turns")
        self.assertTrue(reader())

    def _invalid_terminal_must_not_clear(self, *, keep_projection):
        turn_fixture.PersonalTurnContract.initialize(self)
        turn = turn_fixture.PersonalTurnContract.create(self)
        with self.storage.session() as session, session.transaction():
            event = session.events.append(
                event_type="kernel.conversation.turn.cancelled",
                source="unrelated.fixture",
                actor_id="unrelated.fixture",
                payload={
                    "schema_version": 1,
                    "turn_id": turn.turn_id,
                    "conversation_id": turn.conversation_id,
                    "previous_revision": 1,
                    "reason_code": "operator_cancelled",
                    "dispatched": False,
                },
            )
            if keep_projection:
                session.turns.mark_cancelled(
                    turn_id=turn.turn_id,
                    expected_revision=1,
                    expected_state=turn.state,
                    event_id=event.id,
                    event_sequence=event.sequence,
                    timestamp=turn_fixture.LATER,
                )
            else:
                placeholder = "%s" if hasattr(self, "runtime") else "?"
                session._connection.execute(
                    "DELETE FROM conversation_agent_turns WHERE turn_id=" + placeholder,
                    (turn.turn_id,),
                )
        calls = []
        admission = PluginLifecycleAdmission(
            has_pending_activity=selected_agent_activity_reader(
                self.home,
                storage_provider=self.storage,
            )
        )
        with self.assertRaises(PluginLifecycleAdmissionUnavailable):
            admission.change_plugin(lambda: calls.append("forbidden"))
        self.assertEqual(calls, [])

    def test_invalid_terminal_cannot_clear_missing_active_projection(self):
        self._invalid_terminal_must_not_clear(keep_projection=False)

    def test_invalid_terminal_cannot_clear_substituted_terminal_projection(self):
        self._invalid_terminal_must_not_clear(keep_projection=True)

    def test_valid_terminal_history_without_projection_does_not_block_lifecycle(self):
        turn_fixture.PersonalTurnContract.initialize(self)
        turn = turn_fixture.PersonalTurnContract.create(self)
        turn_fixture.PersonalTurnContract._cancel_for_history(self, turn)
        reader = selected_agent_activity_reader(self.home, storage_provider=self.storage)
        self.assertFalse(reader())
        with self.storage.session() as session, session.transaction():
            placeholder = "%s" if hasattr(self, "runtime") else "?"
            session._connection.execute(
                "DELETE FROM conversation_agent_turns WHERE turn_id=" + placeholder,
                (turn.turn_id,),
            )
        self.assertFalse(reader())
        self.assertEqual(
            PluginLifecycleAdmission(has_pending_activity=reader).change_plugin(
                lambda: "allowed",
            ),
            "allowed",
        )


class SQLitePluginActivityTests(SelectedActivityContract, unittest.TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory())) / "home"
        initialize_selected_core(self.home)
        self.storage = select_core_storage(self.home).conversation_storage()


class PostgreSQLPluginActivityTests(
    SelectedActivityContract, postgres_fixture.PostgreSQLRestoreFixture
):
    def setUp(self):
        super().setUp()
        self.home = ensure_home(Path(self.enterContext(tempfile.TemporaryDirectory())) / "home")
        self.storage = self.provider()
        self.addCleanup(lambda: self.assertFalse(tuple((self.home / "data").iterdir())))


if __name__ == "__main__":
    unittest.main()
