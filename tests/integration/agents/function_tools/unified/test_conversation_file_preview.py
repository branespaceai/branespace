"""A settled record count and a local file capture in the same hosted conversation."""

import base64
import json
import os
import unittest
from unittest.mock import patch
from uuid import uuid4

from branespace.app.services.agents.runs.function_tools.execution.host_session import (
    FunctionToolWorkerHostSession,
)
from branespace.app.services.agents.tools.authority.operation_review import (
    FunctionToolOperationReview,
)
from branespace.app.services.governance.local_access.web_shell_presenter.dtos import (
    WebShellPresenterSession,
)
from branespace.kernel.domain.substrate.json_values import to_json_compatible
from branespace.kernel.domain.tools.agent.authority.approvals import ToolOperationApproval
from branespace.kernel.domain.tools.agent.authority.scopes import UNIFIED_FUNCTION_TOOLS_PROFILE
from tests.integration.agents.function_tool_approval.review import test_remote_review
from tests.integration.agents.function_tool_preparation.coordinators import (
    test_artifact_acquisition as acquisition,
)
from tests.support.extensions.mcp_gateway import fault_server, reply


def approve_record_lookup(fixture, job_id, session):
    surface = dict(
        **fixture.surface, job_id=job_id, tool_presenter_session_id=session["presenter_session_id"]
    )
    pending = fixture.endpoint.tool_approval(**surface, after_revision=0, wait_ms=30_000)
    assert pending["state"] == "pending", pending["state"]
    review = FunctionToolOperationReview(
        ToolOperationApproval(pending["approval"]), pending["rendering"]
    )
    signer = test_remote_review.RemoteToolOperationReviewTests()
    signer.session = WebShellPresenterSession(
        presenter_session_key=base64.urlsafe_b64encode(session["key"]).rstrip(b"=").decode("ascii"),
        **{
            key: session[key]
            for key in (
                "presenter_session_id",
                "shell_origin",
                "actor_id",
                "authority_scope",
                "issued_at",
                "expires_at",
            )
        },
    )
    decision = fixture.endpoint.decide_tool(
        **surface,
        run_id=review.approval.payload["run_id"],
        worker_generation=review.approval.payload["worker_generation"],
        approval_id=pending["approval_id"],
        approval_revision=pending["approval_revision"],
        decision="approve",
        presenter_proof=to_json_compatible(signer.proof(review).payload),
        idempotency_key=str(uuid4()),
        wait_ms=30_000,
    )
    assert decision["state"] == "approved", decision["state"]


