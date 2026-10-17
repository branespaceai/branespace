"""Actual Memory strategy, structured inference and embedding through host admission."""

import asyncio
import json
import os
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

from branespace.app.runtime.storage.selection import select_core_storage
from branespace.app.services.extensions.management.settings import replace_plugin_settings
from branespace.app.services.memory.operation_authority.authority_commands import (
    grant_memory_observe_authority,
)
from branespace.app.services.memory.operation_contracts.active_generation_pin_values import (
    _MemoryObservePrebindingSelection,
)
from branespace.app.services.memory.operation_contracts.observations import (
    _seal_memory_observe_envelope,
)
from branespace.app.services.memory.operation_coordination.active_generation.participant_materialization import (
    _materialize_memory_observe_participant,
)
from branespace.app.services.memory.operation_invocations.observe_execution import (
    _invoke_memory_observe_participant,
)
from branespace.data_layer.sqlite.extensions.plugins.migrations import plugin_database_path
from branespace.kernel.domain.governance.commands import LOCAL_CLI_COMMAND_ORIGIN
from branespace.kernel.domain.models.model_inference import (
    MODEL_INFER_STRUCTURED_CONTRACT_DIGEST,
    MODEL_INFER_STRUCTURED_CONTRACT_ID,
)
from branespace.kernel.ports.memory.corpus import MemoryCorpusOwner
from tests.integration.memory.observation import memory_observe_invocation_runtime as fixture_source
from tests.support.memory.providers.plugin import memory_settings_schema


