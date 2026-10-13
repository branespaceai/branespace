from __future__ import annotations

import io
import json
import tempfile
import unittest
from collections.abc import Iterator
from contextlib import contextmanager, redirect_stderr, redirect_stdout
from dataclasses import dataclass
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

from branespace.app.cli.commands.agentic import computer_executions as computer_cli
from branespace.app.cli.main import main
from branespace.app.runtime.storage.selection import initialize_selected_core, select_core_storage
from branespace.app.server.features.computer_executions.composition import (
    AppComputerExecutionEndpoint,
)
from branespace.app.services.computer_executions.approvals import presenter
from branespace.app.services.computer_executions.approvals.packets import (
    parse_unique_computer_execution_challenge_packet,
    verify_computer_execution_challenge_packet,
)
from branespace.app.services.computer_executions.approvals.presenter import (
    LocalComputerExecutionPresenterState,
    approve_supervised_computer_execution_from_local_controlling_terminal,
)
from branespace.app.services.computer_executions.custody.gates import (
    ComputerExecutionProcessGates,
    ComputerExecutionProcessGateShutdownState,
)
from branespace.app.services.computer_executions.persistence.operations import (
    read_durable_challenge,
)
from branespace.app.services.extensions.runtime.computer.computer_mounts import (
    MountedComputerResourceCatalog,
)
from branespace.bootstrap.home.paths import ensure_home
from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes
from branespace.kernel.domain.computer.executions.supervision_plans import (
    computer_execution_plan_commitment,
    parse_computer_execution_prepare_result,
)
from branespace.kernel.domain.computer.executions.supervision_primitives import (
    ComputerSupervisedChallengeState,
)
from branespace.kernel.domain.computer.resources.computer_resources import (
    COMPUTER_EXECUTE_TRUSTED_HOST_POSIX_ARGV_CONTRACT_ID,
    ComputerExecutionRequest,
    ComputerExecutionResponse,
)
from branespace.kernel.domain.computer.resources.execution_limits_policies import (
    ComputerExecutionLimits,
)
from branespace.kernel.domain.substrate.json_values import to_json_compatible
from branespace.surfaces.http.application.asgi import create_asgi_app
from branespace.surfaces.http.application.services import HttpServices
from tests.support.computer.resources.mounts import (
    _facet,
    _FakeSupervisorLease,
    _FakeSupervisorManager,
    _mount,
    _patched_host_facts,
    _valid_resolver,
)
from tests.support.computer.surfaces.http import (
    AUTHORIZATION,
    IDEMPOTENCY,
    _status,
    _succeeded_result,
    _Verifier,
)
from tests.support.computer.surfaces.terminals import (
    _FakeTerminal,
    _open_fake_terminal,
    _Terminal,
)
from tests.support.http.fakes import StaticStatusService


@dataclass(frozen=True, slots=True)
class _Invocation:
    request: ComputerExecutionRequest
    deadline_monotonic_ns: int
    limits: ComputerExecutionLimits


class _MountedRuntime:
    def __init__(self, catalog: MountedComputerResourceCatalog) -> None:
        self.computer_resources = catalog
        self.events: list[str] = []
        self.stopped = False

    async def start(self) -> None:
        self.events.append("runtime.start")

    async def stop(self) -> None:
        self.events.append("runtime.stop")
        self.stop_now()

    def stop_now(self) -> None:
        if self.stopped:
            return
        self.computer_resources.stop()
        self.stopped = True


@dataclass(frozen=True, slots=True)
class _ProductionSurfaceFixture:
    app_home: Path
    storage_provider: object
    runtime: _MountedRuntime
    provider_response: ComputerExecutionResponse
    invocations: list[_Invocation]


def _approve_prepared_packet(
    *,
    app_home: Path,
    storage_provider,
    packet_payload: object,
) -> LocalComputerExecutionPresenterState:
    return presenter.approve_prepared_supervised_computer_execution_from_local_controlling_terminal(
        storage_provider=storage_provider,
        app_home=app_home,
        packet_payload=packet_payload,
    )


