"""Real CRM lifecycle and Web HTTP remembered consent, with a fixture model only."""

import base64
import hmac
import json
import unittest
from unittest.mock import patch
from uuid import uuid4

from branespace.app.services.agents.runs.function_tools.execution.host_session import (
    FunctionToolWorkerHostSession,
)
from branespace.app.services.agents.tools.authority.consent_management import (
    list_remembered_tool_consents,
)
from branespace.app.services.agents.tools.authority.operation_approval import (
    FunctionToolOperationReview,
)
from branespace.app.services.agents.tools.preparation.options import FunctionToolOptionsCatalog
from branespace.app.services.governance.local_access.web_shell_presenter import (
    WebShellPresenterSession,
)
from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes
from branespace.kernel.domain.substrate.json_values import to_json_compatible
from branespace.kernel.domain.tools.agent.authority.approvals import ToolOperationApproval
from tests.integration.agents.function_tool_approval.review import (
    test_remote_review as review_fixture,
)
from tests.integration.agents.function_tool_preparation.coordinators import test_typed_coordinator
from tests.integration.agents.function_tool_preparation.profiles import (
    test_preparation as profile_fixture,
)
from tests.integration.agents.function_tool_preparation.profiles import (
    test_remote_authority as authority_fixture,
)
from tests.integration.agents.function_tool_preparation.submissions import test_web_controls
from tests.integration.agents.function_tools.profiles import test_business_plugin_dml as business
from tests.integration.agents.function_tools.profiles.test_http_presets import AUTHORIZATION
from tests.support.substrate.home import sqlite_storage_provider


