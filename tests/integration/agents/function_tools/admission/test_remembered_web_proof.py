"""Web consent must admit exactly the same typed lane advertised by its owner."""

import hmac
import unittest
from unittest.mock import Mock

from branespace.app.services.governance.local_access.web_shell_presenter import (
    WebShellPresenterProofRejectedError,
)
from branespace.app.services.governance.local_access.web_shell_presenter.tool_operation_proof import (
    TOOL_REMEMBERED_PRESENTER_PROOF_SCHEMA_ID,
    ToolOperationPresenterProof,
)
from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes
from branespace.kernel.domain.tools.agent.authority.approvals import ToolOperationApproval
from tests.integration.agents.function_tools.admission import test_operation_presenter as fixture


class RememberedTypedWebProofTests(unittest.TestCase):
    apply = fixture.ToolOperationPresenterTests.apply

    def setUp(self):
        fixture.ToolOperationPresenterTests.setUp(self, tool_session=True)
        self.prepared = ToolOperationApproval(
            self.prepared.payload
            | {"leaf_scope_schema_id": "agent.tool.execution.authority_scope.v1"}
        )

    def proof(self, scope="conversation"):
        unsigned = self.unsigned | {
            "schema_id": TOOL_REMEMBERED_PRESENTER_PROOF_SCHEMA_ID,
            "remember_scope": scope,
        }
        preimage = (unsigned["schema_id"] + "\0").encode() + canonical_json_bytes(unsigned)
        return ToolOperationPresenterProof(
            unsigned | {"mac": "hmac-sha256:" + hmac.digest(self.key, preimage, "sha256").hex()}
        )

    def test_exact_typed_conversation_proof_reaches_cas_once(self):
        proof = self.proof()
        callback = Mock(side_effect=lambda _old, new, _now: new)
        approved = self.apply(proof, callback=callback)
        self.assertEqual(approved.payload["state"], "approved")
        self.assertEqual(approved.payload["presenter_decision_proof_digest"], proof.digest)
        with self.assertRaises(WebShellPresenterProofRejectedError):
            self.apply(proof, callback=callback)
        callback.assert_called_once()

    def test_typed_profile_scope_and_old_leaf_cannot_reach_cas(self):
        callback = Mock()
        for scope in ("profile", "request_connection", "conversation_connection"):
            with self.subTest(scope=scope), self.assertRaises(WebShellPresenterProofRejectedError):
                self.apply(self.proof(scope), callback=callback)
        old = ToolOperationApproval(
            self.prepared.payload | {"leaf_scope_schema_id": "document.read.authority_scope.v1"}
        )
        with self.assertRaises(WebShellPresenterProofRejectedError):
            self.apply(self.proof(), approval=old, callback=callback)
        callback.assert_not_called()
        # Rejected joins must not consume the valid exact proof's nonce.
        self.apply(self.proof(), callback=callback)
        callback.assert_called_once()
