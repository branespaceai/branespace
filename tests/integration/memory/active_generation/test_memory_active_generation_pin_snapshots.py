from __future__ import annotations

import re
import unittest
from collections.abc import Mapping
from dataclasses import fields, is_dataclass
from enum import Enum
from typing import Any

from branespace.app.services.memory.operation_contracts.active_generation_pin_values import (
    MEMORY_ACTIVE_GENERATION_PIN_UNAVAILABLE_REASON,
    _MemoryActiveGenerationPinUnavailable,
    _MemoryObservePrebindingSelection,
    _MemoryRecallPrebindingSelection,
    _snapshot_prebinding_selection,
)
from branespace.app.services.memory.operation_contracts.dtos import (
    MemoryDownstreamFlowProfile,
    MemoryLimitsProfile,
    MemoryPolicyProfile,
    MemoryRecipientProfile,
    MemoryScopeProfile,
)
from tests.support.memory.operations.operation_bindings import _retention_inference_dependency


class MemoryActiveGenerationPinSnapshotTests(unittest.TestCase):
    def test_recall_snapshot_owns_fresh_five_profile_identities(self) -> None:
        source = _recall_selection()

        snapshot = _snapshot_prebinding_selection(source)

        self.assertIs(type(snapshot), _MemoryRecallPrebindingSelection)
        self.assertIsNot(snapshot, source)
        self.assertEqual(snapshot, source)
        for field_name in (
            "memory_scope",
            "recipient",
            "downstream_flow",
            "policy",
            "limits",
        ):
            with self.subTest(profile=field_name):
                source_profile = getattr(source, field_name)
                snapshot_profile = getattr(snapshot, field_name)
                self.assertIsNot(snapshot_profile, source_profile)
                self.assertEqual(snapshot_profile, source_profile)

    def test_observe_snapshot_deeply_owns_retention_graph_and_resists_source_mutation(
        self,
    ) -> None:
        source = _observe_selection()

        snapshot = _snapshot_prebinding_selection(source)

        self.assertIs(type(snapshot), _MemoryObservePrebindingSelection)
        assert type(snapshot) is _MemoryObservePrebindingSelection
        source_retention = source.retention_inference
        snapshot_retention = snapshot.retention_inference
        self.assertIsNotNone(source_retention)
        self.assertIsNotNone(snapshot_retention)
        assert source_retention is not None
        assert snapshot_retention is not None
        self.assertIsNot(snapshot_retention, source_retention)
        self.assertEqual(snapshot_retention, source_retention)
        self.assertEqual(
            _structural_identity_ids(source_retention)
            & _structural_identity_ids(snapshot_retention),
            set(),
        )

        expected_digest = snapshot_retention.digest
        expected_payload = snapshot_retention.payload
        expected_scope_id = snapshot.memory_scope.memory_scope_id
        expected_caller_id = snapshot_retention.caller_activation.plugin_id
        expected_provider_id = snapshot_retention.provider.provider_id
        expected_contract_digest = snapshot_retention.provider_contract.contract_digest
        expected_authority_provider_id = snapshot_retention.authority_scope.payload["provider"][
            "provider_id"
        ]
        expected_binding_provider_id = snapshot_retention.binding_context.primary.provider_id

        object.__setattr__(source.memory_scope, "memory_scope_id", "tampered.scope")
        object.__setattr__(
            source_retention.caller_activation,
            "plugin_id",
            "ai.branespace.tampered.caller",
        )
        object.__setattr__(source_retention.provider, "provider_id", "tampered.provider")
        object.__setattr__(
            source_retention.provider_contract,
            "contract_digest",
            "sha256:" + ("e" * 64),
        )
        object.__setattr__(source_retention.authority_scope, "payload", {"tampered": True})
        object.__setattr__(
            source_retention.binding_context.primary,
            "provider_id",
            "tampered.binding.provider",
        )
        object.__setattr__(source_retention.binding_context, "bindings", ())
        object.__setattr__(source_retention, "_payload", {"tampered": True})
        object.__setattr__(source_retention, "_digest", "sha256:" + ("f" * 64))

        self.assertEqual(snapshot.memory_scope.memory_scope_id, expected_scope_id)
        self.assertEqual(snapshot_retention.digest, expected_digest)
        self.assertIs(snapshot_retention.payload, expected_payload)
        self.assertEqual(snapshot_retention.caller_activation.plugin_id, expected_caller_id)
        self.assertEqual(snapshot_retention.provider.provider_id, expected_provider_id)
        self.assertEqual(
            snapshot_retention.provider_contract.contract_digest,
            expected_contract_digest,
        )
        self.assertEqual(
            snapshot_retention.authority_scope.payload["provider"]["provider_id"],
            expected_authority_provider_id,
        )
        self.assertEqual(
            snapshot_retention.binding_context.primary.provider_id,
            expected_binding_provider_id,
        )
        self.assertEqual(
            snapshot_retention.payload["provider"]["provider_id"],
            expected_provider_id,
        )

    def test_already_corrupted_source_fails_with_fixed_unavailable_reason(self) -> None:
        recall = _recall_selection()
        object.__setattr__(recall.memory_scope, "memory_scope_id", " invalid ")

        observe = _observe_selection()
        assert observe.retention_inference is not None
        object.__setattr__(
            observe.retention_inference.provider,
            "provider_id",
            "fixture.model.corrupted",
        )

        for label, source in (("profile", recall), ("retention graph", observe)):
            with (
                self.subTest(source=label),
                self.assertRaisesRegex(
                    _MemoryActiveGenerationPinUnavailable,
                    rf"^{re.escape(MEMORY_ACTIVE_GENERATION_PIN_UNAVAILABLE_REASON)}$",
                ),
            ):
                _snapshot_prebinding_selection(source)


def _recall_selection() -> _MemoryRecallPrebindingSelection:
    return _MemoryRecallPrebindingSelection(
        provider_id="fixture.memory.recall",
        participant_ordinal=0,
        participant_required=True,
        **_profile_arguments(),
    )


def _observe_selection() -> _MemoryObservePrebindingSelection:
    return _MemoryObservePrebindingSelection(
        provider_id="fixture.memory.observe",
        participant_ordinal=1,
        participant_required=False,
        retention_inference=_retention_inference_dependency(),
        **_profile_arguments(),
    )


def _profile_arguments() -> dict[str, Any]:
    return {
        "memory_scope": MemoryScopeProfile("agent.memory_scope.personal.v1"),
        "recipient": MemoryRecipientProfile("agent.memory_recipient.engine.v1"),
        "downstream_flow": MemoryDownstreamFlowProfile("agent.memory_flow.model.v1"),
        "policy": MemoryPolicyProfile("agent.memory_policy.local_first.v1"),
        "limits": MemoryLimitsProfile("agent.memory_limits.bounded.v1"),
        "dependency_id": "agent.memory_dependencies.default.v1",
    }


def _structural_identity_ids(value: Any) -> set[int]:
    if value is None or type(value) in (str, int, bool, float, bytes) or isinstance(value, Enum):
        return set()
    identities = {id(value)}
    if is_dataclass(value) and not isinstance(value, type):
        for item in fields(value):
            identities.update(_structural_identity_ids(object.__getattribute__(value, item.name)))
        return identities
    if isinstance(value, Mapping):
        for key, item in value.items():
            identities.update(_structural_identity_ids(key))
            identities.update(_structural_identity_ids(item))
        return identities
    if type(value) in (tuple, list, set, frozenset):
        for item in value:
            identities.update(_structural_identity_ids(item))
    return identities


if __name__ == "__main__":
    unittest.main()
