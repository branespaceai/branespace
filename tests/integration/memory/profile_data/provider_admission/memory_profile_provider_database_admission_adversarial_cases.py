from __future__ import annotations

from collections.abc import Callable
from threading import Event, Thread
from unittest.mock import patch

from branespace.app.services.memory.operation_contracts.active_generation_pin_values import (
    _MemoryActiveGenerationPinUnavailable,
)
from branespace.app.services.memory.operation_coordination.active_generation import (
    profile_database_admission as provider_database_admission,
)
from branespace.app.services.memory.operation_coordination.active_generation.admission import (
    _MEMORY_PROFILE_LANE_EXECUTION_CUSTODY_GUARD,
    _PreparedMemoryProfileProviderDatabaseAdmission,
)
from branespace.app.services.memory.operation_coordination.profiles.coordination import (
    _MemoryProfileCoordinationUnavailable,
)
from tests.support.memory.profiles.profile_scoped_callers import _total_memory_provider_calls

from .memory_profile_provider_database_admission_support import (
    _activate_recall_database,
    _claim_one_recall_lane,
    _database_profile,
    _prepare_recall_database,
)


class MemoryProfileProviderDatabaseAdmissionAdversarialCases:
    def test_repeated_mint_fails_closed_and_revokes_the_first_token(self) -> None:
        with _database_profile(recall_count=1) as joined:
            recall, observe, custody, admitted_lane = _claim_one_recall_lane(joined)
            first = _prepare_recall_database(custody, recall, admitted_lane)
            with self.assertRaises(_MemoryActiveGenerationPinUnavailable):
                _prepare_recall_database(custody, recall, admitted_lane)
            with self.assertRaises(_MemoryActiveGenerationPinUnavailable):
                custody._revalidate_profile_provider_database_admission_for_claimed_effect(
                    _guard=_MEMORY_PROFILE_LANE_EXECUTION_CUSTODY_GUARD,
                    prepared_owner=recall,
                    admitted_lane=admitted_lane,
                    admission=first,
                )
            self._assert_recall_revoked_without_calls(joined, recall)
            observe._revoke()

    def _assert_recall_revoked_without_calls(self, joined, recall) -> None:
        with self.assertRaises(_MemoryProfileCoordinationUnavailable):
            recall._revalidate_for_fanout()
        self.assertEqual(_total_memory_provider_calls(joined.fixture), 0)

    def test_fabricated_exact_type_token_is_not_authority(self) -> None:
        with _database_profile(recall_count=1) as joined:
            recall, observe, custody, admitted_lane = _claim_one_recall_lane(joined)
            registered = _prepare_recall_database(custody, recall, admitted_lane)
            fabricated = object.__new__(_PreparedMemoryProfileProviderDatabaseAdmission)
            self.assertIs(type(fabricated), type(registered))
            with self.assertRaises(_MemoryActiveGenerationPinUnavailable):
                custody._revalidate_profile_provider_database_admission_for_claimed_effect(
                    _guard=_MEMORY_PROFILE_LANE_EXECUTION_CUSTODY_GUARD,
                    prepared_owner=recall,
                    admitted_lane=admitted_lane,
                    admission=fabricated,
                )
            self._assert_recall_revoked_without_calls(joined, recall)
            observe._revoke()

    def _assert_concurrent_denial(
        self, action: Callable[[], object], entered: Event, release: Event
    ) -> None:
        completed: list[object] = []
        failures: list[BaseException] = []

        def attempt() -> None:
            try:
                completed.append(action())
            except BaseException as error:
                failures.append(error)

        first = Thread(target=attempt)
        second = None
        first.start()
        try:
            self.assertTrue(entered.wait(timeout=10))
            second = Thread(target=attempt)
            second.start()
            second.join(timeout=10)
            self.assertFalse(second.is_alive())
        finally:
            release.set()
            first.join(timeout=10)
            if second is not None and second.is_alive():
                second.join(timeout=10)
        self.assertFalse(first.is_alive())
        self.assertEqual(completed, [])
        self.assertEqual(len(failures), 2)
        self.assertTrue(
            all(type(error) is _MemoryActiveGenerationPinUnavailable for error in failures)
        )

    def test_concurrent_mint_returns_no_token_and_poison_revokes_coordination(self) -> None:
        with _database_profile(recall_count=1) as joined:
            entered = Event()
            release = Event()
            recall, observe, custody, admitted_lane = _claim_one_recall_lane(joined)
            original_prepare = provider_database_admission._prepare_memory_profile_provider_database

            def blocked_prepare(*args: object, **kwargs: object) -> object:
                entered.set()
                if not release.wait(timeout=10):
                    raise AssertionError("concurrent database mint winner was not released")
                return original_prepare(*args, **kwargs)  # type: ignore[arg-type]

            def mint() -> object:
                return _prepare_recall_database(custody, recall, admitted_lane)

            with patch.object(
                provider_database_admission,
                "_prepare_memory_profile_provider_database",
                new=blocked_prepare,
            ):
                self._assert_concurrent_denial(mint, entered, release)

            self._assert_recall_revoked_without_calls(joined, recall)
            observe._revoke()

    def test_concurrent_activation_returns_nothing_and_revokes_coordination(self) -> None:
        with _database_profile(recall_count=1) as joined:
            entered = Event()
            release = Event()
            recall, observe, custody, admitted_lane = _claim_one_recall_lane(joined)
            admission = _prepare_recall_database(custody, recall, admitted_lane)
            original_open = provider_database_admission._open_memory_profile_provider_database

            def blocked_open(*args: object, **kwargs: object) -> object:
                operation = original_open(*args, **kwargs)  # type: ignore[arg-type]
                entered.set()
                if not release.wait(timeout=10):
                    raise AssertionError("concurrent database activation winner was not released")
                return operation

            def activate() -> object:
                return _activate_recall_database(custody, recall, admitted_lane, admission)

            with patch.object(
                provider_database_admission,
                "_open_memory_profile_provider_database",
                new=blocked_open,
            ):
                self._assert_concurrent_denial(activate, entered, release)

            self._assert_recall_revoked_without_calls(joined, recall)
            observe._revoke()
