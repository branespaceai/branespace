from __future__ import annotations

import importlib
import os
import sqlite3
import sys
import tempfile
import traceback
import unittest
from contextlib import closing, contextmanager
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

from branespace.app.runtime.storage.selection import select_core_storage
from branespace.app.services.governance.permissions.commands import (
    PERMISSION_GRANTS_GRANT_COMMAND,
    PERMISSION_GRANTS_REVOKE_COMMAND,
    PermissionGrantCommandError,
    PermissionGrantCommandOutcomeUnknown,
    grant_permission,
    revoke_permission,
)
from branespace.bootstrap.home.paths import ensure_home
from branespace.data_layer.sqlite.database.manager import (
    connect_database,
    database_path,
)
from branespace.data_layer.sqlite.governance.permissions.store import SQLitePermissionGrantStore
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from branespace.kernel.domain.governance.commands import LOCAL_CLI_COMMAND_ORIGIN
from tests.integration.governance.permissions.grant_fixture import command_args
from tests.support.substrate.home import initialized_home

HTTP_ORIGIN = "local.http"


class PermissionGrantCommandTests(unittest.TestCase):
    def test_permission_grant_command_constant_is_defined_in_command_module(self) -> None:
        self.assertEqual(
            PERMISSION_GRANTS_GRANT_COMMAND,
            "kernel.permission_grants.grant",
        )

    def test_permission_revoke_command_constant_is_defined_in_command_module(self) -> None:
        self.assertEqual(
            PERMISSION_GRANTS_REVOKE_COMMAND,
            "kernel.permission_grants.revoke",
        )

    def test_read_only_permission_package_does_not_import_command_module(self) -> None:
        package_name = "branespace.app.services.governance.permissions"
        command_module_name = f"{package_name}.commands"
        package_module = sys.modules.pop(package_name, None)
        command_module = sys.modules.pop(command_module_name, None)
        try:
            permissions = importlib.import_module(package_name)

            self.assertNotIn(command_module_name, sys.modules)
            self.assertNotIn("grant_permission", permissions.__all__)
            self.assertFalse(hasattr(permissions, "grant_permission"))
        finally:
            sys.modules.pop(package_name, None)
            sys.modules.pop(command_module_name, None)
            if package_module is not None:
                sys.modules[package_name] = package_module
            if command_module is not None:
                sys.modules[command_module_name] = command_module

    def test_invalid_risk_class_writes_no_grants_or_events(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(Path(tmpdir))

            with self.assertRaisesRegex(PermissionGrantCommandError, "risk_class"):
                grant_permission(**command_args(app_home, risk_class="extreme"))

            self.assertEqual(grant_keys(app_home), ())
            self.assertEqual(event_types(app_home), ())


def invalid_database_home(root: Path) -> Path:
    app_home = ensure_home(root / ".branespace")
    with closing(connect_database(database_path(app_home))):
        pass
    return app_home


def grant_keys(app_home: Path) -> tuple[tuple[str, str, str], ...]:
    with closing(connect_database(database_path(app_home))) as connection:
        return tuple(
            (
                grant.caller_plugin_id,
                grant.capability_name,
                grant.risk_class.value,
            )
            for grant in SQLitePermissionGrantStore(connection).list_grants()
        )


def event_types(app_home: Path) -> tuple[str, ...]:
    with closing(connect_database(database_path(app_home))) as connection:
        return tuple(
            event.event_type
            for event in SQLiteEventStore(connection).list_events()
            if event.source == "kernel.permissions"
        )


class _NativeAcknowledgementFault:
    def __init__(self, connection, mode, error_type):
        self.connection, self.mode, self.error_type = connection, mode, error_type
        self.boundaries = []

    def __getattr__(self, name):
        return getattr(self.connection, name)

    def execute(self, query, *args, **kwargs):
        result = self.connection.execute(query, *args, **kwargs)
        statement = str(query).strip().upper()
        self.after_boundary(statement)
        if statement.startswith("INSERT INTO EVENTS"):
            self.after_event_write()
        return result

    def after_boundary(self, statement):
        if statement in {"COMMIT", "ROLLBACK"}:
            self.boundaries.append(statement)
        if statement == self.mode.upper():
            raise self.error_type("synthetic-private-native-permission-detail")

    def after_event_write(self):
        if self.mode == "rollback":
            raise self.error_type("synthetic-private-native-permission-detail")


class _SelectedPermissionApplicationContract:
    def arguments(self, **overrides):
        from tests.support.capabilities.admission import (
            PERMISSION_GATE_CALLER_PLUGIN_ID,
            PERMISSION_GATE_CAPABILITY_NAME,
        )

        result = dict(
            home=self.home,
            storage_provider=self.provider,
            caller_plugin_id=PERMISSION_GATE_CALLER_PLUGIN_ID,
            capability_name=PERMISSION_GATE_CAPABILITY_NAME,
            risk_class="high",
            actor_id="local-operator",
            command_origin=LOCAL_CLI_COMMAND_ORIGIN,
        )
        return dict(result, **overrides)

    def audit(self):
        from branespace.app.services.governance.permissions.audit_queries import (
            list_permission_grant_audit_entries,
        )

        return list_permission_grant_audit_entries(home=self.home, storage_provider=self.provider)

    def grants(self):
        from branespace.app.services.governance.permissions.queries import list_permission_grants

        return list_permission_grants(home=self.home, storage_provider=self.provider)

    def activate_gate(self):
        from branespace.app.services.extensions.management.lifecycle.commands import (
            activate_plugin,
            enable_plugin,
            install_plugin,
        )
        from tests.support.capabilities.admission import (
            PERMISSION_GATE_CALLER_PLUGIN_ID,
            PERMISSION_GATE_PROVIDER_PLUGIN_ID,
            PLUGIN_SOURCE_ROOT,
        )

        for plugin_id in (PERMISSION_GATE_PROVIDER_PLUGIN_ID, PERMISSION_GATE_CALLER_PLUGIN_ID):
            common = dict(
                home=self.home,
                plugin_id=plugin_id,
                command_origin="local.cli",
                storage_provider=self.provider,
            )
            install_plugin(**common, plugin_source_roots=(PLUGIN_SOURCE_ROOT,))
            enable_plugin(**common)
            activate_plugin(**common, plugin_source_roots=(PLUGIN_SOURCE_ROOT,))

    def inspect_authority(self, allowed, state):
        from branespace.app.services.governance.permissions.decision_queries import (
            inspect_permission_decision,
        )
        from branespace.app.services.governance.permissions.promptability_queries import (
            inspect_system_permission_gate_promptability,
        )
        from tests.support.capabilities.admission import (
            PERMISSION_GATE_CALLER_PLUGIN_ID,
            PERMISSION_GATE_CAPABILITY_NAME,
            PLUGIN_SOURCE_ROOT,
        )

        common = dict(
            home=self.home,
            storage_provider=self.provider,
            plugin_source_roots=(PLUGIN_SOURCE_ROOT,),
        )
        decision = inspect_permission_decision(
            **common,
            caller_plugin_id=PERMISSION_GATE_CALLER_PLUGIN_ID,
            capability_name=PERMISSION_GATE_CAPABILITY_NAME,
        )
        self.assertTrue(decision.decision_available, decision)
        self.assertEqual(decision.allowed, allowed)
        preflight = inspect_system_permission_gate_promptability(**common)
        self.assertIsNone(preflight.database_error, preflight)
        self.assertEqual(preflight.permission_allowed, allowed)
        self.assertEqual(preflight.effective_grant_state, state)
        self.assertEqual(preflight.preflight_state, "ready" if allowed else "admission_denied")

    def test_selected_app_lifecycle_decision_preflight_audit_and_reopen(self):
        self.activate_gate()
        self.inspect_authority(False, "absent")
        first = grant_permission(**self.arguments())
        self.assertFalse(first.already_granted)
        self.assertTrue(grant_permission(**self.arguments()).already_granted)
        listing = self.grants()
        self.assertIsNone(listing.database_error)
        self.assertEqual(listing.returned_count, 1)
        self.assertEqual(listing.grants[0].status, "active")
        self.inspect_authority(True, "active")
        self.assertEqual(self.audit().returned_count, 1)
        self.assertFalse(revoke_permission(**self.arguments()).already_revoked)
        self.provider = replace(self.provider)
        self.assertTrue(revoke_permission(**self.arguments()).already_revoked)
        self.inspect_authority(False, "revoked")
        audit = self.audit()
        self.assertIsNone(audit.database_error)
        self.assertEqual(audit.returned_count, 2)
        self.assertEqual([entry.action for entry in audit.entries], ["granted", "revoked"])
        self.assertEqual(self.grants().grants[0].status, "revoked")
        self.assert_storage_location()

    def test_actual_http_reads_use_trusted_selected_provider_and_authority(self):
        from fastapi.testclient import TestClient

        from branespace.app.server.features.governance.permissions.composition import (
            AppPermissionDecisionReader,
            AppPermissionGrantAuditReader,
            AppPermissionGrantReader,
            AppPermissionPromptabilityReader,
        )
        from branespace.app.services.governance.local_access.http_command_authority import (
            LocalHttpCommandAuthorityVerifier,
        )
        from branespace.kernel.domain.substrate.status import KernelStatus
        from branespace.surfaces.http.application.asgi import create_asgi_app
        from branespace.surfaces.http.application.services import HttpServices
        from tests.support.capabilities.admission import (
            PERMISSION_GATE_CALLER_PLUGIN_ID,
            PERMISSION_GATE_CAPABILITY_NAME,
            PLUGIN_SOURCE_ROOT,
        )
        from tests.support.http.fakes import StaticStatusService

        self.activate_gate()
        grant_permission(**self.arguments())
        composition = dict(app_home=self.home, storage_provider=self.provider)
        app = create_asgi_app(
            services=HttpServices(
                status_service=StaticStatusService(KernelStatus(checks=())),
                permission_grant_reader=AppPermissionGrantReader(**composition),
                permission_grant_audit_reader=AppPermissionGrantAuditReader(**composition),
                permission_decision_reader=AppPermissionDecisionReader(
                    **composition, plugin_source_roots=(PLUGIN_SOURCE_ROOT,)
                ),
                permission_promptability_reader=AppPermissionPromptabilityReader(
                    **composition, plugin_source_roots=(PLUGIN_SOURCE_ROOT,)
                ),
                local_http_command_authority_verifier=LocalHttpCommandAuthorityVerifier(
                    expected_token="synthetic-permission-http-token",
                    authority_scope=f"app_home:{self.home}",
                ),
            )
        )
        params = dict(
            caller_plugin_id=PERMISSION_GATE_CALLER_PLUGIN_ID,
            capability_name=PERMISSION_GATE_CAPABILITY_NAME,
        )
        paths = (
            "/api/v1/permission-grants",
            "/api/v1/permission-grants/audit",
            "/api/v1/permission-decisions/inspect",
        )
        headers = {"Authorization": "Bearer synthetic-permission-http-token"}
        with TestClient(app) as client:
            # The historical grants/audit/decision GET policy remains unchanged.
            # Promptability is the existing authenticated permission read surface.
            promptability_path = "/api/v1/permission-promptability/system-gate"
            self.assertEqual(client.get(promptability_path).status_code, 401)
            self.assertEqual(
                client.get(
                    promptability_path, headers={"Authorization": "Bearer wrong"}
                ).status_code,
                401,
            )
            for expected_state, allowed, count in (("active", True, 1), ("revoked", False, 2)):
                if expected_state == "revoked":
                    revoke_permission(**self.arguments())
                responses = tuple(
                    client.get(path, params=params, headers=headers) for path in paths
                )
                self.assertEqual(
                    tuple(response.status_code for response in responses), (200, 200, 200)
                )
                listed, audit, decision = (response.json() for response in responses)
                self.assertIsNone(listed["database_error"])
                self.assertEqual(listed["returned_count"], 1)
                self.assertEqual(listed["grants"][0]["status"], expected_state)
                self.assertIsNone(audit["database_error"])
                self.assertEqual(audit["returned_count"], count)
                self.assertEqual(audit["invalid_entry_count"], 0)
                self.assertIsNone(decision["database_error"])
                self.assertTrue(decision["decision_available"])
                self.assertEqual(decision["allowed"], allowed)
                promptability = client.get(promptability_path, headers=headers)
                self.assertEqual(promptability.status_code, 200)
                self.assertEqual(promptability.json()["permission_allowed"], allowed)
                self.assertEqual(promptability.json()["effective_grant_state"], expected_state)
        self.assert_storage_location()

    def faulty_provider(self, mode):
        owner = self

        class Faulty:
            @contextmanager
            def session(self, *, readonly=False):
                with owner.fault_session(mode, readonly) as (session, fault):
                    owner.fault_connections.append(fault)
                    yield session

        return Faulty()

    def test_actual_committed_grant_and_revoke_lost_ack_remain_unknown(self):
        for operation, expected in ((grant_permission, "active"), (revoke_permission, "revoked")):
            with self.subTest(state=expected):
                with self.assertRaises(PermissionGrantCommandOutcomeUnknown) as failure:
                    operation(**self.arguments(storage_provider=self.faulty_provider("commit")))
                self.assertNotIn(
                    "synthetic-private", "".join(traceback.format_exception(failure.exception))
                )
                self.assertEqual(self.fault_connections[-1].boundaries, ["COMMIT"])
                self.assertEqual(self.grants().grants[0].status, expected)
        self.assertEqual(self.audit().returned_count, 2)
        self.assertEqual(len(self.fault_connections), 2)
        self.assert_storage_location()

    def test_actual_rollback_lost_ack_remains_unknown_without_retry(self):
        with self.assertRaises(PermissionGrantCommandOutcomeUnknown) as failure:
            grant_permission(**self.arguments(storage_provider=self.faulty_provider("rollback")))
        self.assertNotIn(
            "synthetic-private", "".join(traceback.format_exception(failure.exception))
        )
        self.assertEqual(len(self.fault_connections), 1)
        self.assertEqual(self.fault_connections[0].boundaries, ["ROLLBACK"])
        self.assertEqual(self.grants().returned_count, 0)
        self.assertEqual(self.audit().returned_count, 0)
        self.assert_storage_location()


class SelectedSQLitePermissionApplicationTests(
    _SelectedPermissionApplicationContract, unittest.TestCase
):
    native_error = sqlite3.OperationalError

    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.home = initialized_home(Path(directory.name))
        self.selected = select_core_storage(self.home)
        self.addCleanup(self.selected.close)
        self.provider = self.selected.conversation_storage()
        self.fault_connections = []

    @contextmanager
    def fault_session(self, mode, readonly):
        with self.provider.session(readonly=readonly) as session:
            fault = _NativeAcknowledgementFault(session._connection, mode, self.native_error)
            execute = session.transactions._execute_owned_transaction
            append = session.events.append

            def execute_boundary(statement):
                result = execute(statement)
                fault.after_boundary(statement)
                return result

            def append_event(**fields):
                event = append(**fields)
                fault.after_event_write()
                return event

            # Keep the admitted physical participant throughout. Lose only the
            # acknowledgement after the actual native boundary or event write.
            with (
                patch.object(session.transactions, "_execute_owned_transaction", execute_boundary),
                patch.object(session.events, "append", append_event),
            ):
                yield session, fault

    def assert_storage_location(self):
        self.assertEqual(self.provider.path, database_path(self.home))
        self.assertIsNotNone(self.provider.expected_identity)
        self.assertIsNotNone(self.provider.expected_revision)


@unittest.skipUnless(
    os.environ.get("BRANESPACE_TEST_POSTGRES_ENV")
    and os.environ.get("BRANESPACE_TEST_POSTGRES_PORT"),
    "requires explicitly supplied disposable PostgreSQL",
)
class SelectedPostgreSQLPermissionApplicationTests(
    _SelectedPermissionApplicationContract, unittest.TestCase
):
    def setUp(self):
        import psycopg

        from branespace.data_layer.postgresql.agents.composition.provider import (
            PostgreSQLConversationProofProvider,
        )
        from branespace.data_layer.postgresql.database.connection import PostgreSQLDestination
        from branespace.data_layer.postgresql.database.schema import initialize_postgresql_core
        from branespace.kernel.domain.substrate.storage import CoreStoreIdentity

        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.home = Path(directory.name) / "personal-origin"
        self.native_error = psycopg.OperationalError
        self.fault_connections = []
        settings = dict(
            line.split("=", 1)
            for line in Path(os.environ["BRANESPACE_TEST_POSTGRES_ENV"]).read_text().splitlines()
            if "=" in line
        )
        self.destination = PostgreSQLDestination(
            "127.0.0.1",
            int(os.environ["BRANESPACE_TEST_POSTGRES_PORT"]),
            settings["POSTGRES_DB"],
            settings["POSTGRES_USER"],
            "permission_app_" + uuid4().hex,
            lambda: settings["POSTGRES_PASSWORD"],
            local_tcp=True,
        )
        self.addCleanup(self.cleanup_namespace)
        self.identity = CoreStoreIdentity(str(uuid4()), str(uuid4()), str(uuid4()), "a" * 64)
        initialize_postgresql_core(self.destination, self.identity)
        self.provider = PostgreSQLConversationProofProvider(
            self.destination, self.identity.store_id
        )
        with self.provider.session(readonly=True) as session, session.read_snapshot():
            history = session.history.current()
        self.assertEqual(history.identity, self.identity)
        self.provider = replace(self.provider, expected_history=history)

    @contextmanager
    def fault_session(self, mode, readonly):
        from branespace.data_layer.postgresql.agents.composition.session import (
            PostgreSQLConversationSession,
        )

        with self.provider.session(readonly=readonly) as admitted:
            fault = _NativeAcknowledgementFault(admitted._connection, mode, self.native_error)
            yield (
                PostgreSQLConversationSession(
                    fault,
                    self.identity.store_id,
                    expected_history=self.provider.expected_history,
                ),
                fault,
            )

    def assert_storage_location(self):
        self.assertFalse(database_path(self.home).exists())
        self.assertEqual(self.provider.expected_history.identity, self.identity)

    def cleanup_namespace(self):
        from psycopg import sql

        from branespace.data_layer.postgresql.database.connection import open_connection

        with open_connection(self.destination, namespace_required=False) as connection:
            connection.execute(
                sql.SQL("DROP SCHEMA IF EXISTS {} CASCADE").format(
                    sql.Identifier(self.destination.namespace)
                )
            )
            self.assertIsNone(
                connection.execute(
                    "SELECT 1 FROM pg_namespace WHERE nspname = %s", (self.destination.namespace,)
                ).fetchone()
            )


if __name__ == "__main__":
    unittest.main()
