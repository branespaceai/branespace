"""Public application acceptance and foreground claim use one canonical transaction."""

from __future__ import annotations

import base64
import hmac
import shutil
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack, closing, contextmanager
from dataclasses import replace
from unittest.mock import patch
from uuid import uuid4

from branespace.app.server.features.agents.agent_sessions.function_tools import (
    AppFunctionToolWebEndpoint,
)
from branespace.app.services.agents.runs.function_tools.inspection.turn_facts import (
    require_function_tool_turn,
)
from branespace.app.services.agents.runs.function_tools.preparation.authority import (
    capture_function_tool_initial_authority,
)
from branespace.app.services.agents.runs.sequential.http.owner import (
    initial_challenge as web_decision,
)
from branespace.app.services.agents.runs.sequential.preparation.initial.persistence import (
    read_durable_sequential_run_challenge,
)
from branespace.app.services.agents.sequential_presets.function_tool_authority import (
    FunctionToolProfileAuthority,
)
from branespace.app.services.agents.sessions.context.function_tool_context import (
    FunctionToolTurnContextUnavailable,
    prepare_function_tool_cli_turn,
    prepare_function_tool_web_turn,
)
from branespace.app.services.agents.sessions.contracts.errors import (
    AgentSessionConflict,
    AgentSessionError,
    AgentSessionOutcomeUnknown,
    AgentSessionUnavailable,
)
from branespace.app.services.agents.sessions.lifecycle.commands import AgentSessionService
from branespace.app.services.agents.sessions.lifecycle.submission import (
    submit_function_tool_cli_turn,
    submit_function_tool_web_turn,
)
from branespace.app.services.agents.sessions.personal import function_tools as selected_submission
from branespace.app.services.agents.sessions.projections.activity import AgentSessionActivityHub
from branespace.app.services.agents.sessions.runtime.function_tool_execution import (
    execute_function_tool_cli_turn,
    execute_function_tool_web_turn,
)
from branespace.app.services.agents.sessions.runtime.function_tool_preparation import (
    prepare_function_tool_cli_roles,
    prepare_function_tool_web_roles,
)
from branespace.app.services.agents.sessions.runtime.function_tool_web import (
    FunctionToolWebTurn,
    FunctionToolWebTurnDecisionConflict,
    FunctionToolWebTurnUnavailable,
)
from branespace.app.services.agents.tools.authority.operation_approval import (
    FunctionToolOperationReview,
)
from branespace.app.services.computer_executions.custody.gates import (
    ComputerExecutionProcessGates,
)
from branespace.app.services.governance.local_access.web_shell_presenter import (
    InMemoryWebShellPresenterRegistry,
    WebShellPresenterBootstrap,
    WebShellPresenterSession,
)
from branespace.data_layer.sqlite.agents.conversation_turns.store import SQLiteAgentSessionTurnStore
from branespace.data_layer.sqlite.agents.delegations.function_tool_turns import (
    function_tool_turn_by_id,
)
from branespace.data_layer.sqlite.database.manager import connect_existing_database, database_path
from branespace.data_layer.sqlite.transactions import unit_of_work as transactions
from branespace.kernel.domain.agents.sequential.admission.sequential_run_challenges import (
    SequentialRunApprovalDecisionValue,
)
from branespace.kernel.domain.agents.sessions.session_turns import AgentSessionTurnValidationError
from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes
from branespace.kernel.domain.substrate.json_values import to_json_compatible
from branespace.kernel.domain.tools.agent.authority.approvals import ToolOperationApproval
from branespace.surfaces.http.features.agents.agent_sessions.function_tool_contracts import (
    FunctionToolWebEndpointConflict,
    FunctionToolWebEndpointUnavailable,
)
from tests.integration.agents.function_tool_preparation.coordinators import (
    test_coordinator as run_fixture,
)
from tests.integration.agents.function_tool_preparation.profiles import (
    test_preparation as profile_fixture,
)
from tests.integration.agents.function_tool_preparation.profiles import (
    test_remote_authority as fixture,
)
from tests.integration.agents.runs.sequential.admission import test_http_preparation as web_fixture
from tests.integration.models.context.agent_fixture import (
    with_context_install,
    with_context_profile,
)
from tests.support.substrate.home import sqlite_storage_provider
from tests.unit.agents.run_contracts import test_function_tool_initial_challenges as consent_fixture
from tools.repository.repository_paths import REPOSITORY_ROOT


