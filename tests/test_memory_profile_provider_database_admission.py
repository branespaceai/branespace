from __future__ import annotations

import asyncio
import copy
import json
import pickle
import tempfile
import unittest
from contextlib import closing, suppress
from dataclasses import fields, replace
from pathlib import Path
from threading import Event, Thread
from typing import Any
from unittest.mock import patch

from branespace.app.services.memory_operations import active_generation_pins
from branespace.app.services.memory_operations import database_facets as generic_database_facets
from branespace.app.services.memory_operations import plans as memory_plans
from branespace.app.services.memory_operations.active_generation_pin_values import (
    _MemoryActiveGenerationPinUnavailable,
)
from branespace.app.services.memory_operations.active_generation_pins import (
    _MEMORY_PROFILE_LANE_EXECUTION_CUSTODY_GUARD,
    _PreparedMemoryProfileProviderDatabaseAdmission,
)
from branespace.app.services.memory_operations.profile_coordination import (
    _MemoryProfileCoordinationUnavailable,
)
from branespace.app.services.memory_provider_databases import commands as database_commands
from branespace.app.services.memory_provider_databases import queries as database_queries
from branespace.app.services.memory_provider_databases.dtos import (
    MemoryProviderDatabaseOperationSnapshot,
    MemoryProviderDatabaseSessionMode,
    MemoryProviderDatabaseSessionOutcome,
)
from branespace.data_layer.sqlite.database.manager import connect_database, database_path
from branespace.data_layer.sqlite.events.store import SQLiteEventStore
from branespace.data_layer.sqlite.permissions.scoped_store import (
    SQLiteScopedPermissionGrantStore,
)
from branespace.data_layer.sqlite.plugins.provider_database import (
    MEMORY_PROVIDER_DATABASE_UNAVAILABLE_REASON,
    MemoryProviderDatabaseUnavailable,
)
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.kernel.domain.permissions import RiskClass
from branespace.kernel.services.permissions.scoped_grants import ScopedPermissionGrantService
from tests.test_memory_profile_finalized_coordination import (
    _build_join_fixture,
    _prepare_joined,
)
from tests.test_memory_profile_lane_execution_custody import (
    profile_fixtures_total_provider_calls,
)


class _FatalProbe(BaseException):
    pass


