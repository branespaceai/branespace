from __future__ import annotations

from typing import Any
from uuid import uuid4

from branespace.app.services.memory.operation_coordination.active_generation.admission import (
    _MEMORY_PROFILE_LANE_EXECUTION_CUSTODY_GUARD,
)
from branespace.app.services.memory.provider_databases.corpus_binding import recall_corpus_binding
from branespace.app.services.memory.provider_databases.dtos import (
    MemoryProviderDatabaseOperationSnapshot,
)
from branespace.plugin_api.memory.corpus_v1 import MemoryCorpusUnavailable
from tests.support.memory.profiles.profile_coordination import _joined_fixture, _prepare_joined
from tests.support.memory.providers.provider_database import _grant_exact_authority


def _database_profile(
    *, recall_count: int, observe_count: int = 0, no_persistence_observe: bool = False
):
    return _joined_fixture(
        recall_count=recall_count,
        observe_count=observe_count,
        no_persistence_observe=no_persistence_observe,
        with_memory_provider_databases=True,
    )


def _recall_corpus_binding(lane):
    return recall_corpus_binding(lane.participant, str(uuid4()), None)


def _read_recall_items(database):
    if database.snapshot().generation is None:
        return ()
    return tuple(candidate.item.memory_id for candidate in database.read_page())


class _FatalProbe(BaseException):
    pass


class MemoryProfileProviderDatabaseAdmissionSupport:
    def _assert_provider_unavailable(self, work: object) -> None:
        with self.assertRaises(MemoryCorpusUnavailable) as raised:
            work()  # type: ignore[operator]
        self.assertEqual(str(raised.exception), "Memory corpus operation is unavailable.")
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


def _prepare_recall_database(custody, recall, admitted_lane):
    return custody._prepare_profile_provider_database_for_claimed_effect(
        _guard=_MEMORY_PROFILE_LANE_EXECUTION_CUSTODY_GUARD,
        prepared_owner=recall,
        admitted_lane=admitted_lane,
    )


def _activate_recall_database(custody, recall, admitted_lane, admission):
    return custody._activate_profile_provider_database_for_claimed_effect(
        _guard=_MEMORY_PROFILE_LANE_EXECUTION_CUSTODY_GUARD,
        prepared_owner=recall,
        corpus_binding=_recall_corpus_binding(admitted_lane),
        admitted_lane=admitted_lane,
        admission=admission,
    )


def _activate_recall_database_with_terminal_claim(joined: object):
    recall, observe, custody, admitted_lane = _claim_one_recall_lane(joined)
    admission = _prepare_recall_database(custody, recall, admitted_lane)
    terminal_claim = (
        custody._activate_profile_provider_database_and_retain_terminal_claim_for_claimed_effect(
            _guard=_MEMORY_PROFILE_LANE_EXECUTION_CUSTODY_GUARD,
            prepared_owner=recall,
            corpus_binding=_recall_corpus_binding(admitted_lane),
            admitted_lane=admitted_lane,
            admission=admission,
        )
    )
    rows = custody._with_profile_provider_database_transaction_for_claimed_effect(
        _guard=_MEMORY_PROFILE_LANE_EXECUTION_CUSTODY_GUARD,
        prepared_owner=recall,
        admitted_lane=admitted_lane,
        admission=admission,
        work=_read_recall_items,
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
    admission = _prepare_recall_database(custody, owner, admitted_lane)
    _activate_recall_database(custody, owner, admitted_lane, admission)
    rows = custody._with_profile_provider_database_transaction_for_claimed_effect(
        _guard=_MEMORY_PROFILE_LANE_EXECUTION_CUSTODY_GUARD,
        prepared_owner=owner,
        admitted_lane=admitted_lane,
        admission=admission,
        work=_read_recall_items,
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
