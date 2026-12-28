from __future__ import annotations

import unittest
from dataclasses import replace

from branespace.app.services.agents.runs.core.bindings import (
    AgentRunBindingError,
)
from branespace.app.services.extensions.runtime import (
    ActivatedPluginManifestDigest,
    PluginRuntimeLoadResult,
    PluginRuntimeLoadState,
)
from tests.support.agents.runs.bindings import (
    AGENT_PLUGIN_ID,
    AGENT_PROVIDER_ID,
    MODEL_PROVIDER_ID,
    prepare_from_snapshot,
    runtime_snapshot,
)


class AgentRunBindingGoldenTests(unittest.TestCase):
    def test_unrelated_runtime_failure_does_not_block_exact_binding(self) -> None:
        snapshot = replace(
            runtime_snapshot(),
            plugin_results=(
                PluginRuntimeLoadResult(
                    plugin_id="ai.example.unrelated",
                    state=PluginRuntimeLoadState.FAILED_ENTRYPOINT,
                    detail="private unrelated detail",
                ),
            ),
        )

        prepared = prepare_from_snapshot(snapshot)

        self.assertEqual(prepared.agent_provider_id, AGENT_PROVIDER_ID)
        self.assertEqual(prepared.model_provider_id, MODEL_PROVIDER_ID)


class AgentRunBindingRejectionTests(unittest.TestCase):
    def test_missing_ambiguous_and_stale_selected_artifacts_fail_closed(self) -> None:
        base = runtime_snapshot()
        agent, model = base.provider_handlers
        (requirement,) = base.agent_run_model_requirements
        (authority,) = base.model_inference_authorities
        manifest, model_manifest = base.activated_manifest_digests
        stale = "ai.example.stale"
        stale_agent = replace(agent, provider_plugin_id=stale)
        stale_model = replace(model, provider_plugin_id=stale)
        stale_requirement = replace(requirement, provider_plugin_id=stale)
        stale_authority = replace(authority, provider_plugin_id=stale)
        malformed_manifest = object.__new__(ActivatedPluginManifestDigest)
        object.__setattr__(malformed_manifest, "plugin_id", AGENT_PLUGIN_ID)
        object.__setattr__(malformed_manifest, "manifest_digest", "not-a-digest")
        object.__setattr__(malformed_manifest, "runtime_artifact_revision", None)

        agent_count = "agent provider must have exactly one"
        model_count = "model provider must have exactly one"
        cases = (
            ("missing agent", {"provider_handlers": (model,)}, agent_count),
            ("duplicate agent", {"provider_handlers": (agent, agent, model)}, agent_count),
            (
                "stale agent",
                {"provider_handlers": (stale_agent, model)},
                "agent provider handler does not match",
            ),
            ("missing requirement", {"agent_run_model_requirements": ()}, "runtime requirement"),
            (
                "duplicate requirement",
                {"agent_run_model_requirements": (requirement, requirement)},
                "runtime requirement",
            ),
            (
                "stale requirement",
                {"agent_run_model_requirements": (stale_requirement,)},
                "runtime requirement is stale",
            ),
            ("missing model", {"provider_handlers": (agent,)}, model_count),
            ("duplicate model", {"provider_handlers": (agent, model, model)}, model_count),
            (
                "stale model",
                {"provider_handlers": (agent, stale_model)},
                "model provider handler does not match",
            ),
            ("missing authority", {"model_inference_authorities": ()}, "model inference authority"),
            (
                "duplicate authority",
                {"model_inference_authorities": (authority, authority)},
                "model inference authority",
            ),
            (
                "stale authority",
                {"model_inference_authorities": (stale_authority,)},
                "authority does not match",
            ),
            (
                "missing manifest",
                {"activated_manifest_digests": (model_manifest,)},
                "activated manifest digest",
            ),
            (
                "duplicate manifest",
                {"activated_manifest_digests": (manifest, manifest, model_manifest)},
                "activated manifest digest",
            ),
            (
                "malformed manifest",
                {"activated_manifest_digests": (malformed_manifest, model_manifest)},
                "canonical sha256 digest",
            ),
        )
        for case, overrides, reason in cases:
            with self.subTest(case=case):
                snapshot = replace(base, **overrides)
                with self.assertRaisesRegex(AgentRunBindingError, reason):
                    prepare_from_snapshot(snapshot)


if __name__ == "__main__":
    unittest.main()
