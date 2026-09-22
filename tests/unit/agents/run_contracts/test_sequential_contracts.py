from __future__ import annotations

import unittest
from typing import Any

from branespace.kernel.domain.agents.sequential.contracts.sequential_contracts import (
    AGENT_RUN_SEQUENTIAL_CALLBACK_ERROR_SCHEMA_ID,
    AGENT_RUN_SEQUENTIAL_COMPUTER_PLAN_SCHEMA_ID,
    AGENT_RUN_SEQUENTIAL_COMPUTER_PREDICATE_SCHEMA_ID,
    AGENT_RUN_SEQUENTIAL_IMAGE_GENERATION_MOVE_TYPE,
    AGENT_RUN_SEQUENTIAL_INSPECTION_SCHEMA_ID,
    AGENT_RUN_SEQUENTIAL_MEMORY_RECALL_MOVE_TYPE,
    AGENT_RUN_SEQUENTIAL_MEMORY_RECALL_RESULT_SCHEMA_ID,
    AGENT_RUN_SEQUENTIAL_MODEL_CALLBACK_RESULT_SCHEMA_ID,
    AGENT_RUN_SEQUENTIAL_MODEL_INFERENCE_INTENT_SCHEMA_ID,
    AGENT_RUN_SEQUENTIAL_MODEL_INFERENCE_MOVE_TYPE,
    AGENT_RUN_SEQUENTIAL_MODEL_INPUT_SELECTION_SCHEMA_ID,
    AGENT_RUN_SEQUENTIAL_MOVE_INSPECTION_ITEM_SCHEMA_ID,
    AGENT_RUN_SEQUENTIAL_MOVE_METADATA_SCHEMA_ID,
    AGENT_RUN_SEQUENTIAL_MOVE_PAGE_SCHEMA_ID,
    AGENT_RUN_SEQUENTIAL_OBSERVATION_CLAIM_SCHEMA_ID,
    AGENT_RUN_SEQUENTIAL_OBSERVATION_TERMINAL_SCHEMA_ID,
    AGENT_RUN_SEQUENTIAL_RESPONSE_SCHEMA_ID,
    AGENT_RUN_SEQUENTIAL_TERMINAL_CLOSURE_SCHEMA_ID,
    AGENT_RUN_SEQUENTIAL_WEB_SEARCH_MOVE_TYPE,
    AGENT_RUN_SEQUENTIAL_WORKER_SETTINGS_SCHEMA_ID,
    AgentRunSequentialContractValidationError,
    AgentRunSequentialMemoryRecallResult,
    AgentRunSequentialMoveMetadata,
    AgentRunSequentialWorkerSettings,
    agent_run_sequential_memory_recall_size_shadow,
    validate_agent_run_sequential_callback_error_payload,
    validate_agent_run_sequential_computer_plan_payload,
    validate_agent_run_sequential_inspection_payload,
    validate_agent_run_sequential_memory_recall_size_shadow_payload,
    validate_agent_run_sequential_model_callback_result_payload,
    validate_agent_run_sequential_model_inference_intent_payload,
    validate_agent_run_sequential_model_input_selection_payload,
    validate_agent_run_sequential_move_inspection_item_payload,
    validate_agent_run_sequential_move_metadata_payload,
    validate_agent_run_sequential_move_page_payload,
    validate_agent_run_sequential_observation_claim_payload,
    validate_agent_run_sequential_observation_terminal_payload,
    validate_agent_run_sequential_response_payload,
    validate_agent_run_sequential_terminal_closure_payload,
    validate_agent_run_sequential_worker_settings_payload,
)
from branespace.kernel.domain.agents.sequential.contracts.sequential_requirements import (
    AGENT_RUN_SEQUENTIAL_TRUSTED_HOST_EXECUTION_PROFILE,
)
from tests.support.computer.resources.descriptors import _descriptor

_DIGEST = "sha256:" + ("a" * 64)
_OTHER_DIGEST = "sha256:" + ("b" * 64)
_NOW = "2026-08-01T12:00:00Z"


def _id(ordinal: int) -> str:
    return f"00000000-0000-4000-8000-{ordinal:012d}"