class FunctionToolHostedWebTurnTests(unittest.TestCase):
    def setUp(self, *, with_memory=False, tool_names=("first", "second"), explicit_initial=True):
        self.f = FunctionToolSubmissionTests()
        self.addCleanup(self.f.doCleanups)
        self.f.setUp(with_memory=with_memory, tool_names=tool_names)
        # The hosted service uses the same supplied source catalog for both
        # Agent roles and canonical conversation contracts.
        for plugin in ("core.conversations", "core.artifacts"):
            target = self.f.f.harness.root / plugin
            if not target.exists():
                shutil.copytree(REPOSITORY_ROOT / "plugins" / plugin, target)
        self.roles, self.registry = self.f.web_roles()
        self.h, self.session = self.f.f.harness, self.f.web_session
        self.before_jobs = self.h.store.list_jobs()
        grants = FunctionToolProfileAuthority(
            profile=self.roles.profile, computer=self.roles.computer, memory=self.roles.memory
        )
        self.addCleanup(grants.close)
        self.review_grants = grants
        review = grants.inspect()
        grants.authorize_all(
            grant_requirements_snapshot_id=review.grant_requirements_snapshot_id,
            expected_preset_revision=review.preset_revision,
            idempotency_key=str(uuid4()),
            command_origin="local.http",
        )
        self.surface = dict(
            authority_scope=self.session.authority_scope,
            shell_origin=self.session.shell_origin,
            presenter_session_id=self.session.presenter_session_id,
        )
        selectors = self.f.f.role_selectors()
        selectors.pop("predicate_count")
        self.computer_gates = ComputerExecutionProcessGates()
        self.addCleanup(self.computer_gates.finish_shutdown, timeout_seconds=1)
        self.addCleanup(self.computer_gates.begin_shutdown)
        self.hosted = FunctionToolWebTurn(
            **selectors,
            computer_process_gates=self.computer_gates,
            presenter_registry=self.registry,
            **self.surface,
            session_id=self.f.session_id,
            text_blocks=("Hosted submission",),
            idempotency_key=self.f.key,
            response_construction=(
                {
                    "schema_id": "agent.run.sequential.response_construction_selection.v1",
                    "schema_version": 1,
                    "operator_provider_ids": [],
                }
                if explicit_initial
                else None
            ),
        )
        self.addCleanup(self.hosted.close)

    def prepared(self):
        accepted = self.hosted.submit(**self.surface)
        self.assertFalse(accepted.duplicate)
        self.assertEqual(accepted.turn.state, "running")
        initial = self.hosted.wait_for_initial(wait_ms=30_000, **self.surface)
        while initial.state == "preparing":
            updated = self.hosted.wait_for_initial(
                after_revision=initial.revision, wait_ms=30_000, **self.surface
            )
            self.assertGreater(updated.revision, initial.revision)
            initial = updated
        self.assertEqual(initial.state, "prepared")
        self.assertEqual(initial.turn_id, accepted.turn.turn_id)
        return accepted.turn, initial

    def inputs(self, initial, *, decision=SequentialRunApprovalDecisionValue.DENY):
        packet = initial.prepare_result.challenge_packet
        challenge = read_durable_sequential_run_challenge(
            app_home=self.h.home, challenge_id=packet.challenge_id
        )
        return dict(
            **self.surface,
            challenge_packet=packet,
            decision=decision,
            presenter_proof=web_fixture._proof(
                challenge=challenge, session=self.session, decision=decision
            ),
            idempotency_key=str(uuid4()),
        )

    def terminal(self, initial):
        current = initial
        while current.state in ("preparing", "prepared", "running"):
            next_snapshot = self.hosted.wait_for_initial(
                after_revision=current.revision, wait_ms=30_000, **self.surface
            )
            self.assertGreater(next_snapshot.revision, current.revision)
            current = next_snapshot
        return current

    def test_signed_denial_finishes_canonical_turn_without_a_run_or_effect(self):
        before = self.h.events.list_events()
        with self.assertRaises(FunctionToolWebTurnUnavailable):
            self.hosted.submit(**(self.surface | {"shell_origin": "https://foreign.invalid"}))
        self.assertIsNone(self.hosted._thread)
        self.assertEqual(self.h.events.list_events(), before)
        turn, initial = self.prepared()
        inputs = self.inputs(initial)
        invalid = inputs | {
            "presenter_proof": replace(inputs["presenter_proof"], mac="hmac-sha256:" + "0" * 64)
        }
        self.assertEqual(self.hosted.decide_initial(**invalid).state, "rejected")
        with self.assertRaises(FunctionToolWebTurnDecisionConflict):
            self.hosted.decide_initial(**inputs)
        inputs["idempotency_key"] = str(uuid4())
        receipt = self.hosted.decide_initial(**inputs)
        self.assertEqual(receipt.state, "denied")
        terminal = self.terminal(initial)
        self.assertEqual(terminal.state, "finished")
        self.assertIsNone(terminal.prepare_result)
        self.assertFalse(terminal.tool_presenter_ready)
        current = self.f.sessions.get_turn(session_id=self.f.session_id, turn_id=turn.turn_id)
        self.assertEqual(current.state, "failed")
        self.assertIsNone(current.job_id)
        self.assertIsNone(current.run_id)
        self.assertEqual(self.h.store.list_jobs(), self.before_jobs)
        self.assertEqual(self.h.requests(), [])
        self.assertFalse(self.h.computer_calls.exists())
        before = self.h.events.list_events()
        self.assertEqual(self.hosted.decide_initial(**inputs), receipt)
        self.assertEqual(self.h.events.list_events(), before)
        self.hosted.close()
        self.assertFalse(self.hosted._thread.is_alive())

    def test_shutdown_at_worker_handoff_preserves_an_unknown_zero_move_run(self):
        turn, initial = self.prepared()

        def close_before_execution(custody, **options):
            self.hosted.begin_shutdown()
            return execute_function_tool_web_turn(custody, **options)

        with patch(
            "branespace.app.services.agents.sessions.runtime.function_tool_web.execute_function_tool_web_turn",
            side_effect=close_before_execution,
        ):
            receipt = self.hosted.decide_initial(
                **self.inputs(initial, decision=SequentialRunApprovalDecisionValue.APPROVE)
            )
            self.assertEqual(receipt.state, "initialized")
            self.assertEqual(self.terminal(initial).state, "outcome_unknown")
            self.hosted.close()
        current = self.f.sessions.get_turn(session_id=self.f.session_id, turn_id=turn.turn_id)
        self.assertEqual(current.state, "outcome_unknown")
        self.assertEqual(current.job_id, receipt.job_id)
        self.assertEqual(current.run_id, receipt.run_id)
        self.assertEqual(self.h.store.list_moves_for_run(current.run_id), ())
        self.assertEqual(self.h.requests(), [])
        self.assertFalse(self.h.computer_calls.exists())

    def test_pending_cancellation_settles_the_turn_without_consuming_initial_consent(self):
        turn, initial = self.prepared()
        before = self.h.events.list_events()
        self.assertEqual(self.hosted.submit(**self.surface).turn.turn_id, turn.turn_id)
        self.assertEqual(self.h.events.list_events(), before)
        self.f.sessions.cancel_turn(
            session_id=self.f.session_id,
            turn_id=turn.turn_id,
            command_origin="local.http",
            authority_scope=self.surface["authority_scope"],
            idempotency_key=str(uuid4()),
        )
        self.assertEqual(self.terminal(initial).state, "finished")
        current = self.f.sessions.get_turn(session_id=self.f.session_id, turn_id=turn.turn_id)
        self.assertEqual(current.state, "cancelled")
        self.assertIsNone(current.job_id)
        challenge = read_durable_sequential_run_challenge(
            app_home=self.h.home,
            challenge_id=initial.prepare_result.challenge_packet.challenge_id,
        )
        self.assertEqual(challenge.state.value, "prepared")
        self.assertEqual(self.h.store.list_jobs(), self.before_jobs)
        self.assertEqual(self.h.requests(), [])

    def test_host_close_releases_pending_custody_and_never_approves_the_request(self):
        turn, initial = self.prepared()
        self.hosted.close()
        self.assertFalse(self.hosted._thread.is_alive())
        current = self.f.sessions.get_turn(session_id=self.f.session_id, turn_id=turn.turn_id)
        self.assertEqual(current.state, "failed")
        self.assertIsNone(current.job_id)
        self.assertIsNone(self.hosted._initial_owner)
        self.assertIsNone(self.hosted._blocks)
        challenge = read_durable_sequential_run_challenge(
            app_home=self.h.home,
            challenge_id=initial.prepare_result.challenge_packet.challenge_id,
        )
        self.assertEqual(challenge.state.value, "prepared")
        self.assertEqual(self.h.store.list_jobs(), self.before_jobs)
        self.assertEqual(self.h.requests(), [])

    def test_lost_initial_decision_acknowledgement_preserves_uncertainty_without_retry(self):
        turn, initial = self.prepared()
        inputs = self.inputs(initial, decision=SequentialRunApprovalDecisionValue.APPROVE)
        original = web_decision.apply_verified_web_sequential_run_challenge_decision_with_receipt

        def lost(**kwargs):
            original(**kwargs)
            raise ValueError("fixture_lost_web_cas_acknowledgement")

        with patch.object(
            web_decision, "apply_verified_web_sequential_run_challenge_decision_with_receipt", lost
        ):
            receipt = self.hosted.decide_initial(**inputs)
        self.assertEqual(receipt.state, "outcome_unknown")
        self.assertEqual(self.terminal(initial).state, "outcome_unknown")
        current = self.f.sessions.get_turn(session_id=self.f.session_id, turn_id=turn.turn_id)
        self.assertEqual(current.state, "outcome_unknown")
        self.assertIsNone(current.job_id)
        challenge = read_durable_sequential_run_challenge(
            app_home=self.h.home,
            challenge_id=initial.prepare_result.challenge_packet.challenge_id,
        )
        self.assertEqual(challenge.state.value, "approved")
        before = self.h.events.list_events()
        self.assertEqual(self.hosted.decide_initial(**inputs), receipt)
        self.assertEqual(self.h.events.list_events(), before)
        self.assertEqual(self.h.store.list_jobs(), self.before_jobs)
        self.assertEqual(self.h.requests(), [])


