"""Typed conversation consent adds identities without widening frozen MCP consent."""

import unittest
from types import SimpleNamespace
from unittest.mock import Mock
from uuid import uuid4

from branespace.app.services.agents.tools.authority.admission import FunctionToolAdmissionError
from branespace.app.services.agents.tools.authority.operation_approval import (
    FunctionToolOperationApprovals,
    FunctionToolOperationReview,
)
from branespace.app.services.agents.tools.authority.remembered_consent import (
    remembered_consent_scopes,
)
from branespace.kernel.domain.tools.agent.authority.approvals import (
    TOOL_REMEMBERED_OPERATION_APPROVAL_SCHEMA_ID,
    TYPED_TOOL_REMEMBERED_OPERATION_APPROVAL_SCHEMA_ID,
    ToolOperationApproval,
)
from branespace.kernel.domain.tools.agent.authority.execution_authority import (
    TypedToolExecutionAuthorityScope,
)
from branespace.kernel.domain.tools.agent.authority.remembered_approvals import (
    CONVERSATION_CONNECTION_APPROVAL_SCHEMA,
    REMEMBERED_TOOL_APPROVAL_SCHEMA,
    REQUEST_CONNECTION_APPROVAL_SCHEMA,
    REQUEST_REMEMBERED_TOOL_APPROVAL_SCHEMA,
    TYPED_REMEMBERED_TOOL_APPROVAL_SCHEMA,
    RememberedToolApproval,
    connection_member_authority,
    conversation_connection_identity,
    remembered_tool_identity,
    typed_remembered_tool_identity,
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
    OTHER_DIGEST,
    OTHER_IDENTITY,
    model_scope,
    remote_binding_payload,
    typed_binding_payload,
)
from .test_run_approvals import NOW, agent_release, approval_payload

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


def web_followup(record, **changes):
    return derived_approval(
        record,
        presenter_decision_proof_digest=None,
        approval_id=OTHER_IDENTITY,
        call_ordinal=record.payload["source_approval"]["call_ordinal"] + 1,
        **changes,
    )


def connection_member(source, *, conversation):
    return {
        "identity": DIGEST,
        "authority": connection_member_authority(
            source["agent_use_scope_digest"],
            source["leaf_scope_schema_id"],
            source["leaf_scope_digest"],
            None if conversation else source["leaf_consumer_requirement_digest"],
            source["effect_class"],
            source["data_egress_class"],
        ),
    }


