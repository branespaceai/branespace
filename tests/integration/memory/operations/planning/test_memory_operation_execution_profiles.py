from __future__ import annotations

import tempfile
import unittest
from dataclasses import fields, replace
from pathlib import Path

from branespace.app.services.memory.operation_contracts.dtos import (
    MemoryLimitsProfile,
    MemoryPolicyProfile,
)
from branespace.app.services.memory.operation_contracts.execution_profiles import (
    _MEMORY_EXECUTION_PROFILE_UNAVAILABLE_REASON,
    _MemoryExecutionProfileUnavailable,
    _MemoryObserveExecutionProfile,
    _MemoryRecallExecutionProfile,
    _resolve_memory_observe_execution_profile,
    _resolve_memory_recall_execution_profile,
)
from branespace.kernel.domain.memory.memory_operations import (
    MEMORY_MAX_INPUT_COUNT,
    MEMORY_MAX_INPUT_TEXT_CHARACTERS,
    MEMORY_MAX_INPUT_UTF8_BYTES,
    MEMORY_RECALL_MAX_ITEM_COUNT,
    MEMORY_RECALL_MAX_ITEM_TEXT_CHARACTERS,
    MEMORY_RECALL_MAX_OUTPUT_UTF8_BYTES,
)
from tests.support.memory.operations.operation_plans import (
    _build_fixture,
    _observe_selection,
    _prepare_observe_participant,
    _prepare_recall_participant,
    _recall_selection,
)

_PERSISTENCE_ADMITTED_POLICY_ID = "agent.memory_policy.persistence_admitted.v1"
_NO_PERSISTENCE_POLICY_ID = "agent.memory_policy.no_persistence.v1"
_BOUNDED_LIMITS_ID = "agent.memory_limits.bounded.v1"


