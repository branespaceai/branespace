from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient
from pydantic import ValidationError

from branespace.app.server.features.secrets.composition import (
    AppSecretCommand,
    secret_command_projection_from_result,
)
from branespace.app.services.connections import ConnectionOnboardingResult
from branespace.app.services.local_access.http_secrets import (
    LocalHttpSecretCommandResult,
    onboard_connection_from_local_http,
)
from branespace.app.services.secrets import SecretCommandResult
from branespace.kernel.domain.substrate.connections import (
    CONNECTION_CREATED_EVENT_TYPE,
    CONNECTION_DEFAULT_SET_EVENT_TYPE,
)
from branespace.kernel.domain.substrate.secrets import (
    SECRET_DELETED_EVENT_TYPE,
    SECRET_STORED_EVENT_TYPE,
    SECRET_UPDATED_EVENT_TYPE,
)
from branespace.kernel.domain.substrate.status import (
    KernelStatus,
    StatusCheck,
    StatusState,
)
from branespace.surfaces.http.application.asgi import create_asgi_app
from branespace.surfaces.http.application.services import HttpServices
from branespace.surfaces.http.features.secrets.contracts import (
    ConnectionOnboardingCommandProjection,
    SecretCommandProjection,
)
from branespace.surfaces.http.features.secrets.schemas import (
    ConnectionOnboardingCommandResponse,
    ConnectionOnboardRequest,
    SecretCommandResponse,
    SecretDeleteRequest,
    SecretStoreRequest,
    SecretUpdateRequest,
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
from tests.support.secrets.local_http import RecordingSecretVault

AUTHORIZATION = {"Authorization": "Bearer local-secret"}
IDEMPOTENCY = {"Idempotency-Key": "request-1"}
DEFAULT_VERIFIER = object()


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

        self.assertEqual(accepted.secret_value, "raw-secret-sentinel")
        self.assertEqual(accepted_update.secret_ref, "os:openai.personal")
        self.assertEqual(accepted_delete.secret_ref, "os:openai.personal")
        self.assertFalse(accepted_onboard.set_default)
        with self.assertRaises(ValidationError):
            SecretStoreRequest(
                secret_ref="os:openai.personal",
                secret_value="raw-secret-sentinel",
                secret_values={"api_key": "raw-secret-sentinel"},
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
                onboarding=ConnectionOnboardingResult(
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


class HttpSecretOnboardingSmokeTests(unittest.TestCase):
    def test_onboard_connection_smoke_projects_metadata_without_raw_secret(self) -> None:
        raw_secret = "raw-secret-sentinel-onboard"
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(Path(tmpdir))
            activate_openai_plugin(app_home)
            vault = RecordingSecretVault()

            result = onboard_connection_from_local_http(
                home=app_home,
                authority_scope=f"app_home:{app_home}",
                idempotency_key="onboard-smoke-1",
                plugin_source_roots=PLUGIN_SOURCE_ROOTS,
                connection_type_id=OPENAI_CONNECTION_TYPE_ID,
                display_name="OpenAI smoke",
                settings={},
                secret_values={"api_key": raw_secret},
                explicit_secret_refs={},
                set_default=True,
                vault=vault,
            )
            projection = secret_command_projection_from_result(result)
            response = ConnectionOnboardingCommandResponse.from_projection(projection)
            events = [
                event
                for event in read_events(app_home)
                if event.event_type
                in {
                    SECRET_STORED_EVENT_TYPE,
                    CONNECTION_CREATED_EVENT_TYPE,
                    CONNECTION_DEFAULT_SET_EVENT_TYPE,
                }
            ]

        self.assertEqual(result.result_state, "completed")
        self.assertEqual(result.command_origin, "local.http")
        self.assertEqual(result.idempotency_record_state, "completed")
        self.assertIsNotNone(result.onboarding)
        onboarding = result.onboarding
        assert onboarding is not None
        generated_ref = f"os:{onboarding.connection_id}.api_key"
        self.assertTrue(onboarding.connection_id.startswith("conn_"))
        self.assertEqual(onboarding.status, "active")
        self.assertEqual(onboarding.secret_refs, {"api_key": generated_ref})
        self.assertEqual(onboarding.secret_event_types, (SECRET_STORED_EVENT_TYPE,))
        self.assertTrue(onboarding.default_set)
        self.assertEqual(vault.calls, [("store", generated_ref)])

        response_json = response.model_dump_json()
        self.assertEqual(response.command_origin, "local.http")
        self.assertIsNotNone(response.connection)
        assert response.connection is not None
        self.assertEqual(response.connection.status, "active")
        self.assertEqual(response.connection.secret_refs, {"api_key": generated_ref})
        self.assertNotIn(raw_secret, repr(result))
        self.assertNotIn(raw_secret, response_json)
        self.assertNotIn("secret_value", response_json)
        self.assertNotIn("secret_values", response_json)
        self.assertEqual(
            [event.event_type for event in events],
            [
                SECRET_STORED_EVENT_TYPE,
                CONNECTION_CREATED_EVENT_TYPE,
                CONNECTION_DEFAULT_SET_EVENT_TYPE,
            ],
        )
        self.assertEqual(
            [event.payload["origin"] for event in events],
            [LOCAL_HTTP_EVENT_ORIGIN] * 3,
        )


class HttpSecretRouteTests(unittest.TestCase):
    def test_secret_store_requires_authority_before_secret_body_parse(self) -> None:
        response = TestClient(create_secret_route_app(command=None, verifier=None)).post(
            "/api/v1/secrets/store",
            headers=IDEMPOTENCY,
            content='{"secret_ref":"os:shared.openai","secret_value":"sk-live-not-for-output"',
        )

        self.assertEqual(response.status_code, 503)
        self.assertNotIn("sk-live-not-for-output", response.text)
        self.assertNotIn("secret_value", response.text)

    def test_secret_store_requires_command_service_before_secret_body_parse(self) -> None:
        response = TestClient(create_secret_route_app(command=None)).post(
            "/api/v1/secrets/store",
            headers={**AUTHORIZATION, **IDEMPOTENCY},
            content='{"secret_ref":"os:shared.openai","secret_value":"raw-secret-sentinel"',
        )

        self.assertEqual(response.status_code, 503)
        self.assertNotIn("raw-secret-sentinel", response.text)
        self.assertNotIn("secret_value", response.text)

    def test_secret_store_rejects_invalid_authority_before_body_parse(self) -> None:
        command = FakeSecretCommand()

        response = TestClient(
            create_secret_route_app(
                command=command,
                verifier=FakeAuthorityVerifier(allowed=False),
            )
        ).post(
            "/api/v1/secrets/store",
            headers={**AUTHORIZATION, **IDEMPOTENCY},
            content='{"secret_ref":"os:shared.openai","secret_value":"raw-secret-sentinel"',
        )

        self.assertEqual(response.status_code, 401)
        self.assertEqual(command.calls, [])
        self.assertNotIn("raw-secret-sentinel", response.text)
        self.assertNotIn("secret_value", response.text)

    def test_secret_store_rejects_duplicate_authority_and_idempotency_headers(self) -> None:
        command = FakeSecretCommand()
        client = TestClient(create_secret_route_app(command=command))
        body = {"secret_ref": "os:shared.openai", "secret_value": "test-only"}

        duplicate_authority = client.post(
            "/api/v1/secrets/store",
            headers=[
                ("Authorization", "Bearer local-secret"),
                ("Authorization", "Bearer second"),
                ("Idempotency-Key", "secret-duplicate-auth"),
            ],
            json=body,
        )
        duplicate_idempotency = client.post(
            "/api/v1/secrets/store",
            headers=[
                ("Authorization", "Bearer local-secret"),
                ("Idempotency-Key", "secret-one"),
                ("Idempotency-Key", "secret-two"),
            ],
            json=body,
        )
        self.assertEqual(duplicate_authority.status_code, 401)
        self.assertEqual(duplicate_idempotency.status_code, 422)
        self.assertEqual(command.calls, [])

    def test_secret_store_requires_idempotency_key_before_body_parse(self) -> None:
        command = FakeSecretCommand()

        response = TestClient(create_secret_route_app(command=command)).post(
            "/api/v1/secrets/store",
            headers=AUTHORIZATION,
            content='{"secret_ref":"os:shared.openai","secret_value":"raw-secret-sentinel"',
        )

        self.assertEqual(response.status_code, 422)
        self.assertEqual(command.calls, [])
        self.assertNotIn("raw-secret-sentinel", response.text)
        self.assertNotIn("secret_value", response.text)

    def test_secret_store_rejects_secret_shaped_idempotency_key_before_body_parse(
        self,
    ) -> None:
        command = FakeSecretCommand()

        response = TestClient(create_secret_route_app(command=command)).post(
            "/api/v1/secrets/store",
            headers={**AUTHORIZATION, "Idempotency-Key": "sk-live-not-metadata"},
            content='{"secret_ref":"os:shared.openai","secret_value":"raw-secret-sentinel"',
        )

        self.assertEqual(response.status_code, 422)
        self.assertEqual(command.calls, [])
        self.assertNotIn("raw-secret-sentinel", response.text)
        self.assertNotIn("secret_value", response.text)
        self.assertNotIn("sk-live-not-metadata", response.text)

    def test_secret_store_update_delete_return_metadata_only_and_call_command(
        self,
    ) -> None:
        command = FakeSecretCommand()
        client = TestClient(create_secret_route_app(command=command))

        store = client.post(
            "/api/v1/secrets/store",
            headers={**AUTHORIZATION, "Idempotency-Key": "secret-store-1"},
            json={
                "secret_ref": "os:shared.openai",
                "secret_value": "raw-secret-sentinel-store",
            },
        )
        update = client.post(
            "/api/v1/secrets/update",
            headers={**AUTHORIZATION, "Idempotency-Key": "secret-update-1"},
            json={
                "secret_ref": "os:shared.openai",
                "secret_value": "raw-secret-sentinel-update",
            },
        )
        delete = client.post(
            "/api/v1/secrets/delete",
            headers={**AUTHORIZATION, "Idempotency-Key": "secret-delete-1"},
            json={"secret_ref": "os:shared.openai"},
        )

        self.assertEqual(store.status_code, 200)
        self.assertEqual(update.status_code, 200)
        self.assertEqual(delete.status_code, 200)
        combined_text = store.text + update.text + delete.text
        self.assertNotIn("raw-secret-sentinel-store", combined_text)
        self.assertNotIn("raw-secret-sentinel-update", combined_text)
        self.assertNotIn("secret_value", combined_text)
        self.assertNotIn("secret_values", combined_text)
        self.assertEqual(
            command.calls,
            [
                (
                    "store",
                    {
                        "authority_scope": "local-node:test",
                        "idempotency_key": "secret-store-1",
                        "secret_ref": "os:shared.openai",
                        "secret_value": "raw-secret-sentinel-store",
                    },
                ),
                (
                    "update",
                    {
                        "authority_scope": "local-node:test",
                        "idempotency_key": "secret-update-1",
                        "secret_ref": "os:shared.openai",
                        "secret_value": "raw-secret-sentinel-update",
                    },
                ),
                (
                    "delete",
                    {
                        "authority_scope": "local-node:test",
                        "idempotency_key": "secret-delete-1",
                        "secret_ref": "os:shared.openai",
                    },
                ),
            ],
        )

    def test_secret_command_rejection_maps_to_sanitized_422(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(Path(tmpdir))
            command = AppSecretCommand(
                app_home=app_home,
                plugin_source_roots=PLUGIN_SOURCE_ROOTS,
            )

            response = TestClient(create_secret_route_app(command=command)).post(
                "/api/v1/secrets/store",
                headers={**AUTHORIZATION, **IDEMPOTENCY},
                json={
                    "secret_ref": "sk-live-not-for-output",
                    "secret_value": "raw-secret-sentinel",
                },
            )

        self.assertEqual(response.status_code, 422)
        self.assertNotIn("raw-secret-sentinel", response.text)
        self.assertNotIn("secret_value", response.text)

    def test_connection_onboard_returns_metadata_only_and_generated_refs(
        self,
    ) -> None:
        command = FakeSecretCommand()

        response = TestClient(create_secret_route_app(command=command)).post(
            "/api/v1/connections/onboard",
            headers={**AUTHORIZATION, **IDEMPOTENCY},
            json=valid_connection_onboard_body(),
        )

        self.assertEqual(response.status_code, 201)
        body = response.json()
        self.assertEqual(body["result_state"], "completed")
        self.assertEqual(body["connection"]["connection_type_id"], OPENAI_CONNECTION_TYPE_ID)
        self.assertEqual(
            body["connection"]["secret_refs"],
            {"api_key": "os:conn_0123456789abcdef0123456789abcdef.api_key"},
        )
        self.assertNotIn("raw-secret-sentinel", response.text)
        self.assertNotIn("secret_value", response.text)
        self.assertNotIn("secret_values", response.text)
        self.assertEqual(
            command.calls,
            [
                (
                    "onboard_connection",
                    {
                        "authority_scope": "local-node:test",
                        "idempotency_key": "request-1",
                        "connection_type_id": OPENAI_CONNECTION_TYPE_ID,
                        "display_name": "OpenAI",
                        "settings": {},
                        "secret_values": {"api_key": "raw-secret-sentinel"},
                        "explicit_secret_refs": {},
                        "set_default": True,
                    },
                )
            ],
        )

    def test_secret_validation_errors_are_sanitized(self) -> None:
        command = FakeSecretCommand()
        client = TestClient(create_secret_route_app(command=command))

        extra = client.post(
            "/api/v1/secrets/store",
            headers={**AUTHORIZATION, **IDEMPOTENCY},
            json={
                "secret_ref": "os:shared.openai",
                "secret_value": "raw-secret-sentinel",
                "secret_values": {"api_key": "raw-secret-sentinel"},
            },
        )
        invalid = client.post(
            "/api/v1/connections/onboard",
            headers={**AUTHORIZATION, "Idempotency-Key": "request-2"},
            json={
                "connection_type_id": OPENAI_CONNECTION_TYPE_ID,
                "display_name": "OpenAI",
                "settings": {},
                "secret_values": "raw-secret-sentinel",
                "explicit_secret_refs": {},
                "unexpected": "raw-secret-sentinel",
            },
        )

        self.assertEqual(extra.status_code, 422)
        self.assertEqual(invalid.status_code, 422)
        self.assertEqual(command.calls, [])
        combined_text = extra.text + invalid.text
        self.assertNotIn("raw-secret-sentinel", combined_text)
        self.assertNotIn("secret_value", combined_text)
        self.assertNotIn("secret_values", combined_text)

    def test_secret_result_states_map_to_expected_status_codes(self) -> None:
        duplicate_completed = TestClient(
            create_secret_route_app(
                command=FakeSecretCommand(
                    store_projection=secret_command_projection(
                        result_state="duplicate_completed",
                        secret_ref=None,
                    )
                )
            )
        ).post(
            "/api/v1/secrets/store",
            headers={**AUTHORIZATION, **IDEMPOTENCY},
            json=valid_secret_store_body(),
        )
        duplicate_in_progress = TestClient(
            create_secret_route_app(
                command=FakeSecretCommand(
                    store_projection=secret_command_projection(
                        result_state="duplicate_in_progress",
                        secret_ref=None,
                    )
                )
            )
        ).post(
            "/api/v1/secrets/store",
            headers={**AUTHORIZATION, **IDEMPOTENCY},
            json=valid_secret_store_body(),
        )
        conflict = TestClient(
            create_secret_route_app(
                command=FakeSecretCommand(
                    store_projection=secret_command_projection(
                        result_state="idempotency_conflict",
                        secret_ref=None,
                    )
                )
            )
        ).post(
            "/api/v1/secrets/store",
            headers={**AUTHORIZATION, **IDEMPOTENCY},
            json=valid_secret_store_body(),
        )

        self.assertEqual(duplicate_completed.status_code, 200)
        self.assertEqual(duplicate_in_progress.status_code, 202)
        self.assertEqual(conflict.status_code, 409)


def valid_secret_store_body() -> dict[str, str]:
    return {
        "secret_ref": "os:shared.openai",
        "secret_value": "raw-secret-sentinel",
    }


def valid_connection_onboard_body() -> dict[str, object]:
    return {
        "connection_type_id": OPENAI_CONNECTION_TYPE_ID,
        "display_name": "OpenAI",
        "settings": {},
        "secret_values": {"api_key": "raw-secret-sentinel"},
        "explicit_secret_refs": {},
        "set_default": True,
    }


def secret_command_projection(
    *,
    result_state: str = "completed",
    secret_ref: str | None = "os:shared.openai",
    event_type: str | None = SECRET_STORED_EVENT_TYPE,
) -> SecretCommandProjection:
    return SecretCommandProjection(
        command_name="kernel.secrets.store",
        command_origin="local.http",
        result_state=result_state,
        result_reason="secret command completed.",
        idempotency_state="reserved",
        idempotency_reason="reserved idempotency key.",
        idempotency_record_state="completed",
        idempotency_failure_category=None,
        idempotency_failure_reason=None,
        secret_ref=secret_ref,
        namespace="os" if secret_ref is not None else None,
        event_type=event_type if result_state == "completed" else None,
    )


def onboarding_command_projection(
    *,
    result_state: str = "completed",
) -> ConnectionOnboardingCommandProjection:
    return ConnectionOnboardingCommandProjection(
        command_name="kernel.connections.onboard",
        command_origin="local.http",
        result_state=result_state,
        result_reason="connection onboarding completed.",
        idempotency_state="reserved",
        idempotency_reason="reserved idempotency key.",
        idempotency_record_state="completed",
        idempotency_failure_category=None,
        idempotency_failure_reason=None,
        event_type=CONNECTION_CREATED_EVENT_TYPE if result_state == "completed" else None,
        secret_event_types=(SECRET_STORED_EVENT_TYPE,),
        default_set=True,
        already_disabled=False,
        already_deleted=False,
        connection=(
            connection_record_projection(
                settings={},
                secret_refs={"api_key": "os:conn_0123456789abcdef0123456789abcdef.api_key"},
            )
            if result_state == "completed"
            else None
        ),
    )


def create_secret_route_app(
    *,
    command: object | None,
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
            secret_command=command,
        )
    )


class FakeSecretCommand:
    def __init__(
        self,
        *,
        store_projection: SecretCommandProjection | None = None,
    ) -> None:
        self.calls: list[tuple[str, dict[str, Any]]] = []
        self.store_projection = store_projection

    def store(self, **kwargs: Any) -> SecretCommandProjection:
        self.calls.append(("store", dict(kwargs)))
        return self.store_projection or secret_command_projection()

    def update(self, **kwargs: Any) -> SecretCommandProjection:
        self.calls.append(("update", dict(kwargs)))
        return secret_command_projection(event_type=SECRET_UPDATED_EVENT_TYPE)

    def delete(self, **kwargs: Any) -> SecretCommandProjection:
        self.calls.append(("delete", dict(kwargs)))
        return secret_command_projection(event_type=SECRET_DELETED_EVENT_TYPE)

    def onboard_connection(self, **kwargs: Any) -> ConnectionOnboardingCommandProjection:
        self.calls.append(("onboard_connection", dict(kwargs)))
        return onboarding_command_projection()


if __name__ == "__main__":
    unittest.main()
