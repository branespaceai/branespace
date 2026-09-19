from __future__ import annotations

import unittest
from pathlib import Path

from pydantic import ValidationError

from branespace.app.server.features.governance.secrets.composition import (
    secret_command_projection_from_result,
)
from branespace.app.services.governance import connections as connection_api
from branespace.app.services.governance.local_access.http_secrets import (
    LocalHttpSecretCommandResult,
)
from branespace.app.services.governance.secrets import SecretCommandResult
from branespace.kernel.domain.substrate.connections import (
    CONNECTION_CREATED_EVENT_TYPE,
)
from branespace.kernel.domain.substrate.secrets import (
    SECRET_STORED_EVENT_TYPE,
)
from branespace.surfaces.http.features.governance.secrets.contracts import (
    ConnectionOnboardingCommandProjection,
    SecretCommandProjection,
)
from branespace.surfaces.http.features.governance.secrets.schemas import (
    ConnectionOnboardingCommandResponse,
    ConnectionOnboardRequest,
    DefaultConnectionCredentialConfigureRequest,
    SecretCommandResponse,
    SecretDeleteRequest,
    SecretStoreRequest,
    SecretUpdateRequest,
)
from tests.support.connections.fixtures import (
    OPENAI_CONNECTION_TYPE_ID,
    connection_record_projection,
)


