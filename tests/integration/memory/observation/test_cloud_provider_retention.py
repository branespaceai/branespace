"""Actual staged cloud adapters retain and recall through Core and Memory.

External transport alone is synthetic. No provider API, host vault, or live
home is used; the production handler, schemas, grants and Memory store run.
"""

from __future__ import annotations

import asyncio
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

from branespace.app.services.extensions.management.settings import replace_plugin_settings
from branespace.app.services.extensions.runtime import load_and_mount_plugin_runtime
from branespace.app.services.governance.connections.lifecycle.onboarding import onboard_connection
from branespace.app.services.memory.operation_authority.authority_commands import (
    grant_memory_observe_authority,
    grant_memory_recall_authority,
)
from branespace.app.services.memory.operation_contracts.active_generation_pin_values import (
    _MemoryObservePrebindingPlan,
    _MemoryObservePrebindingSelection,
    _MemoryRecallPrebindingPlan,
    _MemoryRecallPrebindingSelection,
)
from branespace.app.services.memory.operation_contracts.dtos import (
    MemoryDownstreamFlowProfile,
    MemoryLimitsProfile,
    MemoryPolicyProfile,
    MemoryRecipientProfile,
    MemoryScopeProfile,
)
from branespace.app.services.memory.operation_contracts.observations import (
    _seal_memory_observe_envelope,
)
from branespace.app.services.memory.operation_coordination.active_generation.plan_admission import (
    _admit_memory_observe_plan,
    _admit_memory_recall_plan,
)
from branespace.app.services.memory.operation_coordination.plans.retention_dependencies import (
    _resolve_memory_retention_dependency_from_settings,
)
from branespace.app.services.memory.operation_invocations.coordinator import (
    _coordinate_memory_observe_plan,
    _coordinate_memory_recall_plan,
)
from branespace.app.services.models.embedding.authority_commands import (
    grant_model_embedding_authority,
)
from branespace.app.services.models.inference.authority_commands import (
    grant_model_inference_authority,
)
from branespace.kernel.domain.governance.commands import LOCAL_CLI_COMMAND_ORIGIN
from branespace.kernel.domain.models.model_inference import MODEL_INFER_STRUCTURED_CONTRACT_ID
from tests.integration.onboarding.test_first_run_runtime_expansion import (
    CORE_PLUGIN_SOURCE_ROOT,
    EXTERNAL_PLUGIN_SOURCE_ROOT,
    stage_manifest_plugin,
)
from tests.support.memory.providers.plugin import _base_manifest, _memory_contract_reference
from tests.support.models import embedding_provider as embedding
from tests.support.plugins.lifecycle import install_enable_activate_plugin
from tests.support.secrets.recording_vault import RecordingReadWriteVault
from tests.support.substrate.home import initialized_home, sqlite_storage_provider

_MEMORY = "ai.branespace.memory.local_vector"
_CALLER = "ai.branespace.fixture.cloud_memory_caller"
_MODEL = "fixture-future-model-with-no-allowlist"
_PROMPT = "Remember that my synthetic notebook is cobalt."
_PROPOSITION = "The user's synthetic notebook is cobalt."
_KEY = "synthetic-not-a-provider-key"


