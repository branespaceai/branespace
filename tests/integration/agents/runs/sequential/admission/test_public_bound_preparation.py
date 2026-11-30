from __future__ import annotations

import tempfile
import threading
import unittest
from contextlib import closing, nullcontext
from pathlib import Path
from unittest.mock import Mock, patch

import branespace.app.services.agents.runs.sequential.callbacks.model.facts as model_facts
import branespace.app.services.agents.runs.sequential.execution.foreground.execution as foreground
import branespace.app.services.agents.runs.sequential.memory.execution.callback_adr121 as memory_recall
import branespace.app.services.agents.runs.sequential.memory.execution.observation_adapter as memory_observe
import branespace.app.services.agents.runs.sequential.memory.preparation.bound_preparation as memory_bound_preparation
import branespace.app.services.memory.operation_invocations.observe_context as observe_context
from branespace.app.services.agents.runs.sequential.execution.foreground.execution import (
    create_sequential_agent_run_live_cancellation,
    invoke_prepared_memory_bound_local_cli_sequential_run,
    invoke_prepared_memory_disabled_local_cli_sequential_run,
)
from branespace.app.services.agents.runs.sequential.execution.host.session import (
    SequentialAgentWorkerHostSession,
)
from branespace.app.services.agents.runs.sequential.preparation.initial.challenge import (
    SequentialRunInitialChallengePreparationState,
    SequentialRunInitialChallengeState,
)
from branespace.app.services.agents.runs.sequential.preparation.initial.preparation import (
    present_and_initialize_memory_bound_local_cli_sequential_run,
    present_and_initialize_memory_disabled_local_cli_sequential_run,
)
from branespace.app.services.computer_executions.custody import live_challenge_owners
from branespace.app.services.computer_executions.custody.gates import (
    ComputerExecutionProcessGates,
)
from branespace.data_layer.common.memory_corpus import coordination as active_generation_fences
from branespace.data_layer.sqlite.database.manager import (
    connect_existing_database,
    database_path,
)
from branespace.data_layer.sqlite.extensions.runtime.store import SQLiteRuntimeStore
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from branespace.kernel.domain.agents.sequential.admission.sequential_run_challenges import (
    SequentialRunSupervisedChallengeInvalidationCode,
)
from branespace.kernel.domain.agents.sequential.contracts.sequential_session_metadata import (
    validate_sequential_agent_run_job_metadata,
)
from tests.support.agents.sequential.public_preparation import (
    _BoundDecisionTerminal,
    _InterruptingBoundTerminal,
    _LiveCustodyHookFailure,
    prepare_bound_fixture,
    prepare_disabled_fixture,
)
from tests.support.agents.sequential.runtime import (
    SequentialRuntimeFixture,
    sequential_runtime_fixture,
)
from tests.support.memory.operations.operation_plan_dependencies import (
    MODEL_INFER_PROVIDER_ID,
    RETENTION_MODEL_ID,
)
from tests.support.memory.operations.operation_plans import (
    PROVIDER_ONE_PLUGIN_ID,
    _provider_id,
)
from tests.support.secrets.recording_vault import RecordingReadWriteVault

_PRIVATE_GOAL = "public-bound-preparation-private-goal-fdb3b2aa"
_RECALLED_CONTEXT = "public-bound-recalled-context-05e569aa"
_MEMORY_SCOPE_ID = "fixture.memory.scope.sequential.v1"
_MEMORY_RECALL_PROVIDER_ID = _provider_id(1, "recall")
_MEMORY_OBSERVE_PROVIDER_ID = _provider_id(1, "observe")
_HANDLER_SOURCE = (
    "def handle(request, context):\n"
    "    return {'schema_version': 1, 'output': "
    "[{'type': 'text', 'text': request['goal'][0]['text']}]}\n"
)


