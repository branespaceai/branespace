"""SQLite claim proof across more than one bounded historical graph chunk."""

from contextlib import closing
from dataclasses import replace
from datetime import timedelta
from unittest.mock import patch
from uuid import UUID, uuid4, uuid5

from branespace.data_layer.sqlite.database.manager import connect_existing_database
from branespace.data_layer.sqlite.runtime.history import SQLiteHistoryStore
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.kernel.domain.agents.scheduling.contract import timestamp
from branespace.kernel.domain.agents.scheduling.records import Occurrence, ScheduleConflict
from branespace.kernel.domain.agents.sessions.deletion import permanent_exclusions_digest
from branespace.kernel.domain.substrate.storage import CoreAnchorEnrollment, CoreHistoryTransition
from tests.support.agents.scheduling.claims import claim_writer, current_task


def _publish_fixture_history(provider):
    # Operator fixture publication exercises the real canonical receipt/graph;
    # this is not a restore workflow or a runtime history-adoption path.
    with closing(connect_existing_database(provider.path)) as connection:
        transactions = SQLiteUnitOfWork(connection)
        history = SQLiteHistoryStore(connection, transactions)
        with transactions.transaction() as scope:
            previous = history.current(scope=scope)
            if previous.anchor_id is None:
                previous = history.enroll_anchor(
                    CoreAnchorEnrollment(previous.identity, str(uuid4()), "a" * 64), scope=scope
                )
            head = connection.execute(
                "SELECT id, sequence FROM events ORDER BY sequence DESC LIMIT 1"
            ).fetchone()
            return history.publish(
                CoreHistoryTransition(
                    previous.identity,
                    str(uuid4()),
                    "b" * 64,
                    previous.history_id,
                    1,
                    previous.history_id,
                    head["id"],
                    head["sequence"],
                    str(uuid4()),
                    2_000_000_001,
                    "c" * 64,
                    "d" * 64,
                    "e" * 64,
                    "f" * 64,
                    permanent_exclusions_digest(()),
                    previous.anchor_id,
                    previous.anchor_digest,
                ),
                scope=scope,
            )


def historical_chunks_are_complete(case):
    case.save()
    task = current_task(case)
    ids = []
    with case.service.transaction() as store:
        for index in range(101):
            due = timestamp(case.now + timedelta(hours=index + 1))
            key = str(uuid5(UUID(task.definition_id), due))
            store.put(Occurrence(key, task.definition_id, 1, due, "claimed"))
            ids.append(key)
    provider = case.service.execution.provider
    history = _publish_fixture_history(provider)
    provider = replace(provider, expected_history=history)
    case.service.execution = replace(
        case.service.execution, provider=provider, expected_history=history
    )
    case.schedule = str(uuid4())
    case.save()
    case.now += timedelta(hours=1)
    task = current_task(case)
    with claim_writer(case, task) as (session, scope, facts, plan):
        case.assertEqual(facts.active, ())
        case.assertEqual(plan.occurrence.state, "claimed")
    # A corrupted final key lies beyond the first 100-row acquisition. Its
    # historical status cannot hide the missing canonical projection witness.
    with provider.session() as session, session.transaction():
        session._connection.execute(
            "DELETE FROM scheduled_occurrences WHERE occurrence_id=?", (max(ids),)
        )
    with case.assertRaises(ScheduleConflict), claim_writer(case, task):
        case.fail("Incomplete historical evidence must fail before a write.")


def calendar_history_change_does_not_pause_new_history(case, *, advance=False):
    from branespace.app.services.agents.scheduling.claims import claim_due
    from branespace.kernel.ports.agents.conversation_storage import ConversationStorageError

    case.save()
    case.now += timedelta(hours=1)
    provider = replace(case.service.execution.provider, expected_history=None)
    case.service.execution = replace(case.service.execution, provider=provider)
    original = case.service.planner.next

    def replaced_history(*arguments):
        _publish_fixture_history(provider)
        return original(*arguments)

    with (
        patch.object(case.service.planner, "next", side_effect=replaced_history),
        case.assertRaises(ConversationStorageError),
    ):
        if advance:
            case.service.advance_missed()
        else:
            claim_due(case.service)
    with closing(connect_existing_database(provider.path)) as connection:
        task = connection.execute("SELECT state,revision FROM scheduled_tasks").fetchone()
        case.assertEqual(dict(task), {"state": "active", "revision": 1})
        case.assertEqual(
            connection.execute("SELECT COUNT(*) FROM scheduled_occurrences").fetchone()[0], 0
        )
