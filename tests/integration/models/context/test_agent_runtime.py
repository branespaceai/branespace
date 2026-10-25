"""The public Agent launch consumes the same registered compaction boundary."""

import json
import unittest
from unittest.mock import patch
from uuid import uuid4

from branespace.app.services.agents.runs.function_tools.preparation import owner as owners
from branespace.app.services.agents.runs.sequential.execution.foreground.activity import (
    _bind_sequential_agent_activity_sink,
)
from branespace.app.services.agents.sessions.context import function_tool_context
from branespace.app.services.agents.sessions.lifecycle.submission import (
    submit_function_tool_cli_turn,
)
from branespace.app.services.agents.sessions.runtime.function_tool_execution import (
    execute_function_tool_cli_turn,
)
from branespace.app.services.models.context import composition
from branespace.kernel.domain.model_context.persistence import (
    CONTEXT_GENERATION_PUBLISHED,
    CONTEXT_GENERATION_USED,
    CONTEXT_TOOL_SOURCE_RECORDED,
)
from tests.integration.agents.function_tool_preparation.storage import fixture, test_profile
from tests.integration.agents.function_tools.profiles import test_tool_options as options
from tests.integration.agents.function_tools.storage import test_launch
from tests.integration.agents.function_tools.storage.test_currentness import SelectedWorkerFixture
from tests.integration.models.context.agent_fixture import (
    with_context_install,
    with_context_profile,
)


