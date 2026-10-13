from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from typing import Any
from unittest.mock import patch

from fastapi.testclient import TestClient
from pydantic import ValidationError

from branespace.app.server.features.governance.connections.composition import (
    AppConnectionCommand,
    AppConnectionReader,
)
from branespace.kernel.domain.substrate.connections import CONNECTION_CREATED_EVENT_TYPE
from branespace.kernel.domain.substrate.status import (
    KernelStatus,
    StatusCheck,
    StatusState,
)
from branespace.surfaces.http.application.asgi import create_asgi_app
from branespace.surfaces.http.application.services import HttpServices
from branespace.surfaces.http.features.governance.connections.contracts import (
    ConnectionCommandProjection,
    ConnectionDefaultCommandProjection,
    ConnectionDefaultProjection,
    ConnectionListProjection,
    ConnectionReaderUnavailable,
    ConnectionRecordProjection,
)
from branespace.surfaces.http.features.governance.connections.schemas import (
    ConnectionCommandResponse,
    ConnectionCreateRequest,
    ConnectionDefaultCommandResponse,
    ConnectionDefaultSetRequest,
    ConnectionListResponse,
    ConnectionUpdateRequest,
)
from tests.support.connections.fixtures import (
    LOCAL_HTTP_EVENT_ORIGIN,
    OPENAI_CONNECTION_TYPE_ID,
    PLUGIN_SOURCE_ROOTS,
    activate_openai_plugin,
    connection_record_projection,
    initialized_home,
    read_events,
)
from tests.support.http.fakes import FakeAuthorityVerifier, StaticStatusService
from tests.support.http.local_server import create_server_app_with_local_secret
from tests.support.substrate.home import sqlite_storage_provider

AUTHORIZATION = {"Authorization": "Bearer local-secret"}
IDEMPOTENCY = {"Idempotency-Key": "request-1"}
DEFAULT_CONNECTION = object()
DEFAULT_VERIFIER = object()


