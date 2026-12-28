"""Real CLI dispatch using explicitly composed native persistence fixtures.

Only startup provider admission and terminal input are substituted. These cases
do not make the full PostgreSQL startup profile eligible.
"""

import io
import json
import os
import unittest
from contextlib import contextmanager
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import Mock, patch
from uuid import uuid4

from branespace.app.cli import main as cli
from branespace.app.cli.commands.agentic import computer_executions as computer_cli
from branespace.app.cli.sequential import sequential_agent_run_runtime as runtime
from branespace.app.services.agents.runs.core.profile_inspection import (
    AgentRunInspectionDispatchReason,
    AgentRunInspectionProfileKind,
    inspect_agent_run_by_profile,
)
from branespace.app.services.agents.runs.sequential.construction.initial.challenge_presenter import (
    LocalSequentialRunResponseConstructionInitialChallengePresenter,
)
from branespace.app.services.agents.runs.sequential.inspection.events import (
    SelectedSequentialEventReader,
)
from branespace.app.services.agents.runs.sequential.inspection.selected import (
    SelectedSequentialInspectionReader,
)
from branespace.app.services.agents.runs.sequential.preparation.initial.presenter import (
    LocalSequentialRunInitialChallengePresenter,
)
from branespace.app.services.extensions.management.lifecycle.commands import (
    activate_plugin,
    enable_plugin,
    install_plugin,
)
from branespace.app.services.extensions.runtime.loading import runtime_loading
from branespace.bootstrap.home.paths import ensure_home
from branespace.kernel.domain.agents.runs.agent_run_primitives import AGENT_RUN_JOB_TYPE
from branespace.kernel.domain.extensions.runtime import JobState, RunState
from branespace.kernel.domain.governance.permissions import RiskClass
from branespace.kernel.domain.models.model_inference_authority import ModelInferenceAuthorityScope
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable
from branespace.kernel.ports.agents.conversation_storage import ConversationStorageError
from branespace.kernel.services.permissions.scoped_grants import ScopedPermissionGrantService
from tests.integration.substrate.persistence import test_runtime_storage as runtime_fixture
from tests.support.agents.sequential.runtime import (
    AGENT_PLUGIN_ID,
    COMPUTER_PLUGIN_ID,
    RESPONSE_CONSTRUCTION_PLUGIN_ID,
    RESPONSE_CONSTRUCTION_PROVIDER_ID,
    _copy_contract_stewards,
    _copy_response_construction_provider,
    _write_agent_plugin,
    _write_computer_plugin,
)
from tests.support.memory.operations.operation_plan_dependencies import (
    MODEL_INFER_PROVIDER_ID,
    MODEL_PROVIDER_PLUGIN_ID,
    RETENTION_MODEL_ID,
    _write_model_provider,
)
from tests.support.models.embedding_provider import _copy_contract_steward
from tests.system.agents.runs.response_construction.test_cli_runtime import (
    _BinaryStdout,
    _cli_arguments,
)

_RESPONSE = "before https://private.example/selected-cli-canary after"


def _selected_storage(provider):
    return SimpleNamespace(
        conversation_storage=lambda: provider,
        native_statistics_repository=lambda: None,
        memory_native_vector_layouts=lambda: None,
        close=Mock(),
    )


