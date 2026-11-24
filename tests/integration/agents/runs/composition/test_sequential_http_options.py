from __future__ import annotations

import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from typing import Any, cast
from unittest.mock import patch

from fastapi.testclient import TestClient
from httpx import Response

from branespace.app.server.features.agents.agent_runs.sequential_composition import (
    AppSequentialAgentRunsHttpEndpoint,
    sequential_run_composition_options_projection_from_result,
)
from branespace.app.server.features.agents.agent_runs.sequential_execution_lanes import (
    SequentialHttpServerExecutionLanes,
)
from branespace.app.services.agents.runs.sequential.inspection.option_values import (
    SEQUENTIAL_RUN_COMPOSITION_OPTIONS_SCHEMA_ID,
    SEQUENTIAL_RUN_COMPOSITION_OPTIONS_SCHEMA_VERSION,
    SEQUENTIAL_RUN_COMPOSITION_OPTIONS_UNAVAILABLE_REASON,
    SequentialRunCompositionOptions,
    SequentialRunCompositionOptionsResult,
    SequentialRunCompositionOptionsState,
    SequentialRunComputerCompositionOption,
    SequentialRunModelCompositionOption,
)
from branespace.app.services.extensions.management.lifecycle.commands import disable_plugin
from branespace.app.services.models.provider_options import MODEL_PROVIDER_OPTION_UNAVAILABLE
from branespace.kernel.domain.computer.resources.resource_selections import (
    ComputerSelectionId,
)
from branespace.kernel.domain.governance.http_command_authority import (
    LocalHttpCommandAuthorityDecision,
)
from branespace.kernel.domain.substrate.status import (
    KernelStatus,
    StatusCheck,
    StatusState,
)
from branespace.surfaces.http.application.asgi import create_asgi_app
from branespace.surfaces.http.application.services import HttpServices
from branespace.surfaces.http.features.agents.agent_runs.sequential.contracts import (
    SequentialRunCompositionOptionsProjection,
    SequentialRunComputerOptionProjection,
    SequentialRunMemoryBoundOptionProjection,
    SequentialRunModelOptionProjection,
)
from tests.integration.agents.runs.composition.test_sequential_options import (
    _HANDLER_SOURCE,
    _model_options_result,
)
from tests.support.agents.sequential.runtime import (
    AGENT_PROVIDER_ID as FIXTURE_AGENT_PROVIDER_ID,
)
from tests.support.agents.sequential.runtime import (
    sequential_runtime_fixture,
)
from tests.support.computer.resources.descriptors import _descriptor
from tests.support.http.fakes import StaticStatusService
from tests.support.memory.operations.operation_plan_dependencies import MODEL_INFER_PROVIDER_ID
from tests.support.memory.operations.operation_plans import PROVIDER_TWO_PLUGIN_ID
from tests.support.substrate.home import sqlite_storage_provider

PATH = "/api/v1/agent-runs/sequential/composition-options"
AGENT_PROVIDER_ID = "ai.branespace.core.agentic_engine.sequential"
AUTHORIZATION = "Bearer test-authority"
MEMORY_RECALL_PROVIDER_ID = "ai.branespace.memory.local_vector.recall"
MEMORY_OBSERVE_PROVIDER_ID = "ai.branespace.memory.local_vector.observe"
MEMORY_PLUGIN_ID = "ai.branespace.memory.local_vector"
MEMORY_SCOPE_ID = "agent.memory.scope.personal.v1"
COMPUTER_SELECTION_ID = ComputerSelectionId("sha256:" + ("a" * 64))