class FunctionToolHostedWebEndpointTests(unittest.TestCase):
    def setUp(self, *, with_memory=False, tool_names=("first", "second")):
        self.f = FunctionToolHostedWebTurnTests()
        self.addCleanup(self.f.doCleanups)
        worker_source = run_fixture.worker_fixture.WORKER_SOURCE
        if with_memory:
            worker_source = worker_source.replace(
                "    transcript = None",
                "    memory = context.recall_bound_memory()\n"
                "    base = tuple(item['handle'] for item in memory['items']) + base\n"
                "    transcript = None",
            )
        with (
            patch.object(
                profile_fixture.options_fixture,
                "_install",
                with_context_install(
                    profile_fixture.options_fixture._install, expand_tool_result=False
                ),
            ),
            patch.object(
                profile_fixture.FunctionToolProfilePreparationTests,
                "harness",
                with_context_profile(profile_fixture.FunctionToolProfilePreparationTests.harness),
            ),
            patch.object(
                run_fixture.model_fixture,
                "WORKER_SOURCE",
                worker_source.replace(
                    "    transcript = None",
                    "    context.emit_activity('status', {'message': 'Inspecting the selected tool.'})\n"
                    "    context.emit_activity('reasoning_summary', {'summary': 'Checking the result.'})\n"
                    "    transcript = None",
                ),
            ),
        ):
            self.f.setUp(with_memory=with_memory, tool_names=tool_names, explicit_initial=False)
        if with_memory:
            # These owners reviewed saved grants; the HTTP endpoint prepares
            # its own execution roles. Do not retain their Memory read fences.
            self.f.review_grants.close()
            self.f.f.web_roles_lifetime.close()
            self.f.f.f.grants.close()
            self.f.f.f.grant_roles_lifetime.close()
        self.h, self.surface = self.f.h, self.f.surface
        self.activity_hub = AgentSessionActivityHub()
        self.endpoint = AppFunctionToolWebEndpoint(
            storage_provider=sqlite_storage_provider(self.h.home),
            app_home=self.h.home,
            plugin_source_roots=self.f.roles.profile.source_roots,
            mounted_runtime=self.f.roles.profile.mounted_runtime,
            remote_catalog=self.f.f.f.catalog,
            presenter_registry=self.f.registry,
            shell_origin=self.surface["shell_origin"],
            computer_process_gates=self.f.computer_gates,
            activity_hub=self.activity_hub,
        )
        self.addCleanup(self.endpoint.close)

    def submit(self, **changes):
        return self.endpoint.submit(
            **(
                dict(
                    **self.surface,
                    session_id=self.f.f.session_id,
                    preset_id=self.f.roles.profile.record.preset_id,
                    expected_revision=self.f.roles.profile.record.revision,
                    text_blocks=("Use the selected tool, then answer.",),
                    computer_allowance=1,
                    delegation_lifetime_seconds=600,
                    idempotency_key=self.f.f.key,
                )
                | changes
            )
        )

    def initial(self, turn, revision=0):
        return self.endpoint.initial(
            **self.surface,
            session_id=turn.session_id,
            turn_id=turn.turn_id,
            after_revision=revision,
            wait_ms=30_000,
        )

    def test_hosted_endpoint_completes_the_real_model_tool_model_worker_flow(self):
        self.exercise_hosted_tool_worker(retire=False)

    def exercise_hosted_tool_worker(
        self,
        *,
        retire,
        after_tool=None,
        expected_state="completed",
        expected_model_calls=2,
        terminal_from_history=False,
        remember_scope=None,
        tool_decision="approve",
    ):
        alias = self.f.roles.profile.record.document.function_tool_bindings.bindings[
            0
        ].definition.payload["tool_alias"]
        responses = [
            {
                "schema_version": 1,
                "response_kind": "tool_proposal",
                "proposal": {
                    "tool_alias": alias,
                    "arguments_json": '{"message":"hosted Web argument"}',
                },
            },
            run_fixture.worker_fixture.FINAL,
        ]
        if tool_decision == "deny":
            # The model proposes the declined tool again before its final answer.
            responses.insert(1, responses[0])
        original = run_fixture.FunctionToolWorkerHostSession.invoke_bound_tool_model_inference

        def model(host, **values):
            self.h.set_response(responses.pop(0))
            return original(host, **values)

        with (
            patch.object(
                run_fixture.FunctionToolWorkerHostSession,
                "invoke_bound_tool_model_inference",
                model,
            ),
            run_fixture.fault_server(
                self.f.f.f.http,
                lambda body, _: run_fixture.reply(
                    body, {"content": [{"type": "text", "text": "hosted Web result"}]}
                ),
            ) as seen,
        ):
            submitted = self.submit()
            turn = submitted.turn
            self.assertEqual(
                turn.execution_profile, self.f.roles.profile.record.document.execution_profile
            )
            self.assertEqual(self.submit(), submitted)
            with self.assertRaises(FunctionToolWebEndpointConflict):
                self.submit(text_blocks=("A different request",))
            initial = self.initial(turn)
            while initial["state"] == "preparing":
                updated = self.initial(turn, initial["revision"])
                self.assertGreater(updated["revision"], initial["revision"])
                initial = updated
            self.assertEqual(initial["state"], "running")
            self.assertIsNone(initial["prepare_result"])
            bound_events = [
                event
                for event in self.h.events.list_events()
                if event.event_type == "kernel.conversation.turn.agent_run_bound"
                and event.payload["turn_id"] == turn.turn_id
            ]
            self.assertEqual(len(bound_events), 1)
            challenge_id = bound_events[0].payload["initial_challenge_id"]
            challenge = read_durable_sequential_run_challenge(
                app_home=self.h.home, challenge_id=challenge_id
            )
            self.assertEqual(challenge.state.value, "consumed")
            self.assertEqual(challenge.payload["run_id"], initial["run_id"])
            current = initial
            while current["state"] == "running" and not current["tool_presenter_ready"]:
                updated = self.initial(turn, current["revision"])
                self.assertGreater(updated["revision"], current["revision"])
                current = updated
            self.assertTrue(current["tool_presenter_ready"])
            job_id = current["job_id"]
            with self.assertRaises(FunctionToolWebEndpointUnavailable):
                self.endpoint.tool_session(
                    **(self.surface | {"shell_origin": "http://127.0.0.1:1"}), job_id=job_id
                )
            delivered = self.endpoint.tool_session(**self.surface, job_id=job_id)
            metadata = delivered["session"]
            self.assertNotIn("presenter_session_key", metadata)
            self.assertEqual(metadata["job_id"], job_id)
            self.assertEqual(
                metadata["parent_presenter_session_id"], self.f.session.presenter_session_id
            )
            # Independently implement the public browser derivation, using only
            # its retained parent key and the HTTP descriptor.
            parent_key = base64.urlsafe_b64decode(self.f.session.presenter_session_key + "=")
            derived = hmac.digest(
                parent_key,
                b"agent.run.web_shell_tool_operation_session_key.v1\0"
                + canonical_json_bytes(metadata)
                + b"\x01",
                "sha256",
            )
            session = WebShellPresenterSession(
                presenter_session_key=base64.urlsafe_b64encode(derived)
                .rstrip(b"=")
                .decode("ascii"),
                **{
                    name: metadata[name]
                    for name in (
                        "presenter_session_id",
                        "shell_origin",
                        "actor_id",
                        "authority_scope",
                        "issued_at",
                        "expires_at",
                    )
                },
            )
            tool_surface = dict(
                **self.surface,
                job_id=job_id,
                tool_presenter_session_id=session.presenter_session_id,
            )
            pending = self.endpoint.tool_approval(**tool_surface, after_revision=0, wait_ms=30_000)
            self.assertEqual(pending["state"], "pending")
            self.assertEqual(len(seen), 0)
            review = FunctionToolOperationReview(
                ToolOperationApproval(pending["approval"]), pending["rendering"]
            )
            signer = run_fixture.approval_fixture.RemoteToolOperationReviewTests()
            signer.session = session
            proof_args = {}
            if remember_scope is not None:
                self.assertIn(remember_scope, pending["remember_scopes"])
                proof_args = {
                    "schema_id": "agent.run.web_shell_tool_operation_presenter_proof.v2",
                    "remember_scope": remember_scope,
                }
            decision = dict(
                **tool_surface,
                run_id=review.approval.payload["run_id"],
                worker_generation=review.approval.payload["worker_generation"],
                approval_id=pending["approval_id"],
                approval_revision=pending["approval_revision"],
                decision=tool_decision,
                presenter_proof=to_json_compatible(
                    signer.proof(review, decision=tool_decision, **proof_args).payload
                ),
                idempotency_key=str(uuid4()),
                wait_ms=30_000,
            )
            if retire:
                with self.assertRaises(FunctionToolWebEndpointUnavailable):
                    self.endpoint.retire_tool_session(
                        **(tool_surface | {"tool_presenter_session_id": str(uuid4())})
                    )
                self.assertIsNotNone(
                    self.f.registry.resolve_tool_operation_session(
                        job_id=job_id, presenter_session_id=session.presenter_session_id
                    )
                )
                retired = self.endpoint.retire_tool_session(**tool_surface)
                self.assertTrue(retired["retired"])
                self.assertEqual(retired["presenter_session_id"], session.presenter_session_id)
                with self.assertRaises(FunctionToolWebEndpointUnavailable):
                    self.endpoint.decide_tool(**decision)
                with self.assertRaises(FunctionToolWebEndpointUnavailable):
                    self.endpoint.tool_session(**self.surface, job_id=job_id)
            else:
                receipt = self.endpoint.decide_tool(**decision)
                self.assertEqual(
                    receipt["state"], {"approve": "approved", "deny": "denied"}[tool_decision]
                )
                if after_tool is not None:
                    after_tool(turn, challenge_id)
            if terminal_from_history:
                # Scheduled custody may retire as soon as the durable turn
                # settles. Its completion does not depend on a live control poll.
                deadline = time.monotonic() + 10
                while time.monotonic() < deadline:
                    terminal = self.f.f.sessions.get_turn(
                        session_id=turn.session_id, turn_id=turn.turn_id
                    )
                    if terminal.state in {"completed", "failed", "cancelled", "outcome_unknown"}:
                        break
                    time.sleep(0.02)
                else:
                    self.fail("The admitted turn did not settle in durable history.")
            else:
                while current["state"] == "running":
                    updated = self.initial(turn, current["revision"])
                    self.assertGreater(updated["revision"], current["revision"])
                    current = updated
                self.assertEqual(current["state"], "finished")
        canonical = self.f.f.sessions.get_turn(session_id=turn.session_id, turn_id=turn.turn_id)
        self.assertEqual(canonical.state, expected_state)
        self.assertEqual(canonical.execution_profile, turn.execution_profile)
        self.assertEqual(
            canonical.output_text_blocks,
            (run_fixture.worker_fixture.FINAL["assistant_text"],)
            if expected_state == "completed"
            else (),
        )
        self.assertEqual(len(seen), 0 if retire or tool_decision == "deny" else 1)
        self.assertEqual(len(self.h.requests()), expected_model_calls)
        self.assertIsNone(
            self.f.registry.resolve_tool_operation_session(
                job_id=job_id, presenter_session_id=session.presenter_session_id
            )
        )
        self.assertNotIn(session.presenter_session_key, repr(self.h.events.list_events()))
        self.assertNotIn(session.presenter_session_key, repr(self.h.requests()))