class SelectedCliContract:
    def arrange(self):
        self.home = self.home.resolve()
        ensure_home(self.home)
        self.source_root = self.home / "fixture-plugins"
        self.model_log = self.home / "model-calls.log"
        _copy_contract_steward(self.source_root)
        _copy_contract_stewards(self.source_root)
        _copy_response_construction_provider(self.source_root)
        _write_model_provider(self.source_root, model_call_log=self.model_log)
        _write_agent_plugin(
            self.source_root,
            handler_source=(
                "def handle(request, context):\n"
                "    base = context.seal_base_blocks(tuple(request['goal']))\n"
                "    context.invoke_bound_model_inference(layout=base, generation={})\n"
                "    return {'schema_version': 1, 'output': "
                f"[{{'type': 'text', 'text': {_RESPONSE!r}}}]}}\n"
            ),
            handler_name="handle",
        )
        _write_computer_plugin(
            self.source_root,
            response_payload={"schema_version": 1, "outcome": "launch_failed"},
        )
        for plugin_id in (
            "ai.branespace.core.agent_runtime",
            "ai.branespace.core.computer_resources",
            MODEL_PROVIDER_PLUGIN_ID,
            COMPUTER_PLUGIN_ID,
            AGENT_PLUGIN_ID,
            RESPONSE_CONSTRUCTION_PLUGIN_ID,
        ):
            for command in (install_plugin, enable_plugin, activate_plugin):
                command(
                    home=self.home,
                    plugin_id=plugin_id,
                    plugin_source_roots=(self.source_root,),
                    storage_provider=self.provider,
                    command_origin="local.cli",
                )
        authority = ModelInferenceAuthorityScope.from_parts(
            provider_id=MODEL_INFER_PROVIDER_ID,
            provider_plugin_id=MODEL_PROVIDER_PLUGIN_ID,
            provider_class="deterministic_test",
            model_id=RETENTION_MODEL_ID,
            data_egress_class="none",
            connection_type_id=None,
        )
        with self.provider.session() as storage:
            ScopedPermissionGrantService(
                grants=storage.scoped_permissions,
                events=storage.events,
                transactions=storage.transactions,
            ).grant(
                caller_plugin_id=AGENT_PLUGIN_ID,
                capability_name="model.infer",
                risk_class=RiskClass.HIGH,
                authority_scope_schema_id=authority.schema_id,
                authority_scope=authority.payload,
                authority_scope_digest=authority.digest,
                actor_id="test-user",
            )

    def invoke(self, *, constructed=False, operator=False, approved=True):
        output = _BinaryStdout()
        errors = io.StringIO()
        selected = _selected_storage(self.provider)
        arguments = _cli_arguments(self.home, self.source_root)
        if constructed:
            arguments.append("--response-construction")
        if operator:
            arguments.extend(("--response-operator-provider-id", RESPONSE_CONSTRUCTION_PROVIDER_ID))
        with (
            patch.object(cli, "select_core_storage", return_value=selected),
            patch.object(runtime_loading, "select_core_storage", return_value=selected),
            patch.object(runtime, "_select_current_generation_resource", return_value=0),
            patch.object(computer_cli, "_select_current_generation_resource", return_value=0),
            patch.object(
                LocalSequentialRunInitialChallengePresenter, "present", return_value=approved
            ),
            patch.object(
                LocalSequentialRunResponseConstructionInitialChallengePresenter,
                "present",
                return_value=approved,
            ),
            patch("sys.stdin", SimpleNamespace(buffer=io.BytesIO(b"selected CLI request"))),
            patch("sys.stdout", output),
            patch("sys.stderr", errors),
        ):
            code = cli.main(arguments)
        selected.close.assert_called_once_with()
        raw = output.buffer.getvalue().decode() if constructed else output.text.getvalue()
        self.assertEqual(errors.getvalue(), "", errors.getvalue())
        result = json.loads(raw)
        if constructed:
            self.assertEqual(output.text.getvalue(), "")
            self.assertEqual((output.buffer.write_calls, output.buffer.flush_calls), (1, 1))
        return code, result

    def assert_completed(self, result):
        with self.reopen().session(readonly=True) as storage, storage.read_snapshot():
            job = storage.runtime.get_job(result["job_id"])
            run = storage.runtime.get_run(result["run_id"])
            events = storage.events.list_events()
            moves = storage.runtime.list_moves_for_run(run.id)
        self.assertIs(job.state, JobState.COMPLETED)
        self.assertIs(run.state, RunState.COMPLETED)
        self.assertNotIn("selected-cli-canary", repr(events))
        self.assertEqual(len(moves), 1)
        self.assertEqual(len(self.model_log.read_text().splitlines()), 1)

    def test_standard_cli_releases_after_selected_terminal_inspection(self):
        self.arrange()
        code, result = self.invoke()
        self.assertEqual((code, result["state"]), (0, "succeeded"))
        self.assertEqual(result["response"]["output"], [{"type": "text", "text": _RESPONSE}])
        self.assert_completed(result)

    def test_standalone_cli_inspection_reads_selected_facts_without_resuming(self):
        self.arrange()
        code, result = self.invoke()
        self.assertEqual((code, result["state"]), (0, "succeeded"))
        provider = self.reopen()
        with provider.session(readonly=True) as storage, storage.read_snapshot():
            before = storage.events.list_events()
        output, errors = io.StringIO(), io.StringIO()
        selected = _selected_storage(provider)
        with (
            patch.object(cli, "select_core_storage", return_value=selected),
            patch("sys.stdout", output),
            patch("sys.stderr", errors),
        ):
            inspected_code = cli.main(
                [
                    "agent-runs",
                    "inspect",
                    result["job_id"],
                    "--home",
                    str(self.home),
                    "--page-limit",
                    "1",
                ]
            )
        selected.close.assert_called_once_with()
        self.assertEqual((inspected_code, errors.getvalue()), (0, ""), output.getvalue())
        inspected = json.loads(output.getvalue())
        self.assertEqual(inspected["classification"], "completed")
        self.assertEqual(inspected["record"]["job_id"], result["job_id"])
        self.assertEqual(inspected["record"]["move_page"]["page_limit"], 1)
        self.assertNotIn("selected-cli-canary", output.getvalue())
        with provider.session(readonly=True) as storage, storage.read_snapshot():
            self.assertEqual(storage.events.list_events(), before)
        self.assertEqual(len(self.model_log.read_text().splitlines()), 1)

    def test_constructed_cli_releases_once_after_selected_terminal_inspection(self):
        self.arrange()
        code, result = self.invoke(constructed=True)
        self.assertEqual((code, result["state"]), (0, "succeeded"))
        self.assertEqual(result["disclosure"]["blocks"], [{"type": "text", "text": _RESPONSE}])
        self.assert_completed(result)

    def test_constructed_cli_applies_the_selected_operator(self):
        self.arrange()
        code, result = self.invoke(constructed=True, operator=True)
        self.assertEqual((code, result["state"]), (0, "succeeded"))
        self.assertEqual(
            result["disclosure"]["blocks"],
            [{"type": "text", "text": "before [link removed] after"}],
        )
        self.assert_completed(result)

    def test_declined_cli_construction_creates_no_run_or_disclosure(self):
        self.arrange()
        code, result = self.invoke(constructed=True, approved=False)
        self.assertEqual((code, result["state"]), (1, "approval_denied"))
        self.assertIsNone(result.get("disclosure"))
        with self.reopen().session(readonly=True) as storage, storage.read_snapshot():
            self.assertFalse(storage.runtime.list_jobs())
        self.assertFalse(self.model_log.exists())

    def test_profile_discriminator_rejects_nontext_values_without_disclosure(self):
        for value in ([], {}, 1, None):
            with self.subTest(value=value):
                with self.provider.session() as storage, storage.transaction():
                    job = storage.runtime.create_job(
                        job_type=AGENT_RUN_JOB_TYPE,
                        payload={"execution_profile": value, "private": _RESPONSE},
                    )
                result = inspect_agent_run_by_profile(
                    self.home, job.id, storage_provider=self.provider
                )
                self.assertIs(result.profile_kind, AgentRunInspectionProfileKind.INVALID)
                self.assertIs(result.reason_code, AgentRunInspectionDispatchReason.PROFILE_INVALID)
                self.assertIsNone(result.legacy_inspection)
                self.assertIsNone(result.sequential_inspection)
                self.assertNotIn("selected-cli-canary", repr(result))

    def test_discriminator_history_binds_the_second_inspection_read(self):
        self.arrange()
        code, invocation = self.invoke()
        self.assertEqual(code, 0)
        other = type(self)(methodName="runTest")
        other.addCleanup = self.addCleanup
        other.setUp()
        providers = (self.provider, other.provider)

        class ChangedStore:
            opens = 0

            @contextmanager
            def session(self, *, readonly=False):
                selected = providers[min(self.opens, 1)]
                self.opens += 1
                with selected.session(readonly=readonly) as storage:
                    yield storage

        changed = ChangedStore()
        result = inspect_agent_run_by_profile(
            self.home, invocation["job_id"], storage_provider=changed
        )
        self.assertEqual(changed.opens, 2)
        self.assertIs(result.profile_kind, AgentRunInspectionProfileKind.SEQUENTIAL)
        self.assertEqual(result.sequential_inspection.classification, "unavailable")
        self.assertIsNone(result.sequential_inspection.record)
        self.assertEqual(len(self.model_log.read_text().splitlines()), 1)

    def test_missing_job_and_unavailable_provider_remain_content_free(self):
        result = inspect_agent_run_by_profile(
            self.home, str(uuid4()), storage_provider=self.provider
        )
        self.assertIs(result.profile_kind, AgentRunInspectionProfileKind.LEGACY)
        self.assertEqual(result.legacy_inspection.inspection_state, "invalid")
        self.assertIsNone(result.legacy_inspection.run_id)

        def unavailable(**kwargs):
            raise RuntimeError(_RESPONSE)

        result = inspect_agent_run_by_profile(
            self.home, str(uuid4()), storage_provider=SimpleNamespace(session=unavailable)
        )
        self.assertIs(result.profile_kind, AgentRunInspectionProfileKind.UNAVAILABLE)
        self.assertIsNone(result.legacy_inspection)
        self.assertIsNone(result.sequential_inspection)
        self.assertNotIn("selected-cli-canary", repr(result))

    def test_lost_final_readback_withholds_output_without_repeating_the_model(self):
        self.arrange()
        with patch.object(
            SelectedSequentialInspectionReader,
            "read_sequential_inspection_snapshot",
            side_effect=RuntimeError("synthetic readback unavailable"),
        ):
            code, result = self.invoke()
        self.assertEqual((code, result["state"]), (1, "outcome_unknown"))
        self.assertIsNone(result["response"])
        self.assertNotIn("selected-cli-canary", repr(result))
        with self.reopen().session(readonly=True) as storage, storage.read_snapshot():
            jobs = storage.runtime.list_jobs()
            self.assertEqual(len(jobs), 1)
            self.assertIs(jobs[0].state, JobState.COMPLETED)
        self.assertEqual(len(self.model_log.read_text().splitlines()), 1)

    def test_callback_reader_sees_new_commits_and_rejects_foreign_history(self):
        with self.provider.session(readonly=True) as storage, storage.read_snapshot():
            history = storage.history.require_current(None)
        reader = SelectedSequentialEventReader(
            storage_provider=self.provider, expected_history=history
        )
        self.assertEqual(reader.list_events_by_type(event_types=("test.cli.callback",)), ())
        with self.provider.session() as storage, storage.transaction() as scope:
            storage.require_participants(scope)
            event = storage.events.append(
                event_type="test.cli.callback", actor_id=None, source="test", payload={}
            )
        self.assertEqual(reader.get_event(event.id), event)
        self.assertEqual(reader.list_events_by_type(event_types=("test.cli.callback",)), (event,))
        foreign = replace(history, identity=replace(history.identity, store_id=str(uuid4())))
        rejected = SelectedSequentialEventReader(
            storage_provider=self.provider, expected_history=foreign
        )
        with self.assertRaises((CoreStorageUnavailable, ConversationStorageError)):
            rejected.get_event(event.id)


class SQLiteSelectedCliTests(SelectedCliContract, unittest.TestCase):
    setUp = runtime_fixture.SQLiteRuntimeStorageTests.setUp
    reopen = runtime_fixture.SQLiteRuntimeStorageTests.reopen


@unittest.skipUnless(
    os.environ.get("BRANESPACE_TEST_POSTGRES_ENV"), "disposable PostgreSQL required"
)
class PostgreSQLSelectedCliTests(SelectedCliContract, unittest.TestCase):
    setUp = runtime_fixture.PostgreSQLRuntimeStorageTests.setUp
    reopen = runtime_fixture.PostgreSQLRuntimeStorageTests.reopen
