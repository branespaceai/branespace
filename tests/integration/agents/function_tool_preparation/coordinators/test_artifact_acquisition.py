"""Opt-in R&D HTTP rehearsal with a normally installed supported computer plugin.

Set BRANESPACE_ARTIFACT_COMPUTER_PLUGIN_ROOT to the explicit plugin directory.
Model and Engine decisions are deterministic fixtures; approval, provider worker,
artifact custody, model materialization and Run closure use their real owners.
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import hmac
import json
import os
import shutil
import tempfile
import time
import unittest
from functools import partial
from pathlib import Path
from queue import Queue
from unittest.mock import patch
from uuid import uuid4

from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes
from branespace.kernel.domain.tools.agent.authority.scopes import (
    INSTRUCTION_CONTEXT_FUNCTION_TOOLS_PROFILE,
    OPTIONAL_CONTEXT_FUNCTION_TOOLS_PROFILE,
    UNIFIED_FUNCTION_TOOLS_PROFILE,
)
from tests.integration.agents.function_tool_preparation.coordinators import (
    test_coordinator as run_fixture,
)
from tests.integration.agents.function_tool_preparation.profiles import (
    test_preparation as profile_fixture,
)
from tests.integration.agents.function_tool_preparation.submissions import (
    test_submission,
)
from tests.integration.agents.function_tool_preparation.submissions import (
    test_web_controls as web_fixture,
)

PLUGIN_ROOT_ENV = "BRANESPACE_ARTIFACT_COMPUTER_PLUGIN_ROOT"
ENGINE_ROOT_ENV = "BRANESPACE_ARTIFACT_ENGINE_PLUGIN_ROOT"


def _proof(session, approval, decision):
    value = {
        "schema_id": "agent.run.web_shell_computer_artifact_presenter_proof.v1",
        "schema_version": 1,
        "target_kind": "computer_artifact",
        "stage": approval["stage"],
        "decision": decision,
        **{
            key: approval[key]
            for key in (
                "approval_id",
                "challenge_id",
                "presenter_session_id",
                "canonical_request_digest",
                "trusted_rendering_digest",
            )
        },
        "fingerprint": approval["trusted_rendering_digest"].removeprefix("sha256:")[:16],
        **{key: session[key] for key in ("actor_id", "authority_scope", "shell_origin")},
        "issued_at": approval["issued_at"],
        "expires_at": approval["deadline"],
        "presenter_nonce": approval["nonce"],
    }
    preimage = (value["schema_id"] + "\0").encode("ascii") + canonical_json_bytes(value)
    return value | {"mac": "hmac-sha256:" + hmac.digest(session["key"], preimage, "sha256").hex()}


@unittest.skipUnless(
    os.environ.get(PLUGIN_ROOT_ENV), "Explicit supported computer plugin root required"
)
class ComputerArtifactHostedHttpTests(unittest.TestCase):
    def arrange(
        self,
        *,
        actual_engine=False,
        profile=OPTIONAL_CONTEXT_FUNCTION_TOOLS_PROFILE,
        folder=False,
        filename="synthetic.txt",
        content=b"Exact acquisition fixture bytes. No account or private data.",
    ):
        temporary = tempfile.TemporaryDirectory(prefix="branespace-artifact-http-")
        self.addCleanup(temporary.cleanup)
        self.path = Path(temporary.name).resolve() / filename
        self.content = content
        self.path.write_bytes(self.content)
        provider_root = Path(os.environ[PLUGIN_ROOT_ENV]).resolve(strict=True)
        provider_id = json.loads((provider_root / "plugin.json").read_text())["id"]
        original = profile_fixture.FunctionToolProfilePreparationTests.harness
        listing_output = base64.b64encode(f"{self.path.name}\n".encode()).decode()
        worker = f"""