class SequentialAgentPublicBoundPreparationTests(unittest.TestCase):
    def test_bound_finalization_rejects_a_foreign_mount_before_reading_it(self) -> None:
        foreign_mount = Mock(spec_set=["loading_result_for_host"])
        foreign_mount.loading_result_for_host.return_value = None
        preparation_type = memory_bound_preparation._SequentialBoundMemoryPreparation
        finalize = preparation_type.finalize_initial_owner

        def finish_with_foreign_mount(preparation, **inputs):
            return finalize(preparation, **(inputs | {"mounted_runtime": foreign_mount}))

        with (
            tempfile.TemporaryDirectory() as temporary,
            sequential_runtime_fixture(
                Path(temporary), handler_source=_HANDLER_SOURCE, memory_mode="bound"
            ) as fixture,
            patch.object(
                preparation_type,
                "finalize_initial_owner",
                autospec=True,
                side_effect=finish_with_foreign_mount,
            ) as finish,
            patch.object(
                memory_bound_preparation, "_grant_sequential_memory_profile_pair_authority"
            ) as grant,
        ):
            result = _prepare_bound(fixture)
            self.assertIs(result.state, SequentialRunInitialChallengePreparationState.UNAVAILABLE)
            self.assertIsNone(result.prepared)
            finish.assert_called_once()
            foreign_mount.loading_result_for_host.assert_not_called()
            grant.assert_not_called()
            _assert_memory_fence_released(self, fixture)

    def test_bound_foreground_runs_recall_model_observe_with_one_borrowed_vault(
        self,
    ) -> None:
        source = (
            "def handle(request, context):\n"
            "    base = context.seal_base_blocks(tuple(request['goal']))\n"
            "    recalled = context.recall_bound_memory()\n"
            "    memory = tuple(item['handle'] for item in recalled['items'])\n"
            "    model = context.invoke_bound_model_inference("
            "layout=base + memory, generation={})\n"
            "    return {'schema_version': 1, 'output': list(model['output'])}\n"
        )
        with (
            tempfile.TemporaryDirectory() as temporary,
            sequential_runtime_fixture(
                Path(temporary),
                handler_source=source,
                goal_text=_PRIVATE_GOAL,
                memory_mode="bound",
                memory_recall_items=(_RECALLED_CONTEXT,),
                memory_observe_calls_retention=True,
                model_echo_last_input=True,
            ) as fixture,
        ):
            vault = RecordingReadWriteVault()
            prepared = _prepare_bound(fixture, vault=vault).prepared
            self.assertIsNotNone(prepared)
            assert prepared is not None
            gates = ComputerExecutionProcessGates()
            seen: list[tuple[str, object]] = []
            exact_model = model_facts._prepared_child_invocation
            exact_recall = memory_recall._invoke_memory_recall_profile_participant
            exact_observe = memory_observe._invoke_memory_observe_profile_participant
            exact_retention = observe_context._invoke_presealed_model_inference

            def capture_model(*args, **kwargs):
                seen.append(("model", kwargs["vault"]))
                return exact_model(*args, **kwargs)

            def capture_recall(*args, **kwargs):
                seen.append(("recall", kwargs["vault"]))
                return exact_recall(*args, **kwargs)

            def capture_observe(*args, **kwargs):
                seen.append(("observe", kwargs["vault"]))
                self.assertIsNotNone(kwargs["participant"].selection.dependency.retention_inference)
                return exact_observe(*args, **kwargs)

            try:
                with (
                    closing(
                        connect_existing_database(database_path(fixture.app_home))
                    ) as connection,
                    patch(
                        "branespace.app.services.agents.runs.sequential.preparation.initial.presenter.open_local_computer_execution_controlling_terminal",
                        return_value=_BoundDecisionTerminal(approved=True),
                    ),
                    patch.object(
                        model_facts,
                        "_prepared_child_invocation",
                        capture_model,
                    ),
                    patch.object(
                        memory_recall,
                        "_invoke_memory_recall_profile_participant",
                        capture_recall,
                    ),
                    patch.object(
                        memory_observe,
                        "_invoke_memory_observe_profile_participant",
                        capture_observe,
                    ),
                    patch.object(
                        observe_context,
                        "_invoke_presealed_model_inference",
                        wraps=exact_retention,
                    ) as invoke_retention,
                    patch(
                        "branespace.app.services.governance.capabilities.invocations.membrane."
                        "default_secret_vault_registry",
                    ) as default_vault,
                    patch.object(gates, "begin_shutdown", wraps=gates.begin_shutdown) as begin,
                    patch.object(gates, "finish_shutdown", wraps=gates.finish_shutdown) as finish,
                ):
                    result = invoke_prepared_memory_bound_local_cli_sequential_run(
                        prepared=prepared,
                        computer_process_gates=gates,
                        event_reader=SQLiteEventStore(connection),
                    )
                    connection.execute("SELECT 1").fetchone()
                self.assertEqual(result.state, "succeeded")
                self.assertEqual(
                    result.response["output"],
                    [{"type": "text", "text": _RECALLED_CONTEXT}],
                )
                self.assertEqual(
                    result.observation.observation_lane_state,
                    "succeeded",
                )
                self.assertEqual(
                    tuple(name for name, _vault in seen),
                    ("recall", "model", "observe"),
                )
                self.assertEqual(
                    fixture.model_call_log.read_text(encoding="utf-8").splitlines(),
                    ["model.infer called", "model.infer called"],
                )
                invoke_retention.assert_called_once()
                retention_child = invoke_retention.call_args.kwargs["child"]
                memory_activation = next(
                    activation
                    for activation in fixture.mounted_runtime.loading_result.activated_manifest_digests
                    if activation.plugin_id == PROVIDER_ONE_PLUGIN_ID
                )
                self.assertEqual(retention_child.caller_activation, memory_activation)
                self.assertEqual(
                    retention_child.caller_activation.plugin_id,
                    PROVIDER_ONE_PLUGIN_ID,
                )
                self.assertNotEqual(
                    retention_child.caller_activation,
                    fixture.model_child.caller_activation,
                )
                self.assertEqual(
                    retention_child.provider.provider_id,
                    MODEL_INFER_PROVIDER_ID,
                )
                self.assertEqual(
                    retention_child.authority_scope.payload["model"]["model_id"],
                    RETENTION_MODEL_ID,
                )
                self.assertTrue(all(exact is vault for _name, exact in seen))
                self.assertTrue(fixture.runtime_scope.active)
                begin.assert_not_called()
                finish.assert_not_called()
                default_vault.assert_not_called()
            finally:
                gates.finish_shutdown(timeout_seconds=0.0)

    def test_exact_pair_initializes_bound_custody_and_revokes_before_launch(self) -> None:
        with (
            tempfile.TemporaryDirectory() as temporary,
            sequential_runtime_fixture(
                Path(temporary),
                handler_source=_HANDLER_SOURCE,
                goal_text=_PRIVATE_GOAL,
                memory_mode="bound",
            ) as fixture,
        ):
            result = _prepare_bound(fixture)
            self.assertIs(result.state, SequentialRunInitialChallengePreparationState.PREPARED)
            prepared = result.prepared
            self.assertIsNotNone(prepared)
            assert prepared is not None
            plan = prepared.prepare_result.plan.payload
            prepare_request = prepared.prepare_result.challenge_packet.prepare_request.payload
            self.assertEqual(plan["memory_mode"], "bound")
            self.assertEqual(plan["memory_plugin_id"], PROVIDER_ONE_PLUGIN_ID)
            self.assertEqual(
                plan["memory_recall_provider_id"],
                _MEMORY_RECALL_PROVIDER_ID,
            )
            self.assertEqual(
                plan["memory_observe_provider_id"],
                _MEMORY_OBSERVE_PROVIDER_ID,
            )
            self.assertEqual(plan["memory_scope_id"], _MEMORY_SCOPE_ID)
            self.assertEqual(prepare_request["memory_mode"], "bound")
            self.assertEqual(
                prepare_request["memory_recall_provider_id"],
                _MEMORY_RECALL_PROVIDER_ID,
            )
            self.assertNotIn(_PRIVATE_GOAL, repr(result))
            with self.assertRaises(TypeError):
                present_and_initialize_memory_disabled_local_cli_sequential_run(prepared=prepared)

            with patch(
                "branespace.app.services.agents.runs.sequential.preparation.initial.presenter.open_local_computer_execution_controlling_terminal",
                return_value=_BoundDecisionTerminal(approved=True),
            ):
                initialized = present_and_initialize_memory_bound_local_cli_sequential_run(
                    prepared=prepared
                )
            self.assertIs(initialized.state, SequentialRunInitialChallengeState.INITIALIZED)
            self.assertIsNotNone(initialized.challenge)
            self.assertIsNotNone(initialized.live_custody)
            assert initialized.challenge is not None
            assert initialized.live_custody is not None
            with closing(connect_existing_database(database_path(fixture.app_home))) as connection:
                job = SQLiteRuntimeStore(connection).get_job(
                    initialized.challenge.payload["job_id"]
                )
            self.assertIsNotNone(job)
            assert job is not None
            binding = validate_sequential_agent_run_job_metadata(job.payload)["binding"]
            self.assertEqual(binding["memory_mode"], "bound")
            self.assertEqual(binding["memory_plugin_id"], PROVIDER_ONE_PLUGIN_ID)
            self.assertTrue(
                all(binding[field_name] is not None for field_name in _BOUND_MEMORY_FIELDS)
            )

            initialized.live_custody._revoke_before_worker_launch()
            _assert_memory_fence_released(self, fixture)

    def test_bound_foreground_rejects_disabled_custody_before_claim(self) -> None:
        with (
            tempfile.TemporaryDirectory() as temporary,
            sequential_runtime_fixture(
                Path(temporary),
                handler_source=_HANDLER_SOURCE,
                goal_text=_PRIVATE_GOAL,
            ) as fixture,
        ):
            prepared = _prepare_disabled(fixture).prepared
            self.assertIsNotNone(prepared)
            assert prepared is not None
            gates = ComputerExecutionProcessGates()
            try:
                with (
                    closing(
                        connect_existing_database(database_path(fixture.app_home))
                    ) as connection,
                    patch(
                        "branespace.app.services.agents.runs.sequential.preparation.initial.presenter.open_local_computer_execution_controlling_terminal"
                    ) as presenter,
                    self.assertRaises(TypeError),
                ):
                    invoke_prepared_memory_bound_local_cli_sequential_run(
                        prepared=prepared,
                        computer_process_gates=gates,
                        event_reader=SQLiteEventStore(connection),
                    )
                presenter.assert_not_called()
                self.assertEqual(
                    prepared.prepare_result.plan.payload["memory_mode"],
                    "disabled",
                )
                with patch(
                    "branespace.app.services.agents.runs.sequential.preparation.initial.presenter.LocalSequentialRunInitialChallengePresenter.present",
                    return_value=False,
                ):
                    denied = present_and_initialize_memory_disabled_local_cli_sequential_run(
                        prepared=prepared
                    )
                self.assertIs(denied.state, SequentialRunInitialChallengeState.DENIED)
            finally:
                gates.finish_shutdown(timeout_seconds=0.0)

    def test_cancellation_waits_through_slow_launch_until_control_publication(self) -> None:
        source = (
            "def handle(request, context):\n"
            "    context.seal_base_blocks(tuple(request['goal']))\n"
            "    return {'schema_version': 1, 'output': "
            "[{'type': 'text', 'text': 'must-not-return'}]}\n"
        )
        with (
            tempfile.TemporaryDirectory() as temporary,
            sequential_runtime_fixture(
                Path(temporary),
                handler_source=source,
                goal_text=_PRIVATE_GOAL,
            ) as fixture,
        ):
            prepared = _prepare_disabled(fixture).prepared
            self.assertIsNotNone(prepared)
            assert prepared is not None
            gates = ComputerExecutionProcessGates()
            cancellation = create_sequential_agent_run_live_cancellation()
            launch_entered = threading.Event()
            cancellation_started = threading.Event()
            cancellation_finished = threading.Event()
            cancellation_results = []
            cancellation_failures: list[BaseException] = []
            exact_launch = foreground._launch_and_prepare_sequential_agent_run_execution
            exact_seal = SequentialAgentWorkerHostSession.seal_base_blocks

            def delayed_launch(**kwargs):
                launch_entered.set()
                if not cancellation_started.wait(timeout=10):
                    raise AssertionError("cancellation did not start during launch")
                if cancellation_finished.wait(timeout=2.1):
                    raise AssertionError("cancellation returned before control publication")
                return exact_launch(**kwargs)

            def blocked_seal(host, *, operation_ordinal, payload):
                if not cancellation_finished.wait(timeout=10):
                    raise AssertionError("cancellation did not settle after publication")
                return exact_seal(
                    host,
                    operation_ordinal=operation_ordinal,
                    payload=payload,
                )

            def cancel() -> None:
                try:
                    if not launch_entered.wait(timeout=10):
                        raise AssertionError("foreground launch barrier was not reached")
                    cancellation_started.set()
                    cancellation_results.append(cancellation.cancel())
                except BaseException as error:
                    cancellation_failures.append(error)
                finally:
                    cancellation_finished.set()

            canceller = threading.Thread(target=cancel)
            canceller.start()
            try:
                with (
                    closing(
                        connect_existing_database(database_path(fixture.app_home))
                    ) as connection,
                    patch(
                        "branespace.app.services.agents.runs.sequential.preparation.initial.presenter.LocalSequentialRunInitialChallengePresenter.present",
                        return_value=True,
                    ),
                    patch.object(
                        foreground,
                        "_launch_and_prepare_sequential_agent_run_execution",
                        delayed_launch,
                    ),
                    patch.object(
                        SequentialAgentWorkerHostSession,
                        "seal_base_blocks",
                        blocked_seal,
                    ),
                ):
                    result = invoke_prepared_memory_disabled_local_cli_sequential_run(
                        prepared=prepared,
                        computer_process_gates=gates,
                        event_reader=SQLiteEventStore(connection),
                        live_cancellation=cancellation,
                    )
                canceller.join(timeout=10)
                self.assertFalse(canceller.is_alive())
                self.assertEqual(cancellation_failures, [])
                self.assertEqual(len(cancellation_results), 1)
                self.assertEqual(cancellation_results[0].state, "revoked")
                self.assertEqual(
                    (result.state, result.reason_code),
                    ("cancelled", "operator_cancelled"),
                )
            finally:
                cancellation_finished.set()
                canceller.join(timeout=10)
                gates.finish_shutdown(timeout_seconds=0.0)

    def test_cancellation_waiter_settles_when_presentation_denies(self) -> None:
        with (
            tempfile.TemporaryDirectory() as temporary,
            sequential_runtime_fixture(
                Path(temporary),
                handler_source=_HANDLER_SOURCE,
                goal_text=_PRIVATE_GOAL,
            ) as fixture,
        ):
            prepared = _prepare_disabled(fixture).prepared
            self.assertIsNotNone(prepared)
            assert prepared is not None
            gates = ComputerExecutionProcessGates()
            cancellation = create_sequential_agent_run_live_cancellation()
            presentation_entered = threading.Event()
            cancellation_started = threading.Event()
            cancellation_results = []

            def deny_after_cancel(_presenter, _prepare_result):
                presentation_entered.set()
                if not cancellation_started.wait(timeout=10):
                    raise AssertionError("cancellation did not start during presentation")
                return False

            def cancel() -> None:
                if not presentation_entered.wait(timeout=10):
                    return
                cancellation_started.set()
                cancellation_results.append(cancellation.cancel())

            canceller = threading.Thread(target=cancel)
            canceller.start()
            try:
                with (
                    closing(
                        connect_existing_database(database_path(fixture.app_home))
                    ) as connection,
                    patch(
                        "branespace.app.services.agents.runs.sequential.preparation.initial.presenter.LocalSequentialRunInitialChallengePresenter.present",
                        deny_after_cancel,
                    ),
                ):
                    result = invoke_prepared_memory_disabled_local_cli_sequential_run(
                        prepared=prepared,
                        computer_process_gates=gates,
                        event_reader=SQLiteEventStore(connection),
                        live_cancellation=cancellation,
                    )
                canceller.join(timeout=10)
                self.assertFalse(canceller.is_alive())
                self.assertEqual(result.state, SequentialRunInitialChallengeState.DENIED)
                self.assertEqual(len(cancellation_results), 1)
                self.assertEqual(cancellation_results[0].state, "unavailable")
            finally:
                cancellation_started.set()
                canceller.join(timeout=10)
                gates.finish_shutdown(timeout_seconds=0.0)

    def test_interrupt_armed_before_consume_cancels_after_control_publication(self) -> None:
        source = (
            "def handle(request, context):\n"
            "    context.seal_base_blocks(tuple(request['goal']))\n"
            "    return {'schema_version': 1, 'output': []}\n"
        )
        with (
            tempfile.TemporaryDirectory() as temporary,
            sequential_runtime_fixture(
                Path(temporary),
                handler_source=source,
                goal_text=_PRIVATE_GOAL,
            ) as fixture,
        ):
            lifecycle_before = _lifecycle_counts(fixture.app_home)
            prepared = _prepare_disabled(fixture).prepared
            self.assertIsNotNone(prepared)
            assert prepared is not None
            gates = ComputerExecutionProcessGates()
            cancellation = create_sequential_agent_run_live_cancellation()
            interrupt_event = cancellation.interrupt_event_for_owner()
            cancellation_results = []
            cancellation_failures: list[BaseException] = []
            control_threads: list[threading.Thread] = []
            hook_lifecycle_counts: list[tuple[int, int]] = []
            exact_seal = SequentialAgentWorkerHostSession.seal_base_blocks

            def request_cancellation() -> None:
                try:
                    interrupt_event.wait()
                    cancellation_results.append(cancellation.cancel())
                except BaseException as error:
                    cancellation_failures.append(error)

            def arm_before_consume() -> None:
                hook_lifecycle_counts.append(_lifecycle_counts(fixture.app_home))
                thread = threading.Thread(target=request_cancellation)
                control_threads.append(thread)
                thread.start()
                interrupt_event.set()

            def wait_for_cancellation(host, *, operation_ordinal, payload):
                if not control_threads or control_threads[0] is threading.current_thread():
                    raise AssertionError("interrupt control thread was not armed")
                control_threads[0].join(timeout=10)
                if control_threads[0].is_alive():
                    raise AssertionError("cancellation did not settle after publication")
                return exact_seal(
                    host,
                    operation_ordinal=operation_ordinal,
                    payload=payload,
                )

            try:
                with (
                    closing(
                        connect_existing_database(database_path(fixture.app_home))
                    ) as connection,
                    patch(
                        "branespace.app.services.agents.runs.sequential.preparation.initial.presenter.LocalSequentialRunInitialChallengePresenter.present",
                        return_value=True,
                    ),
                    patch.object(
                        SequentialAgentWorkerHostSession,
                        "seal_base_blocks",
                        new=wait_for_cancellation,
                    ),
                ):
                    result = invoke_prepared_memory_disabled_local_cli_sequential_run(
                        prepared=prepared,
                        computer_process_gates=gates,
                        event_reader=SQLiteEventStore(connection),
                        live_cancellation=cancellation,
                        on_live_custody=arm_before_consume,
                    )
                self.assertEqual(hook_lifecycle_counts, [lifecycle_before])
                self.assertEqual(cancellation_failures, [])
                self.assertEqual(len(cancellation_results), 1)
                self.assertEqual(cancellation_results[0].state, "revoked")
                self.assertEqual(
                    (result.state, result.reason_code), ("cancelled", "operator_cancelled")
                )
            finally:
                interrupt_event.set()
                for thread in control_threads:
                    thread.join(timeout=10)
                gates.finish_shutdown(timeout_seconds=0.0)

    def test_preconsume_hook_and_consume_failure_leave_no_lifecycle(self) -> None:
        for failure_kind in ("hook", "consume"):
            with (
                self.subTest(failure_kind=failure_kind),
                tempfile.TemporaryDirectory() as temporary,
                sequential_runtime_fixture(
                    Path(temporary),
                    handler_source=_HANDLER_SOURCE,
                    goal_text=_PRIVATE_GOAL,
                ) as fixture,
            ):
                lifecycle_before = _lifecycle_counts(fixture.app_home)
                prepared = _prepare_disabled(fixture).prepared
                self.assertIsNotNone(prepared)
                assert prepared is not None
                gates = ComputerExecutionProcessGates()
                cancellation = create_sequential_agent_run_live_cancellation()
                interrupt_event = cancellation.interrupt_event_for_owner()
                hook_error = _LiveCustodyHookFailure("preconsume-hook-failure")
                cancellation_results = []
                control_threads: list[threading.Thread] = []

                def request_cancellation(
                    event=interrupt_event,
                    results=cancellation_results,
                    live_cancellation=cancellation,
                ) -> None:
                    event.wait()
                    results.append(live_cancellation.cancel())

                def fail_or_interrupt(
                    kind=failure_kind,
                    error=hook_error,
                    event=interrupt_event,
                    threads=control_threads,
                ) -> None:
                    if kind == "hook":
                        raise error
                    thread = threading.Thread(target=request_cancellation)
                    threads.append(thread)
                    thread.start()
                    event.set()

                initializer_patch = (
                    patch(
                        "branespace.app.services.agents.runs.sequential.preparation.initial.challenge._consume_approved_challenge_and_initialize_sequential_agent_session",
                        side_effect=RuntimeError("consume-window-failure"),
                    )
                    if failure_kind == "consume"
                    else nullcontext()
                )
                try:
                    with (
                        closing(
                            connect_existing_database(database_path(fixture.app_home))
                        ) as connection,
                        patch(
                            "branespace.app.services.agents.runs.sequential.preparation.initial.presenter.LocalSequentialRunInitialChallengePresenter.present",
                            return_value=True,
                        ),
                        initializer_patch,
                    ):
                        if failure_kind == "hook":
                            with self.assertRaises(_LiveCustodyHookFailure) as raised:
                                invoke_prepared_memory_disabled_local_cli_sequential_run(
                                    prepared=prepared,
                                    computer_process_gates=gates,
                                    event_reader=SQLiteEventStore(connection),
                                    live_cancellation=cancellation,
                                    on_live_custody=fail_or_interrupt,
                                )
                            self.assertIs(raised.exception, hook_error)
                        else:
                            result = invoke_prepared_memory_disabled_local_cli_sequential_run(
                                prepared=prepared,
                                computer_process_gates=gates,
                                event_reader=SQLiteEventStore(connection),
                                live_cancellation=cancellation,
                                on_live_custody=fail_or_interrupt,
                            )
                            self.assertIs(
                                result.state,
                                SequentialRunInitialChallengeState.UNAVAILABLE,
                            )
                    for thread in control_threads:
                        thread.join(timeout=10)
                        self.assertFalse(thread.is_alive())
                    self.assertEqual(
                        _lifecycle_counts(fixture.app_home),
                        lifecycle_before,
                    )
                    if failure_kind == "consume":
                        self.assertEqual(len(cancellation_results), 1)
                        self.assertEqual(cancellation_results[0].state, "unavailable")
                finally:
                    interrupt_event.set()
                    for thread in control_threads:
                        thread.join(timeout=10)
                    gates.finish_shutdown(timeout_seconds=0.0)

    def test_keyboard_interrupt_abandons_tty_challenge_and_live_owners(self) -> None:
        with (
            tempfile.TemporaryDirectory() as temporary,
            sequential_runtime_fixture(
                Path(temporary),
                handler_source=_HANDLER_SOURCE,
                goal_text=_PRIVATE_GOAL,
                memory_mode="bound",
            ) as fixture,
        ):
            catalog = fixture.mounted_runtime.computer_resources
            lifecycle_before = _lifecycle_counts(fixture.app_home)
            preparations_before = len(catalog._preparations)  # noqa: SLF001
            registry_before = set(live_challenge_owners._REGISTRY)  # noqa: SLF001
            prepared = _prepare_bound(fixture).prepared
            self.assertIsNotNone(prepared)
            assert prepared is not None
            terminal = _InterruptingBoundTerminal()
            gates = ComputerExecutionProcessGates()
            cancellation = create_sequential_agent_run_live_cancellation()
            hook_calls: list[str] = []

            try:
                with (
                    closing(
                        connect_existing_database(database_path(fixture.app_home))
                    ) as connection,
                    patch(
                        "branespace.app.services.agents.runs.sequential.preparation.initial.presenter.open_local_computer_execution_controlling_terminal",
                        return_value=terminal,
                    ),
                    self.assertRaises(KeyboardInterrupt),
                ):
                    invoke_prepared_memory_bound_local_cli_sequential_run(
                        prepared=prepared,
                        computer_process_gates=gates,
                        event_reader=SQLiteEventStore(connection),
                        live_cancellation=cancellation,
                        on_live_custody=lambda: hook_calls.append("live"),
                    )
            finally:
                gates.finish_shutdown(timeout_seconds=0.0)

            self.assertTrue(terminal.restored)
            self.assertEqual(hook_calls, [])
            self.assertEqual(_lifecycle_counts(fixture.app_home), lifecycle_before)
            self.assertEqual(
                len(catalog._preparations),  # noqa: SLF001
                preparations_before,
            )
            self.assertEqual(
                set(live_challenge_owners._REGISTRY),  # noqa: SLF001
                registry_before,
            )
            _assert_memory_fence_released(self, fixture)

    def test_half_pair_and_cross_plugin_pair_fail_before_computer_publication(self) -> None:
        with (
            tempfile.TemporaryDirectory() as temporary,
            sequential_runtime_fixture(
                Path(temporary),
                handler_source=_HANDLER_SOURCE,
                memory_mode="bound",
            ) as fixture,
        ):
            catalog = fixture.mounted_runtime.computer_resources
            live_before = len(catalog._preparations)  # noqa: SLF001
            cases = (
                ("half_pair", None),
                ("cross_plugin", _provider_id(2, "observe")),
            )
            with patch.object(type(catalog), "prepare_resource_for_challenge") as publish:
                for name, observe_provider_id in cases:
                    with self.subTest(name=name):
                        result = _prepare_bound(
                            fixture,
                            memory_observe_provider_id=observe_provider_id,
                        )
                        self.assertIs(
                            result.state,
                            SequentialRunInitialChallengePreparationState.UNAVAILABLE,
                        )
                        self.assertIsNone(result.prepared)
                        self.assertNotIn(str(observe_provider_id), repr(result))
                        self.assertEqual(
                            len(catalog._preparations),  # noqa: SLF001
                            live_before,
                        )
                publish.assert_not_called()
            with (
                patch.object(
                    type(fixture.mounted_runtime),
                    "loading_result_for_host",
                    return_value=object(),
                ) as exact_host,
                patch.object(
                    memory_bound_preparation,
                    "_resolve_memory_retention_dependency_from_settings",
                    side_effect=AssertionError("retention resolution must remain unreachable"),
                ) as resolve_retention,
                patch.object(type(catalog), "prepare_resource_for_challenge") as publish,
            ):
                result = _prepare_bound(fixture)

            self.assertIs(
                result.state,
                SequentialRunInitialChallengePreparationState.UNAVAILABLE,
            )
            self.assertIsNone(result.prepared)
            exact_host.assert_called_once_with(
                app_home=fixture.app_home,
                source_roots=(fixture.source_root.resolve(),),
            )
            resolve_retention.assert_not_called()
            publish.assert_not_called()
            _assert_memory_fence_released(self, fixture)

    def test_both_public_preparations_reject_a_non_vault_before_publication(self) -> None:
        with (
            tempfile.TemporaryDirectory() as temporary,
            sequential_runtime_fixture(
                Path(temporary),
                handler_source=_HANDLER_SOURCE,
                memory_mode="bound",
            ) as fixture,
        ):
            catalog = fixture.mounted_runtime.computer_resources
            live_before = len(catalog._preparations)  # noqa: SLF001
            results = (
                _prepare_bound(fixture, vault=object()),
                _prepare_disabled(fixture, vault=object()),
            )
            self.assertTrue(
                all(
                    result.state is SequentialRunInitialChallengePreparationState.UNAVAILABLE
                    and result.prepared is None
                    for result in results
                )
            )
            self.assertEqual(len(catalog._preparations), live_before)  # noqa: SLF001

    def test_revoked_bound_memory_owner_is_currentness_drift_before_lifecycle(self) -> None:
        with (
            tempfile.TemporaryDirectory() as temporary,
            sequential_runtime_fixture(
                Path(temporary),
                handler_source=_HANDLER_SOURCE,
                memory_mode="bound",
            ) as fixture,
        ):
            prepared = _prepare_bound(fixture).prepared
            self.assertIsNotNone(prepared)
            assert prepared is not None
            prepared_challenge = object.__getattribute__(
                prepared,
                "_PreparedLocalCliSequentialRun__prepared_challenge",
            )
            memory_owner = prepared_challenge.live_currentness.memory_owner
            self.assertIsNotNone(memory_owner)
            assert memory_owner is not None
            memory_owner.revoke()

            with patch(
                "branespace.app.services.agents.runs.sequential.preparation.initial.presenter.open_local_computer_execution_controlling_terminal",
                return_value=_BoundDecisionTerminal(approved=True),
            ):
                denied = present_and_initialize_memory_bound_local_cli_sequential_run(
                    prepared=prepared
                )
            self.assertIs(denied.state, SequentialRunInitialChallengeState.DENIED)
            self.assertIsNone(denied.live_custody)
            self.assertIsNotNone(denied.challenge)
            assert denied.challenge is not None
            self.assertIs(
                denied.challenge.invalidation_code,
                SequentialRunSupervisedChallengeInvalidationCode.MEMORY_OWNER_UNAVAILABLE,
            )
            _assert_memory_fence_released(self, fixture)

    def test_failure_after_memory_preflight_revokes_memory_and_computer_owners(self) -> None:
        with (
            tempfile.TemporaryDirectory() as temporary,
            sequential_runtime_fixture(
                Path(temporary),
                handler_source=_HANDLER_SOURCE,
                memory_mode="bound",
            ) as fixture,
        ):
            catalog = fixture.mounted_runtime.computer_resources
            live_before = len(catalog._preparations)  # noqa: SLF001

            result = _prepare_bound(fixture, computer_allowance=0)

            self.assertIs(
                result.state,
                SequentialRunInitialChallengePreparationState.UNAVAILABLE,
            )
            self.assertIsNone(result.prepared)
            self.assertEqual(len(catalog._preparations), live_before)  # noqa: SLF001
            self.assertTrue(all(not path.exists() for path in fixture.memory_call_logs))
            _assert_memory_fence_released(self, fixture)


