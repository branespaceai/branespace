"""One writer's complete active-history scan, streamed in bounded graph sets."""

from branespace.data_layer.common.agent_custody.scheduling import claim_custody
from branespace.data_layer.common.agent_custody.scheduling.graph import ScheduleGraph
from branespace.data_layer.common.agent_custody.scheduling.native import ScheduleCollectionReader
from branespace.kernel.domain.agents.scheduling.claims import (
    ScheduleActiveOccurrence,
    ScheduleClaimFacts,
    ScheduleClaimRequest,
)
from branespace.kernel.domain.agents.scheduling.records import (
    ACTIVE_OCCURRENCES,
    Schedule,
    ScheduleConflict,
    identity,
)


def _active_batches(reader):
    """Keyset over the complete union; never buffer all historical candidates."""
    collations = {
        "sqlite": "BINARY",
        "postgresql": '"C"',
        "mysql": "utf8mb4_0900_bin",
        "oracle": "BINARY",
        "sqlserver": "Latin1_General_100_BIN2_UTF8",
    }
    key = "item_id COLLATE " + collations[reader.engine]
    order = (
        f"CASE WHEN item_id IS NULL THEN 0 ELSE 1 END,{key}"
        if reader.engine in ("mysql", "sqlserver")
        else key + " NULLS FIRST"
    )
    anomaly = " OR record_id IS NULL" if reader.engine in ("mysql", "oracle", "sqlserver") else ""
    after = None
    while True:
        selected = "SELECT item_id FROM candidates"
        parameters = {}
        if after is not None:
            selected += f" WHERE {key}>{reader.bind('after')} OR item_id IS NULL"
            parameters["after"] = after
        selected += " ORDER BY " + order
        query = (
            "WITH candidates AS (SELECT record_id AS item_id FROM "
            + reader.table("scheduled_current_events")
            + " WHERE kind='occurrence' AND (state IN ('claimed','running')"
            + anomaly
            + ")"
            " UNION SELECT occurrence_id AS item_id FROM "
            + reader.table("scheduled_occurrences")
            + " WHERE state IN ('claimed','running')), "
            "claim_page AS (" + reader.bounded(selected, 100) + ") "
            "SELECT item_id FROM claim_page ORDER BY " + order
        )
        batch = tuple(identity(row["item_id"]) for row in reader.read(query, parameters, limit=100))
        yield batch
        if len(batch) < 100:
            break
        after = batch[-1]


def read_claim(store, request, *, scope, engine):
    if type(request) is not ScheduleClaimRequest:
        raise ScheduleConflict("An exact schedule claim request is required.")
    phase, checkpoint = claim_custody.begin(store, scope)
    reader = ScheduleCollectionReader(store, engine)
    target = request.expected.schedule_id
    rows = reader.selected("scheduled_tasks", "schedule_id", (target,))
    current = (
        None
        if not rows
        else Schedule(**{name: rows[0][name] for name in Schedule.__dataclass_fields__})
    )
    if current is None:
        # Complete absence, including canonical and brane witnesses, is checked
        # by the existing owner before returning a stale-selection result.
        current = store.get(target)
        if current is not None:
            raise ScheduleConflict("Schedule claim projection changed within its writer.")
        facts = ScheduleClaimFacts(request, None, (), None, None, None)
        return claim_custody.seal(store, scope, phase, checkpoint, facts, {})
    if current != request.expected:
        graph = ScheduleGraph(reader, request.principal, (target,), ())
        definition = graph.definitions[current.definition_id]
        facts = ScheduleClaimFacts(
            request,
            graph.values[target],
            (),
            graph.events[current.definition_id].sequence,
            graph.cutoff,
            None,
        )
        return claim_custody.seal(store, scope, phase, checkpoint, facts, definition)
    active, observed = [], None
    first = True
    for batch in _active_batches(reader):
        if first or batch:
            graph = ScheduleGraph(reader, request.principal, (target,) if first else (), batch)
            if first:
                current = graph.values[target]
                definition = graph.definitions[current.definition_id]
                observed = graph.cutoff, graph.events[current.definition_id].sequence
            elif graph.cutoff != observed[0]:
                raise ScheduleConflict("Schedule claim history changed within its writer.")
            for key in batch:
                occurrence = graph.values[key]
                if occurrence.state not in ACTIVE_OCCURRENCES:
                    raise ScheduleConflict("Occurrence inventory is inconsistent.")
                sequence = graph.events[occurrence.definition_id].sequence
                if graph.cutoff is not None and sequence <= graph.cutoff:
                    continue
                active.append(
                    ScheduleActiveOccurrence(
                        occurrence, graph.definitions[occurrence.definition_id]["schedule_id"]
                    )
                )
                if len(active) > 100:
                    raise ScheduleConflict("Active occurrence inventory exceeds its bound.")
            first = False
    # A terminal occurrence with the same deterministic identity cannot be
    # hidden by the active-only selector or overwritten as a fresh claim.
    existing = store.occurrence(request.occurrence_id)
    facts = ScheduleClaimFacts(request, current, tuple(active), observed[1], observed[0], existing)
    return claim_custody.seal(store, scope, phase, checkpoint, facts, definition)
