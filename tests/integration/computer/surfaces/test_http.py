from __future__ import annotations

import tempfile
import unittest
from contextlib import closing
from dataclasses import dataclass, field
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

from branespace.app.server.features.computer_executions.composition import (
    AppComputerExecutionEndpoint,
)
from branespace.app.services.computer_executions.custody.gates import (
    ComputerExecutionProcessGates,
)
from branespace.app.services.governance.local_access.http_command_authority import (
    LocalHttpCommandAuthorityVerifier,
)
from branespace.bootstrap.home.paths import ensure_home
from branespace.data_layer.sqlite.agents.conversation_turns.provider import (
    SQLiteConversationStorageProvider,
)
from branespace.data_layer.sqlite.database.manager import (
    connect_readonly_database,
    database_path,
    initialize_database,
)
from branespace.kernel.domain.computer.executions.execution_operations import (
    create_intent_computer_execution_operation,
)
from branespace.kernel.domain.computer.executions.execution_results import (
    ComputerExecutionDirectResult,
    ComputerExecutionOperationInspection,
    computer_resource_quarantine_for_operation,
)
from branespace.kernel.domain.computer.executions.supervised_challenges import (
    computer_execution_http_idempotency_request_digest,
)
from branespace.kernel.domain.computer.executions.supervision_primitives import (
    COMPUTER_EXECUTION_DIRECT_RESULT_SCHEMA_ID,
    COMPUTER_EXECUTION_OPERATION_INSPECTION_SCHEMA_ID,
    COMPUTER_EXECUTION_PREPARE_REQUEST_SCHEMA_ID,
    ComputerExecutionDirectResultState,
)
from branespace.kernel.domain.computer.resources.resource_descriptors import (
    ComputerResourceInspectionRecord,
    inspect_computer_resource,
)
from branespace.kernel.domain.substrate.json_values import to_json_compatible
from branespace.surfaces.http.application.asgi import create_asgi_app
from branespace.surfaces.http.application.services import HttpServices
from branespace.surfaces.http.features.computer_executions.contracts import (
    ComputerExecutionPreparationOutcome,
    ComputerExecutionPreparationState,
)
from tests.support.computer.resources.descriptors import _descriptor
from tests.support.computer.supervision.direct import (
    INTENT_EVENT_ID,
    ISSUED_AT,
    OPERATION_ID,
    _consumed,
    _plan,
    _resource_values,
)
from tests.support.computer.surfaces.http import (
    AUTHORITY_SCOPE,
    AUTHORIZATION,
    IDEMPOTENCY,
    PRIVATE_MARKER,
    _prepare_result,
    _status,
    _succeeded_result,
    _Verifier,
)
from tests.support.http.fakes import StaticStatusService