class TypedRememberedApprovalTests(unittest.TestCase):
    def test_mcp_identity_record_and_derived_approval_hashes_remain_frozen(self):
        binding = SavedToolBinding(remote_binding_payload())
        model = model_scope(SavedToolBindingSet((binding,)))
        agent = agent_release() | {
            "execution_profile": source_approval(typed=False).payload["execution_profile"]
        }
        record = RememberedToolApproval(consent_payload(typed=False))
        identity = remembered_tool_identity(binding, model, agent)
        self.assertEqual(
            identity,
            "sha256:c86ffd787bb2c9c18240a1851740d587e0c0f98d9d2035d341f90ad89ed7bd50",
        )
        self.assertEqual(
            record.digest,
            "sha256:55db2ed08077ad442fea9848d76fe6ea36cf4c0ee7eca7ad78a15528f95baa2f",
        )
        self.assertEqual(
            derived_approval(record).digest,
            "sha256:eeb5e1fc8f5bb989766b6e5eb577108190fb71b86f24e9d6e1f2d94da70138b6",
        )

        refreshed = SavedToolBinding(
            binding.payload
            | {
                "binding_id": str(uuid4()),
                "observed_catalog_revision": binding.payload["observed_catalog_revision"] + 1,
                "tool_options_snapshot_id": str(uuid4()),
            }
        )
        self.assertEqual(remembered_tool_identity(refreshed, model, agent), identity)
        changed = SavedToolBinding(binding.payload | {"endpoint_digest": OTHER_DIGEST})
        self.assertNotEqual(remembered_tool_identity(changed, model, agent), identity)
        updated_agent = agent | {"agent_runtime_artifact_revision": OTHER_DIGEST}
        self.assertNotEqual(remembered_tool_identity(binding, model, updated_agent), identity)

    def test_request_receipt_requires_signed_source_and_exact_run_custody(self):
        for typed in (False, True):
            with self.subTest(typed=typed):
                payload = consent_payload(typed=typed) | {
                    "scope": "request",
                    "schema_id": REQUEST_REMEMBERED_TOOL_APPROVAL_SCHEMA,
                }
                payload["source_profile_id"] = payload.pop("profile_id")
                with self.assertRaises(AgentToolContractValidationError):
                    RememberedToolApproval(payload)
                signed = payload["source_approval"] | {
                    "presenter_origin": "local.http",
                    "presenter_decision_proof_digest": DIGEST,
                }
                record = RememberedToolApproval(payload | {"source_approval": signed})
                with self.assertRaises(AgentToolContractValidationError):
                    RememberedToolApproval(record.payload | {"profile_id": PROFILE})
                derived = web_followup(record)
                record.require_operation(derived)
                for field in (
                    "job_id",
                    "run_id",
                    "worker_generation",
                    "presenter_session_id",
                    "saved_profile_tool_binding_digest",
                    "saved_profile_tool_binding_set_digest",
                ):
                    candidates = (
                        (DIGEST, OTHER_DIGEST)
                        if field.endswith("digest")
                        else (IDENTITY, OTHER_IDENTITY)
                    )
                    other = next(item for item in candidates if item != derived.payload[field])
                    with (
                        self.subTest(field=field),
                        self.assertRaises(AgentToolContractValidationError),
                    ):
                        record.require_operation(
                            ToolOperationApproval(derived.payload | {field: other})
                        )
                with self.assertRaises(AgentToolContractValidationError):
                    RememberedToolApproval(dict(record.payload) | {"scope": "conversation"})

    def test_connection_receipt_requires_membership_and_the_reviewed_effect_and_recipient(self):
        value = consent_payload(typed=False)
        source = value["source_approval"] | {
            "presenter_origin": "local.http",
            "presenter_decision_proof_digest": DIGEST,
        }
        binding = source["saved_profile_tool_binding_digest"]
        member = connection_member(source, conversation=False)
        value.update(
            schema_id=REQUEST_CONNECTION_APPROVAL_SCHEMA,
            scope="request",
            source_profile_id=value.pop("profile_id"),
            source_approval=source,
            members={binding: member},
        )
        record = RememberedToolApproval(value)
        self.assertTrue(record.admits_identity(binding, member["identity"]))
        self.assertFalse(record.admits_identity(binding, OTHER_DIGEST))
        other_binding = next(key for key in (DIGEST, OTHER_DIGEST) if key != binding)
        self.assertFalse(record.admits_identity(other_binding, member["identity"]))
        derived = web_followup(record)
        record.require_operation(derived)
        for change in (
            {"saved_profile_tool_binding_digest": other_binding},
            {"leaf_scope_digest": OTHER_DIGEST},
            {"effect_class": "idempotent_write"},
            {
                "destination_model": dict(source["destination_model"])
                | {"provider_plugin_id": "fixture.other_model"}
            },
        ):
            with self.subTest(change=change), self.assertRaises(AgentToolContractValidationError):
                record.require_operation(ToolOperationApproval(derived.payload | change))
        with self.assertRaises(AgentToolContractValidationError):
            RememberedToolApproval(value | {"members": {other_binding: member}})

    def test_signed_conversation_selection_binds_each_members_authority_across_runs(self):
        value = consent_payload(typed=False)
        source = value["source_approval"] | {
            "presenter_origin": "local.http",
            "presenter_decision_proof_digest": DIGEST,
        }
        anchor = source["saved_profile_tool_binding_digest"]
        member = connection_member(source, conversation=True)
        sibling = {
            "saved_profile_tool_binding_digest": OTHER_DIGEST,
            "leaf_scope_digest": OTHER_DIGEST,
        }
        members = {
            anchor: member,
            OTHER_DIGEST: connection_member(source | sibling, conversation=True)
            | {"identity": OTHER_DIGEST},
        }
        value.update(
            schema_id=CONVERSATION_CONNECTION_APPROVAL_SCHEMA,
            source_approval=source,
            members=members,
            tool_identity_digest=conversation_connection_identity(members),
        )
        record = RememberedToolApproval(value)
        derived = web_followup(
            record,
            **sibling,
            run_id=OTHER_IDENTITY,
            job_id=OTHER_IDENTITY,
            leaf_consumer_requirement_digest=OTHER_DIGEST,
        )
        record.require_operation(derived)
        self.assertTrue(record.admits_identity(OTHER_DIGEST, OTHER_DIGEST))
        self.assertFalse(record.admits_identity(OTHER_DIGEST, DIGEST))
        for change in (
            {"saved_profile_tool_binding_digest": anchor},
            {"agent_use_scope_digest": OTHER_DIGEST},
            {"leaf_scope_digest": source["leaf_scope_digest"]},
            {"saved_profile_tool_binding_set_digest": OTHER_DIGEST},
            {"presenter_origin": "local.cli"},
            {"destination_model": source["destination_model"] | {"model_id": "other"}},
        ):
            with self.subTest(change=change), self.assertRaises(AgentToolContractValidationError):
                record.require_operation(ToolOperationApproval(derived.payload | change))
        with self.assertRaises(AgentToolContractValidationError):
            record.revoke(now=NOW).require_operation(derived)
        for change in (
            {"members": {anchor: member}},
            {"members": members | {DIGEST: member}},
            {"members": members | {OTHER_DIGEST: member}},
            {"scope": "profile", "conversation_id": None},
            {"schema_id": REMEMBERED_TOOL_APPROVAL_SCHEMA},
            {"source_approval": source_approval(typed=False).payload},
        ):
            with self.subTest(change=change), self.assertRaises(AgentToolContractValidationError):
                RememberedToolApproval(value | change)
        # A full selection must fit the existing record and event bounds.
        full = members | {f"sha256:{i:064x}": member for i in range(30)}
        large = RememberedToolApproval(
            value
            | {"members": full, "tool_identity_digest": conversation_connection_identity(full)}
        )
        self.assertEqual(len(large.revoke(now=NOW).payload["members"]), 32)

    def test_typed_lifecycle_requires_matching_consent_variant(self):
        typed = RememberedToolApproval(consent_payload())
        mcp = RememberedToolApproval(consent_payload(typed=False))
        for record, other in ((typed, mcp), (mcp, typed)):
            derived = derived_approval(record)
            self.assertTrue(derived.remembered)
            self.assertTrue(derived.derived)
            record.require_operation(derived)
            consumed = derived.transition("consumed", expected_revision=2, now=NOW)
            derived.require_successor(consumed, now=NOW)
            record.require_operation(consumed)
            with self.assertRaises(AgentToolContractValidationError):
                record.revoke(now=NOW).require_operation(derived)
            crossed = ToolOperationApproval(
                derived_approval(other).payload
                | {
                    "remembered_approval_id": record.payload["consent_id"],
                    "remembered_approval_digest": record.digest,
                }
            )
            with self.assertRaises(AgentToolContractValidationError):
                record.require_operation(crossed)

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

    def test_typed_identity_pins_authority_and_ignores_only_selection_observations(self):
        value = execution_binding_payload()
        binding = SavedToolBinding(value)
        model = model_scope(SavedToolBindingSet((binding,)))
        agent = agent_release() | {
            "execution_profile": source_approval().payload["execution_profile"]
        }
        before = typed_remembered_tool_identity(binding, model, agent)
        refreshed = SavedToolBinding(
            value
            | {
                "binding_id": OTHER_IDENTITY,
                "tool_options_snapshot_id": OTHER_IDENTITY,
                "model_options_observation_digest": OTHER_DIGEST,
            }
        )
        self.assertEqual(typed_remembered_tool_identity(refreshed, model, agent), before)
        for changes in (
            {"runtime_artifact_revision": OTHER_DIGEST},
            {"activated_manifest_digest": OTHER_DIGEST},
            {"execution_context_digest": OTHER_DIGEST},
            {
                "host_service_bindings": [
                    {"service_id": "fixture.service.v1", "binding_fingerprint": OTHER_DIGEST}
                ]
            },
            {
                "effective_policy": value["effective_policy"]
                | {"effect_floor": "non_idempotent_write"}
            },
        ):
            with self.subTest(changes=changes):
                self.assertNotEqual(
                    typed_remembered_tool_identity(SavedToolBinding(value | changes), model, agent),
                    before,
                )
        self.assertNotEqual(
            typed_remembered_tool_identity(
                binding, model, agent | {"agent_runtime_artifact_revision": OTHER_DIGEST}
            ),
            before,
        )
        self.assertNotEqual(
            typed_remembered_tool_identity(
                binding,
                SimpleNamespace(
                    schema_id=model.schema_id,
                    payload=model.payload
                    | {"model": model.payload["model"] | {"model_id": "another-model"}},
                ),
                agent,
            ),
            before,
        )
        with self.assertRaises(AgentToolContractValidationError):
            typed_remembered_tool_identity(SavedToolBinding(typed_binding_payload()), model, agent)
        with self.assertRaises(AgentToolContractValidationError):
            remembered_tool_identity(binding, model, agent)

    def test_only_exact_execution_leaf_advertises_typed_conversation_choice(self):
        binding = SavedToolBinding(execution_binding_payload())
        leaf = TypedToolExecutionAuthorityScope(binding)
        owner = SimpleNamespace(
            _remote=None,
            _remember_context={"profile_id": PROFILE, "conversation_id": IDENTITY},
            _journal=SimpleNamespace(
                _authority={binding.digest: (None, None, (leaf.schema_id, leaf.digest))}
            ),
        )
        self.assertEqual(remembered_consent_scopes(owner, binding), ("conversation",))
        local = SavedToolBinding(execution_binding_payload() | {"host_service_bindings": []})
        local_leaf = TypedToolExecutionAuthorityScope(local)
        owner._journal._authority[local.digest] = (
            None,
            None,
            (local_leaf.schema_id, local_leaf.digest),
        )
        self.assertEqual(remembered_consent_scopes(owner, local), ("conversation",))
        owner._journal._authority[binding.digest] = (None, None, (leaf.schema_id, OTHER_DIGEST))
        self.assertEqual(remembered_consent_scopes(owner, binding), ())
        self.assertEqual(
            remembered_consent_scopes(owner, SavedToolBinding(typed_binding_payload())), ()
        )
        remote = SavedToolBinding(remote_binding_payload())
        self.assertEqual(remembered_consent_scopes(owner, remote), ("conversation", "profile"))
        owner._presenter_origin = "local.http"
        other = SimpleNamespace(payload=remote.payload | {"endpoint_digest": OTHER_DIGEST})
        owner._admission = SimpleNamespace(_bindings=SimpleNamespace(bindings=(remote, other)))
        self.assertNotIn("conversation_connection", remembered_consent_scopes(owner, remote))
        owner._remote = object()
        self.assertEqual(remembered_consent_scopes(owner, remote), ())
        self.assertEqual(remembered_consent_scopes(owner, binding), ())

    def test_unsupported_scope_is_rejected_before_transaction_or_cas(self):
        approval = source_approval()
        for scopes, choice in (
            (("conversation", "request_connection"), "conversation_connection"),
            (("conversation",), "profile"),
            ((), "conversation"),
            ((), "profile"),
        ):
            owner = SimpleNamespace(
                _pending=SimpleNamespace(
                    review=FunctionToolOperationReview(approval, "review", scopes)
                ),
                _admission=Mock(),
                _store=Mock(),
            )
            with (
                self.subTest(scopes=scopes, choice=choice),
                self.assertRaises(FunctionToolAdmissionError),
            ):
                FunctionToolOperationApprovals._decide_cas(
                    owner, approval, approval, NOW, remember_scope=choice
                )
            self.assertEqual(owner._admission.mock_calls, [])
            self.assertEqual(owner._store.mock_calls, [])
