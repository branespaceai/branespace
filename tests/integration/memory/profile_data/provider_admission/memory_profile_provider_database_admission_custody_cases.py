from __future__ import annotations

import copy
import json
import pickle
from contextlib import contextmanager, suppress
from dataclasses import fields, replace
from typing import Any
from unittest.mock import patch

from branespace.app.services.memory.operation_contracts.active_generation_pin_values import (
    _MemoryActiveGenerationPinUnavailable,
)
from branespace.app.services.memory.operation_coordination.active_generation import (
    profile_database_admission as provider_database_admission,
)
from branespace.app.services.memory.operation_coordination.active_generation import (
    profile_validation,
)
from branespace.app.services.memory.operation_coordination.active_generation.admission import (
    _MEMORY_PROFILE_LANE_EXECUTION_CUSTODY_GUARD,
    _PreparedMemoryProfileProviderDatabaseAdmission,
)
from branespace.app.services.memory.operation_coordination.plans import (
    runtime_evidence as plan_runtime_evidence,
)
from branespace.app.services.memory.operation_databases import database_facets
from branespace.app.services.memory.provider_databases import commands as database_commands
from branespace.app.services.memory.provider_databases import queries as database_queries
from branespace.app.services.memory.provider_databases.dtos import (
    MemoryProviderDatabaseOperationSnapshot,
    MemoryProviderDatabaseSessionMode,
    MemoryProviderDatabaseSessionOutcome,
)
from tests.support.memory.profiles.profile_scoped_callers import _total_memory_provider_calls

from .memory_profile_provider_database_admission_support import (
    _activate_recall_database,
    _claim_one_recall_lane,
    _claim_recall_lanes,
    _database_profile,
    _exercise_recall_database_lane,
    _prepare_recall_database,
    _read_recall_items,
    _recall_corpus_binding,
)


