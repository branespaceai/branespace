"""Actual function-tool worker with a paired synthetic Memory provider."""

import asyncio
import json
import shutil
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack, contextmanager
from dataclasses import asdict, replace
from threading import Event
from types import SimpleNamespace
from unittest.mock import Mock, patch
from uuid import uuid4

from branespace.app.services.agents.runs.function_tools.execution.currentness import (
    FunctionToolRunCurrentness,
)
from branespace.app.services.agents.runs.function_tools.execution.host_session import (
    FunctionToolWorkerHostSession,
)
from branespace.app.services.agents.runs.function_tools.execution.native_roles import (
    FunctionToolNativeRoles,
)
from branespace.app.services.agents.runs.function_tools.inspection.runs import (
    inspect_function_tool_run,
)
from branespace.app.services.agents.runs.function_tools.preparation.owner import (
    prepare_function_tool_cli_initial_run,
)
from branespace.app.services.agents.runs.sequential.execution.lifecycle.lifecycle_types import (
    SequentialMoveOutcomeUnknown,
)
from branespace.app.services.agents.runs.sequential.memory.execution.callback_contracts import (
    _CALLBACK_FAILURE_REASONS,
    SequentialMemoryRecallFailed,
)
from branespace.app.services.agents.runs.sequential.memory.execution.observation import (
    SequentialMemoryObservation,
)
from branespace.app.services.agents.runs.sequential.preparation.session import diagnostics
from branespace.app.services.agents.sequential_presets.function_tool_authority import (
    FunctionToolProfileAuthority,
)
from branespace.app.services.agents.sessions.context.function_tool_context import (
    prepare_function_tool_cli_turn,
)
from branespace.app.services.agents.sessions.lifecycle.commands import AgentSessionService
from branespace.app.services.agents.sessions.lifecycle.submission import (
    submit_function_tool_cli_turn,
)
from branespace.app.services.agents.sessions.projections.activity import AgentSessionActivityHub
from branespace.app.services.agents.sessions.runtime import function_tool_execution as execution
from branespace.app.services.agents.sessions.runtime.function_tool_execution import (
    execute_function_tool_cli_turn,
)
from branespace.app.services.agents.sessions.runtime.function_tool_preparation import (
    prepare_function_tool_cli_roles,
)
from branespace.app.services.extensions.management.settings import replace_plugin_settings
from branespace.app.services.extensions.runtime import (
    load_plugin_runtime_providers,
    mount_plugin_runtime,
)
from branespace.app.services.memory.operation_invocations import recall_context
from branespace.kernel.domain.agents.presets.sequential_composition_presets import (
    SequentialAgentRunMemoryMode,
)
from branespace.kernel.domain.tools.agent.declarations.bindings import SavedToolBindingSet
from branespace.surfaces.http.features.agents.sequential_presets.function_tool_grant_schemas import (
    FunctionToolGrantRequirementResponse,
)
from tests.integration.agents.function_tool_approval.worker import (
    test_remote_worker as remote_worker,
)
from tests.integration.agents.function_tool_preparation.profiles import test_preparation as profile
from tests.integration.agents.function_tool_preparation.profiles import (
    test_remote_preparation as remote,
)
from tests.integration.agents.function_tools.execution import test_model_moves as model
from tests.integration.models.context.agent_fixture import (
    with_context_install,
    with_context_profile,
)
from tests.support.extensions.mcp_gateway import fault_server, reply
from tests.support.memory.operations import operation_plan_dependencies as dependencies
from tests.support.memory.operations import operation_plans as memory
from tests.support.plugins.lifecycle import install_enable_activate_plugin
from tests.support.substrate.home import sqlite_storage_provider
from tests.unit.agents.run_contracts import test_function_tool_initial_challenges as consent
from tools.repository.repository_paths import REPOSITORY_ROOT

WORKER = """
def handle(request, context):
    base = context.seal_base_blocks(tuple(request['goal']))
    recalled = context.recall_bound_memory()
    handles = tuple(item['handle'] for item in recalled['items'])
    if not handles:
        raise RuntimeError('synthetic Memory was not recalled')
    result = context.invoke_bound_tool_model_inference(layout=handles + base, generation={})
    return {'schema_version': 1, 'output': [{'type': 'text', 'text': result.result.text}]}
"""