class HttpConnectionContractSchemaTests(unittest.TestCase):
    def test_connection_list_response_schema_projects_bounded_shape(self) -> None:
        response = ConnectionListResponse.from_projection(
            ConnectionListProjection(
                schema_version=1,
                returned_count=1,
                default_count=0,
                connections=(
                    connection_record_projection(
                        settings={"base_url": "https://api.openai.com/v1"},
                        secret_refs={"api_key": "env:OPENAI_API_KEY"},
                    ),
                ),
                defaults=(),
            )
        )

        self.assertEqual(response.schema_version, 1)
        self.assertEqual(response.returned_count, 1)
        self.assertEqual(response.default_count, 0)
        self.assertEqual(response.connections[0].connection_type_id, OPENAI_CONNECTION_TYPE_ID)
        self.assertNotIn("raw-secret-sentinel", response.model_dump_json())

    def test_connection_response_schema_projects_non_secret_connection_result(self) -> None:
        projection = ConnectionCommandProjection(
            command_name="kernel.connections.create",
            command_origin="local.http",
            result_state="completed",
            result_reason="connection command completed.",
            idempotency_state="reserved",
            idempotency_reason="reserved idempotency key.",
            idempotency_record_state="completed",
            idempotency_failure_category=None,
            idempotency_failure_reason=None,
            event_type=CONNECTION_CREATED_EVENT_TYPE,
            already_disabled=False,
            already_deleted=False,
            connection=connection_record_projection(
                settings={"base_url": "https://api.openai.com/v1"},
                secret_refs={"api_key": "env:OPENAI_API_KEY"},
            ),
        )

        response = ConnectionCommandResponse.from_projection(projection)
        dumped = response.model_dump()
        response_json = response.model_dump_json()

        self.assertEqual(dumped["connection"]["secret_refs"], {"api_key": "env:OPENAI_API_KEY"})
        self.assertNotIn("raw-secret-sentinel", response_json)
        self.assertNotIn("secret_value", response_json)
        self.assertNotIn("secret_values", response_json)
        self.assert_no_field_named_secret_value(dumped)

    def test_connection_request_schemas_forbid_extra_fields(self) -> None:
        accepted_create = ConnectionCreateRequest(
            connection_type_id=OPENAI_CONNECTION_TYPE_ID,
            display_name="OpenAI",
            settings={},
            secret_refs={"api_key": "env:OPENAI_API_KEY"},
        )
        accepted_update = ConnectionUpdateRequest(
            display_name="OpenAI updated",
            settings={"base_url": "https://api.openai.com/v1"},
            secret_refs={"api_key": "env:OPENAI_API_KEY"},
        )
        accepted_default = ConnectionDefaultSetRequest(
            connection_type_id=OPENAI_CONNECTION_TYPE_ID,
            connection_id="conn_0123456789abcdef0123456789abcdef",
        )

        self.assertEqual(accepted_create.display_name, "OpenAI")
        self.assertEqual(accepted_update.settings["base_url"], "https://api.openai.com/v1")
        self.assertEqual(
            accepted_default.connection_id,
            "conn_0123456789abcdef0123456789abcdef",
        )
        with self.assertRaises(ValidationError):
            ConnectionCreateRequest(
                connection_type_id=OPENAI_CONNECTION_TYPE_ID,
                display_name="OpenAI",
                settings={},
                secret_refs={"api_key": "env:OPENAI_API_KEY"},
                secret_value="raw-secret-sentinel",
            )
        with self.assertRaises(ValidationError):
            ConnectionUpdateRequest(
                display_name="OpenAI updated",
                settings={},
                secret_refs={"api_key": "env:OPENAI_API_KEY"},
                secret_values={"api_key": "raw-secret-sentinel"},
            )
        with self.assertRaises(ValidationError):
            ConnectionDefaultSetRequest(
                connection_type_id=OPENAI_CONNECTION_TYPE_ID,
                connection_id="conn_0123456789abcdef0123456789abcdef",
                command_origin="local.http",
            )

    def test_connection_default_response_projects_bounded_result(self) -> None:
        projection = ConnectionDefaultCommandProjection(
            command_name="kernel.connections.default_set",
            command_origin="local.http",
            result_state="completed",
            result_reason="connection command completed.",
            idempotency_state="reserved",
            idempotency_reason="reserved idempotency key.",
            idempotency_record_state="completed",
            idempotency_failure_category=None,
            idempotency_failure_reason=None,
            connection_type_id=OPENAI_CONNECTION_TYPE_ID,
            connection_id="conn_0123456789abcdef0123456789abcdef",
            set_at="2026-07-03T00:00:00Z",
        )

        response = ConnectionDefaultCommandResponse.from_projection(projection)

        self.assertEqual(response.connection_type_id, OPENAI_CONNECTION_TYPE_ID)
        self.assertNotIn("secret_value", response.model_dump_json())

    def test_app_connection_command_projects_local_http_service_result(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(Path(tmpdir))
            activate_openai_plugin(app_home)

            projection = AppConnectionCommand(
                storage_provider=sqlite_storage_provider(app_home),
                app_home=app_home,
                plugin_source_roots=PLUGIN_SOURCE_ROOTS,
            ).create(
                authority_scope=f"app_home:{app_home}",
                idempotency_key="create-1",
                connection_type_id=OPENAI_CONNECTION_TYPE_ID,
                display_name="OpenAI from HTTP adapter",
                settings={},
                secret_refs={"api_key": "env:OPENAI_API_KEY"},
            )

        self.assertEqual(projection.result_state, "completed")
        self.assertEqual(projection.event_type, CONNECTION_CREATED_EVENT_TYPE)
        self.assertIsNotNone(projection.connection)
        self.assertEqual(projection.connection.connection_type_id, OPENAI_CONNECTION_TYPE_ID)

    def assert_no_field_named_secret_value(self, value: object) -> None:
        if isinstance(value, dict):
            self.assertNotIn("secret_value", value)
            self.assertNotIn("secret_values", value)
            for nested in value.values():
                self.assert_no_field_named_secret_value(nested)
        elif isinstance(value, list | tuple):
            for nested in value:
                self.assert_no_field_named_secret_value(nested)


class HttpConnectionRouteTests(unittest.TestCase):
    def test_get_connections_smoke_lists_record_and_resolved_default(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(Path(tmpdir))
            activate_openai_plugin(app_home)
            client = TestClient(
                create_server_app_with_local_secret(
                    app_home=app_home,
                    plugin_source_roots=PLUGIN_SOURCE_ROOTS,
                )
            )
            created = client.post(
                "/api/v1/connections",
                headers={**AUTHORIZATION, "Idempotency-Key": "connection-list-create"},
                json=valid_connection_create_body(),
            )
            connection_id = created.json()["connection"]["connection_id"]
            default = client.put(
                "/api/v1/connection-defaults/global",
                headers={**AUTHORIZATION, "Idempotency-Key": "connection-list-default"},
                json={
                    "connection_type_id": OPENAI_CONNECTION_TYPE_ID,
                    "connection_id": connection_id,
                },
            )

            response = client.get("/api/v1/connections", headers=AUTHORIZATION)

        self.assertEqual(created.status_code, 201)
        self.assertEqual(default.status_code, 200)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.headers["cache-control"], "no-store")
        body = response.json()
        self.assertEqual(body["schema_version"], 1)
        self.assertEqual(body["returned_count"], 1)
        self.assertEqual(body["default_count"], 1)
        self.assertEqual(body["connections"][0]["connection_id"], connection_id)
        self.assertEqual(
            body["defaults"],
            [
                {
                    "connection_type_id": OPENAI_CONNECTION_TYPE_ID,
                    "connection_id": connection_id,
                    "available": True,
                    "reason": None,
                }
            ],
        )

    def test_get_connections_requires_authority_before_reader(self) -> None:
        reader = FakeConnectionReader()

        response = TestClient(create_connection_route_app(command=None, reader=reader)).get(
            "/api/v1/connections"
        )

        self.assertEqual(response.status_code, 401)
        self.assertEqual(response.headers["cache-control"], "no-store")
        self.assertEqual(reader.calls, 0)

    def test_get_connections_rejects_query_and_idempotency_headers(self) -> None:
        reader = FakeConnectionReader()
        client = TestClient(create_connection_route_app(command=None, reader=reader))

        with_query = client.get("/api/v1/connections?limit=1", headers=AUTHORIZATION)
        with_idempotency = client.get(
            "/api/v1/connections",
            headers={**AUTHORIZATION, **IDEMPOTENCY},
        )

        self.assertEqual(with_query.status_code, 422)
        self.assertEqual(with_idempotency.status_code, 422)
        self.assertEqual(reader.calls, 0)

    def test_get_connections_maps_reader_unavailability_to_bounded_503(self) -> None:
        reader = FakeConnectionReader(unavailable=True)

        response = TestClient(create_connection_route_app(command=None, reader=reader)).get(
            "/api/v1/connections", headers=AUTHORIZATION
        )

        self.assertEqual(response.status_code, 503)
        self.assertEqual(response.headers["cache-control"], "no-store")
        self.assertEqual(
            response.json(),
            {"detail": "Connection records are temporarily unavailable."},
        )

    def test_app_connection_reader_rejects_unbounded_record_projection(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(Path(tmpdir))
            activate_openai_plugin(app_home)
            AppConnectionCommand(
                storage_provider=sqlite_storage_provider(app_home),
                app_home=app_home,
                plugin_source_roots=PLUGIN_SOURCE_ROOTS,
            ).create(
                authority_scope=f"app_home:{app_home}",
                idempotency_key="bounded-reader-create",
                connection_type_id=OPENAI_CONNECTION_TYPE_ID,
                display_name="OpenAI",
                settings={},
                secret_refs={"api_key": "env:OPENAI_API_KEY"},
            )
            reader = AppConnectionReader(
                storage_provider=sqlite_storage_provider(app_home),
                app_home=app_home,
                plugin_source_roots=PLUGIN_SOURCE_ROOTS,
            )
            projection = reader.list_connections()

            self.assertEqual(
                projection.defaults,
                (
                    ConnectionDefaultProjection(
                        connection_type_id=OPENAI_CONNECTION_TYPE_ID,
                        connection_id=None,
                        available=False,
                        reason="no default connection",
                    ),
                ),
            )

            with (
                patch(
                    "branespace.app.server.features.governance.connections.composition."
                    "MAX_CONNECTION_PROJECTION_RECORDS",
                    0,
                ),
                self.assertRaises(ConnectionReaderUnavailable),
            ):
                reader.list_connections()

    def test_post_connection_smoke_uses_real_server_app_service(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(Path(tmpdir))
            activate_openai_plugin(app_home)

            response = TestClient(
                create_server_app_with_local_secret(
                    app_home=app_home,
                    plugin_source_roots=PLUGIN_SOURCE_ROOTS,
                )
            ).post(
                "/api/v1/connections",
                headers={**AUTHORIZATION, "Idempotency-Key": "connection-smoke-1"},
                json=valid_connection_create_body(),
            )
            events = read_events(app_home)

        self.assertEqual(response.status_code, 201)
        body = response.json()
        connection = body["connection"]
        self.assertEqual(body["command_origin"], "local.http")
        self.assertEqual(body["result_state"], "completed")
        self.assertEqual(body["idempotency_record_state"], "completed")
        self.assertEqual(body["event_type"], CONNECTION_CREATED_EVENT_TYPE)
        self.assertEqual(connection["status"], "active")
        self.assertTrue(connection["connection_id"].startswith("conn_"))
        self.assertEqual(connection["connection_type_id"], OPENAI_CONNECTION_TYPE_ID)
        self.assertEqual(connection["declaring_plugin_id"], "ai.branespace.provider.openai")
        self.assertTrue(connection["connection_type_digest"].startswith("sha256:"))
        self.assertEqual(len(connection["connection_type_digest"]), 71)
        self.assertEqual(connection["secret_refs"], {"api_key": "env:OPENAI_API_KEY"})
        self.assertNotIn("raw-secret-sentinel", response.text)
        self.assertNotIn("secret_value", response.text)
        self.assertEqual(events[-1].event_type, CONNECTION_CREATED_EVENT_TYPE)
        self.assertEqual(events[-1].payload["origin"], LOCAL_HTTP_EVENT_ORIGIN)

    def test_post_connection_requires_authority_before_body_parse(self) -> None:
        response = TestClient(create_connection_route_app(command=None, verifier=None)).post(
            "/api/v1/connections",
            headers=IDEMPOTENCY,
            content="raw-secret-sentinel-not-json",
        )

        self.assertEqual(response.status_code, 503)
        self.assertNotIn("raw-secret-sentinel-not-json", response.text)

    def test_post_connection_rejects_invalid_authority_before_body_parse(self) -> None:
        command = FakeConnectionCommand()

        response = TestClient(
            create_connection_route_app(
                command=command,
                verifier=FakeAuthorityVerifier(allowed=False),
            )
        ).post(
            "/api/v1/connections",
            headers={**AUTHORIZATION, **IDEMPOTENCY},
            content="raw-secret-sentinel-not-json",
        )

        self.assertEqual(response.status_code, 401)
        self.assertEqual(command.calls, [])
        self.assertNotIn("raw-secret-sentinel-not-json", response.text)

    def test_post_connection_rejects_duplicate_authority_headers(self) -> None:
        command = FakeConnectionCommand()
        response = TestClient(create_connection_route_app(command=command)).post(
            "/api/v1/connections",
            headers=[
                ("Authorization", "Bearer local-secret"),
                ("Authorization", "Bearer second"),
                ("Idempotency-Key", "connection-duplicate-auth"),
            ],
            json=valid_connection_create_body(),
        )
        self.assertEqual(response.status_code, 401)
        self.assertEqual(command.calls, [])

    def test_post_connection_rejects_duplicate_idempotency_headers(self) -> None:
        command = FakeConnectionCommand()
        response = TestClient(create_connection_route_app(command=command)).post(
            "/api/v1/connections",
            headers=[
                ("Authorization", "Bearer local-secret"),
                ("Idempotency-Key", "connection-one"),
                ("Idempotency-Key", "connection-two"),
            ],
            json=valid_connection_create_body(),
        )
        self.assertEqual(response.status_code, 422)
        self.assertEqual(command.calls, [])

    def test_post_connection_requires_idempotency_key_before_body_parse(self) -> None:
        command = FakeConnectionCommand()

        response = TestClient(create_connection_route_app(command=command)).post(
            "/api/v1/connections",
            headers=AUTHORIZATION,
            content="raw-secret-sentinel-not-json",
        )

        self.assertEqual(response.status_code, 422)
        self.assertEqual(command.calls, [])
        self.assertNotIn("raw-secret-sentinel-not-json", response.text)

    def test_post_connection_success_returns_201_and_calls_command(self) -> None:
        command = FakeConnectionCommand()

        response = TestClient(create_connection_route_app(command=command)).post(
            "/api/v1/connections",
            headers={**AUTHORIZATION, **IDEMPOTENCY},
            json=valid_connection_create_body(),
        )

        self.assertEqual(response.status_code, 201)
        body = response.json()
        self.assertEqual(body["result_state"], "completed")
        self.assertEqual(body["connection"]["connection_type_id"], OPENAI_CONNECTION_TYPE_ID)
        self.assertEqual(
            command.calls,
            [
                (
                    "create",
                    {
                        "authority_scope": "local-node:test",
                        "idempotency_key": "request-1",
                        "connection_type_id": OPENAI_CONNECTION_TYPE_ID,
                        "display_name": "OpenAI",
                        "settings": {},
                        "secret_refs": {"api_key": "env:OPENAI_API_KEY"},
                    },
                )
            ],
        )

    def test_post_connection_duplicate_completed_returns_200_without_connection_body(
        self,
    ) -> None:
        command = FakeConnectionCommand(
            create_projection=connection_command_projection(
                result_state="duplicate_completed",
                connection=None,
            )
        )

        response = TestClient(create_connection_route_app(command=command)).post(
            "/api/v1/connections",
            headers={**AUTHORIZATION, **IDEMPOTENCY},
            json=valid_connection_create_body(),
        )

        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertEqual(body["result_state"], "duplicate_completed")
        self.assertIsNone(body["connection"])

    def test_post_connection_conflict_returns_409(self) -> None:
        command = FakeConnectionCommand(
            create_projection=connection_command_projection(
                result_state="idempotency_conflict",
                connection=None,
            )
        )

        response = TestClient(create_connection_route_app(command=command)).post(
            "/api/v1/connections",
            headers={**AUTHORIZATION, **IDEMPOTENCY},
            json=valid_connection_create_body(),
        )

        self.assertEqual(response.status_code, 409)
        self.assertEqual(response.json()["result_state"], "idempotency_conflict")

    def test_update_disable_delete_and_default_routes_call_expected_methods(self) -> None:
        command = FakeConnectionCommand()
        client = TestClient(create_connection_route_app(command=command))
        connection_id = "conn_0123456789abcdef0123456789abcdef"

        update = client.put(
            f"/api/v1/connections/{connection_id}",
            headers={**AUTHORIZATION, **IDEMPOTENCY},
            json=valid_connection_update_body(),
        )
        disable = client.post(
            f"/api/v1/connections/{connection_id}/disable",
            headers={**AUTHORIZATION, "Idempotency-Key": "request-2"},
        )
        delete = client.delete(
            f"/api/v1/connections/{connection_id}",
            headers={**AUTHORIZATION, "Idempotency-Key": "request-3"},
        )
        default = client.put(
            "/api/v1/connection-defaults/global",
            headers={**AUTHORIZATION, "Idempotency-Key": "request-4"},
            json={
                "connection_type_id": OPENAI_CONNECTION_TYPE_ID,
                "connection_id": connection_id,
            },
        )

        self.assertEqual(update.status_code, 200)
        self.assertEqual(disable.status_code, 200)
        self.assertEqual(delete.status_code, 200)
        self.assertEqual(default.status_code, 200)
        self.assertEqual(
            [call[0] for call in command.calls],
            ["update", "disable", "delete", "set_global_default"],
        )
        self.assertEqual(command.calls[0][1]["connection_id"], connection_id)
        self.assertEqual(command.calls[1][1]["connection_id"], connection_id)
        self.assertEqual(command.calls[2][1]["connection_id"], connection_id)
        self.assertEqual(command.calls[3][1]["connection_id"], connection_id)
        self.assertEqual(command.calls[0][1]["authority_scope"], "local-node:test")
        self.assertEqual(command.calls[1][1]["authority_scope"], "local-node:test")
        self.assertEqual(command.calls[2][1]["authority_scope"], "local-node:test")
        self.assertEqual(command.calls[3][1]["authority_scope"], "local-node:test")
        self.assertEqual(command.calls[0][1]["idempotency_key"], "request-1")
        self.assertEqual(command.calls[1][1]["idempotency_key"], "request-2")
        self.assertEqual(command.calls[2][1]["idempotency_key"], "request-3")
        self.assertEqual(command.calls[3][1]["idempotency_key"], "request-4")
        self.assertEqual(
            command.calls[3][1]["connection_type_id"],
            OPENAI_CONNECTION_TYPE_ID,
        )

    def test_update_disable_delete_and_default_require_idempotency_before_command(
        self,
    ) -> None:
        command = FakeConnectionCommand()
        client = TestClient(create_connection_route_app(command=command))
        connection_id = "conn_0123456789abcdef0123456789abcdef"

        update = client.put(
            f"/api/v1/connections/{connection_id}",
            headers=AUTHORIZATION,
            content="raw-secret-sentinel-not-json",
        )
        disable = client.post(
            f"/api/v1/connections/{connection_id}/disable",
            headers=AUTHORIZATION,
        )
        delete = client.delete(
            f"/api/v1/connections/{connection_id}",
            headers=AUTHORIZATION,
        )
        default = client.put(
            "/api/v1/connection-defaults/global",
            headers=AUTHORIZATION,
            content="raw-secret-sentinel-not-json",
        )

        self.assertEqual(update.status_code, 422)
        self.assertEqual(disable.status_code, 422)
        self.assertEqual(delete.status_code, 422)
        self.assertEqual(default.status_code, 422)
        self.assertEqual(command.calls, [])
        self.assertNotIn("raw-secret-sentinel-not-json", update.text)
        self.assertNotIn("raw-secret-sentinel-not-json", default.text)

    def test_connection_route_extra_fields_are_sanitized(self) -> None:
        command = FakeConnectionCommand()
        body = valid_connection_create_body()
        body["secret_value"] = "raw-secret-sentinel"

        response = TestClient(create_connection_route_app(command=command)).post(
            "/api/v1/connections",
            headers={**AUTHORIZATION, **IDEMPOTENCY},
            json=body,
        )

        self.assertEqual(response.status_code, 422)
        self.assertEqual(command.calls, [])
        self.assertNotIn("raw-secret-sentinel", response.text)
        self.assertNotIn("secret_value", response.text)

    def test_connection_command_rejection_maps_to_sanitized_422(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(Path(tmpdir))
            command = AppConnectionCommand(
                storage_provider=sqlite_storage_provider(app_home),
                app_home=app_home,
                plugin_source_roots=PLUGIN_SOURCE_ROOTS,
            )

            body = valid_connection_create_body()
            body["secret_refs"] = {"api_key": "sk-live-not-for-output"}
            response = TestClient(create_connection_route_app(command=command)).post(
                "/api/v1/connections",
                headers={**AUTHORIZATION, **IDEMPOTENCY},
                json=body,
            )

        self.assertEqual(response.status_code, 422)
        self.assertNotIn("sk-live-not-for-output", response.text)
        self.assertNotIn("raw-secret-sentinel", response.text)


def valid_connection_create_body() -> dict[str, object]:
    return {
        "connection_type_id": OPENAI_CONNECTION_TYPE_ID,
        "display_name": "OpenAI",
        "settings": {},
        "secret_refs": {"api_key": "env:OPENAI_API_KEY"},
    }


def valid_connection_update_body() -> dict[str, object]:
    return {
        "display_name": "OpenAI updated",
        "settings": {"base_url": "https://api.openai.com/v1"},
        "secret_refs": {"api_key": "env:OPENAI_API_KEY"},
    }


def connection_command_projection(
    *,
    result_state: str = "completed",
    connection: ConnectionRecordProjection | None | object = DEFAULT_CONNECTION,
) -> ConnectionCommandProjection:
    return ConnectionCommandProjection(
        command_name="kernel.connections.create",
        command_origin="local.http",
        result_state=result_state,
        result_reason="connection command completed.",
        idempotency_state="reserved",
        idempotency_reason="reserved idempotency key.",
        idempotency_record_state="completed",
        idempotency_failure_category=None,
        idempotency_failure_reason=None,
        event_type=CONNECTION_CREATED_EVENT_TYPE if result_state == "completed" else None,
        already_disabled=False,
        already_deleted=False,
        connection=connection
        if isinstance(connection, ConnectionRecordProjection) or connection is None
        else connection_record_projection(
            settings={},
            secret_refs={"api_key": "env:OPENAI_API_KEY"},
        ),
    )


def connection_default_command_projection(
    *,
    result_state: str = "completed",
) -> ConnectionDefaultCommandProjection:
    return ConnectionDefaultCommandProjection(
        command_name="kernel.connections.default_set",
        command_origin="local.http",
        result_state=result_state,
        result_reason="connection command completed.",
        idempotency_state="reserved",
        idempotency_reason="reserved idempotency key.",
        idempotency_record_state="completed",
        idempotency_failure_category=None,
        idempotency_failure_reason=None,
        connection_type_id=OPENAI_CONNECTION_TYPE_ID,
        connection_id="conn_0123456789abcdef0123456789abcdef",
        set_at="2026-07-03T00:00:00Z",
    )


def create_connection_route_app(
    *,
    command: object | None,
    reader: object | None = None,
    verifier: object | None = DEFAULT_VERIFIER,
) -> object:
    status = KernelStatus(
        checks=(StatusCheck(name="database", state=StatusState.PASS, detail="ok"),)
    )
    return create_asgi_app(
        services=HttpServices(
            status_service=StaticStatusService(status),
            local_http_command_authority_verifier=(
                FakeAuthorityVerifier() if verifier is DEFAULT_VERIFIER else verifier
            ),
            connection_command=command,
            connection_reader=reader,
        )
    )


class FakeConnectionReader:
    def __init__(self, *, unavailable: bool = False) -> None:
        self.calls = 0
        self.unavailable = unavailable

    def list_connections(self) -> ConnectionListProjection:
        self.calls += 1
        if self.unavailable:
            raise ConnectionReaderUnavailable("connection records unavailable")
        return ConnectionListProjection(
            schema_version=1,
            returned_count=0,
            default_count=0,
            connections=(),
            defaults=(),
        )


class FakeConnectionCommand:
    def __init__(
        self,
        *,
        create_projection: ConnectionCommandProjection | None = None,
    ) -> None:
        self.calls: list[tuple[str, dict[str, Any]]] = []
        self.create_projection = create_projection

    def create(self, **kwargs: Any) -> ConnectionCommandProjection:
        self.calls.append(("create", dict(kwargs)))
        return self.create_projection or connection_command_projection()

    def update(self, **kwargs: Any) -> ConnectionCommandProjection:
        self.calls.append(("update", dict(kwargs)))
        return connection_command_projection(
            connection=connection_record_projection(
                settings={"base_url": "https://api.openai.com/v1"},
                secret_refs={"api_key": "env:OPENAI_API_KEY"},
            )
        )

    def disable(self, **kwargs: Any) -> ConnectionCommandProjection:
        self.calls.append(("disable", dict(kwargs)))
        return connection_command_projection()

    def delete(self, **kwargs: Any) -> ConnectionCommandProjection:
        self.calls.append(("delete", dict(kwargs)))
        return connection_command_projection()

    def set_global_default(self, **kwargs: Any) -> ConnectionDefaultCommandProjection:
        self.calls.append(("set_global_default", dict(kwargs)))
        return connection_default_command_projection()


if __name__ == "__main__":
    unittest.main()
