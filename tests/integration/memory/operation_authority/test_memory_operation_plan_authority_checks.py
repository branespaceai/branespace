from __future__ import annotations

import tempfile
import unittest
from collections.abc import Mapping
from dataclasses import replace
from pathlib import Path
from unittest import mock

import branespace.app.services.memory.operation_authority.authority_checks as authority_checks
from branespace.app.services.memory.operation_authority.authority_checks import (
    _inspect_memory_observe_plan_authority,
    _inspect_memory_recall_plan_authority,
    _MemoryOperationAuthorityInspectionState,
)
from branespace.app.services.memory.operation_contracts.dtos import (
    MemoryLimitsProfile,
    MemoryPolicyProfile,
)
from branespace.data_layer.sqlite.database.manager import database_path
from branespace.kernel.domain.governance.permissions import RiskClass
from branespace.kernel.domain.governance.scoped_permissions import (
    ScopedPermissionGrant,
    ScopedPermissionGrantRecord,
    ScopedPermissionGrantStatus,
)
from branespace.kernel.domain.memory.memory_operations import (
    MEMORY_OBSERVE_CAPABILITY_NAME,
    MEMORY_RECALL_CAPABILITY_NAME,
)
from branespace.kernel.domain.models.model_embedding import MODEL_EMBED_CAPABILITY_NAME
from branespace.kernel.domain.models.model_inference import MODEL_INFER_CAPABILITY_NAME
from tests.support.memory.operations import operation_plans as plan_fixtures
from tests.support.memory.operations.operation_plan_dependencies import (
    _build_dependency_fixture,
    _dependent_selections,
)

_PERSISTENCE_ADMITTED_POLICY_ID = "agent.memory_policy.persistence_admitted.v1"
_NO_PERSISTENCE_POLICY_ID = "agent.memory_policy.no_persistence.v1"
_BOUNDED_LIMITS_ID = "agent.memory_limits.bounded.v1"


