from __future__ import annotations

from tests.integration.memory.profile_routing.profile_scoped_caller_evidence_support import (
    _OTHER_REQUIREMENT_DIGEST,
    _UNAVAILABLE,
    Barrier,
    PreparedMemoryObservePlan,
    PreparedMemoryRecallPlan,
    Thread,
    _admit_observe,
    _admit_recall,
    _begin_memory_observe_profile_caller_construction,
    _begin_memory_recall_profile_caller_construction,
    _begin_recall,
    _finalize_memory_profile_scoped_callers,
    _finalize_memory_recall_profile_caller,
    _FinalizedMemoryObserveCallerSeal,
    _FinalizedMemoryRecallCallerSeal,
    _MemoryProfileScopedCallerUnavailable,
    _new_outer_prebinding,
    _observe_begin_arguments,
    _outer_binding,
    _recall_begin_arguments,
    _total_memory_provider_calls,
    caller_operations,
    patch,
    replace,
)


class MemoryProfileScopedCallerEvidenceFinalizationCases:
    def test_finalization_requires_the_exact_admitted_plan_object(self) -> None:
        fixture = self.fixture
        claim = _admit_recall(fixture)[0]
        replacement = PreparedMemoryRecallPlan(
            caller_activation=fixture.recall_plan.caller_activation,
            participants=fixture.recall_plan.participants,
        )
        with self.assertRaisesRegex(
            _MemoryProfileScopedCallerUnavailable,
            f"^{_UNAVAILABLE}$",
        ):
            _finalize_memory_recall_profile_caller(
                claim=claim,
                binding=fixture.binding,
                authority_scope=fixture.authority_scope,
                plan=replacement,
            )
        with self.assertRaises(_MemoryProfileScopedCallerUnavailable):
            _finalize_memory_recall_profile_caller(
                claim=claim,
                binding=fixture.binding,
                authority_scope=fixture.authority_scope,
                plan=fixture.recall_plan,
            )

    def test_zero_lane_claims_and_final_seals_are_valid_and_empty(self) -> None:
        fixture = self.fixture
        zero_recall = PreparedMemoryRecallPlan(
            caller_activation=fixture.agent_activation,
            participants=(),
        )
        zero_observe = PreparedMemoryObservePlan(
            caller_activation=fixture.agent_activation,
            participants=(),
        )
        binding, authority = _outer_binding(
            fixture,
            recall_plan=zero_recall,
            observe_plan=zero_observe,
        )

        recall_seal, observe_seal = _finalize_memory_profile_scoped_callers(
            recall_claim=_admit_recall(fixture, selections=(), plan=zero_recall)[0],
            observe_claim=_admit_observe(fixture, selections=(), plan=zero_observe)[0],
            binding=binding,
            authority_scope=authority,
            recall_plan=zero_recall,
            observe_plan=zero_observe,
        )

        self.assertEqual(recall_seal._ordered_participant_seals(), ())
        self.assertEqual(observe_seal._ordered_participant_seals(), ())
        recall_seal._revalidate_caller_and_seal_structure(
            binding=binding,
            authority_scope=authority,
            plan=zero_recall,
        )
        observe_seal._revalidate_caller_and_seal_structure(
            binding=binding,
            authority_scope=authority,
            plan=zero_observe,
        )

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

    def test_joint_finalization_rejects_cross_sibling_complete_outer_states(self) -> None:
        fixture = self.fixture
        zero_observe = PreparedMemoryObservePlan(
            caller_activation=fixture.agent_activation,
            participants=(),
        )
        other_binding, other_authority = _outer_binding(
            fixture,
            recall_plan=fixture.recall_plan,
            observe_plan=zero_observe,
        )
        self.assertNotEqual(other_binding, fixture.binding)
        self.assertNotEqual(other_authority, fixture.authority_scope)

        recall_claim = _admit_recall(fixture)[0]
        observe_claim = _admit_observe(fixture, selections=(), plan=zero_observe)[0]
        captured_recall_seals: list[_FinalizedMemoryRecallCallerSeal] = []
        finalize_recall = caller_operations._finalize_memory_recall_profile_caller

        def capture_recall_seal(**arguments: object) -> _FinalizedMemoryRecallCallerSeal:
            seal = finalize_recall(**arguments)  # type: ignore[arg-type]
            captured_recall_seals.append(seal)
            return seal

        with (
            patch.object(
                caller_operations,
                "_finalize_memory_recall_profile_caller",
                side_effect=capture_recall_seal,
            ),
            self.assertRaisesRegex(
                _MemoryProfileScopedCallerUnavailable,
                f"^{_UNAVAILABLE}$",
            ),
        ):
            _finalize_memory_profile_scoped_callers(
                recall_claim=recall_claim,
                observe_claim=observe_claim,
                binding=fixture.binding,
                authority_scope=fixture.authority_scope,
                recall_plan=fixture.recall_plan,
                observe_plan=zero_observe,
            )

        self.assertEqual(len(captured_recall_seals), 1)
        with self.assertRaises(_MemoryProfileScopedCallerUnavailable):
            captured_recall_seals[0]._revalidate_caller_and_seal_structure(
                binding=fixture.binding,
                authority_scope=fixture.authority_scope,
                plan=fixture.recall_plan,
            )
        with self.assertRaises(_MemoryProfileScopedCallerUnavailable):
            recall_claim._revalidate_construction_evidence(**_recall_begin_arguments(fixture))
        with self.assertRaises(_MemoryProfileScopedCallerUnavailable):
            observe_claim._revalidate_construction_evidence(
                outer_prebinding=fixture.outer_prebinding,
                selections=(),
            )

        recall_seal, observe_seal = _finalize_memory_profile_scoped_callers(
            recall_claim=_admit_recall(fixture)[0],
            observe_claim=_admit_observe(fixture, selections=(), plan=zero_observe)[0],
            binding=other_binding,
            authority_scope=other_authority,
            recall_plan=fixture.recall_plan,
            observe_plan=zero_observe,
        )
        recall_seal._revalidate_caller_and_seal_structure(
            binding=other_binding,
            authority_scope=other_authority,
            plan=fixture.recall_plan,
        )
        observe_seal._revalidate_caller_and_seal_structure(
            binding=other_binding,
            authority_scope=other_authority,
            plan=zero_observe,
        )

    def test_joint_finalization_requires_one_exact_outer_prebinding(self) -> None:
        fixture = self.fixture
        other_outer = _new_outer_prebinding(fixture)
        recall_claim = _admit_recall(fixture)[0]
        observe_claim = _begin_memory_observe_profile_caller_construction(
            outer_prebinding=other_outer,
            selections=fixture.observe_prebinding,
        )
        observe_lease = observe_claim._begin_plan_admission(selections=fixture.observe_prebinding)
        observe_lease._bind_caller_activation(
            caller_activation=fixture.observe_plan.caller_activation
        )
        for selection in fixture.observe_prebinding:
            observe_lease._claim_selection_once(selection=selection)
        observe_lease._complete(plan=fixture.observe_plan)

        with self.assertRaisesRegex(
            _MemoryProfileScopedCallerUnavailable,
            f"^{_UNAVAILABLE}$",
        ):
            _finalize_memory_profile_scoped_callers(
                recall_claim=recall_claim,
                observe_claim=observe_claim,
                binding=fixture.binding,
                authority_scope=fixture.authority_scope,
                recall_plan=fixture.recall_plan,
                observe_plan=fixture.observe_plan,
            )
        with self.assertRaises(_MemoryProfileScopedCallerUnavailable):
            recall_claim._revalidate_construction_evidence(**_recall_begin_arguments(fixture))
        with self.assertRaises(_MemoryProfileScopedCallerUnavailable):
            observe_claim._revalidate_construction_evidence(
                outer_prebinding=other_outer,
                selections=fixture.observe_prebinding,
            )

    def test_claim_revalidation_rejects_equivalent_outer_and_selection_objects(self) -> None:
        fixture = self.fixture
        equivalent_outer = _new_outer_prebinding(fixture)
        cases = (
            {"outer_prebinding": equivalent_outer},
            {"selections": tuple(list(fixture.recall_prebinding))},
        )
        for changes in cases:
            claim = _begin_recall(fixture)
            with (
                self.subTest(changes=tuple(changes)),
                self.assertRaisesRegex(
                    _MemoryProfileScopedCallerUnavailable,
                    f"^{_UNAVAILABLE}$",
                ),
            ):
                claim._revalidate_construction_evidence(
                    **(_recall_begin_arguments(fixture) | changes)
                )
            with self.assertRaises(_MemoryProfileScopedCallerUnavailable):
                claim._revalidate_construction_evidence(**_recall_begin_arguments(fixture))

    def test_begin_and_final_revalidation_fail_closed_on_invalid_outer_evidence(self) -> None:
        fixture = self.fixture
        with self.assertRaisesRegex(
            _MemoryProfileScopedCallerUnavailable,
            f"^{_UNAVAILABLE}$",
        ):
            _begin_memory_recall_profile_caller_construction(
                outer_prebinding=object(),  # type: ignore[arg-type]
                selections=fixture.recall_prebinding,
            )

        revoked_outer = _new_outer_prebinding(fixture)
        revoked_outer._revoke()
        with self.assertRaises(_MemoryProfileScopedCallerUnavailable):
            _begin_memory_recall_profile_caller_construction(
                outer_prebinding=revoked_outer,
                selections=fixture.recall_prebinding,
            )

        live_outer = _new_outer_prebinding(fixture)
        claim = _begin_memory_recall_profile_caller_construction(
            outer_prebinding=live_outer,
            selections=fixture.recall_prebinding,
        )
        lease = claim._begin_plan_admission(selections=fixture.recall_prebinding)
        lease._bind_caller_activation(caller_activation=fixture.agent_activation)
        for selection in fixture.recall_prebinding:
            lease._claim_selection_once(selection=selection)
        lease._complete(plan=fixture.recall_plan)
        live_outer._revoke()
        with self.assertRaises(_MemoryProfileScopedCallerUnavailable):
            _finalize_memory_recall_profile_caller(
                claim=claim,
                binding=fixture.binding,
                authority_scope=fixture.authority_scope,
                plan=fixture.recall_plan,
            )

    def test_selection_evidence_must_be_exact_typed_dense_unique_and_unchanged(self) -> None:
        fixture = self.fixture
        first = fixture.recall_prebinding[0]
        sparse = replace(first, participant_ordinal=1)
        duplicate = replace(
            fixture.recall_prebinding[1],
            provider_id=first.provider_id,
        )
        malformed = (
            (sparse,),
            (first, duplicate),
            fixture.observe_prebinding,
            list(fixture.recall_prebinding),
        )
        for selections in malformed:
            with (
                self.subTest(kind=type(selections).__name__),
                self.assertRaisesRegex(
                    _MemoryProfileScopedCallerUnavailable,
                    f"^{_UNAVAILABLE}$",
                ),
            ):
                _begin_memory_recall_profile_caller_construction(
                    outer_prebinding=fixture.outer_prebinding,
                    selections=selections,  # type: ignore[arg-type]
                )

        escaped = replace(first)
        exact_tuple = (escaped,)
        claim = _begin_recall(fixture, selections=exact_tuple)
        object.__setattr__(escaped, "participant_required", False)
        with self.assertRaisesRegex(
            _MemoryProfileScopedCallerUnavailable,
            f"^{_UNAVAILABLE}$",
        ):
            claim._revalidate_construction_evidence(
                outer_prebinding=fixture.outer_prebinding,
                selections=exact_tuple,
            )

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

    def test_failed_or_successful_finalization_consumes_claim_exactly_once(self) -> None:
        fixture = self.fixture
        successful = _admit_recall(fixture)[0]
        _finalize_memory_recall_profile_caller(
            claim=successful,
            binding=fixture.binding,
            authority_scope=fixture.authority_scope,
            plan=fixture.recall_plan,
        )
        with self.assertRaises(_MemoryProfileScopedCallerUnavailable):
            _finalize_memory_recall_profile_caller(
                claim=successful,
                binding=fixture.binding,
                authority_scope=fixture.authority_scope,
                plan=fixture.recall_plan,
            )

        failed = _admit_recall(fixture)[0]
        with self.assertRaises(_MemoryProfileScopedCallerUnavailable):
            _finalize_memory_recall_profile_caller(
                claim=failed,
                binding=fixture.binding,
                authority_scope=fixture.authority_scope,
                plan=fixture.observe_plan,  # type: ignore[arg-type]
            )
        with self.assertRaises(_MemoryProfileScopedCallerUnavailable):
            _finalize_memory_recall_profile_caller(
                claim=failed,
                binding=fixture.binding,
                authority_scope=fixture.authority_scope,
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
