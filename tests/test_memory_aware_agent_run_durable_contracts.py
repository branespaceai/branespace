from __future__ import annotations

import hashlib
import unittest
from collections.abc import Mapping
from typing import Any

from branespace.kernel.domain.agent_runs import (
    AGENT_RUN_FAILURE_REASON_PRECEDENCE,
    AGENT_RUN_LOCAL_HTTP_COMMAND_ORIGIN,
    AgentRunInitiator,
)
from branespace.kernel.domain.json_values import to_json_compatible
from branespace.kernel.domain.memory_aware_agent_runs import (
    AGENT_RUN_MEMORY_AWARE_FAILURE_CLOSURE_FIELDS,
    AGENT_RUN_MEMORY_AWARE_FAILURE_REASON_PRECEDENCE,
    AGENT_RUN_MEMORY_AWARE_JOB_METADATA_FIELDS,
    AGENT_RUN_MEMORY_AWARE_MODEL_INFERENCE_INTENT_FIELDS,
    AGENT_RUN_MEMORY_AWARE_MOVE_METADATA_FIELDS,
    AGENT_RUN_MEMORY_SELECTION_RECORDED_FIELDS,
    AgentRunMemoryAwareAuthorityScope,
    AgentRunMemoryAwareBinding,
    AgentRunMemoryAwareContractValidationError,
    agent_run_memory_aware_failure_closure_payload,
    agent_run_memory_aware_job_metadata_payload,
    agent_run_memory_aware_model_inference_intent_payload,
    agent_run_memory_aware_move_metadata_payload,
    agent_run_memory_selection_recorded_payload,
    parse_agent_run_memory_aware_failure_closure_payload,
    parse_agent_run_memory_aware_job_metadata_payload,
    parse_agent_run_memory_aware_model_inference_intent_payload,
    parse_agent_run_memory_aware_move_metadata_payload,
    parse_agent_run_memory_selection_recorded_payload,
)
from branespace.kernel.domain.memory_operation_authority import (
    MemoryObserveBinding,
    MemoryRecallBinding,
)
from branespace.kernel.domain.memory_operations import MEMORY_RECALL_MAX_ITEM_COUNT
from branespace.kernel.domain.model_inference_authority import (
    DATA_EGRESS_CLASS_NONE,
    PROVIDER_CLASS_DETERMINISTIC_TEST,
    ModelInferenceAuthorityScope,
)

_AGENT_PROVIDER_ID = "ai.example.agent.memory_aware"
_AGENT_PLUGIN_ID = "ai.example.agent"
_MODEL_PROVIDER_ID = "ai.example.model.terminal"
_MODEL_PLUGIN_ID = "ai.example.model"
_MODEL_ID = "fixture:model-v1"
_AGENT_MANIFEST_DIGEST = "sha256:" + ("1" * 64)
_AGENT_ARTIFACT_REVISION = "sha256:" + ("2" * 64)
_MODEL_MANIFEST_DIGEST = "sha256:" + ("3" * 64)
_MODEL_ARTIFACT_REVISION = "sha256:" + ("4" * 64)
_RUNTIME_REQUIREMENT_DIGEST = "sha256:" + ("5" * 64)