class TypedWebConsentTests(unittest.TestCase):
    def setUp(self):
        for name in ("crm.simple", "erp.simple"):
            if not (business.SIBLINGS / name / "plugin.json").is_file():
                self.skipTest("Independent CRM and ERP source checkouts are required")
        original = profile_fixture.FunctionToolProfilePreparationTests.harness

        def harness(owner, **values):
            result = original(owner, **values)
            catalog = FunctionToolOptionsCatalog(
                home=result.home, plugin_source_roots=(result.root,), mounted_runtime=result.mounted
            )
            try:
                snapshot = catalog.issue(**business.fixture.QUERY)
                bindings = catalog.resolve(
                    tool_options_snapshot_id=snapshot.tool_options_snapshot_id,
                    binding_ids=[
                        item.binding_id
                        for item in snapshot.options
                        if item.public_name == "crm_dml"
                    ],
                    **business.fixture.QUERY,
                )
                profile_fixture.FunctionToolProfilePreparationTests.replace_profile(
                    owner, result, function_tool_bindings=bindings
                )
            finally:
                catalog.close()
            return result

        def authority(owner, **_values):
            test_typed_coordinator.local_authority_setup(owner)
            owner.catalog = None

        self.f = test_web_controls.FunctionToolWebHttpWorkerTests()
        self.addCleanup(self.f.doCleanups)
        with (
            patch.object(
                business.fixture.FunctionToolOptionsTests, "setUp", business.business_setup
            ),
            patch.object(profile_fixture.FunctionToolProfilePreparationTests, "harness", harness),
            patch.object(authority_fixture.RemoteFunctionToolAuthorityTests, "setUp", authority),
        ):
            self.f.setUp()

    def test_web_conversation_choice_executes_crm_and_remembers_only_exact_scope(self):
        f = self.f
        (binding,) = f.f.roles.profile.record.document.function_tool_bindings.bindings
        self.assertEqual(binding.payload["public_name"], "crm_dml")
        statements = [
            # Keep the read bounded: this tests consent across read/write calls,
            # not compaction of CRM schemas in the stand-in model's 4k context.
            {
                "operation": "select",
                "record_type_id": "crm.contact.v2",
                "fields": ["full_name"],
                "limit": 1,
            },
            {
                "operation": "insert",
                "record_type_id": "crm.contact.v2",
                "document": {
                    "full_name": "Disposable Web consent contact",
                    "lifecycle_stage": "lead",
                },
            },
        ]
        responses = [
            {
                "schema_version": 1,
                "response_kind": "tool_proposal",
                "proposal": {
                    "tool_alias": binding.definition.payload["tool_alias"],
                    "arguments_json": json.dumps({"statement_json": json.dumps(statement)}),
                },
            }
            for statement in statements
        ] + [
            {
                "schema_version": 1,
                "response_kind": "assistant",
                "assistant_text": "CRM verified.",
                "stop_reason": "complete",
            }
        ]
        original = FunctionToolWorkerHostSession.invoke_bound_tool_model_inference

        def model(host, **values):
            f.h.set_response(responses.pop(0))
            return original(host, **values)

        with patch.object(
            FunctionToolWorkerHostSession, "invoke_bound_tool_model_inference", model
        ):
            turn = f.submit().turn
            current = f.initial(turn)
            while current["state"] in ("preparing", "running") and not current.get(
                "tool_presenter_ready"
            ):
                current = f.initial(turn, current["revision"])
            self.assertEqual(current["state"], "running")
            job_id = current["job_id"]
            metadata = f.endpoint.tool_session(**f.surface, job_id=job_id)["session"]
            key = base64.urlsafe_b64decode(f.f.session.presenter_session_key + "=")
            derived = hmac.digest(
                key,
                b"agent.run.web_shell_tool_operation_session_key.v1\0"
                + canonical_json_bytes(metadata)
                + b"\x01",
                "sha256",
            )
            session = WebShellPresenterSession(
                presenter_session_key=base64.urlsafe_b64encode(derived).rstrip(b"=").decode(),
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
            selectors = dict(
                **f.surface, job_id=job_id, tool_presenter_session_id=session.presenter_session_id
            )
            pending = f.endpoint.tool_approval(**selectors, after_revision=0, wait_ms=30_000)
            self.assertEqual(pending["state"], "pending")
            review = FunctionToolOperationReview(
                ToolOperationApproval(pending["approval"]), pending["rendering"]
            )
            self.assertEqual(review.approval.payload["source_class"], "typed_capability")
            signer = review_fixture.RemoteToolOperationReviewTests()
            signer.session = session
            proof = signer.proof(
                review,
                schema_id="agent.run.web_shell_tool_operation_presenter_proof.v2",
                remember_scope="conversation",
            )
            receipt = f.endpoint.decide_tool(
                **selectors,
                run_id=review.approval.payload["run_id"],
                worker_generation=review.approval.payload["worker_generation"],
                approval_id=pending["approval_id"],
                approval_revision=pending["approval_revision"],
                decision="approve",
                presenter_proof=to_json_compatible(proof.payload),
                idempotency_key=str(uuid4()),
                wait_ms=30_000,
            )
            self.assertEqual(receipt["state"], "approved")
            while current["state"] == "running":
                current = f.initial(turn, current["revision"])
            self.assertEqual(current["state"], "finished")

        canonical = f.f.f.sessions.get_turn(session_id=turn.session_id, turn_id=turn.turn_id)
        self.assertEqual(canonical.state, "completed")
        self.assertEqual(canonical.output_text_blocks, ("CRM verified.",))
        self.assertEqual(responses, [])
        events = f.h.events.list_events()
        self.assertEqual(
            len([event for event in events if event.event_type == "crm.contact.created"]), 1
        )
        (consent,) = list_remembered_tool_consents(
            storage_provider=sqlite_storage_provider(f.h.home),
            profile_id=f.f.roles.profile.record.preset_id,
        )["approvals"]
        self.assertEqual(consent["scope"], "conversation")
        self.assertEqual(consent["conversation_id"], turn.session_id)
        path = f"/api/v1/agent-sessions/{turn.session_id}/turns/{turn.turn_id}/tool-receipts"
        response = f.client.get(path, headers=AUTHORIZATION)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["known_attempt_count"], 2)
        self.assertEqual(response.json()["known_unsuccessful_count"], 0)
