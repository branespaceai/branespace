from __future__ import annotations

import inspect
import tempfile
import unittest
from contextlib import contextmanager
from pathlib import Path

import branespace.app.services.memory.operation_authority.authority_checks as authority_checks
from branespace.app.services.memory.operation_authority.authority_checks import (
    _MEMORY_OPERATION_AUTHORITY_UNAVAILABLE_REASON,
    _inspect_current_memory_observe_authority,
    _inspect_current_memory_recall_authority,
    _MemoryOperationAuthorityInspectionState,
    _MemoryOperationAuthorityUnavailable,
    _require_current_memory_observe_authority,
    _require_current_memory_recall_authority,
)
from tests.support.memory.operations import operation_database as database_fixtures
from tests.support.memory.operations import operation_plans as plan_fixtures


@contextmanager
def _database_fixture():
    with tempfile.TemporaryDirectory() as tmpdir:
        fixture = database_fixtures._build_database_fixture(Path(tmpdir))
        with fixture.runtime:
            yield fixture, tmpdir


class MemoryOperationAuthorityCheckTests(unittest.TestCase):
    def _assert_authority_signature(
        self, function, participant_annotation: str, result_annotation: str
    ) -> None:
        signature = inspect.signature(function)
        self.assertEqual(
            tuple(signature.parameters), ("app_home", "runtime_snapshot", "participant")
        )
        self.assertTrue(
            all(
                parameter.kind is inspect.Parameter.KEYWORD_ONLY
                for parameter in signature.parameters.values()
            )
        )
        self.assertEqual(signature.parameters["app_home"].annotation, "_Path")
        self.assertEqual(
            signature.parameters["participant"].annotation,
            participant_annotation,
        )
        self.assertEqual(signature.return_annotation, result_annotation)

    def test_missing_exact_grant_is_a_fixed_sanitized_denial(self) -> None:
        for participant_factory, gate in (
            (
                database_fixtures._observe_participant,
                _require_current_memory_observe_authority,
            ),
            (
                database_fixtures._recall_participant,
                _require_current_memory_recall_authority,
            ),
        ):
            with self.subTest(gate=gate.__name__), _database_fixture() as (fixture, _):
                participant = participant_factory(fixture)

                _assert_authority_unavailable(self, gate, fixture, participant)
                self.assertEqual(plan_fixtures._total_calls(fixture), 0)

    def test_cross_operation_and_non_exact_participant_types_fail_closed(self) -> None:
        with _database_fixture() as (fixture, _):
            observe = database_fixtures._observe_participant(fixture)
            recall = database_fixtures._recall_participant(fixture)

            for gate, participant in (
                (_require_current_memory_observe_authority, recall),
                (_require_current_memory_recall_authority, observe),
                (_require_current_memory_observe_authority, object()),
                (_require_current_memory_recall_authority, object()),
            ):
                with self.subTest(gate=gate.__name__, participant=type(participant).__name__):
                    _assert_authority_unavailable(self, gate, fixture, participant)

    def test_surface_is_private_with_exact_keyword_only_typed_authority_checks(self) -> None:
        self.assertEqual(authority_checks.__all__, ())
        for name, function, participant_annotation in (
            (
                "_require_current_memory_observe_authority",
                _require_current_memory_observe_authority,
                "_PreparedMemoryObserveParticipant",
            ),
            (
                "_require_current_memory_recall_authority",
                _require_current_memory_recall_authority,
                "_PreparedMemoryRecallParticipant",
            ),
        ):
            with self.subTest(function=name):
                self._assert_authority_signature(function, participant_annotation, "None")

        for function, participant_annotation in (
            (
                _inspect_current_memory_observe_authority,
                "_PreparedMemoryObserveParticipant",
            ),
            (
                _inspect_current_memory_recall_authority,
                "_PreparedMemoryRecallParticipant",
            ),
        ):
            self._assert_authority_signature(
                function, participant_annotation, "_MemoryOperationAuthorityInspectionState"
            )
        self.assertEqual(
            tuple(state.value for state in _MemoryOperationAuthorityInspectionState),
            ("ready", "denied", "unavailable"),
        )

        defined_public_functions = {
            name
            for name, value in vars(authority_checks).items()
            if inspect.isfunction(value)
            and value.__module__ == authority_checks.__name__
            and not name.startswith("_")
        }
        defined_public_classes = {
            name
            for name, value in vars(authority_checks).items()
            if inspect.isclass(value)
            and value.__module__ == authority_checks.__name__
            and not name.startswith("_")
        }
        self.assertEqual(defined_public_functions, set())
        self.assertEqual(defined_public_classes, set())


def _assert_authority_unavailable(
    test_case: unittest.TestCase,
    gate,
    fixture,
    participant,
) -> _MemoryOperationAuthorityUnavailable:
    with test_case.assertRaises(_MemoryOperationAuthorityUnavailable) as raised:
        gate(app_home=fixture.app_home, participant=participant)
    test_case.assertEqual(
        str(raised.exception),
        _MEMORY_OPERATION_AUTHORITY_UNAVAILABLE_REASON,
    )
    test_case.assertIsNone(raised.exception.__cause__)
    test_case.assertTrue(raised.exception.__suppress_context__)
    return raised.exception


if __name__ == "__main__":
    unittest.main()