class MemoryAwareAgentRunDurableContractTests(unittest.TestCase):
    def test_builders_emit_exact_initiator_capable_content_free_shapes(self) -> None:
        binding, authority = _profile(recall_required=(True, False), observe_count=1)
        plugin_initiator = AgentRunInitiator.for_plugin("ai.example.caller")
        local_initiator = AgentRunInitiator.for_local_operator(
            command_origin=AGENT_RUN_LOCAL_HTTP_COMMAND_ORIGIN
        )
        job = agent_run_memory_aware_job_metadata_payload(
            agent_run_invocation_id="invocation-1",
            initiator=plugin_initiator,
            binding=binding,
            authority_scope=authority,
        )
        move = agent_run_memory_aware_move_metadata_payload(
            agent_run_invocation_id="invocation-1",
            binding=binding,
            authority_scope=authority,
        )
        selection = _selection_payload(binding, authority)
        intent = agent_run_memory_aware_model_inference_intent_payload(
            agent_run_invocation_id="invocation-1",
            child_model_invocation_id="child-1",
            job_id="job-1",
            run_id="run-1",
            move_id="move-1",
            memory_selection_event_id="selection-event-1",
            initiator=local_initiator,
            binding=binding,
            authority_scope=authority,
        )
        failure = agent_run_memory_aware_failure_closure_payload(
            agent_run_invocation_id="invocation-1",
            job_id="job-1",
            run_id="run-1",
            move_id="move-1",
            initiator=local_initiator,
            binding=binding,
            authority_scope=authority,
            failure_reason_code="bound_model_failed",
            memory_selection_recorded=True,
            model_intent_recorded=True,
            model_relation_recorded=True,
            outer_trace_recorded=True,
        )

        cases = (
            (job, AGENT_RUN_MEMORY_AWARE_JOB_METADATA_FIELDS),
            (move, AGENT_RUN_MEMORY_AWARE_MOVE_METADATA_FIELDS),
            (selection, AGENT_RUN_MEMORY_SELECTION_RECORDED_FIELDS),
            (intent, AGENT_RUN_MEMORY_AWARE_MODEL_INFERENCE_INTENT_FIELDS),
            (failure, AGENT_RUN_MEMORY_AWARE_FAILURE_CLOSURE_FIELDS),
        )
        for payload, fields in cases:
            with self.subTest(fields=fields):
                self.assertEqual(set(payload), fields)
                self.assertIs(payload["payload_persisted"], False)
                self.assertIs(payload["response_data_persisted"], False)

        provider_slot_fields = {
            "provider_id",
            "provider_plugin_id",
            "participant_ordinal",
            "participant_required",
            "binding_digest",
            "authority_scope_schema_id",
            "authority_scope_digest",
        }
        self.assertEqual(set(job["memory_recall_providers"][0]), provider_slot_fields)
        self.assertEqual(
            tuple(slot["participant_ordinal"] for slot in job["memory_recall_providers"]),
            (0, 1),
        )
        self.assertEqual(job["initiator"], plugin_initiator.payload)
        self.assertEqual(intent["initiator"], local_initiator.payload)
        self.assertEqual(intent["memory_selection_event_id"], "selection-event-1")
        self.assertNotIn("initiator", selection)
        self.assertNotIn("recall_fanout_state", selection)
        self.assertNotIn("recalled_memory_item_count", selection)
        self.assertNotIn("agent_authority_scope_schema_id", failure)
        self.assertNotIn("model_authority_scope_schema_id", failure)

        forbidden = {
            "prompt",
            "content",
            "content_hash",
            "text",
            "vector",
            "score",
            "rank",
            "handle",
            "private_item_id",
            "revision_id",
            "generation_id",
            "provider_body",
        }
        for payload, _fields in cases:
            self.assertFalse(forbidden & _all_keys(_mutable(payload)))
        with self.assertRaises(TypeError):
            job["agent_provider_id"] = "changed"  # type: ignore[index]
        with self.assertRaises(TypeError):
            job["memory_recall_providers"][0]["provider_id"] = "changed"  # type: ignore[index]

    def test_skipped_and_successful_zero_lane_recall_are_distinct(self) -> None:
        binding, authority = _profile()
        common = {
            "agent_run_invocation_id": "invocation-1",
            "job_id": "job-1",
            "run_id": "run-1",
            "move_id": "move-1",
            "binding": binding,
            "authority_scope": authority,
            "base_block_count": 1,
            "selected_base_block_count": 1,
            "memory_recall_slots": (),
        }
        skipped = agent_run_memory_selection_recorded_payload(
            recall_attempted=False,
            **common,
        )
        attempted = agent_run_memory_selection_recorded_payload(
            recall_attempted=True,
            **common,
        )

        self.assertIs(skipped["recall_attempted"], False)
        self.assertIs(attempted["recall_attempted"], True)
        self.assertEqual(skipped["memory_recall_slots"], [])
        self.assertEqual(attempted["memory_recall_slots"], [])
        self.assertEqual(
            {key: value for key, value in skipped.items() if key != "recall_attempted"},
            {key: value for key, value in attempted.items() if key != "recall_attempted"},
        )

    def test_selection_enforces_bound_plan_and_slot_count_state_invariants(self) -> None:
        binding, authority = _profile(recall_required=(True, False))
        valid = _selection_slots(binding)
        _selection_payload(binding, authority, slots=valid)
        valid_empty = (dict(valid[0]), dict(valid[1]))
        valid_empty[0].update(
            {
                "slot_state": "valid_empty",
                "recalled_item_count": 0,
                "selected_item_count": 0,
            }
        )
        _selection_payload(binding, authority, slots=valid_empty)

        mismatched = [dict(slot) for slot in valid]
        mismatched[0]["provider_id"] = "ai.example.memory.foreign"
        with self.assertRaises(AgentRunMemoryAwareContractValidationError):
            _selection_payload(binding, authority, slots=tuple(mismatched))
        with self.assertRaises(AgentRunMemoryAwareContractValidationError):
            _selection_payload(binding, authority, slots=())
        with self.assertRaises(AgentRunMemoryAwareContractValidationError):
            _selection_payload(
                binding,
                authority,
                slots=valid,
                recall_attempted=False,
            )

        valid_payload = _mutable(_selection_payload(binding, authority, slots=valid))
        mutations = (
            {"slot_state": "unknown"},
            {"slot_state": "contributed", "recalled_item_count": 0},
            {"recalled_item_count": 1, "selected_item_count": 2},
            {"recalled_item_count": MEMORY_RECALL_MAX_ITEM_COUNT + 1},
            {"recalled_item_count": True},
            {"private_item_id": "must-not-persist"},
        )
        for mutation in mutations:
            candidate = _mutable(valid_payload)
            candidate["memory_recall_slots"][0].update(mutation)
            with (
                self.subTest(mutation=mutation),
                self.assertRaises(AgentRunMemoryAwareContractValidationError),
            ):
                parse_agent_run_memory_selection_recorded_payload(candidate)

        required_optional_failure = _mutable(valid_payload)
        required_optional_failure["memory_recall_slots"][0].update(
            {
                "slot_state": "optional_failed",
                "recalled_item_count": 0,
                "selected_item_count": 0,
            }
        )
        with self.assertRaises(AgentRunMemoryAwareContractValidationError):
            parse_agent_run_memory_selection_recorded_payload(required_optional_failure)

        no_selection = _mutable(valid_payload)
        no_selection["selected_base_block_count"] = 0
        no_selection["memory_recall_slots"][0]["selected_item_count"] = 0
        with self.assertRaises(AgentRunMemoryAwareContractValidationError):
            parse_agent_run_memory_selection_recorded_payload(no_selection)

        for mutation in (
            {"base_block_count": True},
            {"selected_base_block_count": 3},
            {"base_block_count": 2_147_483_648},
        ):
            with self.assertRaises(AgentRunMemoryAwareContractValidationError):
                parse_agent_run_memory_selection_recorded_payload(
                    _mutable(valid_payload) | mutation
                )

    def test_parsers_are_closed_and_failure_lineage_is_coherent(self) -> None:
        binding, authority = _profile(recall_required=(True, False), observe_count=1)
        initiator = AgentRunInitiator.for_plugin("ai.example.caller")
        payloads_and_parsers = (
            (
                agent_run_memory_aware_job_metadata_payload(
                    agent_run_invocation_id="invocation-1",
                    initiator=initiator,
                    binding=binding,
                    authority_scope=authority,
                ),
                parse_agent_run_memory_aware_job_metadata_payload,
            ),
            (
                agent_run_memory_aware_move_metadata_payload(
                    agent_run_invocation_id="invocation-1",
                    binding=binding,
                    authority_scope=authority,
                ),
                parse_agent_run_memory_aware_move_metadata_payload,
            ),
            (
                _selection_payload(binding, authority),
                parse_agent_run_memory_selection_recorded_payload,
            ),
            (
                agent_run_memory_aware_model_inference_intent_payload(
                    agent_run_invocation_id="invocation-1",
                    child_model_invocation_id="child-1",
                    job_id="job-1",
                    run_id="run-1",
                    move_id="move-1",
                    memory_selection_event_id="selection-event-1",
                    initiator=initiator,
                    binding=binding,
                    authority_scope=authority,
                ),
                parse_agent_run_memory_aware_model_inference_intent_payload,
            ),
            (
                agent_run_memory_aware_failure_closure_payload(
                    agent_run_invocation_id="invocation-1",
                    job_id="job-1",
                    run_id="run-1",
                    move_id="move-1",
                    initiator=initiator,
                    binding=binding,
                    authority_scope=authority,
                    failure_reason_code="bound_model_failed",
                    memory_selection_recorded=True,
                    model_intent_recorded=True,
                    model_relation_recorded=False,
                    outer_trace_recorded=True,
                ),
                parse_agent_run_memory_aware_failure_closure_payload,
            ),
        )
        for payload, parser in payloads_and_parsers:
            self.assertEqual(parser(payload), payload)
            for mutation in (
                {"unknown": "field"},
                {"payload_persisted": True},
                {"response_data_persisted": 0},
            ):
                with (
                    self.subTest(parser=parser.__name__, mutation=mutation),
                    self.assertRaises(AgentRunMemoryAwareContractValidationError),
                ):
                    parser(_mutable(payload) | mutation)

        intent = _mutable(payloads_and_parsers[3][0])
        intent["memory_selection_event_id"] = ""
        with self.assertRaises(AgentRunMemoryAwareContractValidationError):
            parse_agent_run_memory_aware_model_inference_intent_payload(intent)

        raw_secret = _mutable(payloads_and_parsers[2][0])
        raw_secret["job_id"] = "sk-secretvalue123"
        with self.assertRaises(AgentRunMemoryAwareContractValidationError):
            parse_agent_run_memory_selection_recorded_payload(raw_secret)

        for payload, parser in (
            (payloads_and_parsers[1][0], parse_agent_run_memory_aware_move_metadata_payload),
            (
                payloads_and_parsers[3][0],
                parse_agent_run_memory_aware_model_inference_intent_payload,
            ),
            (
                payloads_and_parsers[4][0],
                parse_agent_run_memory_aware_failure_closure_payload,
            ),
        ):
            shared_plugin = _mutable(payload)
            shared_plugin["model_provider_plugin_id"] = shared_plugin["agent_provider_plugin_id"]
            with self.assertRaises(AgentRunMemoryAwareContractValidationError):
                parser(shared_plugin)

        failure = _mutable(payloads_and_parsers[4][0])
        for mutation in (
            {"failure_reason_code": "unknown"},
            {"memory_selection_recorded": False, "model_intent_recorded": True},
            {"model_relation_recorded": True, "outer_trace_recorded": False},
            {"failure_reason_code": "memory_recall_failed"},
            {
                "failure_reason_code": "memory_selection_provenance_invalid",
                "model_intent_recorded": True,
            },
        ):
            with self.assertRaises(AgentRunMemoryAwareContractValidationError):
                parse_agent_run_memory_aware_failure_closure_payload(failure | mutation)

    def test_builders_reject_mismatched_scope_and_precedence_is_deterministic(self) -> None:
        binding, _authority = _profile(recall_required=(True,))
        other_binding, other_authority = _profile(observe_count=1)
        self.assertNotEqual(binding.digest, other_binding.digest)
        with self.assertRaises(AgentRunMemoryAwareContractValidationError):
            agent_run_memory_aware_move_metadata_payload(
                agent_run_invocation_id="invocation-1",
                binding=binding,
                authority_scope=other_authority,
            )
        self.assertEqual(
            AGENT_RUN_MEMORY_AWARE_FAILURE_REASON_PRECEDENCE,
            (
                "memory_aware_context_invalid",
                "memory_recall_failed",
                "memory_recall_authority_denied",
                "memory_recall_unavailable",
                "memory_selection_unavailable",
                "memory_selection_provenance_invalid",
                *AGENT_RUN_FAILURE_REASON_PRECEDENCE,
            ),
        )


