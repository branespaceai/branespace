from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

from branespace.app.server.features.governance.secrets.composition import (
    AppSecretCommand,
    secret_command_projection_from_result,
)
from branespace.app.services.agents.sequential_presets.storage import SequentialProfileStorage
from branespace.app.services.governance import connections as connection_api
from branespace.app.services.governance.local_access.http_secrets import (
    onboard_connection_from_local_http,
)
from branespace.data_layer.sqlite.extensions.plugins.store import PluginLifecycleReadError
from branespace.kernel.domain.substrate.connections import (
    CONNECTION_CREATED_EVENT_TYPE,
    CONNECTION_DEFAULT_SET_EVENT_TYPE,
)
from branespace.kernel.domain.substrate.secrets import (
    SECRET_STORED_EVENT_TYPE,
)
from branespace.surfaces.http.features.governance.secrets.schemas import (
    ConnectionOnboardingCommandResponse,
)
from tests.integration.governance.secrets.http_secret_fixtures import (
    AUTHORIZATION,
    IDEMPOTENCY,
    FakeSecretCommand,
    ToggleUnavailableSecretVault,
    create_secret_route_app,
    default_credential_command_projection,
    secret_command_projection,
    valid_connection_onboard_body,
    valid_secret_store_body,
)
from tests.support.connections.fixtures import (
    LOCAL_HTTP_EVENT_ORIGIN,
    OPENAI_CONNECTION_TYPE_ID,
    PLUGIN_SOURCE_ROOTS,
    activate_openai_plugin,
    initialized_home,
    read_events,
)
from tests.support.http.fakes import FakeAuthorityVerifier
from tests.support.secrets.local_http import RecordingSecretVault
from tests.support.substrate.home import sqlite_storage_provider


class HttpSecretOnboardingSmokeTests(unittest.TestCase):
    def test_onboard_connection_smoke_projects_metadata_without_raw_secret(self) -> None:
        raw_secret = "raw-secret-sentinel-onboard"
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(Path(tmpdir))
            activate_openai_plugin(app_home)
            vault = RecordingSecretVault()

            result = onboard_connection_from_local_http(
                storage_provider=sqlite_storage_provider(app_home),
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
                storage_provider=sqlite_storage_provider(app_home),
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
                "resolve_global_default_connection_in_session",
                side_effect=connection_api.ConnectionQueryError("private database detail"),
            ) as default_read:
                query_unavailable = client.get(
                    "/api/v1/connections/default-credential-status",
                    headers=AUTHORIZATION,
                    params={
                        "connection_type_id": OPENAI_CONNECTION_TYPE_ID,
                        "requirement_name": "api_key",
                    },
                )
            default_read.assert_called_once()
            with patch(
                "branespace.data_layer.sqlite.extensions.plugins.store."
                "SQLitePluginLifecycleStore.current_activation_facts",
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
                storage_provider=sqlite_storage_provider(app_home),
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
                provider = sqlite_storage_provider(app_home)
                storage_context = SequentialProfileStorage(provider)
                command = AppSecretCommand(
                    profile_storage_context=storage_context,
                    storage_provider=provider,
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
                    storage_context=storage_context,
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
                storage_provider=sqlite_storage_provider(app_home),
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
                storage_provider=sqlite_storage_provider(app_home),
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


if __name__ == "__main__":
    unittest.main()
