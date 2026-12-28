"""Typed conversation consent adds identities without widening frozen MCP consent."""

import unittest

from branespace.kernel.domain.tools.agent.authority.approvals import (
    TOOL_REMEMBERED_OPERATION_APPROVAL_SCHEMA_ID,
    TYPED_TOOL_REMEMBERED_OPERATION_APPROVAL_SCHEMA_ID,
    ToolOperationApproval,
)
from branespace.kernel.domain.tools.agent.authority.execution_authority import (
    TypedToolExecutionAuthorityScope,
)
from branespace.kernel.domain.tools.agent.authority.remembered_approvals import (
    REMEMBERED_TOOL_APPROVAL_SCHEMA,
    TYPED_REMEMBERED_TOOL_APPROVAL_SCHEMA,
    RememberedToolApproval,
)
from branespace.kernel.domain.tools.agent.declarations.bindings import (
    CONNECTION_COMMITMENT_FIELDS,
    SavedToolBinding,
    SavedToolBindingSet,
)
from branespace.kernel.domain.tools.agent.values.primitives import AgentToolContractValidationError

from .test_binding_authority import (
    DIGEST,
    IDENTITY,
    OTHER_IDENTITY,
    remote_binding_payload,
    typed_binding_payload,
)
from .test_run_approvals import NOW, approval_payload

PROFILE = "preset_" + "a" * 32


def execution_binding_payload():
    return typed_binding_payload() | {
        "schema_id": "agent.tool.binding.v2",
        "schema_version": 2,
        "execution_context_digest": DIGEST,
        "host_service_bindings": [
            {"service_id": "fixture.service.v1", "binding_fingerprint": DIGEST}
        ],
    }


def source_approval(*, typed=True):
    binding = SavedToolBinding(execution_binding_payload() if typed else remote_binding_payload())
    value = approval_payload(SavedToolBindingSet((binding,)), origin="local.cli")
    if typed:
        leaf = TypedToolExecutionAuthorityScope(binding)
        value.update(leaf_scope_schema_id=leaf.schema_id, leaf_scope_digest=leaf.digest)
    return ToolOperationApproval(value).transition("approved", expected_revision=1, now=NOW)


def consent_payload(*, typed=True, source=None):
    return {
        "schema_id": TYPED_REMEMBERED_TOOL_APPROVAL_SCHEMA
        if typed
        else REMEMBERED_TOOL_APPROVAL_SCHEMA,
        "schema_version": 1,
        "consent_id": OTHER_IDENTITY,
        "revision": 1,
        "state": "active",
        "scope": "conversation",
        "profile_id": PROFILE,
        "conversation_id": IDENTITY,
        "tool_identity_digest": DIGEST,
        "source_approval": (source or source_approval(typed=typed)).payload,
        "tool_name": "fixture_tool",
        "source_id": "fixture.source",
        "issued_at": NOW,
        "updated_at": NOW,
    }


def derived_approval(record, **changes):
    return ToolOperationApproval(
        record.payload["source_approval"]
        | {
            "schema_id": record.operation_schema_id,
            "issued_at": NOW,
            "remembered_approval_id": record.payload["consent_id"],
            "remembered_approval_revision": 1,
            "remembered_approval_digest": record.digest,
            **changes,
        }
    )


class TypedRememberedApprovalTests(unittest.TestCase):
    def test_typed_scope_and_source_cannot_widen_legacy_or_nonexecution_approval(self):
        value = consent_payload()
        source = value["source_approval"]
        oauth = source | {
            "authentication_class": "oauth_bearer",
            **{field: DIGEST for field in CONNECTION_COMMITMENT_FIELDS},
        }
        ToolOperationApproval(oauth)
        for changes in (
            {"schema_id": REMEMBERED_TOOL_APPROVAL_SCHEMA},
            {"scope": "profile", "conversation_id": None},
            {"source_approval": source_approval(typed=False).payload},
            {"source_approval": oauth},
            {
                "source_approval": source
                | {"leaf_scope_schema_id": "document.read.authority_scope.v1"}
            },
        ):
            with self.subTest(changes=changes), self.assertRaises(AgentToolContractValidationError):
                RememberedToolApproval(value | changes)
        derived = derived_approval(RememberedToolApproval(value))
        for changes in (
            {"schema_id": TOOL_REMEMBERED_OPERATION_APPROVAL_SCHEMA_ID},
            {"leaf_scope_schema_id": "document.read.authority_scope.v1"},
            {"presenter_decision_proof_digest": DIGEST},
            {"remembered_approval_revision": 2},
            {
                "authentication_class": "oauth_bearer",
                **{field: DIGEST for field in CONNECTION_COMMITMENT_FIELDS},
            },
        ):
            with self.subTest(changes=changes), self.assertRaises(AgentToolContractValidationError):
                ToolOperationApproval(derived.payload | changes)
        with self.assertRaises(AgentToolContractValidationError):
            ToolOperationApproval(
                derived_approval(RememberedToolApproval(consent_payload(typed=False))).payload
                | {"schema_id": TYPED_TOOL_REMEMBERED_OPERATION_APPROVAL_SCHEMA_ID}
            )
