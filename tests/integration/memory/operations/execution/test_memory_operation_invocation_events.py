from __future__ import annotations

import json
import unittest

from branespace.kernel.domain.memory.memory_operation_authority import (
    MemoryObserveAuthorityScope,
    MemoryObserveBinding,
    MemoryRecallAuthorityScope,
    MemoryRecallBinding,
)
from branespace.kernel.domain.memory.memory_operation_invocations import (
    MEMORY_OBSERVE_PERSISTENCE_DENIED_REASON,
    MEMORY_OBSERVE_SUCCEEDED_REASON,
    MEMORY_OPERATION_AUTHORITY_DENIED_REASON,
    MEMORY_OPERATION_EVENT_SOURCE,
    MEMORY_OPERATION_INTENT_RECORDED_EVENT_TYPE,
    MEMORY_OPERATION_OUTCOME_RECORDED_EVENT_TYPE,
    MEMORY_OPERATION_PROVIDER_FAILED_REASON,
    MEMORY_OPERATION_PROVIDER_OUTCOME_UNKNOWN_REASON,
    MEMORY_OPERATION_RESPONSE_INVALID_REASON,
    MEMORY_OPERATION_REVALIDATION_UNAVAILABLE_REASON,
    MEMORY_RECALL_REVEAL_DENIED_REASON,
    MEMORY_RECALL_SUCCEEDED_REASON,
    MemoryOperationInvocationValidationError,
    memory_operation_intent_payload,
    memory_operation_outcome_payload,
    parse_memory_operation_intent_payload,
)

_OPERATION_ID = "9f4602f6-eab2-4886-b416-84cd6aa4aed2"
_SECOND_OPERATION_ID = "527ba924-0323-4ff7-84c1-dfca487b6b54"
_PARENT_OPERATION_ID = "218447b1-d832-4ad3-b46e-23b912f44275"
_DIGESTS = {
    "activated_manifest_digest": f"sha256:{'1' * 64}",
    "runtime_artifact_revision": f"sha256:{'2' * 64}",
    "binding_digest": f"sha256:{'3' * 64}",
    "authority_scope_digest": f"sha256:{'4' * 64}",
}
_CONTENT_SENTINEL = "prompt text sentinel 7ff6f"
_VECTOR_SENTINEL = "AACAPwAAgD8AAIA/"
_SCORE_SENTINEL = "0.987654321"
_PRIVATE_ROW_SENTINEL = "private-row-1042"
_SQL_SENTINEL = "SELECT secret_memory FROM private_memories"
_PROVIDER_BODY_SENTINEL = "provider-body-sentinel-7ff6f"
_EXCEPTION_SENTINEL = "Traceback: provider exploded"
_CONTENT_HASH_SENTINEL = f"sha256:{'f' * 64}"