class MemoryProfileProviderDatabaseAdmissionTests(unittest.TestCase):
    def test_exact_token_is_one_shot_and_release_rejects_retained_database_authority(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            joined = _build_join_fixture(
                Path(tmpdir),
                recall_count=1,
                observe_count=0,
                activate_memory_steward=True,
                with_memory_provider_databases=True,
            )
            try:
                recall, observe, custody, admitted_lane = _claim_one_recall_lane(joined)
                participant = admitted_lane.participant
                operation_nonce = admitted_lane.operation_nonce
                forbidden = AssertionError("profile database admission used a generic seam")
                with (
                    patch.object(memory_plans, "_validate_caller", side_effect=forbidden),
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
                        generic_database_facets,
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
                self.assertEqual(profile_fixtures_total_provider_calls(joined), 0)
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
                activate_memory_steward=True,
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
                activate_memory_steward=True,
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
                activate_memory_steward=True,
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

                with (
                    patch.object(
                        active_generation_pins,
                        "_revalidate_prepared_memory_profile_provider_database",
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
                    activate_memory_steward=True,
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
                            active_generation_pins,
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
                activate_memory_steward=True,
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

                original_revalidate = (
                    active_generation_pins._require_prepared_memory_profile_participant_current
                )
                revalidated_digests: list[str] = []

                def fail_only_stale_participant(*, participant: Any, **kwargs: Any) -> None:
                    participant_digest = participant.binding.digest
                    revalidated_digests.append(participant_digest)
                    if participant_digest == stale_digest:
                        raise RuntimeError("raw lane-specific currentness failure")
                    original_revalidate(participant=participant, **kwargs)

                with patch.object(
                    active_generation_pins,
                    "_require_prepared_memory_profile_participant_current",
                    side_effect=fail_only_stale_participant,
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

    def test_repeated_mint_fails_closed_and_revokes_the_first_token(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            joined = _build_join_fixture(
                Path(tmpdir),
                recall_count=1,
                observe_count=0,
                activate_memory_steward=True,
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
                self.assertEqual(profile_fixtures_total_provider_calls(joined), 0)
                observe._revoke()
            finally:
                asyncio.run(joined.fixture.mounted_runtime.stop())

    def test_repeated_activation_fails_closed_without_returning_an_operation(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            joined = _build_join_fixture(
                Path(tmpdir),
                recall_count=1,
                observe_count=0,
                activate_memory_steward=True,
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
                        admitted_lane=admitted_lane,
                        admission=admission,
                    ),
                    None,
                )
                with self.assertRaises(_MemoryActiveGenerationPinUnavailable):
                    custody._activate_profile_provider_database_for_claimed_effect(
                        _guard=_MEMORY_PROFILE_LANE_EXECUTION_CUSTODY_GUARD,
                        prepared_owner=recall,
                        admitted_lane=admitted_lane,
                        admission=admission,
                    )
                with self.assertRaises(_MemoryProfileCoordinationUnavailable):
                    recall._revalidate_for_fanout()
                self.assertEqual(profile_fixtures_total_provider_calls(joined), 0)
                observe._revoke()
            finally:
                asyncio.run(joined.fixture.mounted_runtime.stop())

    def test_non_boolean_close_mode_poison_revokes_live_coordination(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            joined = _build_join_fixture(
                Path(tmpdir),
                recall_count=1,
                observe_count=0,
                activate_memory_steward=True,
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
                activate_memory_steward=True,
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
                    active_generation_pins._MemoryProfileProviderDatabaseActivationAttempt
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
                activate_memory_steward=True,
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
                self.assertEqual(profile_fixtures_total_provider_calls(joined), 0)
                observe._revoke()
            finally:
                asyncio.run(joined.fixture.mounted_runtime.stop())

    def test_cross_lane_token_substitution_fails_closed(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            joined = _build_join_fixture(
                Path(tmpdir),
                recall_count=2,
                observe_count=0,
                activate_memory_steward=True,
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
                self.assertEqual(profile_fixtures_total_provider_calls(joined), 0)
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
                admitted_lane=lane,
                admission=admission,
            )

        for substitution in ("forged_exact_type", "cross_lane"):
            with self.subTest(substitution=substitution), tempfile.TemporaryDirectory() as tmpdir:
                joined = _build_join_fixture(
                    Path(tmpdir),
                    recall_count=2,
                    observe_count=0,
                    activate_memory_steward=True,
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
                            active_generation_pins._MemoryProfileProviderDatabaseTransactionAttempt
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
                activate_memory_steward=True,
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
                        active_generation_pins,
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
                self.assertEqual(profile_fixtures_total_provider_calls(joined), 0)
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
                activate_memory_steward=True,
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
                        active_generation_pins,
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
                self.assertEqual(profile_fixtures_total_provider_calls(joined), 0)
                recall._revoke()
            finally:
                asyncio.run(joined.fixture.mounted_runtime.stop())

    def test_concurrent_mint_returns_no_token_and_poison_revokes_coordination(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            joined = _build_join_fixture(
                Path(tmpdir),
                recall_count=1,
                observe_count=0,
                activate_memory_steward=True,
                with_memory_provider_databases=True,
            )
            entered = Event()
            release = Event()
            tokens: list[object] = []
            failures: list[BaseException] = []
            try:
                recall, observe, custody, admitted_lane = _claim_one_recall_lane(joined)
                original_prepare = active_generation_pins._prepare_memory_profile_provider_database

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
                    active_generation_pins,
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
                self.assertEqual(profile_fixtures_total_provider_calls(joined), 0)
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
                activate_memory_steward=True,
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
                original_open = active_generation_pins._open_memory_profile_provider_database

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
                                admitted_lane=admitted_lane,
                                admission=admission,
                            )
                        )
                    except BaseException as error:
                        failures.append(error)

                with patch.object(
                    active_generation_pins,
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
                self.assertEqual(profile_fixtures_total_provider_calls(joined), 0)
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
                activate_memory_steward=True,
                with_memory_provider_databases=True,
            )
            try:
                recall, observe, custody, admitted_lane = _claim_one_recall_lane(joined)
                fatal = _FatalProbe()
                with (
                    patch.object(
                        active_generation_pins,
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
                self.assertEqual(profile_fixtures_total_provider_calls(joined), 0)
                observe._revoke()
            finally:
                asyncio.run(joined.fixture.mounted_runtime.stop())

    def _assert_provider_unavailable(self, work: object) -> None:
        with self.assertRaises(MemoryProviderDatabaseUnavailable) as raised:
            work()  # type: ignore[operator]
        self.assertEqual(str(raised.exception), MEMORY_PROVIDER_DATABASE_UNAVAILABLE_REASON)
        self.assertIsNone(raised.exception.__cause__)


def _claim_one_recall_lane(joined: object):
    recall, observe = _prepare_joined(joined)  # type: ignore[arg-type]
    recall._claim_for_fanout()
    custody = recall._ordered_lane_execution_custodies_for_fanout()[0]
    participant, _operation_nonce = custody._participant_and_operation_nonce_for_fanout(
        _guard=_MEMORY_PROFILE_LANE_EXECUTION_CUSTODY_GUARD,
        prepared_owner=recall,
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
    return recall, observe, custody, admitted_lane


def _claim_recall_lanes(joined: object, *, count: int):
    recall, observe = _prepare_joined(joined)  # type: ignore[arg-type]
    recall._claim_for_fanout()
    custodies = recall._ordered_lane_execution_custodies_for_fanout()
    if len(custodies) != count:
        raise AssertionError("unexpected Recall lane count")
    lanes = []
    for custody in custodies:
        participant, _operation_nonce = custody._participant_and_operation_nonce_for_fanout(
            _guard=_MEMORY_PROFILE_LANE_EXECUTION_CUSTODY_GUARD,
            prepared_owner=recall,
        )
        _grant_exact_authority(joined, participant)
        custody._claim_for_recall_execution(
            _guard=_MEMORY_PROFILE_LANE_EXECUTION_CUSTODY_GUARD,
            prepared_owner=recall,
        )
        lanes.append(
            custody._admitted_lane_for_effect(
                _guard=_MEMORY_PROFILE_LANE_EXECUTION_CUSTODY_GUARD,
                prepared_owner=recall,
            )
        )
    return recall, observe, custodies, tuple(lanes)


def _activate_recall_database_with_terminal_claim(joined: object):
    recall, observe, custody, admitted_lane = _claim_one_recall_lane(joined)
    admission = custody._prepare_profile_provider_database_for_claimed_effect(
        _guard=_MEMORY_PROFILE_LANE_EXECUTION_CUSTODY_GUARD,
        prepared_owner=recall,
        admitted_lane=admitted_lane,
    )
    terminal_claim = (
        custody._activate_profile_provider_database_and_retain_terminal_claim_for_claimed_effect(
            _guard=_MEMORY_PROFILE_LANE_EXECUTION_CUSTODY_GUARD,
            prepared_owner=recall,
            admitted_lane=admitted_lane,
            admission=admission,
        )
    )
    rows = custody._with_profile_provider_database_transaction_for_claimed_effect(
        _guard=_MEMORY_PROFILE_LANE_EXECUTION_CUSTODY_GUARD,
        prepared_owner=recall,
        admitted_lane=admitted_lane,
        admission=admission,
        work=lambda database: database.fetch_all("SELECT item_key FROM memory_items"),
    )
    if rows != ():
        raise AssertionError("unexpected Recall provider-database rows")
    return recall, observe, custody, admitted_lane, admission, terminal_claim


def _exercise_recall_database_lane(
    *,
    owner: Any,
    custody: Any,
    admitted_lane: Any,
) -> MemoryProviderDatabaseOperationSnapshot:
    admission = custody._prepare_profile_provider_database_for_claimed_effect(
        _guard=_MEMORY_PROFILE_LANE_EXECUTION_CUSTODY_GUARD,
        prepared_owner=owner,
        admitted_lane=admitted_lane,
    )
    custody._activate_profile_provider_database_for_claimed_effect(
        _guard=_MEMORY_PROFILE_LANE_EXECUTION_CUSTODY_GUARD,
        prepared_owner=owner,
        admitted_lane=admitted_lane,
        admission=admission,
    )
    rows = custody._with_profile_provider_database_transaction_for_claimed_effect(
        _guard=_MEMORY_PROFILE_LANE_EXECUTION_CUSTODY_GUARD,
        prepared_owner=owner,
        admitted_lane=admitted_lane,
        admission=admission,
        work=lambda database: database.fetch_all("SELECT item_key FROM memory_items"),
    )
    if rows != ():
        raise AssertionError("unexpected Recall provider-database rows")
    return custody._close_profile_provider_database_for_claimed_effect(
        _guard=_MEMORY_PROFILE_LANE_EXECUTION_CUSTODY_GUARD,
        prepared_owner=owner,
        admitted_lane=admitted_lane,
        admission=admission,
        interrupt=False,
    )


def _grant_exact_authority(joined: object, participant: Any) -> None:
    binding = participant.binding
    scope = participant.authority_scope
    app_home = joined.fixture.memory.app_home  # type: ignore[attr-defined]
    with closing(connect_database(database_path(app_home))) as connection:
        service = ScopedPermissionGrantService(
            grants=SQLiteScopedPermissionGrantStore(connection),
            events=SQLiteEventStore(connection),
            transactions=SQLiteUnitOfWork(connection),
        )
        service.grant(
            caller_plugin_id=binding.caller_plugin_id,
            capability_name=binding.capability_name,
            risk_class=RiskClass.HIGH,
            authority_scope_schema_id=scope.schema_id,
            authority_scope_digest=scope.digest,
            authority_scope=scope.payload,
            actor_id=None,
        )


if __name__ == "__main__":
    unittest.main()