@contextmanager
def _production_surface_fixture(storage_provider=None) -> Iterator[_ProductionSurfaceFixture]:
    with tempfile.TemporaryDirectory() as tmpdir:
        app_home = ensure_home(Path(tmpdir) / ".branespace")
        if storage_provider is None:
            initialize_selected_core(app_home)
            storage_provider = select_core_storage(app_home).conversation_storage()
        manager = _FakeSupervisorManager()
        provider_response = _succeeded_result().provider_response
        if provider_response is None:
            raise AssertionError("provider response fixture is unavailable")
        invocations: list[_Invocation] = []
        original_invoke = _FakeSupervisorLease.invoke

        def invoke_with_validated_response(
            lease: _FakeSupervisorLease,
            *,
            request: ComputerExecutionRequest,
            deadline_monotonic_ns: int,
            limits: ComputerExecutionLimits,
        ) -> ComputerExecutionResponse:
            original_invoke(
                lease,
                request=request,
                deadline_monotonic_ns=deadline_monotonic_ns,
                limits=limits,
            )
            invocations.append(
                _Invocation(
                    request=request,
                    deadline_monotonic_ns=deadline_monotonic_ns,
                    limits=limits,
                )
            )
            return provider_response

        with (
            patch(
                "branespace.app.services.extensions.runtime.computer.computer_mount_state."
                "ComputerProviderSupervisorManager",
                return_value=manager,
            ),
            _patched_host_facts(),
            patch.object(
                _FakeSupervisorLease,
                "invoke",
                invoke_with_validated_response,
            ),
        ):
            catalog = _mount((_facet(resolver=_valid_resolver, with_handler=True),))
            runtime = _MountedRuntime(catalog)
            try:
                yield _ProductionSurfaceFixture(
                    app_home=app_home,
                    storage_provider=storage_provider,
                    runtime=runtime,
                    provider_response=provider_response,
                    invocations=invocations,
                )
            finally:
                runtime.stop_now()


