from __future__ import annotations

import inspect
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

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
from branespace.app.services.memory.operation_authority.authority_commands import (
    grant_memory_observe_authority,
    grant_memory_recall_authority,
    revoke_memory_observe_authority,
    revoke_memory_recall_authority,
)
from branespace.kernel.domain.governance.commands import LOCAL_CLI_COMMAND_ORIGIN
from branespace.kernel.domain.governance.permissions import RiskClass
from branespace.kernel.domain.governance.scoped_permissions import (
    ScopedPermissionGrantRecord,
)
from branespace.kernel.domain.memory.memory_operations import (
    MEMORY_OBSERVE_CAPABILITY_NAME,
    MEMORY_RECALL_CAPABILITY_NAME,
)
from tests.support.memory.operations import operation_database as database_fixtures
from tests.support.memory.operations import operation_plans as plan_fixtures


class MemoryOperationAuthorityCheckTests(unittest.TestCase):
    def test_recall_inspection_distinguishes_ready_denied_and_unavailable(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = database_fixtures._build_database_fixture(Path(tmpdir))
            participant = database_fixtures._recall_participant(fixture)

            self.assertIs(
                _inspect_current_memory_recall_authority(
                    app_home=fixture.app_home,
                    participant=participant,
                ),
                _MemoryOperationAuthorityInspectionState.DENIED,
            )

            database_fixtures._grant_exact_authority(fixture, participant)
            self.assertIs(
                _inspect_current_memory_recall_authority(
                    app_home=fixture.app_home,
                    participant=participant,
                ),
                _MemoryOperationAuthorityInspectionState.READY,
            )

            revoke_memory_recall_authority(**_authority_arguments(fixture, participant))
            self.assertIs(
                _inspect_current_memory_recall_authority(
                    app_home=fixture.app_home,
                    participant=participant,
                ),
                _MemoryOperationAuthorityInspectionState.DENIED,
            )
            self.assertEqual(plan_fixtures._total_calls(fixture), 0)

    def test_recall_inspection_maps_malformed_or_failed_reads_to_unavailable(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = database_fixtures._build_database_fixture(Path(tmpdir))
            participant = database_fixtures._recall_participant(fixture)
            database_fixtures._grant_exact_authority(fixture, participant)

            for returned in ((), (None, None), [None], (object(),)):
                with (
                    self.subTest(returned=returned),
                    patch.object(
                        authority_checks,
                        "_read_scoped_permission_grant_snapshot",
                        return_value=returned,
                    ),
                ):
                    self.assertIs(
                        _inspect_current_memory_recall_authority(
                            app_home=fixture.app_home,
                            participant=participant,
                        ),
                        _MemoryOperationAuthorityInspectionState.UNAVAILABLE,
                    )

            with patch.object(
                authority_checks,
                "_read_scoped_permission_grant_snapshot",
                side_effect=RuntimeError("private scoped-grant read detail"),
            ):
                self.assertIs(
                    _inspect_current_memory_recall_authority(
                        app_home=fixture.app_home,
                        participant=participant,
                    ),
                    _MemoryOperationAuthorityInspectionState.UNAVAILABLE,
                )

    def test_recall_inspection_validates_participant_before_reading_authority(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = database_fixtures._build_database_fixture(Path(tmpdir))
            observe = database_fixtures._observe_participant(fixture)

            with patch.object(
                authority_checks,
                "_read_scoped_permission_grant_snapshot",
            ) as read_snapshot:
                state = _inspect_current_memory_recall_authority(
                    app_home=fixture.app_home,
                    participant=observe,  # type: ignore[arg-type]
                )

            self.assertIs(state, _MemoryOperationAuthorityInspectionState.UNAVAILABLE)
            read_snapshot.assert_not_called()

    def test_observe_inspection_distinguishes_ready_denied_and_unavailable(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = database_fixtures._build_database_fixture(Path(tmpdir))
            participant = database_fixtures._observe_participant(fixture)

            self.assertIs(
                _inspect_current_memory_observe_authority(
                    app_home=fixture.app_home,
                    participant=participant,
                ),
                _MemoryOperationAuthorityInspectionState.DENIED,
            )

            database_fixtures._grant_exact_authority(fixture, participant)
            self.assertIs(
                _inspect_current_memory_observe_authority(
                    app_home=fixture.app_home,
                    participant=participant,
                ),
                _MemoryOperationAuthorityInspectionState.READY,
            )

            revoke_memory_observe_authority(**_authority_arguments(fixture, participant))
            self.assertIs(
                _inspect_current_memory_observe_authority(
                    app_home=fixture.app_home,
                    participant=participant,
                ),
                _MemoryOperationAuthorityInspectionState.DENIED,
            )

    def test_observe_and_recall_gates_read_one_exact_high_risk_grant(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = database_fixtures._build_database_fixture(Path(tmpdir))
            participants = (
                database_fixtures._observe_participant(fixture),
                database_fixtures._recall_participant(fixture),
            )

            for participant, gate, capability_name in (
                (
                    participants[0],
                    _require_current_memory_observe_authority,
                    MEMORY_OBSERVE_CAPABILITY_NAME,
                ),
                (
                    participants[1],
                    _require_current_memory_recall_authority,
                    MEMORY_RECALL_CAPABILITY_NAME,
                ),
            ):
                with self.subTest(capability_name=capability_name):
                    database_fixtures._grant_exact_authority(fixture, participant)
                    with patch.object(
                        authority_checks,
                        "_read_scoped_permission_grant_snapshot",
                        wraps=authority_checks._read_scoped_permission_grant_snapshot,
                    ) as read_snapshot:
                        gate(app_home=fixture.app_home, participant=participant)

                    read_snapshot.assert_called_once()
                    self.assertEqual(
                        read_snapshot.call_args.args,
                        (fixture.app_home,),
                    )
                    self.assertEqual(
                        set(read_snapshot.call_args.kwargs), {"grants", "runtime_snapshot"}
                    )
                    (grant,) = read_snapshot.call_args.kwargs["grants"]
                    self.assertEqual(grant.caller_plugin_id, participant.binding.caller_plugin_id)
                    self.assertEqual(grant.capability_name, capability_name)
                    self.assertIs(grant.risk_class, RiskClass.HIGH)
                    self.assertEqual(
                        grant.authority_scope_schema_id,
                        participant.authority_scope.schema_id,
                    )
                    self.assertEqual(
                        grant.authority_scope_digest,
                        participant.authority_scope.digest,
                    )
            self.assertEqual(plan_fixtures._total_calls(fixture), 0)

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
            with self.subTest(gate=gate.__name__), tempfile.TemporaryDirectory() as tmpdir:
                fixture = database_fixtures._build_database_fixture(Path(tmpdir))
                participant = participant_factory(fixture)

                _assert_authority_unavailable(
                    self,
                    lambda gate=gate, fixture=fixture, participant=participant: gate(
                        app_home=fixture.app_home,
                        participant=participant,
                    ),
                )
                self.assertEqual(plan_fixtures._total_calls(fixture), 0)

    def test_revoked_grants_are_denied_and_exact_reactivation_is_admitted(self) -> None:
        for participant_factory, gate, grant_command, revoke_command in (
            (
                database_fixtures._observe_participant,
                _require_current_memory_observe_authority,
                grant_memory_observe_authority,
                revoke_memory_observe_authority,
            ),
            (
                database_fixtures._recall_participant,
                _require_current_memory_recall_authority,
                grant_memory_recall_authority,
                revoke_memory_recall_authority,
            ),
        ):
            with self.subTest(gate=gate.__name__), tempfile.TemporaryDirectory() as tmpdir:
                fixture = database_fixtures._build_database_fixture(Path(tmpdir))
                participant = participant_factory(fixture)
                arguments = _authority_arguments(fixture, participant)

                grant_command(**arguments)
                gate(app_home=fixture.app_home, participant=participant)
                revoke_command(**arguments)
                _assert_authority_unavailable(
                    self,
                    lambda gate=gate, fixture=fixture, participant=participant: gate(
                        app_home=fixture.app_home,
                        participant=participant,
                    ),
                )
                reactivated = grant_command(**arguments)
                self.assertTrue(reactivated.reactivated)
                gate(app_home=fixture.app_home, participant=participant)
                self.assertEqual(plan_fixtures._total_calls(fixture), 0)

    def test_read_and_snapshot_shape_failures_are_fixed_and_sanitized(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = database_fixtures._build_database_fixture(Path(tmpdir))
            participant = database_fixtures._observe_participant(fixture)
            database_fixtures._grant_exact_authority(fixture, participant)
            private_detail = f"PRIVATE {tmpdir} scoped-grant detail"

            for returned in ((), (None, None), [None]):
                with (
                    self.subTest(returned=returned),
                    patch.object(
                        authority_checks,
                        "_read_scoped_permission_grant_snapshot",
                        return_value=returned,
                    ),
                ):
                    _assert_authority_unavailable(
                        self,
                        lambda: _require_current_memory_observe_authority(
                            app_home=fixture.app_home,
                            participant=participant,
                        ),
                    )

            with patch.object(
                authority_checks,
                "_read_scoped_permission_grant_snapshot",
                side_effect=RuntimeError(private_detail),
            ):
                raised = _assert_authority_unavailable(
                    self,
                    lambda: _require_current_memory_observe_authority(
                        app_home=fixture.app_home,
                        participant=participant,
                    ),
                )
            self.assertNotIn(private_detail, str(raised))
            self.assertNotIn(tmpdir, repr(raised))

    def test_exact_stored_scope_payload_is_required_not_only_its_lookup_key(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = database_fixtures._build_database_fixture(Path(tmpdir))
            participant = database_fixtures._observe_participant(fixture)
            database_fixtures._grant_exact_authority(fixture, participant)
            captured: list[ScopedPermissionGrantRecord] = []
            original_read = authority_checks._read_scoped_permission_grant_snapshot

            def capture_read(*args, **kwargs):
                records = original_read(*args, **kwargs)
                assert records[0] is not None
                captured.append(records[0])
                return records

            with patch.object(
                authority_checks,
                "_read_scoped_permission_grant_snapshot",
                side_effect=capture_read,
            ):
                _require_current_memory_observe_authority(
                    app_home=fixture.app_home,
                    participant=participant,
                )

            stored = captured[0]
            forged = object.__new__(ScopedPermissionGrantRecord)
            for field_name in (
                "caller_plugin_id",
                "capability_name",
                "risk_class",
                "authority_scope_schema_id",
                "authority_scope_digest",
                "granted_by",
                "granted_at",
                "status",
                "revoked_by",
                "revoked_at",
            ):
                object.__setattr__(forged, field_name, getattr(stored, field_name))
            object.__setattr__(forged, "authority_scope", {"forged": True})

            with patch.object(
                authority_checks,
                "_read_scoped_permission_grant_snapshot",
                return_value=(forged,),
            ):
                _assert_authority_unavailable(
                    self,
                    lambda: _require_current_memory_observe_authority(
                        app_home=fixture.app_home,
                        participant=participant,
                    ),
                )

    def test_cross_operation_and_non_exact_participant_types_fail_closed(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = database_fixtures._build_database_fixture(Path(tmpdir))
            observe = database_fixtures._observe_participant(fixture)
            recall = database_fixtures._recall_participant(fixture)

            for gate, participant in (
                (_require_current_memory_observe_authority, recall),
                (_require_current_memory_recall_authority, observe),
                (_require_current_memory_observe_authority, object()),
                (_require_current_memory_recall_authority, object()),
            ):
                with self.subTest(gate=gate.__name__, participant=type(participant).__name__):
                    _assert_authority_unavailable(
                        self,
                        lambda gate=gate, participant=participant: gate(
                            app_home=fixture.app_home,
                            participant=participant,  # type: ignore[arg-type]
                        ),
                    )

    def test_ordinary_failures_suppress_cause_while_base_exceptions_propagate(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = database_fixtures._build_database_fixture(Path(tmpdir))
            participant = database_fixtures._observe_participant(fixture)
            database_fixtures._grant_exact_authority(fixture, participant)

            with (
                patch.object(
                    authority_checks,
                    "_read_scoped_permission_grant_snapshot",
                    side_effect=SystemExit(29),
                ),
                self.assertRaises(SystemExit) as raised,
            ):
                _require_current_memory_observe_authority(
                    app_home=fixture.app_home,
                    participant=participant,
                )
            self.assertEqual(raised.exception.code, 29)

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
                self.assertEqual(signature.return_annotation, "None")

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
            inspection_signature = inspect.signature(function)
            self.assertEqual(
                tuple(inspection_signature.parameters),
                ("app_home", "runtime_snapshot", "participant"),
            )
            self.assertTrue(
                all(
                    parameter.kind is inspect.Parameter.KEYWORD_ONLY
                    for parameter in inspection_signature.parameters.values()
                )
            )
            self.assertEqual(inspection_signature.parameters["app_home"].annotation, "_Path")
            self.assertEqual(
                inspection_signature.parameters["participant"].annotation,
                participant_annotation,
            )
            self.assertEqual(
                inspection_signature.return_annotation,
                "_MemoryOperationAuthorityInspectionState",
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


def _authority_arguments(fixture, participant) -> dict[str, object]:
    return {
        "home": fixture.app_home,
        "storage_provider": fixture.runtime._publication_metadata.storage_provider,
        "caller_plugin_id": participant.binding.caller_plugin_id,
        "selection": participant.selection,
        "command_origin": LOCAL_CLI_COMMAND_ORIGIN,
        "plugin_source_roots": (fixture.source_root,),
    }


def _assert_authority_unavailable(
    test_case: unittest.TestCase,
    callback,
) -> _MemoryOperationAuthorityUnavailable:
    with test_case.assertRaises(_MemoryOperationAuthorityUnavailable) as raised:
        callback()
    test_case.assertEqual(
        str(raised.exception),
        _MEMORY_OPERATION_AUTHORITY_UNAVAILABLE_REASON,
    )
    test_case.assertIsNone(raised.exception.__cause__)
    test_case.assertTrue(raised.exception.__suppress_context__)
    return raised.exception


if __name__ == "__main__":
    unittest.main()
