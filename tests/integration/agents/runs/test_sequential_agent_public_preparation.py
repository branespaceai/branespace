from __future__ import annotations

import copy
import pickle
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from branespace.app.services.agent_runs.sequential.initial_challenge import (
    SequentialRunInitialChallengePreparationState,
    SequentialRunInitialChallengeState,
)
from branespace.app.services.agent_runs.sequential.preparation import (
    prepare_memory_disabled_local_cli_sequential_run,
    present_and_initialize_memory_disabled_local_cli_sequential_run,
)
from branespace.app.services.agent_runs.sequential.preparation_results import (
    LocalCliSequentialRunPreparationReason,
    PreparedLocalCliSequentialRun,
)
from branespace.data_layer.sqlite.database.manager import (
    connect_existing_database,
    database_path,
)
from branespace.data_layer.sqlite.plugin_settings.store import SQLitePluginSettingsStore
from branespace.data_layer.sqlite.runtime.store import SQLiteRuntimeStore
from branespace.kernel.domain.agents.sequential_session_metadata import (
    validate_sequential_agent_run_job_metadata,
)
from tests.support.agents.sequential_runtime import (
    AGENT_PLUGIN_ID,
    AGENT_PROVIDER_ID,
    AGENT_VERSION,
    SequentialRuntimeFixture,
    sequential_runtime_fixture,
)
from tests.support.memory.operation_plan_dependencies import (
    MODEL_INFER_PROVIDER_ID,
    RETENTION_MODEL_ID,
)

_PRIVATE_GOAL = "public-preparation-private-goal-860d1cf2"
_HANDLER_SOURCE = (
    "def handle(request, context):\n"
    "    return {'schema_version': 1, 'output': "
    "[{'type': 'text', 'text': request['goal'][0]['text']}]}\n"
)


class _DecisionTerminal:
    def __init__(self, *, approved: bool) -> None:
        self._approved = approved

    def __enter__(self) -> _DecisionTerminal:
        return self

    def __exit__(self, *_values: object) -> None:
        return None

    def present_and_confirm_prepared(
        self,
        *,
        display_bytes: bytes,
        expected_phrase: bytes,
    ) -> bool:
        if b"Memory: disabled" not in display_bytes or not expected_phrase.startswith(b"run "):
            raise AssertionError("Memory-disabled initial Run plan was not presented exactly")
        return self._approved