class HttpComputerExecutionTests(unittest.TestCase):
    def test_resource_listing_is_authenticated_exact_safe_projection(self) -> None:
        endpoint = _Endpoint(resources=(_resource_record(),))
        client = self._client(endpoint)

        response = client.get("/api/v1/computer-resources", headers=AUTHORIZATION)

        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.headers["cache-control"], "no-store")
        self.assertEqual(
            response.json(),
            [to_json_compatible(endpoint.resources[0].payload)],
        )
        self.assertNotIn("provider_id", response.text)
        self.assertNotIn("provider_plugin_id", response.text)
        self.assertEqual(endpoint.calls, [("list_resources", {})])

    def test_prepare_returns_only_exact_transient_prepare_result(self) -> None:
        prepare_result = _prepare_result()
        endpoint = _Endpoint(
            preparation=ComputerExecutionPreparationOutcome(
                state=ComputerExecutionPreparationState.PREPARED,
                prepare_result=prepare_result,
            )
        )
        request_body = {
            "schema_id": COMPUTER_EXECUTION_PREPARE_REQUEST_SCHEMA_ID,
            "resource_reference": prepare_result.plan.resource_reference,
            "request": to_json_compatible(prepare_result.plan.request.payload),
        }

        response = self._client(endpoint).post(
            "/api/v1/computer-execution-challenges",
            headers=AUTHORIZATION,
            json=request_body,
        )

        self.assertEqual(response.status_code, 201, response.text)
        self.assertEqual(response.headers["cache-control"], "no-store")
        self.assertEqual(response.json(), prepare_result.to_transport_payload())
        self.assertEqual(
            endpoint.calls,
            [
                (
                    "prepare",
                    {
                        "authority_scope": AUTHORITY_SCOPE,
                        "prepare_request_payload": request_body,
                    },
                )
            ],
        )
        forwarded = endpoint.calls[0][1]
        self.assertNotIn("command_origin", forwarded)
        self.assertNotIn("provider_id", forwarded)

    def test_prepare_outcomes_have_fixed_status_and_non_echoing_errors(self) -> None:
        cases = (
            (ComputerExecutionPreparationState.COMMAND_DENIED, 422),
            (ComputerExecutionPreparationState.UNAVAILABLE, 503),
            (ComputerExecutionPreparationState.RESOURCE_QUARANTINED, 423),
            (ComputerExecutionPreparationState.APPROVED_EXISTS, 409),
            (ComputerExecutionPreparationState.ACTIVE_LIMIT_REACHED, 409),
        )
        endpoint = _Endpoint()
        client = self.enterContext(closing(self._client(endpoint)))
        for state, expected_status in cases:
            with self.subTest(state=state):
                endpoint.calls.clear()
                endpoint.preparation = ComputerExecutionPreparationOutcome(
                    state=state, prepare_result=None
                )
                response = client.post(
                    "/api/v1/computer-execution-challenges",
                    headers=AUTHORIZATION,
                    json={"private": PRIVATE_MARKER},
                )
                self.assertEqual([name for name, _ in endpoint.calls], ["prepare"])
                self.assertEqual(response.status_code, expected_status, response.text)
                self.assertEqual(response.headers["cache-control"], "no-store")
                self.assertNotIn(PRIVATE_MARKER, response.text)

    def test_execute_requires_one_key_and_returns_exact_direct_result(self) -> None:
        result = _succeeded_result()
        endpoint = _Endpoint(execution=result)
        packet = _prepare_result().challenge_packet.to_transport_payload()
        client = self._client(endpoint)

        missing_key = client.post(
            "/api/v1/computer-executions",
            headers=AUTHORIZATION,
            content="not-json",
        )
        duplicate_key = client.post(
            "/api/v1/computer-executions",
            headers=[
                ("Authorization", AUTHORIZATION["Authorization"]),
                ("Idempotency-Key", "attempt-1"),
                ("Idempotency-Key", "attempt-2"),
            ],
            json=packet,
        )
        succeeded = client.post(
            "/api/v1/computer-executions",
            headers={**AUTHORIZATION, **IDEMPOTENCY},
            json=packet,
        )

        self.assertEqual(missing_key.status_code, 422)
        self.assertEqual(missing_key.headers["cache-control"], "no-store")
        self.assertEqual(duplicate_key.status_code, 422)
        self.assertEqual(duplicate_key.headers["cache-control"], "no-store")
        self.assertEqual(succeeded.status_code, 200, succeeded.text)
        self.assertEqual(succeeded.headers["cache-control"], "no-store")
        self.assertEqual(succeeded.json(), result.to_payload())
        self.assertEqual(
            endpoint.calls,
            [
                (
                    "execute_supervised",
                    {
                        "authority_scope": AUTHORITY_SCOPE,
                        "idempotency_key": IDEMPOTENCY["Idempotency-Key"],
                        "packet_payload": packet,
                    },
                )
            ],
        )

    def test_execute_rejects_authority_as_idempotency_before_body_endpoint_and_store(
        self,
    ) -> None:
        authority_token = "computer-http-authority-token"
        authorization_header = f"Bearer {authority_token}"
        endpoint = _Endpoint()
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = ensure_home(Path(tmpdir) / ".branespace")
            initialize_database(app_home)
            client = TestClient(
                create_asgi_app(
                    services=HttpServices(
                        status_service=StaticStatusService(_status()),
                        local_http_command_authority_verifier=(
                            LocalHttpCommandAuthorityVerifier(
                                expected_token=authority_token,
                                authority_scope=f"app_home:{app_home}",
                            )
                        ),
                        computer_execution_endpoint=endpoint,
                    )
                )
            )

            for collision_form, collision_key in (
                ("raw token", authority_token),
                ("authorization header", authorization_header),
            ):
                with (
                    self.subTest(collision_form=collision_form),
                    patch(
                        "branespace.surfaces.http.features.computer_executions.routes."
                        "parse_bounded_json_object",
                        side_effect=AssertionError("body must not be read"),
                    ) as parser,
                ):
                    response = client.post(
                        "/api/v1/computer-executions",
                        headers=[
                            ("Authorization", authorization_header),
                            ("Idempotency-Key", collision_key),
                        ],
                        content=PRIVATE_MARKER,
                    )

                    self.assertEqual(response.status_code, 422, response.text)
                    self.assertEqual(response.headers["cache-control"], "no-store")
                    self.assertNotIn(authority_token, response.text)
                    self.assertNotIn(PRIVATE_MARKER, response.text)
                    parser.assert_not_called()

            self.assertEqual(endpoint.calls, [])
            with closing(connect_readonly_database(database_path(app_home))) as connection:
                row = connection.execute(
                    "SELECT COUNT(*) AS record_count FROM command_idempotency"
                ).fetchone()
            self.assertIsNotNone(row)
            assert row is not None
            self.assertEqual(row["record_count"], 0)

    def test_execute_status_mapping_preserves_exact_metadata_only_results(self) -> None:
        cases = (
            (ComputerExecutionDirectResultState.COMMAND_DENIED, 422),
            (ComputerExecutionDirectResultState.UNAVAILABLE, 503),
            (ComputerExecutionDirectResultState.CHALLENGE_REQUIRED, 409),
            (ComputerExecutionDirectResultState.CHALLENGE_EXPIRED, 410),
            (ComputerExecutionDirectResultState.APPROVAL_DENIED, 403),
            (ComputerExecutionDirectResultState.DUPLICATE_IN_PROGRESS, 202),
            (ComputerExecutionDirectResultState.DUPLICATE_COMPLETED, 200),
            (ComputerExecutionDirectResultState.IDEMPOTENCY_CONFLICT, 409),
            (ComputerExecutionDirectResultState.RESOURCE_QUARANTINED, 423),
            (ComputerExecutionDirectResultState.OUTCOME_UNKNOWN, 503),
        )
        endpoint = _Endpoint()
        client = self.enterContext(closing(self._client(endpoint)))
        packet = _prepare_result().challenge_packet.to_transport_payload()
        for state, expected_status in cases:
            with self.subTest(state=state):
                result = _metadata_result(state)
                endpoint.calls.clear()
                endpoint.execution = result
                response = client.post(
                    "/api/v1/computer-executions",
                    headers={**AUTHORIZATION, **IDEMPOTENCY},
                    json=packet,
                )
                self.assertEqual([name for name, _ in endpoint.calls], ["execute_supervised"])
                self.assertEqual(response.status_code, expected_status, response.text)
                self.assertEqual(response.headers["cache-control"], "no-store")
                self.assertEqual(response.json(), result.to_payload())

    def test_strict_streaming_decoder_rejects_bad_json_before_endpoint(self) -> None:
        invalid_bodies = (
            ('{"duplicate":1,"duplicate":2}', 422),
            ('{"float":1.0}', 422),
            ('{"constant":NaN}', 422),
            ('{"too_large":9223372036854775808}', 422),
            ("[]", 422),
            ("{", 400),
        )
        endpoint = _Endpoint()
        client = self.enterContext(closing(self._client(endpoint)))
        for raw_body, expected_status in invalid_bodies:
            with self.subTest(raw_body=raw_body):
                response = client.post(
                    "/api/v1/computer-execution-challenges",
                    headers=AUTHORIZATION,
                    content=raw_body,
                )
                self.assertEqual(response.status_code, expected_status, response.text)
                self.assertEqual(response.headers["cache-control"], "no-store")
                self.assertEqual(endpoint.calls, [])

        oversized = client.post(
            "/api/v1/computer-execution-challenges",
            headers=AUTHORIZATION,
            content=b"{" + (b" " * 131_072),
        )
        self.assertEqual(oversized.status_code, 413)
        self.assertEqual(oversized.headers["cache-control"], "no-store")
        self.assertEqual(endpoint.calls, [])

    def test_raw_body_limit_accepts_exact_boundary_and_rejects_one_more_byte(self) -> None:
        object_prefix = b'{"bounded":1}'
        exact_body = object_prefix + (b" " * (131_072 - len(object_prefix)))
        self.assertEqual(len(exact_body), 131_072)
        accepted_endpoint = _Endpoint()

        accepted = self._client(accepted_endpoint).post(
            "/api/v1/computer-execution-challenges",
            headers=AUTHORIZATION,
            content=exact_body,
        )

        self.assertEqual(accepted.status_code, 422, accepted.text)
        self.assertEqual(accepted.headers["cache-control"], "no-store")
        self.assertEqual(len(accepted_endpoint.calls), 1)
        self.assertEqual(accepted_endpoint.calls[0][0], "prepare")

        rejected_endpoint = _Endpoint()
        rejected = self._client(rejected_endpoint).post(
            "/api/v1/computer-execution-challenges",
            headers=AUTHORIZATION,
            content=exact_body + b" ",
        )

        self.assertEqual(rejected.status_code, 413, rejected.text)
        self.assertEqual(rejected.headers["cache-control"], "no-store")
        self.assertEqual(rejected_endpoint.calls, [])

    def test_malformed_utf8_is_fixed_before_endpoint(self) -> None:
        endpoint = _Endpoint()

        response = self._client(endpoint).post(
            "/api/v1/computer-execution-challenges",
            headers=AUTHORIZATION,
            content=b'{"value":"\xff"}',
        )

        self.assertEqual(response.status_code, 400, response.text)
        self.assertEqual(response.headers["cache-control"], "no-store")
        self.assertEqual(endpoint.calls, [])

    def test_authority_precedes_endpoint_lookup_and_body_iteration(self) -> None:
        status = _status()
        app = create_asgi_app(
            services=HttpServices(
                status_service=StaticStatusService(status),
                local_http_command_authority_verifier=_Verifier(allowed=False),
                computer_execution_endpoint=None,
            )
        )
        with patch(
            "branespace.surfaces.http.features.computer_executions.routes.parse_bounded_json_object",
            side_effect=AssertionError("body must not be read"),
        ) as parser:
            response = TestClient(app).post(
                "/api/v1/computer-executions",
                content=PRIVATE_MARKER,
            )

        self.assertEqual(response.status_code, 401)
        self.assertEqual(response.headers["cache-control"], "no-store")
        self.assertNotIn(PRIVATE_MARKER, response.text)
        parser.assert_not_called()

        endpoint = _Endpoint()
        with patch(
            "branespace.surfaces.http.features.computer_executions.routes.parse_bounded_json_object",
            side_effect=AssertionError("body must not be read"),
        ) as duplicate_parser:
            duplicate = self._client(endpoint).post(
                "/api/v1/computer-executions",
                headers=[
                    ("Authorization", AUTHORIZATION["Authorization"]),
                    ("Authorization", AUTHORIZATION["Authorization"]),
                    ("Idempotency-Key", IDEMPOTENCY["Idempotency-Key"]),
                ],
                content=PRIVATE_MARKER,
            )

        self.assertEqual(duplicate.status_code, 401)
        self.assertEqual(duplicate.headers["cache-control"], "no-store")
        self.assertNotIn(PRIVATE_MARKER, duplicate.text)
        duplicate_parser.assert_not_called()
        self.assertEqual(endpoint.calls, [])

    def test_every_computer_route_requires_authority_before_endpoint_work(self) -> None:
        endpoint = _Endpoint()
        client = self._client(endpoint)
        responses = (
            client.get("/api/v1/computer-resources"),
            client.post(
                "/api/v1/computer-execution-challenges",
                content=PRIVATE_MARKER,
            ),
            client.post(
                "/api/v1/computer-executions",
                headers=IDEMPOTENCY,
                content=PRIVATE_MARKER,
            ),
            client.get(f"/api/v1/computer-executions/{OPERATION_ID}"),
        )

        for response in responses:
            self.assertEqual(response.status_code, 401, response.text)
            self.assertEqual(response.headers["cache-control"], "no-store")
            self.assertNotIn(PRIVATE_MARKER, response.text)
        self.assertEqual(endpoint.calls, [])

    def test_raw_self_approval_fields_are_rejected_by_production_service(self) -> None:
        packet = _prepare_result().challenge_packet.to_transport_payload()
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = Path(tmpdir) / ".branespace"
            endpoint = AppComputerExecutionEndpoint(
                storage_provider=SQLiteConversationStorageProvider(database_path(app_home)),
                app_home=app_home,
                mounted_runtime=_ProductionMountedRuntime(),  # type: ignore[arg-type]
                process_gates=ComputerExecutionProcessGates(),
            )
            client = self._client(endpoint)

            for field_name in ("confirmed", "approved", "approval", "presenter"):
                with self.subTest(field_name=field_name):
                    response = client.post(
                        "/api/v1/computer-executions",
                        headers={
                            **AUTHORIZATION,
                            "Idempotency-Key": f"computer-http-{field_name}",
                        },
                        json={**packet, field_name: PRIVATE_MARKER},
                    )
                    self.assertEqual(response.status_code, 422, response.text)
                    self.assertEqual(response.headers["cache-control"], "no-store")
                    self.assertEqual(response.json()["state"], "command_denied")
                    self.assertNotIn(PRIVATE_MARKER, response.text)

            self.assertFalse(app_home.exists())

    def test_running_endpoint_and_service_follow_replaced_mounted_computer_catalog(self) -> None:
        from unittest.mock import Mock

        from branespace.app.services.extensions.runtime.computer.computer_mount_state import (
            MOUNTED_COMPUTER_RESOURCES_UNAVAILABLE_REASON,
            MountedComputerResourcesUnavailable,
        )

        class _MutableMountedRuntime:
            def __init__(self, initial: object) -> None:
                self.computer_resources = initial

        stopped_catalog = Mock()
        stopped_catalog.inspection_records.side_effect = MountedComputerResourcesUnavailable(
            MOUNTED_COMPUTER_RESOURCES_UNAVAILABLE_REASON
        )
        stopped_catalog.prepare_resource_for_challenge.side_effect = (
            MountedComputerResourcesUnavailable(MOUNTED_COMPUTER_RESOURCES_UNAVAILABLE_REASON)
        )
        ready_record = _resource_record()
        expanded_catalog = Mock()
        expanded_catalog.inspection_records.return_value = (ready_record,)
        expanded_catalog.prepare_resource_for_challenge.side_effect = (
            MountedComputerResourcesUnavailable(MOUNTED_COMPUTER_RESOURCES_UNAVAILABLE_REASON)
        )
        prepare_result = _prepare_result()
        prepare_body = {
            "schema_id": COMPUTER_EXECUTION_PREPARE_REQUEST_SCHEMA_ID,
            "resource_reference": prepare_result.plan.resource_reference,
            "request": to_json_compatible(prepare_result.plan.request.payload),
        }

        with (
            tempfile.TemporaryDirectory() as tmpdir,
            patch(
                "branespace.app.services.computer_executions.direct.queries.durable_quarantined_computer_resource_lock_ids",
                return_value=(),
            ),
            patch(
                "branespace.app.services.computer_executions.direct.commands.durable_quarantined_computer_resource_lock_ids",
                return_value=(),
            ),
        ):
            app_home = Path(tmpdir) / ".branespace"
            runtime = _MutableMountedRuntime(stopped_catalog)
            endpoint = AppComputerExecutionEndpoint(
                storage_provider=SQLiteConversationStorageProvider(database_path(app_home)),
                app_home=app_home,
                mounted_runtime=runtime,  # type: ignore[arg-type]
                process_gates=ComputerExecutionProcessGates(),
            )
            client = self._client(endpoint)

            before = client.get("/api/v1/computer-resources", headers=AUTHORIZATION)
            self.assertEqual(before.status_code, 503, before.text)
            before_prepare = client.post(
                "/api/v1/computer-execution-challenges",
                headers=AUTHORIZATION,
                json=prepare_body,
            )
            self.assertEqual(before_prepare.status_code, 503, before_prepare.text)
            stopped_catalog.prepare_resource_for_challenge.assert_called_once()
            expanded_catalog.prepare_resource_for_challenge.assert_not_called()

            runtime.computer_resources = expanded_catalog
            self.assertIs(endpoint._catalog, expanded_catalog)
            self.assertIs(endpoint._service._catalog, expanded_catalog)

            after = client.get("/api/v1/computer-resources", headers=AUTHORIZATION)
            self.assertEqual(after.status_code, 200, after.text)
            self.assertEqual(
                after.json(),
                [to_json_compatible(ready_record.payload)],
            )
            self.assertEqual(after.json()[0]["execution_ready"], True)
            after_prepare = client.post(
                "/api/v1/computer-execution-challenges",
                headers=AUTHORIZATION,
                json=prepare_body,
            )
            self.assertEqual(after_prepare.status_code, 503, after_prepare.text)
            expanded_catalog.prepare_resource_for_challenge.assert_called_once()

    def test_operation_inspection_is_exact_authenticated_and_metadata_only(self) -> None:
        inspection = _inspection()
        endpoint = _Endpoint(inspection=inspection)
        client = self._client(endpoint)

        found = client.get(
            f"/api/v1/computer-executions/{OPERATION_ID}",
            headers=AUTHORIZATION,
        )
        endpoint.inspection = None
        missing = client.get(
            f"/api/v1/computer-executions/{OPERATION_ID}",
            headers=AUTHORIZATION,
        )
        invalid = client.get(
            "/api/v1/computer-executions/not-a-uuid",
            headers=AUTHORIZATION,
        )

        self.assertEqual(found.status_code, 200, found.text)
        self.assertEqual(found.headers["cache-control"], "no-store")
        self.assertEqual(found.json(), inspection.to_payload())
        self.assertNotIn("challenge_token", found.text)
        self.assertNotIn("executable", found.text)
        self.assertNotIn("data_base64", found.text)
        self.assertNotIn("provider_response", found.text)
        self.assertEqual(missing.status_code, 404)
        self.assertEqual(missing.headers["cache-control"], "no-store")
        self.assertEqual(invalid.status_code, 422)
        self.assertEqual(invalid.headers["cache-control"], "no-store")

    def test_failures_and_unmatched_sensitive_paths_are_no_store_and_fixed(self) -> None:
        endpoint = _Endpoint(fail=True)
        client = self._client(endpoint)

        unavailable = client.get("/api/v1/computer-resources", headers=AUTHORIZATION)
        unmatched = client.get(
            "/api/v1/computer-executions/00000000-0000-4000-8000-000000000004/extra"
        )
        no_approval = client.post(
            "/api/v1/computer-executions/00000000-0000-4000-8000-000000000004/approve"
        )

        self.assertEqual(unavailable.status_code, 503)
        self.assertEqual(unavailable.headers["cache-control"], "no-store")
        self.assertNotIn(PRIVATE_MARKER, unavailable.text)
        self.assertEqual(unmatched.status_code, 404)
        self.assertEqual(unmatched.headers["cache-control"], "no-store")
        self.assertEqual(no_approval.status_code, 404)
        self.assertEqual(no_approval.headers["cache-control"], "no-store")

    def _client(self, endpoint: _Endpoint) -> TestClient:
        return TestClient(
            create_asgi_app(
                services=HttpServices(
                    status_service=StaticStatusService(_status()),
                    local_http_command_authority_verifier=_Verifier(),
                    computer_execution_endpoint=endpoint,
                )
            )
        )


