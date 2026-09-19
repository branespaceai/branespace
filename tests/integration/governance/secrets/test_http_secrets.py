from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from typing import Any
from unittest.mock import patch

from fastapi.testclient import TestClient
from pydantic import ValidationError

from branespace.app.server.features.governance.secrets.composition import (
    AppSecretCommand,
    secret_command_projection_from_result,
)
from branespace.app.services.governance import connections as connection_api
from branespace.app.services.governance.local_access.http_secrets import (
    LocalHttpSecretCommandResult,
    onboard_connection_from_local_http,
)
from branespace.app.services.governance.secrets import SecretCommandResult
from branespace.data_layer.sqlite.extensions.plugins.store import PluginLifecycleReadError
from branespace.kernel.domain.substrate.connections import (
    CONNECTION_CREATED_EVENT_TYPE,
    CONNECTION_DEFAULT_SET_EVENT_TYPE,
)
from branespace.kernel.domain.substrate.secrets import (
    SECRET_DELETED_EVENT_TYPE,
    SECRET_STORED_EVENT_TYPE,
    SECRET_UPDATED_EVENT_TYPE,
    SecretRef,
)
from branespace.kernel.domain.substrate.status import (
    KernelStatus,
    StatusCheck,
    StatusState,
)
from branespace.kernel.ports.substrate.secrets import SecretBackendUnavailable
from branespace.surfaces.http.application.asgi import create_asgi_app
from branespace.surfaces.http.application.services import HttpServices
from branespace.surfaces.http.features.governance.secrets.contracts import (
    ConnectionOnboardingCommandProjection,
    DefaultConnectionCredentialCommandProjection,
    DefaultConnectionCredentialStatusProjection,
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

    def test_default_credential_requires_authority_before_secret_body_parse(self) -> None:
        command = FakeSecretCommand()
        raw_secret = "default-credential-private-sentinel"

        response = TestClient(
            create_secret_route_app(
                command=command,
                verifier=FakeAuthorityVerifier(allowed=False),
            )
        ).put(
            "/api/v1/connections/default-credential",
            headers={**AUTHORIZATION, **IDEMPOTENCY},
            content=(
                '{"connection_type_id":"'
                + OPENAI_CONNECTION_TYPE_ID
                + '","requirement_name":"api_key","secret_value":"'
                + raw_secret
                + '"'
            ),
        )

        self.assertEqual(response.status_code, 401)
        self.assertEqual(command.calls, [])
        self.assertNotIn(raw_secret, response.text)
        self.assertNotIn("secret_value", response.text)

    def test_default_credential_status_and_configure_are_ref_free_exact_contracts(self) -> None:
        command = FakeSecretCommand()
        client = TestClient(create_secret_route_app(command=command))
        raw_secret = "default-credential-private-sentinel"

        status = client.get(
            "/api/v1/connections/default-credential-status",
            headers=AUTHORIZATION,
            params={
                "connection_type_id": OPENAI_CONNECTION_TYPE_ID,
                "requirement_name": "api_key",
            },
        )
        configured = client.put(
            "/api/v1/connections/default-credential",
            headers={**AUTHORIZATION, **IDEMPOTENCY},
            json={
                "connection_type_id": OPENAI_CONNECTION_TYPE_ID,
                "requirement_name": "api_key",
                "secret_value": raw_secret,
            },
        )

        self.assertEqual(status.status_code, 200)
        self.assertEqual(
            status.json(),
            {
                "schema_version": 1,
                "connection_type_id": OPENAI_CONNECTION_TYPE_ID,
                "requirement_name": "api_key",
                "configured": True,
            },
        )
        self.assertEqual(configured.status_code, 200)
        self.assertEqual(
            set(configured.json()),
            {
                "schema_version",
                "command_name",
                "command_origin",
                "result_state",
                "result_reason",
                "idempotency_state",
                "idempotency_reason",
                "idempotency_record_state",
                "idempotency_failure_category",
                "idempotency_failure_reason",
                "connection_type_id",
                "requirement_name",
                "configured",
                "operation",
                "managed_profile_reconciliation",
            },
        )
        self.assertEqual(configured.json()["schema_version"], 2)
        self.assertEqual(configured.json()["operation"], "created")
        combined = status.text + configured.text
        self.assertNotIn(raw_secret, combined)
        self.assertNotIn("secret_ref", combined)
        self.assertNotIn("namespace", combined)

    def test_default_credential_outcome_unknown_is_fail_closed(self) -> None:
        command = FakeSecretCommand(
            default_credential_projection=default_credential_command_projection(
                result_state="outcome_unknown"
            )
        )

        response = TestClient(create_secret_route_app(command=command)).put(
            "/api/v1/connections/default-credential",
            headers={**AUTHORIZATION, **IDEMPOTENCY},
            json={
                "connection_type_id": OPENAI_CONNECTION_TYPE_ID,
                "requirement_name": "api_key",
                "secret_value": "unknown-outcome-private-sentinel",
            },
        )

        self.assertEqual(response.status_code, 503)
        self.assertEqual(response.json()["result_state"], "outcome_unknown")
        self.assertEqual(response.json()["idempotency_state"], "duplicate_in_progress")
        self.assertEqual(response.json()["idempotency_record_state"], "in_progress")
        self.assertIsNone(response.json()["configured"])
        self.assertIsNone(response.json()["operation"])
        self.assertIsNone(response.json()["managed_profile_reconciliation"])
        self.assertNotIn("unknown-outcome-private-sentinel", response.text)

    def test_default_credential_unavailability_is_sanitized_503_and_validation_stays_422(
        self,
    ) -> None:
        initial_secret = "initial-private-sentinel"
        replacement_secret = "replacement-private-sentinel"
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(tmpdir)
            activate_openai_plugin(app_home)
            vault = ToggleUnavailableSecretVault()
            command = AppSecretCommand(
                app_home=app_home,
                plugin_source_roots=PLUGIN_SOURCE_ROOTS,
                vault=vault,
            )
            client = TestClient(create_secret_route_app(command=command))
            created = client.put(
                "/api/v1/connections/default-credential",
                headers={**AUTHORIZATION, "Idempotency-Key": "unavailable-initial-1"},
                json={
                    "connection_type_id": OPENAI_CONNECTION_TYPE_ID,
                    "requirement_name": "api_key",
                    "secret_value": initial_secret,
                },
            )
            invalid_requirement = client.put(
                "/api/v1/connections/default-credential",
                headers={**AUTHORIZATION, "Idempotency-Key": "invalid-requirement-1"},
                json={
                    "connection_type_id": OPENAI_CONNECTION_TYPE_ID,
                    "requirement_name": "private_requirement_sentinel",
                    "secret_value": replacement_secret,
                },
            )
            invalid_connection_type = client.put(
                "/api/v1/connections/default-credential",
                headers={**AUTHORIZATION, "Idempotency-Key": "invalid-connection-type-1"},
                json={
                    "connection_type_id": "private.selector.sentinel",
                    "requirement_name": "api_key",
                    "secret_value": replacement_secret,
                },
            )
            with patch(
                "branespace.app.services.governance.connections.lifecycle.default_credentials."
                "resolve_global_default_connection",
                side_effect=connection_api.ConnectionQueryError("private database detail"),
            ):
                query_unavailable = client.get(
                    "/api/v1/connections/default-credential-status",
                    headers=AUTHORIZATION,
                    params={
                        "connection_type_id": OPENAI_CONNECTION_TYPE_ID,
                        "requirement_name": "api_key",
                    },
                )
            with patch(
                "branespace.app.services.governance.connections.lifecycle.contract_resolution."
                "read_plugin_lifecycle_records",
                side_effect=PluginLifecycleReadError("private lifecycle detail"),
            ):
                contract_query_unavailable = client.get(
                    "/api/v1/connections/default-credential-status",
                    headers=AUTHORIZATION,
                    params={
                        "connection_type_id": OPENAI_CONNECTION_TYPE_ID,
                        "requirement_name": "api_key",
                    },
                )
                contract_command_unavailable = client.put(
                    "/api/v1/connections/default-credential",
                    headers={
                        **AUTHORIZATION,
                        "Idempotency-Key": "contract-query-unavailable-1",
                    },
                    json={
                        "connection_type_id": OPENAI_CONNECTION_TYPE_ID,
                        "requirement_name": "api_key",
                        "secret_value": replacement_secret,
                    },
                )
            vault.unavailable = True
            vault_unavailable_status = client.get(
                "/api/v1/connections/default-credential-status",
                headers=AUTHORIZATION,
                params={
                    "connection_type_id": OPENAI_CONNECTION_TYPE_ID,
                    "requirement_name": "api_key",
                },
            )
            vault_unavailable_configure = client.put(
                "/api/v1/connections/default-credential",
                headers={**AUTHORIZATION, "Idempotency-Key": "unavailable-rotate-1"},
                json={
                    "connection_type_id": OPENAI_CONNECTION_TYPE_ID,
                    "requirement_name": "api_key",
                    "secret_value": replacement_secret,
                },
            )

        self.assertEqual(created.status_code, 200, created.text)
        for invalid_response in (invalid_requirement, invalid_connection_type):
            self.assertEqual(invalid_response.status_code, 422, invalid_response.text)
            self.assertEqual(invalid_response.headers["cache-control"], "no-store")
        for response in (
            query_unavailable,
            contract_query_unavailable,
            contract_command_unavailable,
            vault_unavailable_status,
            vault_unavailable_configure,
        ):
            self.assertEqual(response.status_code, 503, response.text)
            self.assertEqual(
                response.json(),
                {"detail": "Default connection credential service is unavailable."},
            )
            self.assertEqual(response.headers["cache-control"], "no-store")
        combined = "".join(
            response.text
            for response in (
                invalid_requirement,
                invalid_connection_type,
                query_unavailable,
                contract_query_unavailable,
                contract_command_unavailable,
                vault_unavailable_status,
                vault_unavailable_configure,
            )
        )
        for private_value in (
            initial_secret,
            replacement_secret,
            "private_requirement_sentinel",
            "private.selector.sentinel",
            "private database detail",
            "private lifecycle detail",
            "private vault detail",
        ):
            self.assertNotIn(private_value, combined)
        self.assertEqual(len(vault.calls), 1)

    def test_real_default_credential_composition_uses_the_injected_vault(self) -> None:
        raw_secret = "real-composition-private-sentinel"
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(tmpdir)
            activate_openai_plugin(app_home)
            vault = RecordingSecretVault()
            command = AppSecretCommand(
                app_home=app_home,
                plugin_source_roots=PLUGIN_SOURCE_ROOTS,
                vault=vault,
            )
            client = TestClient(create_secret_route_app(command=command))

            configured = client.put(
                "/api/v1/connections/default-credential",
                headers={
                    **AUTHORIZATION,
                    "Idempotency-Key": "real-default-credential-1",
                },
                json={
                    "connection_type_id": OPENAI_CONNECTION_TYPE_ID,
                    "requirement_name": "api_key",
                    "secret_value": raw_secret,
                },
            )
            status = client.get(
                "/api/v1/connections/default-credential-status",
                headers=AUTHORIZATION,
                params={
                    "connection_type_id": OPENAI_CONNECTION_TYPE_ID,
                    "requirement_name": "api_key",
                },
            )

        self.assertEqual(configured.status_code, 200, configured.text)
        self.assertEqual(configured.json()["operation"], "created")
        self.assertEqual(
            configured.json()["managed_profile_reconciliation"],
            "not_applicable",
        )
        self.assertEqual(status.status_code, 200, status.text)
        self.assertTrue(status.json()["configured"])
        self.assertEqual(len(vault.calls), 1)
        self.assertNotIn(raw_secret, configured.text + status.text)
        self.assertNotIn("secret_ref", configured.text + status.text)

    def test_default_credential_success_reconciles_the_managed_profile(self) -> None:
        for reconciliation_state, expected_state in (
            ("changed", "completed"),
            ("current", "not_applicable"),
            ("not_managed", "not_applicable"),
            ("blocked", "required"),
        ):
            with (
                self.subTest(reconciliation_state=reconciliation_state),
                tempfile.TemporaryDirectory() as tmpdir,
            ):
                app_home = initialized_home(tmpdir)
                activate_openai_plugin(app_home)
                vault = RecordingSecretVault()
                mounted_runtime = object()
                command = AppSecretCommand(
                    app_home=app_home,
                    plugin_source_roots=PLUGIN_SOURCE_ROOTS,
                    mounted_runtime=mounted_runtime,  # type: ignore[arg-type]
                    vault=vault,
                )
                with patch(
                    "branespace.app.server.features.governance.secrets.composition."
                    "reconcile_standard_sequential_preset_resource_state",
                    return_value=reconciliation_state,
                ) as reconcile:
                    response = TestClient(create_secret_route_app(command=command)).put(
                        "/api/v1/connections/default-credential",
                        headers={
                            **AUTHORIZATION,
                            "Idempotency-Key": f"managed-profile-{reconciliation_state}",
                        },
                        json={
                            "connection_type_id": OPENAI_CONNECTION_TYPE_ID,
                            "requirement_name": "api_key",
                            "secret_value": (f"managed-profile-private-{reconciliation_state}"),
                        },
                    )

                self.assertEqual(response.status_code, 200, response.text)
                self.assertEqual(response.json()["result_state"], "completed")
                self.assertTrue(response.json()["configured"])
                self.assertEqual(
                    response.json()["managed_profile_reconciliation"],
                    expected_state,
                )
                reconcile.assert_called_once_with(
                    home=app_home,
                    mounted_runtime=mounted_runtime,
                    plugin_source_roots=PLUGIN_SOURCE_ROOTS,
                    vault=vault,
                    command_origin="local.http",
                )

    def test_managed_profile_reconciliation_failure_preserves_credential_success(
        self,
    ) -> None:
        raw_secret = "reconcile-failure-private-sentinel"
        private_failure = "private managed-profile failure detail"
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(tmpdir)
            activate_openai_plugin(app_home)
            command = AppSecretCommand(
                app_home=app_home,
                plugin_source_roots=PLUGIN_SOURCE_ROOTS,
                mounted_runtime=object(),  # type: ignore[arg-type]
                vault=RecordingSecretVault(),
            )
            with patch(
                "branespace.app.server.features.governance.secrets.composition."
                "reconcile_standard_sequential_preset_resource_state",
                side_effect=RuntimeError(private_failure),
            ):
                response = TestClient(create_secret_route_app(command=command)).put(
                    "/api/v1/connections/default-credential",
                    headers={
                        **AUTHORIZATION,
                        "Idempotency-Key": "managed-profile-failure-1",
                    },
                    json={
                        "connection_type_id": OPENAI_CONNECTION_TYPE_ID,
                        "requirement_name": "api_key",
                        "secret_value": raw_secret,
                    },
                )

        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["result_state"], "completed")
        self.assertTrue(response.json()["configured"])
        self.assertEqual(
            response.json()["managed_profile_reconciliation"],
            "required",
        )
        self.assertNotIn(raw_secret, response.text)
        self.assertNotIn(private_failure, response.text)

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