class HttpSecretContractSchemaTests(unittest.TestCase):
    def test_secret_store_request_schema_allows_only_secret_value_field(self) -> None:
        accepted = SecretStoreRequest(
            secret_ref="os:openai.personal",
            secret_value="raw-secret-sentinel",
        )
        accepted_update = SecretUpdateRequest(
            secret_ref="os:openai.personal",
            secret_value="raw-secret-sentinel",
        )
        accepted_delete = SecretDeleteRequest(secret_ref="os:openai.personal")
        accepted_onboard = ConnectionOnboardRequest(
            connection_type_id=OPENAI_CONNECTION_TYPE_ID,
            display_name="OpenAI",
            settings={},
            secret_values={"api_key": "raw-secret-sentinel"},
            explicit_secret_refs={},
        )
        accepted_default_credential = DefaultConnectionCredentialConfigureRequest(
            connection_type_id=OPENAI_CONNECTION_TYPE_ID,
            requirement_name="api_key",
            secret_value="raw-secret-sentinel",
        )

        self.assertEqual(accepted.secret_value, "raw-secret-sentinel")
        self.assertEqual(accepted_update.secret_ref, "os:openai.personal")
        self.assertEqual(accepted_delete.secret_ref, "os:openai.personal")
        self.assertFalse(accepted_onboard.set_default)
        self.assertEqual(accepted_default_credential.requirement_name, "api_key")
        with self.assertRaises(ValidationError):
            SecretStoreRequest(
                secret_ref="os:openai.personal",
                secret_value="raw-secret-sentinel",
                secret_values={"api_key": "raw-secret-sentinel"},
            )
        with self.assertRaises(ValidationError):
            DefaultConnectionCredentialConfigureRequest(
                connection_type_id=OPENAI_CONNECTION_TYPE_ID,
                requirement_name="api_key",
                secret_value="raw-secret-sentinel",
                secret_ref="os:must-not-be-accepted",
            )

    def test_secret_response_schemas_do_not_expose_secret_values(self) -> None:
        secret_response = SecretCommandResponse.from_projection(
            SecretCommandProjection(
                command_name="kernel.secrets.store",
                command_origin="local.http",
                result_state="completed",
                result_reason="secret command completed.",
                idempotency_state="reserved",
                idempotency_reason="reserved idempotency key.",
                idempotency_record_state="completed",
                idempotency_failure_category=None,
                idempotency_failure_reason=None,
                secret_ref="os:openai.personal",
                namespace="os",
                event_type=SECRET_STORED_EVENT_TYPE,
            )
        )
        onboarding_response = ConnectionOnboardingCommandResponse.from_projection(
            ConnectionOnboardingCommandProjection(
                command_name="kernel.connections.onboard",
                command_origin="local.http",
                result_state="completed",
                result_reason="connection onboarding completed.",
                idempotency_state="reserved",
                idempotency_reason="reserved idempotency key.",
                idempotency_record_state="completed",
                idempotency_failure_category=None,
                idempotency_failure_reason=None,
                event_type=CONNECTION_CREATED_EVENT_TYPE,
                secret_event_types=(SECRET_STORED_EVENT_TYPE,),
                default_set=True,
                already_disabled=False,
                already_deleted=False,
                connection=connection_record_projection(
                    settings={},
                    secret_refs={"api_key": "os:conn_0123456789abcdef0123456789abcdef.api_key"},
                ),
            )
        )

        combined_json = secret_response.model_dump_json() + onboarding_response.model_dump_json()
        self.assertNotIn("raw-secret-sentinel", combined_json)
        self.assertNotIn("secret_value", combined_json)
        self.assertNotIn("secret_values", combined_json)
        self.assert_no_field_named_secret_value(secret_response.model_dump())
        self.assert_no_field_named_secret_value(onboarding_response.model_dump())

    def test_app_secret_command_projects_store_and_onboard_results(self) -> None:
        secret_projection = secret_command_projection_from_result(
            LocalHttpSecretCommandResult(
                command_name="kernel.secrets.store",
                command_origin="local.http",
                result_state="completed",
                result_reason="secret command completed.",
                idempotency_state="reserved",
                idempotency_reason="reserved idempotency key.",
                idempotency_record_state="completed",
                idempotency_failure_category=None,
                idempotency_failure_reason=None,
                secret=SecretCommandResult(
                    app_home=Path("/tmp/branespace-home"),
                    secret_ref="os:openai.personal",
                    namespace="os",
                    event_type=SECRET_STORED_EVENT_TYPE,
                ),
            )
        )
        onboarding_projection = secret_command_projection_from_result(
            LocalHttpSecretCommandResult(
                command_name="kernel.connections.onboard",
                command_origin="local.http",
                result_state="completed",
                result_reason="connection onboarding completed.",
                idempotency_state="reserved",
                idempotency_reason="reserved idempotency key.",
                idempotency_record_state="completed",
                idempotency_failure_category=None,
                idempotency_failure_reason=None,
                secret=None,
                onboarding=connection_api.ConnectionOnboardingResult(
                    connection_id="conn_0123456789abcdef0123456789abcdef",
                    display_name="OpenAI",
                    connection_type_id=OPENAI_CONNECTION_TYPE_ID,
                    declaring_plugin_id="ai.branespace.provider.openai",
                    connection_type_digest="sha256:" + "0" * 64,
                    status="active",
                    settings={},
                    secret_refs={"api_key": "os:conn_0123456789abcdef0123456789abcdef.api_key"},
                    created_at="2026-07-03T00:00:00Z",
                    updated_at="2026-07-03T00:00:00Z",
                    disabled_at=None,
                    deleted_at=None,
                    event_type=CONNECTION_CREATED_EVENT_TYPE,
                    already_disabled=False,
                    already_deleted=False,
                    secret_event_types=(SECRET_STORED_EVENT_TYPE,),
                    default_set=True,
                ),
            )
        )

        self.assertIsInstance(secret_projection, SecretCommandProjection)
        self.assertEqual(secret_projection.event_type, SECRET_STORED_EVENT_TYPE)
        self.assertIsInstance(onboarding_projection, ConnectionOnboardingCommandProjection)
        self.assertEqual(onboarding_projection.event_type, CONNECTION_CREATED_EVENT_TYPE)
        self.assertTrue(onboarding_projection.default_set)

    def assert_no_field_named_secret_value(self, value: object) -> None:
        if isinstance(value, dict):
            self.assertNotIn("secret_value", value)
            self.assertNotIn("secret_values", value)
            for nested in value.values():
                self.assert_no_field_named_secret_value(nested)
        elif isinstance(value, list | tuple):
            for nested in value:
                self.assert_no_field_named_secret_value(nested)


if __name__ == "__main__":
    unittest.main()
