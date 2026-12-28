from __future__ import annotations

import unittest
from dataclasses import replace

from fastapi.testclient import TestClient

from branespace.kernel.domain.substrate.status import KernelStatus, StatusCheck, StatusState
from branespace.surfaces.http.application.asgi import create_asgi_app
from branespace.surfaces.http.application.services import HttpServices
from branespace.surfaces.http.features.onboarding.contracts import (
    OnboardingApplyProjection,
    OnboardingCommandOutcomeUnknown,
    OnboardingCommandRejected,
    OnboardingDefaultSelectionProjection,
    OnboardingPluginProjection,
    OnboardingProjection,
    OnboardingProviderPreparationProjection,
    OnboardingProviderProjection,
)
from tests.support.http.fakes import FakeAuthorityVerifier, StaticStatusService


class HttpOnboardingTests(unittest.TestCase):
    def test_powershell_review_is_authorized_bounded_and_never_replays_a_save(self):
        from unittest.mock import Mock

        from branespace.surfaces.http.features.onboarding.contracts import (
            OnboardingSelectionChanged,
        )

        identity = "sha256:" + "1" * 64
        token = "sha256:" + "2" * 64
        current = dict(
            state="not_selected",
            computer_selection_id=identity,
            selection_revision=0,
            review_token=token,
            shell_profile_id="shell.windows.powershell.desktop.v1",
            dialect_id="shell.powershell.desktop.v1",
            executable=r"C:\Windows\System32\WindowsPowerShell\v1.0\powershell.exe",
            executable_revision="sha256:" + "3" * 64,
        )
        reader, command = Mock(), Mock()
        reader.inspect_windows_shell.return_value = current
        reader.profile_shell_review.return_value = (True, current)
        command.save_windows_shell.return_value = {
            **current,
            "state": "selected",
            "selection_revision": 1,
        }
        client = TestClient(_app(reader, command=command))
        route = "/api/v1/onboarding/windows-powershell"
        headers = {"Authorization": "Bearer test"}
        request = dict(choice="powershell", review_token=token, expected_revision=0)
        profile = dict(preset_id="preset_" + "1" * 32, preset_revision="rev_" + "2" * 32)
        self.assertEqual(client.get(route).status_code, 401)
        self.assertEqual(client.post(route, json=request).status_code, 401)
        self.assertEqual(client.post(route + "/review-profile", json=profile).status_code, 401)
        reader.inspect_windows_shell.assert_not_called()
        response = client.get(route, headers=headers)
        self.assertEqual(response.json(), {"schema_version": 1, "selection": current})
        self.assertEqual(response.headers["cache-control"], "no-store")
        for invalid in (
            {**request, "executable": current["executable"]},
            {**request, "computer_selection_id": identity},
            {**request, "choice": "always"},
            {**request, "expected_revision": True},
            {**request, "review_token": ""},
            {**request, "profile": {**profile, "actor": "another"}},
        ):
            self.assertEqual(client.post(route, headers=headers, json=invalid).status_code, 422)
        self.assertEqual(
            client.post(route + "?scope=x", headers=headers, json=request).status_code, 422
        )
        duplicate = '{"choice":"powershell","choice":"disabled"}'
        self.assertEqual(
            client.post(
                route, headers={**headers, "Content-Type": "application/json"}, content=duplicate
            ).status_code,
            400,
        )
        command.save_windows_shell.assert_not_called()
        projection = client.post(route + "/review-profile", headers=headers, json=profile)
        self.assertEqual(
            projection.json(), {"schema_version": 1, "required": True, "selection": current}
        )
        reader.profile_shell_review.assert_called_once_with(**profile)
        response = client.post(route, headers=headers, json=request)
        self.assertEqual(response.status_code, 200, response.text)
        command.save_windows_shell.assert_called_once_with(**request)
        for error, status in (
            (OnboardingSelectionChanged(), 409),
            (RuntimeError("private diagnostic"), 503),
        ):
            command.save_windows_shell.reset_mock()
            command.save_windows_shell.side_effect = error
            response = client.post(
                route, headers=headers, json={**request, "choice": "disabled", "profile": profile}
            )
            self.assertEqual(response.status_code, status)
            self.assertEqual(response.headers["Cache-Control"], "no-store")
            self.assertNotIn("private diagnostic", response.text)
            command.save_windows_shell.assert_called_once_with(
                choice="disabled", review_token=token, expected_revision=0, profile=profile
            )

    def test_projection_restores_exact_durable_default_model_ids(self) -> None:
        response = TestClient(_app(_ConfiguredReader())).get(
            "/api/v1/onboarding",
            headers={"Authorization": "Bearer test"},
        )

        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(
            response.json()["default_inference"],
            {
                "preset_id": "preset_" + "1" * 32,
                "provider_key": "openai",
                "provider_id": "ai.branespace.provider.openai.default",
                "provider_plugin_id": "ai.branespace.provider.openai",
                "model_id": "gpt-5.5",
            },
        )
        self.assertEqual(
            response.json()["default_embedding"],
            {
                "preset_id": "embed_preset_" + "2" * 32,
                "provider_key": "ollama",
                "provider_id": "ai.branespace.provider.ollama.embedding",
                "provider_plugin_id": "ai.branespace.provider.ollama",
                "model_id": "pplx-embed-context-v1-4B",
            },
        )

    def test_prepare_provider_is_authorized_and_returns_explicit_restart_state(self) -> None:
        command = _Command()
        client = TestClient(_app(_Reader(), command=command))

        denied = client.post("/api/v1/onboarding/prepare-provider", content=b"not-json")
        self.assertEqual(denied.status_code, 401)
        self.assertEqual(command.prepare_calls, [])

        response = client.post(
            "/api/v1/onboarding/prepare-provider",
            headers={"Authorization": "Bearer test"},
            json={
                "provider_key": "openai",
                "settings": {},
                "secret_values": {"api_key": "test-only-secret"},
            },
        )

        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.headers["Cache-Control"], "no-store")
        self.assertEqual(response.json()["state"], "prepared")
        self.assertTrue(response.json()["restart_required"])
        self.assertEqual(len(command.prepare_calls), 1)
        self.assertEqual(
            command.prepare_calls[0]["secret_values"],
            {"api_key": "test-only-secret"},
        )
        self.assertNotIn("test-only-secret", response.text)
        self.assertNotIn("secret_values", response.text)

    def test_apply_reports_unknown_outcome_without_replaying(self) -> None:
        command = _Command(outcome_unknown=True)
        client = TestClient(_app(_Reader(), command=command))

        response = client.post(
            "/api/v1/onboarding/apply",
            headers={"Authorization": "Bearer test"},
            json=_apply_body(),
        )

        self.assertEqual(response.status_code, 503, response.text)
        self.assertEqual(response.headers["Cache-Control"], "no-store")
        self.assertIn("do not retry", response.text)
        self.assertEqual(len(command.calls), 1)


