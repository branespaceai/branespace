from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from tools.release_foundation.errors import ReleaseValidationError
from tools.web_shell.acceptance.web_shell_acceptance_contract import WebShellAcceptanceError
from tools.web_shell_acceptance_phases import runtime_setup

_PRESET = "preset_" + "1" * 32
_EMBEDDING_PRESET = "preset_" + "2" * 32
_CONNECTION = "conn_" + "3" * 32


class InstalledWebShellRuntimeSetupTests(unittest.TestCase):
    def test_setup_runs_only_init_and_exact_lock_derived_onboarding_apply(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw).resolve()
            with patch.object(
                runtime_setup,
                "_run_cli",
                side_effect=(b"private init output", _onboarding_output()),
            ) as runner:
                profile = runtime_setup.prepare_ollama_agentic_profile(
                    python=Path("/installed/python"),
                    home=root / "home",
                    catalog_root=root / "catalog",
                    private_root=root,
                    environment={"HOME": str(root)},
                    lock=_lock(),
                )

        self.assertEqual(runner.call_count, 2)
        self.assertEqual(runner.call_args_list[0].args[1][:2], ("init", "--home"))
        arguments = runner.call_args_list[1].args[1]
        self.assertEqual(arguments[:2], ("onboarding", "apply"))
        self.assertEqual(arguments.count("--plugin-source-root"), 1)
        self.assertIn("qwen3.6:27b", arguments)
        self.assertIn("qwen3-embedding:4b", arguments)
        self.assertEqual(arguments.count("base_url=http://127.0.0.1:11434"), 2)
        self.assertEqual(profile.preset_id, _PRESET)
        self.assertEqual(profile.embedding_preset_id, _EMBEDDING_PRESET)
        self.assertEqual(profile.endpoint_kind, "lock_default")
        self.assertNotIn(_PRESET, repr(profile))
        self.assertNotIn("qwen3.6:27b", repr(profile))

    def test_scripted_endpoint_is_high_numeric_loopback_only(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw).resolve()
            with patch.object(
                runtime_setup,
                "_run_cli",
                side_effect=(b"private init output", _onboarding_output()),
            ) as runner:
                profile = runtime_setup.prepare_ollama_agentic_profile(
                    python=Path("/installed/python"),
                    home=root / "home",
                    catalog_root=root / "catalog",
                    private_root=root,
                    environment={},
                    lock=_lock(),
                    scripted_ollama_base_url="http://127.0.0.1:55000",
                )
        arguments = runner.call_args_list[1].args[1]
        self.assertEqual(arguments.count("base_url=http://127.0.0.1:55000"), 2)
        self.assertEqual(profile.endpoint_kind, "scripted_loopback")
        for value in (
            "http://localhost:55000",
            "http://127.0.0.1:11434",
            "http://127.0.0.1:55000/",
            "https://127.0.0.1:55000",
        ):
            with self.subTest(value=value), self.assertRaises(WebShellAcceptanceError):
                runtime_setup._scripted_ollama_url(value)

    def test_lock_or_onboarding_output_drift_fails_closed(self) -> None:
        lock = _lock()
        lock["models"]["inference"]["model_id"] = " "  # type: ignore[index]
        with self.assertRaisesRegex(WebShellAcceptanceError, "profile lock is invalid"):
            runtime_setup._locked_ollama_selection(lock)
        with self.assertRaisesRegex(WebShellAcceptanceError, "result was invalid"):
            runtime_setup._parse_onboarding_apply(_onboarding_output() + b"extra: value\n")

    def test_cli_failure_does_not_disclose_private_output_or_paths(self) -> None:
        private = "/private/workspace/credential-must-not-escape"

        with (
            tempfile.TemporaryDirectory() as raw,
            patch.object(
                runtime_setup,
                "run_captured_process_result",
                side_effect=ReleaseValidationError(private),
            ),
            self.assertRaises(WebShellAcceptanceError) as raised,
        ):
            runtime_setup._run_cli(
                Path("/installed/python"),
                ("init", "--home", private),
                private_root=Path(raw),
                environment={},
            )
        self.assertNotIn(private, str(raised.exception))


def _lock() -> dict[str, object]:
    digest = "sha256:" + "a" * 64
    return {
        "models": {
            "inference": {
                "capability_name": "model.infer",
                "manifest_sha256": digest,
                "model_id": "qwen3.6:27b",
                "provider_id": "ai.branespace.provider.ollama.local",
            },
            "embedding_source": {
                "capability_name": "model.embed",
                "dimensions": 2560,
                "manifest_sha256": digest,
                "model_id": "qwen3-embedding:4b",
                "provider_id": "ai.branespace.provider.ollama.embedding",
            },
        },
        "provider_sidecars": {
            "leaf_model_infer": {
                "capability_name": "model.infer",
                "provider_id": "ai.branespace.provider.ollama.local",
                "provider_plugin_id": "ai.branespace.provider.ollama",
            },
            "model_embed": {
                "capability_name": "model.embed",
                "provider_id": "ai.branespace.provider.ollama.embedding",
                "provider_plugin_id": "ai.branespace.provider.ollama",
            },
        },
        "ollama": {"base_url": "http://127.0.0.1:11434"},
    }


def _onboarding_output() -> bytes:
    runtime_plugins = (
        runtime_setup._AGENT_PLUGIN_ID,
        runtime_setup._SPATIAL_PLUGIN_ID,
        runtime_setup._OLLAMA_PLUGIN_ID,
    )
    steps = (
        *(f"source:{item}" for item in runtime_setup._SOURCE_FOUNDATIONS),
        *(f"plugin:{item}:enabled" for item in runtime_plugins),
        *(f"plugin:{item}:activated" for item in runtime_plugins),
        *(f"runtime:{item}:loaded" for item in sorted(runtime_plugins)),
        f"connection:{_CONNECTION}",
        f"inference_preset:{_PRESET}",
        f"embedding_preset:{_EMBEDDING_PRESET}",
    )
    lines = (
        "state: configured",
        "restart_required: no",
        f"inference_preset_id: {_PRESET}",
        f"embedding_preset_id: {_EMBEDDING_PRESET}",
        "completed_steps:",
        *(f"  - {step}" for step in steps),
    )
    return ("\n".join(lines) + "\n").encode()


if __name__ == "__main__":
    unittest.main()