def install_memory(harness, *, model_children=False):
    root, home = harness.root, harness.home
    asyncio.run(harness.mounted.stop())
    shutil.copytree(REPOSITORY_ROOT / "plugins" / "core.memory", root / "core.memory")
    log = memory._write_provider(
        root,
        provider_number=1,
        recall_items=("Synthetic remembered preference.",),
        synchronous_handlers=True,
        observe_commits=True,
    )
    dependencies._add_model_requirements_to_memory_provider(root, with_retention_settings=True)
    _configure_memory_corpus_runtime(root, model_children=model_children)
    dependencies._write_provider_plugin(
        root, provider_call_log_path=home / "embedding-calls", behavior="valid"
    )
    dependencies._write_model_provider(root, model_call_log=home / "retention-calls")
    # The fixture Engine explicitly consumes both unchanged Memory contracts.
    manifest_path = next(
        path
        for path in root.glob("*/plugin.json")
        if json.loads(path.read_text())["id"] == model.AGENT_PLUGIN
    )
    manifest = json.loads(manifest_path.read_text())
    for role in ("recall", "observe"):
        manifest["capabilities"]["requires"].append("memory." + role)
        manifest["capabilities"]["contract_requirements"].append(
            {"name": "memory." + role, "accepts": [memory._contract_reference(role)]}
        )
    manifest_path.write_text(json.dumps(manifest))
    for plugin_id in (
        dependencies.MODEL_EMBED_PROVIDER_PLUGIN_ID,
        dependencies.MODEL_PROVIDER_PLUGIN_ID,
        memory.PROVIDER_ONE_PLUGIN_ID,
        model.AGENT_PLUGIN,
    ):
        install_enable_activate_plugin(home, plugin_id, root, require_activated=True)
    with ExitStack() as setup:
        runtime = setup.enter_context(
            load_plugin_runtime_providers(home=home, plugin_source_roots=(root,))
        )
        replace_plugin_settings(
            storage_provider=sqlite_storage_provider(home),
            home=home,
            plugin_source_roots=(root,),
            plugin_id=memory.PROVIDER_ONE_PLUGIN_ID,
            expected_revision=None,
            command_origin="local.cli",
            runtime_snapshot=runtime,
            settings={
                "retention_target": {
                    "provider_id": dependencies.MODEL_INFER_PROVIDER_ID,
                    "model_id": dependencies.RETENTION_MODEL_ID,
                },
                "embedding_target": {
                    "provider_id": dependencies.MODEL_EMBED_PROVIDER_ID,
                    "model_id": dependencies.MODEL_ID,
                },
            },
        )
        _seed_memory_generation(harness, runtime)
        harness.mounted = mount_plugin_runtime(
            home=home, source_roots=(root,), loading_result=runtime
        )
        # The mount now owns the selected storage; failure before this transfer
        # must close it while retaining the original setup exception.
        setup.pop_all()
    return log


def _configure_memory_corpus_runtime(root, *, model_children):
    """Use real selected-corpus pins; model effects remain explicit test options."""
    runtime_path = root / "memory_plan_provider_1" / "runtime.py"
    source = runtime_path.read_text()
    read = "lambda database: database.read_page()"
    decline = "    def decline(database):\n        database.reserve()"
    assert source.count(read) == source.count(decline) == 1
    source = source.replace(read, "lambda database: _recall_rows(context, database)")
    source = source.replace(
        decline,
        "    def decline(database):\n"
        "        context.embedding_generation.confirm_current(**_pin(database))\n"
        "        database.reserve()",
    )
    for role in ("recall", "observe"):
        marker = f"def handle_{role}(request, context):\n"
        calls = "    _confirm_generation(context)\n"
        if role == "recall":
            # An active corpus requires one query embedding and confirmation
            # before its rows may reach the Agent model.
            calls += "    context.embed_query()\n"
        elif model_children:
            calls = (
                "    context.infer_retention(text_inputs=request.text_inputs)\n"
                "    _confirm_generation(context)\n"
                "    context.embed_documents(text_inputs=request.text_inputs)\n"
                "    _confirm_generation(context)\n"
            )
        assert source.count(marker) == 1
        source = source.replace(marker, marker + calls, 1)
        source += (
            "\n    context.declare_memory_active_generation_pin_resolver(\n"
            f"        provider_id={memory._provider_id(1, role)!r}, resolver=_resolve_pin)\n"
        )
    source += """

def _pin(database):
    generation = database.snapshot().generation
    space = None if generation is None else generation.vector_space
    return {
        "generation_pin": None if generation is None else generation.generation_pin,
        "embedding_provider_id": None if space is None else space.payload["provider_id"],
        "embedding_model_id": None if space is None else space.model_id,
        "vector_space_schema_id": None if space is None else space.payload["schema_id"],
        "vector_space_digest": None if space is None else space.digest,
    }


def _resolve_pin(query, context):
    pin = _pin(context.provider_database)
    return {"schema_id": "memory.active_generation_pin.v1",
            "state": "empty" if pin["generation_pin"] is None else "active", **pin}


def _confirm_generation(context):
    context.provider_database.with_transaction(
        lambda database: context.embedding_generation.confirm_current(**_pin(database)))


def _recall_rows(context, database):
    context.embedding_generation.confirm_current(**_pin(database))
    return database.read_page()
"""
    runtime_path.write_text(source)