class SequentialHttpCompositionOptionsTests(unittest.TestCase):
    def test_http_resolves_exact_saved_model_outside_recommended_catalog_without_substitution(
        self,
    ) -> None:
        exact_model_id = "account-visible-exact-model"
        lanes = SequentialHttpServerExecutionLanes(start_max_workers=1)
        self.addCleanup(lanes.close_after_custody_settlement)
        with (
            tempfile.TemporaryDirectory() as temporary,
            sequential_runtime_fixture(
                Path(temporary),
                handler_source=_HANDLER_SOURCE,
            ) as fixture,
            patch(
                "branespace.app.services.agents.runs.sequential.inspection.options."
                "list_model_provider_options_from_mounted_runtime",
                side_effect=lambda **values: _model_options_result(
                    fixture,
                    requested_provider_id=values["provider_id"],
                ),
            ),
        ):
            agent_provider_id = FIXTURE_AGENT_PROVIDER_ID
            storage_provider = sqlite_storage_provider(fixture.app_home)
            endpoint = AppSequentialAgentRunsHttpEndpoint(
                app_home=fixture.app_home,
                storage_provider=storage_provider,
                plugin_source_roots=(fixture.source_root,),
                mounted_runtime=fixture.mounted_runtime,
                authority_scope="app_home:/test",
                challenge_custody=cast(Any, object()),
                command_coordinator=cast(Any, object()),
                execution_lanes=lanes,
                shell_origin=None,
            )
            client = self._client(endpoint)
            query = (
                f"{PATH}?agent_provider_id={agent_provider_id}"
                f"&exact_model_provider_id={MODEL_INFER_PROVIDER_ID}"
                f"&exact_model_id={exact_model_id}"
            )
            listed = _model_options_result(
                fixture,
                requested_provider_id=MODEL_INFER_PROVIDER_ID,
            ).options[0]
            self.assertNotEqual(listed.model_id, exact_model_id)
            with patch(
                "branespace.app.services.agents.runs.sequential.inspection.options."
                "resolve_model_provider_option",
                return_value=replace(listed, model_id=exact_model_id),
            ) as resolve:
                response = client.get(query, headers={"Authorization": AUTHORIZATION})
                # This profile uses no Memory. Changing a Memory plugin on the same
                # mounted node must preserve its exact model and computer choices.
                disabled = disable_plugin(
                    home=fixture.app_home,
                    plugin_id=PROVIDER_TWO_PLUGIN_ID,
                    command_origin="local.cli",
                    storage_provider=storage_provider,
                )
                self.assertTrue(disabled.changed)
                after_change = client.get(query, headers={"Authorization": AUTHORIZATION})
            self.assertEqual(response.status_code, 200, response.text)
            self.assertEqual(after_change.status_code, 200, after_change.text)
            self.assertEqual(after_change.json(), response.json())
            self.assert_no_store(response)
            self.assertIn(
                (MODEL_INFER_PROVIDER_ID, exact_model_id),
                tuple(
                    (item["model_provider_id"], item["model_id"])
                    for item in response.json()["model_options"]
                ),
            )
            self.assertEqual(resolve.call_args.kwargs["model_id"], exact_model_id)
            with patch(
                "branespace.app.services.agents.runs.sequential.inspection.options."
                "resolve_model_provider_option",
                return_value=replace(
                    listed,
                    model_id=exact_model_id,
                    availability=MODEL_PROVIDER_OPTION_UNAVAILABLE,
                ),
            ):
                unsupported = client.get(query, headers={"Authorization": AUTHORIZATION})
            self.assertEqual(unsupported.status_code, 503, unsupported.text)
            self.assert_no_store(unsupported)
            self.assertNotIn("model_options", unsupported.json())
            with patch(
                "branespace.app.services.agents.runs.sequential.inspection.options."
                "resolve_model_provider_option",
                side_effect=ValueError("PRIVATE model unavailable"),
            ):
                unavailable = client.get(query, headers={"Authorization": AUTHORIZATION})
            self.assertEqual(unavailable.status_code, 503, unavailable.text)
            self.assert_no_store(unavailable)
            self.assertNotIn("PRIVATE", unavailable.text)
            self.assertNotIn("model_options", unavailable.json())

    def test_server_composition_maps_only_exact_ready_or_unavailable_results(self) -> None:
        descriptor = _descriptor()
        options = SequentialRunCompositionOptions(
            schema_id=SEQUENTIAL_RUN_COMPOSITION_OPTIONS_SCHEMA_ID,
            schema_version=SEQUENTIAL_RUN_COMPOSITION_OPTIONS_SCHEMA_VERSION,
            execution_profile="agent.run.sequential.trusted_host.v1",
            host_generation_id="00000000-0000-4000-8000-000000000090",
            agent_provider_id=AGENT_PROVIDER_ID,
            model_options=(
                SequentialRunModelCompositionOption(
                    model_provider_id="model.local",
                    model_id="model-a",
                    model_provider_class="local_runtime",
                    model_data_egress_class="local_process",
                ),
            ),
            memory_disabled_available=True,
            memory_bound_options=(),
            computer_options=(
                SequentialRunComputerCompositionOption(
                    computer_selection_id=COMPUTER_SELECTION_ID,
                    resource_reference=descriptor.resource_reference,
                    descriptor=descriptor,
                ),
            ),
        )
        ready = sequential_run_composition_options_projection_from_result(
            SequentialRunCompositionOptionsResult(
                state=SequentialRunCompositionOptionsState.READY,
                reason=None,
                options=options,
            )
        )
        unavailable = sequential_run_composition_options_projection_from_result(
            SequentialRunCompositionOptionsResult(
                state=SequentialRunCompositionOptionsState.UNAVAILABLE,
                reason=SEQUENTIAL_RUN_COMPOSITION_OPTIONS_UNAVAILABLE_REASON,
                options=None,
            )
        )

        self.assertIsInstance(ready, SequentialRunCompositionOptionsProjection)
        self.assertEqual(ready.agent_provider_id, AGENT_PROVIDER_ID)
        self.assertIsNone(unavailable)

        object.__setattr__(options, "model_options", (object(),))
        with self.assertRaises(TypeError):
            sequential_run_composition_options_projection_from_result(
                SequentialRunCompositionOptionsResult(
                    state=SequentialRunCompositionOptionsState.READY,
                    reason=None,
                    options=options,
                )
            )

    def test_authority_precedes_query_validation_and_endpoint_work(self) -> None:
        endpoint = _Endpoint(_ready_projection())

        response = self._client(endpoint).get(
            f"{PATH}?agent_provider_id=%20PRIVATE_PADDED%20&PRIVATE_EXTRA=value"
        )

        self.assertEqual(response.status_code, 401, response.text)
        self.assert_no_store(response)
        self.assertNotIn("PRIVATE", response.text)
        self.assertEqual(endpoint.calls, [])

    def test_duplicate_authorization_headers_are_rejected_before_query_and_endpoint(self) -> None:
        endpoint = _Endpoint(_ready_projection())

        response = self._client(endpoint).get(
            f"{PATH}?agent_provider_id={AGENT_PROVIDER_ID}",
            headers=[
                ("Authorization", AUTHORIZATION),
                ("Authorization", "Bearer second"),
            ],
        )

        self.assertEqual(response.status_code, 401, response.text)
        self.assert_no_store(response)
        self.assertEqual(endpoint.calls, [])

    def test_exact_query_returns_safe_mounted_options_and_preserves_disabled_memory(self) -> None:
        projection = _ready_projection()
        endpoint = _Endpoint(projection)

        response = self._client(endpoint).get(
            f"{PATH}?agent_provider_id={AGENT_PROVIDER_ID}",
            headers={"Authorization": AUTHORIZATION},
        )

        self.assertEqual(response.status_code, 200, response.text)
        self.assert_no_store(response)
        self.assertEqual(
            endpoint.calls,
            [
                {
                    "authority_scope": "app_home:/test",
                    "agent_provider_id": AGENT_PROVIDER_ID,
                    "memory_scope_candidates": (),
                }
            ],
        )
        payload = response.json()
        self.assertEqual(
            payload["schema_id"],
            "agent.run.sequential.composition_options.v2",
        )
        self.assertEqual(payload["schema_version"], 2)
        self.assertEqual(payload["agent_provider_id"], AGENT_PROVIDER_ID)
        self.assertTrue(payload["memory_disabled_available"])
        self.assertEqual(payload["memory_bound_options"], [])
        self.assertEqual(
            payload["model_options"],
            [
                {
                    "model_provider_id": "model.local",
                    "model_id": "model-a",
                    "model_provider_class": "local_runtime",
                    "model_data_egress_class": "local_process",
                }
            ],
        )
        self.assertEqual(
            payload["computer_options"][0]["computer_selection_id"],
            COMPUTER_SELECTION_ID.value,
        )
        self.assertEqual(
            payload["computer_options"][0]["resource_reference"],
            projection.computer_options[0].resource_reference,
        )

    def test_exact_memory_candidate_is_validated_and_projected_without_authority(self) -> None:
        projection = _ready_projection(memory_bound=True)
        endpoint = _Endpoint(projection)
        query = (
            f"agent_provider_id={AGENT_PROVIDER_ID}"
            f"&memory_recall_provider_id={MEMORY_RECALL_PROVIDER_ID}"
            f"&memory_observe_provider_id={MEMORY_OBSERVE_PROVIDER_ID}"
            f"&memory_scope_id={MEMORY_SCOPE_ID}"
        )

        response = self._client(endpoint).get(
            f"{PATH}?{query}",
            headers={"Authorization": AUTHORIZATION},
        )

        self.assertEqual(response.status_code, 200, response.text)
        self.assert_no_store(response)
        self.assertEqual(
            endpoint.calls,
            [
                {
                    "authority_scope": "app_home:/test",
                    "agent_provider_id": AGENT_PROVIDER_ID,
                    "memory_scope_candidates": (
                        (
                            MEMORY_RECALL_PROVIDER_ID,
                            MEMORY_OBSERVE_PROVIDER_ID,
                            MEMORY_SCOPE_ID,
                        ),
                    ),
                }
            ],
        )
        self.assertEqual(
            response.json()["memory_bound_options"],
            [
                {
                    "memory_recall_provider_id": MEMORY_RECALL_PROVIDER_ID,
                    "memory_observe_provider_id": MEMORY_OBSERVE_PROVIDER_ID,
                    "memory_plugin_id": MEMORY_PLUGIN_ID,
                    "memory_scope_id": MEMORY_SCOPE_ID,
                }
            ],
        )

    def test_ineligible_memory_probe_keeps_disabled_mode_available(self) -> None:
        endpoint = _Endpoint(_ready_projection())
        query = (
            f"agent_provider_id={AGENT_PROVIDER_ID}"
            "&memory_recall_provider_id=memory.missing.recall"
            "&memory_observe_provider_id=memory.missing.observe"
            f"&memory_scope_id={MEMORY_SCOPE_ID}"
        )

        response = self._client(endpoint).get(
            f"{PATH}?{query}",
            headers={"Authorization": AUTHORIZATION},
        )

        self.assertEqual(response.status_code, 200, response.text)
        self.assert_no_store(response)
        self.assertTrue(response.json()["memory_disabled_available"])
        self.assertEqual(response.json()["memory_bound_options"], [])

    def test_exact_model_probe_can_follow_memory_without_rebinding_either(self) -> None:
        endpoint = _Endpoint(_ready_projection(memory_bound=True))
        response = self._client(endpoint).get(
            f"{PATH}?agent_provider_id={AGENT_PROVIDER_ID}"
            f"&memory_recall_provider_id={MEMORY_RECALL_PROVIDER_ID}"
            f"&memory_observe_provider_id={MEMORY_OBSERVE_PROVIDER_ID}"
            f"&memory_scope_id={MEMORY_SCOPE_ID}"
            "&exact_model_provider_id=model.local&exact_model_id=model-a",
            headers={"Authorization": AUTHORIZATION},
        )
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(endpoint.calls[0]["exact_model_provider_id"], "model.local")
        self.assertEqual(endpoint.calls[0]["exact_model_id"], "model-a")
        self.assertEqual(
            endpoint.calls[0]["memory_scope_candidates"],
            ((MEMORY_RECALL_PROVIDER_ID, MEMORY_OBSERVE_PROVIDER_ID, MEMORY_SCOPE_ID),),
        )

    def test_query_rejects_partial_duplicate_unknown_overlong_and_reordered_inputs(self) -> None:
        endpoint = _Endpoint(_ready_projection())
        client = self._client(endpoint)
        base = f"{PATH}?agent_provider_id={AGENT_PROVIDER_ID}"
        requests = (
            PATH,
            f"{base}&agent_provider_id=second",
            f"{base}&extra=value",
            f"{PATH}?other={AGENT_PROVIDER_ID}",
            f"{PATH}?agent_provider_id=%20{AGENT_PROVIDER_ID}%20",
            f"{PATH}?agent_provider_id={'a' * 256}",
            f"{PATH}?agent_provider_id=agent%00provider",
            f"{base}&exact_model_provider_id=model.local",
            f"{base}&exact_model_id=model-a",
            f"{base}&exact_model_provider_id=model.local&exact_model_id=model-a"
            "&exact_model_id=model-b",
            f"{base}&exact_model_provider_id=model.local&exact_model_provider_id=model.other"
            "&exact_model_id=model-a",
            f"{base}&exact_model_id=model-a&exact_model_provider_id=model.local",
            f"{base}&exact_model_provider_id=model.local&exact_model_id=%20model-a",
            f"{base}&exact_model_provider_id=model.local&exact_model_id=",
            f"{base}&exact_model_provider_id=model.local&exact_model_id=model%00a",
            f"{base}&exact_model_provider_id=model.local&exact_model_id={'a' * 256}",
            f"{base}&exact_model_provider_id={'a' * 256}&exact_model_id=model-a",
            f"{base}&memory_recall_provider_id={MEMORY_RECALL_PROVIDER_ID}",
            (
                f"{base}&memory_recall_provider_id={MEMORY_RECALL_PROVIDER_ID}"
                f"&memory_observe_provider_id={MEMORY_OBSERVE_PROVIDER_ID}"
            ),
            (
                f"{base}&memory_observe_provider_id={MEMORY_OBSERVE_PROVIDER_ID}"
                f"&memory_recall_provider_id={MEMORY_RECALL_PROVIDER_ID}"
                f"&memory_scope_id={MEMORY_SCOPE_ID}"
            ),
            (
                f"{base}&memory_recall_provider_id={MEMORY_RECALL_PROVIDER_ID}"
                f"&memory_recall_provider_id=second"
                f"&memory_observe_provider_id={MEMORY_OBSERVE_PROVIDER_ID}"
                f"&memory_scope_id={MEMORY_SCOPE_ID}"
            ),
            (
                f"{base}&memory_recall_provider_id={'a' * 256}"
                f"&memory_observe_provider_id={MEMORY_OBSERVE_PROVIDER_ID}"
                f"&memory_scope_id={MEMORY_SCOPE_ID}"
            ),
            (
                f"{base}&memory_recall_provider_id={MEMORY_RECALL_PROVIDER_ID}"
                f"&memory_observe_provider_id={MEMORY_OBSERVE_PROVIDER_ID}"
                f"&memory_scope_id={'a.' + ('b' * 254)}"
            ),
        )

        for request_path in requests:
            with self.subTest(request_path=request_path):
                response = client.get(
                    request_path,
                    headers={"Authorization": AUTHORIZATION},
                )
                self.assertEqual(response.status_code, 422, response.text)
                self.assert_no_store(response)
        self.assertEqual(endpoint.calls, [])

    def test_missing_failing_or_malformed_endpoint_is_sanitized(self) -> None:
        substituted = replace(
            _ready_projection(),
            agent_provider_id="agent.substituted",
        )
        invented_memory_candidate = replace(
            _ready_projection(),
            memory_bound_options=(
                SequentialRunMemoryBoundOptionProjection(
                    memory_recall_provider_id="memory.recall",
                    memory_observe_provider_id="memory.observe",
                    memory_plugin_id="plugin.memory",
                    memory_scope_id="scope.one",
                ),
            ),
        )
        clients = (
            self._client(None),
            self._client(_Endpoint(_ready_projection(), failure=RuntimeError("PRIVATE_FAILURE"))),
            self._client(_Endpoint(None)),
            self._client(_Endpoint(object())),
            self._client(_Endpoint(substituted)),
            self._client(_Endpoint(invented_memory_candidate)),
        )

        for client in clients:
            with self.subTest(client=client):
                response = client.get(
                    f"{PATH}?agent_provider_id={AGENT_PROVIDER_ID}",
                    headers={"Authorization": AUTHORIZATION},
                )
                self.assertEqual(response.status_code, 503, response.text)
                self.assert_no_store(response)
                self.assertNotIn("PRIVATE", response.text)

    def test_framework_redirect_method_and_uncaught_errors_are_no_store(self) -> None:
        endpoint = _Endpoint(_ready_projection())
        client = self._client(endpoint)

        redirect = client.get(
            f"{PATH}/?agent_provider_id={AGENT_PROVIDER_ID}",
            headers={"Authorization": AUTHORIZATION},
            follow_redirects=False,
        )
        wrong_method = client.post(
            f"{PATH}?agent_provider_id={AGENT_PROVIDER_ID}",
            headers={"Authorization": AUTHORIZATION},
        )

        self.assertEqual(redirect.status_code, 307, redirect.text)
        self.assertEqual(wrong_method.status_code, 405, wrong_method.text)
        self.assert_no_store(redirect)
        self.assert_no_store(wrong_method)
        self.assertEqual(endpoint.calls, [])

    def assert_no_store(self, response: Response) -> None:
        self.assertEqual(response.headers["cache-control"], "no-store")

    def _client(self, endpoint: object | None) -> TestClient:
        status = KernelStatus(
            checks=(StatusCheck(name="database", state=StatusState.PASS, detail="ok"),)
        )
        return TestClient(
            create_asgi_app(
                services=HttpServices(
                    status_service=StaticStatusService(status),
                    local_http_command_authority_verifier=_Verifier(),
                    sequential_agent_runs_http_endpoint=endpoint,
                )
            )
        )


