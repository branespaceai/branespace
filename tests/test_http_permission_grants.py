from __future__ import annotations

import tempfile
import unittest
from contextlib import closing
from pathlib import Path

from fastapi.testclient import TestClient

from branespace.app.server.permissions import AppPermissionGrantAuditReader
from branespace.bootstrap.home.paths import ensure_home
from branespace.data_layer.sqlite.database.manager import (
    connect_database,
    database_path,
    initialize_database,
)
from branespace.data_layer.sqlite.events.store import SQLiteEventStore
from branespace.data_layer.sqlite.permissions.store import SQLitePermissionGrantStore
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.kernel.domain.permissions import (
    PERMISSION_EVENT_SOURCE,
    PERMISSION_GRANTED_EVENT_TYPE,
    PermissionGrantRecord,
    RiskClass,
)
from branespace.kernel.services.permissions.grants import PermissionGrantService


class HttpPermissionGrantSurfaceTests(unittest.TestCase):
    def test_permission_grants_endpoint_returns_bounded_filtered_grants(self) -> None:
        from branespace.app.server.main import create_server_app

        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = ensure_home(Path(tmpdir) / ".branespace")
            initialize_database(app_home)
            expected = grant_permission(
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

            response = TestClient(create_server_app(app_home=app_home)).get(
                "/api/v1/permission-grants",
                params={
                    "caller_plugin_id": "core.chat",
                    "limit": 1,
                },
            )

            self.assertEqual(response.status_code, 200)
            self.assertEqual(
                response.json(),
                {
                    "app_home": str(app_home),
                    "database_error": None,
                    "caller_plugin_id": "core.chat",
                    "capability_name": None,
                    "limit": 1,
                    "returned_count": 1,
                    "grants": [grant_response(expected)],
                },
            )

    def test_permission_grants_endpoint_reports_missing_database_without_creating_it(
        self,
    ) -> None:
        from branespace.app.server.main import create_server_app

        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = ensure_home(Path(tmpdir) / ".branespace")

            response = TestClient(create_server_app(app_home=app_home)).get(
                "/api/v1/permission-grants",
                params={"capability_name": "filesystem.read"},
            )

            self.assertEqual(response.status_code, 200)
            self.assertEqual(
                response.json(),
                {
                    "app_home": str(app_home),
                    "database_error": "database missing",
                    "caller_plugin_id": None,
                    "capability_name": "filesystem.read",
                    "limit": 50,
                    "returned_count": 0,
                    "grants": [],
                },
            )
            self.assertFalse(database_path(app_home).exists())

    def test_permission_grants_endpoint_rejects_invalid_limit(self) -> None:
        from branespace.app.server.main import create_server_app

        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = ensure_home(Path(tmpdir) / ".branespace")

            response = TestClient(create_server_app(app_home=app_home)).get(
                "/api/v1/permission-grants",
                params={"limit": 0},
            )

            self.assertEqual(response.status_code, 422)

    def test_permission_grants_endpoint_returns_revoked_lifecycle_fields(self) -> None:
        from branespace.app.server.main import create_server_app

        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = ensure_home(Path(tmpdir) / ".branespace")
            initialize_database(app_home)
            grant_permission(
                app_home,
                caller_plugin_id="core.chat",
                capability_name="filesystem.write",
                risk_class=RiskClass.HIGH,
            )
            revoke_permission(
                app_home,
                caller_plugin_id="core.chat",
                capability_name="filesystem.write",
                risk_class=RiskClass.HIGH,
            )

            response = TestClient(create_server_app(app_home=app_home)).get(
                "/api/v1/permission-grants",
                params={"caller_plugin_id": "core.chat"},
            )

            self.assertEqual(response.status_code, 200)
            grant = response.json()["grants"][0]
            self.assertEqual(grant["status"], "revoked")
            self.assertEqual(grant["revoked_by"], "system")
            self.assertIsNotNone(grant["revoked_at"])

    def test_app_server_permission_grant_audit_reader_projects_query_result(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = ensure_home(Path(tmpdir) / ".branespace")
            initialize_database(app_home)
            grant = grant_permission(
                app_home,
                caller_plugin_id="core.chat",
                capability_name="filesystem.write",
                risk_class=RiskClass.HIGH,
            )
            revoke_permission(
                app_home,
                caller_plugin_id="core.chat",
                capability_name="filesystem.write",
                risk_class=RiskClass.HIGH,
            )

            result = AppPermissionGrantAuditReader(app_home=app_home).list_audit_entries(
                after_sequence=0,
                limit=50,
                caller_plugin_id=None,
                capability_name=None,
            )
            expected_grant_event_id = grant_event_id(app_home, grant)

        self.assertEqual(result.app_home, str(app_home))
        self.assertEqual(result.database_error, None)
        self.assertEqual(result.after_sequence, 0)
        self.assertEqual(result.limit, 50)
        self.assertEqual(result.caller_plugin_id, None)
        self.assertEqual(result.capability_name, None)
        self.assertEqual(result.returned_count, 2)
        self.assertEqual(result.invalid_entry_count, 0)
        self.assertEqual(result.invalid_entries, ())
        self.assertEqual(len(result.entries), 2)
        self.assertEqual([entry.action for entry in result.entries], ["granted", "revoked"])
        self.assertEqual(result.entries[0].actor_id, "system")
        self.assertEqual(result.entries[0].source, PERMISSION_EVENT_SOURCE)
        self.assertEqual(result.entries[0].caller_plugin_id, "core.chat")
        self.assertEqual(result.entries[0].capability_name, "filesystem.write")
        self.assertEqual(result.entries[0].risk_class, "high")
        self.assertEqual(result.entries[0].event_id, expected_grant_event_id)

    def test_permission_grant_audit_endpoint_returns_typed_history_response(self) -> None:
        from branespace.app.server.main import create_server_app

        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = ensure_home(Path(tmpdir) / ".branespace")
            initialize_database(app_home)
            grant_permission(
                app_home,
                caller_plugin_id="core.chat",
                capability_name="filesystem.write",
                risk_class=RiskClass.HIGH,
            )
            revoke_permission(
                app_home,
                caller_plugin_id="core.chat",
                capability_name="filesystem.write",
                risk_class=RiskClass.HIGH,
            )
            grant_permission(
                app_home,
                caller_plugin_id="core.chat",
                capability_name="filesystem.write",
                risk_class=RiskClass.HIGH,
            )

            response = TestClient(create_server_app(app_home=app_home)).get(
                "/api/v1/permission-grants/audit"
            )
            body = response.json()

        self.assertEqual(response.status_code, 200)
        self.assertEqual(body["app_home"], str(app_home))
        self.assertEqual(body["database_error"], None)
        self.assertEqual(body["after_sequence"], 0)
        self.assertEqual(body["limit"], 50)
        self.assertEqual(body["caller_plugin_id"], None)
        self.assertEqual(body["capability_name"], None)
        self.assertEqual(body["returned_count"], 3)
        self.assertEqual(body["invalid_entry_count"], 0)
        self.assertEqual(body["invalid_entries"], [])
        self.assertEqual(
            [entry["action"] for entry in body["entries"]],
            ["granted", "revoked", "granted"],
        )
        self.assertEqual(
            [entry["caller_plugin_id"] for entry in body["entries"]],
            ["core.chat", "core.chat", "core.chat"],
        )
        self.assertEqual(body["entries"][0]["risk_class"], "high")

    def test_permission_grant_audit_endpoint_filters_and_paginates(self) -> None:
        from branespace.app.server.main import create_server_app

        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = ensure_home(Path(tmpdir) / ".branespace")
            initialize_database(app_home)
            grant_permission(
                app_home,
                caller_plugin_id="core.chat",
                capability_name="filesystem.write",
                risk_class=RiskClass.HIGH,
            )
            mail_grant = grant_permission(
                app_home,
                caller_plugin_id="core.mail",
                capability_name="network.send",
                risk_class=RiskClass.HIGH,
            )

            response = TestClient(create_server_app(app_home=app_home)).get(
                "/api/v1/permission-grants/audit",
                params={
                    "caller_plugin_id": "core.mail",
                    "capability_name": "network.send",
                    "limit": 1,
                },
            )
            body = response.json()

        self.assertEqual(response.status_code, 200)
        self.assertEqual(body["caller_plugin_id"], "core.mail")
        self.assertEqual(body["capability_name"], "network.send")
        self.assertEqual(body["limit"], 1)
        self.assertEqual(body["returned_count"], 1)
        self.assertEqual(len(body["entries"]), 1)
        self.assertEqual(body["entries"][0]["caller_plugin_id"], mail_grant.caller_plugin_id)
        self.assertEqual(body["entries"][0]["capability_name"], mail_grant.capability_name)

    def test_permission_grant_audit_endpoint_reports_missing_database_without_creating_it(
        self,
    ) -> None:
        from branespace.app.server.main import create_server_app

        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = Path(tmpdir) / ".branespace"

            response = TestClient(create_server_app(app_home=app_home)).get(
                "/api/v1/permission-grants/audit"
            )
            body = response.json()

        self.assertEqual(response.status_code, 200)
        self.assertEqual(body["database_error"], "database does not exist.")
        self.assertEqual(body["returned_count"], 0)
        self.assertEqual(body["invalid_entry_count"], 0)
        self.assertEqual(body["entries"], [])
        self.assertEqual(body["invalid_entries"], [])
        self.assertFalse(database_path(app_home).exists())
        self.assertFalse(app_home.exists())

    def test_permission_grant_audit_endpoint_rejects_invalid_query_parameters(
        self,
    ) -> None:
        from branespace.app.server.main import create_server_app

        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = ensure_home(Path(tmpdir) / ".branespace")
            initialize_database(app_home)
            client = TestClient(create_server_app(app_home=app_home))

            invalid_params = (
                {"after_sequence": -1},
                {"limit": 0},
                {"limit": 101},
                {"caller_plugin_id": ""},
                {"caller_plugin_id": " core.chat"},
                {"capability_name": ""},
                {"capability_name": "filesystem.write "},
            )
            for params in invalid_params:
                with self.subTest(params=params):
                    self.assertEqual(
                        client.get(
                            "/api/v1/permission-grants/audit",
                            params=params,
                        ).status_code,
                        422,
                    )


def grant_event_id(app_home: Path, grant: PermissionGrantRecord) -> str:
    with closing(connect_database(database_path(app_home))) as connection:
        events = SQLiteEventStore(connection).list_events()
    for event in events:
        if (
            event.event_type == PERMISSION_GRANTED_EVENT_TYPE
            and event.payload["caller_plugin_id"] == grant.caller_plugin_id
            and event.payload["capability_name"] == grant.capability_name
            and event.payload["risk_class"] == grant.risk_class.value
        ):
            return event.id
    raise AssertionError("permission grant event was not found")


def grant_permission(
    app_home: Path,
    *,
    caller_plugin_id: str,
    capability_name: str,
    risk_class: RiskClass,
) -> PermissionGrantRecord:
    with closing(connect_database(database_path(app_home))) as connection:
        return PermissionGrantService(
            grants=SQLitePermissionGrantStore(connection),
            events=SQLiteEventStore(connection),
            transactions=SQLiteUnitOfWork(connection),
        ).grant(
            caller_plugin_id=caller_plugin_id,
            capability_name=capability_name,
            risk_class=risk_class,
            actor_id="system",
        )


def revoke_permission(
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
        ).revoke(
            caller_plugin_id=caller_plugin_id,
            capability_name=capability_name,
            risk_class=risk_class,
            actor_id="system",
        )


def grant_response(grant: PermissionGrantRecord) -> dict[str, object]:
    return {
        "caller_plugin_id": grant.caller_plugin_id,
        "capability_name": grant.capability_name,
        "risk_class": grant.risk_class.value,
        "granted_by": grant.granted_by,
        "granted_at": grant.granted_at,
        "status": grant.status.value,
        "revoked_by": grant.revoked_by,
        "revoked_at": grant.revoked_at,
    }


if __name__ == "__main__":
    unittest.main()
