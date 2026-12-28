from __future__ import annotations

from pathlib import Path
from threading import Barrier, Thread
from unittest.mock import patch

import branespace.app.services.memory.operation_authority.caller_owners as caller_owners
from branespace.app.services.agents.runs.memory_aware.bindings import (
    _AgentRunMemoryAwareOuterPrebinding,
)
from branespace.app.services.extensions.runtime import (
    ActivatedPluginManifestDigest,
    MountedPluginRuntime,
)
from branespace.app.services.memory.operation_authority.caller_evidence import (
    _MemoryProfileScopedCallerUnavailable,
)
from branespace.app.services.memory.operation_authority.caller_operations import (
    _begin_memory_recall_profile_caller_construction,
)
from branespace.app.services.memory.operation_authority.caller_owners import (
    _MemoryObserveProfilePlanAdmissionLease,
    _MemoryRecallProfilePlanAdmissionLease,
)
from tests.support.memory.profiles.profile_scoped_callers import (
    _begin_observe,
    _begin_recall,
    _new_outer_prebinding,
    _recall_begin_arguments,
)

from .profile_scoped_caller_evidence_support import _UNAVAILABLE


class MemoryProfileScopedCallerEvidenceClaimCases:
    def test_plan_admission_is_lane_typed_dense_and_one_shot(self) -> None:
        fixture = self.fixture
        recall_claim = _begin_recall(fixture)
        observe_claim = _begin_observe(fixture)
        recall_lease = recall_claim._begin_plan_admission(selections=fixture.recall_prebinding)
        observe_lease = observe_claim._begin_plan_admission(selections=fixture.observe_prebinding)
        self.assertIs(type(recall_lease), _MemoryRecallProfilePlanAdmissionLease)
        self.assertIs(type(observe_lease), _MemoryObserveProfilePlanAdmissionLease)
        recall_lease._bind_caller_activation(caller_activation=fixture.agent_activation)
        recall_lease._revalidate_bound_caller_activation(caller_activation=fixture.agent_activation)
        for selection in fixture.recall_prebinding:
            recall_lease._claim_selection_once(selection=selection)
        recall_lease._complete(plan=fixture.recall_plan)
        with self.assertRaisesRegex(
            _MemoryProfileScopedCallerUnavailable,
            f"^{_UNAVAILABLE}$",
        ):
            recall_claim._begin_plan_admission(selections=fixture.recall_prebinding)
        with self.assertRaises(_MemoryProfileScopedCallerUnavailable):
            recall_lease._revalidate_bound_caller_activation(
                caller_activation=fixture.agent_activation
            )
        with self.assertRaises(_MemoryProfileScopedCallerUnavailable):
            recall_claim._outer_prebinding_for_joint_finalization(plan=fixture.recall_plan)

        observe_lease._bind_caller_activation(caller_activation=fixture.agent_activation)
        with self.assertRaises(_MemoryProfileScopedCallerUnavailable):
            observe_lease._claim_selection_once(
                selection=fixture.recall_prebinding[0],  # type: ignore[arg-type]
            )
        with self.assertRaises(_MemoryProfileScopedCallerUnavailable):
            observe_lease._claim_selection_once(selection=fixture.observe_prebinding[0])

    def test_exact_mounted_runtime_binding_preserves_base_exception_behavior(self) -> None:
        fixture = self.fixture
        claim = _begin_recall(fixture)
        lease = claim._begin_plan_admission(selections=fixture.recall_prebinding)
        with (
            patch.object(
                _AgentRunMemoryAwareOuterPrebinding,
                "_caller_activation_for_exact_mounted_runtime",
                side_effect=KeyboardInterrupt,
            ),
            self.assertRaises(KeyboardInterrupt),
        ):
            lease._bind_exact_mounted_runtime(
                mounted_runtime=fixture.mounted_runtime,
                app_home=fixture.memory.app_home,
                source_roots=(fixture.memory.source_root,),
            )
        with self.assertRaises(_MemoryProfileScopedCallerUnavailable):
            lease._bind_caller_activation(caller_activation=fixture.agent_activation)

    def test_exact_mounted_runtime_revalidation_racing_revocation_fails_closed(
        self,
    ) -> None:
        fixture = self.fixture
        claim = _begin_recall(fixture)
        lease = claim._begin_plan_admission(selections=fixture.recall_prebinding)
        roots = (fixture.memory.source_root,)
        lease._bind_exact_mounted_runtime(
            mounted_runtime=fixture.mounted_runtime,
            app_home=fixture.memory.app_home,
            source_roots=roots,
        )
        barrier = Barrier(2, timeout=10)
        errors: list[BaseException] = []
        exact_runtime_activation = (
            _AgentRunMemoryAwareOuterPrebinding._caller_activation_for_exact_mounted_runtime
        )

        def pause_revalidation(
            outer: _AgentRunMemoryAwareOuterPrebinding,
            *,
            mounted_runtime: MountedPluginRuntime,
            app_home: Path,
            source_roots: tuple[Path, ...],
        ) -> ActivatedPluginManifestDigest:
            barrier.wait()
            barrier.wait()
            return exact_runtime_activation(
                outer,
                mounted_runtime=mounted_runtime,
                app_home=app_home,
                source_roots=source_roots,
            )

        def revalidate_in_thread() -> None:
            try:
                lease._revalidate_exact_mounted_runtime(
                    mounted_runtime=fixture.mounted_runtime,
                    app_home=fixture.memory.app_home,
                    source_roots=roots,
                )
            except BaseException as error:
                errors.append(error)

        thread = Thread(target=revalidate_in_thread, daemon=True)
        with patch.object(
            _AgentRunMemoryAwareOuterPrebinding,
            "_caller_activation_for_exact_mounted_runtime",
            new=pause_revalidation,
        ):
            thread.start()
            barrier.wait()
            lease._revoke()
            barrier.wait()
            thread.join(timeout=10)

        self.assertFalse(thread.is_alive())
        self.assertEqual(len(errors), 1)
        self.assertIs(type(errors[0]), _MemoryProfileScopedCallerUnavailable)

    def test_revalidation_racing_claim_revocation_fails_closed(self) -> None:
        fixture = self.fixture
        claim = _begin_recall(fixture)
        barrier = Barrier(2, timeout=10)
        errors: list[BaseException] = []
        revalidate_evidence = caller_owners._revalidate_caller_evidence

        def pause_revalidation(**arguments: object) -> None:
            barrier.wait()
            barrier.wait()
            revalidate_evidence(**arguments)  # type: ignore[arg-type]

        def revalidate_in_thread() -> None:
            try:
                claim._revalidate_construction_evidence(**_recall_begin_arguments(fixture))
            except BaseException as error:
                errors.append(error)

        thread = Thread(target=revalidate_in_thread, daemon=True)
        with patch.object(
            caller_owners,
            "_revalidate_caller_evidence",
            side_effect=pause_revalidation,
        ):
            thread.start()
            barrier.wait()
            claim._revoke()
            barrier.wait()
            thread.join(timeout=10)

        self.assertFalse(thread.is_alive())
        self.assertEqual(len(errors), 1)
        self.assertIs(type(errors[0]), _MemoryProfileScopedCallerUnavailable)

    def test_bound_activation_revalidation_racing_lease_revocation_fails_closed(self) -> None:
        fixture = self.fixture
        claim = _begin_recall(fixture)
        lease = claim._begin_plan_admission(selections=fixture.recall_prebinding)
        lease._bind_caller_activation(caller_activation=fixture.agent_activation)
        barrier = Barrier(2, timeout=10)
        errors: list[BaseException] = []
        revalidate_activation = (
            _AgentRunMemoryAwareOuterPrebinding._revalidate_memory_plan_caller_activation
        )

        def pause_revalidation(
            outer: _AgentRunMemoryAwareOuterPrebinding,
            caller_activation: ActivatedPluginManifestDigest,
        ) -> None:
            barrier.wait()
            barrier.wait()
            revalidate_activation(outer, caller_activation)

        def revalidate_in_thread() -> None:
            try:
                lease._revalidate_bound_caller_activation(
                    caller_activation=fixture.agent_activation
                )
            except BaseException as error:
                errors.append(error)

        thread = Thread(target=revalidate_in_thread, daemon=True)
        with patch.object(
            _AgentRunMemoryAwareOuterPrebinding,
            "_revalidate_memory_plan_caller_activation",
            new=pause_revalidation,
        ):
            thread.start()
            barrier.wait()
            lease._revoke()
            barrier.wait()
            thread.join(timeout=10)

        self.assertFalse(thread.is_alive())
        self.assertEqual(len(errors), 1)
        self.assertIs(type(errors[0]), _MemoryProfileScopedCallerUnavailable)
        with self.assertRaises(_MemoryProfileScopedCallerUnavailable):
            lease._claim_selection_once(selection=fixture.recall_prebinding[0])

    def test_selection_claim_racing_outer_revocation_fails_before_consumption(self) -> None:
        fixture = self.fixture
        outer = _new_outer_prebinding(fixture)
        claim = _begin_memory_recall_profile_caller_construction(
            outer_prebinding=outer,
            selections=fixture.recall_prebinding,
        )
        lease = claim._begin_plan_admission(selections=fixture.recall_prebinding)
        lease._bind_caller_activation(caller_activation=fixture.agent_activation)
        barrier = Barrier(2, timeout=10)
        errors: list[BaseException] = []
        revalidate_activation = (
            _AgentRunMemoryAwareOuterPrebinding._revalidate_memory_plan_caller_activation
        )

        def pause_revalidation(
            candidate: _AgentRunMemoryAwareOuterPrebinding,
            caller_activation: ActivatedPluginManifestDigest,
        ) -> None:
            if candidate is outer:
                barrier.wait()
                barrier.wait()
            revalidate_activation(candidate, caller_activation)

        def claim_in_thread() -> None:
            try:
                lease._claim_selection_once(selection=fixture.recall_prebinding[0])
            except BaseException as error:
                errors.append(error)

        thread = Thread(target=claim_in_thread, daemon=True)
        with patch.object(
            _AgentRunMemoryAwareOuterPrebinding,
            "_revalidate_memory_plan_caller_activation",
            new=pause_revalidation,
        ):
            thread.start()
            barrier.wait()
            outer._revoke()
            barrier.wait()
            thread.join(timeout=10)

        self.assertFalse(thread.is_alive())
        self.assertEqual(len(errors), 1)
        self.assertIs(type(errors[0]), _MemoryProfileScopedCallerUnavailable)
        with self.assertRaises(_MemoryProfileScopedCallerUnavailable):
            lease._claim_selection_once(selection=fixture.recall_prebinding[0])