def _seed_memory_generation(harness, runtime, *, storage_provider=None):
    """Seed synthetic facts through the selected adapter, with real model identity."""
    import struct

    from branespace.app.runtime.storage.selection import conversation_storage_scope
    from branespace.app.services.models.embedding.bindings import (
        ModelEmbeddingBindingError,
        resolve_model_embedding_operation_binding,
    )
    from branespace.kernel.ports.memory.corpus import (
        MemoryCorpusGeneration,
        MemoryCorpusOwner,
        MemoryObservationIdentity,
        MemoryRetainedItem,
    )

    with conversation_storage_scope(harness.home, storage_provider) as provider:
        try:
            binding = resolve_model_embedding_operation_binding(
                home=harness.home,
                plugin_source_roots=(harness.root,),
                runtime_snapshot=runtime,
                storage_provider=provider,
                caller_plugin_id=memory.PROVIDER_ONE_PLUGIN_ID,
                provider_id=dependencies.MODEL_EMBED_PROVIDER_ID,
                model_id=dependencies.MODEL_ID,
            )
        except ModelEmbeddingBindingError as error:
            # Preserve the original failure with bounded, content-free loader
            # facts. A missing provider must not erase the preceding setup fault.
            error.add_note(
                "Memory source setup: "
                + json.dumps(
                    {
                        "selected_embedding_descriptors": sum(
                            candidate.provider_id == dependencies.MODEL_EMBED_PROVIDER_ID
                            for candidate in runtime.active_capabilities.descriptors_for(
                                "model.embed"
                            )
                        ),
                        "selected_embedding_loader_states": [
                            result.state.value
                            for result in runtime.plugin_results
                            if result.plugin_id == dependencies.MODEL_EMBED_PROVIDER_PLUGIN_ID
                        ],
                        "source_errors": runtime.source_error_count,
                        "source_conflicts": runtime.source_conflict_count,
                        "lifecycle_error": runtime.lifecycle_error is not None,
                        "activation_error": runtime.activation_error is not None,
                    },
                    sort_keys=True,
                )
            )
            raise
        owner = MemoryCorpusOwner(memory.PROVIDER_ONE_PLUGIN_ID, "fixture.memory.scope.v1")
        with provider.session() as session, session.transaction() as scope:
            current = session.settings.get(plugin_id=memory.PROVIDER_ONE_PLUGIN_ID)
            assert current is not None
            store = session.memory_corpus
            assert store.snapshot(owner=owner).generation is None
            generation = MemoryCorpusGeneration(
                str(uuid4()), binding.vector_space, current.revision
            )
            observation = MemoryObservationIdentity(
                str(uuid4()), "sha256:" + "a" * 64, str(uuid4())
            )
            dimensions = binding.vector_space.dimensions
            vector = struct.pack("<" + str(dimensions) + "f", 1.0, *([0.0] * (dimensions - 1)))
            store.reserve(
                owner=owner, observation=observation, expected_generation_pin=None, scope=scope
            )
            store.retain(
                owner=owner,
                observation=observation,
                expected_generation_pin=None,
                generation=generation,
                items=(
                    MemoryRetainedItem(str(uuid4()), 1, "Synthetic remembered preference.", vector),
                ),
                scope=scope,
            )
    assert not any((harness.home / "data" / "plugins").rglob("*.sqlite3"))