class _Reader:
    def inspect(self) -> OnboardingProjection:
        foundation = OnboardingPluginProjection(
            plugin_id="ai.branespace.core.models",
            label="Core model contracts",
            required=True,
            readiness_requirement="source",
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
            readiness_requirement="runtime",
            source_discovered=True,
            installed=False,
            enabled=False,
            activated=False,
            runtime_loaded=False,
            provider_key="openai",
            kind="cloud",
            support_state="supported",
            model_provider_id="ai.branespace.provider.openai.default",
            embedding_provider_id="ai.branespace.provider.openai.embedding",
            connection_type_id="ai.branespace.provider.openai.connection.account",
            required_secret_names=("api_key",),
            suggested_model_ids=("gpt-5.5",),
            suggested_embedding_model_ids=("text-embedding-3-small",),
            suggested_base_url=None,
            connection_configured=False,
            default_connection_available=False,
            connection_settings_schema={"type": "object", "properties": {}},
            connection_secret_requirements={
                "api_key": {"kind": "api_key", "required": True, "display_name": "API key"}
            },
        )
        return OnboardingProjection(
            schema_version=7,
            contribution_id="ai.branespace.shell.onboarding",
            state="needs_setup",
            has_default_preset=False,
            has_default_embedding_preset=False,
            default_inference=None,
            default_embedding=None,
            readiness_state="indeterminate",
            readiness_blockers=(),
            restart_required=False,
            agent_plugin_id="ai.branespace.core.agentic_engine",
            agent_provider_id="ai.branespace.core.agentic_engine.agent_run",
            ollama_cli_available=False,
            ollama_download_url="https://ollama.com/download",
            foundations=(foundation,),
            providers=(provider,),
        )