def _initiator() -> dict[str, Any]:
    return {
        "schema_id": "agent.run.initiator.v1",
        "schema_version": 1,
        "kind": "local_operator",
        "actor_id": "local.node.operator",
        "command_origin": "local.cli",
        "authority_mode": "direct_command",
        "caller_plugin_id": None,
    }


def _worker_settings() -> dict[str, Any]:
    return {
        "schema_id": AGENT_RUN_SEQUENTIAL_WORKER_SETTINGS_SCHEMA_ID,
        "schema_version": 1,
        "plugin_id": "ai.example.agent",
        "plugin_version": "1.0.0",
        "manifest_digest": _DIGEST,
        "revision": "settings-revision-1",
        "settings": {"max_moves": 17},
    }


def _computer_plan() -> dict[str, Any]:
    return {
        "schema_id": AGENT_RUN_SEQUENTIAL_COMPUTER_PLAN_SCHEMA_ID,
        "schema_version": 1,
        "role_alias": "computer",
        "safe_resource_descriptor": _descriptor().payload,
        "approved_cwd": "/tmp",
        "approved_predicates": [
            {
                "schema_id": AGENT_RUN_SEQUENTIAL_COMPUTER_PREDICATE_SCHEMA_ID,
                "schema_version": 1,
                "predicate_ordinal": 1,
                "approval_requirement": "run_delegated",
                "predicate_kind": "exact_executable",
                "executable": "/bin/printf",
            }
        ],
        "allowance_total": 2,
        "delegation_expires_at": _NOW,
        "principal_class": "current_user",
        "computer_output_flow_id": ("computer.output_to_agent_bound_model_and_local_operator.v1"),
        "mediated_callbacks_only": True,
        "agent_worker_containment": "none",
    }


def _move_metadata(role: str = "model_inference") -> dict[str, Any]:
    value: dict[str, Any] = {
        "schema_id": AGENT_RUN_SEQUENTIAL_MOVE_METADATA_SCHEMA_ID,
        "schema_version": 1,
        "invocation_id": _id(1),
        "agent_provider_id": "agent.provider",
        "agent_provider_plugin_id": "ai.example.agent",
        "execution_profile": AGENT_RUN_SEQUENTIAL_TRUSTED_HOST_EXECUTION_PROFILE,
        "binding_digest": _DIGEST,
        "authority_scope_schema_id": "agent.run.sequential.authority_scope.v1",
        "authority_scope_digest": _OTHER_DIGEST,
        "delegation_id": _id(2),
        "delegation_scope_digest": _DIGEST,
        "delegation_revision_at_admission": 3,
        "move_role": role,
        "role_binding_digest": _OTHER_DIGEST,
        "payload_persisted": False,
        "response_data_persisted": False,
    }
    if role == "memory_recall":
        value.update(
            memory_provider_id="memory.recall.provider",
            memory_plugin_id="ai.example.memory",
            memory_authority_scope_digest=_DIGEST,
        )
    elif role == "model_inference":
        value.update(
            model_provider_id="model.provider",
            model_provider_plugin_id="ai.example.model",
            model_id="model-1",
            model_authority_scope_digest=_DIGEST,
        )
    else:
        value.update(
            computer_provider_id="computer.provider",
            computer_provider_plugin_id="ai.example.computer",
            resource_reference=_id(3),
            allowance_ordinal=1,
        )
    return value


def _selection() -> dict[str, Any]:
    return {
        "schema_id": AGENT_RUN_SEQUENTIAL_MODEL_INPUT_SELECTION_SCHEMA_ID,
        "schema_version": 1,
        "invocation_id": _id(1),
        "job_id": _id(2),
        "run_id": _id(3),
        "move_id": _id(4),
        "agent_provider_id": "agent.provider",
        "agent_provider_plugin_id": "ai.example.agent",
        "execution_profile": AGENT_RUN_SEQUENTIAL_TRUSTED_HOST_EXECUTION_PROFILE,
        "binding_digest": _DIGEST,
        "authority_scope_digest": _OTHER_DIGEST,
        "memory_mode": "bound",
        "memory_recall_move_id": _id(5),
        "layout_entries": [
            {"position": 1, "kind": "base", "handle_ordinal": 0},
            {"position": 2, "kind": "memory", "handle_ordinal": 0},
            {"position": 3, "kind": "transient", "handle_ordinal": 0},
        ],
        "payload_persisted": False,
        "response_data_persisted": False,
    }