class FunctionToolMemoryTests(unittest.TestCase):
    def test_source_setup_preserves_failed_embedding_loader_diagnostics(self):
        from branespace.app.runtime.plugins.artifacts import PluginRuntimeArtifactIntegrityError
        from branespace.app.services.extensions.runtime.loading import queries as loading_queries
        from branespace.app.services.extensions.runtime.loading import runtime_loading
        from branespace.app.services.models.embedding.bindings import ModelEmbeddingBindingError

        harness = profile.FunctionToolProfilePreparationTests.harness(self)
        snapshot = runtime_loading.snapshot_plugin_runtime_artifact_stage
        close_storage = loading_queries.close_selected_storage
        faults, closed = [], []

        def unavailable(**values):
            if values["plugin_id"] == dependencies.MODEL_EMBED_PROVIDER_PLUGIN_ID:
                faults.append(values["plugin_id"])
                raise PluginRuntimeArtifactIntegrityError("private artifact failure sentinel")
            return snapshot(**values)

        def close(owner, *, error=None):
            if isinstance(error, ModelEmbeddingBindingError):
                closed.append(error)
            return close_storage(owner, error=error)

        with (
            patch.object(runtime_loading, "snapshot_plugin_runtime_artifact_stage", unavailable),
            patch.object(loading_queries, "close_selected_storage", close),
            self.assertRaises(ModelEmbeddingBindingError) as raised,
        ):
            install_memory(harness)
        self.assertTrue(faults)
        self.assertEqual(closed, [raised.exception])
        notes = getattr(raised.exception, "__notes__", ())
        self.assertEqual(len(notes), 1)
        diagnostic = json.loads(notes[0].removeprefix("Memory source setup: "))
        self.assertEqual(diagnostic["selected_embedding_descriptors"], 0)
        self.assertEqual(diagnostic["selected_embedding_loader_states"], ["failed_import"])
        self.assertNotIn("private artifact failure sentinel", notes[0])
        self.assertNotIn(str(harness.home), notes[0])

    def test_known_recall_currentness_failure_is_diagnosed_without_model_or_tool_retry(self):
        self._exercise(recall_failure=True)

    def test_failed_memory_handoff_rejects_foreign_run_or_prefix_ordinal(self):
        for field in ("run_id", "callback_ordinal"):
            with self.subTest(field=field):
                self._exercise(recall_failure=True, delivery_mismatch=field)

    def test_complete_snapshot_is_visible_while_memory_observation_is_blocked(self):
        self._exercise(preview_case="blocked")

    def test_turn_cancellation_after_run_success_suppresses_snapshot_and_publication(self):
        self._exercise(preview_case="cancel")

    def test_raising_snapshot_observer_does_not_skip_observation_or_publication(self):
        self._exercise(preview_case="observer_failure")

    def test_oversized_snapshot_keeps_full_final_answer_and_memory_observation(self):
        self._exercise(preview_case="oversized")

    def test_real_worker_recalls_into_model_then_observes_one_completed_turn(self):
        self._exercise()

    def test_memory_consumption_joins_the_run_creation_writer(self):
        from branespace.app.services.agents.runs.sequential.memory.preparation.initial_owner import (
            SequentialBoundMemoryInitialOwner,
        )
        from branespace.data_layer.common.transactions.connections import StorageVisitCounter

        original = SequentialBoundMemoryInitialOwner.claim_for_consumption
        claimed = []

        def claim(owner, **values):
            session, scope = values["storage_session"], values["transaction_scope"]
            session.require_participant_lifetime(scope)
            visits = StorageVisitCounter()
            with visits.capture():
                result = original(owner, **values)
            self.assertEqual(visits.snapshot()["visits"], 0)
            claimed.append(True)
            return result

        with patch.object(SequentialBoundMemoryInitialOwner, "claim_for_consumption", claim):
            self._exercise()
        self.assertEqual(claimed, [True])

    def test_native_generation_and_child_models_use_reviewed_context_consent(self):
        self._exercise(model_children=True)

    def test_initial_capture_reuses_admitted_child_targets_without_creating_review_authority(self):
        from branespace.app.services.agents.sequential_presets.function_tool_authority import (
            FunctionToolAuthorityUnavailable,
        )

        factory = FunctionToolProfileAuthority.__dict__["from_initial_consent"]
        captures = []

        def captured(kind, prepared, **arguments):
            expected = FunctionToolProfileAuthority(
                profile=prepared.profile,
                computer=prepared.computer,
                memory=prepared.memory,
            )
            try:
                with patch.object(
                    kind,
                    "_prepare_memory_children",
                    side_effect=AssertionError("duplicate child preparation"),
                ):
                    derived = factory.__func__(kind, prepared, **arguments)
                self.assertIsNone(derived._memory_child_currentness)
                self.assertEqual(derived._memory_children, expected._memory_children)
                self.assertEqual(
                    tuple(item.request for item in derived._requirements),
                    tuple(item.request for item in expected._requirements),
                )
                with self.assertRaises(FunctionToolAuthorityUnavailable):
                    derived.inspect()
                captures.append(True)
                return derived
            finally:
                expected.close()

        with patch.object(
            FunctionToolProfileAuthority, "from_initial_consent", classmethod(captured)
        ):
            self._exercise(model_children=True)
        # Preparation and later consent consumption keep independent captures.
        self.assertEqual(captures, [True, True])

    def test_captured_memory_child_requirements_cannot_hide_a_revoked_child_grant(self):
        from branespace.app.services.agents.runs.function_tools.preparation.owner import (
            FunctionToolInitialOwnerUnavailable,
        )
        from branespace.kernel.services.permissions.scoped_grants import (
            ScopedPermissionGrantService,
        )

        factory = FunctionToolProfileAuthority.__dict__["from_initial_consent"]
        providers = []

        def revoked(kind, prepared, **arguments):
            derived = factory.__func__(kind, prepared, **arguments)
            self.assertIsNone(derived._memory_child_currentness)
            grant = derived._requirements[-1].request.grant
            self.assertEqual(grant.capability_name, "model.embed")
            provider = prepared.profile.agent.generation._publication_metadata.storage_provider
            with provider.session() as session:
                before = tuple((job.id, job.state) for job in session.runtime.list_jobs())
                ScopedPermissionGrantService(
                    grants=session.scoped_permissions,
                    events=session.events,
                    transactions=session,
                ).revoke(**asdict(grant), actor_id="fixture.operator")
            providers.append((provider, before))
            return derived

        with (
            patch.object(
                FunctionToolProfileAuthority, "from_initial_consent", classmethod(revoked)
            ),
            self.assertRaises(FunctionToolInitialOwnerUnavailable),
        ):
            self._exercise(model_children=True)
        self.assertEqual(len(providers), 1)
        provider, before = providers[0]
        with provider.session(readonly=True) as session, session.read_snapshot():
            self.assertEqual(
                tuple((job.id, job.state) for job in session.runtime.list_jobs()), before
            )

    def test_memory_model_and_mcp_share_one_durable_move_prefix(self):
        self._exercise(with_remote=True)

    def test_cancel_after_recall_retains_move_and_observes_without_model_egress(self):
        self._exercise(cancel=True)

    def test_returned_recall_waits_for_its_inflight_cancellation_result(self):
        self._exercise(cancel=True, wait_for_cancellation=False)

    def _exercise(
        self,
        *,
        with_remote=False,
        cancel=False,
        wait_for_cancellation=True,
        preview_case=None,
        model_children=False,
        recall_failure=False,
        delivery_mismatch=None,
    ):
        source = (
            remote_worker.WORKER_SOURCE.replace(
                "    transcript = None",
                "    memory = context.recall_bound_memory()\n"
                "    base = tuple(item['handle'] for item in memory['items']) + base\n"
                "    transcript = None",
            )
            if with_remote
            else WORKER.replace(
                "layout=handles + base",
                "layout=(*context.conversation_history_handles, *handles, *base)",
            )
        )
        with (
            patch.object(model, "WORKER_SOURCE", source),
            patch.object(
                profile.options_fixture,
                "_install",
                with_context_install(
                    profile.options_fixture._install,
                ),
            ),
            patch.object(
                profile.FunctionToolProfilePreparationTests,
                "harness",
                with_context_profile(
                    profile.FunctionToolProfilePreparationTests.harness,
                ),
            ),
        ):
            if with_remote:
                create = profile.FunctionToolProfilePreparationTests.harness
                logs = []

                def memory_harness(test, **kwargs):
                    selected = create(test, **kwargs)
                    logs.append(install_memory(selected, model_children=model_children))
                    return selected

                with patch.object(
                    profile.FunctionToolProfilePreparationTests, "harness", memory_harness
                ):
                    remote.RemoteFunctionToolPreparationTests.setUp(self, remote_only=True)
                harness = self.harness
                memory_log = logs[0]
            else:
                harness = profile.FunctionToolProfilePreparationTests.harness(self)
                memory_log = install_memory(harness, model_children=model_children)
        profile.FunctionToolProfilePreparationTests.replace_profile(
            self,
            harness,
            memory_mode=SequentialAgentRunMemoryMode.BOUND,
            memory_plugin_id=memory.PROVIDER_ONE_PLUGIN_ID,
            memory_recall_provider_id=memory._provider_id(1, "recall"),
            memory_observe_provider_id=memory._provider_id(1, "observe"),
            memory_scope_id="fixture.memory.scope.v1",
            **({} if with_remote else {"function_tool_bindings": SavedToolBindingSet(())}),
        )
        arguments = profile.FunctionToolProfilePreparationTests.arguments(self, harness)
        if with_remote:
            arguments["remote_catalog"] = self.catalog
        roles = self.enterContext(
            prepare_function_tool_cli_roles(
                **arguments,
                predicate_count=1,
                computer_allowance=1,
                delegation_lifetime_seconds=600,
            )
        )
        grants = FunctionToolProfileAuthority(
            profile=roles.profile, computer=roles.computer, memory=roles.memory
        )
        self.addCleanup(grants.close)
        review = grants.inspect()
        self.assertEqual(
            [item.role for item in review.requirements[-2:]],
            ["memory_retention", "memory_embedding"],
        )
        self.assertTrue(
            all(
                item.grant.caller_plugin_id == memory.PROVIDER_ONE_PLUGIN_ID
                for item in review.requirements[-2:]
            )
        )
        for requirement in review.requirements:
            FunctionToolGrantRequirementResponse.model_validate(asdict(requirement))
        grants.authorize_all(
            grant_requirements_snapshot_id=review.grant_requirements_snapshot_id,
            expected_preset_revision=review.preset_revision,
            idempotency_key=str(uuid4()),
            command_origin="local.cli",
        )
        service = AgentSessionService(
            app_home=harness.home, plugin_source_roots=(REPOSITORY_ROOT / "plugins",)
        )
        self.addCleanup(service.close)
        session = service.create_session(
            command_origin="local.cli",
            authority_scope=f"app_home:{harness.home}",
            idempotency_key=str(uuid4()),
        ).session
        _, turn = submit_function_tool_cli_turn(
            service=service,
            profile=roles.profile,
            session_id=session.session_id,
            text_blocks=("Use my saved preference.",),
            generation_id=str(uuid4()),
            idempotency_key=str(uuid4()),
        )
        _, request, _ = consent.payloads(turn.execution_profile)
        prepared = prepare_function_tool_cli_turn(
            profile=roles.profile,
            computer=roles.computer,
            memory=roles.memory,
            claimed=turn,
            computer_predicates=request["computer_predicates"],
        )
        self.addCleanup(prepared.memory_owner.revoke)
        owner = prepare_function_tool_cli_initial_run(prepared)
        self.addCleanup(owner.close)
        with patch(
            "branespace.app.services.agents.runs.function_tools.preparation.owner.LocalSequentialRunInitialChallengePresenter.present",
            return_value=True,
        ):
            initialized = owner.present_and_consume()
        self.assertEqual(initialized.state.value, "initialized")
        self.addCleanup(initialized.custody.close)
        controls, cancellations = [], []
        expected_output = model.PRIVATE_OUTPUT
        with ExitStack() as effects:
            preview = None
            if recall_failure:
                controller = recall_context._MemoryRecallContextController
                confirm = controller._confirm_active_generation
                changed = []

                def stale_generation(current, **kwargs):
                    # Entry revalidation precedes the provider. Exercise the
                    # live generation check inside its subsequent Recall read.
                    if memory_log.exists():
                        kwargs["generation_pin"] = "stale-generation"
                        changed.append(True)
                    return confirm(current, **kwargs)

                effects.enter_context(
                    patch.object(controller, "_confirm_active_generation", stale_generation)
                )
                diagnosed = effects.enter_context(
                    self.assertNoLogs(diagnostics._LOGGER, "WARNING")
                    if delivery_mismatch
                    else self.assertLogs(diagnostics._LOGGER, "WARNING")
                )
                if delivery_mismatch:
                    deliver = FunctionToolRunCurrentness.accept_callback_settlement

                    def mismatched_delivery(current, **kwargs):
                        if delivery_mismatch == "run_id":
                            kwargs["move"] = replace(kwargs["move"], run_id=str(uuid4()))
                        else:
                            kwargs[delivery_mismatch] += 1
                        return deliver(current, **kwargs)

                    effects.enter_context(
                        patch.object(
                            FunctionToolRunCurrentness,
                            "accept_callback_settlement",
                            mismatched_delivery,
                        )
                    )
            if preview_case is not None:
                hub = AgentSessionActivityHub()
                preview = hub.answer_snapshot_publisher_for(
                    session_id=session.session_id, turn_id=turn.turn_id
                )
                if preview_case == "oversized":
                    expected_output = "complete answer " * 1200
                    harness.set_response(
                        {
                            "schema_version": 1,
                            "response_kind": "assistant",
                            "assistant_text": expected_output,
                            "stop_reason": "complete",
                        }
                    )
                if preview_case == "observer_failure":
                    effects.enter_context(patch.object(hub, "publish", side_effect=RuntimeError))
                if preview_case == "cancel":
                    publish = execution._publish_answer_snapshot

                    def cancel_before_snapshot(*args, **kwargs):
                        service.cancel_turn(
                            session_id=session.session_id,
                            turn_id=turn.turn_id,
                            command_origin="local.cli",
                            authority_scope=f"app_home:{harness.home}",
                            idempotency_key=str(uuid4()),
                        )
                        return publish(*args, **kwargs)

                    effects.enter_context(
                        patch.object(execution, "_publish_answer_snapshot", cancel_before_snapshot)
                    )
                if preview_case == "blocked":
                    entered, release = Event(), Event()
                    observe = SequentialMemoryObservation.observe_known_terminal
                    pool = effects.enter_context(ThreadPoolExecutor(max_workers=1))

                    def inspect_pending():
                        try:
                            self.assertTrue(entered.wait(15))
                            items = hub.snapshot(session_id=session.session_id, after_by_turn={})
                            self.assertEqual(len(items), 1)
                            self.assertEqual(
                                tuple(items[0].payload["text_blocks"]), (expected_output,)
                            )
                            current = service.get_turn(
                                session_id=session.session_id, turn_id=turn.turn_id
                            )
                            self.assertEqual(current.state, "running")
                            self.assertIsNone(current.output_message_id)
                            self.assertEqual(
                                memory_log.read_text().splitlines(),
                                ["recall provider call sentinel"],
                            )
                        finally:
                            release.set()

                    inspected_preview = pool.submit(inspect_pending)

                    def blocked_observation(owner, **kwargs):
                        entered.set()
                        self.assertTrue(release.wait(15))
                        return observe(owner, **kwargs)

                    effects.enter_context(
                        patch.object(
                            SequentialMemoryObservation,
                            "observe_known_terminal",
                            blocked_observation,
                        )
                    )
            if with_remote:
                self._remote_effects(effects, harness, roles.profile)
            if cancel:
                pool = effects.enter_context(ThreadPoolExecutor(max_workers=1))
                invoke = FunctionToolNativeRoles.invoke_memory
                if not wait_for_cancellation:
                    publish = FunctionToolWorkerHostSession.publish_cancellation_result

                    def delayed_publication(host, reservation, result):
                        # Reproduce an attempt that outlives worker return and
                        # the old two-second handoff, without changing authority.
                        time.sleep(2.2)
                        return publish(host, reservation, result)

                    effects.enter_context(
                        patch.object(
                            FunctionToolWorkerHostSession,
                            "publish_cancellation_result",
                            delayed_publication,
                        )
                    )

                def cancel_after_recall(native, **kwargs):
                    recalled = invoke(native, **kwargs)
                    service.cancel_turn(
                        session_id=session.session_id,
                        turn_id=turn.turn_id,
                        command_origin="local.cli",
                        authority_scope=f"app_home:{harness.home}",
                        idempotency_key=str(uuid4()),
                    )
                    cancellations.append(
                        pool.submit(controls[0].cancel, reason_code="operator_cancelled")
                    )
                    # Finish the independent cancellation attempt while the
                    # completed Recall result is still held at the host boundary.
                    if wait_for_cancellation:
                        cancellations[-1].result(timeout=60)
                    return recalled

                effects.enter_context(
                    patch.object(FunctionToolNativeRoles, "invoke_memory", cancel_after_recall)
                )
            terminal = execute_function_tool_cli_turn(
                initialized.custody,
                live_control_ready=controls.append,
                answer_snapshot_publisher=preview,
            )
            if preview_case == "blocked":
                inspected_preview.result(timeout=15)
            elif preview_case is not None:
                self.assertEqual(hub.snapshot(session_id=session.session_id, after_by_turn={}), ())
            if cancel:
                self.assertEqual(len(cancellations), 1)
                cancellation = cancellations[0].result(timeout=30)
                self.assertEqual(cancellation.state, "revoked", cancellation.reason_code)
        observed = inspect_function_tool_run(
            storage_provider=sqlite_storage_provider(harness.home),
            home=harness.home,
            job_id=terminal.job_id,
        )
        if recall_failure:
            self.assertEqual(changed, [True])
            self.assertEqual(terminal.state.value, "failed", observed)
            self.assertEqual(observed["classification"], "failed", observed)
            self.assertEqual(
                observed["reason_code"],
                "worker_failed" if delivery_mismatch else "memory_recall_failed",
                observed,
            )
            self.assertEqual(terminal.reason_code, "function_tool_run_failed")
            self.assertEqual(
                terminal.reason,
                "The function-tool Run failed."
                if delivery_mismatch
                else "The Run failed while reading its selected Memory.",
            )
            self.assertEqual(observed["record"]["move_count"], 1)
            self.assertEqual(harness.requests(), [])
            self.assertEqual(
                memory_log.read_text().splitlines(),
                ["recall provider call sentinel", "observe provider call sentinel"],
            )
            if delivery_mismatch:
                return
            message = " ".join(diagnosed.output)
            self.assertIn("stage=memory_recall", message)
            self.assertIn("memory_reason=unavailable", message)
            self.assertIn(f"run={terminal.run_id}", message)
            self.assertIn("memory.execution.callback:", message)
            self.assertNotIn("Synthetic remembered preference", message)
            return
        self.assertEqual(
            terminal.state.value,
            "cancelled" if cancel or preview_case == "cancel" else "completed",
            observed,
        )
        self.assertEqual(observed["record"]["move_count"], 1 if cancel else 4 if with_remote else 2)
        self.assertEqual(
            memory_log.read_text().splitlines(),
            ["recall provider call sentinel", "observe provider call sentinel"],
        )
        if cancel:
            self.assertEqual(harness.requests(), [])
            self.assertIsNone(terminal.output_message_id)
            self.assertEqual(terminal.reason, "Core cancelled the durable turn.")
        elif preview_case == "cancel":
            self.assertIsNone(terminal.output_message_id)
            self.assertEqual(observed["record"]["run_state"], "completed")
        else:
            self.assertIn("Synthetic remembered preference.", repr(harness.requests()))
            self.assertEqual(len(harness.requests()), 2 if with_remote else 1)
            self.assertEqual(service._turn_view(terminal).output_text_blocks, (expected_output,))

    def _remote_effects(self, effects, harness, selected):
        binding = selected.record.document.function_tool_bindings.bindings[0]
        responses = [
            {
                "schema_version": 1,
                "response_kind": "tool_proposal",
                "proposal": {
                    "tool_alias": binding.definition.payload["tool_alias"],
                    "arguments_json": '{"message":"synthetic Memory and MCP request"}',
                },
            },
            {**remote_worker.FINAL, "assistant_text": model.PRIVATE_OUTPUT},
        ]
        invoke = FunctionToolWorkerHostSession.invoke_bound_tool_model_inference

        def next_model(host, **kwargs):
            harness.set_response(responses.pop(0))
            return invoke(host, **kwargs)

        class Terminal:
            def present_and_select_exact(self, **_kwargs):
                return 0

            def present_and_confirm_prepared(self, **_kwargs):
                return True

        @contextmanager
        def terminal():
            yield Terminal()

        effects.enter_context(
            patch.object(
                FunctionToolWorkerHostSession, "invoke_bound_tool_model_inference", next_model
            )
        )
        effects.enter_context(
            patch(
                "branespace.app.services.agents.runs.function_tools.execution.cli_presenter.open_local_computer_execution_controlling_terminal",
                side_effect=terminal,
            )
        )
        calls = effects.enter_context(
            fault_server(
                self.http,
                lambda body, _: reply(
                    body, {"content": [{"type": "text", "text": "synthetic MCP answer"}]}
                ),
            )
        )
        effects.callback(lambda: self.assertEqual(len(calls), 1))