def handle(request, context):
    if not context.computer_artifact_acquisition_available:
        raise RuntimeError('exact optional acquisition role missing')
    base = (*context.conversation_history_handles, *context.seal_base_blocks(tuple(request['goal'])))
    first = context.invoke_bound_tool_model_inference(layout=base, generation={{}})
    if {folder!r}:
        listing = context.execute_bound_computer(request={{
            "schema_version": 1, "executable": "/usr/bin/env",
            "arguments": ["/bin/ls", "-1A", {str(self.path.parent)!r}],
            "cwd": context.computer_plan["approved_cwd"]}})
        if listing["response"]["stdout"]["data_base64"] != {listing_output!r}:
            raise RuntimeError('the computer did not list the selected folder')
    result = context.acquire_computer_artifact({{"schema_version": 1, "path": {str(self.path)!r}}})
    if set(result) - {{'schema_version', 'state', 'artifact'}}:
        raise RuntimeError('unexpected worker material')
    final = context.invoke_bound_tool_model_inference(layout=base, generation={{}}, transcript=first.transcript)
    return {{'schema_version': 1, 'output': [{{'type': 'text', 'text': final.result.text}}]}}
"""

        def harness(owner, **options):
            result = original(owner, **(options | {"profile": profile}))
            if not actual_engine:
                return result
            from branespace.app.services.extensions.runtime import load_and_mount_plugin_runtime
            from tests.support.plugins.lifecycle import install_enable_activate_plugin

            engine_root = Path(os.environ[ENGINE_ROOT_ENV]).resolve(strict=True)
            engine_id = json.loads((engine_root / "plugin.json").read_text())["id"]
            asyncio.run(result.mounted.stop())
            shutil.copytree(
                engine_root,
                result.root / engine_id,
                ignore=shutil.ignore_patterns("__pycache__", ".git", ".venv", ".ruff_cache"),
            )
            install_enable_activate_plugin(result.home, engine_id, result.root)
            result.mounted = load_and_mount_plugin_runtime(
                home=result.home, plugin_source_roots=(result.root,)
            )
            profile_fixture.FunctionToolProfilePreparationTests.replace_profile(
                owner,
                result,
                agent_provider_id="ai.branespace.core.agentic_engine.agent_run.sequential_trusted_host",
                agent_provider_plugin_id=engine_id,
            )
            return result

        fixture = web_fixture.FunctionToolWebHttpWorkerTests()
        self.addCleanup(fixture.doCleanups)
        with (
            # The fixture meter counts serialized bytes, including the real Engine instructions.
            patch.object(
                test_submission,
                "with_context_install",
                partial(test_submission.with_context_install, context_limit=65_536),
            ),
            patch.object(profile_fixture.FunctionToolProfilePreparationTests, "harness", harness),
            patch.object(profile_fixture, "COMPUTER_PLUGIN_ID", provider_id),
            patch.object(
                profile_fixture,
                "_write_computer_plugin",
                lambda root, **_: shutil.copytree(provider_root, root / provider_id),
            ),
            patch.object(run_fixture.worker_fixture, "WORKER_SOURCE", worker),
        ):
            fixture.setUp()
        self.f = fixture
        self.f.h.set_response(run_fixture.worker_fixture.FINAL)
        if actual_engine and profile != UNIFIED_FUNCTION_TOOLS_PROFILE:
            action = {
                "schema_id": "agentic_engine.action.v1",
                "schema_version": 1,
                "action": "computer.acquire_artifact",
                "request": {"schema_version": 1, "path": str(self.path)},
            }
            final = {
                "schema_id": "agentic_engine.action.v1",
                "schema_version": 1,
                "action": "final",
                "output": [{"type": "text", "text": "Reviewed acquired file."}],
            }
            responses = [action, final, final]
            callback_name = (
                "invoke_bound_instruction_tool_model_inference"
                if profile == INSTRUCTION_CONTEXT_FUNCTION_TOOLS_PROFILE
                else "invoke_bound_composed_tool_model_inference"
            )
            composed = getattr(run_fixture.FunctionToolWorkerHostSession, callback_name)

            def model(host, **values):
                self.f.h.set_response(
                    run_fixture.worker_fixture.FINAL
                    | {"assistant_text": json.dumps(responses.pop(0))}
                )
                return composed(host, **values)

            self.enterContext(
                patch.object(
                    run_fixture.FunctionToolWorkerHostSession,
                    callback_name,
                    model,
                )
            )
        self.proxies = list(
            fixture.h.mounted.computer_resources._supervisor_manager._proxies.values()
        )
        return fixture

    def send(self, method, suffix, values):
        values = dict(values)
        headers = self.f.endpoint.headers(values, mutation=method != "GET")
        response = self.f.client.request(
            method,
            suffix,
            headers=headers,
            **({"params": values} if method == "GET" else {"json": values}),
        )
        self.assertEqual(response.headers.get("cache-control"), "no-store")
        return response

    def request(self, method, suffix, values):
        response = self.send(method, suffix, values)
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    def pending(self, job, child, revision=0, *, submitted_id=None):
        for _ in range(10):
            current = self.request(
                "GET",
                f"/api/v1/agent-runs/{job}/computer-artifact-approval",
                {
                    **self.f.surface,
                    "tool_presenter_session_id": child,
                    "after_revision": revision,
                    "wait_ms": 1000,
                },
            )
            if current["state"] == "pending" and current["approval_id"] != submitted_id:
                return current
            self.assertIn(current["state"], ("idle", "pending", "approved"), current)
            revision = current["approval_revision"]
        self.fail("No artifact approval became pending")

    def send_decision(self, job, session, pending, decision):
        approval = pending["review"]["approval"]
        return self.send(
            "POST",
            f"/api/v1/agent-runs/{job}/computer-artifact-approvals/{pending['approval_id']}/decisions",
            {
                **self.f.surface,
                "tool_presenter_session_id": session["presenter_session_id"],
                "run_id": pending["run_id"],
                "worker_generation": pending["worker_generation"],
                "approval_revision": pending["approval_revision"],
                "presenter_proof": _proof(session, approval, decision),
                "idempotency_key": str(uuid4()),
                "wait_ms": 0,
            },
        )

    def decide(self, job, session, pending, decision):
        response = self.send_decision(job, session, pending, decision)
        self.assertEqual(response.status_code, 200, response.text)
        receipt = response.json()
        self.assertEqual(receipt["approval_id"], pending["approval_id"])
        self.assertIn(
            receipt["state"], ("pending", "approved" if decision == "approve" else "denied")
        )
        return receipt

    def observe_command_review(self, fixture):
        from branespace.app.services.agents.runs.sequential.callbacks.computer.approval.web_presenter import (
            SequentialWebComputerOperationApprovalPresenter,
        )

        panels = Queue()
        present = SequentialWebComputerOperationApprovalPresenter.present

        def observe(presenter, packet):
            panels.put(presenter)
            return present(presenter, packet)

        self.enterContext(
            patch.object(SequentialWebComputerOperationApprovalPresenter, "present", observe)
        )

        def wait_for_packet():
            presenter = panels.get(timeout=10)
            for _ in range(100):
                pending = presenter.get_computer_operation_approval(
                    presenter_session_id=fixture.f.session.presenter_session_id
                )
                if pending.packet is not None:
                    return presenter, pending
                time.sleep(0.01)
            self.fail("The computer command review did not open")

        return wait_for_packet

    def observe_folder_review(self, fixture):
        from branespace.app.services.agents.runs.sequential.http.challenge.contracts import (
            SequentialHttpOperationApprovalDecisionCommand,
        )
        from branespace.kernel.domain.agents.sequential.admission.sequential_run_challenges import (
            SequentialRunApprovalDecisionValue,
        )
        from tests.integration.agents.runs.sequential.computer.web_operation_fixtures import (
            _proof as command_proof,
        )

        wait_for_packet = self.observe_command_review(fixture)

        def approve():
            presenter, pending = wait_for_packet()
            session = fixture.f.session
            self.assertEqual(pending.folder, str(self.path.parent))
            packet = pending.packet
            decision = SequentialRunApprovalDecisionValue.APPROVE
            proof = command_proof(
                packet,
                decision=decision,
                session_id=session.presenter_session_id,
                session_key=session.presenter_session_key,
                commitment=packet.approval_plan_commitment,
                changes={
                    "target_kind": "computer_folder_for_request",
                    "shell_origin": fixture.surface["shell_origin"],
                    "authority_scope": fixture.surface["authority_scope"],
                },
            )
            result = presenter.decide_computer_operation_approval(
                SequentialHttpOperationApprovalDecisionCommand(
                    approval_id=pending.approval_id,
                    approval_plan_commitment=packet.approval_plan_commitment,
                    decision=decision,
                    presenter_proof=proof,
                )
            )
            self.assertEqual(result.state.value, "approved")

        return approve

    def review_session(self, fixture, turn):
        current = fixture.initial(turn)
        for _ in range(10):
            if current["state"] != "preparing" and current["tool_presenter_ready"]:
                break
            self.assertIn(current["state"], ("preparing", "running"), current)
            current = fixture.initial(turn, current["revision"])
        self.assertTrue(current["tool_presenter_ready"], current)
        job = current["job_id"]
        descriptor = fixture.endpoint.tool_session(**fixture.surface, job_id=job)["session"]
        parent_key = base64.urlsafe_b64decode(fixture.f.session.presenter_session_key + "=")
        session = descriptor | {
            "key": hmac.digest(
                parent_key,
                b"agent.run.web_shell_tool_operation_session_key.v1\0"
                + canonical_json_bytes(descriptor)
                + b"\x01",
                "sha256",
            )
        }
        return current, session

    def exercise(
        self,
        *,
        read="approve",
        disclosure="approve",
        actual_engine=False,
        profile=OPTIONAL_CONTEXT_FUNCTION_TOOLS_PROFILE,
        folder=False,
    ):
        fixture = self.arrange(actual_engine=actual_engine, profile=profile, folder=folder)
        approve_folder = self.observe_folder_review(fixture) if folder else None
        turn = fixture.submit().turn
        current, session = self.review_session(fixture, turn)
        job = current["job_id"]
        read_revision = 0
        submitted_read = None
        if approve_folder is not None:
            approve_folder()
        else:
            pending = self.pending(job, session["presenter_session_id"])
            self.assertEqual(pending["review"]["approval"]["stage"], "read")
            self.assertIn(str(self.path), pending["review"]["rendering"])
            self.assertEqual(len(fixture.h.requests()), 1)
            self.decide(job, session, pending, read)
            read_revision = pending["approval_revision"]
            submitted_read = pending["approval_id"]
        if read == "approve":
            pending = self.pending(
                job, session["presenter_session_id"], read_revision, submitted_id=submitted_read
            )
            self.assertEqual(pending["review"]["approval"]["stage"], "disclose")
            self.assertIn(hashlib.sha256(self.content).hexdigest(), pending["review"]["rendering"])
            self.assertEqual(len(fixture.h.requests()), 1)
            self.path.write_bytes(b"Changed after the immutable snapshot was acquired.")
            self.decide(job, session, pending, disclosure)
        for _ in range(10):
            current = fixture.initial(turn, current["revision"])
            if current["state"] != "running":
                break
        self.assertEqual(current["state"], "finished", current)
        canonical = fixture.f.f.sessions.get_turn(session_id=turn.session_id, turn_id=turn.turn_id)
        self.assertEqual(canonical.state, "completed", canonical)
        requests = fixture.h.requests()
        if profile == INSTRUCTION_CONTEXT_FUNCTION_TOOLS_PROFILE:
            self.assertIn("computer.acquire_artifact", requests[0]["instructions"])
            self.assertNotIn("Local file acquisition is unavailable", requests[0]["instructions"])
        self.assertEqual(len(requests), 3 if actual_engine else 2)
        self.assertFalse(any(item["type"] == "artifact" for item in requests[0]["input"]))
        sent = [item for item in requests[1]["input"] if item["type"] == "artifact"]
        admitted = read == disclosure == "approve"
        self.assertEqual(len(sent), int(admitted))
        if admitted:
            self.assertEqual(base64.b64decode(sent[0]["data"]), self.content)
        events = fixture.h.events.list_events()
        self.assertEqual(
            sum(e.event_type == "kernel.conversation.turn.artifact_acquired" for e in events),
            int(read == "approve"),
        )
        self.assertEqual(
            sum(
                e.event_type == "kernel.conversation.turn.artifact_disclosure_admitted"
                for e in events
            ),
            int(admitted),
        )
        self.assertNotIn(str(self.path), repr(events))
        turn_path = f"/api/v1/agent-sessions/{turn.session_id}/turns/{turn.turn_id}"
        response = fixture.client.get(turn_path, headers=web_fixture.AUTHORIZATION)
        self.assertEqual(response.status_code, 200, response.text)
        projected = response.json()
        self.assertIsNone(projected["acquired_artifacts_error"])
        self.assertEqual(projected["attachments"], [])
        self.assertEqual(projected["output_artifacts"], [])
        self.assertEqual(len(projected["acquired_artifacts"]), int(read == "approve"))
        if read == "approve":
            artifact = projected["acquired_artifacts"][0]
            self.assertEqual(artifact["display_name"], self.path.name)
            self.assertEqual(artifact["size_bytes"], len(self.content))
            content = fixture.client.get(
                f"{turn_path}/artifacts/{artifact['artifact_version_id']}/content",
                headers=web_fixture.AUTHORIZATION,
            )
            self.assertEqual(content.status_code, 200, content.text)
            self.assertEqual(content.headers.get("cache-control"), "no-store")
            self.assertEqual(content.content, self.content)
        fixture.doCleanups()
        self.assertTrue(self.proxies)
        self.assertTrue(all(proxy._custody.snapshot().was_host_reaped for proxy in self.proxies))

    def test_real_provider_read_and_separate_disclosure_preserve_exact_snapshot(self):
        self.exercise()

    def test_folder_listing_and_local_read_share_review_but_model_disclosure_requires_its_own(self):
        self.exercise(folder=True, disclosure="deny")

    def test_read_denial_has_no_acquisition_or_model_material(self):
        self.exercise(read="deny")

    def check_cancelled_review(self, stage, *, unified=False):
        from branespace.app.runtime.agent_worker import diagnostics
        from branespace.app.services.agents.runs.sequential.callbacks.computer.execution.artifact_source import (
            ComputerArtifactOperationSource,
        )
        from tests.support.substrate.home import sqlite_storage_provider

        if unified:
            fixture = self.arrange(actual_engine=True, profile=UNIFIED_FUNCTION_TOOLS_PROFILE)
            fixture.h.set_response(
                {
                    "schema_version": 2,
                    "response_kind": "tool_proposal",
                    "proposal": {
                        "tool_alias": "operation_0004",
                        "arguments_json": json.dumps(
                            {
                                "schema_version": 2,
                                "path": str(self.path),
                                "purpose": "preview" if stage == "read" else "inspect",
                            }
                        ),
                    },
                }
            )
        else:
            fixture = self.arrange()
        turn = fixture.submit().turn
        current, session = self.review_session(fixture, turn)
        job = current["job_id"]
        pending = self.pending(job, session["presenter_session_id"])
        if stage == "disclose":
            self.decide(job, session, pending, "approve")
            pending = self.pending(
                job,
                session["presenter_session_id"],
                pending["approval_revision"],
                submitted_id=pending["approval_id"],
            )
        self.assertEqual(pending["review"]["approval"]["stage"], stage)
        with (
            patch.object(ComputerArtifactOperationSource, "acquire", autospec=True) as acquire,
            self.assertNoLogs(diagnostics._LOGGER, level="WARNING"),
        ):
            response = fixture.client.post(
                f"/api/v1/agent-sessions/{turn.session_id}/turns/{turn.turn_id}/cancel",
                headers=web_fixture.AUTHORIZATION | {"Idempotency-Key": str(uuid4())},
            )
            self.assertEqual(response.status_code, 202, response.text)
            # Use the signed proof the Shell already held. A still-live channel
            # can acknowledge queueing it while the Run owner settles the review.
            late = self.send_decision(job, session, pending, "approve")
            if late.status_code == 200:
                self.assertIn(late.json()["state"], ("pending", "unavailable", "invalidated"))
            else:
                self.assertEqual(late.status_code, 503, late.text)
            deadline = time.monotonic() + 10
            while time.monotonic() < deadline:
                current = fixture.endpoint.initial(
                    **fixture.surface,
                    session_id=turn.session_id,
                    turn_id=turn.turn_id,
                    after_revision=current["revision"],
                    wait_ms=200,
                )
                if current["state"] == "finished":
                    break
            self.assertEqual(current["state"], "finished")
            acquire.assert_not_called()
        with (
            sqlite_storage_provider(fixture.h.home).session(readonly=True) as db,
            db.read_snapshot(),
        ):
            self.assertEqual(db.turns.get(turn.turn_id).state.value, "cancelled")
            self.assertEqual(
                db.artifact_approvals.get_by_id(pending["approval_id"]).payload["state"],
                "invalidated",
            )
        self.assertEqual(len(fixture.h.requests()), 1)
        events = [event.event_type for event in fixture.h.events.list_events()]
        self.assertEqual(
            events.count("kernel.conversation.turn.artifact_acquired"), int(stage == "disclose")
        )
        self.assertNotIn("kernel.conversation.turn.artifact_disclosure_admitted", events)

    def test_cancel_pending_file_read_settles_turn_and_rejects_late_approval(self):
        self.check_cancelled_review("read")

    def test_stop_pending_command_closes_worker_without_dispatch_or_warning(self):
        from branespace.app.runtime.agent_worker import diagnostics
        from tests.support.substrate.home import sqlite_storage_provider

        fixture = self.arrange(folder=True)
        wait_for_packet = self.observe_command_review(fixture)
        turn = fixture.submit().turn
        current, _ = self.review_session(fixture, turn)
        _, pending = wait_for_packet()
        with self.assertNoLogs(diagnostics._LOGGER, level="WARNING"):
            response = fixture.client.post(
                f"/api/v1/agent-sessions/{turn.session_id}/turns/{turn.turn_id}/cancel",
                headers=web_fixture.AUTHORIZATION | {"Idempotency-Key": str(uuid4())},
            )
            self.assertEqual(response.status_code, 202, response.text)
            deadline = time.monotonic() + 10
            while current["state"] != "finished" and time.monotonic() < deadline:
                current = fixture.endpoint.initial(
                    **fixture.surface,
                    session_id=turn.session_id,
                    turn_id=turn.turn_id,
                    after_revision=current["revision"],
                    wait_ms=200,
                )
            self.assertEqual(current["state"], "finished")
        with (
            sqlite_storage_provider(fixture.h.home).session(readonly=True) as db,
            db.read_snapshot(),
        ):
            terminal = db.turns.get(turn.turn_id)
            self.assertEqual(
                (terminal.state.value, terminal.reason_code), ("cancelled", "operator_cancelled")
            )
            record = db.sequential_computer_approvals.get_by_id(pending.approval_id)
            self.assertEqual(record.payload["invalidation_code"], "run_cancelled")
            self.assertIsNone(record.payload["consumed_at"])
        self.assertEqual(len(fixture.h.requests()), 1)

    @unittest.skipUnless(os.environ.get(ENGINE_ROOT_ENV), "Explicit supported Engine required")
    def test_unified_cancel_pending_file_read_settles_without_worker_warning(self):
        self.check_cancelled_review("read", unified=True)

    @unittest.skipUnless(os.environ.get(ENGINE_ROOT_ENV), "Explicit supported Engine required")
    def test_cancelled_file_read_returns_before_the_worker_revocation_fence(self):
        from threading import Event

        from branespace.app.services.agents.runs.sequential.execution.lifecycle.live_cancellation import (
            _SequentialAgentRunLiveCancellationControl,
        )

        returned = Event()
        host = run_fixture.FunctionToolWorkerHostSession
        acquire = host.acquire_computer_artifact
        cancel = _SequentialAgentRunLiveCancellationControl.cancel

        def artifact_return(owner, **values):
            try:
                return acquire(owner, **values)
            finally:
                returned.set()

        def revoke_after_return(control, **values):
            self.assertTrue(returned.wait(8), "The parked review did not observe Stop")
            return cancel(control, **values)

        with (
            patch.object(host, "acquire_computer_artifact", artifact_return),
            patch.object(_SequentialAgentRunLiveCancellationControl, "cancel", revoke_after_return),
        ):
            self.check_cancelled_review("read", unified=True)

    @unittest.skipUnless(os.environ.get(ENGINE_ROOT_ENV), "Explicit supported Engine required")
    def test_unified_cancel_pending_disclosure_keeps_acquisition_without_worker_warning(self):
        self.check_cancelled_review("disclose", unified=True)

    def test_cancel_pending_file_disclosure_keeps_local_file_and_withholds_model_input(self):
        self.check_cancelled_review("disclose")

    def test_disclosure_denial_retains_acquisition_without_model_material(self):
        self.exercise(disclosure="deny")

    @unittest.skipUnless(
        os.environ.get(ENGINE_ROOT_ENV), "Explicit supported Engine plugin root required"
    )
    def test_real_engine_and_computer_complete_normal_http_turn(self):
        self.exercise(actual_engine=True)

    @unittest.skipUnless(
        os.environ.get(ENGINE_ROOT_ENV), "Explicit supported Engine plugin root required"
    )
    def test_instruction_profile_advertises_and_materializes_real_computer_artifact(self):
        self.exercise(actual_engine=True, profile=INSTRUCTION_CONTEXT_FUNCTION_TOOLS_PROFILE)