class _Verifier:
    def verify(
        self,
        *,
        authorization_header: str | None,
    ) -> LocalHttpCommandAuthorityDecision:
        allowed = authorization_header == AUTHORIZATION
        return LocalHttpCommandAuthorityDecision(
            allowed=allowed,
            reason="allowed" if allowed else "denied",
            authority_scope="app_home:/test" if allowed else None,
        )


class _Endpoint:
    def __init__(self, projection: Any, *, failure: Exception | None = None) -> None:
        self.projection = projection
        self.failure = failure
        self.calls: list[dict[str, object]] = []

    async def composition_options(
        self,
        *,
        authority_scope: str,
        agent_provider_id: str,
        memory_scope_candidates: tuple[tuple[str, str, str], ...],
        exact_model_provider_id: str | None = None,
        exact_model_id: str | None = None,
    ) -> Any:
        self.calls.append(
            {
                "authority_scope": authority_scope,
                "agent_provider_id": agent_provider_id,
                "memory_scope_candidates": memory_scope_candidates,
            }
        )
        if exact_model_provider_id is not None or exact_model_id is not None:
            self.calls[-1].update(
                exact_model_provider_id=exact_model_provider_id,
                exact_model_id=exact_model_id,
            )
        if self.failure is not None:
            raise self.failure
        return self.projection