class FunctionToolMemoryFailureAdapterTests(unittest.TestCase):
    def adapter(self, error):
        native = object.__new__(FunctionToolNativeRoles)
        native._closed = False
        native.memory_callback = SimpleNamespace(recall=Mock(side_effect=error))
        native._callbacks = SimpleNamespace(
            require_retained_role=Mock(),
            _begin=Mock(),
            _record_uncertainty=Mock(),
            _failure_kind=None,
            _busy=True,
            _model=SimpleNamespace(
                _bound=SimpleNamespace(
                    identity=SimpleNamespace(run_id=str(uuid4()), invocation_id=str(uuid4()))
                )
            ),
        )
        return native

    def test_every_closed_failure_reason_is_preserved_without_exception_content(self):
        for reason in sorted(_CALLBACK_FAILURE_REASONS):
            with self.subTest(reason=reason):
                error = SequentialMemoryRecallFailed(reason)
                error.__context__ = ValueError("private credential and Memory content")
                native = self.adapter(error)
                with (
                    self.assertLogs(diagnostics._LOGGER, "WARNING") as captured,
                    self.assertRaises(SequentialMemoryRecallFailed) as raised,
                ):
                    native.invoke_memory(operation_ordinal=1, payload={})
                self.assertIs(raised.exception, error)
                self.assertEqual(native._callbacks._failure_kind, "memory_recall_failed")
                native.memory_callback.recall.assert_called_once_with()
                native._callbacks._record_uncertainty.assert_not_called()
                self.assertFalse(native._callbacks._busy)
                self.assertIn(f"memory_reason={reason}", captured.output[0])
                self.assertNotIn("private", captured.output[0])

    def test_uncertain_recall_is_not_reported_or_reclassified_as_known_failure(self):
        error = SequentialMoveOutcomeUnknown("private uncertainty")
        native = self.adapter(error)
        with (
            patch.object(diagnostics._LOGGER, "warning") as warning,
            self.assertRaises(SequentialMoveOutcomeUnknown) as raised,
        ):
            native.invoke_memory(operation_ordinal=1, payload={})
        self.assertIs(raised.exception, error)
        self.assertIsNone(native._callbacks._failure_kind)
        native._callbacks._record_uncertainty.assert_called_once_with(error)
        native.memory_callback.recall.assert_called_once_with()
        warning.assert_not_called()
        self.assertFalse(native._callbacks._busy)

    def test_diagnostic_failure_does_not_replace_known_memory_failure(self):
        error = SequentialMemoryRecallFailed("unavailable")
        native = self.adapter(error)
        with (
            patch.object(diagnostics._LOGGER, "warning", side_effect=KeyboardInterrupt),
            self.assertRaises(SequentialMemoryRecallFailed) as raised,
        ):
            native.invoke_memory(operation_ordinal=1, payload={})
        self.assertIs(raised.exception, error)
        self.assertEqual(native._callbacks._failure_kind, "memory_recall_failed")
        native.memory_callback.recall.assert_called_once_with()
        self.assertFalse(native._callbacks._busy)