class FunctionToolPresenterConcurrencyTests(unittest.TestCase):
    setUp = FunctionToolHostedWebEndpointTests.setUp

    def test_presenter_read_can_finish_while_another_submission_owns_the_endpoint_lock(self):
        with ThreadPoolExecutor(max_workers=1) as pool, self.endpoint._lock:
            checked = pool.submit(self.endpoint.require_surface, **self.surface)
            self.assertEqual(checked.result(timeout=3), self.surface)
        self.endpoint.close()
        with self.assertRaises(FunctionToolWebEndpointUnavailable):
            self.endpoint.require_surface(**self.surface)


class FunctionToolSubmissionTests(unittest.TestCase):
    def setUp(self, *, with_memory=False, tool_names=("first", "second")):
        self.f = fixture.RemoteFunctionToolAuthorityTests()
        self.addCleanup(self.f.doCleanups)
        self.f.setUp(with_memory=with_memory, tool_names=tool_names)
        self.sessions = AgentSessionService(
            app_home=self.f.profile.home,
            plugin_source_roots=(REPOSITORY_ROOT / "plugins",),
        )
        self.addCleanup(self.sessions.close)
        created = self.sessions.create_session(
            command_origin="local.cli",
            authority_scope=f"app_home:{self.sessions.app_home}",
            idempotency_key=str(uuid4()),
        )
        self.session_id = created.session.session_id
        self.generation, self.key = str(uuid4()), str(uuid4())

    def submit(self, **changes):
        return submit_function_tool_cli_turn(
            **(
                {
                    "service": self.sessions,
                    "profile": self.f.profile,
                    "session_id": self.session_id,
                    "text_blocks": ("  Inspect this.\n", " "),
                    "generation_id": self.generation,
                    "idempotency_key": self.key,
                }
                | changes
            )
        )

    def web_roles(self):
        origin, scope = "http://127.0.0.1:18873", f"app_home:{self.sessions.app_home}"
        generation = self.f.profile.mounted_runtime.computer_resources.host_generation_id
        registry = InMemoryWebShellPresenterRegistry(
            host_generation_id=generation,
            shell_origin=origin,
            actor_id="local.node.operator",
            authority_scope=scope,
        )
        self.addCleanup(registry.close)
        session = registry.redeem(
            bootstrap=WebShellPresenterBootstrap(handoff_code=registry.handoff_code),
            shell_origin=origin,
            actor_id="local.node.operator",
            authority_scope=scope,
            host_generation_id=generation,
        )
        self.web_session = session
        self.web_roles_lifetime = self.enterContext(ExitStack())
        roles = self.web_roles_lifetime.enter_context(
            prepare_function_tool_web_roles(
                **self.f.role_selectors(),
                verified_authority_scope=scope,
                shell_origin=origin,
                presenter_registry=registry,
                presenter_session_id=session.presenter_session_id,
            )
        )
        return roles, registry

    def submit_web(self, roles, **changes):
        return submit_function_tool_web_turn(
            **(
                dict(
                    service=self.sessions,
                    roles=roles,
                    session_id=self.session_id,
                    text_blocks=("  Inspect the Web submission.\n", " "),
                    generation_id=self.generation,
                    idempotency_key=self.key,
                )
                | changes
            )
        )

    def test_web_turn_acceptance_and_canonical_context_keep_the_actual_presenter(self):
        roles, _ = self.web_roles()
        grants = FunctionToolProfileAuthority(profile=roles.profile, computer=roles.computer)
        self.addCleanup(grants.close)
        review = grants.inspect()
        grants.authorize_all(
            grant_requirements_snapshot_id=review.grant_requirements_snapshot_id,
            expected_preset_revision=review.preset_revision,
            idempotency_key=str(uuid4()),
            command_origin="local.http",
        )
        result, claimed = self.submit_web(roles)
        self.assertFalse(result.duplicate)
        self.assertEqual(claimed.revision, 2)
        self.assertEqual(claimed.command_origin, "local.http")
        self.assertEqual(claimed.web_presenter_session_id, roles._surface.presenter_session_id)
        self.assertIsNone(self.sessions.claim_next_turn(generation_id=str(uuid4())))
        _, request, _ = consent_fixture.payloads(claimed.execution_profile)
        prepared = prepare_function_tool_web_turn(
            roles=roles, claimed=claimed, computer_predicates=request["computer_predicates"]
        )
        self.assertIsNotNone(capture_function_tool_initial_authority(prepared))
        plan = prepared.prepare_result.plan.payload
        self.assertEqual(plan["command_origin"], claimed.command_origin)
        self.assertEqual(plan["presenter_session_id"], claimed.web_presenter_session_id)
        self.assertEqual(
            [block["text"] for block in plan["request"]["goal"]],
            ["  Inspect the Web submission.\n", " "],
        )
        self.assertEqual(plan["computer_cwd"], str(prepared.operation_workspace.work))
        before = self.f.harness.events.list_events()
        duplicate, another_claim = self.submit_web(roles, generation_id=str(uuid4()))
        self.assertTrue(duplicate.duplicate)
        self.assertEqual(duplicate.turn.turn_id, claimed.turn_id)
        self.assertIsNone(another_claim)
        self.assertEqual(self.f.harness.events.list_events(), before)
        self.assertEqual(self.f.harness.requests(), [])
        self.assertFalse(self.f.harness.computer_calls.exists())

    def test_web_presenter_loss_before_acceptance_or_after_claim_rolls_back_the_turn(self):
        with self.sessions._execution.provider.session(readonly=True) as session:
            content_store = type(session.structured_content)
        original_store = content_store.publish
        original_claim = SQLiteAgentSessionTurnStore.mark_running
        for stage in ("input", "claim"):
            with self.subTest(stage=stage):
                roles, registry = self.web_roles()

                def store(*args, fault_stage=stage, presenter_registry=registry, **kwargs):
                    stored = original_store(*args, **kwargs)
                    if fault_stage == "input":
                        presenter_registry.close()
                    return stored

                def claim(store, *, fault_stage=stage, presenter_registry=registry, **kwargs):
                    claimed = original_claim(store, **kwargs)
                    if fault_stage == "claim":
                        presenter_registry.close()
                    return claimed

                before = self.f.harness.events.list_events()
                with (
                    patch.object(content_store, "publish", store),
                    patch.object(SQLiteAgentSessionTurnStore, "mark_running", claim),
                    self.assertRaises(AgentSessionError),
                ):
                    self.submit_web(roles)
                self.assertEqual(self.f.harness.events.list_events(), before)
                self.assertIsNone(self.sessions.claim_next_turn(generation_id=str(uuid4())))
        # Proven rollback releases the exact idempotency reservation.
        roles, _ = self.web_roles()
        result, claimed = self.submit_web(roles)
        self.assertFalse(result.duplicate)
        self.assertEqual(claimed.revision, 2)
        self.assertEqual(self.f.harness.requests(), [])

    def test_foreign_or_cli_presenter_cannot_materialize_web_turn_context(self):
        cli = self.enterContext(prepare_function_tool_cli_roles(**self.f.role_selectors()))
        before = self.f.harness.events.list_events()
        with self.assertRaises(AgentSessionConflict):
            self.submit_web(cli)
        self.assertEqual(self.f.harness.events.list_events(), before)
        roles, registry = self.web_roles()
        _, claimed = self.submit_web(roles)
        foreign, _ = self.web_roles()
        _, request, _ = consent_fixture.payloads(claimed.execution_profile)
        predicates = request["computer_predicates"]
        before = self.f.harness.events.list_events()
        with patch.object(AgentSessionService, "read_submitted_text_blocks") as read:
            for selected in (cli, foreign):
                with (
                    self.subTest(selected=selected),
                    self.assertRaises(FunctionToolTurnContextUnavailable),
                ):
                    prepare_function_tool_web_turn(
                        roles=selected, claimed=claimed, computer_predicates=predicates
                    )
            with self.assertRaises(FunctionToolTurnContextUnavailable):
                prepare_function_tool_cli_turn(
                    profile=roles.profile,
                    computer=roles.computer,
                    claimed=claimed,
                    computer_predicates=predicates,
                )
            registry.close()
            with self.assertRaises(FunctionToolTurnContextUnavailable):
                prepare_function_tool_web_turn(
                    roles=roles, claimed=claimed, computer_predicates=predicates
                )
            read.assert_not_called()
        self.assertEqual(self.f.harness.events.list_events(), before)
        self.assertFalse((self.sessions.app_home / "agent-session-workspaces").exists())
        self.assertEqual(self.f.harness.requests(), [])

    def test_saved_profile_is_atomically_accepted_claimed_and_prepared_without_queue_race(self):
        with self.assertRaises(AgentSessionConflict):
            self.sessions.submit_turn(
                session_id=self.session_id,
                preset_id=self.f.profile.record.preset_id,
                preset_revision=self.f.profile.record.revision,
                model_id=None,
                text_blocks=("No implicit profile switch",),
                command_origin="local.cli",
                authority_scope=f"app_home:{self.sessions.app_home}",
                idempotency_key=str(uuid4()),
            )
        result, claimed = self.submit()
        self.assertFalse(result.duplicate)
        self.assertEqual(result.turn.state, "running")
        self.assertEqual(claimed.revision, 2)
        self.assertEqual(claimed.claimed_generation_id, self.generation)
        self.assertEqual(claimed.selection.preset_id, self.f.profile.record.preset_id)
        self.assertEqual(
            claimed.execution_profile, self.f.profile.record.document.execution_profile
        )
        self.assertEqual(
            claimed.conversation_authority_agent_provider_id, claimed.selection.agent_provider_id
        )
        with closing(
            connect_existing_database(database_path(self.sessions.app_home))
        ) as connection:
            rows = function_tool_turn_by_id(connection, turn_id=claimed.turn_id)
        self.assertEqual(require_function_tool_turn(rows), claimed)
        self.assertEqual(len(rows.lifecycle), 2)
        self.assertIsNone(self.sessions.claim_next_turn(generation_id=str(uuid4())))
        self.f.authorize(self.f.grants.inspect())
        _, request, _ = consent_fixture.payloads(claimed.execution_profile)
        prepared = prepare_function_tool_cli_turn(
            profile=self.f.profile,
            computer=self.f.computer,
            claimed=claimed,
            computer_predicates=request["computer_predicates"],
        )
        self.assertIsNotNone(capture_function_tool_initial_authority(prepared))
        self.assertEqual(
            [block["text"] for block in prepared.prepare_result.plan.payload["request"]["goal"]],
            ["  Inspect this.\n", " "],
        )
        before = self.f.harness.events.list_events()
        duplicate, another_claim = self.submit(generation_id=str(uuid4()))
        self.assertTrue(duplicate.duplicate)
        self.assertEqual(duplicate.turn.turn_id, result.turn.turn_id)
        self.assertIsNone(another_claim)
        self.assertEqual(self.f.harness.events.list_events(), before)
        self.assertEqual(self.f.harness.requests(), [])

    def test_failed_foreground_claim_rolls_back_acceptance_and_idempotency_together(self):
        before = self.f.harness.events.list_events()
        with (
            patch.object(
                SQLiteAgentSessionTurnStore,
                "mark_running",
                side_effect=AgentSessionTurnValidationError("fixture_claim_failure"),
            ),
            self.assertRaises(AgentSessionUnavailable),
        ):
            self.submit()
        self.assertEqual(self.f.harness.events.list_events(), before)
        self.assertIsNone(self.sessions.claim_next_turn(generation_id=str(uuid4())))
        result, claimed = self.submit()
        self.assertFalse(result.duplicate)
        self.assertEqual(claimed.revision, 2)
        self.assertEqual(self.f.harness.requests(), [])

    def test_lost_rollback_acknowledgement_is_unknown_without_a_replayed_claim(self):
        original = transactions.rollback_active_transaction
        attempts = []

        def lost(connection, **options):
            original(connection, **options)
            attempts.append(True)
            raise RuntimeError("fixture_rollback_ack_lost")

        before = self.f.harness.events.list_events()
        with (
            patch.object(
                SQLiteAgentSessionTurnStore,
                "mark_running",
                side_effect=AgentSessionTurnValidationError("fixture_claim_failure"),
            ) as claim,
            patch.object(transactions, "rollback_active_transaction", lost),
            self.assertRaises(AgentSessionOutcomeUnknown),
        ):
            self.submit()
        claim.assert_called_once()
        self.assertEqual(attempts, [True])
        self.assertEqual(self.f.harness.events.list_events(), before)
        self.assertEqual(self.f.harness.requests(), [])

    def test_profile_changed_during_submission_cannot_accept_or_claim_the_turn(self):
        original = selected_submission.personal_turn_session

        @contextmanager
        def changed(*args, **kwargs):
            # A competing Profile commit wins before this owner acquires its
            # selected writer. Updates cannot interleave inside that writer.
            profile_fixture.FunctionToolProfilePreparationTests.replace_profile(
                self.f,
                self.f.harness,
                display_name="Changed during submission",
            )
            with original(*args, **kwargs) as session:
                yield session

        with (
            patch.object(selected_submission, "personal_turn_session", changed),
            self.assertRaises(AgentSessionConflict),
        ):
            self.submit()
        with closing(
            connect_existing_database(database_path(self.sessions.app_home))
        ) as connection:
            self.assertIsNone(
                SQLiteAgentSessionTurnStore(connection).active_for_conversation(self.session_id)
            )
        self.assertEqual(self.f.harness.requests(), [])


