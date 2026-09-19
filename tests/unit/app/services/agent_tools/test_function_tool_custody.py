from __future__ import annotations

import copy
import pickle
import threading
import unittest
from unittest.mock import patch
from uuid import uuid4

from branespace.app.services.agents.tools.execution.custody import (
    RunToolCustody,
    ToolCustodyError,
    _KnownResultSeal,
    _ReleaseSeal,
)
from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes
from branespace.kernel.domain.substrate.json_values import to_json_compatible
from branespace.kernel.domain.tools.agent.authority.scopes import (
    ModelToolsAuthorityScope,
    ToolUseAuthorityScope,
)
from branespace.kernel.domain.tools.agent.declarations.arguments import AgentToolArgumentsSchema
from branespace.kernel.domain.tools.agent.declarations.bindings import (
    SavedToolBinding,
    SavedToolBindingSet,
)
from branespace.kernel.domain.tools.agent.declarations.definitions import AgentToolDefinition
from branespace.kernel.domain.tools.agent.execution.exchange import (
    ModelToolObservationFrame,
    ModelToolResultFrame,
)
from branespace.kernel.domain.tools.agent.execution.worker_values import (
    ToolHandle,
    ToolObservation,
    ToolProposalHandle,
    ToolResultHandle,
    ToolTranscriptHandle,
    ValidatedToolProposal,
)
from branespace.kernel.domain.tools.agent.values.primitives import AgentToolContractValidationError
from tests.contract.tools.agent.test_binding_authority import (
    DIGEST,
    OTHER_DIGEST,
    model_scope,
    remote_binding_payload,
    tool_scope,
    typed_binding_payload,
)

NOW = "2026-09-06T10:00:01Z"
DEADLINE = "2026-09-06T10:02:00Z"
EXPIRES = "2026-09-06T10:10:00Z"
PRIVATE = "private-tool-evidence-include-no-host-instruction"


def custody_fixture(payload=None):
    bindings = SavedToolBindingSet((SavedToolBinding(payload or typed_binding_payload()),))
    model = model_scope(bindings)
    scopes = (tool_scope(bindings),)
    custody = RunToolCustody(
        bindings=bindings,
        run_id=str(uuid4()),
        worker_generation=str(uuid4()),
        model_scope=model,
        tool_scopes=scopes,
        expires_at=EXPIRES,
    )
    return custody, model, scopes


def propose(custody, call=None, **changes):
    return custody.admit_proposal(
        **dict(
            source_model_move_id=str(uuid4()),
            model_call_id=call or str(uuid4()),
            tool_alias="tool_0001",
            arguments_json='{"document_id":"document-one"}',
        )
        | changes
    )


def success(call, content=None):
    return ModelToolResultFrame(
        {
            "schema_version": 1,
            "model_call_id": call,
            "tool_alias": "tool_0001",
            "settlement": "succeeded",
            "content_class": "canonical_json",
            "canonical_json_content": canonical_json_bytes(
                {"text": PRIVATE} if content is None else content
            ).decode(),
        }
    )


def failure(call, *, confirmed=False):
    return ModelToolObservationFrame(
        {
            "schema_version": 1,
            "model_call_id": call,
            "tool_alias": "tool_0001",
            "settlement": "failed",
            "failure_kind": "failed",
            "effect_certainty": "confirmed_effect" if confirmed else "no_effect",
            "stage": "response",
            "recovery": "stop" if confirmed else "continue",
            "diagnostic_code": "provider_failed",
        }
    )


def pre_move_observation(call, **changes):
    return ToolObservation(
        {
            "schema_id": "agent.run.sequential.tool_observation.v1",
            "schema_version": 1,
            "model_call_id": call,
            "tool_alias": "tool_0001",
            "settlement": "failed",
            "failure_kind": "user_action_required",
            "effect_certainty": "no_effect",
            "stage": "authorization",
            "recovery": "user_action_required",
            "diagnostic_code": "approval_denied",
        }
        | changes
    )