def _model_intent() -> dict[str, Any]:
    return {
        "schema_id": AGENT_RUN_SEQUENTIAL_MODEL_INFERENCE_INTENT_SCHEMA_ID,
        "schema_version": 1,
        "invocation_id": _id(1),
        "child_model_invocation_id": _id(6),
        "job_id": _id(2),
        "run_id": _id(3),
        "move_id": _id(4),
        "model_input_selection_event_id": _id(7),
        "initiator": _initiator(),
        "agent_provider_id": "agent.provider",
        "agent_provider_plugin_id": "ai.example.agent",
        "model_provider_id": "model.provider",
        "model_provider_plugin_id": "ai.example.model",
        "model_id": "model-1",
        "execution_profile": AGENT_RUN_SEQUENTIAL_TRUSTED_HOST_EXECUTION_PROFILE,
        "binding_digest": _DIGEST,
        "authority_scope_schema_id": "agent.run.sequential.authority_scope.v1",
        "authority_scope_digest": _OTHER_DIGEST,
        "model_authority_scope_schema_id": "model.infer.authority_scope.v1",
        "model_authority_scope_digest": _DIGEST,
        "request_schema_id": "model.infer.request.v1",
        "response_schema_id": "model.infer.response.v1",
        "payload_persisted": False,
        "response_data_persisted": False,
    }


def _terminal_closure(*, tail: bool = False) -> dict[str, Any]:
    return {
        "schema_id": AGENT_RUN_SEQUENTIAL_TERMINAL_CLOSURE_SCHEMA_ID,
        "schema_version": 1,
        "terminal_kind": "failed",
        "invocation_id": _id(1),
        "job_id": _id(2),
        "run_id": _id(3),
        "initiator": _initiator(),
        "agent_provider_id": "agent.provider",
        "agent_provider_plugin_id": "ai.example.agent",
        "execution_profile": AGENT_RUN_SEQUENTIAL_TRUSTED_HOST_EXECUTION_PROFILE,
        "binding_digest": _DIGEST,
        "authority_scope_digest": _OTHER_DIGEST,
        "delegation_id": _id(4),
        "delegation_scope_digest": _DIGEST,
        "delegation_revision_before_close": 4,
        "completed_prefix_count": 2,
        "tail_move_id": _id(5) if tail else None,
        "tail_move_sequence": 3 if tail else None,
        "tail_move_type": AGENT_RUN_SEQUENTIAL_MODEL_INFERENCE_MOVE_TYPE if tail else None,
        "tail_intent_event_id": _id(6) if tail else None,
        "tail_terminal_event_id": _id(7) if tail else None,
        "tail_trace_event_id": _id(8) if tail else None,
        "tail_relation_id": None,
        "reason_code": "model_inference_failed",
        "worker_termination_proven": True,
        "outer_trace_recorded": False,
        "payload_persisted": False,
        "response_data_persisted": False,
        "recorded_at": _NOW,
    }


def _move_item(*, sequence: int = 1, state: str = "completed") -> dict[str, Any]:
    completed = state == "completed"
    return {
        "schema_id": AGENT_RUN_SEQUENTIAL_MOVE_INSPECTION_ITEM_SCHEMA_ID,
        "schema_version": 1,
        "move_id": _id(20 + sequence),
        "sequence": sequence,
        "move_type": AGENT_RUN_SEQUENTIAL_MEMORY_RECALL_MOVE_TYPE,
        "state": state,
        "selection_event_id": None,
        "intent_event_id": _id(100 + sequence),
        "started_event_id": None,
        "terminal_event_id": _id(200 + sequence) if completed else None,
        "trace_event_id": None,
        "relation_id": _id(300 + sequence) if completed else None,
        "validation_state": "valid" if completed else "incomplete",
        "reason_code": None if completed else "move_in_progress",
    }