def _selection_payload(
    binding: AgentRunMemoryAwareBinding,
    authority: AgentRunMemoryAwareAuthorityScope,
    *,
    slots: tuple[Mapping[str, Any], ...] | None = None,
    recall_attempted: bool = True,
) -> Mapping[str, Any]:
    resolved_slots = _selection_slots(binding) if slots is None else slots
    return agent_run_memory_selection_recorded_payload(
        agent_run_invocation_id="invocation-1",
        job_id="job-1",
        run_id="run-1",
        move_id="move-1",
        binding=binding,
        authority_scope=authority,
        recall_attempted=recall_attempted,
        base_block_count=2,
        selected_base_block_count=1,
        memory_recall_slots=resolved_slots,
    )


def _selection_slots(
    binding: AgentRunMemoryAwareBinding,
) -> tuple[Mapping[str, Any], ...]:
    slots: list[Mapping[str, Any]] = []
    for index, entry in enumerate(binding.payload["memory_recall_providers"]):
        nested_binding = entry["binding"]
        provider = nested_binding["provider"]
        participant = nested_binding["participant"]
        contributed = index == 0
        slots.append(
            {
                "provider_id": provider["provider_id"],
                "provider_plugin_id": provider["provider_plugin_id"],
                "participant_ordinal": index,
                "participant_required": participant["required"],
                "slot_state": "contributed" if contributed else "optional_failed",
                "recalled_item_count": 2 if contributed else 0,
                "selected_item_count": 1 if contributed else 0,
            }
        )
    return tuple(slots)


