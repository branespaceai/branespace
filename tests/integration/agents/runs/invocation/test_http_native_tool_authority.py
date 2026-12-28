from __future__ import annotations

import unittest
from contextlib import closing

from fastapi.testclient import TestClient

from branespace.kernel.domain.agents.runs.agent_run_primitives import (
    AGENT_RUN_SEQUENTIAL_CONVERSATION_TOOLS_TRUSTED_HOST_EXECUTION_PROFILE,
)
from branespace.kernel.domain.governance.http_command_authority import (
    LocalHttpCommandAuthorityDecision,
)
from branespace.kernel.domain.substrate.status import KernelStatus, StatusCheck, StatusState
from branespace.surfaces.http.application.asgi import create_asgi_app
from branespace.surfaces.http.application.services import HttpServices
from branespace.surfaces.http.features.agents.agent_runs.model_profiles.contracts import (
    AgentRunModelAuthorityGrantProjection,
    AgentRunModelAuthorityProjection,
)
from tests.support.http.fakes import StaticStatusService

PATH = "/api/v1/agent-runs/model-authority"
AUTHORIZATION = {"Authorization": "Bearer local-secret"}
TOOLS_PROFILE = AGENT_RUN_SEQUENTIAL_CONVERSATION_TOOLS_TRUSTED_HOST_EXECUTION_PROFILE


class HttpNativeToolAuthorityTests(unittest.TestCase):
    def setUp(self) -> None:
        self.endpoint = _RecordingAuthorityEndpoint()
        self.client = self.enterContext(closing(_client(self.endpoint)))

    def _put_selection(self, selection):
        response = self.client.put(PATH, headers=AUTHORIZATION, json=selection)
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()["required_grants"]

    def test_v1_response_and_request_remain_exactly_legacy_shaped(self) -> None:
        grants = self._put_selection(_legacy_selection())
        self.assertEqual(self.endpoint.calls, [("grant", _legacy_selection())])
        self.assertEqual(
            set(grants[0]),
            {"kind", "state", "authority_scope_schema_id", "authority_scope_digest"},
        )

    def test_v2_inspect_and_grant_forward_exact_optional_tool_selections(self) -> None:
        selection = _tool_selection()
        inspected = self.client.get(PATH, headers=AUTHORIZATION, params=selection)
        grants = self._put_selection(selection)
        self.assertEqual(inspected.status_code, 200, inspected.text)
        self.assertEqual(self.endpoint.calls, [("inspect", selection), ("grant", selection)])
        self.assertEqual(
            [grant["kind"] for grant in grants],
            ["leaf_model", "conversation_history", "image_generation", "web_search"],
        )
        for grant in grants:
            self.assertEqual(
                set(grant),
                {
                    "kind",
                    "state",
                    "authority_scope_schema_id",
                    "authority_scope_digest",
                    "caller_plugin_id",
                    "capability_name",
                    "risk_class",
                    "provider_id",
                    "provider_plugin_id",
                    "model_id",
                    "provider_class",
                    "data_egress_class",
                    "connection_type_id",
                },
            )

    def test_v2_bound_memory_selection_is_exact_and_projects_child_callers(self) -> None:
        selection = {
            **_tool_selection(),
            "memory_mode": "bound",
            "memory_plugin_id": "ai.fixture.memory",
            "memory_recall_provider_id": "fixture.memory.recall",
            "memory_observe_provider_id": "fixture.memory.observe",
            "memory_scope_id": "fixture.memory.scope",
        }
        grants = self._put_selection(selection)
        self.assertEqual(self.endpoint.calls, [("grant", selection)])
        self.assertEqual(
            [(grant["kind"], grant["caller_plugin_id"]) for grant in grants],
            [
                ("leaf_model", "ai.fixture.agent"),
                ("conversation_history", "ai.fixture.agent"),
                ("memory_retention", "ai.fixture.memory"),
                ("memory_embedding", "ai.fixture.memory"),
                ("image_generation", "ai.fixture.agent"),
                ("web_search", "ai.fixture.agent"),
            ],
        )
        self.assertEqual(grants[3]["capability_name"], "model.embed")

    def test_v2_revoke_requires_and_forwards_one_exact_grant_kind(self) -> None:
        selection = _tool_selection()
        for fields, status in (
            ({}, 422),
            ({"grant_kind": "unknown"}, 422),
            ({"grant_kind": "image_generation"}, 200),
        ):
            with self.subTest(fields=fields):
                response = self.client.request(
                    "DELETE", PATH, headers=AUTHORIZATION, json={**selection, **fields}
                )
                self.assertEqual(response.status_code, status, response.text)
        self.assertEqual(
            self.endpoint.calls,
            [("revoke", {**selection, "grant_kind": "image_generation"})],
        )

    def test_v2_optional_tool_triples_accept_all_null_and_omit_them_from_endpoint(self) -> None:
        selection = {
            **_tool_selection(),
            "image_generation_provider_id": None,
            "image_generation_provider_plugin_id": None,
            "image_generation_model_id": None,
            "web_search_provider_id": None,
            "web_search_provider_plugin_id": None,
            "web_search_model_id": None,
        }
        grants = self._put_selection(selection)
        expected = {key: value for key, value in selection.items() if value is not None}
        self.assertEqual(self.endpoint.calls, [("grant", expected)])
        self.assertEqual(
            [grant["kind"] for grant in grants], ["leaf_model", "conversation_history"]
        )

    def test_profile_specific_fields_and_provider_triples_fail_closed(self) -> None:
        v2 = _tool_selection()
        missing_companion = v2.copy()
        del missing_companion["conversation_authority_agent_provider_id"]
        for reason, selection in (
            ("legacy extra field", {**_legacy_selection(), "image_generation_provider_id": None}),
            ("partial image", {**v2, "image_generation_model_id": None}),
            (
                "partial memory",
                {**v2, "memory_mode": "bound", "memory_plugin_id": "ai.fixture.memory"},
            ),
            ("disabled memory", {**v2, "memory_plugin_id": "ai.fixture.memory"}),
            ("missing companion", missing_companion),
            (
                "partial companion",
                {**v2, "expected_conversation_authority_agent_provider_plugin_id": None},
            ),
            ("grant kind", {**v2, "grant_kind": "web_search"}),
            ("null grant kind", {**v2, "grant_kind": None}),
        ):
            with self.subTest(reason=reason):
                response = self.client.put(PATH, headers=AUTHORIZATION, json=selection)
                self.assertEqual(response.status_code, 422)
        response = self.client.get(
            PATH, headers=AUTHORIZATION, params={**v2, "grant_kind": "web_search"}
        )
        self.assertEqual(response.status_code, 422)
        self.assertEqual(self.endpoint.calls, [])