_BOUND_MEMORY_FIELDS = (
    "memory_plugin_id",
    "memory_scope_id",
    "memory_scope_digest",
    "memory_recall_provider_id",
    "memory_recall_binding_digest",
    "memory_recall_authority_scope_digest",
    "memory_observe_provider_id",
    "memory_observe_binding_digest",
    "memory_observe_authority_scope_digest",
    "memory_recipient_id",
    "memory_downstream_flow_id",
    "memory_policy_id",
    "memory_limits_id",
    "memory_recall_dependency_id",
    "memory_observe_dependency_id",
)


def _prepare_disabled(
    fixture: SequentialRuntimeFixture,
    *,
    vault: object | None = None,
):
    return prepare_disabled_fixture(
        fixture,
        goal_text=_PRIVATE_GOAL,
        vault=vault,
    )


def _prepare_bound(
    fixture: SequentialRuntimeFixture,
    *,
    memory_observe_provider_id: object = _MEMORY_OBSERVE_PROVIDER_ID,
    computer_allowance: int = 2,
    vault: object | None = None,
):
    return prepare_bound_fixture(
        fixture,
        goal_text=_PRIVATE_GOAL,
        memory_observe_provider_id=memory_observe_provider_id,
        computer_allowance=computer_allowance,
        vault=vault,
    )


def _assert_memory_fence_released(
    test: unittest.TestCase,
    fixture: SequentialRuntimeFixture,
) -> None:
    with patch.object(active_generation_fences, "_LOCK_TIMEOUT_MS", 100):
        fence = active_generation_fences.acquire_memory_active_generation_exclusive_scope_fence(
            app_home=fixture.app_home,
            provider_plugin_id=PROVIDER_ONE_PLUGIN_ID,
            memory_scope_id=_MEMORY_SCOPE_ID,
        )
    test.assertIsNotNone(fence)
    fence.release()


def _lifecycle_counts(app_home: Path) -> tuple[int, int]:
    with closing(connect_existing_database(database_path(app_home))) as connection:
        jobs = connection.execute("SELECT COUNT(*) FROM jobs").fetchone()[0]
        runs = connection.execute("SELECT COUNT(*) FROM runs").fetchone()[0]
    return jobs, runs


if __name__ == "__main__":
    unittest.main()
