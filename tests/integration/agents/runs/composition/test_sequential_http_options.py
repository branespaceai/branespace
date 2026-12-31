from __future__ import annotations

import unittest
from dataclasses import replace
from typing import Any

from fastapi.testclient import TestClient
from httpx import Response

from branespace.app.server.features.agents.agent_runs.sequential_composition import (
    sequential_run_composition_options_projection_from_result,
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
from branespace.app.services.models.provider_options import ModelAdvice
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
from tests.support.computer.resources.descriptors import _descriptor
from tests.support.http.fakes import StaticStatusService

PATH = "/api/v1/agent-runs/sequential/composition-options"
AGENT_PROVIDER_ID = "ai.branespace.core.agentic_engine.sequential"
AUTHORIZATION = "Bearer test-authority"
MEMORY_RECALL_PROVIDER_ID = "ai.branespace.memory.local_vector.recall"
MEMORY_OBSERVE_PROVIDER_ID = "ai.branespace.memory.local_vector.observe"
MEMORY_PLUGIN_ID = "ai.branespace.memory.local_vector"
MEMORY_SCOPE_ID = "agent.memory.scope.personal.v1"
COMPUTER_SELECTION_ID = ComputerSelectionId("sha256:" + ("a" * 64))
AGENT_URL = f"{PATH}?agent_provider_id={AGENT_PROVIDER_ID}"
MEMORY_URL = (
    f"{AGENT_URL}&memory_recall_provider_id={MEMORY_RECALL_PROVIDER_ID}"
    f"&memory_observe_provider_id={MEMORY_OBSERVE_PROVIDER_ID}"
    f"&memory_scope_id={MEMORY_SCOPE_ID}"
)


def _authorized_get(client, url):
    return client.get(url, headers={"Authorization": AUTHORIZATION})


class SequentialHttpCompositionOptionsTests(unittest.TestCase):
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
                    model_advice=ModelAdvice(2**53 - 1, "accelerated"),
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
        self.assertEqual(
            ready.model_options[0].model_advice,
            {"parameter_count": 2**53 - 1, "memory_fit": "accelerated"},
        )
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

    def test_advice_is_projected_only_on_request_and_never_part_of_composition_identity(
        self,
    ) -> None:
        baseline = SequentialRunModelCompositionOption(
            model_provider_id="model.local",
            model_id="model-a",
            model_provider_class="local_runtime",
            model_data_egress_class="local_process",
        )
        hinted = replace(baseline, model_advice=ModelAdvice(None, "loaded", supports_thinking=True))
        self.assertEqual(hinted, baseline)
        self.assertEqual(hash(hinted), hash(baseline))
        self.assertEqual(hinted.payload, baseline.payload)
        self.assertNotIn("model_advice", hinted.payload)
        with self.assertRaises(ValueError):
            replace(hinted, model_data_egress_class="local_network")

        projection = _ready_projection()
        advice = {"parameter_count": None, "memory_fit": "loaded"}
        model = replace(projection.model_options[0], model_advice=advice)
        endpoint = _Endpoint(replace(projection, model_options=(model,)))
        client = self._client(endpoint)
        accept = {
            "Authorization": AUTHORIZATION,
            "Accept": "application/json; profile=model-advice",
        }
        legacy = _authorized_get(client, AGENT_URL)
        response = client.get(AGENT_URL, headers=accept)
        self.assertEqual(response.status_code, 200, response.text)
        self.assert_no_store(response)
        payload = response.json()
        self.assertEqual(payload["model_options"][0].pop("model_advice"), advice)
        self.assertEqual(payload, legacy.json())
        for value in (False, True):
            extended = replace(model, model_advice={**advice, "supports_thinking": value})
            endpoint.projection = replace(projection, model_options=(extended,))
            row = client.get(AGENT_URL, headers=accept).json()["model_options"][0]
            self.assertIs(row["model_advice"]["supports_thinking"], value)
        self.assertFalse(endpoint.calls[0]["include_model_advice"])
        self.assertTrue(endpoint.calls[1]["include_model_advice"])
        duplicate = [*accept.items(), ("Accept", "application/json")]
        self.assertEqual(client.get(AGENT_URL, headers=duplicate).json(), legacy.json())
        self.assertFalse(endpoint.calls[-1]["include_model_advice"])
        endpoint.projection = projection
        self.assertEqual(client.get(AGENT_URL, headers=accept).json(), legacy.json())
        for invalid in (
            replace(model, model_advice={**advice, "private": "PRIVATE"}),
            replace(model, model_advice={**advice, "parameter_count": True}),
            replace(model, model_advice={**advice, "supports_thinking": None}),
            replace(model, model_advice={**advice, "supports_thinking": 0}),
            replace(model, model_advice={**advice, "supports_thinking": "true"}),
            replace(model, model_provider_class="cloud_api"),
        ):
            endpoint.projection = replace(projection, model_options=(invalid,))
            rejected = client.get(AGENT_URL, headers=accept)
            self.assertEqual(rejected.status_code, 503)
            self.assertNotIn("PRIVATE", rejected.text)

    def test_exact_model_probe_can_follow_memory_without_rebinding_either(self) -> None:
        endpoint = _Endpoint(_ready_projection(memory_bound=True))
        response = _authorized_get(
            self._client(endpoint),
            f"{MEMORY_URL}&exact_model_provider_id=model.local&exact_model_id=model-a",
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
        base = AGENT_URL
        recall = f"memory_recall_provider_id={MEMORY_RECALL_PROVIDER_ID}"
        observe = f"memory_observe_provider_id={MEMORY_OBSERVE_PROVIDER_ID}"
        scope = f"memory_scope_id={MEMORY_SCOPE_ID}"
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
            f"{base}&{recall}",
            f"{base}&{recall}&{observe}",
            f"{base}&{observe}&{recall}&{scope}",
            f"{base}&{recall}&memory_recall_provider_id=second&{observe}&{scope}",
            f"{base}&memory_recall_provider_id={'a' * 256}&{observe}&{scope}",
            f"{base}&{recall}&{observe}&memory_scope_id={'a.' + ('b' * 254)}",
        )

        for request_path in requests:
            with self.subTest(request_path=request_path):
                response = _authorized_get(client, request_path)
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
                response = _authorized_get(client, AGENT_URL)
                self.assertEqual(response.status_code, 503, response.text)
                self.assert_no_store(response)
                self.assertNotIn("PRIVATE", response.text)

    def assert_no_store(self, response: Response) -> None:
        self.assertEqual(response.headers["cache-control"], "no-store")

    def _client(self, endpoint: object | None) -> TestClient:
        status = KernelStatus(
            checks=(StatusCheck(name="database", state=StatusState.PASS, detail="ok"),)
        )
        services = HttpServices(
            status_service=StaticStatusService(status),
            local_http_command_authority_verifier=_Verifier(),
            sequential_agent_runs_http_endpoint=endpoint,
        )
        client = TestClient(create_asgi_app(services=services))
        self.addCleanup(client.close)
        return client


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
        include_model_advice: bool = False,
    ) -> Any:
        self.calls.append(
            {
                "authority_scope": authority_scope,
                "agent_provider_id": agent_provider_id,
                "memory_scope_candidates": memory_scope_candidates,
                "include_model_advice": include_model_advice,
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