class MemoryOperationInvocationEventTests(unittest.TestCase):
    def test_event_source_and_types_are_the_accepted_memory_family(self) -> None:
        self.assertEqual(MEMORY_OPERATION_EVENT_SOURCE, "kernel.memory.operation")
        self.assertEqual(
            (
                MEMORY_OPERATION_INTENT_RECORDED_EVENT_TYPE,
                MEMORY_OPERATION_OUTCOME_RECORDED_EVENT_TYPE,
            ),
            (
                "kernel.memory.operation.intent_recorded",
                "kernel.memory.operation.outcome_recorded",
            ),
        )

    def test_intent_rejects_malformed_or_noncanonical_operation_ids(self) -> None:
        invalid_values = (
            "not-a-uuid",
            _OPERATION_ID.upper(),
            " 9f4602f6-eab2-4886-b416-84cd6aa4aed2",
            1,
            None,
        )
        for field_name in ("operation_id", "parent_operation_id"):
            for invalid_value in invalid_values:
                with self.subTest(field_name=field_name, invalid_value=invalid_value):
                    arguments = observe_fact_arguments()
                    arguments[field_name] = invalid_value
                    with self.assertRaises(MemoryOperationInvocationValidationError):
                        memory_operation_intent_payload(**arguments)

        arguments = observe_fact_arguments()
        arguments["parent_operation_id"] = _OPERATION_ID
        with self.assertRaises(MemoryOperationInvocationValidationError):
            memory_operation_intent_payload(**arguments)

    def test_identifiers_are_canonical_bounded_and_provider_identities_are_distinct(self) -> None:
        for field_name in ("selected_provider_id", "selected_provider_plugin_id"):
            for invalid in ("", "padded.provider ", "Upper.provider", "provider-with-dash", 1):
                with self.subTest(field_name=field_name, invalid=invalid):
                    invalid_payload = dict(
                        memory_operation_intent_payload(**observe_fact_arguments())
                    ) | {field_name: invalid}
                    with self.assertRaises(MemoryOperationInvocationValidationError):
                        parse_memory_operation_intent_payload(invalid_payload)

        payload = dict(memory_operation_intent_payload(**observe_fact_arguments()))
        invalid_payload = payload | {"selected_provider_id": payload["selected_provider_plugin_id"]}
        with self.assertRaises(MemoryOperationInvocationValidationError):
            parse_memory_operation_intent_payload(invalid_payload)

        invalid_payload = payload | {"selected_provider_id": "a" * 256}
        with self.assertRaises(MemoryOperationInvocationValidationError):
            parse_memory_operation_intent_payload(invalid_payload)

    def test_schema_version_and_persistence_flags_are_fixed(self) -> None:
        payload = dict(memory_operation_intent_payload(**observe_fact_arguments()))
        for field_name, invalid_values in {
            "schema_version": (True, 2, "1"),
            "payload_persisted": (True, 0, None),
            "response_data_persisted": (True, 0, None),
        }.items():
            for invalid_value in invalid_values:
                with self.subTest(field_name=field_name, invalid_value=invalid_value):
                    invalid = payload | {field_name: invalid_value}
                    with self.assertRaises(MemoryOperationInvocationValidationError):
                        parse_memory_operation_intent_payload(invalid)

    def test_failure_unknown_and_omission_outcomes_use_a_closed_honest_matrix(self) -> None:
        shared_failures = (
            MEMORY_OPERATION_AUTHORITY_DENIED_REASON,
            MEMORY_OPERATION_REVALIDATION_UNAVAILABLE_REASON,
            MEMORY_OPERATION_PROVIDER_FAILED_REASON,
            MEMORY_OPERATION_RESPONSE_INVALID_REASON,
        )
        for identity in (observe_fact_arguments(), recall_fact_arguments()):
            for reason in shared_failures:
                with self.subTest(binding=identity["binding"], reason=reason):
                    payload = _outcome_without_result(identity, "failed", reason)
                    self.assertEqual(payload["outcome_state"], "failed")
                    self.assertEqual(payload["outcome_reason"], reason)

            payload = _outcome_without_result(
                identity, "outcome_unknown", MEMORY_OPERATION_PROVIDER_OUTCOME_UNKNOWN_REASON
            )
            self.assertEqual(payload["outcome_state"], "outcome_unknown")

        reveal_denied = _outcome_without_result(
            recall_fact_arguments(), "failed", MEMORY_RECALL_REVEAL_DENIED_REASON
        )
        self.assertEqual(reveal_denied["outcome_reason"], MEMORY_RECALL_REVEAL_DENIED_REASON)

        omitted = _outcome_without_result(
            observe_fact_arguments(), "omitted", MEMORY_OBSERVE_PERSISTENCE_DENIED_REASON
        )
        self.assertEqual(omitted["outcome_state"], "omitted")
        self.assert_metadata_only(omitted)

    def assert_metadata_only(self, payload) -> None:
        serialized = json.dumps(dict(payload), sort_keys=True)
        for sentinel in (
            _CONTENT_SENTINEL,
            _VECTOR_SENTINEL,
            _SCORE_SENTINEL,
            _PRIVATE_ROW_SENTINEL,
            _SQL_SENTINEL,
            _PROVIDER_BODY_SENTINEL,
            _EXCEPTION_SENTINEL,
            _CONTENT_HASH_SENTINEL,
        ):
            self.assertNotIn(sentinel, serialized)
        self.assertTrue(payload.keys().isdisjoint(_FORBIDDEN_FACT_FIELDS))


