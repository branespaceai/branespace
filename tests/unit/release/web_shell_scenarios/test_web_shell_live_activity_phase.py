from __future__ import annotations

import json
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from tools.web_shell.acceptance.live_model_session import BasicSessionCommands
from tools.web_shell.acceptance.web_shell_acceptance_contract import WebShellAcceptanceError
from tools.web_shell.runtime_harness.runtime_setup import PreparedOllamaAgenticProfile
from tools.web_shell_acceptance_phases.live_activity import (
    _locked_inference_coordinate,
    _MetadataReads,
    _require_scrubbed_agentic_url,
)

SESSION_ID = "11111111-1111-4111-8111-111111111111"


class _Driver:
    def __init__(self, *, resource_custody: bool = True) -> None:
        self.resource_custody = resource_custody

    def current_url(self) -> str:
        return f"http://127.0.0.1:8765/?session={SESSION_ID}"

    def execute_script(self, script: str) -> object:
        if "branespace_handoff" not in script:
            raise AssertionError("unexpected script")
        return self.resource_custody


class LiveActivityPhaseTests(unittest.TestCase):
    def test_uses_only_the_exact_lock_bound_inference_coordinate(self) -> None:
        digest = "sha256:" + "a" * 64
        context = SimpleNamespace(
            lock={
                "models": {
                    "inference": {
                        "model_id": "qualification-model:fixed",
                        "manifest_sha256": digest,
                    }
                }
            }
        )

        self.assertEqual(
            _locked_inference_coordinate(context),  # type: ignore[arg-type]
            ("qualification-model:fixed", "a" * 64),
        )
        context.lock["models"]["inference"]["manifest_sha256"] = "caller-asserted"
        with self.assertRaisesRegex(WebShellAcceptanceError, "locked inference model"):
            _locked_inference_coordinate(context)  # type: ignore[arg-type]

        peer = Mock()
        peer.metadata_request_counts.side_effect = [(20, 3), (50, 6), (55, 6), (124, 7)]
        reads = _MetadataReads(peer)
        for step in ("setup", "navigation", "navigation"):
            reads.checkpoint(step)
        self.assertEqual(reads.by_step, {"setup": (20, 3), "navigation": (35, 3)})
        with self.assertRaisesRegex(WebShellAcceptanceError, "operation budget"):
            reads.checkpoint("cancellation")

        workspace = SimpleNamespace(
            root=Path("/fixture"), home=Path("/fixture/home"), catalog_root=Path("/fixture/catalog")
        )
        profile = PreparedOllamaAgenticProfile(
            preset_id="preset_" + "1" * 32,
            embedding_preset_id="embed_preset_" + "2" * 32,
            display_name="Test model",
            model_id="qualification-model:fixed",
        )
        revision = "rev_" + "3" * 32
        facts = {
            "family": "agent.run.composition_preset.model_only.v1",
            "preset_id": profile.preset_id,
            "model_id": profile.model_id,
            "display_name": "Current profile",
            "revision": revision,
            **{
                name: getattr(profile, name)
                for name in (
                    "agent_provider_id",
                    "agent_provider_plugin_id",
                    "model_provider_id",
                    "model_provider_plugin_id",
                )
            },
        }

        def public_output():
            return "".join(f"{key}: {json.dumps(value)}\n" for key, value in facts.items()).encode()

        with patch("tools.web_shell.acceptance.live_model_session._run_cli") as cli:
            cli.return_value = public_output()
            commands = BasicSessionCommands.review(Path("/installed/python"), workspace, profile)
            self.assertEqual(
                (commands.display_name, commands.revision), ("Current profile", revision)
            )
            accepted = (
                "duplicate: no\nexecution: queued for the Core-owned session worker\n"
                f"session_id: {json.dumps(SESSION_ID)}\npreset_id: {json.dumps(profile.preset_id)}\n"
                f"preset_revision: {json.dumps(revision)}\nmodel_id: {json.dumps(profile.model_id)}\n"
            )
            cli.return_value = accepted.encode()
            commands.submit(SESSION_ID, "First synthetic turn")
            self.assertTrue(cli.call_args.kwargs["private_arguments"])
            args = cli.call_args.args[1]
            self.assertEqual(args[:3], ("agent-sessions", "submit", SESSION_ID))
            self.assertEqual(args[args.index("--preset-revision") + 1], revision)
            cli.return_value = accepted.replace("duplicate: no", "duplicate: yes").encode()
            with self.assertRaisesRegex(WebShellAcceptanceError, "admission was not confirmed"):
                commands.submit(SESSION_ID, "Fresh synthetic turn")
            facts["family"] = "agent.run.composition_preset.sequential.v1"
            cli.return_value = public_output()
            with self.assertRaisesRegex(WebShellAcceptanceError, "did not match"):
                BasicSessionCommands.review(Path("/installed/python"), workspace, profile)

    def test_requires_one_scrubbed_session_query_and_resource_history(self) -> None:
        browser = SimpleNamespace(driver=_Driver())
        _require_scrubbed_agentic_url(
            browser,  # type: ignore[arg-type]
            origin="http://127.0.0.1:8765",
            session_id=SESSION_ID,
        )

        browser.driver.resource_custody = False
        with self.assertRaisesRegex(WebShellAcceptanceError, "URL custody"):
            _require_scrubbed_agentic_url(
                browser,  # type: ignore[arg-type]
                origin="http://127.0.0.1:8765",
                session_id=SESSION_ID,
            )


if __name__ == "__main__":
    unittest.main()
