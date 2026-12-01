from __future__ import annotations

import asyncio
import copy
import json
import pickle
import tempfile
from contextlib import suppress
from dataclasses import fields, replace
from pathlib import Path
from typing import Any
from unittest.mock import patch
from uuid import uuid4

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
from branespace.app.services.memory.provider_databases.corpus_binding import recall_corpus_binding
from branespace.app.services.memory.provider_databases.dtos import (
    MemoryProviderDatabaseOperationSnapshot,
    MemoryProviderDatabaseSessionMode,
    MemoryProviderDatabaseSessionOutcome,
)
from tests.support.memory.profiles.profile_coordination import _build_join_fixture
from tests.support.memory.profiles.profile_scoped_callers import _total_memory_provider_calls

from .memory_profile_provider_database_admission_support import (
    _claim_one_recall_lane,
    _claim_recall_lanes,
    _exercise_recall_database_lane,
)


class MemoryProfileProviderDatabaseAdmissionCustodyCases:
    def test_exact_token_is_one_shot_and_release_rejects_retained_database_authority(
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
                    admission = custody._prepare_profile_provider_database_for_claimed_effect(
                        _guard=_MEMORY_PROFILE_LANE_EXECUTION_CUSTODY_GUARD,
                        prepared_owner=recall,
                        admitted_lane=admitted_lane,
                    )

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
                        custody._activate_profile_provider_database_for_claimed_effect(
                            _guard=_MEMORY_PROFILE_LANE_EXECUTION_CUSTODY_GUARD,
                            prepared_owner=recall,
                            admitted_lane=admitted_lane,
                            admission=admission,
                        ),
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
                        return database.fetch_all(  # type: ignore[attr-defined]
                            "SELECT item_key FROM memory_items"
                        )

                    self.assertEqual(
                        custody._with_profile_provider_database_transaction_for_claimed_effect(
                            _guard=_MEMORY_PROFILE_LANE_EXECUTION_CUSTODY_GUARD,
                            prepared_owner=recall,
                            admitted_lane=admitted_lane,
                            admission=admission,
                            work=read_items,
                        ),
                        (),
                    )
                    snapshot = custody._close_profile_provider_database_for_claimed_effect(
                        _guard=_MEMORY_PROFILE_LANE_EXECUTION_CUSTODY_GUARD,
                        prepared_owner=recall,
                        admitted_lane=admitted_lane,
                        admission=admission,
                        interrupt=False,
                    )
                    custody._release_after_invocation(
                        _guard=_MEMORY_PROFILE_LANE_EXECUTION_CUSTODY_GUARD,
                        prepared_owner=recall,
                    )

                self.assertIs(type(admission), _PreparedMemoryProfileProviderDatabaseAdmission)
                self.assertFalse(hasattr(admission, "__dict__"))
                self.assertEqual(type(admission).__slots__, ())
                self.assertEqual(operation_nonce, admitted_lane.operation_nonce)
                self.assertEqual(
                    participant.binding.digest, admitted_lane.participant.binding.digest
                )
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
                self._assert_provider_unavailable(
                    lambda: retained_sessions[0].fetch_all(  # type: ignore[attr-defined]
                        "SELECT item_key FROM memory_items"
                    )
                )
                generic_prepare.assert_not_called()
                generic_query_revalidation.assert_not_called()
                generic_command_revalidation.assert_not_called()
                generic_open.assert_not_called()
                generic_facet.assert_not_called()
                self.assertEqual(_total_memory_provider_calls(joined.fixture), 0)
                recall._revalidate_for_fanout()
                callback_called = False

                def forbidden_callback(_database: object) -> None:
                    nonlocal callback_called
                    callback_called = True

                with self.assertRaises(_MemoryActiveGenerationPinUnavailable):
                    custody._with_profile_provider_database_transaction_for_claimed_effect(
                        _guard=_MEMORY_PROFILE_LANE_EXECUTION_CUSTODY_GUARD,
                        prepared_owner=recall,
                        admitted_lane=admitted_lane,
                        admission=admission,
                        work=forbidden_callback,
                    )
                self.assertFalse(callback_called)
                recall._revalidate_for_fanout()
                recall._revoke()
                observe._revoke()
            finally:
                asyncio.run(joined.fixture.mounted_runtime.stop())

    def test_fieldless_token_cannot_be_cloned_serialized_or_replaced(self) -> None:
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
                custody._release_after_invocation(
                    _guard=_MEMORY_PROFILE_LANE_EXECUTION_CUSTODY_GUARD,
                    prepared_owner=recall,
                )
                recall._revoke()
                observe._revoke()
            finally:
                asyncio.run(joined.fixture.mounted_runtime.stop())

    def test_lane_release_interrupts_active_database_without_poisoning_coordination(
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
                admission = custody._prepare_profile_provider_database_for_claimed_effect(
                    _guard=_MEMORY_PROFILE_LANE_EXECUTION_CUSTODY_GUARD,
                    prepared_owner=recall,
                    admitted_lane=admitted_lane,
                )
                custody._activate_profile_provider_database_for_claimed_effect(
                    _guard=_MEMORY_PROFILE_LANE_EXECUTION_CUSTODY_GUARD,
                    prepared_owner=recall,
                    admitted_lane=admitted_lane,
                    admission=admission,
                )
                retained_sessions: list[Any] = []

                def retain_session(database: Any) -> tuple[object, ...]:
                    retained_sessions.append(database)
                    return database.fetch_all("SELECT item_key FROM memory_items")

                self.assertEqual(
                    custody._with_profile_provider_database_transaction_for_claimed_effect(
                        _guard=_MEMORY_PROFILE_LANE_EXECUTION_CUSTODY_GUARD,
                        prepared_owner=recall,
                        admitted_lane=admitted_lane,
                        admission=admission,
                        work=retain_session,
                    ),
                    (),
                )
                custody._release_after_invocation(
                    _guard=_MEMORY_PROFILE_LANE_EXECUTION_CUSTODY_GUARD,
                    prepared_owner=recall,
                )

                self.assertEqual(len(retained_sessions), 1)
                self._assert_provider_unavailable(
                    lambda: retained_sessions[0].fetch_all("SELECT item_key FROM memory_items")
                )
                callback_called = False

                def forbidden_callback(_database: Any) -> None:
                    nonlocal callback_called
                    callback_called = True

                with self.assertRaises(_MemoryActiveGenerationPinUnavailable):
                    custody._with_profile_provider_database_transaction_for_claimed_effect(
                        _guard=_MEMORY_PROFILE_LANE_EXECUTION_CUSTODY_GUARD,
                        prepared_owner=recall,
                        admitted_lane=admitted_lane,
                        admission=admission,
                        work=forbidden_callback,
                    )
                self.assertFalse(callback_called)
                recall._revalidate_for_fanout()
                recall._revoke()
                observe._revoke()
            finally:
                asyncio.run(joined.fixture.mounted_runtime.stop())

    def test_active_database_currentness_failure_is_sanitized_and_remains_lane_local(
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
                admission = custody._prepare_profile_provider_database_for_claimed_effect(
                    _guard=_MEMORY_PROFILE_LANE_EXECUTION_CUSTODY_GUARD,
                    prepared_owner=recall,
                    admitted_lane=admitted_lane,
                )
                custody._activate_profile_provider_database_for_claimed_effect(
                    corpus_binding=recall_corpus_binding(
                        admitted_lane.participant, str(uuid4()), None
                    ),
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
                custody._release_after_invocation(
                    _guard=_MEMORY_PROFILE_LANE_EXECUTION_CUSTODY_GUARD,
                    prepared_owner=recall,
                )
                recall._revalidate_for_fanout()
                observe._revoke()
            finally:
                asyncio.run(joined.fixture.mounted_runtime.stop())

    def test_provider_database_failures_do_not_revoke_sibling_recall_lanes(self) -> None:
        for phase in ("prepare", "activate", "currentness"):
            with self.subTest(phase=phase), tempfile.TemporaryDirectory() as tmpdir:
                joined = _build_join_fixture(
                    Path(tmpdir),
                    recall_count=2,
                    observe_count=0,
                    with_memory_provider_databases=True,
                )
                recall = observe = None
                custodies: tuple[Any, ...] = ()
                try:
                    recall, observe, custodies, lanes = _claim_recall_lanes(joined, count=2)
                    failed_custody, surviving_custody = custodies
                    failed_lane, surviving_lane = lanes
                    admission = None

                    if phase != "prepare":
                        admission = (
                            failed_custody._prepare_profile_provider_database_for_claimed_effect(
                                _guard=_MEMORY_PROFILE_LANE_EXECUTION_CUSTODY_GUARD,
                                prepared_owner=recall,
                                admitted_lane=failed_lane,
                            )
                        )
                    if phase == "currentness":
                        failed_custody._activate_profile_provider_database_for_claimed_effect(
                            _guard=_MEMORY_PROFILE_LANE_EXECUTION_CUSTODY_GUARD,
                            prepared_owner=recall,
                            admitted_lane=failed_lane,
                            admission=admission,
                        )

                    target_name = {
                        "prepare": "_prepare_memory_profile_provider_database",
                        "activate": "_open_memory_profile_provider_database",
                        "currentness": ("_revalidate_prepared_memory_profile_provider_database"),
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
                            failed_custody._prepare_profile_provider_database_for_claimed_effect(
                                _guard=_MEMORY_PROFILE_LANE_EXECUTION_CUSTODY_GUARD,
                                prepared_owner=recall,
                                admitted_lane=failed_lane,
                            )
                        elif phase == "activate":
                            failed_custody._activate_profile_provider_database_for_claimed_effect(
                                _guard=_MEMORY_PROFILE_LANE_EXECUTION_CUSTODY_GUARD,
                                prepared_owner=recall,
                                admitted_lane=failed_lane,
                                admission=admission,
                            )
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
                    failed_custody._release_after_invocation(
                        _guard=_MEMORY_PROFILE_LANE_EXECUTION_CUSTODY_GUARD,
                        prepared_owner=recall,
                    )
                    recall._revalidate_for_fanout()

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
                    surviving_custody._release_after_invocation(
                        _guard=_MEMORY_PROFILE_LANE_EXECUTION_CUSTODY_GUARD,
                        prepared_owner=recall,
                    )
                    recall._revalidate_for_fanout()
                finally:
                    if recall is not None:
                        for custody in custodies:
                            with suppress(BaseException):
                                custody._release_after_invocation(
                                    _guard=_MEMORY_PROFILE_LANE_EXECUTION_CUSTODY_GUARD,
                                    prepared_owner=recall,
                                )
                    for coordination in (recall, observe):
                        if coordination is not None:
                            with suppress(BaseException):
                                coordination._revoke()
                    asyncio.run(joined.fixture.mounted_runtime.stop())

    def test_persistent_lane_specific_currentness_failure_does_not_poison_sibling(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            joined = _build_join_fixture(
                Path(tmpdir),
                recall_count=2,
                observe_count=0,
                with_memory_provider_databases=True,
            )
            recall = observe = None
            custodies: tuple[Any, ...] = ()
            try:
                recall, observe, custodies, lanes = _claim_recall_lanes(joined, count=2)
                stale_custody, surviving_custody = custodies
                stale_lane, surviving_lane = lanes
                stale_digest = stale_lane.participant.binding.digest
                surviving_digest = surviving_lane.participant.binding.digest
                self.assertNotEqual(stale_digest, surviving_digest)

                stale_admission = (
                    stale_custody._prepare_profile_provider_database_for_claimed_effect(
                        _guard=_MEMORY_PROFILE_LANE_EXECUTION_CUSTODY_GUARD,
                        prepared_owner=recall,
                        admitted_lane=stale_lane,
                    )
                )
                stale_custody._activate_profile_provider_database_for_claimed_effect(
                    _guard=_MEMORY_PROFILE_LANE_EXECUTION_CUSTODY_GUARD,
                    prepared_owner=recall,
                    admitted_lane=stale_lane,
                    admission=stale_admission,
                )

                validation_owner = profile_validation._MemoryProfileValidationMixin
                original_revalidate = (
                    validation_owner._validate_profile_lane_runtime_currentness_after_static
                )
                revalidated_digests: list[str] = []

                def fail_only_stale_participant(
                    owner, *, custody, ordinal, runtime_observation
                ) -> None:
                    participant_digest = custody.participant.binding.digest
                    revalidated_digests.append(participant_digest)
                    if participant_digest == stale_digest:
                        raise RuntimeError("raw lane-specific currentness failure")
                    original_revalidate(
                        owner,
                        custody=custody,
                        ordinal=ordinal,
                        runtime_observation=runtime_observation,
                    )

                with patch.object(
                    validation_owner,
                    "_validate_profile_lane_runtime_currentness_after_static",
                    new=fail_only_stale_participant,
                ):
                    with self.assertRaises(_MemoryActiveGenerationPinUnavailable) as raised:
                        stale_custody._revalidate_active_profile_provider_database_for_claimed_effect(
                            _guard=_MEMORY_PROFILE_LANE_EXECUTION_CUSTODY_GUARD,
                            prepared_owner=recall,
                            admitted_lane=stale_lane,
                            admission=stale_admission,
                        )

                    self.assertIsNone(raised.exception.__cause__)
                    self.assertNotIn("raw lane-specific currentness failure", str(raised.exception))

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
                    self.assertIn(stale_digest, revalidated_digests)
                    self.assertIn(surviving_digest, revalidated_digests)
                    surviving_custody._release_after_invocation(
                        _guard=_MEMORY_PROFILE_LANE_EXECUTION_CUSTODY_GUARD,
                        prepared_owner=recall,
                    )
                    stale_custody._release_after_invocation(
                        _guard=_MEMORY_PROFILE_LANE_EXECUTION_CUSTODY_GUARD,
                        prepared_owner=recall,
                    )
                recall._revalidate_for_fanout()
            finally:
                if recall is not None:
                    for custody in custodies:
                        with suppress(BaseException):
                            custody._release_after_invocation(
                                _guard=_MEMORY_PROFILE_LANE_EXECUTION_CUSTODY_GUARD,
                                prepared_owner=recall,
                            )
                for coordination in (recall, observe):
                    if coordination is not None:
                        with suppress(BaseException):
                            coordination._revoke()
                asyncio.run(joined.fixture.mounted_runtime.stop())