class FunctionToolPublicRunTests(unittest.TestCase):
    def test_public_session_submission_completes_a_real_model_tool_model_turn(self):
        run = run_fixture.FunctionToolCoordinatorTests()
        self.addCleanup(run.doCleanups)
        from tests.integration.models.context.agent_fixture import setup_context_worker

        setup_context_worker(
            run, lambda owner: owner.setUp(public_submission=True), expand_tool_result=False
        )
        terminal, requests = run.execute(runner=execute_function_tool_cli_turn)
        self.assertEqual(terminal.state, "completed")
        self.assertEqual(terminal.revision, 4)
        self.assertEqual(terminal.turn_id, run.f.turn.turn_id)
        self.assertEqual(len(requests), 1)
        self.assertEqual(len(run.f.owner.harness.requests()), 2)
        service = AgentSessionService(
            app_home=run.f.prepared.profile.home,
            plugin_source_roots=(REPOSITORY_ROOT / "plugins",),
        )
        self.addCleanup(service.close)
        self.assertEqual(
            service._turn_view(terminal).output_text_blocks,
            (run_fixture.worker_fixture.FINAL["assistant_text"],),
        )
        with closing(connect_existing_database(database_path(service.app_home))) as connection:
            rows = function_tool_turn_by_id(connection, turn_id=terminal.turn_id)
        self.assertEqual(require_function_tool_turn(rows), terminal)
