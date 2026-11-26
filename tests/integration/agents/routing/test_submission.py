"""Actual routing/turn persistence with a synthetic decision and no provider effects."""

import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from pathlib import Path
from threading import Event
from types import SimpleNamespace
from unittest.mock import Mock, patch

from branespace.app.server.features.agents.agent_sessions.composition import AppAgentSessionEndpoint
from branespace.app.server.features.agents.agent_sessions.routing import AppRoutingSessionEndpoint
from branespace.app.services.agents.routing.invocation import RoutingInvocationResult
from branespace.app.services.agents.routing.request import routing_digest
from branespace.app.services.agents.routing.storage import routing_session
from branespace.app.services.extensions.management.lifecycle.activity import (
    selected_agent_activity_reader,
)
from branespace.app.services.extensions.management.lifecycle.admission import (
    PluginLifecycleAdmission,
)
from branespace.kernel.domain.agents.presets.routing_presets import RoutingProfileCandidate
from branespace.kernel.domain.agents.presets.sequential_composition_presets import (
    SEQUENTIAL_AGENT_RUN_FUNCTION_TOOL_PRESET_FAMILY,
)
from branespace.kernel.domain.tools.agent.authority.scopes import (
    CONTEXTUAL_FUNCTION_TOOLS_PROFILE,
    FUNCTION_TOOLS_PROFILE,
)
from branespace.surfaces.http.features.agents.agent_sessions.contracts import (
    AgentSessionEndpointRejected,
)
from branespace.surfaces.http.features.agents.agent_sessions.function_tool_contracts import (
    FunctionToolWebEndpointConflict,
    FunctionToolWebEndpointOutcomeUnknown,
    FunctionToolWebEndpointToolsChanged,
)
from branespace.surfaces.http.features.agents.agent_sessions.routing_contracts import (
    RoutingSubmissionNotFound,
    RoutingSubmissionRejected,
    RoutingSubmissionUnavailable,
)
from branespace.surfaces.http.features.agents.agent_sessions.routing_schemas import (
    RoutingSubmissionResponse,
)
from branespace.surfaces.http.features.agents.agent_sessions.schemas import (
    AgentSessionTurnSubmissionResponse,
)
from tests.support.agents.runs.session_service import AUTHORITY_SCOPE, configured_service

_OWNER = "branespace.app.server.features.agents.agent_sessions.routing"
_INVOKE = "branespace.app.services.agents.routing.invocation.invoke_profile_route"


class RoutingSubmissionTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.service, preset, revision = configured_service(Path(temporary.name))
        self.addCleanup(self.service.close)
        self.session = self.service.create_session(
            command_origin="local.http",
            authority_scope=AUTHORITY_SCOPE,
            idempotency_key="routing-session",
        ).session.session_id
        self.gate = PluginLifecycleAdmission(
            has_pending_activity=selected_agent_activity_reader(
                self.service.app_home,
                storage_provider=self.service._execution.provider,
            )
        )
        self.sessions = AppAgentSessionEndpoint(
            service=self.service, worker=None, lifecycle_admission=self.gate
        )
        self.tools = SimpleNamespace(require_surface=lambda **surface: surface)
        self.owner = self.make_owner()
        self.addCleanup(self.owner.close)
        self.candidate = RoutingProfileCandidate(
            "basic",
            "agent.run.composition_preset.model_only.v1",
            preset,
            revision,
            "Simple inference",
        )
        self.profile = SimpleNamespace(
            profile_id="preset_" + "a" * 32,
            revision="rev_" + "b" * 32,
            status="active",
            document=SimpleNamespace(
                router_provider_id="ai.example.router.default",
                preparation_timeout_seconds=300,
                candidates=(self.candidate,),
                fallback_alias=None,
            ),
        )
        self.surface = dict(
            authority_scope=AUTHORITY_SCOPE,
            shell_origin="http://127.0.0.1:5173",
            presenter_session_id="00000000-0000-4000-8000-000000000148",
        )
        self.command = dict(
            session_id=self.session,
            router_profile_id=self.profile.profile_id,
            expected_revision=self.profile.revision,
            text_blocks=("task",),
            idempotency_key="routed-request",
            computer_allowance=1,
            delegation_lifetime_seconds=60,
            **self.surface,
        )
        self.started, self.release = Event(), Event()
        self.calls = []
        self.result = RoutingInvocationResult("selected", target_alias="basic")
        for name, value in (
            (_OWNER + ".inspect_router_binding", SimpleNamespace(classifier=None)),
            (_OWNER + ".routing_context", ((), None)),
            (
                "branespace.app.services.agents.routing_profiles.authority.require_routing_profile_authority",
                (),
            ),
        ):
            self.enterContext(patch(name, return_value=value))
        self.target_authority = self.enterContext(
            patch(
                "branespace.app.services.agents.routing.target_authority.inspect_agent_run_model_authority",
                return_value=SimpleNamespace(conjunction_active=True),
            )
        )
        self.enterContext(
            patch.object(AppRoutingSessionEndpoint, "_profile", return_value=self.profile)
        )
        self.enterContext(patch(_INVOKE, side_effect=self.invoke))
        self.addCleanup(self.release.set)

    def make_owner(self):
        return AppRoutingSessionEndpoint(
            app_home=self.service.app_home,
            plugin_source_roots=(),
            mounted_runtime=None,
            session_endpoint=self.sessions,
            function_tool_endpoint=self.tools,
            execution=self.service._execution,
            lifecycle_admission=self.gate,
        )

    def invoke(self, **kwargs):
        self.calls.append(kwargs["invocation_id"])
        self.started.set()
        if not self.release.wait(5):
            raise RuntimeError("test release timeout")
        return self.result

    def wait(self):
        with self.owner._lock:
            threads = [thread for _, thread, _ in self.owner._owners.values()]
        self.release.set()
        for thread in threads:
            thread.join(5)
            self.assertFalse(thread.is_alive())
        return self.owner.read_submission(
            session_id=self.session, idempotency_key="routed-request", **self.surface
        )

    def test_update_probe_during_routing_reservation_is_busy(self):
        entered, release = Event(), Event()
        original = self.owner._transaction

        def transaction(callback):
            if not entered.is_set():
                entered.set()
                self.assertTrue(release.wait(3))
            return original(callback)

        with (
            ThreadPoolExecutor(max_workers=1) as pool,
            patch.object(self.owner, "_transaction", side_effect=transaction),
        ):
            submitting = pool.submit(self.owner.submit, **self.command)
            hold = None
            try:
                self.assertTrue(entered.wait(1))
                hold = self.gate.try_pause_for_update()
                self.assertIsNone(hold)
            finally:
                if hold is not None:
                    self.gate.resume_after_update(hold)
                release.set()
            submitting.result(timeout=2)
        self.assertEqual(self.wait()["state"], "submitted")

    def test_router_handoff_remains_busy_until_destination_turn_settles(self):
        self.owner.submit(**self.command)
        self.assertTrue(self.started.wait(5))
        self.assertIsNone(self.gate.try_pause_for_update())
        final = self.wait()
        self.assertEqual(final["state"], "submitted")
        self.assertIsNone(self.gate.try_pause_for_update())
        self.service.cancel_turn(
            session_id=self.session,
            turn_id=final["submission"].turn.turn_id,
            command_origin="local.http",
            authority_scope=AUTHORITY_SCOPE,
            idempotency_key="update-cancel-queued",
        )
        hold = self.gate.try_pause_for_update()
        self.assertIsNotNone(hold)
        self.gate.resume_after_update(hold)
        self.assertEqual(len(self.calls), 1)

    def test_live_parent_lookup_skips_unrelated_schedules_and_queue_items(self):
        from branespace.app.services.agents.scheduling.storage import PrivateSchedules
        from branespace.data_layer.sqlite.agents.pending_inputs.personal import (
            SQLitePersonalPendingInputStore,
        )

        with (
            patch.object(
                PrivateSchedules, "occurrences", side_effect=AssertionError("schedule inventory")
            ),
            patch.object(
                SQLitePersonalPendingInputStore,
                "list",
                side_effect=AssertionError("queue inventory"),
            ),
        ):
            self.owner.submit(**self.command)
            self.assertEqual(self.wait()["state"], "submitted")
        self.assertEqual(len(self.calls), 1)

    def test_replaced_destination_retains_digest_lookup_without_the_original_key(self):
        from branespace.app.services.agents.scheduling.storage import PrivateSchedules

        visited = []
        original = PrivateSchedules.occurrences

        def observe(store, *args, **kwargs):
            visited.append(kwargs)
            return original(store, *args, **kwargs)

        with (
            patch.object(self.sessions, "submit_turn", wraps=self.sessions.submit_turn) as target,
            patch.object(PrivateSchedules, "occurrences", observe),
        ):
            self.owner.submit(**self.command)
            self.assertEqual(self.wait()["state"], "submitted")
        target.assert_called_once()
        self.assertNotIn("_routing_parent_key", target.call_args.kwargs)
        self.assertNotIn(self.command["idempotency_key"], target.call_args.kwargs.values())
        self.assertIn({"active": True}, visited)

    def test_forged_original_key_cannot_suppress_a_reserved_parent(self):
        from branespace.app.services.agents.routing.request import routed_parent_id
        from branespace.kernel.domain.agents.routing.attempts import RoutingAttemptConflict

        identity = self.surface["presenter_session_id"]
        for prefix in ("scheduled-", "pending-input-"):
            with self.subTest(prefix=prefix):
                key = prefix + identity
                route = SimpleNamespace(request_key_digest=routing_digest(key))
                self.assertEqual(routed_parent_id(route, key, prefix), identity)
                with self.assertRaises(RoutingAttemptConflict):
                    routed_parent_id(route, "ordinary-request", prefix)
                lookalike = prefix + "ordinary-request"
                route.request_key_digest = routing_digest(lookalike)
                self.assertIsNone(routed_parent_id(route, lookalike, prefix))

    def test_update_hold_refuses_router_before_reservation_and_resumes_normally(self):
        hold = self.gate.try_pause_for_update()
        with self.assertRaises(RoutingSubmissionUnavailable):
            self.owner.submit(**self.command)
        with self.assertRaises(RoutingSubmissionNotFound):
            self.owner.read_submission(
                session_id=self.session, idempotency_key="routed-request", **self.surface
            )
        self.assertEqual(self.calls, [])
        self.gate.resume_after_update(hold)
        self.owner.submit(**self.command)
        self.assertEqual(self.wait()["state"], "submitted")
        self.assertEqual(len(self.calls), 1)

    def test_thread_start_failure_releases_custody_after_terminal_receipt(self):
        with (
            patch(_OWNER + ".Thread.start", side_effect=RuntimeError("fixture start failed")),
            self.assertRaises(RoutingSubmissionUnavailable),
        ):
            self.owner.submit(**self.command)
        self.assertEqual(self.wait()["state"], "failed")
        hold = self.gate.try_pause_for_update()
        self.assertIsNotNone(hold)
        self.gate.resume_after_update(hold)

    def test_unconfirmed_routing_settlement_keeps_update_busy_after_thread_exit(self):
        self.result = RoutingInvocationResult(
            "failed", reason_code="routing_classifier_max_output_tokens"
        )
        self.owner.submit(**self.command)
        self.assertTrue(self.started.wait(5))
        with patch.object(
            self.owner, "_finish", side_effect=RuntimeError("fixture settlement failed")
        ):
            final = self.wait()
        self.assertEqual(final["state"], "classifying")
        self.assertIsNone(self.gate.try_pause_for_update())
        self.owner._recover()
        hold = self.gate.try_pause_for_update()
        self.assertIsNotNone(hold)
        self.gate.resume_after_update(hold)
        self.assertEqual(len(self.calls), 1)

    def test_quick_accept_duplicate_and_poll_dispatch_one_exact_target(self):
        with patch.object(self.owner, "_projection", side_effect=AssertionError("racing read")):
            accepted = self.owner.submit(**self.command)
        self.assertEqual(accepted["state"], "reserved")
        self.assertIsNone(accepted["context_compaction"])
        self.assertTrue(self.started.wait(5))
        duplicate = self.owner.submit(**self.command)
        self.assertEqual(duplicate["attempt_id"], accepted["attempt_id"])
        final = self.wait()
        self.assertEqual(final["state"], "submitted")
        self.assertEqual(len(self.calls), 1)
        self.assertEqual(final["submission"].turn.selection.preset_id, self.candidate.preset_id)
        self.assertEqual(final["router_profile_id"], self.profile.profile_id)
        again = self.owner.submit(**self.command)
        self.assertEqual(again["submission"].turn.turn_id, final["submission"].turn.turn_id)
        self.assertEqual(len(self.calls), 1)
        parsed = RoutingSubmissionResponse(
            **{
                **final,
                "submission": AgentSessionTurnSubmissionResponse.from_projection(
                    final["submission"]
                ),
            }
        )
        self.assertEqual(parsed.selected_target.alias, "basic")

    def test_changed_input_original_key_rejects_without_second_classifier(self):
        self.owner.submit(**self.command)
        self.assertTrue(self.started.wait(5))
        invalidations = []
        unsubscribe = self.service._execution.provider.local_changes.subscribe_prompt_invalidation(
            invalidations.append
        )
        try:
            with self.assertRaises(RoutingSubmissionRejected):
                self.owner.submit(**{**self.command, "text_blocks": ("changed",)})
            self.assertEqual(invalidations, [])
        finally:
            unsubscribe()
        self.assertEqual(self.wait()["state"], "submitted")
        self.assertEqual(len(self.calls), 1)

    def test_presenter_revocation_is_checked_in_the_dispatch_writer(self):
        joined = []

        def require_surface(*, _storage_session=None, **surface):
            if _storage_session is not None:
                _storage_session.require_coherent_read()
                joined.append(_storage_session)
                if len(joined) == 2:
                    raise ValueError("presenter revoked before dispatch")
            return surface

        self.tools.require_surface = require_surface
        self.owner.submit(**self.command)
        self.assertTrue(self.started.wait(5))
        final = self.wait()
        self.assertEqual(len(joined), 2)
        self.assertIsNot(joined[0], joined[1])
        self.assertEqual(final["state"], "failed")
        self.assertIsNone(final["submission"])
        self.assertEqual(self.service.get_session(session_id=self.session).summary.turn_count, 0)

    def test_cancel_during_classification_never_submits_target(self):
        receipt = self.owner.submit(**self.command)
        self.assertTrue(self.started.wait(5))
        cancelled = self.owner.cancel(
            session_id=self.session,
            attempt_id=receipt["attempt_id"],
            idempotency_key="cancel-router",
            **self.surface,
        )
        self.assertEqual(cancelled["state"], "classifying")
        final = self.wait()
        self.assertEqual(final["state"], "cancelled")
        self.assertEqual(self.service.get_session(session_id=self.session).turns, ())

    def test_stored_cancellation_without_local_signal_blocks_target_handoff(self):
        receipt = self.owner.submit(**self.command)
        self.assertTrue(self.started.wait(5))
        # Another process can commit cancellation without this owner's Event.
        self.owner._transaction(
            lambda store, _: store.advance(
                store.get(receipt["attempt_id"]),
                cancellation_requested=True,
            )
        )
        with self.owner._lock:
            self.assertFalse(self.owner._owners[receipt["attempt_id"]][0].is_set())
        self.assertEqual(self.wait()["state"], "cancelled")
        self.assertEqual(self.service.get_session(session_id=self.session).turns, ())

    def test_unknown_classifier_never_falls_back_or_replays(self):
        self.profile.document.fallback_alias = "basic"
        self.result = RoutingInvocationResult("outcome_unknown", reason_code="classifier_unknown")
        self.owner.submit(**self.command)
        self.assertTrue(self.started.wait(5))
        final = self.wait()
        self.assertEqual(final["state"], "outcome_unknown")
        self.assertIsNone(final["selected_target"])
        self.owner.submit(**self.command)
        self.assertEqual(len(self.calls), 1)
        self.assertEqual(self.service.get_session(session_id=self.session).turns, ())

    def test_only_valid_uncertainty_uses_explicit_fallback(self):
        self.profile.document.fallback_alias = "basic"
        self.result = RoutingInvocationResult("uncertain")
        self.owner.submit(**self.command)
        self.assertTrue(self.started.wait(5))
        final = self.wait()
        self.assertEqual(final["state"], "submitted")
        self.assertTrue(self.owner._read(final["attempt_id"]).used_fallback)

    def test_classifier_output_limit_persists_reason_without_target_fallback_or_replay(self):
        self.profile.document.fallback_alias = "basic"
        self.result = RoutingInvocationResult(
            "failed", reason_code="routing_classifier_max_output_tokens"
        )
        self.owner.submit(**self.command)
        self.assertTrue(self.started.wait(5))
        final = self.wait()
        self.assertEqual(final["state"], "failed")
        self.assertEqual(final["reason_code"], "routing_classifier_max_output_tokens")
        self.assertIsNone(final["selected_target"])
        self.assertIsNone(final["submission"])
        replay = self.owner.submit(**self.command)
        self.assertEqual(replay["attempt_id"], final["attempt_id"])
        self.assertEqual(len(self.calls), 1)
        self.assertEqual(self.service.get_session(session_id=self.session).turns, ())

    def test_restart_preserves_unknown_and_old_owner_cannot_dispatch(self):
        self.owner.submit(**self.command)
        self.assertTrue(self.started.wait(5))
        restarted = self.make_owner()
        self.addCleanup(restarted.close)
        prior = restarted.read_submission(
            session_id=self.session, idempotency_key="routed-request", **self.surface
        )
        self.assertEqual(prior["state"], "outcome_unknown")
        self.wait()
        self.assertEqual(self.service.get_session(session_id=self.session).turns, ())
        self.assertEqual(restarted.submit(**self.command)["state"], "outcome_unknown")
        self.assertEqual(len(self.calls), 1)

    def test_reservation_commit_ack_loss_never_classifies_and_exact_readback_closes_it(self):
        from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork

        commits = []
        execute = SQLiteUnitOfWork._execute_owned_transaction

        def lost_acknowledgement(owner, statement):
            result = execute(owner, statement)
            if statement == "COMMIT":
                commits.append(statement)
                if len(commits) == 1:
                    raise OSError("synthetic commit acknowledgement loss")
            return result

        with (
            patch.object(
                SQLiteUnitOfWork,
                "_execute_owned_transaction",
                lost_acknowledgement,
            ),
            self.assertRaises(RoutingSubmissionUnavailable),
        ):
            self.owner.submit(**self.command)
        final = self.owner.read_submission(
            session_id=self.session, idempotency_key="routed-request", **self.surface
        )
        self.assertEqual(final["state"], "failed")
        self.assertEqual(final["reason_code"], "routing_start_unavailable")
        self.assertEqual(commits, ["COMMIT", "COMMIT"])
        self.assertEqual(self.owner.submit(**self.command)["attempt_id"], final["attempt_id"])
        self.assertEqual(self.calls, [])
        self.assertEqual(self.service.get_session(session_id=self.session).turns, ())

    def test_proved_target_rejection_is_failed_without_fallback_or_new_classifier(self):
        self.owner.submit(**self.command)
        self.assertTrue(self.started.wait(5))
        with patch.object(self.sessions, "submit_turn", side_effect=AgentSessionEndpointRejected()):
            final = self.wait()
        self.assertEqual(final["state"], "failed")
        self.assertEqual(final["reason_code"], "routing_target_rejected")
        self.assertEqual(self.owner.submit(**self.command)["state"], "failed")
        self.assertEqual(len(self.calls), 1)
        self.assertEqual(self.service.get_session(session_id=self.session).turns, ())

    def test_target_ack_loss_preserves_atomically_committed_submission(self):
        original = self.sessions.submit_turn

        def lost_response(**command):
            original(**command)
            raise OSError("synthetic lost target response")

        self.owner.submit(**self.command)
        self.assertTrue(self.started.wait(5))
        with patch.object(self.sessions, "submit_turn", side_effect=lost_response):
            final = self.wait()
        self.assertEqual(final["state"], "submitted")
        self.assertEqual(len(self.service.get_session(session_id=self.session).turns), 1)
        self.assertEqual(self.owner.submit(**self.command)["state"], "submitted")
        self.assertEqual(len(self.calls), 1)

    def test_poll_deadline_keeps_uncertainty_and_late_selection_cannot_dispatch(self):
        receipt = self.owner.submit(**self.command)
        self.assertTrue(self.started.wait(5))
        with self.owner._lock:
            cancellation, thread, _ = self.owner._owners[receipt["attempt_id"]]
            self.owner._owners[receipt["attempt_id"]] = cancellation, thread, 0
        expired = self.owner.read_submission(
            session_id=self.session, idempotency_key="routed-request", **self.surface
        )
        self.assertEqual(expired["state"], "outcome_unknown")
        self.assertEqual(expired["reason_code"], "routing_deadline_exceeded")
        self.assertEqual(self.wait()["state"], "outcome_unknown")
        self.assertEqual(self.service.get_session(session_id=self.session).turns, ())

    def test_revoked_router_authority_at_handoff_never_accepts_target(self):
        self.owner.submit(**self.command)
        self.assertTrue(self.started.wait(5))
        with patch(
            "branespace.app.services.agents.routing_profiles.authority.require_routing_profile_authority",
            side_effect=ValueError("synthetic revoked authority"),
        ):
            final = self.wait()
        self.assertEqual(final["state"], "failed")
        self.assertEqual(self.service.get_session(session_id=self.session).turns, ())

    def test_acknowledgement_observation_stops_at_deadline_without_resubmission(self):
        observed = Event()
        reads = []

        def pending_receipt(**query):
            reads.append(query)
            observed.set()
            return None

        self.tools.read_submission = pending_receipt
        with patch.object(
            self.owner, "_dispatch", side_effect=FunctionToolWebEndpointOutcomeUnknown()
        ) as dispatch:
            receipt = self.owner.submit(**self.command)
            self.release.set()
            self.assertTrue(observed.wait(5))
            with self.owner._lock:
                cancellation, thread, _ = self.owner._owners[receipt["attempt_id"]]
                self.owner._owners[receipt["attempt_id"]] = cancellation, thread, 0
            expired = self.owner.read_submission(
                session_id=self.session, idempotency_key="routed-request", **self.surface
            )
            self.assertEqual(expired["state"], "outcome_unknown")
            self.assertEqual(expired["reason_code"], "routing_deadline_exceeded")
            self.assertEqual(self.wait()["state"], "outcome_unknown")
            self.assertEqual(self.owner.submit(**self.command)["state"], "outcome_unknown")
            dispatch.assert_called_once()
        self.assertTrue(
            all(
                value
                == dict(
                    self.surface,
                    session_id=self.session,
                    idempotency_key="routed-turn-" + receipt["attempt_id"],
                )
                for value in reads
            )
        )
        self.assertEqual(len(self.calls), 1)
        self.assertEqual(self.service.get_session(session_id=self.session).turns, ())

    def test_changed_tools_at_destination_handoff_keep_the_review_reason_without_replay(self):
        with (
            self.function_tool_target(FUNCTION_TOOLS_PROFILE),
            patch.object(self.owner, "_prepare_catalogs"),
            patch.object(
                self.owner, "_dispatch", side_effect=FunctionToolWebEndpointToolsChanged()
            ) as dispatch,
        ):
            self.owner.submit(**self.command)
            self.assertTrue(self.started.wait(5))
            final = self.wait()
            duplicate = self.owner.submit(**self.command)
        self.assertEqual(
            (final["state"], final["reason_code"]), ("failed", "routing_catalog_tools_changed")
        )
        self.assertEqual(duplicate["attempt_id"], final["attempt_id"])
        self.assertEqual(len(self.calls), 1)
        dispatch.assert_called_once()
        self.assertEqual(self.service.get_session(session_id=self.session).turns, ())

    def test_late_target_receipt_can_prove_tools_changed_without_a_second_submission(self):
        self.tools.read_submission = Mock(side_effect=FunctionToolWebEndpointToolsChanged())
        with patch.object(
            self.owner, "_dispatch", side_effect=FunctionToolWebEndpointOutcomeUnknown()
        ) as dispatch:
            self.owner.submit(**self.command)
            self.assertTrue(self.started.wait(5))
            final = self.wait()
        self.assertEqual(
            (final["state"], final["reason_code"]), ("failed", "routing_catalog_tools_changed")
        )
        self.assertIsNone(final["submission"])
        dispatch.assert_called_once()
        self.tools.read_submission.assert_called_once()

    def test_generic_target_unavailable_stays_unknown_without_replay(self):
        self.owner.submit(**self.command)
        self.assertTrue(self.started.wait(5))
        with (
            patch.object(self.sessions, "submit_turn", side_effect=RuntimeError("private canary")),
            self.assertLogs(
                "branespace.app.server.features.agents.agent_sessions.routing", level="WARNING"
            ) as captured,
        ):
            final = self.wait()
        self.assertEqual(final["state"], "outcome_unknown")
        self.assertEqual(final["reason_code"], "routing_execution_unavailable")
        self.assertEqual(self.owner.submit(**self.command)["state"], "outcome_unknown")
        self.assertEqual(len(self.calls), 1)
        self.assertEqual(len(captured.output), 1)
        self.assertIn(
            "routing_submission_failure attempt=" + final["attempt_id"], captured.output[0]
        )
        self.assertIn("stage=dispatching", captured.output[0])
        self.assertIn("host_sites=app.server.", captured.output[0])
        self.assertNotIn("private canary", captured.output[0])

    def test_diagnostic_sink_failure_does_not_change_unknown_or_replay(self):
        self.owner.submit(**self.command)
        self.assertTrue(self.started.wait(5))
        with (
            patch.object(self.sessions, "submit_turn", side_effect=RuntimeError("private canary")),
            patch(
                "branespace.app.server.features.agents.agent_sessions.routing._LOGGER.warning",
                side_effect=OSError("unavailable diagnostic sink"),
            ),
        ):
            final = self.wait()
        self.assertEqual(final["state"], "outcome_unknown")
        self.assertEqual(self.owner.submit(**self.command)["state"], "outcome_unknown")
        self.assertEqual(len(self.calls), 1)

    def function_tool_target(self, execution_profile):
        self.candidate = RoutingProfileCandidate(
            "basic",
            SEQUENTIAL_AGENT_RUN_FUNCTION_TOOL_PRESET_FAMILY,
            self.candidate.preset_id,
            self.candidate.preset_revision,
            "Selected Agent",
        )
        self.profile.document.candidates = (self.candidate,)
        return patch(
            "branespace.app.services.agents.routing_profiles.candidates.resolve_routing_candidates",
            return_value=(
                SimpleNamespace(
                    family=self.candidate.family, execution_profile=execution_profile, record=None
                ),
            ),
        )

    def set_image_follow_up(self, media_type="image/png"):
        attachment = dict(
            position=1,
            artifact_id="00000000-0000-4000-8000-000000000001",
            artifact_version_id="00000000-0000-4000-8000-000000000002",
            content_object_id="a" * 64,
            display_name="forecast",
            media_type=media_type,
            size_bytes=123,
        )
        self.command.update(
            text_blocks=("Put the data in a table.",),
            attachments=[attachment],
            attachment_egress_confirmed=True,
        )

    def test_image_follow_up_uses_one_text_handoff_on_legacy_profile(self):
        self.set_image_follow_up()
        effective = {}

        def reject(route, selected, command, surface):
            effective.update(command)
            raise FunctionToolWebEndpointConflict()

        # Stop at the ordinary endpoint with a known refusal so we can inspect
        # its exact input without depending on a mounted external tool provider.
        with (
            self.function_tool_target(FUNCTION_TOOLS_PROFILE),
            patch.object(self.owner, "_prepare_catalogs"),
            patch.object(self.owner, "_dispatch", side_effect=reject) as dispatch,
        ):
            self.owner.submit(**self.command)
            self.assertTrue(self.started.wait(5))
            final = self.wait()
            self.assertEqual(self.owner.submit(**self.command)["attempt_id"], final["attempt_id"])
        dispatch.assert_called_once()
        route = dispatch.call_args.args[0]
        self.assertEqual(route.reason_code, "routing_images_omitted")
        self.assertEqual(effective["attachments"], [])
        self.assertFalse(effective["attachment_egress_confirmed"])
        self.assertEqual(effective["text_blocks"], ["Put the data in a table."])
        self.assertEqual(len(self.calls), 1)

    def test_documents_still_require_a_file_capable_profile(self):
        self.set_image_follow_up(media_type="application/pdf")
        self.assert_input_refused(FUNCTION_TOOLS_PROFILE, "routing_target_files_unsupported")

    def test_file_capable_target_receives_the_original_image_and_egress_choice(self):
        self.set_image_follow_up()
        expected = self.command["attachments"]
        received = []

        def inspect(record, selected, command, surface):
            received.append(
                (record.reason_code, command["attachments"], command["attachment_egress_confirmed"])
            )
            raise FunctionToolWebEndpointConflict()

        with (
            self.function_tool_target(CONTEXTUAL_FUNCTION_TOOLS_PROFILE),
            patch.object(self.owner, "_prepare_catalogs"),
            patch.object(self.owner, "_dispatch", side_effect=inspect),
        ):
            self.owner.submit(**self.command)
            self.assertTrue(self.started.wait(5))
            self.wait()
        self.assertEqual(received, [(None, expected, True)])
        self.assertEqual(len(self.calls), 1)

    def test_file_required_destination_rejects_text_before_preflight(self):
        self.assert_input_refused(CONTEXTUAL_FUNCTION_TOOLS_PROFILE, "routing_target_file_required")

    def assert_input_refused(self, execution_profile, reason):
        with (
            self.function_tool_target(execution_profile),
            patch.object(self.owner, "_prepare_catalogs") as preflight,
            patch.object(self.owner, "_dispatch") as dispatch,
        ):
            self.owner.submit(**self.command)
            self.assertTrue(self.started.wait(5))
            final = self.wait()
            self.assertEqual(self.owner.submit(**self.command)["attempt_id"], final["attempt_id"])
        self.assertEqual((final["state"], final["reason_code"]), ("failed", reason))
        self.assertEqual(len(self.calls), 1)
        self.assertIsNone(final["submission"])
        preflight.assert_not_called()
        dispatch.assert_not_called()
        self.assertEqual(self.service.get_session(session_id=self.session).turns, ())

    def test_closed_catalog_failure_never_enters_ordinary_target_or_replays(self):
        from branespace.app.services.agents.routing.catalog_readiness import (
            RoutingCatalogPreflightFailed,
        )

        with (
            self.function_tool_target(FUNCTION_TOOLS_PROFILE),
            patch.object(
                self.owner,
                "_prepare_catalogs",
                side_effect=RoutingCatalogPreflightFailed("outcome_unknown"),
            ) as preflight,
            patch.object(self.owner, "_dispatch") as dispatch,
        ):
            self.owner.submit(**self.command)
            self.assertTrue(self.started.wait(5))
            final = self.wait()
            again = self.owner.submit(**self.command)
        self.assertEqual(final["state"], "outcome_unknown")
        self.assertEqual(final["reason_code"], "routing_catalog_outcome_unknown")
        self.assertIsNone(final["submission"])
        self.assertEqual(again["attempt_id"], final["attempt_id"])
        self.assertEqual(len(self.calls), 1)
        self.assertEqual(preflight.call_count, 1)
        dispatch.assert_not_called()
        self.assertEqual(self.service.get_session(session_id=self.session).turns, ())

    def test_catalog_snapshot_can_finish_while_another_route_holds_the_owner_lock(self):
        from time import monotonic_ns

        from branespace.app.services.agents.routing.storage import PrivateRoutingAttempts
        from branespace.app.services.agents.routing_profiles.candidates import (
            resolve_routing_candidates,
        )

        with (
            self.service._execution.provider.session(readonly=True) as session,
            session.read_snapshot(),
        ):
            (selected,) = resolve_routing_candidates((self.candidate,), session=session)
        record = SimpleNamespace(
            attempt_id="guarded-attempt",
            state="dispatching",
            cancellation_requested=False,
            selected_target=self.candidate,
            router_profile_id=self.profile.profile_id,
            router_profile_revision=self.profile.revision,
        )
        started = Event()

        def refresh(_catalog, *, read_stage, **_):
            started.set()
            with read_stage() as session:
                session.require_coherent_read()
                self.assertIs(presenter.call_args.kwargs["_storage_session"], session)

        with (
            ThreadPoolExecutor(1) as pool,
            patch.object(PrivateRoutingAttempts, "get", return_value=record),
            patch.object(
                self.tools, "require_surface", wraps=self.tools.require_surface
            ) as presenter,
            patch(_OWNER + ".refresh_routed_catalogs", side_effect=refresh),
            self.owner._lock,
        ):
            # A committing writer can hold the owner lock while it waits for
            # another conversation's read snapshot to close.
            read = pool.submit(
                self.owner._prepare_catalogs,
                record,
                self.profile,
                self.candidate,
                selected,
                self.surface,
                Event(),
                monotonic_ns() + 10_000_000_000,
            )
            self.assertTrue(started.wait(2))
            read.result(timeout=2)
            presenter.assert_called_once()

    def test_cancel_while_catalog_snapshot_waits_prevents_review(self):
        from time import monotonic_ns

        from branespace.app.runtime.plugins.snapshot_imports import plugin_runtime_callback_gate
        from branespace.app.services.agents.routing.catalog_readiness import (
            RoutingCatalogPreflightFailed,
        )

        cancelled = Event()

        @contextmanager
        def cancel_on_entry():
            with plugin_runtime_callback_gate():
                cancelled.set()
                yield

        def refresh(_catalog, *, read_stage, **_):
            with read_stage():
                self.fail("Cancelled catalog read reached review.")

        record = SimpleNamespace(attempt_id="18b72b81-2df2-4ae2-b3a3-98c9ae7ddc25")
        with (
            patch(_OWNER + ".refresh_routed_catalogs", side_effect=refresh),
            patch(_OWNER + ".plugin_runtime_callback_gate", cancel_on_entry),
            patch.object(
                self.owner, "require_surface", side_effect=AssertionError("Late check")
            ) as presenter,
            self.assertRaises(RoutingCatalogPreflightFailed) as caught,
        ):
            self.owner._prepare_catalogs(
                record,
                self.profile,
                self.candidate,
                SimpleNamespace(record=None),
                self.surface,
                cancelled,
                monotonic_ns() + 10_000_000_000,
            )
        self.assertEqual(caught.exception.reason_code, "routing_catalog_cancelled")
        presenter.assert_not_called()

    def test_target_preflight_rechecks_cancel_deadline_presenter_and_exact_profile(self):
        from branespace.app.services.agents.routing.catalog_readiness import (
            RoutingCatalogPreflightFailed,
        )
        from branespace.app.services.agents.routing_profiles.candidates import (
            resolve_routing_candidates,
        )

        with (
            self.service._execution.provider.session(readonly=True) as session,
            session.read_snapshot(),
        ):
            selected = resolve_routing_candidates((self.candidate,), session=session)[0]
        record = SimpleNamespace(
            attempt_id="guarded-attempt",
            state="dispatching",
            cancellation_requested=False,
            selected_target="exact-target",
            router_profile_id=self.profile.profile_id,
            router_profile_revision=self.profile.revision,
        )
        for mutation in ("cancel", "deadline", "deadline_at_exit", "presenter", "profile"):
            with self.subTest(mutation=mutation):
                cancellation = Event()
                clock = [1]

                def refresh(
                    _catalog,
                    *,
                    require_current,
                    deadline_ns,
                    mutation=mutation,
                    cancellation=cancellation,
                    clock=clock,
                    **_,
                ):
                    self.assertEqual(deadline_ns, 10)
                    require_current()
                    if mutation == "cancel":
                        cancellation.set()
                    elif mutation in {"deadline", "deadline_at_exit"}:
                        clock[0] = deadline_ns
                        if mutation == "deadline_at_exit":
                            return
                    elif mutation == "presenter":
                        surface_check.side_effect = RuntimeError("revoked presenter")
                    else:
                        profile_check.side_effect = RoutingSubmissionRejected()
                    require_current()

                with (
                    patch(
                        "branespace.app.services.agents.routing.storage.PrivateRoutingAttempts.get",
                        return_value=record,
                    ),
                    patch.object(
                        self.owner, "require_surface", return_value=self.surface
                    ) as surface_check,
                    patch.object(
                        self.owner, "_profile", return_value=self.profile
                    ) as profile_check,
                    patch(_OWNER + ".time.monotonic_ns", side_effect=lambda clock=clock: clock[0]),
                    patch(_OWNER + ".refresh_routed_catalogs", side_effect=refresh),
                    self.assertRaises((RoutingCatalogPreflightFailed, RuntimeError)) as caught,
                ):
                    self.owner._prepare_catalogs(
                        record,
                        self.profile,
                        self.candidate,
                        selected,
                        self.surface,
                        cancellation,
                        10,
                    )
                if mutation != "presenter":
                    self.assertEqual(
                        caught.exception.reason_code,
                        {
                            "cancel": "routing_catalog_cancelled",
                            "deadline": "routing_catalog_preparation_expired",
                            "deadline_at_exit": "routing_catalog_preparation_expired",
                            "profile": "routing_catalog_tools_changed",
                        }[mutation],
                    )
                self.assertEqual(self.service.get_session(session_id=self.session).turns, ())


