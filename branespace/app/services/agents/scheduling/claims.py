"""Individual scheduled claim composition over complete facts and fixed writes."""

from branespace.app.services.agents.scheduling.storage import claim_session
from branespace.kernel.domain.agents.scheduling.claims import ScheduleClaimRequest, plan_claim
from branespace.kernel.domain.agents.scheduling.contract import timestamp
from branespace.kernel.domain.agents.scheduling.records import ScheduleConflict


def claim_due(service, *, maximum=4):
    if type(maximum) is not int or not 0 <= maximum <= 4:
        raise ScheduleConflict("Invalid scheduled run capacity.")
    now = timestamp(service.clock())
    with service.transaction(readonly=True) as store:
        collection = store.read_collection(due_at=now, occurrence_limit=0)
        if not collection.schedules:
            return []
        session = store.context.session
        history = session.require_observed_history(session.admitted_history)
    claims = []
    for item in collection.schedules:
        task, definition = item.schedule, item.definition
        try:
            # Calendar remains the same independent pure capability, with no
            # database lease or captured command content crossing its boundary.
            due = service.planner.next(definition["provider_id"], definition["rule"], now)
            with claim_session(service.execution, expected_history=history) as (
                store,
                scope,
                principal,
            ):
                facts = store.read_claim_facts(
                    ScheduleClaimRequest(principal, task, due, maximum, len(claims)), scope=scope
                )
                plan = plan_claim(facts)
                if plan is None:
                    continue
                occurrence = store.apply_claim(facts, plan, scope=scope)
            # Dispatch requires acknowledged commit and successful owner exit.
            # An uncertain occurrence stays durable/inspectable, never returned
            # as dispatchable merely because its writer body ran successfully.
            if occurrence.state == "claimed":
                claims.append(occurrence)
        except Exception:
            service._pause_unavailable(task, expected_history=history)
    return claims
