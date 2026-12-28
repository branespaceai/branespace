from __future__ import annotations

from branespace.app.services.memory.operation_contracts.bindings import (
    MemoryDependencyProfile,
)
from branespace.app.services.memory.operation_contracts.dtos import (
    MemoryPolicyProfile,
    MemoryRecipientProfile,
    MemoryScopeProfile,
)
from tools.repository.repository_paths import REPOSITORY_ROOT as PROJECT_ROOT


class _MemoryOperationProfileCases:
    def test_profile_field_names_are_closed_and_not_interchangeable(self) -> None:
        with self.assertRaises(TypeError):
            MemoryScopeProfile(recipient_id="agent.memory_recipient.engine.v1")  # type: ignore[call-arg]
        with self.assertRaises(TypeError):
            MemoryRecipientProfile(memory_scope_id="agent.memory_scope.personal.v1")  # type: ignore[call-arg]
        with self.assertRaises(TypeError):
            MemoryPolicyProfile(
                policy_id="agent.memory_policy.local_first.v1",
                extension={"prompt": "must-never-enter"},
            )  # type: ignore[call-arg]
        with self.assertRaises(TypeError):
            MemoryDependencyProfile()  # type: ignore[call-arg]


class _MemoryOperationBindingDerivationCases:
    def test_app_binding_constructors_have_one_production_derivation_seam(self) -> None:
        production_sources = tuple((PROJECT_ROOT / "branespace" / "app").rglob("*.py"))
        for constructor_name in (
            "MemoryObserveBinding.from_parts(",
            "MemoryRecallBinding.from_parts(",
        ):
            occurrences = [
                path.relative_to(PROJECT_ROOT).as_posix()
                for path in production_sources
                if constructor_name in path.read_text(encoding="utf-8")
            ]
            with self.subTest(constructor_name=constructor_name):
                self.assertEqual(
                    occurrences,
                    ["branespace/app/services/memory/operation_contracts/bindings.py"],
                )