def _profile(
    *,
    recall_required: tuple[bool, ...] = (),
    observe_count: int = 0,
) -> tuple[AgentRunMemoryAwareBinding, AgentRunMemoryAwareAuthorityScope]:
    model_scope = ModelInferenceAuthorityScope.from_parts(
        provider_id=_MODEL_PROVIDER_ID,
        provider_plugin_id=_MODEL_PLUGIN_ID,
        provider_class=PROVIDER_CLASS_DETERMINISTIC_TEST,
        model_id=_MODEL_ID,
        data_egress_class=DATA_EGRESS_CLASS_NONE,
        connection_type_id=None,
    )
    recall_bindings = tuple(
        MemoryRecallBinding.from_parts(**_memory_binding_parts("recall", ordinal, required))
        for ordinal, required in enumerate(recall_required)
    )
    observe_bindings = tuple(
        MemoryObserveBinding.from_parts(**_memory_binding_parts("observe", ordinal, True))
        for ordinal in range(observe_count)
    )
    binding = AgentRunMemoryAwareBinding.from_parts(
        agent_provider_id=_AGENT_PROVIDER_ID,
        agent_provider_plugin_id=_AGENT_PLUGIN_ID,
        agent_activated_manifest_digest=_AGENT_MANIFEST_DIGEST,
        agent_runtime_artifact_revision=_AGENT_ARTIFACT_REVISION,
        model_provider_id=_MODEL_PROVIDER_ID,
        model_provider_plugin_id=_MODEL_PLUGIN_ID,
        model_activated_manifest_digest=_MODEL_MANIFEST_DIGEST,
        model_runtime_artifact_revision=_MODEL_ARTIFACT_REVISION,
        model_provider_class=PROVIDER_CLASS_DETERMINISTIC_TEST,
        model_data_egress_class=DATA_EGRESS_CLASS_NONE,
        model_connection_type_id=None,
        selected_model_id=_MODEL_ID,
        model_authority_scope_digest=model_scope.digest,
        memory_recall_bindings=recall_bindings,
        memory_observe_bindings=observe_bindings,
        runtime_requirement_digest=_RUNTIME_REQUIREMENT_DIGEST,
    )
    authority = AgentRunMemoryAwareAuthorityScope.from_parts(
        agent_provider_id=_AGENT_PROVIDER_ID,
        agent_provider_plugin_id=_AGENT_PLUGIN_ID,
        model_authority_scope=model_scope,
        binding=binding,
    )
    return binding, authority