class ComputerExecutionSurfaceParityTests(unittest.TestCase):
    def test_http_packet_crosses_cli_approval_and_http_execution_exactly_once(
        self,
    ) -> None:
        with _production_surface_fixture() as fixture:
            endpoint = AppComputerExecutionEndpoint(
                storage_provider=fixture.storage_provider,
                app_home=fixture.app_home,
                mounted_runtime=fixture.runtime,  # type: ignore[arg-type]
                process_gates=ComputerExecutionProcessGates(),
            )
            app = create_asgi_app(
                services=HttpServices(
                    status_service=StaticStatusService(_status()),
                    local_http_command_authority_verifier=_Verifier(),
                    computer_execution_endpoint=endpoint,
                )
            )
            shutdown_state = None
            try:
                with TestClient(app) as client:
                    resources = client.get(
                        "/api/v1/computer-resources",
                        headers=AUTHORIZATION,
                    )
                    self.assertEqual(resources.status_code, 200, resources.text)
                    resource_reference = resources.json()[0]["descriptor"]["resource_reference"]
                    prepared_response = client.post(
                        "/api/v1/computer-execution-challenges",
                        headers=AUTHORIZATION,
                        json={
                            "schema_id": ("computer.execute.prepare_request.direct_supervised.v1"),
                            "resource_reference": resource_reference,
                            "request": {
                                "schema_version": 1,
                                "executable": "/bin/printf",
                                "arguments": ["%s", "hello"],
                                "cwd": "/tmp",
                            },
                        },
                    )
                    self.assertEqual(
                        prepared_response.status_code,
                        201,
                        prepared_response.text,
                    )
                    prepared = parse_computer_execution_prepare_result(
                        prepared_response.json(),
                        contract_id=(COMPUTER_EXECUTE_TRUSTED_HOST_POSIX_ARGV_CONTRACT_ID),
                    )
                    packet_payload = prepared.challenge_packet.to_transport_payload()
                    self.assertEqual(
                        prepared_response.json()["challenge_packet"],
                        packet_payload,
                    )

                    terminal = _FakeTerminal(
                        packet_bytes=canonical_json_bytes(packet_payload),
                        presenter_approved=True,
                    )
                    with patch.object(
                        presenter,
                        "open_local_computer_execution_controlling_terminal",
                        side_effect=_open_fake_terminal(terminal),
                    ):
                        approval_state = (
                            approve_supervised_computer_execution_from_local_controlling_terminal(
                                storage_provider=fixture.storage_provider,
                                app_home=fixture.app_home,
                            )
                        )
                    self.assertIs(
                        approval_state,
                        LocalComputerExecutionPresenterState.APPROVED,
                    )
                    approved = read_durable_challenge(
                        storage_provider=fixture.storage_provider,
                        app_home=fixture.app_home,
                        challenge_id=prepared.plan.challenge_id,
                    )
                    self.assertIsNotNone(approved)
                    assert approved is not None
                    self.assertIs(approved.state, ComputerSupervisedChallengeState.APPROVED)
                    self.assertEqual(
                        approved.plan_commitment,
                        prepared.plan_commitment,
                    )

                    executed = client.post(
                        "/api/v1/computer-executions",
                        headers={**AUTHORIZATION, **IDEMPOTENCY},
                        json=packet_payload,
                    )
                    self.assertEqual(executed.status_code, 200, executed.text)
                    self.assertEqual(executed.json()["state"], "succeeded")
                    self.assertEqual(
                        executed.json()["provider_response"],
                        to_json_compatible(fixture.provider_response.payload),
                    )
                    operation_id = executed.json()["operation_id"]

                    duplicate = client.post(
                        "/api/v1/computer-executions",
                        headers={**AUTHORIZATION, **IDEMPOTENCY},
                        json=packet_payload,
                    )
                    self.assertEqual(duplicate.status_code, 200, duplicate.text)
                    self.assertEqual(duplicate.json()["state"], "duplicate_completed")
                    self.assertIsNone(duplicate.json()["provider_response"])

                    inspection = client.get(
                        f"/api/v1/computer-executions/{operation_id}",
                        headers=AUTHORIZATION,
                    )
                    self.assertEqual(inspection.status_code, 200, inspection.text)
                    inspection_payload = inspection.json()
                    self.assertEqual(
                        inspection_payload["operation"]["plan_commitment"],
                        prepared.plan_commitment,
                    )
                    self.assertEqual(
                        inspection_payload["authority"]["plan_commitment"],
                        prepared.plan_commitment,
                    )
                    for response in (
                        resources,
                        prepared_response,
                        executed,
                        duplicate,
                        inspection,
                    ):
                        self.assertEqual(response.headers["cache-control"], "no-store")
            finally:
                endpoint.begin_shutdown()
                shutdown_state = endpoint.finish_shutdown(timeout_seconds=1.0).state

            self.assertIs(
                shutdown_state,
                ComputerExecutionProcessGateShutdownState.COMPLETE,
            )
            self.assertEqual(len(fixture.invocations), 1)
            consumed = read_durable_challenge(
                storage_provider=fixture.storage_provider,
                app_home=fixture.app_home,
                challenge_id=prepared.plan.challenge_id,
            )
            self.assertIsNotNone(consumed)
            assert consumed is not None
            self.assertIs(consumed.state, ComputerSupervisedChallengeState.CONSUMED)
            self.assertEqual(consumed.plan_commitment, prepared.plan_commitment)

    def test_direct_cli_uses_the_same_production_service_and_packet_commitment(
        self,
    ) -> None:
        with _production_surface_fixture() as fixture:
            selection_terminal = _Terminal([], selected_index=0)
            confirmation_terminal = _FakeTerminal(
                packet_bytes=b"",
                presenter_approved=True,
            )
            captured_packets: list[object] = []

            def capture_and_approve(
                *,
                app_home: Path,
                storage_provider,
                packet_payload: object,
            ) -> LocalComputerExecutionPresenterState:
                captured_packets.append(packet_payload)
                return _approve_prepared_packet(
                    app_home=app_home,
                    storage_provider=storage_provider,
                    packet_payload=packet_payload,
                )

            stdout = io.StringIO()
            stderr = io.StringIO()
            with (
                patch.object(
                    computer_cli,
                    "load_and_mount_plugin_runtime",
                    return_value=fixture.runtime,
                ),
                patch.object(
                    computer_cli,
                    "open_local_computer_execution_controlling_terminal",
                    return_value=selection_terminal,
                ),
                patch.object(
                    computer_cli,
                    "approve_prepared_supervised_computer_execution_from_local_controlling_terminal",
                    side_effect=capture_and_approve,
                ),
                patch.object(
                    presenter,
                    "open_local_computer_execution_controlling_terminal",
                    side_effect=_open_fake_terminal(confirmation_terminal),
                ),
                redirect_stdout(stdout),
                redirect_stderr(stderr),
            ):
                exit_code = main(
                    [
                        "computer-executions",
                        "execute",
                        "--home",
                        str(fixture.app_home),
                        "--executable",
                        "/bin/printf",
                        "--cwd",
                        "/tmp",
                        "--argument",
                        "%s",
                        "--argument",
                        "hello",
                    ]
                )

            self.assertEqual(exit_code, 0, stderr.getvalue())
            self.assertEqual(stderr.getvalue(), "")
            self.assertEqual(fixture.runtime.events, ["runtime.start", "runtime.stop"])
            self.assertEqual(len(fixture.invocations), 1)
            self.assertEqual(len(captured_packets), 1)
            parsed = parse_unique_computer_execution_challenge_packet(captured_packets[0])
            self.assertIsNotNone(parsed)
            assert parsed is not None
            durable = read_durable_challenge(
                storage_provider=fixture.storage_provider,
                app_home=fixture.app_home,
                challenge_id=parsed.challenge_id,
            )
            self.assertIsNotNone(durable)
            assert durable is not None
            self.assertIs(durable.state, ComputerSupervisedChallengeState.CONSUMED)
            verified = verify_computer_execution_challenge_packet(
                parsed=parsed,
                challenge=durable,
            )
            self.assertIsNotNone(verified)
            assert verified is not None
            self.assertEqual(
                durable.plan_commitment,
                computer_execution_plan_commitment(
                    verified.plan,
                    verified.packet.challenge_token,
                ),
            )
            output = json.loads(stdout.getvalue())
            self.assertEqual(output["state"], "succeeded")
            self.assertEqual(output["challenge_id"], parsed.challenge_id)
            self.assertEqual(
                output["provider_response"],
                to_json_compatible(fixture.provider_response.payload),
            )


if __name__ == "__main__":
    unittest.main()
