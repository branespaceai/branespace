"""The public Agent launch consumes the same registered compaction boundary."""

import json
import unittest
from dataclasses import replace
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
from tests.integration.agents.function_tool_preparation.storage import test_profile
from tests.integration.agents.function_tools.storage import test_launch
from tests.integration.agents.function_tools.storage.test_currentness import SelectedWorkerFixture


class AgentContextRuntimeTests(SelectedWorkerFixture, unittest.TestCase):
    reopen = test_profile.SQLiteProfileTests.reopen
    consume = test_launch.SelectedLaunchContract.consume
    launch = test_launch.SelectedLaunchContract.launch

    def test_observed_source_loops_keep_substituted_turn_callback_generic(self):
        from branespace.app.services.models.context import journal
        from branespace.app.services.models.context.sources import ConversationContextOwner

        current_turn = ConversationContextOwner.current_turn
        calls = []

        def supplied(owner, session):
            calls.append(True)
            return current_turn(owner, session)

        with self.reopen().session() as session:
            session_type = type(session)
        with (
            patch.object(journal, "_validate_sources", journal._validate_sources_observed),
            patch.object(ConversationContextOwner, "current_turn", supplied),
            patch.object(
                session_type,
                "observe_core_writer_reads",
                side_effect=AssertionError("generic callback entered observed loop"),
            ),
        ):
            self.assert_two_turn_compaction()
        self.assertGreater(len(calls), 2)

    def _assert_batched_reads(self, scenario):
        from branespace.app.services.agents.sessions.context import history
        from branespace.app.services.models.context import readback

        with (
            patch.object(
                history, "_history_relation_sets", wraps=history._history_relation_sets
            ) as graph,
            patch.object(readback, "_link_rows", wraps=readback._link_rows) as links,
            patch.object(readback, "_event_rows", wraps=readback._event_rows) as events,
        ):
            scenario()
        for observation in (graph, links, events):
            observation.assert_called()

    def test_batched_history_and_context_preserve_actual_compaction(self):
        self._assert_batched_reads(self.assert_two_turn_compaction)

    def test_batched_context_preserves_revocation_before_publication(self):
        self._assert_batched_reads(self._assert_revoked_grant_blocks_publication)

    def _assert_revoked_grant_blocks_publication(self):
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
            compactor = kwargs["require_authority"].__self__
            compactor.require_current()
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
            return original_publish(journal, units, derivations, *args, **kwargs)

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
        test_launch.SelectedLaunchContract.setup_worker(self, test_profile.SQLiteProfileTests.setUp)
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

    def test_compaction_revoked_after_construction_cannot_prepare_or_dispatch(self):
        from branespace.app.services.models.context.provider import BoundCompactionProvider
        from branespace.kernel.domain.model_context.budgets import ContextBudgetError
        from branespace.kernel.services.permissions.scoped_grants import (
            ScopedPermissionGrantService,
        )

        initialize = BoundCompactionProvider.__init__
        revoked, selected = [], []

        def select(compactor, **values):
            initialize(compactor, **values)
            with self.assertRaises(ContextBudgetError):
                _ = compactor.settings
            selected.append(compactor)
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

        with patch.object(BoundCompactionProvider, "__init__", select):
            result = self.launch()
        self.assertNotEqual(result.state, "succeeded")
        self.assertEqual(len(revoked), 1, self.failures)
        self.assertEqual(self.source.requests(), [])
        self.assertIsNone(selected[0]._selection)

    def test_model_revoked_after_context_selection_cannot_prepare_or_dispatch(self):
        from branespace.app.services.models.context.provider import BoundCompactionProvider
        from branespace.kernel.services.permissions.scoped_grants import (
            ScopedPermissionGrantService,
        )

        prepare = composition.prepare_conversation_request
        initialize = BoundCompactionProvider.__init__
        select_handler = composition.selected_provider_handler
        revoked, disclosures = [], []

        def prepare_after_selection(**values):
            model_scope = values["model_scope"]

            def select(compactor, **selection):
                initialize(compactor, **selection)
                with compactor.storage.session() as session:
                    revoked.append(
                        ScopedPermissionGrantService(
                            grants=session.scoped_permissions,
                            events=session.events,
                            transactions=session.transactions,
                        ).revoke(
                            caller_plugin_id=compactor.caller,
                            capability_name="model.infer",
                            risk_class="high",
                            authority_scope_schema_id=model_scope.schema_id,
                            authority_scope_digest=model_scope.digest,
                            actor_id="fixture",
                        )
                    )

            with patch.object(BoundCompactionProvider, "__init__", select):
                return prepare(**values)

        def handler(*args, **values):
            selected = select_handler(*args, **values)
            return replace(selected, model_request_preparer=lambda *args: disclosures.append(True))

        with (
            patch.object(composition, "prepare_conversation_request", prepare_after_selection),
            patch.object(composition, "selected_provider_handler", handler),
        ):
            result = self.launch()
        self.assertNotEqual(result.state, "succeeded")
        self.assertEqual(len(revoked), 1, self.failures)
        self.assertEqual(disclosures, [])
        self.assertEqual(self.source.requests(), [])

    def assert_two_turn_compaction(self):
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
        from branespace.app.services.agents.composition_presets.reasoning import save_preference

        save_preference(
            self.home,
            "function-tools",
            self.preset.preset_id,
            self.preset.revision,
            None,
            "high",
            actor="local.node.operator",
            command_origin="local.cli",
            storage_provider=self.provider,
        )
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
        self.assertEqual(
            self.source.control.with_suffix(".effort").read_text().splitlines(), ["high", "high"]
        )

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