class MemoryOperationExecutionProfileTests(unittest.TestCase):
    def test_recall_recognizes_only_closed_poc_policy_and_limits_semantics(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = _build_fixture(Path(tmpdir))
            for policy_id in (
                _PERSISTENCE_ADMITTED_POLICY_ID,
                _NO_PERSISTENCE_POLICY_ID,
            ):
                with self.subTest(policy_id=policy_id):
                    selection = replace(
                        _recall_selection(
                            fixture,
                            provider_number=1,
                            ordinal=0,
                        ),
                        policy=MemoryPolicyProfile(policy_id),
                        limits=MemoryLimitsProfile(_BOUNDED_LIMITS_ID),
                    )
                    participant = _prepare_recall_participant(fixture, selection)

                    profile = _resolve_memory_recall_execution_profile(
                        participant=participant,
                    )

                    self.assertIs(type(profile), _MemoryRecallExecutionProfile)
                    self.assertEqual(profile.policy_id, policy_id)
                    self.assertEqual(profile.limits_id, _BOUNDED_LIMITS_ID)
                    self.assertEqual(profile.memory_provider_call_limit, 1)
                    self.assertEqual(profile.query_embedding_call_limit, 1)
                    self.assertIsNone(profile.deadline_seconds)
                    self.assertEqual(profile.request_block_limit, MEMORY_MAX_INPUT_COUNT)
                    self.assertEqual(profile.request_block_limit, 64)
                    self.assertEqual(
                        profile.request_text_character_limit,
                        MEMORY_MAX_INPUT_TEXT_CHARACTERS,
                    )
                    self.assertEqual(profile.request_text_character_limit, 32_768)
                    self.assertEqual(profile.request_utf8_byte_limit, MEMORY_MAX_INPUT_UTF8_BYTES)
                    self.assertEqual(profile.request_utf8_byte_limit, 8_388_608)
                    self.assertEqual(profile.response_item_limit, MEMORY_RECALL_MAX_ITEM_COUNT)
                    self.assertEqual(profile.response_item_limit, 32)
                    self.assertEqual(
                        profile.response_text_character_limit,
                        MEMORY_RECALL_MAX_ITEM_TEXT_CHARACTERS,
                    )
                    self.assertEqual(profile.response_text_character_limit, 8_192)
                    self.assertEqual(
                        profile.response_utf8_byte_limit,
                        MEMORY_RECALL_MAX_OUTPUT_UTF8_BYTES,
                    )
                    self.assertEqual(profile.response_utf8_byte_limit, 1_048_576)

    def test_observe_policy_explicitly_admits_or_omits_persistence(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = _build_fixture(Path(tmpdir))
            cases = (
                (_PERSISTENCE_ADMITTED_POLICY_ID, True),
                (_NO_PERSISTENCE_POLICY_ID, False),
            )
            for policy_id, persistence_admitted in cases:
                with self.subTest(policy_id=policy_id):
                    selection = replace(
                        _observe_selection(
                            fixture,
                            provider_number=1,
                            ordinal=0,
                        ),
                        policy=MemoryPolicyProfile(policy_id),
                        limits=MemoryLimitsProfile(_BOUNDED_LIMITS_ID),
                    )
                    participant = _prepare_observe_participant(fixture, selection)

                    profile = _resolve_memory_observe_execution_profile(
                        participant=participant,
                    )

                    self.assertIs(type(profile), _MemoryObserveExecutionProfile)
                    self.assertEqual(profile.policy_id, policy_id)
                    self.assertEqual(profile.limits_id, _BOUNDED_LIMITS_ID)
                    self.assertIs(profile.persistence_admitted, persistence_admitted)
                    self.assertEqual(profile.memory_provider_call_limit, 1)
                    self.assertEqual(profile.retention_inference_call_limit, 1)
                    self.assertEqual(profile.document_embedding_call_limit, 1)
                    self.assertIsNone(profile.deadline_seconds)

    def test_unknown_policy_or_limits_fail_closed_with_one_fixed_reason(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = _build_fixture(Path(tmpdir))
            cases = (
                (
                    MemoryPolicyProfile("agent.memory_policy.unrecognized.v1"),
                    MemoryLimitsProfile(_BOUNDED_LIMITS_ID),
                ),
                (
                    MemoryPolicyProfile(_PERSISTENCE_ADMITTED_POLICY_ID),
                    MemoryLimitsProfile("agent.memory_limits.unrecognized.v1"),
                ),
            )
            for policy, limits in cases:
                with self.subTest(policy=policy.policy_id, limits=limits.limits_id):
                    selection = replace(
                        _recall_selection(
                            fixture,
                            provider_number=1,
                            ordinal=0,
                        ),
                        policy=policy,
                        limits=limits,
                    )
                    participant = _prepare_recall_participant(fixture, selection)

                    with self.assertRaisesRegex(
                        _MemoryExecutionProfileUnavailable,
                        f"^{_MEMORY_EXECUTION_PROFILE_UNAVAILABLE_REASON}$",
                    ):
                        _resolve_memory_recall_execution_profile(participant=participant)

    def test_observe_unknown_and_fixture_profiles_fail_closed(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = _build_fixture(Path(tmpdir))
            cases = (
                (
                    MemoryPolicyProfile("agent.memory_policy.unrecognized.v1"),
                    MemoryLimitsProfile(_BOUNDED_LIMITS_ID),
                ),
                (
                    MemoryPolicyProfile(_PERSISTENCE_ADMITTED_POLICY_ID),
                    MemoryLimitsProfile("agent.memory_limits.unrecognized.v1"),
                ),
                (
                    MemoryPolicyProfile("fixture.memory.policy.local_first.v1"),
                    MemoryLimitsProfile("fixture.memory.limits.default.v1"),
                ),
            )
            for policy, limits in cases:
                with self.subTest(policy=policy.policy_id, limits=limits.limits_id):
                    selection = replace(
                        _observe_selection(
                            fixture,
                            provider_number=1,
                            ordinal=0,
                        ),
                        policy=policy,
                        limits=limits,
                    )
                    participant = _prepare_observe_participant(fixture, selection)

                    with self.assertRaisesRegex(
                        _MemoryExecutionProfileUnavailable,
                        f"^{_MEMORY_EXECUTION_PROFILE_UNAVAILABLE_REASON}$",
                    ):
                        _resolve_memory_observe_execution_profile(participant=participant)

    def test_resolvers_reject_the_other_operation_lane(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = _build_fixture(Path(tmpdir))
            profiles = {
                "policy": MemoryPolicyProfile(_PERSISTENCE_ADMITTED_POLICY_ID),
                "limits": MemoryLimitsProfile(_BOUNDED_LIMITS_ID),
            }
            observe = _prepare_observe_participant(
                fixture,
                replace(
                    _observe_selection(fixture, provider_number=1, ordinal=0),
                    **profiles,
                ),
            )
            recall = _prepare_recall_participant(
                fixture,
                replace(
                    _recall_selection(fixture, provider_number=1, ordinal=0),
                    **profiles,
                ),
            )

            for resolver, participant in (
                (_resolve_memory_recall_execution_profile, observe),
                (_resolve_memory_observe_execution_profile, recall),
            ):
                with (
                    self.subTest(resolver=resolver.__name__),
                    self.assertRaisesRegex(
                        _MemoryExecutionProfileUnavailable,
                        f"^{_MEMORY_EXECUTION_PROFILE_UNAVAILABLE_REASON}$",
                    ),
                ):
                    resolver(participant=participant)  # type: ignore[arg-type]

    def test_profile_identity_must_still_match_the_sealed_memory_binding(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = _build_fixture(Path(tmpdir))
            selection = replace(
                _recall_selection(
                    fixture,
                    provider_number=1,
                    ordinal=0,
                ),
                policy=MemoryPolicyProfile(_PERSISTENCE_ADMITTED_POLICY_ID),
                limits=MemoryLimitsProfile(_BOUNDED_LIMITS_ID),
            )
            participant = _prepare_recall_participant(fixture, selection)
            object.__setattr__(
                participant.selection,
                "policy",
                MemoryPolicyProfile(_NO_PERSISTENCE_POLICY_ID),
            )

            with self.assertRaisesRegex(
                _MemoryExecutionProfileUnavailable,
                f"^{_MEMORY_EXECUTION_PROFILE_UNAVAILABLE_REASON}$",
            ):
                _resolve_memory_recall_execution_profile(participant=participant)

    def test_private_profiles_are_closed_fixed_field_value_objects(self) -> None:
        self.assertEqual(
            tuple(item.name for item in fields(_MemoryRecallExecutionProfile)),
            (
                "policy_id",
                "limits_id",
                "memory_provider_call_limit",
                "query_embedding_call_limit",
                "deadline_seconds",
                "request_block_limit",
                "request_text_character_limit",
                "request_utf8_byte_limit",
                "response_item_limit",
                "response_text_character_limit",
                "response_utf8_byte_limit",
            ),
        )
        self.assertEqual(
            tuple(item.name for item in fields(_MemoryObserveExecutionProfile)),
            (
                "policy_id",
                "limits_id",
                "persistence_admitted",
                "memory_provider_call_limit",
                "retention_inference_call_limit",
                "document_embedding_call_limit",
                "deadline_seconds",
                "request_block_limit",
                "request_text_character_limit",
                "request_utf8_byte_limit",
            ),
        )
        self.assertEqual(
            __import__(
                "branespace.app.services.memory.operation_contracts.execution_profiles",
                fromlist=("__all__",),
            ).__all__,
            (),
        )
        with self.assertRaisesRegex(
            _MemoryExecutionProfileUnavailable,
            f"^{_MEMORY_EXECUTION_PROFILE_UNAVAILABLE_REASON}$",
        ):
            _MemoryRecallExecutionProfile(
                policy_id=_PERSISTENCE_ADMITTED_POLICY_ID,
                limits_id=_BOUNDED_LIMITS_ID,
                query_embedding_call_limit=2,
            )
        with self.assertRaisesRegex(
            _MemoryExecutionProfileUnavailable,
            f"^{_MEMORY_EXECUTION_PROFILE_UNAVAILABLE_REASON}$",
        ):
            _MemoryObserveExecutionProfile(
                policy_id=_NO_PERSISTENCE_POLICY_ID,
                limits_id=_BOUNDED_LIMITS_ID,
                persistence_admitted=True,
            )


if __name__ == "__main__":
    unittest.main()
