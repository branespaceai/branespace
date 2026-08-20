from __future__ import annotations

import unittest

from fastapi.testclient import TestClient

from branespace.kernel.domain.substrate.status import KernelStatus, StatusCheck, StatusState
from branespace.surfaces.http.application.asgi import create_asgi_app
from branespace.surfaces.http.application.services import HttpServices
from branespace.surfaces.http.features.onboarding.contracts import (
    OnboardingPluginProjection,
    OnboardingProjection,
    OnboardingProviderProjection,
)
from tests.support.http.fakes import FakeAuthorityVerifier, StaticStatusService


class HttpOnboardingTests(unittest.TestCase):
    def test_projection_is_protected_no_store_and_contains_no_secret_values(self) -> None:
        client = TestClient(_app(_Reader()))

        denied = client.get("/api/v1/onboarding")
        self.assertEqual(denied.status_code, 401)
        self.assertEqual(denied.headers["Cache-Control"], "no-store")

        response = client.get(
            "/api/v1/onboarding",
            headers={"Authorization": "Bearer test"},
        )

        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.headers["Cache-Control"], "no-store")
        self.assertEqual(response.json()["state"], "needs_setup")
        self.assertNotIn("secret_value", response.text)
        self.assertNotIn("manifest_path", response.text)


class _Reader:
    def inspect(self) -> OnboardingProjection:
        foundation = OnboardingPluginProjection(
            plugin_id="ai.branespace.core.models",
            label="Core model contracts",
            required=True,
            source_discovered=True,
            installed=True,
            enabled=True,
            activated=True,
            runtime_loaded=True,
        )
        provider = OnboardingProviderProjection(
            plugin_id="ai.branespace.provider.openai",
            label="OpenAI",
            required=True,
            source_discovered=True,
            installed=False,
            enabled=False,
            activated=False,
            runtime_loaded=False,
            provider_key="openai",
            kind="cloud",
            support_state="supported",
            model_provider_id="ai.branespace.provider.openai.default",
            connection_type_id="ai.branespace.provider.openai.connection.account",
            required_secret_names=("api_key",),
            suggested_model_ids=("gpt-5.5",),
            connection_configured=False,
            default_connection_available=False,
        )
        return OnboardingProjection(
            schema_version=1,
            contribution_id="ai.branespace.shell.onboarding",
            state="needs_setup",
            has_default_preset=False,
            restart_required=False,
            agent_plugin_id="ai.branespace.core.agentic_engine",
            agent_provider_id="ai.branespace.core.agentic_engine.agent_run",
            ollama_cli_available=False,
            ollama_download_url="https://ollama.com/download",
            foundations=(foundation,),
            providers=(provider,),
        )


def _app(reader: object) -> object:
    status = KernelStatus(
        checks=(StatusCheck(name="database", state=StatusState.PASS, detail="ok"),)
    )
    return create_asgi_app(
        services=HttpServices(
            status_service=StaticStatusService(status),
            local_http_command_authority_verifier=FakeAuthorityVerifier(),
            onboarding_reader=reader,
        )
    )


if __name__ == "__main__":
    unittest.main()
