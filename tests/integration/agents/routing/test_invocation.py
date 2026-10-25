"""Actual mounted routing boundary with a disposable first-party plugin and leaf."""

from __future__ import annotations

import unittest
from threading import Event
from time import monotonic_ns
from unittest.mock import patch

from branespace.app.services.agents.routing import invocation
from branespace.app.services.models.inference.bound_invocations import _bound_result

from .runtime_fixture import MODEL_ID, ROUTER_AVAILABLE, RuntimeFixture


@unittest.skipUnless(ROUTER_AVAILABLE, "Set BRANESPACE_PROFILE_ROUTER_SOURCE to the plugin source")
class MountedRoutingInvocationTests(unittest.TestCase):
    def fixture(self, **kwargs):
        fixture = RuntimeFixture(**kwargs)
        self.addCleanup(fixture.close)
        fixture.create_profile()
        return fixture

    def test_numerical_policy_changes_keep_consent_but_invalidate_preparation(self):
        from branespace.app.services.agents.routing_profiles.authority import compaction_record
        from branespace.app.services.extensions.management.settings.commands import (
            replace_plugin_settings,
        )
        from branespace.app.services.models.context.provider import (
            BoundCompactionProvider,
            read_compaction_selection,
        )
        from branespace.kernel.domain.model_context.budgets import ContextBudgetError

        fixture = self.fixture()
        source = fixture.context_source(())
        binding = fixture.binding()
        record = compaction_record(fixture.profile, binding)
        with fixture.storage_provider.session(readonly=True) as session, session.read_snapshot():
            before = read_compaction_selection(
                session=session, runtime=binding.runtime, record=record
            )
        compactor = BoundCompactionProvider(
            home=fixture.home,
            roots=(fixture.root,),
            runtime=binding.runtime,
            storage_provider=fixture.storage_provider,
            caller_plugin_id=binding.plugin_id,
            provider_id=record.document.compaction_provider_id,
            plugin_id=record.document.compaction_provider_plugin_id,
            command_origin="local.http",
            require_current=source.context_owner.require_current,
            profile_record=record,
        )
        replace_plugin_settings(
            home=fixture.home,
            plugin_source_roots=(fixture.root,),
            plugin_id=record.document.compaction_provider_plugin_id,
            settings={"fallback_context_tokens": 64000},
            expected_revision=None,
            command_origin="local.cli",
            storage_provider=fixture.storage_provider,
        )
        with fixture.storage_provider.session(readonly=True) as session, session.read_snapshot():
            after = read_compaction_selection(
                session=session, runtime=binding.runtime, record=record
            )
        self.assertEqual(before.authority.digest, after.authority.digest)
        self.assertNotEqual(before.configuration_revision, after.configuration_revision)
        with self.assertRaises((ContextBudgetError, ValueError)):
            compactor.require_current()

    def test_uncertain_summary_wins_over_cancellation_without_classifier_dispatch(self):
        from branespace.app.services.models.context.summary import BoundSummaryModel
        from branespace.kernel.domain.model_context.compaction import CompactionOutcomeUnknown

        fixture = self.fixture(summary_contract=True)
        cancellation = Event()

        def uncertain(*args, **kwargs):
            cancellation.set()
            raise CompactionOutcomeUnknown("summary outcome unknown")

        with patch.object(BoundSummaryModel, "invoke", side_effect=uncertain):
            result = fixture.invoke(
                context_text_blocks=("Earlier facts. " * 6000,), cancellation=cancellation
            )
        self.assertEqual(result.state, "outcome_unknown", result)
        self.assertEqual(fixture.model_calls(), [])

    def test_router_recent_mode_omits_old_sources_without_summary_calls(self):
        fixture = RuntimeFixture()
        self.addCleanup(fixture.close)
        fixture.create_profile(context_strategy="recent", recent_context_tokens=500)
        result = fixture.invoke(
            context_text_blocks=("old private history " * 3000, "LATEST " * 100)
        )
        self.assertEqual(result.state, "selected", result)
        calls = fixture.model_calls()
        self.assertEqual(len(calls), 1)
        prompt = "\n".join(item["text"] for item in calls[0]["input"])
        self.assertNotIn("old private history", prompt)
        self.assertIn("LATEST", prompt)
        with fixture.storage_provider.session(readonly=True) as session, session.read_snapshot():
            omissions = session.events.list_events_by_type(
                event_types=("kernel.context.source.omitted",)
            )
            self.assertTrue(omissions)
            summaries = session.events.list_events_by_type(
                event_types=("kernel.context.summary.requested",)
            )
            self.assertEqual(summaries, ())

    def test_router_compaction_records_attempt_progress_and_summary_lineage(self):
        fixture = RuntimeFixture(summary_contract=True)
        self.addCleanup(fixture.close)
        fixture.create_profile()
        result = fixture.invoke(context_text_blocks=("Important earlier facts. " * 4000,))
        self.assertEqual(result.state, "selected", result)
        calls = fixture.model_calls()
        self.assertGreater(len(calls), 1)
        self.assertTrue(calls[-1]["result_schema"])
        with fixture.storage_provider.session(readonly=True) as session, session.read_snapshot():
            from branespace.app.services.agents.sessions.lifecycle.personal_storage import (
                require_personal_scope,
            )
            from branespace.app.services.models.context.progress import routing_context_progress

            events = session.events.list_events_by_type(
                event_types=("kernel.context.operation.started",)
            )
            self.assertEqual(len(events), 1)
            self.assertIsNone(events[0].payload["turn_id"])
            attempt = session.routing_attempts.get(events[0].payload["routing_attempt_id"])
            progress = routing_context_progress(session, require_personal_scope(session), attempt)
            self.assertEqual(progress["progress"]["phase"], "completed")
            self.assertGreater(
                len(
                    session.events.list_events_by_type(
                        event_types=("kernel.context.summary.requested",)
                    )
                ),
                0,
            )

    def test_real_plugin_selects_exact_model_once_preserving_authorized_inputs(self):
        fixture = self.fixture()
        result = fixture.invoke()
        self.assertEqual((result.state, result.target_alias), ("selected", "act"), result)
        calls = fixture.model_calls()
        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0]["model"]["requested_model_id"], MODEL_ID)
        prompt = "\n".join(item["text"] for item in calls[0]["input"])
        self.assertIn("Earlier authorized context.", prompt)
        self.assertIn("Complete that action, then explain the result.", prompt)
        self.assertIn('"media_type":"text/plain","size_bytes":12', prompt)
        self.assertIn("Use the explicit complete-task candidate.", prompt)
        self.assertNotIn(fixture.profile.profile_id, prompt)
        self.assertTrue(result.classifier_invocation_id)
        events = fixture.model_events()
        self.assertEqual(
            [event.event_type for event in events],
            ["kernel.model.invocation.started", "kernel.model.invocation.completed"],
        )
        for event in events:
            self.assertEqual(event.payload["invocation_id"], result.classifier_invocation_id)
            self.assertEqual(event.payload["selected_model_id"], MODEL_ID)
            self.assertFalse(event.payload["payload_persisted"])
            self.assertNotIn("Earlier authorized context.", repr(event.payload))

    def test_valid_uncertain_is_preserved_without_applying_fallback_here(self):
        fixture = self.fixture()
        fixture.configure("uncertain")
        result = fixture.invoke()
        self.assertEqual((result.state, result.target_alias), ("uncertain", None), result)
        self.assertEqual(len(fixture.model_calls()), 1)
        self.assertEqual(fixture.profile.document.fallback_alias, "answer")

    def test_configured_output_reservation_is_enforced_for_every_classifier_call(self):
        fixture = self.fixture()
        fixture.configure("selected", "answer")
        first = fixture.invoke(task_text_blocks=("Hi",), context_text_blocks=())
        self.assertEqual((first.state, first.target_alias), ("selected", "answer"))
        fixture.configure("budgeted", "act")
        followup = fixture.invoke(
            task_text_blocks=("Find tomorrow's weather and generate an image of it.",),
            context_text_blocks=("User: Hi\nAssistant: How can I help?",),
            previous_target_alias="answer",
        )
        self.assertEqual((followup.state, followup.target_alias), ("selected", "act"), followup)
        calls = fixture.model_calls()
        self.assertEqual(len(calls), 2)
        self.assertEqual(calls[0]["generation"], {"max_output_tokens": 4096})
        self.assertEqual(calls[1]["generation"], {"max_output_tokens": 4096})
        self.assertEqual(calls[1]["result_schema"]["max_result_bytes"], 2_048)

    def test_custom_budget_reaches_provider_without_changing_decision_bound(self):
        fixture = self.fixture(router_settings={"max_output_tokens": 8_192})
        fixture.configure("budgeted", "act")
        result = fixture.invoke()
        self.assertEqual((result.state, result.target_alias), ("selected", "act"), result)
        calls = fixture.model_calls()
        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0]["generation"], {"max_output_tokens": 8_192})
        self.assertEqual(calls[0]["result_schema"]["max_result_bytes"], 2_048)

    def test_insufficient_custom_budget_does_not_retry_with_provider_default(self):
        fixture = self.fixture(router_settings={"max_output_tokens": 256})
        fixture.configure("budgeted", "act")
        result = fixture.invoke()
        self.assertEqual(
            (result.state, result.reason_code),
            ("failed", "routing_classifier_max_output_tokens"),
            result,
        )
        self.assertIsNone(result.target_alias)
        calls = fixture.model_calls()
        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0]["generation"], {"max_output_tokens": 256})

    def test_invalid_callback_budget_poisons_routing_before_model_egress(self):
        fixture = self.fixture(router_behavior="catch_failure")
        original = invocation._RoutingContext.invoke_bound_classifier
        for invalid in (True, False, 0, -1, 1.5, "4096", {}):
            with self.subTest(budget=invalid):

                def invalid_budget(context, prompt, invalid=invalid, **kwargs):
                    return original(
                        context, prompt, layout=kwargs["layout"], max_output_tokens=invalid
                    )

                with patch.object(
                    invocation._RoutingContext, "invoke_bound_classifier", invalid_budget
                ):
                    result = fixture.invoke()
                self.assertEqual(
                    (result.state, result.reason_code),
                    ("failed", "routing_classifier_invalid"),
                    result,
                )
                self.assertIsNone(result.target_alias)
                self.assertEqual(fixture.model_calls(), [])

    def test_real_plugin_without_classifier_is_unavailable_without_egress(self):
        fixture = self.fixture(classifier=False, optional_classifier=True)
        result = fixture.invoke()
        self.assertEqual(result.state, "failed", result)
        self.assertIsNone(result.target_alias)
        self.assertIsNone(result.classifier_invocation_id)
        self.assertEqual(fixture.model_calls(), [])

    def test_missing_authority_denies_before_any_model_egress(self):
        fixture = RuntimeFixture()
        self.addCleanup(fixture.close)
        fixture.create_profile(authorize=False)
        result = fixture.invoke()
        self.assertEqual(result.state, "failed")
        self.assertEqual(fixture.model_calls(), [])
        self.assertIsNone(result.classifier_invocation_id)

    def test_each_exact_grant_revocation_prevents_model_egress(self):
        for purpose in ("routing_disclosure", "classifier_model"):
            with self.subTest(purpose=purpose):
                fixture = self.fixture()
                fixture.revoke(purpose)
                result = fixture.invoke()
                self.assertEqual(result.state, "failed", result)
                self.assertEqual(fixture.model_calls(), [])
                self.assertIsNone(result.classifier_invocation_id)

    def test_caught_typed_child_failure_and_unknown_never_become_uncertain(self):
        fixture = self.fixture(router_behavior="catch_failure")
        for outcome, expected in (
            ("provider_failed", "failed"),
            ("outcome_unknown", "outcome_unknown"),
            ("max_output_tokens", "failed"),
            ("provider_stopped", "failed"),
            ("refused", "failed"),
        ):
            with (
                self.subTest(outcome=outcome),
                patch.object(
                    invocation,
                    "_invoke_presealed_structured_model_inference",
                    return_value=_bound_result(outcome),
                ) as child,
            ):
                result = fixture.invoke()
                self.assertEqual(
                    (result.state, result.reason_code),
                    (expected, "routing_classifier_" + outcome),
                    result,
                )
                self.assertEqual(child.call_count, 1)
                self.assertEqual(fixture.model_calls(), [])
                self.assertIsNone(result.target_alias)

    def test_caught_provider_exception_after_entry_preserves_unknown_outcome(self):
        fixture = self.fixture(router_behavior="catch_failure")
        fixture.configure("failed")
        result = fixture.invoke()
        self.assertEqual(result.state, "outcome_unknown", result)
        self.assertIsNone(result.target_alias)
        self.assertEqual(len(fixture.model_calls()), 1)
        self.assertNotIn("private", repr(result))

    def test_authority_revoked_after_real_model_result_blocks_release(self):
        fixture = self.fixture()
        original = invocation._invoke_presealed_structured_model_inference

        def revoke_after_result(**kwargs):
            result = original(**kwargs)
            self.assertEqual(result.invocation_state, "succeeded")
            fixture.revoke("classifier_model")
            return result

        with patch.object(
            invocation,
            "_invoke_presealed_structured_model_inference",
            side_effect=revoke_after_result,
        ):
            result = fixture.invoke()
        self.assertEqual(result.state, "failed", result)
        self.assertIsNone(result.target_alias)
        self.assertEqual(len(fixture.model_calls()), 1)

    def test_caught_second_callback_poison_preserves_single_model_attempt(self):
        fixture = self.fixture(router_behavior="double")
        result = fixture.invoke()
        self.assertEqual(
            (result.state, result.reason_code),
            ("failed", "routing_classifier_already_used"),
            result,
        )
        self.assertEqual(len(fixture.model_calls()), 1)

    def test_caught_invalid_prompt_poison_cannot_produce_model_egress(self):
        fixture = self.fixture(router_behavior="invalid_prompt")
        result = fixture.invoke()
        self.assertEqual(
            (result.state, result.reason_code), ("failed", "routing_classifier_invalid"), result
        )
        self.assertEqual(fixture.model_calls(), [])

    def test_malformed_model_and_invented_alias_are_unavailable_not_fallback(self):
        fixture = self.fixture()
        for mode, alias in (("malformed", "act"), ("selected", "invented")):
            with self.subTest(mode=mode):
                fixture.configure(mode, alias)
                before = len(fixture.model_calls())
                result = fixture.invoke()
                self.assertEqual(result.state, "failed", result)
                self.assertIsNone(result.target_alias)
                self.assertEqual(len(fixture.model_calls()), before + 1)

    def test_retained_callback_is_revoked_after_success(self):
        fixture = self.fixture()
        captured = []
        original = invocation._RoutingContext.__init__

        def capture(context, **kwargs):
            original(context, **kwargs)
            captured.append(context)

        with patch.object(invocation._RoutingContext, "__init__", capture):
            result = fixture.invoke()
        self.assertEqual(result.state, "selected", result)
        self.assertEqual(len(captured), 1)
        with self.assertRaises(RuntimeError):
            captured[0].invoke_bound_classifier("Retained attempt")
        with self.assertRaises(RuntimeError):
            _ = captured[0].plugin_settings
        self.assertEqual(len(fixture.model_calls()), 1)
        self.assertIsNone(captured[0].request)
        self.assertIsNone(captured[0].vault)

    def test_pre_cancelled_and_expired_attempts_have_no_model_egress(self):
        fixture = self.fixture()
        cancelled = Event()
        cancelled.set()
        result = fixture.invoke(cancellation=cancelled)
        self.assertEqual(result.state, "cancelled", result)
        result = fixture.invoke(deadline_ns=monotonic_ns() - 1)
        self.assertIn(result.state, ("failed", "outcome_unknown"))
        self.assertEqual(fixture.model_calls(), [])