def _move_page(*, total: int = 0, items: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    page_items = [] if items is None else items
    last_sequence = page_items[-1]["sequence"] if page_items else None
    return {
        "schema_id": AGENT_RUN_SEQUENTIAL_MOVE_PAGE_SCHEMA_ID,
        "schema_version": 1,
        "job_id": _id(2),
        "run_id": _id(3),
        "after_sequence": 0,
        "page_limit": 256,
        "observed_total": total,
        "items": page_items,
        "next_after_sequence": (
            last_sequence if last_sequence is not None and last_sequence < total else None
        ),
    }


def _inspection_record(classification: str = "completed") -> dict[str, Any]:
    lifecycle_state = (
        "running" if classification in {"running", "outcome_unknown"} else classification
    )
    delegation_state = "active"
    terminal_reason = None
    custody = "active_current"
    trace = None
    closure = None
    if classification == "completed":
        delegation_state, terminal_reason, custody, trace = (
            "closed",
            "run_completed",
            "terminated_proven",
            _id(8),
        )
    elif classification in {"failed", "cancelled"}:
        delegation_state = "closed"
        terminal_reason = "run_failed" if classification == "failed" else "run_cancelled"
        custody = "terminated_proven"
        closure = _id(9)
    elif classification == "outcome_unknown":
        custody = "unproven"
    return {
        "invocation_id": _id(1),
        "job_id": _id(2),
        "run_id": _id(3),
        "execution_profile": AGENT_RUN_SEQUENTIAL_TRUSTED_HOST_EXECUTION_PROFILE,
        "memory_mode": "disabled",
        "job_state": lifecycle_state,
        "run_state": lifecycle_state,
        "binding_digest": _DIGEST,
        "authority_scope_digest": _OTHER_DIGEST,
        "delegation_id": _id(4),
        "delegation_scope_digest": _DIGEST,
        "delegation_state": delegation_state,
        "delegation_revision": 5,
        "delegation_terminal_reason": terminal_reason,
        "worker_custody_state": custody,
        "agent_worker_trust_class": "trusted_local_plugin",
        "plugin_code_containment": "none",
        "move_count": 0,
        "active_move_id": None,
        "active_move_sequence": None,
        "pending_computer_approval_id": None,
        "pending_computer_approval_state": None,
        "success_trace_event_id": trace,
        "terminal_closure_event_id": closure,
        "observation_lane_state": "disabled",
        "resource_quarantined": False,
        "move_page": _move_page(),
    }


class _MemoryHandle:
    __slots__ = ()


class _StringSubclass(str):
    pass


class SequentialContractTests(unittest.TestCase):
    def test_worker_settings_are_closed_immutable_and_revision_correlated(self) -> None:
        value = AgentRunSequentialWorkerSettings(_worker_settings()).payload
        self.assertEqual(value["settings"]["max_moves"], 17)
        with self.assertRaises(TypeError):
            value["settings"]["max_moves"] = 2  # type: ignore[index]

        invalid = _worker_settings()
        invalid["revision"] = None
        with self.assertRaises(AgentRunSequentialContractValidationError):
            validate_agent_run_sequential_worker_settings_payload(invalid)
        invalid = _worker_settings()
        invalid["extra"] = "forbidden"
        with self.assertRaises(AgentRunSequentialContractValidationError):
            validate_agent_run_sequential_worker_settings_payload(invalid)

    def test_computer_plan_validates_descriptor_paths_predicates_and_expiry(self) -> None:
        result = validate_agent_run_sequential_computer_plan_payload(_computer_plan())
        self.assertEqual(result["approved_predicates"][0]["predicate_ordinal"], 1)
        self.assertEqual(result["safe_resource_descriptor"]["platform_family"], "macos")

        for allowance in (42, 2**53 - 1):
            plan = _computer_plan() | {"allowance_total": allowance}
            self.assertEqual(
                validate_agent_run_sequential_computer_plan_payload(plan)["allowance_total"],
                allowance,
            )
        for allowance in (True, 1.0, 0, 2**53):
            with self.assertRaises(AgentRunSequentialContractValidationError):
                validate_agent_run_sequential_computer_plan_payload(
                    _computer_plan() | {"allowance_total": allowance}
                )

        invalid = _computer_plan()
        invalid["approved_predicates"].append(dict(invalid["approved_predicates"][0]))
        invalid["approved_predicates"][1]["predicate_ordinal"] = 2
        with self.assertRaises(AgentRunSequentialContractValidationError):
            validate_agent_run_sequential_computer_plan_payload(invalid)
        invalid = _computer_plan()
        invalid["delegation_expires_at"] = "2026-08-01T12:00:00.000Z"
        with self.assertRaises(AgentRunSequentialContractValidationError):
            validate_agent_run_sequential_computer_plan_payload(invalid)
        invalid = _computer_plan()
        invalid["approved_predicates"][0]["predicate_kind"] = _StringSubclass("exact_executable")
        with self.assertRaises(AgentRunSequentialContractValidationError):
            validate_agent_run_sequential_computer_plan_payload(invalid)

    def test_memory_result_keeps_private_handles_and_derives_exact_size_shadow(self) -> None:
        handle = _MemoryHandle()
        result = AgentRunSequentialMemoryRecallResult(
            {
                "schema_id": AGENT_RUN_SEQUENTIAL_MEMORY_RECALL_RESULT_SCHEMA_ID,
                "schema_version": 1,
                "state": "contributed",
                "items": ({"item_ordinal": 0, "text": "remembered", "handle": handle},),
            },
            memory_handle_type=_MemoryHandle,
        )
        self.assertIs(result.payload["items"][0]["handle"], handle)
        shadow = agent_run_sequential_memory_recall_size_shadow(result)
        self.assertEqual(shadow["items"][0]["handle_ordinal"], 0)
        self.assertEqual(
            shadow,
            validate_agent_run_sequential_memory_recall_size_shadow_payload(shadow),
        )

        with self.assertRaises(AgentRunSequentialContractValidationError):
            AgentRunSequentialMemoryRecallResult(
                {
                    "schema_id": AGENT_RUN_SEQUENTIAL_MEMORY_RECALL_RESULT_SCHEMA_ID,
                    "schema_version": 1,
                    "state": "empty",
                    "items": ({"item_ordinal": 0, "text": "leak", "handle": handle},),
                },
                memory_handle_type=_MemoryHandle,
            )
        with self.assertRaises(AgentRunSequentialContractValidationError):
            AgentRunSequentialMemoryRecallResult(
                {
                    "schema_id": AGENT_RUN_SEQUENTIAL_MEMORY_RECALL_RESULT_SCHEMA_ID,
                    "schema_version": 1,
                    "state": "contributed",
                    "items": (
                        {"item_ordinal": 0, "text": "first", "handle": handle},
                        {"item_ordinal": 1, "text": "second", "handle": handle},
                    ),
                },
                memory_handle_type=_MemoryHandle,
            )

    def test_model_callback_and_error_are_provider_free_closed_values(self) -> None:
        result = validate_agent_run_sequential_model_callback_result_payload(
            {
                "schema_id": AGENT_RUN_SEQUENTIAL_MODEL_CALLBACK_RESULT_SCHEMA_ID,
                "schema_version": 1,
                "output": [{"type": "text", "text": ""}],
                "stop_reason": None,
            }
        )
        self.assertIsNone(result["stop_reason"])
        error = validate_agent_run_sequential_callback_error_payload(
            {
                "schema_id": AGENT_RUN_SEQUENTIAL_CALLBACK_ERROR_SCHEMA_ID,
                "schema_version": 1,
                "role": "model_inference",
                "reason": "provider_failed",
            }
        )
        self.assertNotIn("provider_id", error)

    def test_move_metadata_is_an_exact_discriminated_union(self) -> None:
        for role in ("memory_recall", "model_inference", "computer_execution"):
            with self.subTest(role=role):
                result = validate_agent_run_sequential_move_metadata_payload(_move_metadata(role))
                self.assertEqual(result["move_role"], role)
        value = _move_metadata("model_inference")
        value["allowance_ordinal"] = 1
        with self.assertRaises(AgentRunSequentialContractValidationError):
            AgentRunSequentialMoveMetadata(value)

    def test_model_selection_requires_unique_handles_and_memory_correlation(self) -> None:
        result = validate_agent_run_sequential_model_input_selection_payload(_selection())
        self.assertEqual(result["layout_entries"][1]["handle_ordinal"], 0)
        invalid = _selection()
        invalid["layout_entries"][2] = {
            "position": 3,
            "kind": "base",
            "handle_ordinal": 0,
        }
        with self.assertRaises(AgentRunSequentialContractValidationError):
            validate_agent_run_sequential_model_input_selection_payload(invalid)
        invalid = _selection()
        invalid["memory_mode"] = "disabled"
        with self.assertRaises(AgentRunSequentialContractValidationError):
            validate_agent_run_sequential_model_input_selection_payload(invalid)

    def test_model_intent_validates_local_initiator_and_exact_contract_ids(self) -> None:
        result = validate_agent_run_sequential_model_inference_intent_payload(_model_intent())
        self.assertEqual(result["request_schema_id"], "model.infer.request.v1")
        invalid = _model_intent()
        invalid["initiator"]["kind"] = "plugin"
        with self.assertRaises(AgentRunSequentialContractValidationError):
            validate_agent_run_sequential_model_inference_intent_payload(invalid)

    def test_function_tool_model_facts_require_exact_profile_contract_and_scope(self) -> None:
        from branespace.kernel.domain.agents.sequential.contracts.sequential_requirements import (
            AGENT_RUN_LIVE_SEQUENTIAL_EXECUTION_PROFILES,
        )
        from branespace.kernel.domain.tools.agent.authority.scopes import (
            CONTEXTUAL_FUNCTION_TOOLS_PROFILE,
            CONTEXTUAL_MODEL_TOOLS_SCOPE_ID,
            FUNCTION_TOOLS_PROFILE,
            MODEL_TOOLS_SCOPE_ID,
        )

        for profile, request, scope in (
            (FUNCTION_TOOLS_PROFILE, "model.infer.request.tools.v1", MODEL_TOOLS_SCOPE_ID),
            (
                CONTEXTUAL_FUNCTION_TOOLS_PROFILE,
                "model.infer.request.contextual_tools.v1",
                CONTEXTUAL_MODEL_TOOLS_SCOPE_ID,
            ),
        ):
            with self.subTest(profile=profile):
                intent = _model_intent() | {
                    "execution_profile": profile,
                    "request_schema_id": request,
                    "response_schema_id": "model.infer.response.tools.v1",
                    "model_authority_scope_schema_id": scope,
                }
                self.assertEqual(
                    validate_agent_run_sequential_model_inference_intent_payload(intent), intent
                )
                self.assertNotIn(profile, AGENT_RUN_LIVE_SEQUENTIAL_EXECUTION_PROFILES)
                for field, invalid in (
                    ("request_schema_id", "model.infer.request.v1"),
                    (
                        "request_schema_id",
                        "model.infer.request.contextual_tools.v1"
                        if profile == FUNCTION_TOOLS_PROFILE
                        else "model.infer.request.tools.v1",
                    ),
                    ("response_schema_id", "model.infer.response.v1"),
                    ("model_authority_scope_schema_id", "model.infer.authority_scope.v1"),
                    (
                        "model_authority_scope_schema_id",
                        CONTEXTUAL_MODEL_TOOLS_SCOPE_ID
                        if profile == FUNCTION_TOOLS_PROFILE
                        else MODEL_TOOLS_SCOPE_ID,
                    ),
                    ("execution_profile", AGENT_RUN_SEQUENTIAL_TRUSTED_HOST_EXECUTION_PROFILE),
                ):
                    with (
                        self.subTest(field=field, invalid=invalid),
                        self.assertRaises(AgentRunSequentialContractValidationError),
                    ):
                        validate_agent_run_sequential_model_inference_intent_payload(
                            intent | {field: invalid}
                        )
                self.assertEqual(
                    validate_agent_run_sequential_model_input_selection_payload(
                        _selection() | {"execution_profile": profile}
                    )["execution_profile"],
                    profile,
                )

    def test_terminal_closure_enforces_tail_and_reason_grammar(self) -> None:
        self.assertEqual(
            validate_agent_run_sequential_terminal_closure_payload(_terminal_closure(tail=True))[
                "tail_move_sequence"
            ],
            3,
        )
        invalid = _terminal_closure(tail=True)
        invalid["tail_move_sequence"] = 4
        with self.assertRaises(AgentRunSequentialContractValidationError):
            validate_agent_run_sequential_terminal_closure_payload(invalid)
        invalid = _terminal_closure()
        invalid["terminal_kind"] = "cancelled"
        with self.assertRaises(AgentRunSequentialContractValidationError):
            validate_agent_run_sequential_terminal_closure_payload(invalid)

    def test_observation_claim_and_terminal_enforce_correlation_and_fact_order(self) -> None:
        claim = {
            "schema_id": AGENT_RUN_SEQUENTIAL_OBSERVATION_CLAIM_SCHEMA_ID,
            "schema_version": 1,
            "invocation_id": _id(1),
            "job_id": _id(2),
            "run_id": _id(3),
            "agent_provider_id": "agent.provider",
            "agent_provider_plugin_id": "ai.example.agent",
            "execution_profile": AGENT_RUN_SEQUENTIAL_TRUSTED_HOST_EXECUTION_PROFILE,
            "binding_digest": _DIGEST,
            "authority_scope_digest": _OTHER_DIGEST,
            "memory_observe_provider_id": "memory.observe.provider",
            "memory_observe_binding_digest": _DIGEST,
            "memory_scope_digest": _OTHER_DIGEST,
            "parent_operation_id": _id(1),
            "payload_persisted": False,
            "response_data_persisted": False,
            "recorded_at": _NOW,
        }
        self.assertEqual(
            validate_agent_run_sequential_observation_claim_payload(claim)["parent_operation_id"],
            _id(1),
        )
        terminal = {
            "schema_id": AGENT_RUN_SEQUENTIAL_OBSERVATION_TERMINAL_SCHEMA_ID,
            "schema_version": 1,
            "invocation_id": _id(1),
            "job_id": _id(2),
            "run_id": _id(3),
            "claim_event_id": _id(4),
            "agent_provider_id": "agent.provider",
            "agent_provider_plugin_id": "ai.example.agent",
            "execution_profile": AGENT_RUN_SEQUENTIAL_TRUSTED_HOST_EXECUTION_PROFILE,
            "binding_digest": _DIGEST,
            "authority_scope_digest": _OTHER_DIGEST,
            "memory_observe_provider_id": "memory.observe.provider",
            "memory_observe_binding_digest": _DIGEST,
            "memory_scope_digest": _OTHER_DIGEST,
            "observation_lane_state": "succeeded",
            "memory_intent_event_id": _id(5),
            "memory_outcome_event_id": _id(6),
            "payload_persisted": False,
            "response_data_persisted": False,
            "recorded_at": _NOW,
        }
        self.assertEqual(
            validate_agent_run_sequential_observation_terminal_payload(terminal)[
                "observation_lane_state"
            ],
            "succeeded",
        )
        terminal["memory_intent_event_id"] = None
        with self.assertRaises(AgentRunSequentialContractValidationError):
            validate_agent_run_sequential_observation_terminal_payload(terminal)

    def test_response_correlates_move_count_and_final_move(self) -> None:
        payload = {
            "schema_id": AGENT_RUN_SEQUENTIAL_RESPONSE_SCHEMA_ID,
            "schema_version": 1,
            "job_id": _id(2),
            "run_id": _id(3),
            "move_count": 0,
            "final_move_id": None,
            "output": [{"type": "text", "text": "done"}],
        }
        self.assertEqual(validate_agent_run_sequential_response_payload(payload)["move_count"], 0)
        payload["final_move_id"] = _id(4)
        with self.assertRaises(AgentRunSequentialContractValidationError):
            validate_agent_run_sequential_response_payload(payload)

    def test_move_items_enforce_role_specific_staged_prefixes(self) -> None:
        self.assertEqual(
            validate_agent_run_sequential_move_inspection_item_payload(_move_item())[
                "validation_state"
            ],
            "valid",
        )
        model = _move_item(state="running")
        model.update(
            move_type=AGENT_RUN_SEQUENTIAL_MODEL_INFERENCE_MOVE_TYPE,
            selection_event_id=_id(50),
            started_event_id=_id(51),
            terminal_event_id=_id(52),
            trace_event_id=None,
            reason_code="model_trace_pending",
        )
        self.assertEqual(
            validate_agent_run_sequential_move_inspection_item_payload(model)["reason_code"],
            "model_trace_pending",
        )
        model["started_event_id"] = None
        with self.assertRaises(AgentRunSequentialContractValidationError):
            validate_agent_run_sequential_move_inspection_item_payload(model)

    def test_native_tool_move_items_use_the_trace_as_terminal_proof(self) -> None:
        for move_type in (
            AGENT_RUN_SEQUENTIAL_IMAGE_GENERATION_MOVE_TYPE,
            AGENT_RUN_SEQUENTIAL_WEB_SEARCH_MOVE_TYPE,
        ):
            with self.subTest(move_type=move_type, state="completed"):
                completed = _move_item()
                completed.update(
                    move_type=move_type,
                    terminal_event_id=None,
                    trace_event_id=_id(201),
                )
                self.assertEqual(
                    validate_agent_run_sequential_move_inspection_item_payload(completed)[
                        "validation_state"
                    ],
                    "valid",
                )

            with self.subTest(move_type=move_type, state="failed"):
                failed = _move_item(state="running")
                failed.update(
                    move_type=move_type,
                    state="failed",
                    trace_event_id=_id(201),
                    validation_state="valid",
                    reason_code="failed_tail",
                )
                self.assertEqual(
                    validate_agent_run_sequential_move_inspection_item_payload(failed)[
                        "trace_event_id"
                    ],
                    _id(201),
                )

            with self.subTest(move_type=move_type, state="running"):
                running = _move_item(state="running")
                running["move_type"] = move_type
                self.assertEqual(
                    validate_agent_run_sequential_move_inspection_item_payload(running)[
                        "reason_code"
                    ],
                    "move_in_progress",
                )
                running["trace_event_id"] = _id(201)
                with self.assertRaises(AgentRunSequentialContractValidationError):
                    validate_agent_run_sequential_move_inspection_item_payload(running)

    def test_move_page_proves_contiguous_bounded_snapshot(self) -> None:
        page = _move_page(total=2, items=[_move_item(sequence=1), _move_item(sequence=2)])
        self.assertEqual(validate_agent_run_sequential_move_page_payload(page)["observed_total"], 2)
        page["items"][1]["sequence"] = 3
        with self.assertRaises(AgentRunSequentialContractValidationError):
            validate_agent_run_sequential_move_page_payload(page)

    def test_inspection_enforces_classification_record_and_lifecycle_matrix(self) -> None:
        payload = {
            "schema_id": AGENT_RUN_SEQUENTIAL_INSPECTION_SCHEMA_ID,
            "schema_version": 1,
            "classification": "completed",
            "reason_code": None,
            "record": _inspection_record(),
        }
        self.assertEqual(
            validate_agent_run_sequential_inspection_payload(payload)["classification"], "completed"
        )
        running = {
            "schema_id": AGENT_RUN_SEQUENTIAL_INSPECTION_SCHEMA_ID,
            "schema_version": 1,
            "classification": "running",
            "reason_code": "run_in_progress",
            "record": _inspection_record("running"),
        }
        self.assertEqual(
            validate_agent_run_sequential_inspection_payload(running)["reason_code"],
            "run_in_progress",
        )
        invalid = dict(payload)
        invalid["record"] = dict(payload["record"])
        invalid["record"]["worker_custody_state"] = "active_current"
        with self.assertRaises(AgentRunSequentialContractValidationError):
            validate_agent_run_sequential_inspection_payload(invalid)
        structural = {
            "schema_id": AGENT_RUN_SEQUENTIAL_INSPECTION_SCHEMA_ID,
            "schema_version": 1,
            "classification": "invalid",
            "reason_code": "structural_invalid",
            "record": None,
        }
        self.assertIsNone(validate_agent_run_sequential_inspection_payload(structural)["record"])

    def test_no_coercion_for_uuid_integer_boolean_or_unknown_fields(self) -> None:
        invalid = _move_metadata()
        invalid["delegation_revision_at_admission"] = True
        with self.assertRaises(AgentRunSequentialContractValidationError):
            validate_agent_run_sequential_move_metadata_payload(invalid)
        invalid = _move_metadata()
        invalid["invocation_id"] = "AAAAAAAA-AAAA-4AAA-8AAA-AAAAAAAAAAAA"
        with self.assertRaises(AgentRunSequentialContractValidationError):
            validate_agent_run_sequential_move_metadata_payload(invalid)
        invalid = _move_metadata()
        invalid["payload_persisted"] = 0
        with self.assertRaises(AgentRunSequentialContractValidationError):
            validate_agent_run_sequential_move_metadata_payload(invalid)


if __name__ == "__main__":
    unittest.main()
