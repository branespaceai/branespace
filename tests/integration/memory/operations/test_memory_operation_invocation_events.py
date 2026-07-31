from __future__ import annotations

import json
import unittest
from types import MappingProxyType

from branespace.kernel.domain.memory.memory_operation_authority import (
    MEMORY_OBSERVE_AUTHORITY_SCOPE_SCHEMA_ID,
    MEMORY_OBSERVE_BINDING_SCHEMA_ID,
    MEMORY_OPERATION_MAX_PARTICIPANTS,
    MEMORY_RECALL_AUTHORITY_SCOPE_SCHEMA_ID,
    MEMORY_RECALL_BINDING_SCHEMA_ID,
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
    MEMORY_OPERATION_INTENT_PAYLOAD_FIELDS,
    MEMORY_OPERATION_INTENT_RECORDED_EVENT_TYPE,
    MEMORY_OPERATION_MAX_PROVIDER_COUNT,
    MEMORY_OPERATION_OUTCOME_PAYLOAD_FIELDS,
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
    parse_memory_operation_outcome_payload,
)
from branespace.kernel.domain.memory.memory_operations import (
    MEMORY_OBSERVE_CAPABILITY_NAME,
    MEMORY_OBSERVE_CONTRACT_DIGEST,
    MEMORY_OBSERVE_CONTRACT_ID,
    MEMORY_RECALL_CAPABILITY_NAME,
    MEMORY_RECALL_MAX_ITEM_COUNT,
)
from branespace.kernel.domain.substrate.json_values import to_json_compatible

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

    def test_observe_intent_is_closed_immutable_and_metadata_only(self) -> None:
        payload = memory_operation_intent_payload(**observe_fact_arguments())

        self.assertEqual(frozenset(payload), MEMORY_OPERATION_INTENT_PAYLOAD_FIELDS)
        self.assertIsInstance(payload, MappingProxyType)
        self.assertEqual(payload["schema_version"], 1)
        self.assertEqual(payload["capability_name"], MEMORY_OBSERVE_CAPABILITY_NAME)
        self.assertFalse(payload["payload_persisted"])
        self.assertFalse(payload["response_data_persisted"])
        self.assertEqual(parse_memory_operation_intent_payload(payload), payload)
        self.assert_metadata_only(payload)
        with self.assertRaises(TypeError):
            payload["provider_ordinal"] = 7  # type: ignore[index]

    def test_recall_intent_requires_the_exact_recall_contract_and_schema_ids(self) -> None:
        payload = memory_operation_intent_payload(**recall_fact_arguments())

        self.assertEqual(payload["capability_name"], MEMORY_RECALL_CAPABILITY_NAME)
        self.assertEqual(payload["binding_schema_id"], MEMORY_RECALL_BINDING_SCHEMA_ID)
        self.assertEqual(
            payload["authority_scope_schema_id"],
            MEMORY_RECALL_AUTHORITY_SCOPE_SCHEMA_ID,
        )

        invalid_values = {
            "contract_steward_plugin_id": "ai.branespace.core.models",
            "contract_id": MEMORY_OBSERVE_CONTRACT_ID,
            "contract_digest": MEMORY_OBSERVE_CONTRACT_DIGEST,
            "binding_schema_id": MEMORY_OBSERVE_BINDING_SCHEMA_ID,
            "authority_scope_schema_id": MEMORY_OBSERVE_AUTHORITY_SCOPE_SCHEMA_ID,
        }
        for field_name, invalid_value in invalid_values.items():
            with self.subTest(field_name=field_name):
                invalid_payload = dict(payload) | {field_name: invalid_value}
                with self.assertRaises(MemoryOperationInvocationValidationError):
                    parse_memory_operation_intent_payload(invalid_payload)

    def test_provider_attempt_ids_are_unique_while_the_owning_plan_id_is_shared(self) -> None:
        first = memory_operation_intent_payload(**observe_fact_arguments(participant_ordinal=0))
        second_arguments = observe_fact_arguments(participant_ordinal=1)
        second_arguments["operation_id"] = _SECOND_OPERATION_ID
        second = memory_operation_intent_payload(**second_arguments)

        self.assertNotEqual(first["operation_id"], second["operation_id"])
        self.assertEqual(first["parent_operation_id"], second["parent_operation_id"])
        self.assertEqual(first["parent_operation_id"], _PARENT_OPERATION_ID)
        self.assertEqual((first["provider_ordinal"], second["provider_ordinal"]), (0, 1))

    def test_builder_requires_a_matching_exact_binding_and_authority_scope(self) -> None:
        selected_observe_binding = observe_binding()
        selected_recall_binding = recall_binding()
        observe_scope = MemoryObserveAuthorityScope.from_binding(selected_observe_binding)
        recall_scope = MemoryRecallAuthorityScope.from_binding(selected_recall_binding)
        forged_scope_payload = to_json_compatible(observe_scope.payload)
        forged_scope_payload["provider"]["provider_id"] = "deterministic.memory.forged"
        forged_scope = MemoryObserveAuthorityScope.from_payload(forged_scope_payload)

        invalid_pairs = (
            (selected_observe_binding, recall_scope),
            (selected_recall_binding, observe_scope),
            (
                selected_observe_binding,
                MemoryObserveAuthorityScope.from_binding(
                    observe_binding(provider_id="deterministic.memory.other")
                ),
            ),
            (selected_observe_binding, forged_scope),
        )
        for binding, scope in invalid_pairs:
            with (
                self.subTest(binding=binding, scope=scope),
                self.assertRaises(MemoryOperationInvocationValidationError),
            ):
                memory_operation_intent_payload(
                    operation_id=_OPERATION_ID,
                    parent_operation_id=_PARENT_OPERATION_ID,
                    binding=binding,
                    authority_scope=scope,
                    payload_persisted=False,
                    response_data_persisted=False,
                )

    def test_intent_parser_rejects_unknown_missing_and_non_object_payloads(self) -> None:
        payload = dict(memory_operation_intent_payload(**observe_fact_arguments()))

        invalid_payloads = (
            payload | {"prompt": _CONTENT_SENTINEL},
            {key: value for key, value in payload.items() if key != "binding_digest"},
            [],
            "metadata",
        )
        for invalid_payload in invalid_payloads:
            with (
                self.subTest(invalid_payload=invalid_payload),
                self.assertRaises(MemoryOperationInvocationValidationError),
            ):
                parse_memory_operation_intent_payload(invalid_payload)  # type: ignore[arg-type]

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

    def test_every_fact_digest_must_be_canonical_sha256(self) -> None:
        digest_fields = (
            "contract_digest",
            "activated_manifest_digest",
            "runtime_artifact_revision",
            "binding_digest",
            "authority_scope_digest",
        )
        invalid_values = (
            "",
            "sha256:abc",
            f"sha256:{'A' * 64}",
            "sha512:" + ("a" * 128),
            1,
            None,
        )
        for field_name in digest_fields:
            for invalid_value in invalid_values:
                with self.subTest(field_name=field_name, invalid_value=invalid_value):
                    invalid_payload = dict(
                        memory_operation_intent_payload(**recall_fact_arguments())
                    ) | {field_name: invalid_value}
                    with self.assertRaises(MemoryOperationInvocationValidationError):
                        parse_memory_operation_intent_payload(invalid_payload)

    def test_provider_ordinal_is_a_zero_based_physical_fanout_bound(self) -> None:
        self.assertEqual(MEMORY_OPERATION_MAX_PROVIDER_COUNT, 64)
        self.assertEqual(MEMORY_OPERATION_MAX_PROVIDER_COUNT, MEMORY_OPERATION_MAX_PARTICIPANTS)
        for ordinal in (0, MEMORY_OPERATION_MAX_PROVIDER_COUNT - 1):
            with self.subTest(ordinal=ordinal):
                arguments = observe_fact_arguments(participant_ordinal=ordinal)
                payload = memory_operation_intent_payload(**arguments)
                self.assertEqual(payload["provider_ordinal"], ordinal)

        for ordinal in (-1, MEMORY_OPERATION_MAX_PROVIDER_COUNT, True, 1.0, "1"):
            with (
                self.subTest(ordinal=ordinal),
                self.assertRaises(MemoryOperationInvocationValidationError),
            ):
                invalid_payload = dict(
                    memory_operation_intent_payload(**observe_fact_arguments())
                ) | {"provider_ordinal": ordinal}
                parse_memory_operation_intent_payload(invalid_payload)

    def test_provider_required_is_a_strict_boolean(self) -> None:
        for required in (True, False):
            arguments = observe_fact_arguments(participant_required=required)
            self.assertIs(
                memory_operation_intent_payload(**arguments)["provider_required"],
                required,
            )

        for invalid in (0, 1, "true", None):
            invalid_payload = dict(memory_operation_intent_payload(**observe_fact_arguments())) | {
                "provider_required": invalid
            }
            with self.assertRaises(MemoryOperationInvocationValidationError):
                parse_memory_operation_intent_payload(invalid_payload)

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

    def test_observe_success_records_only_the_closed_disposition(self) -> None:
        for disposition in ("retained", "declined"):
            with self.subTest(disposition=disposition):
                payload = memory_operation_outcome_payload(
                    **observe_fact_arguments(),
                    outcome_state="success",
                    outcome_reason=MEMORY_OBSERVE_SUCCEEDED_REASON,
                    recall_item_count=None,
                    observe_disposition=disposition,
                )
                self.assertEqual(payload["observe_disposition"], disposition)
                self.assertIsNone(payload["recall_item_count"])
                self.assertEqual(parse_memory_operation_outcome_payload(payload), payload)
                self.assert_metadata_only(payload)

        for invalid in (None, "", "ignored", 1):
            with (
                self.subTest(invalid=invalid),
                self.assertRaises(MemoryOperationInvocationValidationError),
            ):
                memory_operation_outcome_payload(
                    **observe_fact_arguments(),
                    outcome_state="success",
                    outcome_reason=MEMORY_OBSERVE_SUCCEEDED_REASON,
                    recall_item_count=None,
                    observe_disposition=invalid,
                )

    def test_recall_success_records_only_a_bounded_item_count(self) -> None:
        for count in (0, MEMORY_RECALL_MAX_ITEM_COUNT):
            with self.subTest(count=count):
                payload = memory_operation_outcome_payload(
                    **recall_fact_arguments(),
                    outcome_state="success",
                    outcome_reason=MEMORY_RECALL_SUCCEEDED_REASON,
                    recall_item_count=count,
                    observe_disposition=None,
                )
                self.assertEqual(payload["recall_item_count"], count)
                self.assertIsNone(payload["observe_disposition"])

        for invalid in (-1, MEMORY_RECALL_MAX_ITEM_COUNT + 1, True, 1.0, "1", None):
            with (
                self.subTest(invalid=invalid),
                self.assertRaises(MemoryOperationInvocationValidationError),
            ):
                memory_operation_outcome_payload(
                    **recall_fact_arguments(),
                    outcome_state="success",
                    outcome_reason=MEMORY_RECALL_SUCCEEDED_REASON,
                    recall_item_count=invalid,
                    observe_disposition=None,
                )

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
                    payload = memory_operation_outcome_payload(
                        **identity,
                        outcome_state="failed",
                        outcome_reason=reason,
                        recall_item_count=None,
                        observe_disposition=None,
                    )
                    self.assertEqual(payload["outcome_state"], "failed")
                    self.assertEqual(payload["outcome_reason"], reason)

            payload = memory_operation_outcome_payload(
                **identity,
                outcome_state="outcome_unknown",
                outcome_reason=MEMORY_OPERATION_PROVIDER_OUTCOME_UNKNOWN_REASON,
                recall_item_count=None,
                observe_disposition=None,
            )
            self.assertEqual(payload["outcome_state"], "outcome_unknown")

        reveal_denied = memory_operation_outcome_payload(
            **recall_fact_arguments(),
            outcome_state="failed",
            outcome_reason=MEMORY_RECALL_REVEAL_DENIED_REASON,
            recall_item_count=None,
            observe_disposition=None,
        )
        self.assertEqual(reveal_denied["outcome_reason"], MEMORY_RECALL_REVEAL_DENIED_REASON)

        omitted = memory_operation_outcome_payload(
            **observe_fact_arguments(),
            outcome_state="omitted",
            outcome_reason=MEMORY_OBSERVE_PERSISTENCE_DENIED_REASON,
            recall_item_count=None,
            observe_disposition=None,
        )
        self.assertEqual(omitted["outcome_state"], "omitted")
        self.assert_metadata_only(omitted)

    def test_persistence_denied_omission_is_a_standalone_effect_free_lane_fact(self) -> None:
        omitted = memory_operation_outcome_payload(
            **observe_fact_arguments(),
            outcome_state="omitted",
            outcome_reason=MEMORY_OBSERVE_PERSISTENCE_DENIED_REASON,
            recall_item_count=None,
            observe_disposition=None,
        )

        self.assertEqual(omitted["outcome_state"], "omitted")
        self.assertIsNone(omitted["observe_disposition"])
        self.assertIsNone(omitted["recall_item_count"])
        self.assertFalse(omitted["payload_persisted"])
        self.assertFalse(omitted["response_data_persisted"])

    def test_invalid_state_reason_and_capability_combinations_are_rejected(self) -> None:
        invalid_cases = (
            (
                observe_fact_arguments(),
                "success",
                MEMORY_RECALL_SUCCEEDED_REASON,
                None,
                "retained",
            ),
            (recall_fact_arguments(), "success", MEMORY_OBSERVE_SUCCEEDED_REASON, 0, None),
            (
                recall_fact_arguments(),
                "omitted",
                MEMORY_OBSERVE_PERSISTENCE_DENIED_REASON,
                None,
                None,
            ),
            (
                observe_fact_arguments(),
                "failed",
                MEMORY_RECALL_REVEAL_DENIED_REASON,
                None,
                None,
            ),
            (
                observe_fact_arguments(),
                "outcome_unknown",
                MEMORY_OPERATION_PROVIDER_FAILED_REASON,
                None,
                None,
            ),
            (observe_fact_arguments(), "failed", "provider exploded", None, None),
            (
                observe_fact_arguments(),
                "unknown",
                MEMORY_OPERATION_PROVIDER_FAILED_REASON,
                None,
                None,
            ),
            (
                observe_fact_arguments(),
                "failed",
                MEMORY_OPERATION_PROVIDER_FAILED_REASON,
                None,
                "declined",
            ),
            (
                recall_fact_arguments(),
                "failed",
                MEMORY_OPERATION_PROVIDER_FAILED_REASON,
                1,
                None,
            ),
        )
        for identity, state, reason, count, disposition in invalid_cases:
            with (
                self.subTest(binding=identity["binding"], state=state, reason=reason),
                self.assertRaises(MemoryOperationInvocationValidationError),
            ):
                memory_operation_outcome_payload(
                    **identity,
                    outcome_state=state,
                    outcome_reason=reason,
                    recall_item_count=count,
                    observe_disposition=disposition,
                )

    def test_outcome_parser_is_closed_and_revalidates_all_identity_fields(self) -> None:
        payload = dict(
            memory_operation_outcome_payload(
                **recall_fact_arguments(),
                outcome_state="success",
                outcome_reason=MEMORY_RECALL_SUCCEEDED_REASON,
                recall_item_count=1,
                observe_disposition=None,
            )
        )
        self.assertEqual(frozenset(payload), MEMORY_OPERATION_OUTCOME_PAYLOAD_FIELDS)

        invalid_payloads = (
            payload | {"score": 0.99},
            {key: value for key, value in payload.items() if key != "outcome_reason"},
            payload | {"binding_digest": "sha256:not-a-digest"},
            payload | {"capability_name": MEMORY_OBSERVE_CAPABILITY_NAME},
            payload | {"schema_version": 2},
        )
        for invalid_payload in invalid_payloads:
            with (
                self.subTest(invalid_payload=invalid_payload),
                self.assertRaises(MemoryOperationInvocationValidationError),
            ):
                parse_memory_operation_outcome_payload(invalid_payload)

    def test_forbidden_semantic_and_private_values_cannot_enter_closed_facts(self) -> None:
        intent = memory_operation_intent_payload(**observe_fact_arguments())
        outcome = memory_operation_outcome_payload(
            **recall_fact_arguments(),
            outcome_state="success",
            outcome_reason=MEMORY_RECALL_SUCCEEDED_REASON,
            recall_item_count=2,
            observe_disposition=None,
        )
        for payload in (intent, outcome):
            self.assert_metadata_only(payload)

        forbidden = {
            "prompt": _CONTENT_SENTINEL,
            "text": _CONTENT_SENTINEL,
            "vector": _VECTOR_SENTINEL,
            "score": _SCORE_SENTINEL,
            "contribution_handle": "opaque-handle-7ff6f",
            "private_row_id": _PRIVATE_ROW_SENTINEL,
            "sql": _SQL_SENTINEL,
            "path": "/private/memory.sqlite3",
            "provider_body": _PROVIDER_BODY_SENTINEL,
            "exception": _EXCEPTION_SENTINEL,
            "content_hash": _CONTENT_HASH_SENTINEL,
        }
        for field_name, sentinel in forbidden.items():
            with self.subTest(field_name=field_name):
                invalid_intent = dict(intent) | {field_name: sentinel}
                invalid_outcome = dict(outcome) | {field_name: sentinel}
                with self.assertRaises(MemoryOperationInvocationValidationError):
                    parse_memory_operation_intent_payload(invalid_intent)
                with self.assertRaises(MemoryOperationInvocationValidationError):
                    parse_memory_operation_outcome_payload(invalid_outcome)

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


def observe_fact_arguments(**binding_overrides: object) -> dict[str, object]:
    binding = observe_binding(**binding_overrides)
    return {
        "operation_id": _OPERATION_ID,
        "parent_operation_id": _PARENT_OPERATION_ID,
        "binding": binding,
        "authority_scope": MemoryObserveAuthorityScope.from_binding(binding),
        "payload_persisted": False,
        "response_data_persisted": False,
    }


def recall_fact_arguments(**binding_overrides: object) -> dict[str, object]:
    binding = recall_binding(**binding_overrides)
    return {
        "operation_id": _OPERATION_ID,
        "parent_operation_id": _PARENT_OPERATION_ID,
        "binding": binding,
        "authority_scope": MemoryRecallAuthorityScope.from_binding(binding),
        "payload_persisted": False,
        "response_data_persisted": False,
    }


if __name__ == "__main__":
    unittest.main()
