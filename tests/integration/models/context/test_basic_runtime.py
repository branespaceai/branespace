"""A real Basic conversation worker, registered providers and selected SQLite home."""

import asyncio
import json
import shutil
import tempfile
import unittest
from contextlib import ExitStack
from pathlib import Path
from unittest.mock import patch

from branespace.app.server.features.agents.agent_runs.composition import (
    AppAgentRunCommand,
    AppAgentRunModelAuthorityEndpoint,
)
from branespace.app.server.features.agents.agent_sessions import AgentSessionWorker
from branespace.app.services.agents.composition_presets import create_agent_run_composition_preset
from branespace.app.services.agents.sessions import AgentSessionService
from branespace.app.services.agents.sessions.projections.activity import AgentSessionActivityHub
from branespace.app.services.extensions.runtime import load_plugin_runtime_providers
from branespace.app.services.models.context import composition
from branespace.kernel.domain.agents.sessions.session_turns import new_worker_generation_id
from branespace.kernel.domain.model_context.contracts import (
    CONTEXT_COMPACT_CONTRACT,
    CONTEXT_COMPACT_DIGEST,
    CONTEXT_COMPACT_STEWARD,
)
from branespace.kernel.domain.model_context.persistence import (
    CONTEXT_GENERATION_PUBLISHED,
    CONTEXT_GENERATION_USED,
    CONTEXT_INPUT_RECORDED,
)
from branespace.surfaces.http.features.agents.agent_runs.model_profiles.contracts import (
    AgentRunModelAuthorityEndpointRejected,
)
from tests.integration.agents.runs.invocation.test_conversation_history_egress_authority import (
    _write_history_fixture_plugins,
)
from tests.support.agents.runs.session_service import AUTHORITY_SCOPE, CORE_PLUGIN_SOURCE_ROOT
from tests.support.plugins.lifecycle import (
    AGENT_PLUGIN_ID,
    AGENT_PROVIDER_ID,
    MODEL_ID,
    MODEL_PLUGIN_ID,
    MODEL_PROVIDER_ID,
    grant_model_authority,
    initialized_home,
    install_enable_activate_plugin,
    write_manifest,
)

COMPACTOR = "ai.example.compactor"


def write_fixture(root, log):
    _write_history_fixture_plugins(root, call_log=log)
    core = Path(__file__).resolve().parents[4] / "plugins" / "core.context_assembly"
    shutil.copytree(core, root / "core.context_assembly")
    agent_manifest = root / "history_agent/plugin.json"
    manifest = json.loads(agent_manifest.read_text())
    manifest["capabilities"]["requires"].append("context.compact")
    agent_manifest.write_text(json.dumps(manifest))
    agent = root / "history_agent/history_agent_runtime.py"
    source = agent.read_text()
    source = source.replace(
        "    delegated = context.invoke_bound_model_inference(",
        "    cursor, groups = 0, []\n"
        "    for message in history.messages:\n"
        "        end = cursor + len(message.content)\n"
        "        groups.append((cursor, end))\n"
        "        cursor = end\n"
        "    delegated = context.invoke_bound_model_inference(",
    )
    source = source.replace(
        "        narrowed,", "        narrowed, conversation_history_groups=tuple(groups),"
    )
    agent.write_text(source)
    model = root / "leaf_model/history_leaf_model_runtime.py"
    source = model.read_text().replace(
        "        handler=handle,", "        handler=handle, model_request_preparer=prepare,"
    )
    source = source.replace(
        "def handle(request, context):",
        "def handle(request, context):\n"
        "    if context.model_request_prepared:\n"
        "        context.consume_prepared_model_request(request.payload)\n",
    )
    source = source.replace(
        "'text': 'history model output'",
        f"'text': 'Facts.' if request.caller_plugin_id == {COMPACTOR!r} else 'history model output'",
    )
    source = source.replace(
        "'schema_version': 1, 'output':",
        "'schema_version': 1, 'stop_reason': 'complete', 'output':",
    )
    source += """
from branespace.plugin_api.model_context import ModelContextFacts, native_request_bytes, prepared_native_model_request

def prepare(request, context):
    return prepared_native_model_request(
        core_request=request.payload, native_request=request.payload,
        facts=ModelContextFacts('fixture', 1000), input_tokens=len(native_request_bytes(request.payload)),
        kind='measured', method='fixture-native-request',
    )
"""
    model.write_text(source)
    directory = root / "context_fixture"
    write_manifest(
        directory,
        plugin_id=COMPACTOR,
        entrypoint="context_fixture_runtime:register",
        provides=[
            {
                "name": "context.compact",
                "risk_class": "high",
                "contract_references": [
                    {
                        "steward_plugin_id": CONTEXT_COMPACT_STEWARD,
                        "contract_id": CONTEXT_COMPACT_CONTRACT,
                        "contract_digest": CONTEXT_COMPACT_DIGEST,
                    }
                ],
            }
        ],
        requires=["model.infer"],
    )
    manifest_path = directory / "plugin.json"
    manifest = json.loads(manifest_path.read_text())
    manifest["runtime_artifacts"] = ["context_fixture_runtime.py"]
    manifest_path.write_text(json.dumps(manifest))
    (directory / "context_fixture_runtime.py").write_text(f"""
from branespace.plugin_api.model_context import ContextBudgetPolicy

def handle(request, context):
    owner = context.compaction
    prepared = owner.configure_policy(ContextBudgetPolicy(
        'fixture-policy', 1000, 10, 0, 70, preparation_source_bytes=1_048_576, output_reserve_percent=50
    ))
    units = tuple(prepared['units'])
    if owner.measure(units) > prepared['input_limit_tokens']:
        owner.started()
        reduced = owner.summarize(units, instructions='Summarize the previous context.', max_output_tokens=10)
        units = (reduced,)
    return {{'units': list(units)}}

def register(registration):
    registration.provide_capability(
        provider_id={COMPACTOR + ".default"!r}, capability_name='context.compact',
        risk_class='high', handler=handle,
    )
    registration.declare_provider_contract(
        provider_id={COMPACTOR + ".default"!r}, steward_plugin_id={CONTEXT_COMPACT_STEWARD!r},
        contract_id={CONTEXT_COMPACT_CONTRACT!r}, contract_digest={CONTEXT_COMPACT_DIGEST!r},
    )
""")