class ComputerExecutionHttpContractTests(unittest.TestCase):
    def test_preparation_outcome_enforces_exact_state_and_result_shape(self) -> None:
        prepare_result = _prepare_result()
        prepared = ComputerExecutionPreparationOutcome(
            state=ComputerExecutionPreparationState.PREPARED,
            prepare_result=prepare_result,
        )

        self.assertIs(prepared.prepare_result, prepare_result)
        with self.assertRaises(ValueError):
            ComputerExecutionPreparationOutcome(
                state=ComputerExecutionPreparationState.PREPARED,
                prepare_result=None,
            )
        with self.assertRaises(ValueError):
            ComputerExecutionPreparationOutcome(
                state=ComputerExecutionPreparationState.UNAVAILABLE,
                prepare_result=prepare_result,
            )
        with self.assertRaises(ValueError):
            ComputerExecutionPreparationOutcome(
                state=ComputerExecutionPreparationState.UNAVAILABLE,
                prepare_result=object(),  # type: ignore[arg-type]
            )


@dataclass(slots=True)
class _Endpoint:
    resources: tuple[ComputerResourceInspectionRecord, ...] = ()
    preparation: ComputerExecutionPreparationOutcome = field(
        default_factory=lambda: ComputerExecutionPreparationOutcome(
            state=ComputerExecutionPreparationState.COMMAND_DENIED,
            prepare_result=None,
        )
    )
    execution: ComputerExecutionDirectResult = field(
        default_factory=lambda: _metadata_result(ComputerExecutionDirectResultState.COMMAND_DENIED)
    )
    inspection: ComputerExecutionOperationInspection | None = None
    calls: list[tuple[str, dict[str, object]]] = field(default_factory=list)
    fail: bool = False

    async def list_resources(self) -> tuple[ComputerResourceInspectionRecord, ...]:
        self.calls.append(("list_resources", {}))
        self._maybe_fail()
        return self.resources

    async def prepare(
        self,
        **kwargs: object,
    ) -> ComputerExecutionPreparationOutcome:
        self.calls.append(("prepare", kwargs))
        self._maybe_fail()
        return self.preparation

    async def execute_supervised(
        self,
        **kwargs: object,
    ) -> ComputerExecutionDirectResult:
        self.calls.append(("execute_supervised", kwargs))
        self._maybe_fail()
        return self.execution

    async def inspect(
        self,
        **kwargs: object,
    ) -> ComputerExecutionOperationInspection | None:
        self.calls.append(("inspect", kwargs))
        self._maybe_fail()
        return self.inspection

    def _maybe_fail(self) -> None:
        if self.fail:
            raise RuntimeError(PRIVATE_MARKER)