@unittest.skipUnless(
    os.environ.get(acquisition.ENGINE_ROOT_ENV) and os.environ.get(acquisition.PLUGIN_ROOT_ENV),
    "Explicit supported Engine and computer plugin roots required",
)
class ConversationFilePreviewTests(unittest.TestCase):
    def exercise(self, *, purpose, disclose="approve"):
        web = acquisition.ComputerArtifactHostedHttpTests()
        self.addCleanup(web.doCleanups)
        preview = purpose == "preview"
        fixture = web.arrange(
            actual_engine=True,
            profile=UNIFIED_FUNCTION_TOOLS_PROFILE,
            filename="desk.shumbark" if preview else "notes.txt",
            content=b"\x00\xffPrivate scene fixture" if preview else b"Exact reviewed document",
        )
        responses = iter(
            (
                ("tool_0001", {"message": "Count the synthetic contacts"}),
                (
                    "operation_0004",
                    {"schema_version": 2, "path": str(web.path), "purpose": purpose},
                ),
            )
        )
        inspected = not preview and disclose == "approve"
        answer = "There are four contacts. "
        if preview:
            answer += "The scene is attached here."
        elif inspected:
            answer += "The selected document was inspected."
        else:
            answer += "The attachment is available here. Sharing was declined."
        invoke = FunctionToolWorkerHostSession.invoke_bound_instruction_tool_model_inference

        def model(host, **values):
            proposal = next(responses, None)
            response = {
                "schema_version": 2,
                "response_kind": "assistant",
                "assistant_text": answer,
                "stop_reason": "complete",
            }
            if proposal:
                alias, args = proposal
                response = {
                    "schema_version": 2,
                    "response_kind": "tool_proposal",
                    "proposal": {"tool_alias": alias, "arguments_json": json.dumps(args)},
                }
            fixture.h.set_response(response)
            return invoke(host, **values)

        goal = "Count my contacts and " + (
            "show desk.shumbark here." if preview else "read notes.txt."
        )
        with (
            patch.object(
                FunctionToolWorkerHostSession,
                "invoke_bound_instruction_tool_model_inference",
                model,
            ),
            fault_server(
                fixture.f.f.f.http,
                lambda body, _: reply(
                    body, {"content": [{"type": "text", "text": "Synthetic CRM contact count: 4"}]}
                ),
            ) as calls,
        ):
            turn = fixture.submit(text_blocks=(goal,)).turn
            current, session = web.review_session(fixture, turn)
            job = current["job_id"]
            approve_record_lookup(fixture, job, session)
            pending = web.pending(job, session["presenter_session_id"])
            self.assertEqual(pending["review"]["approval"]["stage"], "read")
            web.decide(job, session, pending, "approve")
            if not preview:
                pending = web.pending(
                    job,
                    session["presenter_session_id"],
                    pending["approval_revision"],
                    submitted_id=pending["approval_id"],
                )
                self.assertEqual(pending["review"]["approval"]["stage"], "disclose")
                web.decide(job, session, pending, disclose)
            for _ in range(12):
                current = fixture.initial(turn, current["revision"])
                if current["state"] != "running":
                    break
            self.assertEqual(current["state"], "finished", current)
        self.assertEqual(len(calls), 1)
        path = f"/api/v1/agent-sessions/{turn.session_id}/turns/{turn.turn_id}"
        response = fixture.client.get(path, headers=acquisition.web_fixture.AUTHORIZATION)
        self.assertEqual(response.status_code, 200)
        projected = response.json()
        self.assertEqual(projected["output_text_blocks"], [answer])
        files = projected["acquired_artifacts"]
        self.assertEqual([f["display_name"] for f in files], [web.path.name])
        content = fixture.client.get(
            f"{path}/artifacts/{files[0]['artifact_version_id']}/content",
            headers=acquisition.web_fixture.AUTHORIZATION,
        )
        self.assertEqual(content.status_code, 200)
        self.assertEqual(content.content, web.content)
        requests = fixture.h.requests()
        self.assertGreaterEqual(len(requests), 3)
        for request in requests[2:]:
            history = request["tool_exchange"]
            self.assertIn("Synthetic CRM contact count: 4", str(history))
            receipt = json.loads(history[-1]["canonical_json_content"])
            expected = "attached_to_conversation" if preview else "unavailable"
            self.assertEqual(receipt["state"], "admitted" if inspected else expected)
            model_files = [block for block in request["input"] if block["type"] == "artifact"]
            if inspected:
                self.assertEqual([base64.b64decode(f["data"]) for f in model_files], [web.content])
            else:
                self.assertEqual(model_files, [])
                self.assertNotIn(base64.b64encode(web.content).decode(), json.dumps(request))
        events = fixture.h.events.list_events()
        self.assertEqual(
            sum(
                e.event_type == "kernel.conversation.turn.artifact_disclosure_admitted"
                for e in events
            ),
            int(inspected),
        )

    def test_show_file_completes_with_crm_count_and_local_attachment(self):
        self.exercise(purpose="preview")

    def test_inspection_requires_separate_disclosure_and_includes_exact_file(self):
        self.exercise(purpose="inspect")

    def test_declined_inspection_keeps_file_local_and_still_answers_crm_question(self):
        self.exercise(purpose="inspect", disclose="deny")