class SelectedActualPluginTests(unittest.TestCase):
    def test_structured_retention_and_embedding_use_actual_plugin_and_selected_store(self):
        configured = os.environ.get("BRANESPACE_MEMORY_PLUGIN_SOURCE")
        if not configured:
            self.skipTest("Memory plugin source not configured")
        plugin = Path(configured) / "memory_runtime"
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        original_write = fixture_source._write_memory_provider
        original_source = fixture_source._memory_runtime_source

        def runtime_source(*args, **kwargs):
            source = original_source(*args, **kwargs)
            start = source.index("def handle_observe(request, context):")
            end = source.index("def register(context):", start)
            source = (
                source[:start]
                + (
                    "from selected_memory.selected_corpus import (\n"
                    "    observe_structured as handle_observe, resolve_active_generation)\n\n"
                )
                + source[end:]
            )
            return source + (
                "    context.declare_memory_active_generation_pin_resolver(\n"
                f"        provider_id={fixture_source.MEMORY_PROVIDER_ID!r}, resolver=resolve_active_generation)\n"
            )

        def write_provider(source_root, **kwargs):
            original_write(source_root, **kwargs)
            target = source_root / "memory_plan_provider_1"
            package = target / "selected_memory"
            package.mkdir()
            manifest_path = target / "plugin.json"
            manifest = json.loads(manifest_path.read_text())
            for name in ("__init__.py", "selected_corpus.py", "strategy.py", "retention.py"):
                shutil.copy2(plugin / name, package / name)
                manifest["runtime_artifacts"].append("selected_memory/" + name)
            manifest["settings_schema"] = memory_settings_schema()
            manifest_path.write_text(json.dumps(manifest))

        def model_source(*_args, **_kwargs):
            return f"""
def handle(request):
    return {{'schema_version': 1, 'outcome': 'complete',
        'value_canonical_json': '{{"decision":"retain","propositions":["Synthetic actual-plugin fact"]}}'}}
def register(context):
    context.provide_capability(provider_id={fixture_source.MODEL_INFER_PROVIDER_ID!r},
        capability_name='model.infer', risk_class='high', handler=handle)
    context.declare_provider_contract(provider_id={fixture_source.MODEL_INFER_PROVIDER_ID!r},
        steward_plugin_id='ai.branespace.core.models',
        contract_id={MODEL_INFER_STRUCTURED_CONTRACT_ID!r},
        contract_digest={MODEL_INFER_STRUCTURED_CONTRACT_DIGEST!r})
    context.declare_model_inference_authority(provider_id={fixture_source.MODEL_INFER_PROVIDER_ID!r},
        provider_class='deterministic_test', data_egress_class='none', connection_type_id=None)
"""

        with (
            patch.object(fixture_source, "_write_memory_provider", side_effect=write_provider),
            patch.object(fixture_source, "_memory_runtime_source", side_effect=runtime_source),
            patch.object(
                fixture_source, "_model_inference_runtime_source", side_effect=model_source
            ),
            patch.object(
                fixture_source,
                "_model_inference_contract_reference",
                return_value={
                    "steward_plugin_id": "ai.branespace.core.models",
                    "contract_id": MODEL_INFER_STRUCTURED_CONTRACT_ID,
                    "contract_digest": MODEL_INFER_STRUCTURED_CONTRACT_DIGEST,
                },
            ),
        ):
            fixture = fixture_source._build_fixture(root)
        self.addCleanup(lambda: asyncio.run(fixture.mounted_runtime.stop()))
        provider = select_core_storage(fixture.app_home).conversation_storage()
        replace_plugin_settings(
            storage_provider=provider,
            home=fixture.app_home,
            plugin_source_roots=(fixture.source_root,),
            plugin_id=fixture_source.PROVIDER_ONE_PLUGIN_ID,
            settings={
                "retention_target": {
                    "provider_id": fixture_source.MODEL_INFER_PROVIDER_ID,
                    "model_id": fixture_source.RETENTION_MODEL_ID,
                },
                "embedding_target": {
                    "provider_id": fixture_source.EMBEDDING_PROVIDER_ID,
                    "model_id": fixture_source.EMBEDDING_MODEL_ID,
                },
            },
            expected_revision=None,
            command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            runtime_snapshot=fixture.mounted_runtime.loading_result,
        )
        private = plugin_database_path(
            fixture.app_home, plugin_id=fixture_source.PROVIDER_ONE_PLUGIN_ID
        )
        private.unlink()
        prior = fixture.participant.selection
        selection = _MemoryObservePrebindingSelection(
            provider_id=prior.provider_id,
            participant_ordinal=prior.participant_ordinal,
            participant_required=prior.participant_required,
            memory_scope=prior.memory_scope,
            recipient=prior.recipient,
            downstream_flow=prior.downstream_flow,
            policy=prior.policy,
            limits=prior.limits,
            dependency_id=prior.dependency.dependency_id,
            retention_inference=prior.dependency.retention_inference,
        )
        participant = _materialize_memory_observe_participant(
            home=fixture.app_home,
            plugin_source_roots=(fixture.source_root,),
            mounted_runtime=fixture.mounted_runtime,
            caller_plugin_id=fixture_source.CALLER_PLUGIN_ID,
            selection=selection,
            operation_nonce=str(uuid4()),
        )
        grant_memory_observe_authority(
            storage_provider=provider,
            home=fixture.app_home,
            caller_plugin_id=fixture_source.CALLER_PLUGIN_ID,
            selection=participant.participant.selection,
            command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            plugin_source_roots=(fixture.source_root,),
        )
        envelope = _seal_memory_observe_envelope(
            text_inputs=("Synthetic observation",), causal_exclusion_id=str(uuid4())
        )
        result = _invoke_memory_observe_participant(
            app_home=fixture.app_home,
            plugin_source_roots=(fixture.source_root,),
            mounted_runtime=fixture.mounted_runtime,
            participant=participant,
            envelope=envelope,
            operation_id=participant.operation_nonce,
            command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            vault=None,
            revalidate_outer_flow=lambda: None,
        )
        self.assertEqual(result.invocation_state, "succeeded")
        self.assertEqual(result.response.payload["disposition"], "retained")
        with provider.session(readonly=True) as session, session.read_snapshot():
            receipt = session.memory_corpus.read_receipt(
                owner=MemoryCorpusOwner(
                    fixture_source.PROVIDER_ONE_PLUGIN_ID, selection.memory_scope.memory_scope_id
                ),
                observation_id=envelope.observation_id,
            )
            self.assertEqual(
                [item.proposition for item in receipt.items], ["Synthetic actual-plugin fact"]
            )
        self.assertFalse(private.exists())
