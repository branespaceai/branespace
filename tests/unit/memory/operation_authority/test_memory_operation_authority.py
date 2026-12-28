from __future__ import annotations

import unittest

from branespace.kernel.domain.memory.memory_operation_authority import (
    MEMORY_OPERATION_MAX_PARTICIPANTS,
    MemoryObserveBinding,
    MemoryOperationAuthorityValidationError,
)
from branespace.kernel.domain.substrate.json_values import to_json_compatible

_CALLER_MANIFEST_DIGEST = "sha256:" + ("1" * 64)
_PROVIDER_MANIFEST_DIGEST = "sha256:" + ("2" * 64)
_RUNTIME_ARTIFACT_REVISION = "sha256:" + ("3" * 64)
_MEMORY_SCOPE_DIGEST = "sha256:" + ("4" * 64)
_RECIPIENT_DIGEST = "sha256:" + ("5" * 64)
_DOWNSTREAM_FLOW_DIGEST = "sha256:" + ("6" * 64)
_POLICY_DIGEST = "sha256:" + ("7" * 64)
_LIMITS_DIGEST = "sha256:" + ("8" * 64)
_DEPENDENCY_DIGEST = "sha256:" + ("9" * 64)


class _StringSubclass(str):
    pass


class _IntSubclass(int):
    pass


def _binding_parts(**overrides: object) -> dict[str, object]:
    values: dict[str, object] = {
        "caller_plugin_id": "ai.branespace.agent.fixture",
        "caller_activated_manifest_digest": _CALLER_MANIFEST_DIGEST,
        "provider_id": "fixture.memory.provider",
        "provider_plugin_id": "ai.branespace.memory.fixture",
        "provider_activated_manifest_digest": _PROVIDER_MANIFEST_DIGEST,
        "provider_runtime_artifact_revision": _RUNTIME_ARTIFACT_REVISION,
        "participant_ordinal": 0,
        "participant_required": True,
        "memory_scope_digest": _MEMORY_SCOPE_DIGEST,
        "recipient_digest": _RECIPIENT_DIGEST,
        "downstream_flow_digest": _DOWNSTREAM_FLOW_DIGEST,
        "policy_digest": _POLICY_DIGEST,
        "limits_digest": _LIMITS_DIGEST,
        "dependency_digest": _DEPENDENCY_DIGEST,
    }
    values.update(overrides)
    return values


def _observe_binding(**overrides: object) -> MemoryObserveBinding:
    return MemoryObserveBinding.from_parts(**_binding_parts(**overrides))


def _mutable_payload(value: object) -> dict[str, object]:
    payload = to_json_compatible(value.payload)  # type: ignore[attr-defined]
    if not isinstance(payload, dict):
        raise AssertionError("test authority payload must be an object")
    return payload


class MemoryOperationBindingTests(unittest.TestCase):
    def test_binding_enforces_exact_leaf_types_digests_and_bounded_ordinal(self) -> None:
        invalid_parts = (
            {"caller_plugin_id": _StringSubclass("ai.branespace.agent.fixture")},
            {"caller_plugin_id": "a" * 256},
            {"provider_id": "Fixture.Memory.Provider"},
            {"provider_id": "p" * 256},
            {"provider_id": "p.\ud800"},
            {"provider_plugin_id": "ai.branespace.memory.fixture "},
            {"provider_plugin_id": "p" * 256},
            {"caller_activated_manifest_digest": "sha256:" + ("A" * 64)},
            {"provider_activated_manifest_digest": "2" * 64},
            {"provider_runtime_artifact_revision": None},
            {"participant_ordinal": True},
            {"participant_ordinal": _IntSubclass(0)},
            {"participant_ordinal": -1},
            {"participant_ordinal": MEMORY_OPERATION_MAX_PARTICIPANTS},
            {"participant_required": 1},
            {"memory_scope_digest": "sha256:" + ("A" * 64)},
            {"recipient_digest": _StringSubclass(_RECIPIENT_DIGEST)},
        )
        for overrides in invalid_parts:
            with (
                self.subTest(overrides=overrides),
                self.assertRaises(MemoryOperationAuthorityValidationError),
            ):
                _observe_binding(**overrides)

        payload = _mutable_payload(_observe_binding())
        for invalid_version in (True, 1.0, _IntSubclass(1), 2):
            with (
                self.subTest(invalid_version=invalid_version),
                self.assertRaises(MemoryOperationAuthorityValidationError),
            ):
                MemoryObserveBinding.from_payload(payload | {"schema_version": invalid_version})


class MemoryOperationAuthorityScopeTests(unittest.TestCase):
    def test_domain_exposes_no_open_or_revectorize_authority_class(self) -> None:
        import branespace.kernel.domain.memory.memory_operation_authority as authority

        public_names = {name for name in dir(authority) if not name.startswith("_")}
        self.assertNotIn("MemoryOperationBinding", public_names)
        self.assertNotIn("MemoryOperationAuthorityScope", public_names)
        self.assertFalse(any("revector" in name.lower() for name in public_names))


if __name__ == "__main__":
    unittest.main()