class BasicContextRuntimeTests(unittest.TestCase):
    def test_model_and_context_boundaries_share_one_fresh_read_each(self):
        from branespace.data_layer.common.transactions.connections import StorageVisitCounter

        original, boundaries = composition.prepare_conversation_request, []

        def compose(**values):
            for name in ("read_model_context_current", "read_model_context_dispatch"):
                callback = values[name]

                def measured(request, callback=callback):
                    counter = StorageVisitCounter()
                    with counter.capture():
                        result = callback(request)
                    boundaries.append(counter.snapshot()["visits"])
                    return result

                values[name] = measured
            return original(**values)

        with patch.object(composition, "prepare_conversation_request", compose):
            self.test_three_turns_reuse_compaction_through_registered_providers()
        self.assertGreater(len(boundaries), 3)
        self.assertEqual(set(boundaries), {1})

    def test_three_turns_reuse_compaction_through_registered_providers(self):
        with tempfile.TemporaryDirectory() as temporary, ExitStack() as cleanup:
            root = Path(temporary)
            plugins, log = root / "plugins", root / "calls.log"
            write_fixture(plugins, log)
            home = initialized_home(root)
            for plugin_id in (MODEL_PLUGIN_ID, COMPACTOR, AGENT_PLUGIN_ID):
                install_enable_activate_plugin(home, plugin_id, plugins)
            grant_model_authority(home, plugins)
            runtime = load_plugin_runtime_providers(home=home, plugin_source_roots=(plugins,))
            cleanup.callback(runtime.close)
            storage = runtime._publication_metadata.storage_provider
            preset = create_agent_run_composition_preset(
                home=home,
                display_name="Context fixture",
                agent_provider_id=AGENT_PROVIDER_ID,
                agent_provider_plugin_id=AGENT_PLUGIN_ID,
                model_provider_id=MODEL_PROVIDER_ID,
                model_provider_plugin_id=MODEL_PLUGIN_ID,
                model_id=MODEL_ID,
                compaction_provider_id=COMPACTOR + ".default",
                compaction_provider_plugin_id=COMPACTOR,
                command_origin="local.http",
                actor_id="local.node.operator",
            ).preset
            authority = AppAgentRunModelAuthorityEndpoint(
                app_home=home,
                plugin_source_roots=(plugins,),
                runtime_snapshot=runtime,
                storage_provider=storage,
            )
            selection = dict(
                agent_provider_id=AGENT_PROVIDER_ID,
                expected_agent_provider_plugin_id=AGENT_PLUGIN_ID,
                model_provider_id=MODEL_PROVIDER_ID,
                expected_model_provider_plugin_id=MODEL_PLUGIN_ID,
                model_id=MODEL_ID,
                execution_profile="agent.run.single_move.conversation_history.model_only.v1",
                preset_id=preset.preset_id,
                expected_preset_revision=preset.revision,
            )
            reviewed = authority.inspect(**selection)
            self.assertEqual(
                [item.kind for item in reviewed.required_grants],
                ["leaf_model", "conversation_history", "context_compaction", "compaction_summary"],
            )
            with self.assertRaises(AgentRunModelAuthorityEndpointRejected):
                authority.grant(**selection)
            granted = authority.grant(
                **selection,
                expected_compaction_scope_digest=reviewed.required_grants[2].authority_scope_digest,
            )
            self.assertTrue(granted.conjunction_active)
            service = AgentSessionService(
                app_home=home,
                plugin_source_roots=(CORE_PLUGIN_SOURCE_ROOT,),
                storage_provider=storage,
            )
            cleanup.callback(service.close)
            conversation = service.create_session(
                command_origin="local.http",
                authority_scope=AUTHORITY_SCOPE,
                idempotency_key="context-create",
            ).session
            hub = AgentSessionActivityHub()
            worker = AgentSessionWorker(
                service=service,
                command=AppAgentRunCommand(
                    storage_provider=storage,
                    app_home=home,
                    plugin_source_roots=(plugins,),
                    runtime_loading_result=runtime,
                ),
                authority_scope=AUTHORITY_SCOPE,
                generation_id=new_worker_generation_id(),
                poll_seconds=0.01,
                activity_hub=hub,
            )
            failures = []
            real_prepare = composition.prepare_conversation_request

            def observe(**kwargs):
                try:
                    return real_prepare(**kwargs)
                except Exception as error:
                    failures.append(repr(error))
                    raise

            async def exercise():
                await worker.start()
                try:
                    for index in range(3):
                        result = await asyncio.to_thread(
                            service.submit_turn,
                            session_id=conversation.session_id,
                            preset_id=preset.preset_id,
                            preset_revision=preset.revision,
                            model_id=None,
                            text_blocks=("A" * 500,),
                            command_origin="local.http",
                            authority_scope=AUTHORITY_SCOPE,
                            idempotency_key=f"context-turn-{index}",
                        )
                        worker.wake()
                        for _ in range(500):
                            turn = await asyncio.to_thread(
                                service.get_turn,
                                session_id=conversation.session_id,
                                turn_id=result.turn.turn_id,
                            )
                            if turn.state in {
                                "completed",
                                "failed",
                                "outcome_unknown",
                                "cancelled",
                            }:
                                break
                            await asyncio.sleep(0.01)
                        self.assertEqual(turn.state, "completed", (turn.reason_code, failures))
                finally:
                    await worker.stop()

            with patch.object(composition, "prepare_conversation_request", side_effect=observe):
                asyncio.run(exercise())
            self.assertEqual(log.read_text().splitlines(), ["called"] * 5)
            with storage.session(readonly=True) as session, session.read_snapshot():
                published = session.events.list_events_by_type(
                    event_types=(CONTEXT_GENERATION_PUBLISHED,)
                )
                used = session.events.list_events_by_type(event_types=(CONTEXT_GENERATION_USED,))
                self.assertEqual(len(published), 3)
                self.assertEqual(len(used), 3)
                self.assertEqual([row.payload["summary_count"] for row in published], [0, 1, 1])
                inputs = session.events.list_events_by_type(
                    event_types=(CONTEXT_INPUT_RECORDED,),
                    operation_id=published[-1].payload["operation_id"],
                )
                self.assertIsNotNone(inputs[0].payload["parent_summary_id"])
            progress = [
                item
                for item in hub.snapshot(session_id=conversation.session_id, after_by_turn={})
                if item.kind == "context_compaction"
            ]
            self.assertIn("compacting", [item.payload["phase"] for item in progress])