def _ready_projection(*, memory_bound: bool = False) -> SequentialRunCompositionOptionsProjection:
    descriptor = _descriptor()
    return SequentialRunCompositionOptionsProjection(
        execution_profile="agent.run.sequential.trusted_host.v1",
        host_generation_id="00000000-0000-4000-8000-000000000090",
        agent_provider_id=AGENT_PROVIDER_ID,
        model_options=(
            SequentialRunModelOptionProjection(
                model_provider_id="model.local",
                model_id="model-a",
                model_provider_class="local_runtime",
                model_data_egress_class="local_process",
            ),
        ),
        memory_disabled_available=True,
        memory_bound_options=(
            (
                SequentialRunMemoryBoundOptionProjection(
                    memory_recall_provider_id=MEMORY_RECALL_PROVIDER_ID,
                    memory_observe_provider_id=MEMORY_OBSERVE_PROVIDER_ID,
                    memory_plugin_id=MEMORY_PLUGIN_ID,
                    memory_scope_id=MEMORY_SCOPE_ID,
                ),
            )
            if memory_bound
            else ()
        ),
        computer_options=(
            SequentialRunComputerOptionProjection(
                computer_selection_id=COMPUTER_SELECTION_ID.value,
                resource_reference=descriptor.resource_reference,
                descriptor=descriptor,
            ),
        ),
    )


if __name__ == "__main__":
    unittest.main()
