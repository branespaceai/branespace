from __future__ import annotations

import threading
import unittest
from uuid import uuid4

from branespace.app.services.agents.tools.execution.custody import (
    RunToolCustody,
    ToolCustodyError,
    _ReleaseSeal,
)
from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes
from branespace.kernel.domain.substrate.json_values import to_json_compatible
from branespace.kernel.domain.tools.agent.authority.scopes import (
    ModelToolsAuthorityScope,
)
from branespace.kernel.domain.tools.agent.declarations.bindings import (
    SavedToolBinding,
    SavedToolBindingSet,
)
from branespace.kernel.domain.tools.agent.execution.exchange import (
    ModelToolObservationFrame,
    ModelToolResultFrame,
)
from branespace.kernel.domain.tools.agent.execution.worker_values import (
    ToolObservation,
    ToolProposalHandle,
    ToolTranscriptHandle,
)
from tests.contract.tools.agent.test_binding_authority import (
    OTHER_DIGEST,
    model_scope,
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
