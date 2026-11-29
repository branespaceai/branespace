from __future__ import annotations

import io
import json
import tempfile
from pathlib import Path
from unittest.mock import patch

from branespace.app.runtime.storage.selection import initialize_selected_core
from branespace.app.services.onboarding import (
    OnboardingApplyResult,
    OnboardingCommandOutcomeUnknown,
    OnboardingProviderPreparationResult,
)
from branespace.bootstrap.home.paths import ensure_home
from branespace.kernel.domain.governance.commands import LOCAL_CLI_COMMAND_ORIGIN
from tests.support.substrate.cli import LocalCliTestCase

SECRET = "test-only-onboarding-secret"


class OnboardingCliTests(LocalCliTestCase):
    def test_status_projects_the_shared_ollama_endpoint_suggestion(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            home = ensure_home(Path(tmpdir) / ".branespace")
            initialize_selected_core(home)
            code, stdout, stderr = self.run_cli(
                [
                    "onboarding",
                    "status",
                    "--home",
                    str(home),
                    "--plugin-source-root",
                    "plugins",
                ]
            )

        self.assertEqual(code, 0, stderr)
        self.assertEqual(stderr, "")
        self.assertIn(
            'suggested_base_url: "http://127.0.0.1:11434"',
            stdout,
        )

    def test_plan_compiles_independent_provider_roles_without_effects(self) -> None:
        code, stdout, stderr = self.run_cli(
            [
                "onboarding",
                "plan",
                "--inference-provider",
                "openai",
                "--inference-model",
                "gpt-5.5",
                "--embedding-provider",
                "ollama",
                "--embedding-model",
                "pplx-embed-context-v1-4B",
            ]
        )

        self.assertEqual(code, 0, stderr)
        self.assertEqual(stderr, "")
        self.assertIn('inference_model_id: "gpt-5.5"', stdout)
        self.assertIn('embedding_model_id: "pplx-embed-context-v1-4B"', stdout)
        self.assertIn("ai.branespace.provider.openai", stdout)
        self.assertIn("ai.branespace.provider.ollama", stdout)

    def test_plan_accepts_exact_catalog_provider_roles(self) -> None:
        for key in ("deepseek", "groq", "lmstudio", "mistral", "openrouter", "xai"):
            with self.subTest(provider=key):
                code, stdout, stderr = self.run_cli(
                    [
                        "onboarding",
                        "plan",
                        "--inference-provider",
                        key,
                        "--inference-model",
                        "exact-chat",
                        "--embedding-provider",
                        "mistral" if key == "lmstudio" else "lmstudio",
                        "--embedding-model",
                        "exact-embedding",
                    ]
                )
                self.assertEqual(code, 0, stderr)
                self.assertIn(f"ai.branespace.provider.{key}", stdout)
                self.assertIn('inference_model_id: "exact-chat"', stdout)
                self.assertIn('embedding_model_id: "exact-embedding"', stdout)
                if key not in {"mistral", "lmstudio"}:
                    code, _, _ = self.run_cli(
                        [
                            "onboarding",
                            "plan",
                            "--inference-provider",
                            "mistral",
                            "--inference-model",
                            "exact-chat",
                            "--embedding-provider",
                            key,
                            "--embedding-model",
                            "exact-embedding",
                        ]
                    )
                    self.assertNotEqual(code, 0)

    def test_apply_reads_secrets_only_from_stdin_and_calls_shared_service_once(self) -> None:
        stdin = io.TextIOWrapper(
            io.BytesIO(
                json.dumps(
                    {
                        "inference": {"api_key": SECRET},
                        "embedding": {},
                    }
                ).encode("utf-8")
            ),
            encoding="utf-8",
        )
        result = OnboardingApplyResult(
            schema_version=1,
            state="configured",
            completed_steps=("plugin:ai.branespace.provider.openai",),
            inference_preset_id="preset_" + "1" * 32,
            embedding_preset_id="embed_preset_" + "2" * 32,
            restart_required=False,
        )
        with (
            patch("sys.stdin", stdin),
            patch(
                "branespace.app.cli.main.apply_onboarding",
                return_value=result,
            ) as apply,
        ):
            code, stdout, stderr = self.run_cli(_apply_args())

        self.assertEqual(code, 0, stderr)
        self.assertEqual(stderr, "")
        self.assertEqual(apply.call_count, 1)
        self.assertEqual(apply.call_args.kwargs["command_origin"], LOCAL_CLI_COMMAND_ORIGIN)
        self.assertEqual(
            apply.call_args.kwargs["inference_secret_values"],
            {"api_key": SECRET},
        )
        self.assertNotIn(SECRET, stdout)
        self.assertNotIn(SECRET, stderr)

    def test_apply_rejects_duplicate_secret_keys_before_the_service(self) -> None:
        stdin = io.TextIOWrapper(
            io.BytesIO(b'{"inference":{"api_key":"first","api_key":"second"},"embedding":{}}'),
            encoding="utf-8",
        )
        with (
            patch("sys.stdin", stdin),
            patch("branespace.app.cli.main.apply_onboarding") as apply,
        ):
            code, stdout, stderr = self.run_cli(_apply_args())

        self.assertEqual(code, 1)
        self.assertEqual(stdout, "")
        self.assertIn("must be valid JSON", stderr)
        apply.assert_not_called()

    def test_prepare_provider_calls_the_same_transport_neutral_service(self) -> None:
        result = OnboardingProviderPreparationResult(
            schema_version=1,
            state="prepared",
            provider_key="ollama",
            completed_steps=("plugin:ai.branespace.provider.ollama:activated",),
            restart_required=True,
        )
        with patch(
            "branespace.app.cli.main.prepare_onboarding_provider",
            return_value=result,
        ) as prepare:
            code, stdout, stderr = self.run_cli(
                [
                    "onboarding",
                    "prepare-provider",
                    "--provider",
                    "ollama",
                    "--setting",
                    "base_url=http://127.0.0.1:11434",
                ]
            )

        self.assertEqual(code, 0, stderr)
        self.assertEqual(stderr, "")
        self.assertIn("state: prepared", stdout)
        self.assertIn("restart_required: yes", stdout)
        self.assertEqual(
            prepare.call_args.kwargs["settings"],
            {"base_url": "http://127.0.0.1:11434"},
        )
        self.assertEqual(
            prepare.call_args.kwargs["command_origin"],
            LOCAL_CLI_COMMAND_ORIGIN,
        )

    def test_unknown_outcome_is_reported_once_with_completed_steps(self) -> None:
        unknown = OnboardingCommandOutcomeUnknown(
            "state is unknown",
            completed_steps=("plugin:ai.branespace.core.models",),
        )
        with patch(
            "branespace.app.cli.main.apply_onboarding",
            side_effect=unknown,
        ) as apply:
            code, stdout, stderr = self.run_cli(_apply_args(include_stdin=False))

        self.assertEqual(code, 1)
        self.assertEqual(apply.call_count, 1)
        self.assertIn("completed_steps:", stdout)
        self.assertIn("plugin:ai.branespace.core.models", stdout)
        self.assertIn("inspect status before another command", stderr)

    def test_prepare_unknown_is_reported_once_with_completed_steps(self) -> None:
        unknown = OnboardingCommandOutcomeUnknown(
            "state is unknown", completed_steps=("plugin:ai.branespace.provider.openai:enabled",)
        )
        with patch(
            "branespace.app.cli.main.prepare_onboarding_provider",
            side_effect=unknown,
        ) as prepare:
            code, stdout, stderr = self.run_cli(
                ["onboarding", "prepare-provider", "--provider", "openai"]
            )
        self.assertEqual(code, 1)
        self.assertEqual(prepare.call_count, 1)
        self.assertIn("plugin:ai.branespace.provider.openai:enabled", stdout)
        self.assertIn("inspect status before another command", stderr)
        self.assertNotIn("preparation failed", stderr)


def _apply_args(*, include_stdin: bool = True) -> list[str]:
    args = [
        "onboarding",
        "apply",
        "--inference-provider",
        "openai",
        "--inference-model",
        "gpt-5.5",
        "--embedding-provider",
        "ollama",
        "--embedding-model",
        "pplx-embed-context-v1-4B",
    ]
    if include_stdin:
        args.append("--secrets-json-stdin")
    return args


if __name__ == "__main__":
    import unittest

    unittest.main()
