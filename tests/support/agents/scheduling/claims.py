"""Portable real-writer proof of exact schedule claim facts and their custody."""

from contextlib import contextmanager
from dataclasses import replace
from datetime import timedelta
from unittest.mock import patch

from branespace.app.services.agents.sessions.lifecycle.personal_storage import (
    require_personal_scope,
)
from branespace.kernel.domain.agents.scheduling.claims import ScheduleClaimRequest, plan_claim
from branespace.kernel.domain.agents.scheduling.contract import timestamp
from branespace.kernel.ports.substrate.transactions import TransactionScopeError


@contextmanager
def claim_writer(case, task, *, maximum=4, already_claimed=0):
    provider = getattr(case, "_claim_proof_provider", None)
    if provider is None:
        original = case.service.execution.provider
        with original.session(readonly=True) as session, session.read_snapshot():
            history = session.history.current()
        provider = case._claim_proof_provider = replace(original, expected_history=history)
    with (
        provider.phase_session() as owner,
        owner.admitted_transaction() as (session, scope, _history),
    ):
        request = ScheduleClaimRequest(
            require_personal_scope(session),
            task,
            timestamp(case.now + timedelta(hours=1)),
            maximum,
            already_claimed,
        )
        facts = session.schedules.read_claim_facts(request, scope=scope)
        yield session, scope, facts, plan_claim(facts)


def current_task(case):
    with case.service.transaction(readonly=True) as store:
        return store.get(case.schedule)


def preserves_claim_and_busy_skip(case):
    case.save()
    case.now += timedelta(hours=1)
    with claim_writer(case, current_task(case)) as (session, scope, facts, plan):
        first = session.schedules.apply_claim(facts, plan, scope=scope)
    case.assertEqual(first.state, "claimed")
    case.now += timedelta(hours=1)
    with claim_writer(case, current_task(case)) as (session, scope, facts, plan):
        case.assertEqual(tuple(item.occurrence for item in facts.active), (first,))
        skipped = session.schedules.apply_claim(facts, plan, scope=scope)
    case.assertEqual((skipped.state, skipped.reason), ("skipped", "Previous run is still active."))
    with case.service.transaction(readonly=True) as store:
        case.assertEqual(store.occurrence(first.occurrence_id), first)
        case.assertEqual(store.occurrence(skipped.occurrence_id), skipped)
        case.assertEqual(store.get(case.schedule).revision, 3)


def rejects_substitution_and_changed_writer(case):
    case.save()
    case.now += timedelta(hours=1)
    task = current_task(case)
    with (
        claim_writer(case, task) as (session, scope, first, plan),
        case.assertRaises(TransactionScopeError),
    ):
        session.schedules.apply_claim(replace(first), plan, scope=scope)
    with (
        claim_writer(case, task) as (session, scope, _fresh, plan),
        case.assertRaises(TransactionScopeError),
    ):
        session.schedules.apply_claim(first, plan, scope=scope)
    with (
        case.assertRaises(TransactionScopeError),
        claim_writer(case, task) as (session, scope, facts, plan),
    ):
        session.events.append_in_current_transaction(
            scope=scope,
            event_type="test.scheduler.changed",
            source="test.scheduler",
            actor_id=None,
            payload={},
        )
        session.schedules.apply_claim(facts, plan, scope=scope)
    case.assertEqual(current_task(case), task)
    case.assertEqual(case.service.snapshot()[0]["occurrences"], [])


def uncertain_commit_is_not_dispatchable(case):
    from branespace.app.services.agents.scheduling import claims
    from branespace.kernel.ports.substrate.transactions import TransactionCommitOutcomeUnknownError

    case.save()
    case.now += timedelta(hours=1)
    original = claims.claim_session

    @contextmanager
    def lost_acknowledgement(execution, *, expected_history):
        with original(execution, expected_history=expected_history) as writer:
            yield writer
        raise TransactionCommitOutcomeUnknownError("Synthetic lost claim acknowledgement.")

    with patch.object(claims, "claim_session", lost_acknowledgement):
        case.assertEqual(claims.claim_due(case.service), [])
    (task,) = case.service.snapshot()
    case.assertEqual(len(task["occurrences"]), 1)
    case.assertEqual(task["occurrences"][0]["state"], "claimed")
    case.assertEqual(claims.claim_due(case.service), [])
    case.assertEqual(case.service.snapshot()[0]["occurrences"], task["occurrences"])


def generic_initial_provider_claims_observed_history(case):
    from branespace.app.services.agents.scheduling.claims import claim_due

    case.save()
    case.now += timedelta(hours=1)
    provider = replace(case.service.execution.provider, expected_history=None)
    case.service.execution = replace(case.service.execution, provider=provider)
    (claimed,) = claim_due(case.service)
    case.assertEqual(claimed.state, "claimed")
    case.assertEqual(case.service.snapshot()[0]["occurrences"][0]["state"], "claimed")
