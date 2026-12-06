from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from branespace.app.runtime.computer.platforms import resolve_local_computer_platform
from tools.release_foundation.errors import ReleaseValidationError
from tools.web_shell.acceptance.web_shell_acceptance_contract import WebShellAcceptanceError
from tools.web_shell.runtime_harness import runtime_setup

_PRESET = "preset_" + "1" * 32
_EMBEDDING_PRESET = "embed_preset_" + "2" * 32
_CONNECTION = "conn_" + "3" * 32
_MEMORY_REVISION = "ff0e9fa8-83c3-4ee2-8999-0c3b43119c35"
_SEQUENTIAL_PRESET = "preset_bc63c9a571695554b7ee94ac7015d8dc"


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
            runtime_setup.locked_ollama_selection(lock)
        with self.assertRaisesRegex(WebShellAcceptanceError, "result was invalid"):
            runtime_setup._parse_onboarding_apply(_onboarding_output() + b"extra: value\n")

    def test_fresh_profile_requires_exact_lifecycle_and_current_typed_receipts(self) -> None:
        valid = _onboarding_output()
        for before, after in (
            (b"restart_required: yes", b"restart_required: no"),
            (b'  - "runtime:ai.branespace.scheduler.local:loaded"\n', b""),
            (
                b"ai.branespace.core.conversations:activated",
                b"ai.branespace.core.conversations:loaded",
            ),
            (
                b"ai.branespace.relevance.local_vector:loaded",
                b"ai.branespace.relevance.unselected:loaded",
            ),
            (
                b'  - "source:ai.branespace.core.relevance"',
                b"  - source:ai.branespace.core.relevance",
            ),
            (b'embedding_preset_id: "embed_preset_', b'embedding_preset_id: "preset_'),
            (
                f"inference_preset:{_PRESET}".encode(),
                f"inference_preset:{_SEQUENTIAL_PRESET}".encode(),
            ),
            (f"memory_settings:{_MEMORY_REVISION}".encode(), b"memory_settings:none"),
            (
                f"sequential_preset:{_SEQUENTIAL_PRESET}".encode(),
                f"sequential_preset:{_PRESET}".encode(),
            ),
        ):
            with self.subTest(before=before):
                self.assertIn(before, valid)
                with self.assertRaisesRegex(WebShellAcceptanceError, "result was invalid"):
                    runtime_setup._parse_onboarding_apply(valid.replace(before, after))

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

        with (
            tempfile.TemporaryDirectory() as raw,
            patch.object(
                runtime_setup,
                "run_captured_process_result",
                return_value=SimpleNamespace(returncode=0, stdout=b"ok"),
            ) as process,
        ):
            arguments = ("agent-sessions", "submit", "--goal-text", private)
            runtime_setup._run_cli(
                Path("/installed/python"),
                arguments,
                private_root=Path(raw),
                environment={},
                private_arguments=True,
            )
        self.assertNotIn(private, str(process.call_args.args[0]))
        self.assertEqual(json.loads(process.call_args.kwargs["input_bytes"]), list(arguments))

    def test_runtime_setup_model_id_accepts_dotted_families_and_bare_tags_safely(self) -> None:
        from branespace.app.services.models.runtime_setup.values import (
            RuntimeSetupUnavailable,
            model_id,
        )

        self.assertEqual(model_id("llama3.2:3b"), "llama3.2:3b")
        self.assertEqual(model_id("gemma4:e2b"), "gemma4:e2b")
        self.assertEqual(model_id("embeddinggemma"), "embeddinggemma:latest")
        for invalid in ("", "llama3..2:3b", "llama3.2.:3b", "model:cloud", "../escape:latest"):
            with self.subTest(invalid=invalid), self.assertRaises(RuntimeSetupUnavailable):
                model_id(invalid)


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
    sources = (
        "core.context_assembly",
        "core.artifacts",
        "core.models",
        "core.agent_runtime",
        "core.memory",
        "core.computer_resources",
        "core.tools",
        "core.spatial_semantics",
        "core.domain_records",
        "core.relevance",
    )
    runtime_plugins = (
        "ai.branespace.context.compaction",
        "ai.branespace.core.conversations",
        "ai.branespace.core.agentic_engine",
        "ai.branespace.memory.local_vector",
        "ai.branespace.scheduler.local",
        resolve_local_computer_platform().plugin_id,
        "ai.branespace.relevance.local_vector",
        "ai.branespace.provider.ollama",
    )
    steps = (
        *(f"source:ai.branespace.{item}" for item in sources),
        *(f"plugin:{item}:enabled" for item in runtime_plugins),
        *(f"plugin:{item}:activated" for item in runtime_plugins),
        *(
            f"runtime:{item}:loaded"
            for item in sorted(runtime_plugins)
            if item != "ai.branespace.core.conversations"
        ),
        f"connection:{_CONNECTION}",
        f"inference_preset:{_PRESET}",
        f"embedding_preset:{_EMBEDDING_PRESET}",
        f"memory_settings:{_MEMORY_REVISION}",
        f"sequential_preset:{_SEQUENTIAL_PRESET}",
    )
    lines = (
        "state: configured",
        "restart_required: yes",
        f"inference_preset_id: {json.dumps(_PRESET)}",
        f"embedding_preset_id: {json.dumps(_EMBEDDING_PRESET)}",
        "completed_steps:",
        *(f"  - {json.dumps(step)}" for step in steps),
    )
    return ("\n".join(lines) + "\n").encode()


if __name__ == "__main__":
    unittest.main()
