from __future__ import annotations

from dataclasses import replace
from threading import Barrier, Thread
from unittest.mock import patch

import branespace.app.services.memory.operation_authority.caller_operations as caller_operations
from branespace.app.services.memory.operation_authority.caller_evidence import (
    _MemoryProfileScopedCallerUnavailable,
)
from branespace.app.services.memory.operation_authority.caller_operations import (
    _finalize_memory_profile_scoped_callers,
    _finalize_memory_recall_profile_caller,
)
from branespace.app.services.memory.operation_authority.caller_owners import (
    _FinalizedMemoryObserveCallerSeal,
    _FinalizedMemoryRecallCallerSeal,
)
from tests.support.memory.profiles.profile_scoped_callers import (
    _admit_observe,
    _admit_recall,
    _begin_recall,
    _observe_begin_arguments,
    _outer_binding,
    _total_memory_provider_calls,
)

from .profile_scoped_caller_evidence_support import _OTHER_REQUIREMENT_DIGEST, _UNAVAILABLE


class MemoryProfileScopedCallerEvidenceFinalizationCases:
    def test_finalization_binds_dense_ordered_plans_to_same_outer_objects(self) -> None:
        fixture = self.fixture
        recall_seal, observe_seal = _finalize_memory_profile_scoped_callers(
            recall_claim=_admit_recall(fixture)[0],
            observe_claim=_admit_observe(fixture)[0],
            binding=fixture.binding,
            authority_scope=fixture.authority_scope,
            recall_plan=fixture.recall_plan,
            observe_plan=fixture.observe_plan,
        )

        self.assertIs(type(recall_seal), _FinalizedMemoryRecallCallerSeal)
        self.assertIs(type(observe_seal), _FinalizedMemoryObserveCallerSeal)
        recall_participants = recall_seal._ordered_participant_seals()
        observe_participants = observe_seal._ordered_participant_seals()
        self.assertEqual(len(recall_participants), 2)
        self.assertEqual(len(observe_participants), 2)
        for seal, participant in zip(
            recall_participants,
            fixture.recall_plan.participants,
            strict=True,
        ):
            seal._revalidate_owner_and_participant_structure(
                caller_seal=recall_seal,
                participant=participant,
            )
        for seal, participant in zip(
            observe_participants,
            fixture.observe_plan.participants,
            strict=True,
        ):
            seal._revalidate_owner_and_participant_structure(
                caller_seal=observe_seal,
                participant=participant,
            )
        self.assertEqual(_total_memory_provider_calls(fixture), 0)

    def test_finalization_rejects_mismatched_plan_selection_and_outer_requirement(self) -> None:
        fixture = self.fixture
        wrong_dependency = replace(
            fixture.recall_prebinding[0],
            dependency_id="fixture.memory.dependencies.wrong.v1",
        )
        selections = (wrong_dependency, fixture.recall_prebinding[1])
        claim = _begin_recall(fixture, selections=selections)
        lease = claim._begin_plan_admission(selections=selections)
        lease._bind_caller_activation(caller_activation=fixture.agent_activation)
        for selection in selections:
            lease._claim_selection_once(selection=selection)
        with self.assertRaisesRegex(
            _MemoryProfileScopedCallerUnavailable,
            f"^{_UNAVAILABLE}$",
        ):
            lease._complete(plan=fixture.recall_plan)
        with self.assertRaises(_MemoryProfileScopedCallerUnavailable):
            claim._revalidate_construction_evidence(
                outer_prebinding=fixture.outer_prebinding,
                selections=selections,
            )

        wrong_binding, wrong_scope = _outer_binding(
            fixture,
            recall_plan=fixture.recall_plan,
            observe_plan=fixture.observe_plan,
            runtime_requirement_digest=_OTHER_REQUIREMENT_DIGEST,
        )
        with self.assertRaisesRegex(
            _MemoryProfileScopedCallerUnavailable,
            f"^{_UNAVAILABLE}$",
        ):
            _finalize_memory_recall_profile_caller(
                claim=_admit_recall(fixture)[0],
                binding=wrong_binding,
                authority_scope=wrong_scope,
                plan=fixture.recall_plan,
            )

    def test_joint_finalization_racing_revocation_revokes_both_lanes(self) -> None:
        fixture = self.fixture
        recall_claim = _admit_recall(fixture)[0]
        observe_claim = _admit_observe(fixture)[0]
        barrier = Barrier(2, timeout=10)
        results: list[
            tuple[_FinalizedMemoryRecallCallerSeal, _FinalizedMemoryObserveCallerSeal]
        ] = []
        errors: list[BaseException] = []
        captured_observe_seals: list[_FinalizedMemoryObserveCallerSeal] = []
        validate_final_plan = caller_operations._validate_final_plan
        finalize_observe = caller_operations._finalize_memory_observe_profile_caller

        def pause_observe_validation(**arguments: object) -> None:
            if arguments["plan"] is fixture.observe_plan:
                barrier.wait()
                barrier.wait()
            validate_final_plan(**arguments)  # type: ignore[arg-type]

        def capture_observe_seal(**arguments: object) -> _FinalizedMemoryObserveCallerSeal:
            seal = finalize_observe(**arguments)  # type: ignore[arg-type]
            captured_observe_seals.append(seal)
            return seal

        def finalize_in_thread() -> None:
            try:
                results.append(
                    _finalize_memory_profile_scoped_callers(
                        recall_claim=recall_claim,
                        observe_claim=observe_claim,
                        binding=fixture.binding,
                        authority_scope=fixture.authority_scope,
                        recall_plan=fixture.recall_plan,
                        observe_plan=fixture.observe_plan,
                    )
                )
            except BaseException as error:
                errors.append(error)

        thread = Thread(target=finalize_in_thread, daemon=True)
        with (
            patch.object(
                caller_operations,
                "_validate_final_plan",
                side_effect=pause_observe_validation,
            ),
            patch.object(
                caller_operations,
                "_finalize_memory_observe_profile_caller",
                side_effect=capture_observe_seal,
            ),
        ):
            thread.start()
            barrier.wait()
            recall_claim._revoke()
            barrier.wait()
            thread.join(timeout=10)

        self.assertFalse(thread.is_alive())
        self.assertEqual(results, [])
        self.assertEqual(len(errors), 1)
        self.assertIs(type(errors[0]), _MemoryProfileScopedCallerUnavailable)
        self.assertEqual(len(captured_observe_seals), 1)
        with self.assertRaises(_MemoryProfileScopedCallerUnavailable):
            captured_observe_seals[0]._revalidate_caller_and_seal_structure(
                binding=fixture.binding,
                authority_scope=fixture.authority_scope,
                plan=fixture.observe_plan,
            )
        with self.assertRaises(_MemoryProfileScopedCallerUnavailable):
            observe_claim._revalidate_construction_evidence(**_observe_begin_arguments(fixture))
