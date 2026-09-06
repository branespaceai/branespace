from __future__ import annotations

import copy
import pickle
import threading
import unittest
from unittest.mock import patch
from uuid import uuid4

from branespace.app.services.agent_tools.function_tool_custody import (
    RunToolCustody,
    ToolCustodyError,
    _ReleaseSeal,
)
from branespace.kernel.domain.agent_tools.authority import ModelToolsAuthorityScope
from branespace.kernel.domain.agent_tools.bindings import SavedToolBinding, SavedToolBindingSet
from branespace.kernel.domain.agent_tools.exchange import (
    ModelToolObservationFrame,
    ModelToolResultFrame,
)
from branespace.kernel.domain.agent_tools.primitives import AgentToolContractValidationError
from branespace.kernel.domain.agent_tools.worker_values import (
    ToolHandle,
    ToolProposalHandle,
    ToolResultHandle,
    ToolTranscriptHandle,
)
from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes
from branespace.kernel.domain.substrate.json_values import to_json_compatible
from tests.contract.tools.test_binding_authority import (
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


class RunToolCustodyTests(unittest.TestCase):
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
            "branespace.app.services.agent_tools.function_tool_custody._ReleaseSeal",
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
            "branespace.app.services.agent_tools.function_tool_custody._ReleaseSeal",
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