@dataclass(frozen=True, slots=True)
class _ProductionMountedRuntime:
    computer_resources: object = field(default_factory=object)


def _resource_record() -> ComputerResourceInspectionRecord:
    return inspect_computer_resource(
        _descriptor(),
        resource_quarantined=False,
        handler_present=True,
        supervisor_available=True,
    )


def _metadata_result(
    state: ComputerExecutionDirectResultState,
) -> ComputerExecutionDirectResult:
    operation_id = None
    resource_quarantined = False
    duplicate_state = None
    if state is ComputerExecutionDirectResultState.DUPLICATE_IN_PROGRESS:
        from branespace.kernel.domain.computer.executions.supervision_primitives import (
            ComputerExecutionDuplicateState,
        )

        operation_id = OPERATION_ID
        resource_quarantined = True
        duplicate_state = ComputerExecutionDuplicateState.IN_PROGRESS
    elif state is ComputerExecutionDirectResultState.DUPLICATE_COMPLETED:
        from branespace.kernel.domain.computer.executions.supervision_primitives import (
            ComputerExecutionDuplicateState,
        )

        operation_id = OPERATION_ID
        duplicate_state = ComputerExecutionDuplicateState.COMPLETED
    elif state in {
        ComputerExecutionDirectResultState.RESOURCE_QUARANTINED,
        ComputerExecutionDirectResultState.OUTCOME_UNKNOWN,
    }:
        operation_id = OPERATION_ID
        resource_quarantined = True
    return ComputerExecutionDirectResult(
        schema_id=COMPUTER_EXECUTION_DIRECT_RESULT_SCHEMA_ID,
        state=state,
        challenge_id=_prepare_result().plan.challenge_id,
        operation_id=operation_id,
        reason_code="bounded_reason",
        resource_quarantined=resource_quarantined,
        duplicate_state=duplicate_state,
        provider_response=None,
    )


