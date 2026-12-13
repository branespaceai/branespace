from __future__ import annotations

import tempfile
import unittest
from contextlib import closing, contextmanager
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

from branespace.app.services.extensions.management.lifecycle.commands import disable_plugin
from branespace.app.services.extensions.runtime import load_plugin_runtime_providers
from branespace.app.services.governance.capabilities.admissions import inspect_capability_admission
from branespace.app.services.governance.permissions import list_permission_grants
from branespace.bootstrap.home.paths import ensure_home
from branespace.data_layer.sqlite.agents.conversation_turns.provider import (
    SQLiteConversationStorageProvider,
)
from branespace.data_layer.sqlite.database.manager import (
    connect_database,
    database_path,
)
from branespace.data_layer.sqlite.governance.permissions.store import SQLitePermissionGrantStore
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.kernel.domain.governance.commands import LOCAL_CLI_COMMAND_ORIGIN
from branespace.kernel.domain.governance.permissions import RiskClass
from branespace.kernel.ports.substrate.transactions import TransactionRollbackOutcomeUnknownError
from branespace.kernel.services.permissions.grants import PermissionGrantService
from tests.support.capabilities.admission import (
    PERMISSION_GATE_CALLER_PLUGIN_ID,
    PERMISSION_GATE_CAPABILITY_NAME,
    PERMISSION_GATE_PROVIDER_PLUGIN_ID,
    PLUGIN_SOURCE_ROOT,
)
from tests.support.plugins.lifecycle import install_enable_activate_plugin
from tests.support.substrate.home import initialized_home, sqlite_storage_provider