_FORBIDDEN_FACT_FIELDS = frozenset(
    {
        "prompt",
        "input",
        "text",
        "vector",
        "embedding",
        "score",
        "rank",
        "contribution_handle",
        "private_row_id",
        "sql",
        "path",
        "provider_body",
        "exception",
        "content_hash",
        "request_digest",
        "response_digest",
        "input_digest",
    }
)


def binding_parts(**overrides: object) -> dict[str, object]:
    values: dict[str, object] = {
        "caller_plugin_id": "ai.branespace.agent.fixture",
        "caller_activated_manifest_digest": f"sha256:{'a' * 64}",
        "provider_id": "deterministic.memory.observe",
        "provider_plugin_id": "ai.branespace.test.memory",
        "provider_activated_manifest_digest": _DIGESTS["activated_manifest_digest"],
        "provider_runtime_artifact_revision": _DIGESTS["runtime_artifact_revision"],
        "participant_ordinal": 0,
        "participant_required": True,
        "memory_scope_digest": f"sha256:{'5' * 64}",
        "recipient_digest": f"sha256:{'6' * 64}",
        "downstream_flow_digest": f"sha256:{'7' * 64}",
        "policy_digest": f"sha256:{'8' * 64}",
        "limits_digest": f"sha256:{'9' * 64}",
        "dependency_digest": f"sha256:{'b' * 64}",
    }
    values.update(overrides)
    return values


def observe_binding(**overrides: object) -> MemoryObserveBinding:
    return MemoryObserveBinding.from_parts(**binding_parts(**overrides))


def recall_binding(**overrides: object) -> MemoryRecallBinding:
    values = binding_parts(provider_id="deterministic.memory.recall")
    values.update(overrides)
    return MemoryRecallBinding.from_parts(**values)


def _fact_arguments(binding, authority_scope) -> dict[str, object]:
    return {
        "operation_id": _OPERATION_ID,
        "parent_operation_id": _PARENT_OPERATION_ID,
        "binding": binding,
        "authority_scope": authority_scope,
        "payload_persisted": False,
        "response_data_persisted": False,
    }


def observe_fact_arguments(**binding_overrides: object) -> dict[str, object]:
    binding = observe_binding(**binding_overrides)
    return _fact_arguments(binding, MemoryObserveAuthorityScope.from_binding(binding))


def recall_fact_arguments(**binding_overrides: object) -> dict[str, object]:
    binding = recall_binding(**binding_overrides)
    return _fact_arguments(binding, MemoryRecallAuthorityScope.from_binding(binding))


def _observe_success(disposition):
    return memory_operation_outcome_payload(
        **observe_fact_arguments(),
        outcome_state="success",
        outcome_reason=MEMORY_OBSERVE_SUCCEEDED_REASON,
        recall_item_count=None,
        observe_disposition=disposition,
    )


def _recall_success(count):
    return memory_operation_outcome_payload(
        **recall_fact_arguments(),
        outcome_state="success",
        outcome_reason=MEMORY_RECALL_SUCCEEDED_REASON,
        recall_item_count=count,
        observe_disposition=None,
    )


def _outcome_without_result(identity, state, reason):
    return memory_operation_outcome_payload(
        **identity,
        outcome_state=state,
        outcome_reason=reason,
        recall_item_count=None,
        observe_disposition=None,
    )


if __name__ == "__main__":
    unittest.main()