class _ConfiguredReader:
    def inspect(self) -> OnboardingProjection:
        return replace(
            _Reader().inspect(),
            state="configured",
            has_default_preset=True,
            has_default_embedding_preset=True,
            default_inference=OnboardingDefaultSelectionProjection(
                preset_id="preset_" + "1" * 32,
                provider_key="openai",
                provider_id="ai.branespace.provider.openai.default",
                provider_plugin_id="ai.branespace.provider.openai",
                model_id="gpt-5.5",
            ),
            default_embedding=OnboardingDefaultSelectionProjection(
                preset_id="embed_preset_" + "2" * 32,
                provider_key="ollama",
                provider_id="ai.branespace.provider.ollama.embedding",
                provider_plugin_id="ai.branespace.provider.ollama",
                model_id="pplx-embed-context-v1-4B",
            ),
        )


class _Command:
    def __init__(
        self,
        *,
        outcome_unknown: bool = False,
        rejected: bool = False,
    ) -> None:
        self.outcome_unknown = outcome_unknown
        self.rejected = rejected
        self.calls: list[dict[str, object]] = []
        self.prepare_calls: list[dict[str, object]] = []

    def prepare_provider(self, **kwargs: object) -> OnboardingProviderPreparationProjection:
        self.prepare_calls.append(dict(kwargs))
        return OnboardingProviderPreparationProjection(
            schema_version=1,
            state="prepared",
            provider_key=str(kwargs["provider_key"]),
            completed_steps=("plugin:ai.branespace.provider.ollama:activated",),
            restart_required=True,
        )

    def apply(self, **kwargs: object) -> OnboardingApplyProjection:
        self.calls.append(dict(kwargs))
        if self.outcome_unknown:
            raise OnboardingCommandOutcomeUnknown
        if self.rejected:
            raise OnboardingCommandRejected(
                failure_code="activation_runtime_artifact_drift",
                completed_steps=("plugin:ai.branespace.core.agentic_engine:enabled",),
            )
        return OnboardingApplyProjection(
            schema_version=1,
            state="configured",
            completed_steps=("plugin:ai.branespace.provider.openai",),
            inference_preset_id="preset_" + "1" * 32,
            embedding_preset_id="embed_preset_" + "2" * 32,
            restart_required=False,
        )


def _apply_body() -> dict[str, object]:
    return {
        "inference": {
            "provider_key": "openai",
            "model_id": "gpt-5.5",
            "settings": {"organization_id": "org_test"},
            "secret_values": {"api_key": "test-only-secret"},
        },
        "embedding": {
            "provider_key": "ollama",
            "model_id": "pplx-embed-context-v1-4B",
            "settings": {"base_url": "http://127.0.0.1:11434"},
            "secret_values": {},
        },
    }


def _app(reader: object, *, command: object | None = None) -> object:
    status = KernelStatus(
        checks=(StatusCheck(name="database", state=StatusState.PASS, detail="ok"),)
    )
    return create_asgi_app(
        services=HttpServices(
            status_service=StaticStatusService(status),
            local_http_command_authority_verifier=FakeAuthorityVerifier(),
            onboarding_reader=reader,
            onboarding_command=command,
        )
    )


if __name__ == "__main__":
    unittest.main()