class MemoryOperationPlanAuthorityCheckTests(unittest.TestCase):
    def test_recall_and_observe_read_one_ordered_outer_and_child_snapshot(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture, _ = _build_dependency_fixture(Path(tmpdir))
            observe_selection, recall_selection = _dependent_selections(fixture)
            observe_plan = plan_fixtures._prepare_observe_plan(
                fixture,
                (_admitted(observe_selection),),
            )
            recall_plan = plan_fixtures._prepare_recall_plan(
                fixture,
                (_admitted(recall_selection),),
            )

            observe_participant = observe_plan.participants[0]
            observe_dependency = observe_participant.selection.dependency
            retention = observe_dependency.retention_inference
            document_embedding = observe_dependency.document_embedding
            if retention is None or document_embedding is None:
                raise AssertionError("Observe child dependencies did not resolve.")
            observe_scopes = (
                observe_participant.authority_scope.payload,
                retention.authority_scope.payload,
                document_embedding.authority_scope.payload,
            )
            self.assertEqual(
                authority_checks._memory_plan_grant_expectations(observe_plan),
                tuple(zip(_observe_grants(observe_plan), observe_scopes, strict=True)),
            )

            with mock.patch.object(
                authority_checks,
                "_read_scoped_permission_grant_snapshot",
                side_effect=_active_snapshot(observe_scopes),
            ) as read_snapshot:
                state = _inspect_memory_observe_plan_authority(
                    app_home=fixture.app_home,
                    plan=observe_plan,
                )

            self.assertIs(state, _MemoryOperationAuthorityInspectionState.READY)
            read_snapshot.assert_called_once()
            self.assertEqual(
                read_snapshot.call_args.args,
                (database_path(fixture.app_home),),
            )
            observe_grants = read_snapshot.call_args.kwargs["grants"]
            self.assertEqual(
                tuple((grant.caller_plugin_id, grant.capability_name) for grant in observe_grants),
                (
                    (plan_fixtures.CALLER_PLUGIN_ID, MEMORY_OBSERVE_CAPABILITY_NAME),
                    (plan_fixtures.PROVIDER_ONE_PLUGIN_ID, MODEL_INFER_CAPABILITY_NAME),
                    (plan_fixtures.PROVIDER_ONE_PLUGIN_ID, MODEL_EMBED_CAPABILITY_NAME),
                ),
            )
            self.assertEqual(observe_grants, _observe_grants(observe_plan))

            recall_participant = recall_plan.participants[0]
            query_embedding = recall_participant.selection.dependency.query_embedding
            if query_embedding is None:
                raise AssertionError("Recall child dependency did not resolve.")
            recall_scopes = (
                recall_participant.authority_scope.payload,
                query_embedding.authority_scope.payload,
            )
            self.assertEqual(
                authority_checks._memory_plan_grant_expectations(recall_plan),
                tuple(zip(_recall_grants(recall_plan), recall_scopes, strict=True)),
            )

            with mock.patch.object(
                authority_checks,
                "_read_scoped_permission_grant_snapshot",
                side_effect=_active_snapshot(recall_scopes),
            ) as read_snapshot:
                state = _inspect_memory_recall_plan_authority(
                    app_home=fixture.app_home,
                    plan=recall_plan,
                )

            self.assertIs(state, _MemoryOperationAuthorityInspectionState.READY)
            read_snapshot.assert_called_once()
            self.assertEqual(
                read_snapshot.call_args.args,
                (database_path(fixture.app_home),),
            )
            recall_grants = read_snapshot.call_args.kwargs["grants"]
            self.assertEqual(
                tuple((grant.caller_plugin_id, grant.capability_name) for grant in recall_grants),
                (
                    (plan_fixtures.CALLER_PLUGIN_ID, MEMORY_RECALL_CAPABILITY_NAME),
                    (plan_fixtures.PROVIDER_ONE_PLUGIN_ID, MODEL_EMBED_CAPABILITY_NAME),
                ),
            )
            self.assertEqual(recall_grants, _recall_grants(recall_plan))
            self.assertEqual(plan_fixtures._total_calls(fixture), 0)

    def test_zero_plans_and_no_persistence_observe_skip_the_snapshot(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture, _ = _build_dependency_fixture(Path(tmpdir))
            observe_selection, _ = _dependent_selections(fixture)
            no_persistence_plan = plan_fixtures._prepare_observe_plan(
                fixture,
                (_no_persistence(observe_selection),),
            )
            zero_observe_plan = plan_fixtures._prepare_observe_plan(fixture, ())
            zero_recall_plan = plan_fixtures._prepare_recall_plan(fixture, ())
            for plan in (no_persistence_plan, zero_observe_plan, zero_recall_plan):
                self.assertEqual(authority_checks._memory_plan_grant_expectations(plan), ())

            with mock.patch.object(
                authority_checks,
                "_read_scoped_permission_grant_snapshot",
            ) as read_snapshot:
                states = (
                    _inspect_memory_observe_plan_authority(
                        app_home=fixture.app_home,
                        plan=no_persistence_plan,
                    ),
                    _inspect_memory_observe_plan_authority(
                        app_home=fixture.app_home,
                        plan=zero_observe_plan,
                    ),
                    _inspect_memory_recall_plan_authority(
                        app_home=fixture.app_home,
                        plan=zero_recall_plan,
                    ),
                )

            self.assertEqual(
                states,
                (_MemoryOperationAuthorityInspectionState.READY,) * 3,
            )
            read_snapshot.assert_not_called()
            self.assertEqual(plan_fixtures._total_calls(fixture), 0)

    def test_wrong_lane_and_foreign_participants_fail_before_grant_reads(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture, _ = _build_dependency_fixture(Path(tmpdir))
            observe_selection, recall_selection = _dependent_selections(fixture)
            observe_plan = plan_fixtures._prepare_observe_plan(
                fixture, (_admitted(observe_selection),)
            )
            recall_plan = plan_fixtures._prepare_recall_plan(
                fixture, (_admitted(recall_selection),)
            )
            touched = []

            class ForeignParticipant:
                def __post_init__(self):
                    touched.append("foreign participant validation")

            for inspector, plan, wrong_lane in (
                (_inspect_memory_observe_plan_authority, observe_plan, recall_plan),
                (_inspect_memory_recall_plan_authority, recall_plan, observe_plan),
            ):
                with (
                    self.subTest(lane=type(plan).__name__),
                    mock.patch.object(
                        authority_checks, "_read_scoped_permission_grant_snapshot"
                    ) as read_snapshot,
                ):
                    self.assertIs(
                        inspector(app_home=fixture.app_home, plan=wrong_lane),
                        _MemoryOperationAuthorityInspectionState.UNAVAILABLE,
                    )
                    original = plan.participants
                    try:
                        object.__setattr__(plan, "participants", (ForeignParticipant(),))
                        self.assertIs(
                            inspector(app_home=fixture.app_home, plan=plan),
                            _MemoryOperationAuthorityInspectionState.UNAVAILABLE,
                        )
                        with self.assertRaises(plan_fixtures.MemoryOperationPlanError):
                            authority_checks._memory_plan_grant_expectations(plan)
                    finally:
                        object.__setattr__(plan, "participants", original)
                    read_snapshot.assert_not_called()
            self.assertEqual(touched, [])
            self.assertEqual(plan_fixtures._total_calls(fixture), 0)

    def test_denial_unavailability_and_corruption_precedence_are_closed(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture, _ = _build_dependency_fixture(Path(tmpdir))
            observe_selection, recall_selection = _dependent_selections(fixture)
            observe_plan = plan_fixtures._prepare_observe_plan(
                fixture,
                (_admitted(observe_selection),),
            )
            recall_plan = plan_fixtures._prepare_recall_plan(
                fixture,
                (_admitted(recall_selection),),
            )
            observe_scopes = _observe_scopes(observe_plan)
            recall_scopes = _recall_scopes(recall_plan)
            observe_records = tuple(
                _record(grant, scope)
                for grant, scope in zip(
                    _observe_grants(observe_plan),
                    observe_scopes,
                    strict=True,
                )
            )
            recall_records = tuple(
                _record(grant, scope)
                for grant, scope in zip(
                    _recall_grants(recall_plan),
                    recall_scopes,
                    strict=True,
                )
            )

            cases = (
                (
                    "absent recall child",
                    _inspect_memory_recall_plan_authority,
                    recall_plan,
                    (recall_records[0], None),
                    _MemoryOperationAuthorityInspectionState.DENIED,
                ),
                (
                    "revoked observe child",
                    _inspect_memory_observe_plan_authority,
                    observe_plan,
                    (
                        observe_records[0],
                        _record(
                            _grant_from_record(observe_records[1]),
                            observe_scopes[1],
                            status=ScopedPermissionGrantStatus.REVOKED,
                        ),
                        observe_records[2],
                    ),
                    _MemoryOperationAuthorityInspectionState.DENIED,
                ),
                (
                    "malformed recall snapshot shape",
                    _inspect_memory_recall_plan_authority,
                    recall_plan,
                    list(recall_records),
                    _MemoryOperationAuthorityInspectionState.UNAVAILABLE,
                ),
                (
                    "absent then corrupt recall record",
                    _inspect_memory_recall_plan_authority,
                    recall_plan,
                    (None, object()),
                    _MemoryOperationAuthorityInspectionState.UNAVAILABLE,
                ),
                (
                    "revoked then corrupt observe record",
                    _inspect_memory_observe_plan_authority,
                    observe_plan,
                    (
                        _record(
                            _grant_from_record(observe_records[0]),
                            observe_scopes[0],
                            status=ScopedPermissionGrantStatus.REVOKED,
                        ),
                        object(),
                        observe_records[2],
                    ),
                    _MemoryOperationAuthorityInspectionState.UNAVAILABLE,
                ),
            )
            for label, inspector, plan, returned, expected in cases:
                with (
                    self.subTest(case=label),
                    mock.patch.object(
                        authority_checks,
                        "_read_scoped_permission_grant_snapshot",
                        return_value=returned,
                    ) as read_snapshot,
                ):
                    state = inspector(app_home=fixture.app_home, plan=plan)

                self.assertIs(state, expected)
                read_snapshot.assert_called_once()

            for inspector, plan in (
                (_inspect_memory_observe_plan_authority, observe_plan),
                (_inspect_memory_recall_plan_authority, recall_plan),
            ):
                with (
                    self.subTest(case=f"{inspector.__name__} read failure"),
                    mock.patch.object(
                        authority_checks,
                        "_read_scoped_permission_grant_snapshot",
                        side_effect=RuntimeError("private scoped-grant read detail"),
                    ) as read_snapshot,
                ):
                    state = inspector(app_home=fixture.app_home, plan=plan)

                self.assertIs(
                    state,
                    _MemoryOperationAuthorityInspectionState.UNAVAILABLE,
                )
                read_snapshot.assert_called_once()
            self.assertEqual(plan_fixtures._total_calls(fixture), 0)


def _admitted(selection):
    return replace(
        selection,
        policy=MemoryPolicyProfile(_PERSISTENCE_ADMITTED_POLICY_ID),
        limits=MemoryLimitsProfile(_BOUNDED_LIMITS_ID),
    )


def _no_persistence(selection):
    return replace(
        selection,
        policy=MemoryPolicyProfile(_NO_PERSISTENCE_POLICY_ID),
        limits=MemoryLimitsProfile(_BOUNDED_LIMITS_ID),
    )


def _observe_scopes(plan) -> tuple[Mapping[str, object], ...]:
    participant = plan.participants[0]
    dependency = participant.selection.dependency
    retention = dependency.retention_inference
    document_embedding = dependency.document_embedding
    if retention is None or document_embedding is None:
        raise AssertionError("Observe child dependencies did not resolve.")
    return (
        participant.authority_scope.payload,
        retention.authority_scope.payload,
        document_embedding.authority_scope.payload,
    )


def _recall_scopes(plan) -> tuple[Mapping[str, object], ...]:
    participant = plan.participants[0]
    query_embedding = participant.selection.dependency.query_embedding
    if query_embedding is None:
        raise AssertionError("Recall child dependency did not resolve.")
    return (
        participant.authority_scope.payload,
        query_embedding.authority_scope.payload,
    )


def _active_snapshot(scopes: tuple[Mapping[str, object], ...]):
    def read_snapshot(_path, *, grants):
        return tuple(_record(grant, scope) for grant, scope in zip(grants, scopes, strict=True))

    return read_snapshot


def _observe_grants(plan) -> tuple[ScopedPermissionGrant, ...]:
    participant = plan.participants[0]
    dependency = participant.selection.dependency
    retention = dependency.retention_inference
    document_embedding = dependency.document_embedding
    if retention is None or document_embedding is None:
        raise AssertionError("Observe child dependencies did not resolve.")
    return (
        ScopedPermissionGrant(
            caller_plugin_id=participant.binding.caller_plugin_id,
            capability_name=MEMORY_OBSERVE_CAPABILITY_NAME,
            risk_class=RiskClass.HIGH,
            authority_scope_schema_id=participant.authority_scope.schema_id,
            authority_scope_digest=participant.authority_scope.digest,
        ),
        ScopedPermissionGrant(
            caller_plugin_id=retention.caller_activation.plugin_id,
            capability_name=MODEL_INFER_CAPABILITY_NAME,
            risk_class=RiskClass.HIGH,
            authority_scope_schema_id=retention.authority_scope.schema_id,
            authority_scope_digest=retention.authority_scope.digest,
        ),
        ScopedPermissionGrant(
            caller_plugin_id=document_embedding.binding.caller_plugin_id,
            capability_name=MODEL_EMBED_CAPABILITY_NAME,
            risk_class=RiskClass.HIGH,
            authority_scope_schema_id=document_embedding.authority_scope.schema_id,
            authority_scope_digest=document_embedding.authority_scope.digest,
        ),
    )


def _recall_grants(plan) -> tuple[ScopedPermissionGrant, ...]:
    participant = plan.participants[0]
    query_embedding = participant.selection.dependency.query_embedding
    if query_embedding is None:
        raise AssertionError("Recall child dependency did not resolve.")
    return (
        ScopedPermissionGrant(
            caller_plugin_id=participant.binding.caller_plugin_id,
            capability_name=MEMORY_RECALL_CAPABILITY_NAME,
            risk_class=RiskClass.HIGH,
            authority_scope_schema_id=participant.authority_scope.schema_id,
            authority_scope_digest=participant.authority_scope.digest,
        ),
        ScopedPermissionGrant(
            caller_plugin_id=query_embedding.binding.caller_plugin_id,
            capability_name=MODEL_EMBED_CAPABILITY_NAME,
            risk_class=RiskClass.HIGH,
            authority_scope_schema_id=query_embedding.authority_scope.schema_id,
            authority_scope_digest=query_embedding.authority_scope.digest,
        ),
    )


def _record(
    grant: ScopedPermissionGrant,
    scope: Mapping[str, object],
    *,
    status: ScopedPermissionGrantStatus = ScopedPermissionGrantStatus.ACTIVE,
) -> ScopedPermissionGrantRecord:
    revoked = status is ScopedPermissionGrantStatus.REVOKED
    return ScopedPermissionGrantRecord(
        caller_plugin_id=grant.caller_plugin_id,
        capability_name=grant.capability_name,
        risk_class=grant.risk_class,
        authority_scope_schema_id=grant.authority_scope_schema_id,
        authority_scope=scope,
        authority_scope_digest=grant.authority_scope_digest,
        granted_by="test-user",
        granted_at="2026-07-18T00:00:00Z",
        status=status,
        revoked_by="test-user" if revoked else None,
        revoked_at="2026-07-18T00:01:00Z" if revoked else None,
    )


def _grant_from_record(record: ScopedPermissionGrantRecord) -> ScopedPermissionGrant:
    return ScopedPermissionGrant(
        caller_plugin_id=record.caller_plugin_id,
        capability_name=record.capability_name,
        risk_class=record.risk_class,
        authority_scope_schema_id=record.authority_scope_schema_id,
        authority_scope_digest=record.authority_scope_digest,
    )


if __name__ == "__main__":
    unittest.main()
