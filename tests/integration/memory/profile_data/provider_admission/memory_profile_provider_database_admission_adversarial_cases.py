from __future__ import annotations

import asyncio
import tempfile
from contextlib import suppress
from pathlib import Path
from threading import Event, Thread
from typing import Any
from unittest.mock import patch

from branespace.app.services.memory.operation_contracts.active_generation_pin_values import (
    _MemoryActiveGenerationPinUnavailable,
)
from branespace.app.services.memory.operation_coordination.active_generation import (
    admission as generation_admission,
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
from branespace.app.services.memory.provider_databases.dtos import (
    MemoryProviderDatabaseSessionMode,
    MemoryProviderDatabaseSessionOutcome,
)
from tests.support.memory.profiles.profile_coordination import (
    _build_join_fixture,
    _prepare_joined,
)
from tests.support.memory.profiles.profile_scoped_callers import _total_memory_provider_calls
from tests.support.memory.providers.provider_database import _grant_exact_authority

from .memory_profile_provider_database_admission_support import (
    _activate_recall_database_with_terminal_claim,
    _claim_one_recall_lane,
    _claim_recall_lanes,
    _FatalProbe,
    _recall_corpus_binding,
)


class MemoryProfileProviderDatabaseAdmissionAdversarialCases:
    def test_repeated_mint_fails_closed_and_revokes_the_first_token(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            joined = _build_join_fixture(
                Path(tmpdir),
                recall_count=1,
                observe_count=0,
                with_memory_provider_databases=True,
            )
            try:
                recall, observe, custody, admitted_lane = _claim_one_recall_lane(joined)
                first = custody._prepare_profile_provider_database_for_claimed_effect(
                    _guard=_MEMORY_PROFILE_LANE_EXECUTION_CUSTODY_GUARD,
                    prepared_owner=recall,
                    admitted_lane=admitted_lane,
                )
                with self.assertRaises(_MemoryActiveGenerationPinUnavailable):
                    custody._prepare_profile_provider_database_for_claimed_effect(
                        _guard=_MEMORY_PROFILE_LANE_EXECUTION_CUSTODY_GUARD,
                        prepared_owner=recall,
                        admitted_lane=admitted_lane,
                    )
                with self.assertRaises(_MemoryActiveGenerationPinUnavailable):
                    custody._revalidate_profile_provider_database_admission_for_claimed_effect(
                        _guard=_MEMORY_PROFILE_LANE_EXECUTION_CUSTODY_GUARD,
                        prepared_owner=recall,
                        admitted_lane=admitted_lane,
                        admission=first,
                    )
                with self.assertRaises(_MemoryProfileCoordinationUnavailable):
                    recall._revalidate_for_fanout()
                self.assertEqual(_total_memory_provider_calls(joined.fixture), 0)
                observe._revoke()
            finally:
                asyncio.run(joined.fixture.mounted_runtime.stop())

    def test_repeated_activation_fails_closed_without_returning_an_operation(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            joined = _build_join_fixture(
                Path(tmpdir),
                recall_count=1,
                observe_count=0,
                with_memory_provider_databases=True,
            )
            try:
                recall, observe, custody, admitted_lane = _claim_one_recall_lane(joined)
                admission = custody._prepare_profile_provider_database_for_claimed_effect(
                    _guard=_MEMORY_PROFILE_LANE_EXECUTION_CUSTODY_GUARD,
                    prepared_owner=recall,
                    admitted_lane=admitted_lane,
                )
                self.assertIs(
                    custody._activate_profile_provider_database_for_claimed_effect(
                        _guard=_MEMORY_PROFILE_LANE_EXECUTION_CUSTODY_GUARD,
                        prepared_owner=recall,
                        corpus_binding=_recall_corpus_binding(admitted_lane),
                        admitted_lane=admitted_lane,
                        admission=admission,
                    ),
                    None,
                )
                with self.assertRaises(_MemoryActiveGenerationPinUnavailable):
                    custody._activate_profile_provider_database_for_claimed_effect(
                        _guard=_MEMORY_PROFILE_LANE_EXECUTION_CUSTODY_GUARD,
                        prepared_owner=recall,
                        corpus_binding=_recall_corpus_binding(admitted_lane),
                        admitted_lane=admitted_lane,
                        admission=admission,
                    )
                with self.assertRaises(_MemoryProfileCoordinationUnavailable):
                    recall._revalidate_for_fanout()
                self.assertEqual(_total_memory_provider_calls(joined.fixture), 0)
                observe._revoke()
            finally:
                asyncio.run(joined.fixture.mounted_runtime.stop())

    def test_non_boolean_close_mode_poison_revokes_live_coordination(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            joined = _build_join_fixture(
                Path(tmpdir),
                recall_count=1,
                observe_count=0,
                with_memory_provider_databases=True,
            )
            try:
                (
                    recall,
                    observe,
                    custody,
                    admitted_lane,
                    admission,
                    terminal_claim,
                ) = _activate_recall_database_with_terminal_claim(joined)

                with self.assertRaises(_MemoryActiveGenerationPinUnavailable):
                    custody._close_profile_provider_database_for_claimed_effect(
                        _guard=_MEMORY_PROFILE_LANE_EXECUTION_CUSTODY_GUARD,
                        prepared_owner=recall,
                        admitted_lane=admitted_lane,
                        admission=admission,
                        interrupt=1,
                        terminal_claim=terminal_claim,
                    )
                with self.assertRaises(_MemoryProfileCoordinationUnavailable):
                    recall._revalidate_for_fanout()

                snapshot = custody._close_profile_provider_database_for_claimed_effect(
                    _guard=_MEMORY_PROFILE_LANE_EXECUTION_CUSTODY_GUARD,
                    prepared_owner=recall,
                    admitted_lane=admitted_lane,
                    admission=admission,
                    interrupt=False,
                    terminal_claim=terminal_claim,
                )
                self.assertEqual(len(snapshot.sessions), 1)
                self.assertIs(
                    snapshot.sessions[0].mode,
                    MemoryProviderDatabaseSessionMode.READ,
                )
                self.assertIs(
                    snapshot.sessions[0].outcome,
                    MemoryProviderDatabaseSessionOutcome.KNOWN_READ,
                )
                observe._revoke()
            finally:
                asyncio.run(joined.fixture.mounted_runtime.stop())

    def test_forged_exact_type_live_terminal_claim_poison_revokes_coordination(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            joined = _build_join_fixture(
                Path(tmpdir),
                recall_count=1,
                observe_count=0,
                with_memory_provider_databases=True,
            )
            try:
                (
                    recall,
                    observe,
                    custody,
                    admitted_lane,
                    admission,
                    terminal_claim,
                ) = _activate_recall_database_with_terminal_claim(joined)
                forged_claim = object.__new__(
                    generation_admission._MemoryProfileProviderDatabaseActivationAttempt
                )
                self.assertIs(type(forged_claim), type(terminal_claim))
                self.assertIsNot(forged_claim, terminal_claim)

                with self.assertRaises(_MemoryActiveGenerationPinUnavailable):
                    custody._close_profile_provider_database_for_claimed_effect(
                        _guard=_MEMORY_PROFILE_LANE_EXECUTION_CUSTODY_GUARD,
                        prepared_owner=recall,
                        admitted_lane=admitted_lane,
                        admission=admission,
                        interrupt=False,
                        terminal_claim=forged_claim,
                    )
                with self.assertRaises(_MemoryProfileCoordinationUnavailable):
                    recall._revalidate_for_fanout()

                snapshot = custody._close_profile_provider_database_for_claimed_effect(
                    _guard=_MEMORY_PROFILE_LANE_EXECUTION_CUSTODY_GUARD,
                    prepared_owner=recall,
                    admitted_lane=admitted_lane,
                    admission=admission,
                    interrupt=False,
                    terminal_claim=terminal_claim,
                )
                self.assertEqual(len(snapshot.sessions), 1)
                self.assertIs(
                    snapshot.sessions[0].mode,
                    MemoryProviderDatabaseSessionMode.READ,
                )
                self.assertIs(
                    snapshot.sessions[0].outcome,
                    MemoryProviderDatabaseSessionOutcome.KNOWN_READ,
                )
                observe._revoke()
            finally:
                asyncio.run(joined.fixture.mounted_runtime.stop())

    def test_fabricated_exact_type_token_is_not_authority(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            joined = _build_join_fixture(
                Path(tmpdir),
                recall_count=1,
                observe_count=0,
                with_memory_provider_databases=True,
            )
            try:
                recall, observe, custody, admitted_lane = _claim_one_recall_lane(joined)
                registered = custody._prepare_profile_provider_database_for_claimed_effect(
                    _guard=_MEMORY_PROFILE_LANE_EXECUTION_CUSTODY_GUARD,
                    prepared_owner=recall,
                    admitted_lane=admitted_lane,
                )
                fabricated = object.__new__(_PreparedMemoryProfileProviderDatabaseAdmission)
                self.assertIs(type(fabricated), type(registered))
                with self.assertRaises(_MemoryActiveGenerationPinUnavailable):
                    custody._revalidate_profile_provider_database_admission_for_claimed_effect(
                        _guard=_MEMORY_PROFILE_LANE_EXECUTION_CUSTODY_GUARD,
                        prepared_owner=recall,
                        admitted_lane=admitted_lane,
                        admission=fabricated,
                    )
                with self.assertRaises(_MemoryProfileCoordinationUnavailable):
                    recall._revalidate_for_fanout()
                self.assertEqual(_total_memory_provider_calls(joined.fixture), 0)
                observe._revoke()
            finally:
                asyncio.run(joined.fixture.mounted_runtime.stop())

    def test_cross_lane_token_substitution_fails_closed(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            joined = _build_join_fixture(
                Path(tmpdir),
                recall_count=2,
                observe_count=0,
                with_memory_provider_databases=True,
            )
            try:
                recall, observe = _prepare_joined(joined)
                recall._claim_for_fanout()
                first, second = recall._ordered_lane_execution_custodies_for_fanout()
                tokens = []
                for index, custody in enumerate((first, second)):
                    participant, _operation_nonce = (
                        custody._participant_and_operation_nonce_for_fanout(
                            _guard=_MEMORY_PROFILE_LANE_EXECUTION_CUSTODY_GUARD,
                            prepared_owner=recall,
                        )
                    )
                    _grant_exact_authority(joined, participant)
                    custody._claim_for_recall_execution(
                        _guard=_MEMORY_PROFILE_LANE_EXECUTION_CUSTODY_GUARD,
                        prepared_owner=recall,
                    )
                    admitted_lane = custody._admitted_lane_for_effect(
                        _guard=_MEMORY_PROFILE_LANE_EXECUTION_CUSTODY_GUARD,
                        prepared_owner=recall,
                    )
                    self.assertIs(admitted_lane, joined.recall_admitted.lanes[index])
                    tokens.append(
                        custody._prepare_profile_provider_database_for_claimed_effect(
                            _guard=_MEMORY_PROFILE_LANE_EXECUTION_CUSTODY_GUARD,
                            prepared_owner=recall,
                            admitted_lane=admitted_lane,
                        )
                    )

                with self.assertRaises(_MemoryActiveGenerationPinUnavailable):
                    first._revalidate_profile_provider_database_admission_for_claimed_effect(
                        _guard=_MEMORY_PROFILE_LANE_EXECUTION_CUSTODY_GUARD,
                        prepared_owner=recall,
                        admitted_lane=joined.recall_admitted.lanes[0],
                        admission=tokens[1],
                    )
                with self.assertRaises(_MemoryProfileCoordinationUnavailable):
                    recall._revalidate_for_fanout()
                self.assertEqual(_total_memory_provider_calls(joined.fixture), 0)
                observe._revoke()
            finally:
                asyncio.run(joined.fixture.mounted_runtime.stop())

    def test_forged_and_cross_lane_transaction_attempts_fail_before_callback(
        self,
    ) -> None:
        def activate_database(custody: Any, owner: Any, lane: Any, admission: Any) -> Any:
            return custody._activate_profile_provider_database_and_retain_terminal_claim_for_claimed_effect(
                _guard=_MEMORY_PROFILE_LANE_EXECUTION_CUSTODY_GUARD,
                prepared_owner=owner,
                corpus_binding=_recall_corpus_binding(lane),
                admitted_lane=lane,
                admission=admission,
            )

        for substitution in ("forged_exact_type", "cross_lane"):
            with self.subTest(substitution=substitution), tempfile.TemporaryDirectory() as tmpdir:
                joined = _build_join_fixture(
                    Path(tmpdir),
                    recall_count=2,
                    observe_count=0,
                    with_memory_provider_databases=True,
                )
                recall = observe = None
                try:
                    recall, observe, custodies, lanes = _claim_recall_lanes(joined, count=2)
                    admissions = []
                    terminal_claims = []
                    transaction_attempts = []
                    for custody, lane in zip(custodies, lanes, strict=True):
                        admission = custody._prepare_profile_provider_database_for_claimed_effect(
                            _guard=_MEMORY_PROFILE_LANE_EXECUTION_CUSTODY_GUARD,
                            prepared_owner=recall,
                            admitted_lane=lane,
                        )
                        terminal_claim = activate_database(
                            custody,
                            recall,
                            lane,
                            admission,
                        )
                        transaction_attempt = custody._reserve_profile_provider_database_transaction_for_claimed_effect(
                            _guard=_MEMORY_PROFILE_LANE_EXECUTION_CUSTODY_GUARD,
                            prepared_owner=recall,
                            admitted_lane=lane,
                            admission=admission,
                        )
                        admissions.append(admission)
                        terminal_claims.append(terminal_claim)
                        transaction_attempts.append(transaction_attempt)

                    if substitution == "forged_exact_type":
                        supplied_attempt = object.__new__(
                            generation_admission._MemoryProfileProviderDatabaseTransactionAttempt
                        )
                        self.assertIs(type(supplied_attempt), type(transaction_attempts[0]))
                        self.assertIsNot(supplied_attempt, transaction_attempts[0])
                    else:
                        supplied_attempt = transaction_attempts[1]
                        self.assertIsNot(supplied_attempt, transaction_attempts[0])

                    callback_called = False

                    def forbidden_callback(_database: Any) -> None:
                        nonlocal callback_called
                        callback_called = True

                    with self.assertRaises(_MemoryActiveGenerationPinUnavailable):
                        custodies[
                            0
                        ]._with_reserved_profile_provider_database_transaction_for_claimed_effect(
                            _guard=_MEMORY_PROFILE_LANE_EXECUTION_CUSTODY_GUARD,
                            prepared_owner=recall,
                            admitted_lane=lanes[0],
                            admission=admissions[0],
                            transaction_attempt=supplied_attempt,
                            work=forbidden_callback,
                        )
                    self.assertFalse(callback_called)
                    with self.assertRaises(_MemoryProfileCoordinationUnavailable):
                        recall._revalidate_for_fanout()

                    for custody, lane, admission, terminal_claim in zip(
                        custodies,
                        lanes,
                        admissions,
                        terminal_claims,
                        strict=True,
                    ):
                        snapshot = custody._close_profile_provider_database_for_claimed_effect(
                            _guard=_MEMORY_PROFILE_LANE_EXECUTION_CUSTODY_GUARD,
                            prepared_owner=recall,
                            admitted_lane=lane,
                            admission=admission,
                            interrupt=False,
                            terminal_claim=terminal_claim,
                        )
                        self.assertTrue(snapshot.revoked)
                        self.assertFalse(snapshot.outcome_unknown)
                        self.assertEqual(snapshot.sessions, ())
                finally:
                    for coordination in (recall, observe):
                        if coordination is not None:
                            with suppress(BaseException):
                                coordination._revoke()
                    asyncio.run(joined.fixture.mounted_runtime.stop())

    def test_database_admission_rejects_a_different_lane_before_preparation(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            joined = _build_join_fixture(
                Path(tmpdir),
                recall_count=2,
                observe_count=0,
                with_memory_provider_databases=True,
            )
            try:
                recall, observe = _prepare_joined(joined)
                recall._claim_for_fanout()
                first, _second = recall._ordered_lane_execution_custodies_for_fanout()
                first._claim_for_recall_execution(
                    _guard=_MEMORY_PROFILE_LANE_EXECUTION_CUSTODY_GUARD,
                    prepared_owner=recall,
                )
                first_lane = first._admitted_lane_for_effect(
                    _guard=_MEMORY_PROFILE_LANE_EXECUTION_CUSTODY_GUARD,
                    prepared_owner=recall,
                )
                second_lane = joined.recall_admitted.lanes[1]
                self.assertIsNot(first_lane, second_lane)
                with (
                    patch.object(
                        provider_database_admission,
                        "_prepare_memory_profile_provider_database",
                        side_effect=AssertionError("wrong lane reached database preparation"),
                    ) as prepare_database,
                    self.assertRaises(_MemoryActiveGenerationPinUnavailable),
                ):
                    first._prepare_profile_provider_database_for_claimed_effect(
                        _guard=_MEMORY_PROFILE_LANE_EXECUTION_CUSTODY_GUARD,
                        prepared_owner=recall,
                        admitted_lane=second_lane,
                    )
                prepare_database.assert_not_called()
                with self.assertRaises(_MemoryProfileCoordinationUnavailable):
                    recall._revalidate_for_fanout()
                self.assertEqual(_total_memory_provider_calls(joined.fixture), 0)
                observe._revoke()
            finally:
                asyncio.run(joined.fixture.mounted_runtime.stop())

    def test_no_persistence_observe_cannot_mint_a_database_admission(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            joined = _build_join_fixture(
                Path(tmpdir),
                recall_count=0,
                observe_count=1,
                no_persistence_observe=True,
                with_memory_provider_databases=True,
            )
            try:
                recall, observe = _prepare_joined(joined)
                observe._claim_for_fanout()
                custody = observe._ordered_lane_execution_custodies_for_fanout()[0]
                custody._claim_for_persistence_denied_outcome(
                    _guard=_MEMORY_PROFILE_LANE_EXECUTION_CUSTODY_GUARD,
                    prepared_owner=observe,
                )
                participant, _operation_nonce = (
                    custody._participant_and_operation_nonce_for_persistence_denied_outcome(
                        _guard=_MEMORY_PROFILE_LANE_EXECUTION_CUSTODY_GUARD,
                        prepared_owner=observe,
                    )
                )
                with (
                    patch.object(
                        provider_database_admission,
                        "_prepare_memory_profile_provider_database",
                        side_effect=AssertionError(
                            "no-persistence Observe reached private database preparation"
                        ),
                    ) as prepare_database,
                    self.assertRaises(_MemoryActiveGenerationPinUnavailable),
                ):
                    custody._prepare_profile_provider_database_for_claimed_effect(
                        _guard=_MEMORY_PROFILE_LANE_EXECUTION_CUSTODY_GUARD,
                        prepared_owner=observe,
                        admitted_lane=joined.observe_admitted.lanes[0],
                    )
                prepare_database.assert_not_called()
                self.assertEqual(
                    participant.selection.policy.policy_id,
                    "agent.memory_policy.no_persistence.v1",
                )
                self.assertEqual(_total_memory_provider_calls(joined.fixture), 0)
                recall._revoke()
            finally:
                asyncio.run(joined.fixture.mounted_runtime.stop())

    def test_concurrent_mint_returns_no_token_and_poison_revokes_coordination(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            joined = _build_join_fixture(
                Path(tmpdir),
                recall_count=1,
                observe_count=0,
                with_memory_provider_databases=True,
            )
            entered = Event()
            release = Event()
            tokens: list[object] = []
            failures: list[BaseException] = []
            try:
                recall, observe, custody, admitted_lane = _claim_one_recall_lane(joined)
                original_prepare = (
                    provider_database_admission._prepare_memory_profile_provider_database
                )

                def blocked_prepare(*args: object, **kwargs: object) -> object:
                    entered.set()
                    if not release.wait(timeout=10):
                        raise AssertionError("concurrent database mint winner was not released")
                    return original_prepare(*args, **kwargs)  # type: ignore[arg-type]

                def mint() -> None:
                    try:
                        tokens.append(
                            custody._prepare_profile_provider_database_for_claimed_effect(
                                _guard=_MEMORY_PROFILE_LANE_EXECUTION_CUSTODY_GUARD,
                                prepared_owner=recall,
                                admitted_lane=admitted_lane,
                            )
                        )
                    except BaseException as error:
                        failures.append(error)

                with patch.object(
                    provider_database_admission,
                    "_prepare_memory_profile_provider_database",
                    new=blocked_prepare,
                ):
                    first = Thread(target=mint)
                    first.start()
                    self.assertTrue(entered.wait(timeout=10))
                    second = Thread(target=mint)
                    second.start()
                    second.join(timeout=10)
                    self.assertFalse(second.is_alive())
                    release.set()
                    first.join(timeout=10)
                    self.assertFalse(first.is_alive())

                self.assertEqual(tokens, [])
                self.assertEqual(len(failures), 2)
                self.assertTrue(
                    all(type(error) is _MemoryActiveGenerationPinUnavailable for error in failures)
                )
                with self.assertRaises(_MemoryProfileCoordinationUnavailable):
                    recall._revalidate_for_fanout()
                self.assertEqual(_total_memory_provider_calls(joined.fixture), 0)
                observe._revoke()
            finally:
                release.set()
                asyncio.run(joined.fixture.mounted_runtime.stop())

    def test_concurrent_activation_returns_nothing_and_revokes_coordination(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            joined = _build_join_fixture(
                Path(tmpdir),
                recall_count=1,
                observe_count=0,
                with_memory_provider_databases=True,
            )
            entered = Event()
            release = Event()
            completed: list[None] = []
            failures: list[BaseException] = []
            try:
                recall, observe, custody, admitted_lane = _claim_one_recall_lane(joined)
                admission = custody._prepare_profile_provider_database_for_claimed_effect(
                    _guard=_MEMORY_PROFILE_LANE_EXECUTION_CUSTODY_GUARD,
                    prepared_owner=recall,
                    admitted_lane=admitted_lane,
                )
                original_open = provider_database_admission._open_memory_profile_provider_database

                def blocked_open(*args: object, **kwargs: object) -> object:
                    operation = original_open(*args, **kwargs)  # type: ignore[arg-type]
                    entered.set()
                    if not release.wait(timeout=10):
                        raise AssertionError(
                            "concurrent database activation winner was not released"
                        )
                    return operation

                def activate() -> None:
                    try:
                        completed.append(
                            custody._activate_profile_provider_database_for_claimed_effect(
                                _guard=_MEMORY_PROFILE_LANE_EXECUTION_CUSTODY_GUARD,
                                prepared_owner=recall,
                                corpus_binding=_recall_corpus_binding(admitted_lane),
                                admitted_lane=admitted_lane,
                                admission=admission,
                            )
                        )
                    except BaseException as error:
                        failures.append(error)

                with patch.object(
                    provider_database_admission,
                    "_open_memory_profile_provider_database",
                    new=blocked_open,
                ):
                    first = Thread(target=activate)
                    first.start()
                    self.assertTrue(entered.wait(timeout=10))
                    second = Thread(target=activate)
                    second.start()
                    second.join(timeout=10)
                    self.assertFalse(second.is_alive())
                    release.set()
                    first.join(timeout=10)
                    self.assertFalse(first.is_alive())

                self.assertEqual(completed, [])
                self.assertEqual(len(failures), 2)
                self.assertTrue(
                    all(type(error) is _MemoryActiveGenerationPinUnavailable for error in failures)
                )
                with self.assertRaises(_MemoryProfileCoordinationUnavailable):
                    recall._revalidate_for_fanout()
                self.assertEqual(_total_memory_provider_calls(joined.fixture), 0)
                observe._revoke()
            finally:
                release.set()
                asyncio.run(joined.fixture.mounted_runtime.stop())

    def test_primary_base_exception_is_preserved_while_lane_custody_is_retained(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            joined = _build_join_fixture(
                Path(tmpdir),
                recall_count=1,
                observe_count=0,
                with_memory_provider_databases=True,
            )
            try:
                recall, observe, custody, admitted_lane = _claim_one_recall_lane(joined)
                fatal = _FatalProbe()
                with (
                    patch.object(
                        provider_database_admission,
                        "_prepare_memory_profile_provider_database",
                        side_effect=fatal,
                    ),
                    self.assertRaises(_FatalProbe) as raised,
                ):
                    custody._prepare_profile_provider_database_for_claimed_effect(
                        _guard=_MEMORY_PROFILE_LANE_EXECUTION_CUSTODY_GUARD,
                        prepared_owner=recall,
                        admitted_lane=admitted_lane,
                    )
                self.assertIs(raised.exception, fatal)
                recall._revalidate_for_fanout()
                custody._release_after_invocation(
                    _guard=_MEMORY_PROFILE_LANE_EXECUTION_CUSTODY_GUARD,
                    prepared_owner=recall,
                )
                recall._revalidate_for_fanout()
                self.assertEqual(_total_memory_provider_calls(joined.fixture), 0)
                observe._revoke()
            finally:
                asyncio.run(joined.fixture.mounted_runtime.stop())
