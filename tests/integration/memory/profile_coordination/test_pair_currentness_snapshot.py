"""Memory pair inspection authenticates custody and refreshes after grant reads."""

from __future__ import annotations

import json
import tempfile
import unittest
from contextlib import ExitStack, closing, contextmanager, nullcontext
from dataclasses import asdict, replace
from pathlib import Path
from unittest.mock import patch

from branespace.app.runtime.plugins.artifact_filesystem import PluginRuntimeArtifactError
from branespace.app.runtime.plugins.artifacts import verify_plugin_runtime_artifact_stage
from branespace.app.services.agents.runs.memory_aware import outer_evidence
from branespace.app.services.agents.runs.sequential.execution.currentness.contracts import (
    SEQUENTIAL_EXECUTION_CURRENT,
    SEQUENTIAL_EXECUTION_CURRENTNESS_DENIED,
    SEQUENTIAL_EXECUTION_CURRENTNESS_UNAVAILABLE,
)
from branespace.app.services.agents.runs.sequential.memory.preparation import (
    currentness as memory_currentness,
)
from branespace.app.services.extensions.management.lifecycle.commands import disable_plugin
from branespace.app.services.extensions.runtime.mounted.observations import (
    RuntimePublicationObservation,
)
from branespace.app.services.memory.operation_authority import authority_checks
from branespace.app.services.memory.operation_authority.authority_checks import (
    _MemoryOperationAuthorityInspectionState,
)
from branespace.app.services.memory.operation_coordination.profiles import (
    pair_currentness as profile_pair_currentness,
)
from branespace.app.services.memory.operation_coordination.profiles.coordination import (
    _PreparedMemoryProfileCoordination,
)
from branespace.app.services.memory.operation_coordination.profiles.failures import (
    _MemoryProfileCoordinationUnavailable,
    _revoke_on_profile_coordination_failure,
)
from branespace.app.services.memory.operation_coordination.profiles.pair_currentness import (
    _MemoryProfileCoordinationCurrentnessPhase,
)
from branespace.data_layer.sqlite.database.manager import connect_database, database_path
from branespace.data_layer.sqlite.governance.permissions.scoped_store import (
    SQLiteScopedPermissionGrantStore,
)
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.kernel.domain.governance.commands import LOCAL_CLI_COMMAND_ORIGIN
from branespace.kernel.domain.models.model_inference import MODEL_INFER_CAPABILITY_NAME
from branespace.kernel.services.permissions.scoped_grants import ScopedPermissionGrantService
from tests.integration.extensions.authorization.costs.portable_driver_calls import (
    PortableDriverCalls,
)
from tests.support.agents.sequential.runtime import sequential_runtime_fixture

_OWNER = "_PreparedMemoryProfileCoordination"
_SNAPSHOT = _OWNER + "__revalidate_snapshot"
_PARTICIPANT = "_ProfileScopedParticipantSeal"


def _pair_storage_type(proof):
    return type(proof._mounted_runtime.loading_result._publication_metadata.storage_provider)


def _replace_staged_bytes(path: Path, content: bytes) -> None:
    mode = path.stat().st_mode & 0o777
    path.chmod(mode | 0o200)
    try:
        path.write_bytes(content)
    finally:
        path.chmod(mode)