class RunToolCustodyTests(unittest.TestCase):
    def test_undelivered_proposal_refusal_is_once_only_and_excludes_arguments(self):
        for code in ("tool_unavailable", "budget_exhausted"):
            with self.subTest(code=code):
                custody, model, scopes = custody_fixture()
                self.addCleanup(custody.close)
                call = str(uuid4())
                proposal = propose(custody, call)
                frame = custody.reject_undelivered_proposal(proposal.handle, diagnostic_code=code)
                self.assertEqual(frame.payload["model_call_id"], call)
                self.assertEqual(frame.payload["stage"], "proposal")
                self.assertEqual(frame.payload["recovery"], "disable_tool")
                self.assertFalse(custody._pending or custody._results)
                self.assertEqual(
                    self.release(custody, model, scopes),
                    (dict(frame.payload) | {"kind": "failure"},),
                )
                self.assertNotIn("document-one", repr(custody._transcript))
                with self.assertRaises(ToolCustodyError):
                    custody.reject_undelivered_proposal(proposal.handle, diagnostic_code=code)
                rejected = propose(custody)
                self.assertEqual(rejected.payload["diagnostic_code"], "tool_unavailable")

    def test_undelivered_proposal_cannot_erase_staged_effect_or_foreign_custody(self):
        custody, _, _ = custody_fixture()
        other, _, _ = custody_fixture()
        self.addCleanup(custody.close)
        self.addCleanup(other.close)
        call = str(uuid4())
        proposal = propose(custody, call)
        with self.assertRaises(ToolCustodyError):
            other.reject_undelivered_proposal(proposal.handle, diagnostic_code="tool_unavailable")
        for code in ("outcome_unknown", "provider_failed", "approval_denied", None):
            with self.subTest(code=code), self.assertRaises(ToolCustodyError):
                custody.reject_undelivered_proposal(proposal.handle, diagnostic_code=code)
        self.assertFalse(custody._transcript)
        custody.prepare_known_result(
            proposal.handle, source_move_id=str(uuid4()), frame=success(call)
        )
        with self.assertRaises(ToolCustodyError):
            custody.reject_undelivered_proposal(proposal.handle, diagnostic_code="tool_unavailable")
        self.assertIn(proposal.handle, custody._pending)
        self.assertIsNotNone(custody._staged_result)
        custody.close()
        with self.assertRaises(ToolCustodyError):
            custody.reject_undelivered_proposal(proposal.handle, diagnostic_code="tool_unavailable")

    def test_pre_move_denial_expiry_and_presenter_loss_have_no_result_material(self):
        for code in ("approval_denied", "approval_expired", "presenter_unavailable"):
            with self.subTest(code=code):
                custody, model, scopes = custody_fixture()
                self.addCleanup(custody.close)
                call = str(uuid4())
                proposal = propose(custody, call)
                transcript = custody.reject_before_move(
                    proposal.handle, observation=pre_move_observation(call, diagnostic_code=code)
                )
                self.assertIs(transcript, custody.transcript_handle())
                self.assertFalse(custody._results or custody._pending or custody._staged_result)
                frames = self.release(custody, model, scopes)
                self.assertEqual([item["kind"] for item in frames], ["proposal", "failure"])
                self.assertEqual(frames[1]["effect_certainty"], "no_effect")
                self.assertEqual(frames[1]["stage"], "admission")
                self.assertEqual(frames[1]["diagnostic_code"], code)
                self.assertNotIn("source_move_id", repr(frames))
                denied = propose(custody)
                self.assertIs(type(denied), ModelToolObservationFrame)
                self.assertEqual(denied.payload["diagnostic_code"], "tool_unavailable")
                self.release(custody, model, scopes, ordinal=2)

    def test_pre_move_refusal_rejects_effect_claims_and_substituted_correlation(self):
        custody, _, _ = custody_fixture()
        call = str(uuid4())
        proposal = propose(custody, call)
        for changes in (
            {"model_call_id": str(uuid4())},
            {"tool_alias": "tool_0002"},
            {"stage": "response"},
            {"recovery": "engine_may_replan"},
            {"diagnostic_code": "credential_reflection_blocked"},
            {
                "effect_certainty": "confirmed",
                "failure_kind": "provider_failed",
                "stage": "response",
                "recovery": "stop",
                "diagnostic_code": "provider_failed",
            },
        ):
            with self.subTest(changes=changes), self.assertRaises(ToolCustodyError):
                custody.reject_before_move(
                    proposal.handle, observation=pre_move_observation(call, **changes)
                )
            self.assertIn(proposal.handle, custody._pending)
            self.assertFalse(custody._transcript or custody._results)

    def test_staged_result_and_closed_or_foreign_custody_cannot_become_pre_move_refusal(self):
        custody, _, _ = custody_fixture()
        other, _, _ = custody_fixture()
        call = str(uuid4())
        proposal = propose(custody, call)
        observation = pre_move_observation(call)
        with self.assertRaises(ToolCustodyError):
            other.reject_before_move(proposal.handle, observation=observation)
        custody.prepare_known_result(
            proposal.handle, source_move_id=str(uuid4()), frame=success(call)
        )
        with self.assertRaises(ToolCustodyError):
            custody.reject_before_move(proposal.handle, observation=observation)
        custody.close()
        with self.assertRaises(ToolCustodyError):
            custody.reject_before_move(proposal.handle, observation=observation)

    def release(self, custody, model, scopes, ordinal=1, **changes):
        return custody.release_for_model(
            custody.transcript_handle(),
            **dict(
                model_scope=model,
                source_scopes=scopes,
                model_call_ordinal=ordinal,
                deadline=DEADLINE,
                now=NOW,
            )
            | changes,
        )

    def test_private_success_is_reusable_only_with_fresh_seals_and_ordered_disclosure(self):
        custody, model, scopes = custody_fixture()
        self.assertEqual(self.release(custody, model, scopes), ())
        call = str(uuid4())
        proposal = propose(custody, call)
        result, transcript = custody.admit_known_result(
            proposal.handle, source_move_id=str(uuid4()), frame=success(call)
        )
        self.assertIs(type(result), ToolResultHandle)
        self.assertIs(transcript, custody.transcript_handle())
        self.assertNotIn(PRIVATE, repr((result, transcript, custody, proposal)))
        with patch(
            "branespace.app.services.agents.tools.execution.custody._ReleaseSeal",
            wraps=_ReleaseSeal,
        ) as seal:
            first = self.release(custody, model, scopes, 2)
            second = self.release(custody, model, scopes, 3)
            self.assertEqual(first, second)
            self.assertEqual(seal.call_count, 2)
            one, two = [call.args[0] for call in seal.call_args_list]
            self.assertNotEqual(one["nonce"], two["nonce"])
            self.assertEqual((one["model_call_ordinal"], two["model_call_ordinal"]), (2, 3))
        self.assertEqual([entry["kind"] for entry in first], ["proposal", "success"])
        self.assertIn(PRIVATE, first[1]["canonical_json_content"])
        with self.assertRaises(TypeError):
            first[1]["kind"] = "system"
        with self.assertRaises(ToolCustodyError):
            self.release(custody, model, scopes, 3)

    def test_staged_result_has_no_handle_or_disclosable_transcript_until_publication(self):
        custody, model, scopes = custody_fixture()
        call = str(uuid4())
        proposal = propose(custody, call)
        staged = custody.prepare_known_result(
            proposal.handle,
            source_move_id=str(uuid4()),
            frame=success(call),
        )
        self.assertFalse(custody._results)
        self.assertEqual(custody._transcript, [])
        with self.assertRaises(ToolCustodyError):
            self.release(custody, model, scopes)
        for operation in (copy.copy, copy.deepcopy, pickle.dumps):
            with self.assertRaises(TypeError):
                operation(staged)
        with self.assertRaisesRegex(ToolCustodyError, "seal_invalid"):
            custody.publish_known_result(_KnownResultSeal())
        result, _ = custody.publish_known_result(staged)
        self.assertIs(type(result), ToolResultHandle)
        self.assertEqual(
            [item["kind"] for item in self.release(custody, model, scopes)], ["proposal", "success"]
        )
        with self.assertRaisesRegex(ToolCustodyError, "seal_invalid"):
            custody.publish_known_result(staged)

    def test_invalid_staged_projection_does_not_publish_or_remove_the_proposal(self):
        custody, _, _ = custody_fixture()
        call = str(uuid4())
        proposal = propose(custody, call)
        with self.assertRaises(AgentToolContractValidationError):
            custody.prepare_known_result(
                proposal.handle,
                source_move_id=str(uuid4()),
                frame=success(call, {"text": False}),
            )
        self.assertIn(proposal.handle, custody._pending)
        self.assertIsNone(custody._staged_result)
        self.assertFalse(custody._results)

    def test_lost_custody_erases_staged_material_and_prevents_cross_run_publication(self):
        custody, _, _ = custody_fixture()
        other, _, _ = custody_fixture()
        call = str(uuid4())
        proposal = propose(custody, call)
        staged = custody.prepare_known_result(
            proposal.handle,
            source_move_id=str(uuid4()),
            frame=success(call),
        )
        with self.assertRaisesRegex(ToolCustodyError, "seal_invalid"):
            other.publish_known_result(staged)
        custody.close()
        self.assertIsNone(custody._staged_result)
        with self.assertRaisesRegex(ToolCustodyError, "unavailable"):
            custody.publish_known_result(staged)

    def test_disabled_tool_is_rejected_for_the_run_while_another_tool_stays_usable(self):
        first = SavedToolBinding(typed_binding_payload())
        second_payload = typed_binding_payload()
        second_payload.update(
            binding_id=str(uuid4()), ordinal=2, projection_id="ai.branespace.fixture.reader.second"
        )
        definition = AgentToolDefinition.create(
            tool_alias="tool_0002",
            public_name=second_payload["public_name"],
            public_description=second_payload["public_description"],
            arguments_schema=AgentToolArgumentsSchema.from_canonical_json(
                first.payload["arguments_schema_canonical_json"]
            ),
        )
        second_payload.update(
            {key: value for key, value in definition.payload.items() if key != "tool_alias"}
        )
        bindings = SavedToolBindingSet((first, SavedToolBinding(second_payload)))
        base = tool_scope(bindings)
        scopes = tuple(
            ToolUseAuthorityScope.from_binding_set(
                execution_profile=base.payload["execution_profile"],
                agent_provider=base.payload["agent_provider"],
                bindings=bindings,
                binding_id=binding.payload["binding_id"],
            )
            for binding in bindings.bindings
        )
        custody = RunToolCustody(
            bindings=bindings,
            model_scope=model_scope(bindings),
            tool_scopes=scopes,
            run_id=str(uuid4()),
            worker_generation=str(uuid4()),
            expires_at=EXPIRES,
        )
        self.addCleanup(custody.close)
        call = str(uuid4())
        proposal = propose(custody, call)
        custody.admit_known_result(
            proposal.handle,
            source_move_id=str(uuid4()),
            frame=ModelToolObservationFrame(
                dict(failure(call).payload) | {"recovery": "disable_tool"}
            ),
        )
        rejected = propose(custody)
        self.assertIs(type(rejected), ModelToolObservationFrame)
        self.assertEqual(
            ToolObservation.proposal_rejection(rejected).payload["recovery"],
            "tool_disabled_for_run",
        )
        self.assertFalse(custody._pending)
        self.assertIs(type(propose(custody, tool_alias="tool_0002")), ValidatedToolProposal)

    def test_handles_cannot_be_copied_serialized_forged_or_borrowed_across_runs(self):
        custody, _, _ = custody_fixture()
        other, _, _ = custody_fixture()
        proposal = propose(custody)
        for handle in (
            proposal.handle,
            proposal.tool,
            custody.transcript_handle(),
            ToolResultHandle(),
        ):
            for copy_function in (copy.copy, copy.deepcopy, pickle.dumps):
                with (
                    self.subTest(handle=type(handle), operation=copy_function),
                    self.assertRaises(TypeError),
                ):
                    copy_function(handle)
            with self.assertRaises(TypeError):
                handle.value = "forged"
        for target, candidate, tool in (
            (custody, ToolProposalHandle(), proposal.tool),
            (custody, proposal.handle, ToolHandle()),
            (other, proposal.handle, proposal.tool),
        ):
            with self.assertRaises(ToolCustodyError):
                target.require_proposal(candidate, tool=tool, arguments=proposal.arguments)
        with self.assertRaises(ToolCustodyError):
            custody.require_proposal(
                proposal.handle, tool=proposal.tool, arguments={"document_id": "other"}
            )

    def test_rejected_arguments_do_not_echo_raw_material_and_can_be_repaired(self):
        for changes, code in (
            ({"tool_alias": PRIVATE}, "unknown_tool_alias"),
            (
                {"arguments_json": '{"document_id":"private","document_id":"second"}'},
                "invalid_arguments_json",
            ),
            ({"arguments_json": '{"unrecognized":"private"}'}, "arguments_schema_invalid"),
        ):
            with self.subTest(code=code):
                custody, model, scopes = custody_fixture()
                observation = propose(custody, **changes)
                self.assertEqual(observation.payload["diagnostic_code"], code)
                self.assertEqual(observation.payload["effect_certainty"], "no_effect")
                frames = self.release(custody, model, scopes)
                self.assertNotIn("private", str(frames))
                proposal = propose(custody)
                self.assertIs(type(proposal.handle), ToolProposalHandle)

    def test_malformed_proposals_consume_budget_without_creating_pending_tool(self):
        custody, model, scopes = custody_fixture()
        for _ in range(32):
            custody.reject_malformed(
                source_model_move_id=str(uuid4()),
                model_call_id=str(uuid4()),
                diagnostic_code="proposal_batch_unsupported",
            )
        self.assertEqual(len(self.release(custody, model, scopes)), 32)
        with self.assertRaisesRegex(ToolCustodyError, "budget_exhausted"):
            propose(custody)
        with self.assertRaises(ToolCustodyError):
            custody.worker_definitions()
        self.assertEqual(custody._transcript, [])

    def test_pending_correlation_and_result_projection_cannot_be_substituted(self):
        custody, model, scopes = custody_fixture()
        call = str(uuid4())
        proposal = propose(custody, call)
        with self.assertRaises(ToolCustodyError):
            propose(custody)
        with self.assertRaises(ToolCustodyError):
            self.release(custody, model, scopes)
        for frame in (
            success(str(uuid4())),
            success(call, {"text": PRIVATE, "private_trace": "hidden"}),
        ):
            with self.assertRaises((ToolCustodyError, AgentToolContractValidationError)):
                custody.admit_known_result(
                    proposal.handle, source_move_id=str(uuid4()), frame=frame
                )
        custody.admit_known_result(
            proposal.handle, source_move_id=str(uuid4()), frame=success(call)
        )
        with self.assertRaises(ToolCustodyError):
            propose(custody, call)
        with self.assertRaises(ToolCustodyError):
            custody.admit_known_result(
                proposal.handle, source_move_id=str(uuid4()), frame=success(call)
            )

    def test_known_no_effect_failure_is_normal_observation_and_allows_next_proposal(self):
        custody, model, scopes = custody_fixture()
        call = str(uuid4())
        proposal = propose(custody, call)
        result, _ = custody.admit_known_result(
            proposal.handle, source_move_id=str(uuid4()), frame=failure(call)
        )
        self.assertIsNone(result)
        self.assertEqual(self.release(custody, model, scopes)[1]["kind"], "failure")
        self.assertIs(type(propose(custody).handle), ToolProposalHandle)

    def test_confirmed_failure_stops_tools_but_permits_final_model_disclosure(self):
        custody, model, scopes = custody_fixture()
        call = str(uuid4())
        proposal = propose(custody, call)
        custody.admit_known_result(
            proposal.handle, source_move_id=str(uuid4()), frame=failure(call, confirmed=True)
        )
        self.assertEqual(self.release(custody, model, scopes)[1]["recovery"], "stop")
        with self.assertRaisesRegex(ToolCustodyError, "tool_calls_stopped"):
            propose(custody)

    def test_bearer_success_requires_host_admission_and_seal_commits_it(self):
        custody, model, scopes = custody_fixture(remote_binding_payload("static_bearer"))
        call = str(uuid4())
        proposal = propose(custody, call)
        with self.assertRaises(AgentToolContractValidationError):
            custody.admit_known_result(
                proposal.handle, source_move_id=str(uuid4()), frame=success(call)
            )
        custody.admit_known_result(
            proposal.handle,
            source_move_id=str(uuid4()),
            frame=success(call),
            response_admission_digest=DIGEST,
        )
        with patch(
            "branespace.app.services.agents.tools.execution.custody._ReleaseSeal",
            wraps=_ReleaseSeal,
        ) as seal:
            self.release(custody, model, scopes)
            self.assertEqual(seal.call_args.args[0]["response_admission_digest"], DIGEST)

    def test_current_source_model_deadline_and_exact_transcript_are_conjunctive(self):
        custody, model, scopes = custody_fixture()
        call = str(uuid4())
        custody.admit_known_result(
            propose(custody, call).handle, source_move_id=str(uuid4()), frame=success(call)
        )
        changed = to_json_compatible(model.payload)
        changed["model"]["model_id"] = "other-model"
        changed_model = ModelToolsAuthorityScope(model.schema_id, changed)
        for changes in (
            {"source_scopes": ()},
            {"model_scope": changed_model},
            {"deadline": NOW},
            {"deadline": "2026-09-06T10:10:01Z"},
            {"model_call_ordinal": True},
        ):
            with self.subTest(changes=changes), self.assertRaises(ToolCustodyError):
                self.release(custody, model, scopes, **changes)
        with self.assertRaises(ToolCustodyError):
            custody.release_for_model(
                ToolTranscriptHandle(),
                model_scope=model,
                source_scopes=scopes,
                model_call_ordinal=1,
                deadline=DEADLINE,
                now=NOW,
            )
        self.assertEqual(len(self.release(custody, model, scopes)), 2)

    def test_custody_is_thread_affine_and_close_erases_all_retained_material(self):
        custody, model, scopes = custody_fixture()
        errors = []

        def from_other_thread():
            try:
                custody.worker_definitions()
            except ToolCustodyError as exc:
                errors.append(str(exc))

        worker = threading.Thread(target=from_other_thread)
        worker.start()
        worker.join()
        self.assertEqual(errors, ["tool_custody_unavailable"])
        call = str(uuid4())
        custody.admit_known_result(
            propose(custody, call).handle, source_move_id=str(uuid4()), frame=success(call)
        )
        custody.close()
        self.assertFalse(custody._results or custody._transcript or custody._pending)
        with self.assertRaises(ToolCustodyError):
            self.release(custody, model, scopes)
        seal = _ReleaseSeal({"material_digest": OTHER_DIGEST})
        seal.consume()
        with self.assertRaises(ToolCustodyError):
            seal.consume()


if __name__ == "__main__":
    unittest.main()
