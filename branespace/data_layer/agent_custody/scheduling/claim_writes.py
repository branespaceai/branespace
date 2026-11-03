"""One fixed claim publication inside its caller's unchanged individual writer."""

from branespace.data_layer.agent_custody.scheduling import claim_custody
from branespace.data_layer.transactions.phase import _ClosedWriterExit
from branespace.kernel.domain.agents.scheduling.claims import ScheduleClaimPlan, plan_claim
from branespace.kernel.domain.agents.scheduling.records import ScheduleConflict
from branespace.kernel.services.branes.resource_ownership import record_resource_ownership
from branespace.kernel.services.branes.service import BraneRegistryService


def apply_claim(store, facts, plan, *, scope, engine):
    if type(plan) is not ScheduleClaimPlan:
        raise ScheduleConflict("An exact schedule claim plan is required.")
    # Revalidate closed primitive fields before comparing caller-supplied values.
    # No callable, subclass or arbitrary mapping enters the fixed write body.
    ScheduleClaimPlan.__post_init__(plan)
    if plan != plan_claim(facts):
        raise ScheduleConflict("Schedule claim plan differs from its acquired facts.")
    phase, definition = claim_custody.consume(store, scope, facts)
    if definition.get("schedule_id") != facts.request.expected.schedule_id:
        raise ScheduleConflict("Schedule claim definition belongs to another task.")
    store._writer(scope)
    owner = (
        None
        if engine == "sqlite"
        else _ClosedWriterExit(store._transactions, scope, command_phase=phase)
    )
    try:
        # Preserve the existing canonical event order and all native projection
        # routines. The original proof, not a new caller checkpoint, supplies CAS.
        store._write(plan.schedule, facts.current, definition)
        store._create_brane(plan.occurrence.occurrence_id, "occurrence")
        store._write(plan.occurrence, None, definition)
        # SQLite's writer witness is local and its scope has a different native
        # shape. Keep ordinary guards there; acknowledge only these known writes
        # before the existing ownership command starts its own guarded body.
        phase.accept_owned_writes(scope)
        session = phase.session
        record_resource_ownership(
            registry=BraneRegistryService(
                branes=session.branes,
                relations=session.relations,
                events=session.events,
                transactions=session.transactions,
            ),
            ownership=session.ownership,
            transaction_scope=scope,
            principal_scope=facts.request.principal,
            resource_id=plan.occurrence.occurrence_id,
            actor_id="local.node.operator",
        )
        phase.accept_owned_writes(scope)
        if owner is not None:
            owner.observe_command(phase.checkpoint(scope))
        return plan.occurrence
    finally:
        if owner is not None:
            owner.close()