class MemoryPairCurrentnessSnapshotTests(unittest.TestCase):
    @contextmanager
    def arranged(self):
        source = (
            "def handle(request, context):\n"
            "    return {'schema_version': 1, 'output': "
            "[{'type': 'text', 'text': request['goal'][0]['text']}]}\n"
        )
        with (
            tempfile.TemporaryDirectory(prefix="branespace-pair-snapshot-") as temporary,
            sequential_runtime_fixture(
                Path(temporary), handler_source=source, memory_mode="bound"
            ) as fixture,
        ):
            assert fixture.memory_owners is not None
            yield fixture.memory_owners.currentness
            self.assertFalse(fixture.model_call_log.exists())
            self.assertTrue(all(not path.exists() for path in fixture.memory_call_logs))

    @staticmethod
    def inspect(proof):
        return proof._pair_seal._inspect_agent_execution_pair_currentness(
            app_home=proof._app_home,
            source_roots=proof._source_roots,
            mounted_runtime=proof._mounted_runtime,
            recall_phase=_MemoryProfileCoordinationCurrentnessPhase.READY,
            observe_phase=_MemoryProfileCoordinationCurrentnessPhase.READY,
        )

    @staticmethod
    def inspect_bound(proof, **storage):
        return proof.inspect_bound_memory_pair_currentness(
            binding=proof._sequential_binding,
            authority_scope=proof._sequential_authority_scope,
            run_id=proof._run_id,
            host_generation_id=proof._host_generation_id,
            **storage,
        )

    def test_pair_joins_its_callers_read_or_writer_without_opening_storage(self):
        with self.arranged() as proof:
            publication = proof._mounted_runtime.loading_result._publication_metadata
            provider = publication.storage_provider
            for readonly in (True, False):
                with (
                    self.subTest(readonly=readonly),
                    provider.phase_session(
                        readonly=readonly,
                        expected_history=publication.history,
                    ) as owner,
                ):
                    operation = owner.admitted_read() if readonly else owner.admitted_transaction()
                    with operation as acquired:
                        session = acquired[0]
                        scope = None if readonly else acquired[1]
                        observed = []
                        finish = RuntimePublicationObservation.finish

                        def finish_without_publication(
                            value, *, publish=True, finish=finish, observed=observed
                        ):
                            self.assertFalse(publish)
                            before = tuple(item._state.cursor for item, _, _ in value._entries)
                            participants = tuple(item for item, _, _ in value._entries)
                            finish(value, publish=publish)
                            self.assertEqual(
                                tuple(item._state.cursor for item in participants), before
                            )
                            observed.append(True)

                        with (
                            patch.object(
                                type(provider),
                                "phase_session",
                                side_effect=AssertionError("nested session"),
                            ),
                            patch.object(
                                type(provider),
                                "session",
                                side_effect=AssertionError("nested session"),
                            ),
                            patch.object(
                                type(provider),
                                "memory_pair_authority_facts",
                                side_effect=AssertionError("independent read"),
                            ),
                            patch.object(
                                RuntimePublicationObservation, "finish", finish_without_publication
                            ),
                        ):
                            self.assertIs(
                                self.inspect_bound(
                                    proof,
                                    storage_session=session,
                                    transaction_scope=scope,
                                ),
                                SEQUENTIAL_EXECUTION_CURRENT,
                            )
                        self.assertEqual(observed, [True])

    def test_pair_consumes_composed_facts_without_acquiring_and_rejects_missing_grants(self):
        with self.arranged() as proof:
            provider = proof._mounted_runtime.loading_result._publication_metadata.storage_provider
            request = proof._capture_pair_authority_request()
            facts = provider.memory_pair_authority_facts(request)
            with (
                patch.object(
                    type(provider), "phase_session", side_effect=AssertionError("nested session")
                ),
                patch.object(
                    type(provider), "session", side_effect=AssertionError("nested session")
                ),
                patch.object(
                    type(provider),
                    "memory_pair_authority_facts",
                    side_effect=AssertionError("independent read"),
                ),
            ):
                for _ in range(3):
                    self.assertIs(
                        self.inspect_bound(proof, authority_facts=facts),
                        SEQUENTIAL_EXECUTION_CURRENT,
                    )
                cursor = facts.cursor
                invalid = (
                    replace(facts, scoped_grants=facts.scoped_grants[:-1]),
                    replace(
                        facts,
                        request=replace(
                            request,
                            runtime_cursors=(
                                replace(
                                    cursor,
                                    sequence=cursor.sequence + 1,
                                ),
                            ),
                        ),
                    ),
                    replace(
                        facts,
                        request=replace(
                            request,
                            runtime_cursors=(
                                replace(
                                    cursor,
                                    event_id="different-event",
                                ),
                            ),
                        ),
                    ),
                )
                for candidate in invalid:
                    with (
                        self.subTest(facts=candidate),
                        self.assertLogs(
                            profile_pair_currentness.logger,
                            level="ERROR",
                        ),
                    ):
                        self.assertIs(
                            self.inspect_bound(proof, authority_facts=candidate),
                            SEQUENTIAL_EXECUTION_CURRENTNESS_UNAVAILABLE,
                        )
                    self.assertIs(
                        self.inspect_bound(proof, authority_facts=facts),
                        SEQUENTIAL_EXECUTION_CURRENT,
                    )

    def test_pair_composed_facts_observe_normal_grant_revocation(self):
        with self.arranged() as proof:
            provider = proof._mounted_runtime.loading_result._publication_metadata.storage_provider
            request = proof._capture_pair_authority_request()
            grant = request.scoped_grants[0]
            with provider.session() as session:
                result = ScopedPermissionGrantService(
                    grants=session.scoped_permissions,
                    events=session.events,
                    transactions=session,
                ).revoke(**asdict(grant), actor_id="fixture.operator")
            self.assertTrue(result.grant_found)
            facts = provider.memory_pair_authority_facts(request)
            with patch.object(
                type(provider),
                "memory_pair_authority_facts",
                side_effect=AssertionError("independent read"),
            ):
                self.assertIs(
                    self.inspect_bound(proof, authority_facts=facts),
                    SEQUENTIAL_EXECUTION_CURRENTNESS_DENIED,
                )

    def test_pair_observes_uncommitted_revocation_without_poisoning_after_rollback(self):
        with self.arranged() as proof:
            publication = proof._mounted_runtime.loading_result._publication_metadata
            provider = publication.storage_provider
            grant, _ = authority_checks._memory_plan_grant_expectations(proof._recall_plan)[0]

            class RollbackFixture(Exception):
                pass

            with (
                self.assertRaises(RollbackFixture),
                provider.phase_session(
                    expected_history=publication.history,
                ) as owner,
                owner.admitted_transaction() as (session, scope, _),
            ):
                service = ScopedPermissionGrantService(
                    grants=session.scoped_permissions,
                    events=session.events,
                    transactions=session.transactions,
                )
                service.revoke_in_current_transaction(scope=scope, **asdict(grant), actor_id=None)
                self.assertIs(
                    self.inspect_bound(
                        proof,
                        storage_session=session,
                        transaction_scope=scope,
                    ),
                    SEQUENTIAL_EXECUTION_CURRENTNESS_DENIED,
                )
                raise RollbackFixture
            self.assertIs(self.inspect_bound(proof), SEQUENTIAL_EXECUTION_CURRENT)

    def test_pair_rejects_missing_writer_scope_and_retired_session(self):
        with self.arranged() as proof:
            publication = proof._mounted_runtime.loading_result._publication_metadata
            with (
                publication.storage_provider.phase_session(
                    expected_history=publication.history
                ) as owner,
                owner.admitted_transaction() as (session, scope, _),
                self.assertLogs(profile_pair_currentness.logger, level="ERROR"),
            ):
                self.assertIs(
                    self.inspect_bound(proof, storage_session=session),
                    SEQUENTIAL_EXECUTION_CURRENTNESS_UNAVAILABLE,
                )
            with self.assertLogs(profile_pair_currentness.logger, level="ERROR"):
                self.assertIs(
                    self.inspect_bound(proof, storage_session=session, transaction_scope=scope),
                    SEQUENTIAL_EXECUTION_CURRENTNESS_UNAVAILABLE,
                )

    def test_cold_and_retained_plan_reads_agree_after_each_real_grant_revocation(self):
        with (
            self.arranged() as proof,
            closing(connect_database(database_path(proof._app_home))) as connection,
        ):
            service = ScopedPermissionGrantService(
                grants=SQLiteScopedPermissionGrantStore(connection),
                events=SQLiteEventStore(connection),
                transactions=SQLiteUnitOfWork(connection),
            )
            capabilities = []
            for plan in (proof._recall_plan, proof._observe_plan):
                snapshot = proof._execution_identity._snapshot_for_plan(plan)
                self.assertIsNotNone(snapshot)
                expectations = snapshot._expectations()
                self.assertEqual(
                    expectations, authority_checks._memory_plan_grant_expectations(plan)
                )

                def inspect(retained, *, snapshot=snapshot, plan=plan):
                    return authority_checks._inspect_memory_plan_snapshot_authority(
                        app_home=proof._app_home,
                        snapshot=snapshot if retained else None,
                        plan=plan,
                    )

                for grant, scope in expectations:
                    capabilities.append(grant.capability_name)
                    grant_fields = {
                        "caller_plugin_id": grant.caller_plugin_id,
                        "capability_name": grant.capability_name,
                        "risk_class": grant.risk_class,
                        "authority_scope_schema_id": grant.authority_scope_schema_id,
                        "authority_scope_digest": grant.authority_scope_digest,
                        "actor_id": None,
                    }
                    with (
                        self.subTest(lane=type(plan).__name__, grant=grant.capability_name),
                        patch.object(
                            authority_checks,
                            "_read_scoped_permission_grant_snapshot",
                            wraps=authority_checks._read_scoped_permission_grant_snapshot,
                        ) as reads,
                    ):
                        self.assertEqual(
                            (inspect(False), inspect(True)),
                            (_MemoryOperationAuthorityInspectionState.READY,) * 2,
                        )
                        revoked = service.revoke(**grant_fields)
                        self.assertTrue(revoked.grant_found)
                        self.assertFalse(revoked.already_revoked)
                        self.assertEqual(
                            (inspect(False), inspect(True)),
                            (_MemoryOperationAuthorityInspectionState.DENIED,) * 2,
                        )
                        self.assertEqual(reads.call_count, 4)
                        self.assertTrue(
                            all(
                                call.kwargs["grants"]
                                == tuple(expected for expected, _ in expectations)
                                for call in reads.call_args_list
                            )
                        )
                        service.grant(**grant_fields, authority_scope=scope)
            self.assertIn(MODEL_INFER_CAPABILITY_NAME, capabilities)

    def test_sealed_execution_join_reuses_full_pair_proof_and_rejects_replacements(self):
        with self.arranged() as proof:
            with (
                patch.object(
                    memory_currentness,
                    "_require_exact_execution_pair",
                    side_effect=AssertionError("execution join reconstructed"),
                ),
                patch.object(
                    outer_evidence,
                    "_source_evidence",
                    side_effect=AssertionError("outer source reconstructed"),
                ),
            ):
                self.assertIs(self.inspect_bound(proof), SEQUENTIAL_EXECUTION_CURRENT)
            for name in (
                "_recall_plan",
                "_observe_plan",
                "_sequential_binding",
                "_sequential_authority_scope",
            ):
                original = getattr(proof, name)
                try:
                    setattr(proof, name, replace(original))
                    with self.subTest(field=name):
                        self.assertIs(
                            self.inspect_bound(proof), SEQUENTIAL_EXECUTION_CURRENTNESS_UNAVAILABLE
                        )
                finally:
                    setattr(proof, name, original)
            self.assertIs(self.inspect_bound(proof), SEQUENTIAL_EXECUTION_CURRENT)

    def test_static_validation_mutation_is_rejected_before_authority_or_effects(self):
        with self.arranged() as proof:
            owner = proof._recall_owner
            capsule = getattr(owner, _OWNER + "__capsule")
            participant = getattr(owner, _OWNER + "__participant_seals")[0]
            field = _PARTICIPANT + "__state"
            original = type(capsule)._validate_static_custody
            before = getattr(participant, field)

            def mutate(current):
                original(current)
                if current is capsule:
                    setattr(participant, field, "revoked")

            try:
                with (
                    patch.object(type(capsule), "_validate_static_custody", mutate),
                    patch.object(_pair_storage_type(proof), "memory_pair_authority_facts") as read,
                    self.assertLogs(profile_pair_currentness.logger, level="ERROR"),
                ):
                    self.assertIs(
                        self.inspect(proof), _MemoryOperationAuthorityInspectionState.UNAVAILABLE
                    )
                    read.assert_not_called()
            finally:
                setattr(participant, field, before)

    def test_static_plan_poisoning_never_dispatches_foreign_properties(self):
        touched = []

        class ForeignSelection:
            @property
            def provider_id(self):
                touched.append("selection")
                raise AssertionError("foreign selection read")

        class ForeignParticipants:
            def __len__(self):
                touched.append("participants")
                raise AssertionError("foreign participants read")

        for kind in ("selection", "participants"):
            with self.subTest(kind=kind), self.arranged() as proof:
                plan = proof._recall_plan
                target, field, replacement = (
                    (plan.participants[0], "selection", ForeignSelection())
                    if kind == "selection"
                    else (plan, "participants", ForeignParticipants())
                )
                before = getattr(target, field)
                try:
                    object.__setattr__(target, field, replacement)
                    with (
                        patch.object(
                            _pair_storage_type(proof), "memory_pair_authority_facts"
                        ) as read,
                    ):
                        owner = proof._recall_owner
                        capsule = getattr(owner, _OWNER + "__capsule")
                        # Original semantic input is detached after publication;
                        # the participant tuple itself remains exact custody.
                        expected = (
                            self.assertRaises(RuntimeError)
                            if kind == "participants"
                            else nullcontext()
                        )
                        with expected:
                            capsule._validate_finalized_profile_caller(
                                final_plan=plan,
                                execution_identity=proof._execution_identity,
                                caller_seal=getattr(owner, _OWNER + "__caller_seal"),
                                participant_seals=getattr(owner, _OWNER + "__participant_seals"),
                            )
                        read.assert_not_called()
                finally:
                    object.__setattr__(target, field, before)
                self.assertEqual(touched, [])

    def test_pair_currentness_acquires_one_complete_grant_snapshot(self):
        with self.arranged() as proof:
            provider = _pair_storage_type(proof)
            meter = PortableDriverCalls(root=Path(__file__).resolve().parents[4])
            with (
                meter.enabled(),
                meter.measure("pair.currentness"),
                patch.object(
                    provider,
                    "memory_pair_authority_facts",
                    autospec=True,
                    side_effect=provider.memory_pair_authority_facts,
                ) as read,
            ):
                self.assertIs(self.inspect(proof), _MemoryOperationAuthorityInspectionState.READY)
            read.assert_called_once()
            self.assertLessEqual(
                meter.report()["windows"]["pair.currentness"]["product"]["execute"], 7
            )
            request = read.call_args.args[1]
            expected = tuple(
                grant
                for plan in (proof._recall_plan, proof._observe_plan)
                for grant, _ in authority_checks._memory_plan_grant_expectations(plan)
            )
            self.assertEqual(set(request.scoped_grants), set(expected))
            self.assertEqual(len(request.runtime_cursors), 1)

    def test_both_lanes_validate_one_observation_with_custody_checked_on_both_sides(self):
        with self.arranged() as proof:
            events = []
            capsules = tuple(
                getattr(owner, _OWNER + "__capsule")
                for owner in (proof._recall_owner, proof._observe_owner)
            )
            refresh = type(capsules[0])._validate_runtime_currentness
            original_custody = _PreparedMemoryProfileCoordination._profile_pair_phase_custody
            provider = _pair_storage_type(proof)
            acquire = provider.memory_pair_authority_facts

            def runtime(
                current,
                *,
                runtime_observation=None,
                storage_session=None,
                settings_observation=None,
            ):
                self.assertIsNotNone(runtime_observation)
                self.assertIsNone(storage_session)
                events.append("recall" if current is capsules[0] else "observe")
                return refresh(
                    current,
                    runtime_observation=runtime_observation,
                    storage_session=storage_session,
                    settings_observation=settings_observation,
                )

            def custody(owner, **kwargs):
                events.append(
                    "recall custody" if owner is proof._recall_owner else "observe custody"
                )
                return original_custody(owner, **kwargs)

            def read(selected, request):
                events.append("pair authority")
                return acquire(selected, request)

            with (
                patch.object(type(capsules[0]), "_validate_runtime_currentness", runtime),
                patch.object(
                    _PreparedMemoryProfileCoordination, "_profile_pair_phase_custody", custody
                ),
                patch.object(provider, "memory_pair_authority_facts", read),
            ):
                for _ in range(2):
                    events.clear()
                    self.assertIs(
                        self.inspect(proof), _MemoryOperationAuthorityInspectionState.READY
                    )
                    self.assertEqual(
                        events,
                        [
                            "recall custody",
                            "observe custody",
                            "pair authority",
                            "recall",
                            "observe",
                            "recall custody",
                            "observe custody",
                        ],
                    )

    def test_runtime_callback_mutation_is_rejected_for_either_lane(self):
        for lane in ("_recall_owner", "_observe_owner"):
            with self.arranged() as proof:
                owner = getattr(proof, lane)
                capsule = getattr(owner, _OWNER + "__capsule")
                participant = getattr(owner, _OWNER + "__participant_seals")[0]
                field = _PARTICIPANT + "__state"
                before = getattr(participant, field)
                original = type(capsule)._validate_runtime_currentness
                visited = []

                def runtime_check(
                    current,
                    *,
                    original=original,
                    capsule=capsule,
                    visited=visited,
                    participant=participant,
                    field=field,
                    **kwargs,
                ):
                    original(current, **kwargs)
                    if current is capsule:
                        visited.append(True)
                        setattr(participant, field, "revoked")

                try:
                    with (
                        self.subTest(lane=type(owner).__name__),
                        patch.object(type(capsule), "_validate_runtime_currentness", runtime_check),
                        self.assertLogs(profile_pair_currentness.logger, level="ERROR"),
                    ):
                        self.assertIs(
                            self.inspect(proof),
                            _MemoryOperationAuthorityInspectionState.UNAVAILABLE,
                        )
                    self.assertEqual(visited, [True])
                finally:
                    setattr(participant, field, before)

    def test_final_pair_custody_fence_rejects_changes_after_full_validation(self):
        with self.arranged() as proof:
            for target in (proof._recall_owner, proof._observe_owner):
                capsule = getattr(target, _OWNER + "__capsule")
                original = type(capsule)._validate_runtime_currentness
                for field in ("pair_identity", "capsule"):
                    name = _OWNER + "__" + field
                    before = getattr(target, name)
                    visited = []

                    def refresh(
                        current,
                        *,
                        target=target,
                        capsule=capsule,
                        visited=visited,
                        name=name,
                        original=original,
                        **kwargs,
                    ):
                        original(current, **kwargs)
                        if current is capsule:
                            visited.append(True)
                            setattr(target, name, object())

                    try:
                        with (
                            self.subTest(lane=type(target).__name__, field=field),
                            patch.object(type(capsule), "_validate_runtime_currentness", refresh),
                            self.assertLogs(profile_pair_currentness.logger, level="ERROR"),
                        ):
                            self.assertIs(
                                self.inspect(proof),
                                _MemoryOperationAuthorityInspectionState.UNAVAILABLE,
                            )
                        self.assertEqual(visited, [True])
                    finally:
                        setattr(target, name, before)
                    self.assertIs(
                        self.inspect(proof), _MemoryOperationAuthorityInspectionState.READY
                    )

    def test_real_grant_reads_recheck_publication_and_authority_but_retain_loaded_bytes(self):
        for mutation in (
            "source",
            "stage",
            "revocation",
            "phase",
            "denied_source",
            "publication_before_read",
            "publication_after_read",
        ):
            with self.subTest(mutation=mutation), self.arranged() as proof, ExitStack() as cleanup:
                if mutation == "stage":
                    activation = proof._recall_plan.participants[0].provider_activation
                    stage = verify_plugin_runtime_artifact_stage(
                        app_home=proof._app_home,
                        plugin_id=activation.plugin_id,
                        runtime_artifact_revision=activation.runtime_artifact_revision,
                    )
                    target = stage.root_path / stage.artifacts[0].path
                else:
                    target = proof._source_roots[0] / "memory_plan_provider_1" / "plugin.json"
                original = _pair_storage_type(proof).memory_pair_authority_facts
                calls = []

                def read_then_mutate(
                    *args,
                    _original=original,
                    _mutation=mutation,
                    _proof=proof,
                    _target=target,
                    _cleanup=cleanup,
                    _calls=calls,
                    **kwargs,
                ):
                    def publish():
                        disable_plugin(
                            home=_proof._app_home,
                            plugin_id=_proof._recall_plan.participants[
                                0
                            ].provider_activation.plugin_id,
                            plugin_source_roots=_proof._source_roots,
                            command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                        )

                    if _mutation == "publication_before_read":
                        publish()
                    records = _original(*args, **kwargs)
                    _calls.append(True)
                    if len(_calls) != 1:
                        return records
                    if _mutation in {"source", "denied_source", "stage"}:
                        before = _target.read_bytes()
                        if _mutation == "stage":
                            _cleanup.callback(_replace_staged_bytes, _target, before)
                            _replace_staged_bytes(
                                _target, before + b"\n# changed during grant read\n"
                            )
                        else:
                            _cleanup.callback(_target.write_bytes, before)
                            value = json.loads(before)
                            value["version"] = "9.9.9"
                            _target.write_text(json.dumps(value))
                    elif _mutation == "revocation":
                        _proof._recall_owner._revoke()
                    elif _mutation == "publication_after_read":
                        publish()
                    elif _mutation == "publication_before_read":
                        pass
                    else:
                        field = _OWNER + "__state"
                        before = getattr(_proof._recall_owner, field)
                        _cleanup.callback(setattr, _proof._recall_owner, field, before)
                        setattr(_proof._recall_owner, field, "claimed")
                    if _mutation == "denied_source":
                        return replace(
                            records,
                            scoped_grants=tuple(
                                replace(value, record=None, event_revision=None)
                                for value in records.scoped_grants
                            ),
                        )
                    return records

                expected = {
                    "source": _MemoryOperationAuthorityInspectionState.READY,
                    "denied_source": _MemoryOperationAuthorityInspectionState.DENIED,
                    "publication_after_read": _MemoryOperationAuthorityInspectionState.READY,
                }.get(mutation, _MemoryOperationAuthorityInspectionState.UNAVAILABLE)
                with (
                    patch.object(
                        _pair_storage_type(proof), "memory_pair_authority_facts", read_then_mutate
                    ),
                    (
                        self.assertLogs(profile_pair_currentness.logger, level="ERROR")
                        if expected is _MemoryOperationAuthorityInspectionState.UNAVAILABLE
                        else self.assertNoLogs(profile_pair_currentness.logger, level="ERROR")
                    ),
                ):
                    self.assertIs(self.inspect(proof), expected)
                if mutation == "publication_after_read":
                    # Pure validators share the completed read's observation point.
                    # That observation cannot authorize the next operation.
                    with self.assertLogs(profile_pair_currentness.logger, level="ERROR"):
                        self.assertIs(
                            self.inspect(proof),
                            _MemoryOperationAuthorityInspectionState.UNAVAILABLE,
                        )
                if mutation == "stage":
                    # A modified immutable stage also remains invalid for the
                    # unchanged pinned-byte verification at a new load.
                    with self.assertRaises(PluginRuntimeArtifactError):
                        verify_plugin_runtime_artifact_stage(
                            app_home=proof._app_home,
                            plugin_id=activation.plugin_id,
                            runtime_artifact_revision=activation.runtime_artifact_revision,
                        )
                self.assertTrue(calls)

    def test_entry_custody_rejection_precedes_grant_reads(self):
        with self.arranged() as proof:
            owner = proof._recall_owner
            for field, replacement in (("__state", "claimed"), ("__capsule", object())):
                name = _OWNER + field
                before = getattr(owner, name)
                setattr(owner, name, replacement)
                try:
                    with (
                        self.subTest(field=field),
                        patch.object(
                            _pair_storage_type(proof), "memory_pair_authority_facts"
                        ) as read,
                        self.assertLogs(profile_pair_currentness.logger, level="ERROR"),
                    ):
                        self.assertIs(
                            self.inspect(proof),
                            _MemoryOperationAuthorityInspectionState.UNAVAILABLE,
                        )
                        read.assert_not_called()
                finally:
                    setattr(owner, name, before)

    def test_restoring_corrupt_capsule_does_not_restore_live_authority(self):
        with self.arranged() as proof:
            capsule = getattr(proof._recall_owner, _OWNER + "__capsule")
            field = "_VolatileMemoryProfilePlanCoordinationCapsule__runtime"
            before = getattr(capsule, field)
            setattr(capsule, field, object())
            try:
                with (
                    patch.object(_pair_storage_type(proof), "memory_pair_authority_facts") as read,
                    self.assertLogs(profile_pair_currentness.logger, level="ERROR"),
                ):
                    self.assertIs(
                        self.inspect(proof), _MemoryOperationAuthorityInspectionState.UNAVAILABLE
                    )
                    read.assert_not_called()
            finally:
                setattr(capsule, field, before)
            self.assertEqual(
                capsule._VolatileMemoryProfilePlanCoordinationCapsule__state,
                "revoked",
            )
            with self.assertLogs(profile_pair_currentness.logger, level="ERROR"):
                self.assertIs(
                    self.inspect(proof), _MemoryOperationAuthorityInspectionState.UNAVAILABLE
                )

    def test_observe_refresh_cannot_change_recall_custody_unnoticed(self):
        with self.arranged() as proof:
            capsules = tuple(
                getattr(owner, _OWNER + "__capsule")
                for owner in (proof._recall_owner, proof._observe_owner)
            )
            original = type(capsules[0])._validate_runtime_currentness
            name = _OWNER + "__pair_identity"
            before = getattr(proof._recall_owner, name)
            calls = []

            def refresh(current, **kwargs):
                original(current, **kwargs)
                calls.append(current)
                if current is capsules[1]:
                    setattr(proof._recall_owner, name, object())

            try:
                with (
                    patch.object(type(capsules[0]), "_validate_runtime_currentness", refresh),
                    self.assertLogs(profile_pair_currentness.logger, level="ERROR"),
                ):
                    self.assertIs(
                        self.inspect(proof), _MemoryOperationAuthorityInspectionState.UNAVAILABLE
                    )
                self.assertEqual(calls, list(capsules))
            finally:
                setattr(proof._recall_owner, name, before)

    def test_replaced_owner_plan_fails_before_runtime_refresh(self):
        for lane in ("_recall_owner", "_observe_owner"):
            with self.subTest(lane=lane), self.arranged() as proof:
                owner = getattr(proof, lane)
                capsule = getattr(owner, _OWNER + "__capsule")
                name = _OWNER + "__plan"
                original = getattr(owner, name)
                try:
                    setattr(owner, name, replace(original))
                    with patch.object(type(capsule), "_validate_runtime_currentness") as refresh:
                        with self.assertRaises(_MemoryProfileCoordinationUnavailable):
                            owner._revalidate_ready()
                        refresh.assert_not_called()
                    self.assertEqual(getattr(owner, _OWNER + "__state"), "revoked")
                finally:
                    setattr(owner, name, original)

    def test_foreign_capsule_cannot_replace_the_complete_caller_proof(self):
        with self.arranged() as proof:
            owner = proof._recall_owner
            field = _OWNER + "__capsule"
            before = getattr(owner, field)
            touched = []

            class ForeignCapsule:
                def _revalidate_prepared_profile_coordination_execution_identity(self, **values):
                    touched.append("foreign validation")

            try:
                setattr(owner, field, ForeignCapsule())
                with self.assertRaises(_MemoryProfileCoordinationUnavailable):
                    owner._revalidate_ready()
                self.assertEqual(touched, [])
                self.assertEqual(getattr(owner, _OWNER + "__state"), "revoked")
            finally:
                setattr(owner, field, before)

    def test_capsule_plan_join_is_checked_after_runtime_and_snapshot_return(self):
        for seam in ("_validate_runtime_currentness", "_revalidate_profile_coordination_snapshot"):
            with self.subTest(seam=seam), self.arranged() as proof:
                owner = proof._recall_owner
                capsule = getattr(owner, _OWNER + "__capsule")
                name = "_VolatileMemoryProfilePlanCoordinationCapsule__final_plan"
                before = getattr(capsule, name)
                original = getattr(type(capsule), seam)
                calls = []

                def mutate(
                    current,
                    *,
                    original=original,
                    capsule=capsule,
                    calls=calls,
                    name=name,
                    before=before,
                    **kwargs,
                ):
                    original(current, **kwargs)
                    if current is capsule:
                        calls.append(True)
                        setattr(current, name, replace(before))

                try:
                    with (
                        patch.object(type(capsule), seam, mutate),
                        self.assertRaises(_MemoryProfileCoordinationUnavailable),
                    ):
                        owner._revalidate_ready()
                    self.assertEqual(calls, [True])
                    self.assertEqual(getattr(owner, _OWNER + "__state"), "revoked")
                finally:
                    setattr(capsule, name, before)

    def test_pair_plan_identity_is_checked_after_currentness_returns(self):
        with self.arranged() as proof:
            identity = proof._execution_identity
            name = "_MemoryProfileCallerExecutionIdentity__recall_plan"
            before = getattr(identity, name)
            original = type(identity)._revalidate_currentness

            def mutate(current, **kwargs):
                original(current, **kwargs)
                if current is identity:
                    setattr(current, name, replace(before))

            try:
                with (
                    patch.object(type(identity), "_revalidate_currentness", mutate),
                    self.assertRaises(RuntimeError),
                ):
                    identity._revalidate_pair(
                        recall_plan=proof._recall_plan, observe_plan=proof._observe_plan
                    )
            finally:
                setattr(identity, name, before)

    def test_failure_guard_revokes_before_preserving_or_sanitizing_exception(self):
        events = []

        class Owner:
            def _revoke(self):
                events.append("revoked")

        owner = Owner()
        for error in (
            _MemoryProfileCoordinationUnavailable("known host failure"),
            ValueError("private provider details"),
            KeyboardInterrupt(),
        ):
            with self.subTest(error=type(error).__name__):
                events.clear()
                try:
                    with _revoke_on_profile_coordination_failure(owner):
                        events.append("body")
                        raise error
                except BaseException as raised:
                    events.append("caught")
                    if type(error) is ValueError:
                        self.assertIs(type(raised), _MemoryProfileCoordinationUnavailable)
                        self.assertEqual(str(raised), "Memory profile coordination unavailable.")
                        self.assertIsNone(raised.__cause__)
                        self.assertTrue(raised.__suppress_context__)
                    else:
                        self.assertIs(raised, error)
                else:
                    self.fail("failure was suppressed")
                self.assertEqual(events, ["body", "revoked", "caught"])

        events.clear()
        with _revoke_on_profile_coordination_failure(owner):
            events.append("success")
        self.assertEqual(events, ["success"])

        replacement = RuntimeError("revocation failed")

        def fail_revoke():
            raise replacement

        with (
            self.assertRaises(RuntimeError) as caught,
            _revoke_on_profile_coordination_failure(owner),
        ):
            # Resolve revocation at failure time, as the former inline guard did.
            owner._revoke = fail_revoke
            raise ValueError("original failure")
        self.assertIs(caught.exception, replacement)