def _inspection() -> ComputerExecutionOperationInspection:
    limits, policy, binding = _resource_values()
    plan = _plan(
        command_origin="local.http",
        authority_scope=AUTHORITY_SCOPE,
        binding_digest=binding.digest,
        policy_digest=policy.digest,
        limits_digest=limits.digest,
    )
    challenge, authority = _consumed(
        plan=plan,
        physical_resource_lock_id=binding.physical_resource_lock_id,
    )
    operation = create_intent_computer_execution_operation(
        challenge=challenge,
        authority=authority,
        intent_event_id=INTENT_EVENT_ID,
        http_idempotency_request_digest=(
            computer_execution_http_idempotency_request_digest(
                binding_digest=binding.digest,
                challenge_id=challenge.challenge_id,
                plan_commitment=challenge.plan_commitment,
                request_schema_id=challenge.request_schema_id,
                authority_scope=AUTHORITY_SCOPE,
            )
        ),
        recorded_at=ISSUED_AT,
    )
    return ComputerExecutionOperationInspection(
        schema_id=COMPUTER_EXECUTION_OPERATION_INSPECTION_SCHEMA_ID,
        operation=operation,
        authority=authority,
        binding=binding,
        policy=policy,
        limits=limits,
        quarantine=computer_resource_quarantine_for_operation(operation),
        terminal_present=False,
    )


if __name__ == "__main__":
    unittest.main()