def _memory_binding_parts(
    operation: str,
    ordinal: int,
    required: bool,
) -> dict[str, Any]:
    plugin_id = f"ai.example.memory.plugin_{ordinal}"
    label = f"{operation}-{ordinal}"
    return {
        "caller_plugin_id": _AGENT_PLUGIN_ID,
        "caller_activated_manifest_digest": _AGENT_MANIFEST_DIGEST,
        "provider_id": f"ai.example.memory.{operation}_{ordinal}",
        "provider_plugin_id": plugin_id,
        "provider_activated_manifest_digest": _digest(f"{plugin_id}-manifest"),
        "provider_runtime_artifact_revision": _digest(f"{plugin_id}-artifact"),
        "participant_ordinal": ordinal,
        "participant_required": required,
        "memory_scope_digest": _digest(f"{label}-scope"),
        "recipient_digest": _digest(f"{label}-recipient"),
        "downstream_flow_digest": _digest(f"{label}-flow"),
        "policy_digest": _digest(f"{label}-policy"),
        "limits_digest": _digest(f"{label}-limits"),
        "dependency_digest": _digest(f"{label}-dependency"),
    }


def _digest(value: str) -> str:
    return "sha256:" + hashlib.sha256(value.encode("utf-8")).hexdigest()


def _mutable(value: Any) -> Any:
    return to_json_compatible(value)


def _all_keys(value: Any) -> set[str]:
    if type(value) is dict:
        return set(value).union(*(_all_keys(item) for item in value.values()), set())
    if type(value) is list:
        return set().union(*(_all_keys(item) for item in value), set())
    return set()


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