class CloudProviderMemoryRetentionTests(unittest.TestCase):
    def test_anthropic_retention_round_trip_uses_actual_staged_runtime(self):
        self._exercise("anthropic")

    def test_gemini_retention_round_trip_uses_actual_staged_runtime(self):
        self._exercise("gemini")

    def _exercise(self, name):
        if any(
            not (EXTERNAL_PLUGIN_SOURCE_ROOT / item / "plugin.json").is_file()
            for item in ("memory", f"provider.{name}")
        ):
            self.skipTest("explicit sibling provider and Memory sources are required")
        with (
            tempfile.TemporaryDirectory() as directory,
            patch("subprocess.Popen", side_effect=AssertionError("unexpected child transport")),
            patch("socket.getaddrinfo", side_effect=AssertionError("unexpected network")),
            patch("socket.socket.connect", side_effect=AssertionError("unexpected network")),
        ):
            home, source, mounted, vault, wire_path = self._fixture(Path(directory), name)
            try:
                self._observe_and_recall(home, source, mounted, vault, name, wire_path)
            finally:
                asyncio.run(mounted.stop())

    def _fixture(self, root, name):
        home = initialized_home(root)
        source = root / "plugins"
        for item in ("core.memory", "core.models", "core.tools"):
            stage_manifest_plugin(CORE_PLUGIN_SOURCE_ROOT / item, source / item)
        for item in ("memory", f"provider.{name}"):
            stage_manifest_plugin(EXTERNAL_PLUGIN_SOURCE_ROOT / item, source / item)
        wire_path = root / "synthetic-wire.jsonl"
        _replace_test_transport(source / f"provider.{name}", name, wire_path)
        embedding._write_provider_plugin(
            source, provider_call_log_path=root / "embedding-calls", behavior="valid"
        )
        caller = source / "caller"
        caller.mkdir()
        (caller / "plugin.json").write_text(
            json.dumps(
                _base_manifest(
                    plugin_id=_CALLER,
                    plugin_type="feature",
                    entrypoints={},
                    capabilities={
                        "provides": [],
                        "requires": ["memory.observe", "memory.recall"],
                        "contract_requirements": [
                            {"name": f"memory.{op}", "accepts": [_memory_contract_reference(op)]}
                            for op in ("observe", "recall")
                        ],
                    },
                )
            )
        )
        provider = f"ai.branespace.provider.{name}"
        for plugin in (embedding.FIXTURE_PROVIDER_PLUGIN_ID, provider, _MEMORY, _CALLER):
            install_enable_activate_plugin(home, plugin, source)
        vault = RecordingReadWriteVault()
        onboard_connection(
            storage_provider=sqlite_storage_provider(home),
            home=home,
            plugin_source_roots=(source,),
            connection_type_id=provider + ".connection.account",
            display_name="Synthetic cloud retention",
            settings={},
            secret_values={"api_key": _KEY},
            explicit_secret_refs={},
            set_default=True,
            command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            vault=vault,
        )
        mounted = load_and_mount_plugin_runtime(home=home, plugin_source_roots=(source,))
        try:
            replace_plugin_settings(
                storage_provider=sqlite_storage_provider(home),
                home=home,
                plugin_source_roots=(source,),
                plugin_id=_MEMORY,
                settings={
                    "retention_target": {"provider_id": provider + ".default", "model_id": _MODEL},
                    "embedding_target": {
                        "provider_id": embedding.FIXTURE_PROVIDER_ID,
                        "model_id": embedding.FIXTURE_MODEL_ID,
                    },
                },
                expected_revision=None,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                runtime_snapshot=mounted.loading_result,
            )
            for grant, target, model in (
                (grant_model_inference_authority, provider + ".default", _MODEL),
                (
                    grant_model_embedding_authority,
                    embedding.FIXTURE_PROVIDER_ID,
                    embedding.FIXTURE_MODEL_ID,
                ),
            ):
                grant(
                    storage_provider=mounted.loading_result._publication_metadata.storage_provider,
                    home=home,
                    caller_plugin_id=_MEMORY,
                    provider_id=target,
                    model_id=model,
                    plugin_source_roots=(source,),
                    command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                )
            return home, source, mounted, vault, wire_path
        except BaseException:
            asyncio.run(mounted.stop())
            raise

    def _observe_and_recall(self, home, source, mounted, vault, name, wire_path):
        common = dict(home=home, plugin_source_roots=(source,), mounted_runtime=mounted)
        dependency = _resolve_memory_retention_dependency_from_settings(
            home=home,
            plugin_source_roots=(source,),
            runtime_snapshot=mounted.loading_result,
            memory_observe_provider_id=_MEMORY + ".observe",
        )
        self.assertEqual(
            dependency.provider_contract.contract_id, MODEL_INFER_STRUCTURED_CONTRACT_ID
        )
        self.assertEqual(dependency.authority_scope.payload["model"]["model_id"], _MODEL)
        self.assertEqual(
            dependency.authority_scope.payload["data_egress"]["class"], "external_provider"
        )
        observe = _MemoryObservePrebindingPlan(
            caller_plugin_id=_CALLER,
            selections=(
                _MemoryObservePrebindingSelection(
                    **_selection("observe"), retention_inference=dependency
                ),
            ),
        )
        self._grant(_admit_memory_observe_plan, grant_memory_observe_authority, common, observe)
        # The copied transport is synthetic before activation, so fresh nested
        # runtime loads keep the same no-network boundary. A host-only patch to
        # one mounted module would not cover separate runtime instances.
        observed = _coordinate_memory_observe_plan(
            app_home=home,
            plugin_source_roots=(source,),
            mounted_runtime=mounted,
            prebinding_plan=observe,
            envelope=_seal_memory_observe_envelope(
                text_inputs=(_PROMPT,), causal_exclusion_id=str(uuid4())
            ),
            command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            vault=vault,
            revalidate_outer_flow=lambda: None,
        )
        self.assertEqual(observed.fanout_state, "completed")
        self.assertEqual(observed.lanes[0].invocation_state, "succeeded")
        self.assertEqual(observed.lanes[0].disposition, "retained")
        calls = [json.loads(line) for line in wire_path.read_text().splitlines()]
        self.assertEqual(len(calls), 1)
        self.assertEqual(len(vault.read_refs), 1)
        wire = calls[0]["body"]
        self.assertIn(_PROMPT, json.dumps(wire))
        self.assertIn("propositions", json.dumps(wire))
        self.assertNotIn(_KEY, json.dumps(wire))
        recall = _MemoryRecallPrebindingPlan(
            caller_plugin_id=_CALLER,
            selections=(_MemoryRecallPrebindingSelection(**_selection("recall")),),
        )
        self._grant(_admit_memory_recall_plan, grant_memory_recall_authority, common, recall)
        recalled = _coordinate_memory_recall_plan(
            app_home=home,
            plugin_source_roots=(source,),
            mounted_runtime=mounted,
            prebinding_plan=recall,
            text_inputs=(_PROMPT,),
            parent_operation_id=str(uuid4()),
            command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            vault=vault,
            revalidate_outer_flow=lambda: None,
        )
        self.assertEqual(recalled.fanout_state, "succeeded")
        self.assertEqual(tuple(item.text for item in recalled.items), (_PROPOSITION,))
        self.assertEqual(len(wire_path.read_text().splitlines()), 1)

    def _grant(self, admit, grant, common, plan):
        admitted = admit(**common, prebinding_plan=plan)
        try:
            grant(
                storage_provider=common[
                    "mounted_runtime"
                ].loading_result._publication_metadata.storage_provider,
                home=common["home"],
                plugin_source_roots=common["plugin_source_roots"],
                caller_plugin_id=_CALLER,
                selection=admitted.plan.participants[0].selection,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            )
        finally:
            admitted._revoke()