class MemoryProfileProviderDatabaseAdmissionCustodyCases:
    def test_exact_token_is_one_shot_and_release_rejects_retained_database_authority(
        self,
    ) -> None:
        with _single_database_lane() as (joined, recall, observe, custody, admitted_lane):
            participant = admitted_lane.participant
            operation_nonce = admitted_lane.operation_nonce
            forbidden = AssertionError("profile database admission used a generic seam")
            with (
                patch.object(
                    plan_runtime_evidence,
                    "_validate_caller",
                    side_effect=forbidden,
                ),
                patch.object(
                    database_queries,
                    "_prepare_memory_provider_database",
                    side_effect=forbidden,
                ) as generic_prepare,
                patch.object(
                    database_queries,
                    "_revalidate_prepared_memory_provider_database",
                    side_effect=forbidden,
                ) as generic_query_revalidation,
                patch.object(
                    database_commands,
                    "_revalidate_prepared_memory_provider_database",
                    side_effect=forbidden,
                ) as generic_command_revalidation,
                patch.object(
                    database_commands,
                    "_open_memory_provider_database",
                    side_effect=forbidden,
                ) as generic_open,
                patch.object(
                    database_facets,
                    "_prepare_memory_recall_database_facet",
                    side_effect=forbidden,
                ) as generic_facet,
            ):
                admission = _prepare_recall_database(custody, recall, admitted_lane)

                self.assertIs(
                    custody._revalidate_profile_provider_database_admission_for_claimed_effect(
                        _guard=_MEMORY_PROFILE_LANE_EXECUTION_CUSTODY_GUARD,
                        prepared_owner=recall,
                        admitted_lane=admitted_lane,
                        admission=admission,
                    ),
                    None,
                )
                self.assertIs(
                    _activate_recall_database(custody, recall, admitted_lane, admission),
                    None,
                )
                self.assertIs(
                    custody._revalidate_active_profile_provider_database_for_claimed_effect(
                        _guard=_MEMORY_PROFILE_LANE_EXECUTION_CUSTODY_GUARD,
                        prepared_owner=recall,
                        admitted_lane=admitted_lane,
                        admission=admission,
                    ),
                    None,
                )
                retained_sessions = []

                def read_items(database: object) -> tuple[object, ...]:
                    retained_sessions.append(database)
                    return _read_recall_items(database)

                self.assertEqual(
                    _transaction(custody, recall, admitted_lane, admission, read_items),
                    (),
                )
                snapshot = custody._close_profile_provider_database_for_claimed_effect(
                    _guard=_MEMORY_PROFILE_LANE_EXECUTION_CUSTODY_GUARD,
                    prepared_owner=recall,
                    admitted_lane=admitted_lane,
                    admission=admission,
                    interrupt=False,
                )
                _release_lane(custody, recall)

            self.assertIs(type(admission), _PreparedMemoryProfileProviderDatabaseAdmission)
            self.assertFalse(hasattr(admission, "__dict__"))
            self.assertEqual(type(admission).__slots__, ())
            self.assertEqual(operation_nonce, admitted_lane.operation_nonce)
            self.assertEqual(participant.binding.digest, admitted_lane.participant.binding.digest)
            self.assertNotIn(participant.selection.provider_id, repr(admission))
            self.assertNotIn(str(joined.fixture.memory.app_home), repr(admission))
            self.assertIs(type(snapshot), MemoryProviderDatabaseOperationSnapshot)
            self.assertEqual(
                {item.name for item in fields(MemoryProviderDatabaseOperationSnapshot)},
                {"sessions", "revoked", "outcome_unknown"},
            )
            self.assertTrue(snapshot.revoked)
            self.assertFalse(snapshot.outcome_unknown)
            self.assertEqual(len(snapshot.sessions), 1)
            self.assertNotIn(participant.selection.provider_id, repr(snapshot))
            self.assertNotIn(str(joined.fixture.memory.app_home), repr(snapshot))
            self.assertEqual(len(retained_sessions), 1)
            self._assert_provider_unavailable(lambda: retained_sessions[0].snapshot())
            generic_prepare.assert_not_called()
            generic_query_revalidation.assert_not_called()
            generic_command_revalidation.assert_not_called()
            generic_open.assert_not_called()
            generic_facet.assert_not_called()
            self.assertEqual(_total_memory_provider_calls(joined.fixture), 0)
            recall._revalidate_for_fanout()
            self._assert_released_database_rejects_work(custody, recall, admitted_lane, admission)
            recall._revalidate_for_fanout()
            recall._revoke()
            observe._revoke()

    def test_fieldless_token_cannot_be_cloned_serialized_or_replaced(self) -> None:
        with _single_database_lane() as (_, recall, observe, custody, admitted_lane):
            admission = _prepare_recall_database(custody, recall, admitted_lane)

            for operation in (
                lambda: copy.copy(admission),
                lambda: copy.deepcopy(admission),
                lambda: pickle.dumps(admission),
                lambda: json.dumps(admission),
                lambda: replace(admission),
            ):
                with self.subTest(operation=operation), self.assertRaises(TypeError):
                    operation()

            self.assertIs(
                custody._revalidate_profile_provider_database_admission_for_claimed_effect(
                    _guard=_MEMORY_PROFILE_LANE_EXECUTION_CUSTODY_GUARD,
                    prepared_owner=recall,
                    admitted_lane=admitted_lane,
                    admission=admission,
                ),
                None,
            )
            _release_lane(custody, recall)
            recall._revoke()
            observe._revoke()

    def test_lane_release_interrupts_active_database_without_poisoning_coordination(
        self,
    ) -> None:
        with _single_database_lane() as (_, recall, observe, custody, admitted_lane):
            admission = _prepare_recall_database(custody, recall, admitted_lane)
            _activate_recall_database(custody, recall, admitted_lane, admission)
            retained_sessions: list[Any] = []

            def retain_session(database: Any) -> tuple[object, ...]:
                retained_sessions.append(database)
                return _read_recall_items(database)

            self.assertEqual(
                _transaction(custody, recall, admitted_lane, admission, retain_session),
                (),
            )
            _release_lane(custody, recall)

            self.assertEqual(len(retained_sessions), 1)
            self._assert_provider_unavailable(lambda: retained_sessions[0].snapshot())
            self._assert_released_database_rejects_work(custody, recall, admitted_lane, admission)
            recall._revalidate_for_fanout()
            recall._revoke()
            observe._revoke()

    def test_active_database_currentness_failure_is_sanitized_and_remains_lane_local(
        self,
    ) -> None:
        with _single_database_lane() as (_, recall, observe, custody, admitted_lane):
            admission = _prepare_recall_database(custody, recall, admitted_lane)
            custody._activate_profile_provider_database_for_claimed_effect(
                corpus_binding=_recall_corpus_binding(admitted_lane),
                _guard=_MEMORY_PROFILE_LANE_EXECUTION_CUSTODY_GUARD,
                prepared_owner=recall,
                admitted_lane=admitted_lane,
                admission=admission,
            )

            with (
                patch.object(
                    provider_database_admission,
                    "_validate_memory_profile_provider_database_link",
                    side_effect=RuntimeError("raw currentness failure"),
                ),
                self.assertRaises(_MemoryActiveGenerationPinUnavailable) as raised,
            ):
                custody._revalidate_active_profile_provider_database_for_claimed_effect(
                    _guard=_MEMORY_PROFILE_LANE_EXECUTION_CUSTODY_GUARD,
                    prepared_owner=recall,
                    admitted_lane=admitted_lane,
                    admission=admission,
                )

            self.assertIsNone(raised.exception.__cause__)
            self.assertNotIn("raw currentness failure", str(raised.exception))
            recall._revalidate_for_fanout()
            _release_lane(custody, recall)
            recall._revalidate_for_fanout()
            observe._revoke()

    def test_provider_database_failures_do_not_revoke_sibling_recall_lanes(self) -> None:
        for phase in ("prepare", "activate", "currentness"):
            with self.subTest(phase=phase), _sibling_database_lanes() as (recall, custodies, lanes):
                failed_custody, surviving_custody = custodies
                failed_lane, surviving_lane = lanes
                admission = None

                if phase != "prepare":
                    admission = _prepare_recall_database(failed_custody, recall, failed_lane)
                if phase == "currentness":
                    _activate_recall_database(failed_custody, recall, failed_lane, admission)

                target_name = {
                    "prepare": "_prepare_memory_profile_provider_database",
                    "activate": "_open_memory_profile_provider_database",
                    "currentness": "_validate_memory_profile_provider_database_link",
                }[phase]
                raw_failure = RuntimeError(f"raw {phase} failure")
                with (
                    patch.object(
                        provider_database_admission,
                        target_name,
                        side_effect=raw_failure,
                    ),
                    self.assertRaises(_MemoryActiveGenerationPinUnavailable) as raised,
                ):
                    if phase == "prepare":
                        _prepare_recall_database(failed_custody, recall, failed_lane)
                    elif phase == "activate":
                        _activate_recall_database(failed_custody, recall, failed_lane, admission)
                    else:
                        failed_custody._revalidate_active_profile_provider_database_for_claimed_effect(
                            _guard=_MEMORY_PROFILE_LANE_EXECUTION_CUSTODY_GUARD,
                            prepared_owner=recall,
                            admitted_lane=failed_lane,
                            admission=admission,
                        )

                self.assertIsNone(raised.exception.__cause__)
                self.assertNotIn(str(raw_failure), str(raised.exception))
                recall._revalidate_for_fanout()
                _release_lane(failed_custody, recall)
                recall._revalidate_for_fanout()

                self._assert_sibling_read(recall, surviving_custody, surviving_lane)
                _release_lane(surviving_custody, recall)
                recall._revalidate_for_fanout()

    def test_persistent_lane_specific_currentness_failure_does_not_poison_sibling(
        self,
    ) -> None:
        with _sibling_database_lanes() as (recall, custodies, lanes):
            stale_custody, surviving_custody = custodies
            stale_lane, surviving_lane = lanes
            stale_digest = stale_lane.participant.binding.digest
            surviving_digest = surviving_lane.participant.binding.digest
            self.assertNotEqual(stale_digest, surviving_digest)

            stale_admission = _prepare_recall_database(stale_custody, recall, stale_lane)
            _activate_recall_database(stale_custody, recall, stale_lane, stale_admission)

            validation_owner = profile_validation._MemoryProfileValidationMixin
            original_revalidate = (
                validation_owner._validate_profile_lane_runtime_currentness_after_static
            )
            revalidated_digests: list[str] = []

            def fail_only_stale_participant(owner, *, custody, ordinal, **observations) -> None:
                participant_digest = custody.participant.binding.digest
                revalidated_digests.append(participant_digest)
                if participant_digest == stale_digest:
                    raise RuntimeError("raw lane-specific currentness failure")
                original_revalidate(owner, custody=custody, ordinal=ordinal, **observations)

            callback_called = False

            def forbidden_callback(_database):
                nonlocal callback_called
                callback_called = True

            with patch.object(
                validation_owner,
                "_validate_profile_lane_runtime_currentness_after_static",
                new=fail_only_stale_participant,
            ):
                with self.assertRaises(_MemoryActiveGenerationPinUnavailable) as raised:
                    _transaction(
                        stale_custody, recall, stale_lane, stale_admission, forbidden_callback
                    )

                self.assertFalse(callback_called)
                self.assertIsNone(raised.exception.__cause__)
                self.assertNotIn("raw lane-specific currentness failure", str(raised.exception))

                self._assert_sibling_read(recall, surviving_custody, surviving_lane)
                self.assertIn(stale_digest, revalidated_digests)
                self.assertIn(surviving_digest, revalidated_digests)
                _release_lane(surviving_custody, recall)
                _release_lane(stale_custody, recall)
            recall._revalidate_for_fanout()

    def _assert_released_database_rejects_work(
        self, custody, recall, admitted_lane, admission
    ) -> None:
        callback_called = False

        def forbidden_callback(_database: object) -> None:
            nonlocal callback_called
            callback_called = True

        with self.assertRaises(_MemoryActiveGenerationPinUnavailable):
            _transaction(custody, recall, admitted_lane, admission, forbidden_callback)
        self.assertFalse(callback_called)

    def _assert_sibling_read(self, recall, surviving_custody, surviving_lane) -> None:
        snapshot = _exercise_recall_database_lane(
            owner=recall,
            custody=surviving_custody,
            admitted_lane=surviving_lane,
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


@contextmanager
def _single_database_lane():
    with _database_profile(recall_count=1) as joined:
        recall, observe, custody, admitted_lane = _claim_one_recall_lane(joined)
        try:
            yield joined, recall, observe, custody, admitted_lane
        except BaseException:
            _revoke_coordinations(recall, observe)
            raise


@contextmanager
def _sibling_database_lanes():
    with _database_profile(recall_count=2) as joined:
        recall, observe, custodies, lanes = _claim_recall_lanes(joined, count=2)
        try:
            yield recall, custodies, lanes
        finally:
            for custody in custodies:
                with suppress(BaseException):
                    _release_lane(custody, recall)
            _revoke_coordinations(recall, observe)


def _revoke_coordinations(recall, observe) -> None:
    for coordination in (recall, observe):
        with suppress(BaseException):
            coordination._revoke()


def _release_lane(custody, recall) -> None:
    custody._release_after_invocation(
        _guard=_MEMORY_PROFILE_LANE_EXECUTION_CUSTODY_GUARD,
        prepared_owner=recall,
    )


def _transaction(custody, recall, admitted_lane, admission, work):
    return custody._with_profile_provider_database_transaction_for_claimed_effect(
        _guard=_MEMORY_PROFILE_LANE_EXECUTION_CUSTODY_GUARD,
        prepared_owner=recall,
        admitted_lane=admitted_lane,
        admission=admission,
        work=work,
    )
