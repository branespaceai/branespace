from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from pydantic import ValidationError

from branespace.app.server.connections import AppConnectionCommand
from branespace.kernel.domain.connections import CONNECTION_CREATED_EVENT_TYPE
from branespace.surfaces.http.contracts.connections import (
    ConnectionCommandProjection,
    ConnectionDefaultCommandProjection,
    ConnectionRecordProjection,
)
from branespace.surfaces.http.schemas.connections import (
    ConnectionCommandResponse,
    ConnectionCreateRequest,
    ConnectionDefaultCommandResponse,
    ConnectionDefaultSetRequest,
    ConnectionUpdateRequest,
)
from tests.test_connection_commands import (
    OPENAI_CONNECTION_TYPE_ID,
    PLUGIN_SOURCE_ROOTS,
    activate_openai_plugin,
    initialized_home,
)


class HttpConnectionContractSchemaTests(unittest.TestCase):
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


def connection_record_projection(
    *,
    settings: dict[str, object],
    secret_refs: dict[str, str],
) -> ConnectionRecordProjection:
    return ConnectionRecordProjection(
        connection_id="conn_0123456789abcdef0123456789abcdef",
        display_name="OpenAI",
        connection_type_id=OPENAI_CONNECTION_TYPE_ID,
        declaring_plugin_id="ai.branespace.provider.openai",
        connection_type_digest="sha256:" + "0" * 64,
        status="active",
        settings=settings,
        secret_refs=secret_refs,
        created_at="2026-07-03T00:00:00Z",
        updated_at="2026-07-03T00:00:00Z",
        disabled_at=None,
        deleted_at=None,
    )


if __name__ == "__main__":
    unittest.main()
