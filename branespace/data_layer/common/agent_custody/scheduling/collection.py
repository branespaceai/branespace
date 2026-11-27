"""Complete bounded schedule acquisition for ordinary private application reads."""

from branespace.data_layer.common.agent_custody.scheduling.definition_reads import read_definitions
from branespace.data_layer.common.agent_custody.scheduling.graph import ScheduleGraph
from branespace.data_layer.common.agent_custody.scheduling.inventory import (
    occurrence_ids,
    schedule_ids,
)
from branespace.data_layer.common.agent_custody.scheduling.native import ScheduleCollectionReader
from branespace.kernel.domain.agents.scheduling.collections import (
    ScheduleCollectionFacts,
    ScheduleCollectionRequest,
    ScheduleInspectionFacts,
    ScheduleOccurrenceFacts,
)
from branespace.kernel.domain.agents.scheduling.records import ScheduleConflict


def read_collection(store, request, engine):
    if type(request) is not ScheduleCollectionRequest:
        raise ScheduleConflict("An exact schedule collection request is required.")
    reader = ScheduleCollectionReader(store, engine)
    parents = schedule_ids(reader, request)
    if not parents:
        return ScheduleCollectionFacts(request, (), None)
    children = occurrence_ids(reader, parents, request.occurrence_limit)
    graph = ScheduleGraph(
        reader,
        request.principal,
        parents,
        tuple(dict.fromkeys(key for keys in children.values() for key in keys)),
    )
    selected = []
    for key in parents:
        schedule = graph.values[key]
        if schedule.state == "deleted":
            raise ScheduleConflict("Schedule inventory is inconsistent.")
        if request.due_at is not None and (
            schedule.state != "active"
            or schedule.next_at > request.due_at
            or graph.cutoff is not None
            and graph.events[schedule.definition_id].sequence <= graph.cutoff
        ):
            # Historical candidates are proved before exclusion, just as the
            # existing due scan does. Their command bodies are not executed or
            # required for a no-work observation.
            continue
        selected.append(key)
    definitions = read_definitions(
        reader,
        {
            graph.values[key].definition_id: graph.definitions[graph.values[key].definition_id]
            for key in selected
        },
    )
    values = []
    for key in selected:
        schedule = graph.values[key]
        occurrences = []
        for occurrence_id in children[key]:
            occurrence = graph.values[occurrence_id]
            definition = graph.definitions[occurrence.definition_id]
            if definition["schedule_id"] != key:
                raise ScheduleConflict("Occurrence inventory is inconsistent.")
            occurrences.append(
                ScheduleOccurrenceFacts(
                    occurrence,
                    graph.events[occurrence.definition_id].sequence,
                    graph.deleted[occurrence_id],
                )
            )
        values.append(
            ScheduleInspectionFacts(
                schedule,
                definitions[schedule.definition_id],
                graph.events[schedule.definition_id].sequence,
                tuple(occurrences),
            )
        )
    return ScheduleCollectionFacts(request, tuple(values), graph.cutoff)