class AgentContextRuntimeTests(SelectedWorkerFixture, unittest.TestCase):
    reopen = test_profile.SQLiteProfileTests.reopen
    consume = test_launch.SelectedLaunchContract.consume
    launch = test_launch.SelectedLaunchContract.launch

    def test_revoked_compaction_grant_cannot_publish_a_summary(self):
        from branespace.app.services.models.context.journal import ContextJournal
        from branespace.kernel.services.permissions.scoped_grants import (
            ScopedPermissionGrantService,
        )

        self.assertEqual(execute_function_tool_cli_turn(self.consume()).state.value, "completed")
        original_publish = ContextJournal.publish
        revoked = []

        def publish_after_revocation(journal, units, derivations, *args, **kwargs):
            if not derivations:
                return original_publish(journal, units, derivations, *args, **kwargs)
            original_current = journal._current
            compactor = original_current.__self__

            def check_then_revoke():
                original_current()
                with compactor.storage.session() as session:
                    revoked.append(
                        ScopedPermissionGrantService(
                            grants=session.scoped_permissions,
                            events=session.events,
                            transactions=session.transactions,
                        ).revoke(
                            caller_plugin_id=compactor.caller,
                            capability_name="context.compact",
                            risk_class="high",
                            authority_scope_schema_id=compactor.authority.schema_id,
                            authority_scope_digest=compactor.authority.digest,
                            actor_id="fixture",
                        )
                    )

            journal._current = check_then_revoke
            try:
                return original_publish(journal, units, derivations, *args, **kwargs)
            finally:
                journal._current = original_current

        with patch.object(ContextJournal, "publish", publish_after_revocation):
            second = execute_function_tool_cli_turn(self.consume())
        self.assertEqual(second.state.value, "failed")
        self.assertEqual(len(revoked), 1)
        self.assertEqual(len(self.source.requests()), 1)
        with self.reopen().session(readonly=True) as session, session.read_snapshot():
            publications = session.events.list_events_by_type(
                event_types=(CONTEXT_GENERATION_PUBLISHED,)
            )
        self.assertEqual([item.payload["summary_count"] for item in publications], [0])

    def setUp(self):
        worker = test_launch.worker_fixture.WORKER_SOURCE.replace(
            "layout=base,", "layout=(*context.conversation_history_handles, *base),"
        )
        case = fixture.test_preparation.FunctionToolProfilePreparationTests
        with (
            patch.object(options, "_install", with_context_install(options._install)),
            patch.object(case, "harness", with_context_profile(case.harness)),
            patch.object(test_launch.worker_fixture, "WORKER_SOURCE", worker),
        ):
            self.setup_worker(test_profile.SQLiteProfileTests.setUp)
        self.failures = []
        prepare = composition.prepare_conversation_request

        def observe(**kwargs):
            try:
                return prepare(**kwargs)
            except Exception as error:
                self.failures.append(repr(error))
                raise

        self.enterContext(patch.object(composition, "prepare_conversation_request", observe))
        classify = function_tool_context._context_failure

        def context_failure(error):
            import traceback

            self.failures.append("".join(traceback.format_exception(error)))
            return classify(error)

        self.enterContext(patch.object(function_tool_context, "_context_failure", context_failure))

    def prepare_owner(self):
        if not hasattr(self, "intake"):
            self.arrange_intake()
        else:
            self.grant_owner = self.authority()
            self.profile, self.computer = self.grant_owner._profile, self.grant_owner._computer
            self.intake["profile"] = self.profile
        self.intake.update(text_blocks=("A" * 1500,), idempotency_key=str(uuid4()))
        _, self.turn = submit_function_tool_cli_turn(**self.intake)
        try:
            self.prepared = self.prepare_context()
        except Exception:
            self.fail(str(self.failures))
        owner = owners.prepare_function_tool_cli_initial_run(self.prepared)
        self.addCleanup(owner.close)
        return owner

    def test_real_worker_publishes_and_uses_exact_context_generation(self):
        result = self.launch()
        self.assertEqual(result.state, "succeeded", (result.reason_code, self.failures))
        with self.reopen().session(readonly=True) as reader, reader.read_snapshot():
            published = reader.events.list_events_by_type(
                event_types=(CONTEXT_GENERATION_PUBLISHED,)
            )
            used = reader.events.list_events_by_type(event_types=(CONTEXT_GENERATION_USED,))
            self.assertEqual(len(published), 1)
            self.assertEqual(len(used), 1)
            self.assertEqual(
                used[0].payload["generation_id"], published[0].payload["generation_id"]
            )
        self.assertEqual(len(self.source.requests()), 1)

    def test_two_agent_turns_compact_history_and_keep_canonical_messages(self):
        progress = []
        for _ in range(2):
            turn = execute_function_tool_cli_turn(
                self.consume(),
                activity_sink=_bind_sequential_agent_activity_sink(
                    lambda kind, payload: progress.append((kind, payload))
                ),
            )
            self.assertEqual(turn.state.value, "completed", (turn.reason_code, self.failures))
        with self.reopen().session(readonly=True) as reader, reader.read_snapshot():
            published = reader.events.list_events_by_type(
                event_types=(CONTEXT_GENERATION_PUBLISHED,)
            )
            used = reader.events.list_events_by_type(event_types=(CONTEXT_GENERATION_USED,))
            self.assertEqual([event.payload["summary_count"] for event in published], [0, 1])
            self.assertEqual(len(used), 2)
        self.assertEqual(len(self.source.requests()), 2)
        self.assertIn(
            "compacting",
            [payload["phase"] for kind, payload in progress if kind == "context_compaction"],
        )
        restored = self.sessions.get_turn(session_id=turn.conversation_id, turn_id=turn.turn_id)
        self.assertEqual(restored.context_compaction["progress"]["phase"], "completed")
        self.assertNotIn("Facts.", str(restored.context_compaction))

    def test_settled_tool_exchange_is_compacted_without_replaying_the_tool(self):
        self.set_tool_sequence()
        with patch(
            "branespace.app.services.agents.runs.function_tools.execution.cli_presenter._confirm_exact_cli_review",
            return_value=True,
        ):
            turn = execute_function_tool_cli_turn(self.consume())
        self.assertEqual(turn.state.value, "completed", (turn.reason_code, self.failures))
        with self.reopen().session(readonly=True) as reader, reader.read_snapshot():
            published = reader.events.list_events_by_type(
                event_types=(CONTEXT_GENERATION_PUBLISHED,)
            )
            retained = reader.events.list_events_by_type(
                event_types=(CONTEXT_TOOL_SOURCE_RECORDED,)
            )
            self.assertEqual([event.payload["summary_count"] for event in published], [0, 1])
            self.assertEqual(len(retained), 1)
            moves = reader.runtime.list_moves_for_run(turn.run_id)
            self.assertEqual(
                sum(move.move_type == "agent.run.tool_invocation.v1" for move in moves), 1
            )
        requests = self.source.requests()
        self.assertEqual(len(requests), 2)
        self.assertEqual(requests[-1]["tool_exchange"], [])
        self.assertIn("Facts.", str(requests[-1]["input"]))

    def test_summary_failure_leaves_a_readable_failed_turn_without_main_model_retry(self):
        from branespace.app.services.models.context.summary import BoundSummaryModel
        from branespace.kernel.domain.model_context.budgets import ContextBudgetError

        first = execute_function_tool_cli_turn(self.consume())
        self.assertEqual(first.state.value, "completed")
        with patch.object(
            BoundSummaryModel, "invoke", side_effect=ContextBudgetError("summary_failed")
        ) as summary:
            terminal = execute_function_tool_cli_turn(self.consume())
        self.assertEqual(terminal.state.value, "failed")
        self.assertEqual(summary.call_count, 1)
        self.assertEqual(len(self.source.requests()), 1)
        restored = self.sessions.get_turn(
            session_id=terminal.conversation_id, turn_id=terminal.turn_id
        )
        self.assertEqual(restored.context_compaction["progress"]["reason"], "summary_failed")

    def test_rejected_compactor_authority_does_not_retain_settled_tool_content(self):
        from branespace.app.services.models.context.provider import BoundCompactionProvider
        from branespace.kernel.domain.model_context.budgets import ContextBudgetError

        self.set_tool_sequence()
        initialize = BoundCompactionProvider.__init__
        calls = 0

        def require_authority(compactor, **values):
            nonlocal calls
            calls += 1
            if calls == 2:
                raise ContextBudgetError("compaction authority unavailable")
            initialize(compactor, **values)

        with (
            patch.object(BoundCompactionProvider, "__init__", require_authority),
            patch(
                "branespace.app.services.agents.runs.function_tools.execution.cli_presenter._confirm_exact_cli_review",
                return_value=True,
            ),
        ):
            turn = execute_function_tool_cli_turn(self.consume())
        self.assertEqual(turn.state.value, "failed")
        self.assertEqual(calls, 2)
        self.assertEqual(len(self.source.requests()), 1)
        with self.reopen().session(readonly=True) as reader, reader.read_snapshot():
            self.assertEqual(
                reader.events.list_events_by_type(event_types=(CONTEXT_TOOL_SOURCE_RECORDED,)),
                (),
            )

    def test_authority_loss_inside_retention_rolls_back_the_source(self):
        from branespace.app.services.models.context.provider import BoundCompactionProvider
        from branespace.kernel.domain.model_context.budgets import ContextBudgetError

        self.set_tool_sequence()
        authorize = BoundCompactionProvider.require_in_session
        refused = []

        def reject_at_commit(compactor, session, **kwargs):
            authorize(compactor, session, **kwargs)
            if session.events.list_events_by_type(event_types=(CONTEXT_TOOL_SOURCE_RECORDED,)):
                refused.append(True)
                raise ContextBudgetError("retention authority unavailable")

        with (
            patch.object(BoundCompactionProvider, "require_in_session", reject_at_commit),
            patch(
                "branespace.app.services.agents.runs.function_tools.execution.cli_presenter._confirm_exact_cli_review",
                return_value=True,
            ),
        ):
            turn = execute_function_tool_cli_turn(self.consume())
        self.assertEqual(turn.state.value, "failed")
        self.assertEqual(refused, [True])
        self.assertEqual(len(self.source.requests()), 1)
        with self.reopen().session(readonly=True) as reader, reader.read_snapshot():
            self.assertEqual(
                reader.events.list_events_by_type(event_types=(CONTEXT_TOOL_SOURCE_RECORDED,)),
                (),
            )

    def set_tool_sequence(self):
        self.source.set_response(
            [
                {
                    "schema_version": 1,
                    "response_kind": "tool_proposal",
                    "proposal": {
                        "tool_alias": "tool_0001",
                        "arguments_json": json.dumps({"document_id": "fixture"}),
                    },
                },
                test_launch.worker_fixture.FINAL,
            ]
        )