class PermissionGrantQueryTests(unittest.TestCase):
    def test_snapshot_close_uncertainty_returns_unavailable_without_partial_results(self):
        read = Mock(return_value=(object(),))

        @contextmanager
        def admitted_read():
            yield (
                SimpleNamespace(
                    permissions=SimpleNamespace(list_filtered_grants=read),
                ),
                object(),
            )
            raise TransactionRollbackOutcomeUnknownError("synthetic native detail")

        @contextmanager
        def phase_session(**_options):
            yield SimpleNamespace(admitted_read=admitted_read)

        result = list_permission_grants(
            home=Path("/synthetic-unused-home"),
            storage_provider=SimpleNamespace(phase_session=phase_session),
        )
        read.assert_called_once()
        self.assertEqual(result.database_error, "Permission persistence is unavailable.")
        self.assertEqual(result.grants, ())
        self.assertEqual(result.returned_count, 0)

    def test_list_permission_grants_returns_bounded_filtered_grants(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(Path(tmpdir))
            grant_permission(
                app_home,
                caller_plugin_id="core.chat",
                capability_name="filesystem.read",
                risk_class=RiskClass.LOW,
            )
            grant_permission(
                app_home,
                caller_plugin_id="core.chat",
                capability_name="filesystem.write",
                risk_class=RiskClass.HIGH,
            )
            grant_permission(
                app_home,
                caller_plugin_id="core.agent",
                capability_name="filesystem.read",
                risk_class=RiskClass.LOW,
            )

            result = list_permission_grants(
                home=app_home,
                caller_plugin_id="core.chat",
                capability_name=None,
                limit=1,
            )

        self.assertEqual(result.app_home, app_home)
        self.assertIsNone(result.database_error)
        self.assertEqual(result.caller_plugin_id, "core.chat")
        self.assertIsNone(result.capability_name)
        self.assertEqual(result.limit, 1)
        self.assertEqual(result.returned_count, 1)
        self.assertEqual(result.grants[0].caller_plugin_id, "core.chat")
        self.assertEqual(result.grants[0].capability_name, "filesystem.read")
        self.assertEqual(result.grants[0].risk_class, "low")
        self.assertEqual(result.grants[0].granted_by, "system")

    def test_list_permission_grants_reports_missing_database_without_creating_it(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = ensure_home(Path(tmpdir) / ".branespace")

            result = list_permission_grants(
                home=app_home,
                caller_plugin_id=None,
                capability_name="filesystem.read",
            )

            self.assertEqual(result.app_home, app_home)
            self.assertEqual(result.database_error, "Permission persistence is unavailable.")
            self.assertIsNone(result.caller_plugin_id)
            self.assertEqual(result.capability_name, "filesystem.read")
            self.assertEqual(result.limit, 50)
            self.assertEqual(result.returned_count, 0)
            self.assertEqual(result.grants, ())
            self.assertFalse(database_path(app_home).exists())

    def test_falsey_explicit_provider_reads_without_local_database(self) -> None:
        class FalseyProvider(SQLiteConversationStorageProvider):
            def __bool__(self):
                return False

        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            selected_home = initialized_home(root / "selected")
            local_home = root / "local"
            grant_permission(
                selected_home,
                caller_plugin_id="core.chat",
                capability_name="filesystem.write",
                risk_class=RiskClass.HIGH,
            )
            base = sqlite_storage_provider(selected_home)
            with base.session(readonly=True) as session, session.read_snapshot():
                history = session.history.current()
            result = list_permission_grants(
                home=local_home,
                storage_provider=FalseyProvider(
                    database_path(selected_home),
                    expected_identity=history.identity,
                    expected_history=history,
                ),
            )
            self.assertIsNone(result.database_error)
            self.assertEqual(result.returned_count, 1)
            self.assertFalse(local_home.exists())

    def test_admission_uses_filtered_grants_beyond_global_page_limit(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(Path(tmpdir))
            for plugin_id in (PERMISSION_GATE_PROVIDER_PLUGIN_ID, PERMISSION_GATE_CALLER_PLUGIN_ID):
                install_enable_activate_plugin(app_home, plugin_id)
            for index in range(101):
                grant_permission(
                    app_home,
                    caller_plugin_id=f"aaa.unrelated_{index:03d}",
                    capability_name="filesystem.write",
                    risk_class=RiskClass.HIGH,
                )
            grant_permission(
                app_home,
                caller_plugin_id=PERMISSION_GATE_CALLER_PLUGIN_ID,
                capability_name=PERMISSION_GATE_CAPABILITY_NAME,
                risk_class=RiskClass.HIGH,
            )
            result = inspect_capability_admission(
                home=app_home,
                caller_plugin_id=PERMISSION_GATE_CALLER_PLUGIN_ID,
                capability_name=PERMISSION_GATE_CAPABILITY_NAME,
                plugin_source_roots=(PLUGIN_SOURCE_ROOT,),
            )
            if result.runtime_loading_result is not None:
                result.runtime_loading_result.close()
            self.assertEqual(result.admission_state, "admitted")
            self.assertEqual(result.permission_reason, "explicit grant matched.")

    def test_admission_rejects_runtime_from_other_store_and_stale_runtime(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home = initialized_home(root / "first")
            other_home = initialized_home(root / "other")
            for plugin_id in (PERMISSION_GATE_PROVIDER_PLUGIN_ID, PERMISSION_GATE_CALLER_PLUGIN_ID):
                install_enable_activate_plugin(app_home, plugin_id)
            grant_permission(
                app_home,
                caller_plugin_id=PERMISSION_GATE_CALLER_PLUGIN_ID,
                capability_name=PERMISSION_GATE_CAPABILITY_NAME,
                risk_class=RiskClass.HIGH,
            )
            with load_plugin_runtime_providers(
                home=app_home, plugin_source_roots=(PLUGIN_SOURCE_ROOT,)
            ) as runtime:

                def inspect(provider=None):
                    return inspect_capability_admission(
                        home=app_home,
                        caller_plugin_id=PERMISSION_GATE_CALLER_PLUGIN_ID,
                        capability_name=PERMISSION_GATE_CAPABILITY_NAME,
                        plugin_source_roots=(PLUGIN_SOURCE_ROOT,),
                        runtime_loading_result=runtime,
                        storage_provider=provider,
                    )

                self.assertEqual(inspect().admission_state, "admitted")
                self.assertEqual(
                    inspect(sqlite_storage_provider(app_home)).admission_state, "admitted"
                )
                result = inspect(sqlite_storage_provider(other_home))
                self.assertFalse(result.admission_available)
                self.assertIsNone(result.permission_allowed)
                self.assertIsNotNone(result.grant_read_error)
                disable_plugin(
                    home=app_home,
                    plugin_id=PERMISSION_GATE_PROVIDER_PLUGIN_ID,
                    command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                    plugin_source_roots=(PLUGIN_SOURCE_ROOT,),
                )
                result = inspect()
            self.assertFalse(result.admission_available)
            self.assertIsNone(result.permission_allowed)
            self.assertEqual(
                result.grant_read_error,
                "Permission grants contradict canonical authority or are unavailable.",
            )


def grant_permission(
    app_home: Path,
    *,
    caller_plugin_id: str,
    capability_name: str,
    risk_class: RiskClass,
) -> None:
    with closing(connect_database(database_path(app_home))) as connection:
        PermissionGrantService(
            grants=SQLitePermissionGrantStore(connection),
            events=SQLiteEventStore(connection),
            transactions=SQLiteUnitOfWork(connection),
        ).grant(
            caller_plugin_id=caller_plugin_id,
            capability_name=capability_name,
            risk_class=risk_class,
            actor_id="system",
        )


if __name__ == "__main__":
    unittest.main()