class SequentialAgentPublicPreparationTests(unittest.TestCase):
    def test_preparation_seals_explicit_disabled_profile_and_denial_consumes_owner(
        self,
    ) -> None:
        with (
            tempfile.TemporaryDirectory() as temporary,
            sequential_runtime_fixture(
                Path(temporary),
                handler_source=_HANDLER_SOURCE,
                goal_text=_PRIVATE_GOAL,
            ) as fixture,
        ):
            result = _prepare(fixture)

            self.assertIs(result.state, SequentialRunInitialChallengePreparationState.PREPARED)
            self.assertIs(result.reason, LocalCliSequentialRunPreparationReason.PREPARED)
            self.assertIs(type(result.prepared), PreparedLocalCliSequentialRun)
            assert result.prepared is not None
            plan = result.prepared.prepare_result.plan.payload
            request = result.prepared.prepare_result.challenge_packet.prepare_request.payload
            self.assertEqual(plan["agent_provider_id"], AGENT_PROVIDER_ID)
            self.assertEqual(plan["model_provider_id"], MODEL_INFER_PROVIDER_ID)
            self.assertEqual(plan["model_id"], RETENTION_MODEL_ID)
            self.assertEqual(plan["command_origin"], "local.cli")
            self.assertEqual(plan["memory_mode"], "disabled")
            self.assertIsNone(plan["memory_plugin_id"])
            self.assertIsNone(plan["memory_recall_provider_id"])
            self.assertIsNone(plan["memory_observe_provider_id"])
            self.assertIsNone(plan["memory_scope_id"])
            self.assertEqual(plan["computer_cwd"], "/tmp")
            self.assertEqual(plan["computer_allowance"], 2)
            self.assertEqual(plan["delegation_lifetime_seconds"], 60)
            self.assertEqual(plan["request"], request["request"])
            self.assertNotIn(_PRIVATE_GOAL, repr(result))
            self.assertNotIn(_PRIVATE_GOAL, repr(result.prepared))
            self.assertFalse(hasattr(result.prepared, "to_transport_payload"))
            with self.assertRaises(TypeError):
                copy.copy(result.prepared)
            with self.assertRaises(TypeError):
                pickle.dumps(result.prepared)
            with ThreadPoolExecutor(max_workers=1) as executor:
                wrong_thread = executor.submit(lambda: result.prepared.prepare_result)
                with self.assertRaises(RuntimeError):
                    wrong_thread.result()

            with patch(
                "branespace.app.services.agent_runs.sequential.initial_challenge_presenter."
                "open_local_computer_execution_controlling_terminal",
                return_value=_DecisionTerminal(approved=False),
            ):
                denied = present_and_initialize_memory_disabled_local_cli_sequential_run(
                    prepared=result.prepared
                )
            self.assertIs(denied.state, SequentialRunInitialChallengeState.DENIED)
            self.assertIsNone(denied.live_custody)
            with self.assertRaises(RuntimeError):
                present_and_initialize_memory_disabled_local_cli_sequential_run(
                    prepared=result.prepared
                )

    def test_approved_preparation_initializes_exact_memory_disabled_job(self) -> None:
        with (
            tempfile.TemporaryDirectory() as temporary,
            sequential_runtime_fixture(
                Path(temporary),
                handler_source=_HANDLER_SOURCE,
                goal_text=_PRIVATE_GOAL,
            ) as fixture,
        ):
            prepared = _prepare(fixture).prepared
            assert prepared is not None
            with patch(
                "branespace.app.services.agent_runs.sequential.initial_challenge_presenter."
                "open_local_computer_execution_controlling_terminal",
                return_value=_DecisionTerminal(approved=True),
            ):
                initialized = present_and_initialize_memory_disabled_local_cli_sequential_run(
                    prepared=prepared
                )
            self.assertIs(initialized.state, SequentialRunInitialChallengeState.INITIALIZED)
            self.assertIsNotNone(initialized.live_custody)
            self.assertIsNotNone(initialized.challenge)
            assert initialized.challenge is not None
            with closing(connect_existing_database(database_path(fixture.app_home))) as connection:
                job = SQLiteRuntimeStore(connection).get_job(
                    initialized.challenge.payload["job_id"]
                )
            self.assertIsNotNone(job)
            assert job is not None
            metadata = validate_sequential_agent_run_job_metadata(job.payload)
            binding = metadata["binding"]
            self.assertEqual(binding["memory_mode"], "disabled")
            self.assertTrue(
                all(
                    binding[field_name] is None
                    for field_name in (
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
                )
            )
            self.assertNotIn(_PRIVATE_GOAL, repr(job.payload))
            assert initialized.live_custody is not None
            initialized.live_custody._revoke_before_worker_launch()

    def test_settings_drift_is_denied_before_session_initialization(self) -> None:
        with (
            tempfile.TemporaryDirectory() as temporary,
            sequential_runtime_fixture(
                Path(temporary),
                handler_source=_HANDLER_SOURCE,
                goal_text=_PRIVATE_GOAL,
            ) as fixture,
        ):
            prepared = _prepare(fixture).prepared
            assert prepared is not None
            with closing(connect_existing_database(database_path(fixture.app_home))) as connection:
                SQLitePluginSettingsStore(connection).upsert(
                    plugin_id=AGENT_PLUGIN_ID,
                    plugin_version=AGENT_VERSION,
                    manifest_digest=_agent_manifest_digest(fixture),
                    revision="settings-r2",
                    settings={"mode": "changed"},
                )
                connection.commit()
            with patch(
                "branespace.app.services.agent_runs.sequential.initial_challenge_presenter."
                "open_local_computer_execution_controlling_terminal",
                return_value=_DecisionTerminal(approved=True),
            ):
                denied = present_and_initialize_memory_disabled_local_cli_sequential_run(
                    prepared=prepared
                )
            self.assertIs(denied.state, SequentialRunInitialChallengeState.DENIED)
            self.assertIsNone(denied.live_custody)

    def test_unknown_agent_selection_returns_only_sanitized_unavailable(self) -> None:
        with (
            tempfile.TemporaryDirectory() as temporary,
            sequential_runtime_fixture(
                Path(temporary),
                handler_source=_HANDLER_SOURCE,
                goal_text=_PRIVATE_GOAL,
            ) as fixture,
        ):
            result = _prepare(fixture, agent_provider_id="agent.provider.missing")
            self.assertIs(
                result.state,
                SequentialRunInitialChallengePreparationState.UNAVAILABLE,
            )
            self.assertIs(
                result.reason,
                LocalCliSequentialRunPreparationReason.UNAVAILABLE,
            )
            self.assertIsNone(result.prepared)
            self.assertNotIn("agent.provider.missing", repr(result))

    def test_invalid_allowance_revokes_raw_catalog_preparation(self) -> None:
        with (
            tempfile.TemporaryDirectory() as temporary,
            sequential_runtime_fixture(
                Path(temporary),
                handler_source=_HANDLER_SOURCE,
                goal_text=_PRIVATE_GOAL,
            ) as fixture,
        ):
            catalog = fixture.mounted_runtime.computer_resources
            live_before = len(catalog._preparations)  # noqa: SLF001

            result = _prepare(fixture, computer_allowance=0)

            self.assertIs(
                result.state,
                SequentialRunInitialChallengePreparationState.UNAVAILABLE,
            )
            self.assertIsNone(result.prepared)
            self.assertEqual(len(catalog._preparations), live_before)  # noqa: SLF001


def _prepare(
    fixture: SequentialRuntimeFixture,
    *,
    agent_provider_id: str = AGENT_PROVIDER_ID,
    computer_allowance: int = 2,
):
    return prepare_memory_disabled_local_cli_sequential_run(
        home=fixture.app_home,
        plugin_source_roots=(fixture.source_root,),
        mounted_runtime=fixture.mounted_runtime,
        runtime_scope=fixture.runtime_scope,
        agent_provider_id=agent_provider_id,
        model_provider_id=MODEL_INFER_PROVIDER_ID,
        model_id=RETENTION_MODEL_ID,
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


def _agent_manifest_digest(fixture: SequentialRuntimeFixture) -> str:
    return next(
        activation.manifest_digest
        for activation in fixture.mounted_runtime.loading_result.activated_manifest_digests
        if activation.plugin_id == AGENT_PLUGIN_ID
    )


if __name__ == "__main__":
    unittest.main()