def default_credential_status_projection() -> DefaultConnectionCredentialStatusProjection:
    return DefaultConnectionCredentialStatusProjection(
        schema_version=1,
        connection_type_id=OPENAI_CONNECTION_TYPE_ID,
        requirement_name="api_key",
        configured=True,
    )


def default_credential_command_projection(
    *,
    result_state: str = "completed",
) -> DefaultConnectionCredentialCommandProjection:
    completed = result_state == "completed"
    return DefaultConnectionCredentialCommandProjection(
        schema_version=2,
        command_name="kernel.connections.default_credential.configure",
        command_origin="local.http",
        result_state=result_state,
        result_reason=(
            "default connection credential command completed."
            if completed
            else "default connection credential outcome is unknown."
        ),
        idempotency_state="reserved" if completed else "duplicate_in_progress",
        idempotency_reason="reserved idempotency key.",
        idempotency_record_state="completed" if completed else "in_progress",
        idempotency_failure_category=None,
        idempotency_failure_reason=None,
        connection_type_id=OPENAI_CONNECTION_TYPE_ID if completed else None,
        requirement_name="api_key" if completed else None,
        configured=True if completed else None,
        operation="created" if completed else None,
        managed_profile_reconciliation="not_applicable" if completed else None,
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
        default_credential_projection: DefaultConnectionCredentialCommandProjection | None = None,
    ) -> None:
        self.calls: list[tuple[str, dict[str, Any]]] = []
        self.store_projection = store_projection
        self.default_credential_projection = default_credential_projection

    def inspect_default_connection_credential(
        self, **kwargs: Any
    ) -> DefaultConnectionCredentialStatusProjection:
        self.calls.append(("inspect_default_connection_credential", dict(kwargs)))
        return default_credential_status_projection()

    def configure_default_connection_credential(
        self, **kwargs: Any
    ) -> DefaultConnectionCredentialCommandProjection:
        self.calls.append(("configure_default_connection_credential", dict(kwargs)))
        return self.default_credential_projection or default_credential_command_projection()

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


class ToggleUnavailableSecretVault(RecordingSecretVault):
    def __init__(self) -> None:
        super().__init__()
        self.unavailable = False

    def has_secret(self, secret_ref: SecretRef) -> bool:
        if self.unavailable:
            raise SecretBackendUnavailable("private vault detail")
        return super().has_secret(secret_ref)


if __name__ == "__main__":
    unittest.main()