class QueuedRoutingAcceptanceTests(unittest.TestCase):
    """Destination acceptance acknowledges the queue link in its own writer."""

    def fixture(self, *, legacy):
        from dataclasses import replace

        from tests.integration.agents.pending_inputs.test_routing_queue import RoutingQueueTests

        fixture = RoutingQueueTests()
        self.addCleanup(fixture.doCleanups)
        host, queue, item = fixture.fixture()
        host.service._execution_storage = replace(host.service._execution, _legacy_allowed=legacy)
        self.addCleanup(fixture.settle, host)
        return fixture, host, queue, item

    def dispatch(self, host, queue):
        queue._dispatch(queue.service.claim(host.session))
        self.assertTrue(host.started.wait(5))

    def receipt(self, queue, item):
        # A direct canonical read cannot repair a missing acceptance link.
        digest = routing_digest("pending-input-" + item.input_id)
        with queue.service.transaction(readonly=True) as store:
            current = store.get(item.input_id)
            route = store.route_by_request(digest)
        return current, route

    def test_destination_links_queue_before_any_settlement_visit(self):
        from branespace.app.services.agents.scheduling.storage import PrivateSchedules
        from branespace.data_layer.sqlite.agents.pending_inputs.personal import (
            SQLitePersonalPendingInputStore,
        )

        for legacy in (False, True):
            with self.subTest(legacy=legacy):
                fixture, host, queue, item = self.fixture(legacy=legacy)
                self.dispatch(host, queue)
                with (
                    patch.object(
                        PrivateSchedules,
                        "occurrences",
                        side_effect=AssertionError("schedule inventory"),
                    ),
                    patch.object(
                        SQLitePersonalPendingInputStore,
                        "list",
                        side_effect=AssertionError("queue inventory"),
                    ),
                ):
                    fixture.settle(host)
                current, route = self.receipt(queue, item)
                self.assertEqual((current.state, route.state), ("running", "submitted"))
                self.assertEqual(current.turn_id, route.turn_id)
                self.assertEqual(
                    host.service.get_session(session_id=host.session).summary.turn_count, 1
                )
                queue._owned_sessions.add(host.session)
                with patch.object(
                    queue.service, "content_transaction", wraps=queue.service.content_transaction
                ) as visits:
                    queue._settle_owned_handoffs()
                self.assertTrue(all(call.kwargs.get("readonly") for call in visits.call_args_list))
                self.assertNotIn(host.session, queue._owned_sessions)
                self.assertEqual(len(host.calls), 1)

    def test_destination_rechecks_changed_command_and_relation(self):
        for legacy in (False, True):
            for foreign in (False, True):
                for fact in ("command", "relation"):
                    with self.subTest(legacy=legacy, foreign=foreign, fact=fact):
                        fixture, host, queue, item = self.fixture(legacy=legacy)
                        self.dispatch(host, queue)
                        fixture.damage_input(host, item, fact=fact, foreign=foreign)
                        fixture.settle(host)
                        with routing_session(host.owner._execution, readonly=True) as (store, _):
                            route = store.by_request(
                                routing_digest("pending-input-" + item.input_id)
                            )
                        self.assertNotEqual(route.state, "submitted")
                        self.assertIsNone(route.turn_id)
                        self.assertEqual(
                            host.service.get_session(session_id=host.session).turns, ()
                        )
                        self.assertEqual(len(host.calls), 1)

    def test_failed_queue_link_rolls_back_turn_and_route_acceptance(self):
        from branespace.data_layer.sqlite.agents.pending_inputs.personal import (
            SQLitePersonalPendingInputStore,
        )

        original = SQLitePersonalPendingInputStore.advance
        for legacy in (False, True):
            with self.subTest(legacy=legacy):
                fixture, host, queue, item = self.fixture(legacy=legacy)
                self.dispatch(host, queue)
                linked = []

                def fail_link(store, record, *, _identity=item.input_id, _linked=linked, **changes):
                    result = original(store, record, **changes)
                    if record.input_id == _identity and changes.get("state") == "running":
                        _linked.append(result.turn_id)
                        raise RuntimeError("queue linkage acknowledgment unavailable")
                    return result

                with patch.object(SQLitePersonalPendingInputStore, "advance", fail_link):
                    fixture.settle(host)
                current, route = self.receipt(queue, item)
                self.assertEqual(len(linked), 1)
                self.assertEqual(current.state, "dispatching")
                self.assertIsNone(current.turn_id)
                self.assertNotEqual(route.state, "submitted")
                self.assertIsNone(route.turn_id)
                self.assertEqual(host.service.get_session(session_id=host.session).turns, ())
                self.assertEqual(len(host.calls), 1)

    def test_lost_destination_reply_preserves_atomic_receipt_without_replay(self):
        for legacy in (False, True):
            with self.subTest(legacy=legacy):
                fixture, host, queue, item = self.fixture(legacy=legacy)
                self.dispatch(host, queue)
                submit = host.sessions.submit_turn

                def lose_reply(*, _submit=submit, **request):
                    _submit(**request)
                    raise OSError("destination reply was lost")

                with patch.object(host.sessions, "submit_turn", side_effect=lose_reply):
                    fixture.settle(host)
                current, route = self.receipt(queue, item)
                self.assertEqual((current.state, route.state), ("running", "submitted"))
                self.assertEqual(current.turn_id, route.turn_id)
                queue._settle_routing(host.session)
                self.assertIsNone(queue.service.claim(host.session))
                self.assertEqual(
                    host.service.get_session(session_id=host.session).summary.turn_count, 1
                )
                self.assertEqual(len(host.calls), 1)


if __name__ == "__main__":
    unittest.main()