def _legacy_selection() -> dict[str, str]:
    return {
        "agent_provider_id": "fixture.agent",
        "expected_agent_provider_plugin_id": "ai.fixture.agent",
        "model_provider_id": "fixture.model",
        "expected_model_provider_plugin_id": "ai.fixture.model",
        "model_id": "fixture:model",
        "execution_profile": "agent.run.single_move.conversation_history.model_only.v1",
    }


def _tool_selection() -> dict[str, str]:
    return {
        **_legacy_selection(),
        "execution_profile": TOOLS_PROFILE,
        "conversation_authority_agent_provider_id": "fixture.agent.conversation_history",
        "expected_conversation_authority_agent_provider_plugin_id": "ai.fixture.agent",
        "image_generation_provider_id": "fixture.image",
        "image_generation_provider_plugin_id": "ai.fixture.tools",
        "image_generation_model_id": "fixture:image-model",
        "web_search_provider_id": "fixture.web",
        "web_search_provider_plugin_id": "ai.fixture.tools",
        "web_search_model_id": "fixture:web-model",
    }


def _client(endpoint: _RecordingAuthorityEndpoint) -> TestClient:
    status = KernelStatus(
        checks=(StatusCheck(name="database", state=StatusState.PASS, detail="ok"),)
    )
    return TestClient(
        create_asgi_app(
            services=HttpServices(
                status_service=StaticStatusService(status),
                local_http_command_authority_verifier=_AllowingVerifier(),
                agent_run_model_authority_endpoint=endpoint,
            )
        )
    )