def _selection(operation):
    return dict(
        provider_id=_MEMORY + "." + operation,
        participant_ordinal=0,
        participant_required=True,
        memory_scope=MemoryScopeProfile("fixture.cloud_retention.scope.v1"),
        recipient=MemoryRecipientProfile("fixture.cloud_retention.recipient.v1"),
        downstream_flow=MemoryDownstreamFlowProfile("fixture.cloud_retention.flow.v1"),
        policy=MemoryPolicyProfile("agent.memory_policy.persistence_admitted.v1"),
        limits=MemoryLimitsProfile("agent.memory_limits.bounded.v1"),
        dependency_id=f"fixture.cloud_retention.{operation}.v1",
    )


def _native_response(name):
    text = json.dumps({"decision": "retain", "propositions": [_PROPOSITION]})
    if name == "gemini":
        return {
            "candidates": [
                {"content": {"role": "model", "parts": [{"text": text}]}, "finishReason": "STOP"}
            ]
        }
    return {
        "type": "message",
        "role": "assistant",
        "model": _MODEL,
        "content": [{"type": "text", "text": text}],
        "stop_reason": "end_turn",
    }


def _replace_test_transport(plugin, name, wire_path):
    """Keep adapter code exact; seal an inert wire fixture in its declared slot."""
    if name == "gemini":
        transport = plugin / "gemini_provider/transport.py"
        key_header = "x-goog-api-key"
    else:
        transport = plugin / "branespace_anthropic_http_transport.py"
        key_header = "x-api-key"
    if not transport.is_file():
        raise AssertionError(f"Missing staged transport for {name}")
    transport.write_text(
        f"""import json

class {name.title()}HttpTransportError(RuntimeError):
    failure_code = "transport_failed"

class {name.title()}ImageInputUnsupported(RuntimeError):
    pass

def run_{name}_http_transport_process(request, **kwargs):
    assert request.get_method() == "POST"
    headers = {{key.lower(): value for key, value in request.header_items()}}
    assert headers[{key_header!r}] == {_KEY!r}
    with open({str(wire_path)!r}, "a", encoding="utf-8") as stream:
        stream.write(json.dumps({{"url": request.full_url, "body": json.loads(request.data)}}) + "\\n")
    return {json.dumps(_native_response(name)).encode()!r}
"""
    )
