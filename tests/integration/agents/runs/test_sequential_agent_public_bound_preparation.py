from __future__ import annotations

import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from branespace.app.services.agent_runs.sequential.initial_challenge import (
    SequentialRunInitialChallengePreparationState,
    SequentialRunInitialChallengeState,
)
from branespace.app.services.agent_runs.sequential.preparation import (
    prepare_memory_bound_local_cli_sequential_run,
    present_and_initialize_memory_bound_local_cli_sequential_run,
    present_and_initialize_memory_disabled_local_cli_sequential_run,
)
from branespace.data_layer.sqlite.database.manager import (
    connect_existing_database,
    database_path,
)
from branespace.data_layer.sqlite.plugins import active_generation_fences
from branespace.data_layer.sqlite.runtime.store import SQLiteRuntimeStore
from branespace.kernel.domain.agents.sequential_run_challenges import (
    SequentialRunSupervisedChallengeInvalidationCode,
)
from branespace.kernel.domain.agents.sequential_session_metadata import (
    validate_sequential_agent_run_job_metadata,
)
from tests.support.agents.sequential_runtime import (
    AGENT_PROVIDER_ID,
    SequentialRuntimeFixture,
    sequential_runtime_fixture,
)
from tests.support.memory.operation_plan_dependencies import (
    MODEL_INFER_PROVIDER_ID,
    RETENTION_MODEL_ID,
)
from tests.support.memory.operation_plans import (
    PROVIDER_ONE_PLUGIN_ID,
    _provider_id,
)

_PRIVATE_GOAL = "public-bound-preparation-private-goal-fdb3b2aa"
_MEMORY_SCOPE_ID = "fixture.memory.scope.sequential.v1"
_MEMORY_RECALL_PROVIDER_ID = _provider_id(1, "recall")
_MEMORY_OBSERVE_PROVIDER_ID = _provider_id(1, "observe")
_HANDLER_SOURCE = (
    "def handle(request, context):\n"
    "    return {'schema_version': 1, 'output': "
    "[{'type': 'text', 'text': request['goal'][0]['text']}]}\n"
)


class _BoundDecisionTerminal:
    def __init__(self, *, approved: bool) -> None:
        self._approved = approved

    def __enter__(self) -> _BoundDecisionTerminal:
        return self

    def __exit__(self, *_values: object) -> None:
        return None

    def present_and_confirm_prepared(
        self,
        *,
        display_bytes: bytes,
        expected_phrase: bytes,
    ) -> bool:
        if b"Memory: bound" not in display_bytes or not expected_phrase.startswith(b"run "):
            raise AssertionError("bound-Memory initial Run plan was not presented exactly")
        return self._approved


class SequentialAgentPublicBoundPreparationTests(unittest.TestCase):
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
                "branespace.app.services.agent_runs.sequential.initial_challenge_presenter."
                "open_local_computer_execution_controlling_terminal",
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
            _assert_memory_fence_released(self, fixture)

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
                "branespace.app.services.agent_runs.sequential.initial_challenge_presenter."
                "open_local_computer_execution_controlling_terminal",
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


def _prepare_bound(
    fixture: SequentialRuntimeFixture,
    *,
    memory_observe_provider_id: object = _MEMORY_OBSERVE_PROVIDER_ID,
    computer_allowance: int = 2,
):
    return prepare_memory_bound_local_cli_sequential_run(
        home=fixture.app_home,
        plugin_source_roots=(fixture.source_root,),
        mounted_runtime=fixture.mounted_runtime,
        runtime_scope=fixture.runtime_scope,
        agent_provider_id=AGENT_PROVIDER_ID,
        model_provider_id=MODEL_INFER_PROVIDER_ID,
        model_id=RETENTION_MODEL_ID,
        memory_recall_provider_id=_MEMORY_RECALL_PROVIDER_ID,
        memory_observe_provider_id=memory_observe_provider_id,
        memory_scope_id=_MEMORY_SCOPE_ID,
        resource_reference=fixture.binding.computer_binding["resource_reference"],
        computer_cwd="/tmp",
        computer_predicates=(
            {
                "schema_id": "computer.execute.predicate.run_delegated.v1",
                "schema_version": 1,
                "predicate_ordinal": 1,
                "approval_requirement": "run_delegated",
                "predicate_kind": "exact_executable",
                "executable": "/bin/printf",
            },
        ),
        computer_allowance=computer_allowance,
        delegation_lifetime_seconds=60,
        request_payload={
            "schema_version": 1,
            "goal": [{"type": "text", "text": _PRIVATE_GOAL}],
        },
    )


def _assert_memory_fence_released(
    test: unittest.TestCase,
    fixture: SequentialRuntimeFixture,
) -> None:
    with patch.object(active_generation_fences, "_BUSY_TIMEOUT_MS", 100):
        fence = active_generation_fences.acquire_memory_active_generation_exclusive_scope_fence(
            app_home=fixture.app_home,
            provider_plugin_id=PROVIDER_ONE_PLUGIN_ID,
            memory_scope_id=_MEMORY_SCOPE_ID,
        )
    test.assertIsNotNone(fence)
    fence.release()


if __name__ == "__main__":
    unittest.main()