class _RecordingAuthorityEndpoint:
    def __init__(self) -> None:
        self.calls: list[tuple[str, dict[str, object]]] = []

    def inspect(self, **selection: object) -> AgentRunModelAuthorityProjection:
        return self._result("inspect", selection)

    def grant(self, **selection: object) -> AgentRunModelAuthorityProjection:
        return self._result("grant", selection)

    def revoke(self, **selection: object) -> AgentRunModelAuthorityProjection:
        return self._result("revoke", selection)

    def _result(
        self,
        operation: str,
        selection: dict[str, object],
    ) -> AgentRunModelAuthorityProjection:
        self.calls.append((operation, selection))
        tool_aware = selection["execution_profile"] == TOOLS_PROFILE
        grants = [
            _grant("leaf_model", "model.infer", "model.infer.authority_scope.v1"),
            _grant(
                "conversation_history",
                "model.infer",
                "agent.run.conversation_context_egress_authority_scope.v2",
            ),
        ]
        if tool_aware:
            if selection.get("memory_mode") == "bound":
                grants.append(
                    _grant("memory_retention", "model.infer", "model.infer.authority_scope.v1")
                )
                grants.append(
                    _grant("memory_embedding", "model.embed", "model.embed.authority_scope.v1")
                )
            if "image_generation_provider_id" in selection:
                grants.append(
                    _grant(
                        "image_generation", "image.generate", "image.generate.authority_scope.v1"
                    )
                )
            if "web_search_provider_id" in selection:
                grants.append(_grant("web_search", "web.search", "web.search.authority_scope.v1"))
        else:
            grants = [
                AgentRunModelAuthorityGrantProjection(
                    kind=grant.kind,
                    state=grant.state,
                    authority_scope_schema_id=grant.authority_scope_schema_id,
                    authority_scope_digest=grant.authority_scope_digest,
                )
                for grant in grants
            ]
        return AgentRunModelAuthorityProjection(
            operation=operation,
            state="active",
            reason="active",
            agent_provider_id=str(selection["agent_provider_id"]),
            agent_provider_plugin_id=str(selection["expected_agent_provider_plugin_id"]),
            model_provider_id=str(selection["model_provider_id"]),
            model_provider_plugin_id=str(selection["expected_model_provider_plugin_id"]),
            model_id=str(selection["model_id"]),
            provider_class="remote_api",
            data_egress_class="external",
            connection_type_id="fixture.connection",
            caller_plugin_id=str(selection["expected_agent_provider_plugin_id"]),
            capability_name="model.infer",
            risk_class="high",
            execution_profile=str(selection["execution_profile"]),
            binding_digest="sha256:" + "a" * 64,
            required_grants=tuple(grants),
            conjunction_active=True,
            already_granted=False,
            reactivated=False,
            grant_found=False,
            already_revoked=False,
        )


def _grant(
    kind: str,
    capability_name: str,
    scope_schema_id: str,
) -> AgentRunModelAuthorityGrantProjection:
    provider_id = "fixture.model" if capability_name == "model.infer" else f"fixture.{kind}"
    return AgentRunModelAuthorityGrantProjection(
        kind=kind,
        state="active",
        authority_scope_schema_id=scope_schema_id,
        authority_scope_digest="sha256:" + kind.encode().hex().ljust(64, "0")[:64],
        caller_plugin_id=(
            "ai.fixture.memory" if kind.startswith("memory_") else "ai.fixture.agent"
        ),
        capability_name=capability_name,
        risk_class="high",
        provider_id=provider_id,
        provider_plugin_id=(
            "ai.fixture.model" if capability_name == "model.infer" else "ai.fixture.tools"
        ),
        model_id="fixture:model",
        provider_class="remote_api",
        data_egress_class="external",
        connection_type_id="fixture.connection",
    )


class _AllowingVerifier:
    def verify(self, *, authorization_header: str | None) -> LocalHttpCommandAuthorityDecision:
        del authorization_header
        return LocalHttpCommandAuthorityDecision(
            allowed=True,
            reason="allowed",
            authority_scope="test",
        )

    def idempotency_key_collides_with_authority(self, *, idempotency_key: str) -> bool:
        del idempotency_key
        return False


if __name__ == "__main__":
    unittest.main()
