"""Pure exact record-layout plans shared by native storage adapters."""

import hashlib
from dataclasses import dataclass

from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes
from branespace.kernel.domain.domain_records.storage import (
    RecordSchemaApprovalChanged,
    RecordSchemaPreparationInputs,
    RecordSchemaRequest,
    RecordSchemaUnavailable,
)
from branespace.kernel.domain.extensions.plugins import (
    PLUGIN_ACTIVATION_FAILED_EVENT_TYPE,
    PLUGIN_ACTIVATION_SUCCEEDED_EVENT_TYPE,
    PLUGIN_DISABLED_EVENT_TYPE,
    PLUGIN_ENABLED_EVENT_TYPE,
    PLUGIN_INSTALLED_EVENT_TYPE,
    PLUGIN_RELEASE_REPLACED_EVENT_TYPE,
    PLUGIN_UNINSTALLED_EVENT_TYPE,
)
from branespace.kernel.ports.substrate.events import EventReadWindow

from .layout import COMPILER_ID, compile_record_layout

EVENT_SOURCE = "kernel.storage.plugin_record_schema"
LAYOUT_BRANE_TYPE = "kernel.plugin.record_schema_layout"
PREPARATION_BRANE_TYPE = "kernel.plugin.record_schema_preparation"


def preparation_inputs(session, plugin_id, revision, history, *, activation_failure_event_id):
    """Observe current installation and, on a supervised handoff, its exact decision interval."""
    event = failure = None
    following = ()
    if activation_failure_event_id is not None:
        facts = session.lifecycle.current_activation_facts(plugin_ids=(plugin_id,))
        lifecycle = facts[0].lifecycle if facts else None
        event = facts[0].activation_event if facts else None
        failure = (
            event
            if event is not None and event.id == activation_failure_event_id
            else session.events.get_event(activation_failure_event_id)
        )
        if failure is None:
            raise RecordSchemaApprovalChanged("The reviewed plugin activation is unavailable.")
        (following,) = session.events.read_event_windows(
            (
                EventReadWindow(
                    event_types=(
                        PLUGIN_INSTALLED_EVENT_TYPE,
                        PLUGIN_ENABLED_EVENT_TYPE,
                        PLUGIN_DISABLED_EVENT_TYPE,
                        PLUGIN_UNINSTALLED_EVENT_TYPE,
                        PLUGIN_RELEASE_REPLACED_EVENT_TYPE,
                        PLUGIN_ACTIVATION_FAILED_EVENT_TYPE,
                        PLUGIN_ACTIVATION_SUCCEEDED_EVENT_TYPE,
                    ),
                    plugin_id=plugin_id,
                    after_sequence=failure.sequence,
                    limit=2,
                ),
            )
        )
    else:
        lifecycle = session.lifecycle.get(plugin_id)
    return RecordSchemaPreparationInputs(
        plugin_id,
        revision,
        history,
        lifecycle,
        session.plugin_activity.has_pending_agent_activity(),
        event,
        failure,
        following,
    )


class PreparationSteps:
    """Count work at the adapter's safe boundaries, including verified reuse."""

    def __init__(self, total, progress):
        self.total = total
        self.completed = 0
        self.progress = progress
        if progress is not None:
            progress(0, total)

    def advance(self):
        self.completed += 1
        if self.progress is not None:
            self.progress(self.completed, self.total)


def layout_step_evidence(records, objects, events):
    """Index one layout's journal rows and fetch their exact canonical events together."""
    if len(records) > 2 * len(objects):
        raise RecordSchemaUnavailable("Native record layout has too many preparation steps.")
    steps = {}
    for item in records:
        ordinal, step = item["ordinal"], item["step"]
        if (
            type(ordinal) is not int
            or not 0 <= ordinal < len(objects)
            or step not in ("object", "grant")
            or (step == "grant" and objects[ordinal].kind != "table")
            or (ordinal, step) in steps
        ):
            raise RecordSchemaUnavailable("Native record layout has an invalid preparation step.")
        steps[ordinal, step] = item
    identities = tuple(
        item[key]
        for item in records
        for key in ("intent_event_id", "completion_event_id")
        if item[key] is not None
    )
    observed = {event.id: event for event in events.get_events(identities) if event is not None}
    return steps, observed


def retained_native_states(plan, facts, principal, complete, *, inspect, verified):
    """Reuse physical evidence only inside one inventory read for identical layouts."""
    shape = tuple((item["layout_digest"], item["definition_digest"]) for item in facts["layouts"])
    key = (shape, principal, complete)
    if key not in verified:
        verified[key] = inspect(plan, principal, require_settled=complete)
    return [state.copy() for state in verified[key]]


def digest(value):
    return "sha256:" + hashlib.sha256(canonical_json_bytes(value)).hexdigest()


def object_facts(objects):
    return [
        {
            "name": item.name,
            "kind": item.kind,
            "definition_digest": "sha256:" + hashlib.sha256(item.sql.encode()).hexdigest(),
        }
        for item in objects
    ]


def layout_facts(layout, objects):
    return {
        "plugin_id": layout.plugin_id,
        "record_type_id": layout.declaration.record_type_id,
        "declaration_digest": layout.declaration_digest,
        "compiler_id": COMPILER_ID,
        "layout_digest": layout.layout_digest,
        "root_table": layout.root.name,
        "objects": object_facts(objects),
    }


@dataclass(frozen=True, slots=True)
class SchemaPlan:
    request: RecordSchemaRequest
    layouts: tuple
    objects: tuple

    @property
    def facts(self):
        return {
            **self.request.facts,
            "compiler_id": COMPILER_ID,
            "layouts": [
                {
                    "layout_digest": layout.layout_digest,
                    "definition_digest": digest(layout_facts(layout, objects)),
                }
                for layout, objects in zip(self.layouts, self.objects, strict=True)
            ],
        }

    @property
    def digest(self):
        return digest(self.facts)


def build_schema_plan(request, object_factory):
    if type(request) is not RecordSchemaRequest:
        raise RecordSchemaUnavailable("An exact native record request is required.")
    layouts = tuple(compile_record_layout(request.plugin_id, item) for item in request.declarations)
    materialization_layouts(layouts)  # Validate the dependency profile before any intent.
    return SchemaPlan(
        request,
        layouts,
        tuple(object_factory(layout, declarations=layouts) for layout in layouts),
    )


def prepared_layout(catalog, plan: SchemaPlan, record_type_id: str):
    """Recheck server preparation and layout receipts on every native field access."""
    prepared = catalog.preparation(plan)
    if prepared is None or prepared["completion_event_id"] is None:
        raise RecordSchemaUnavailable("Native record preparation is unsettled.")
    matches = tuple(
        (layout, objects)
        for layout, objects in zip(plan.layouts, plan.objects, strict=True)
        if layout.declaration.record_type_id == record_type_id
    )
    if len(matches) != 1:
        raise RecordSchemaUnavailable("Native record declaration is unavailable.")
    layout, objects = matches[0]
    retained = catalog.layout(layout, objects)
    if retained is None or retained["completion_event_id"] is None:
        raise RecordSchemaUnavailable("Native record layout is unsettled.")
    return layout


def missing_step_for_resume(plan, request_facts, verified_preparations):
    """Select one unresolved CREATE or GRANT from a freshly authenticated catalog.

    Implicit-commit adapters enter each step before dispatch and settle it before
    proceeding. A new explicit attempt may establish the requested state only
    while the previous session is excluded and the step has one exact owner.
    """
    names = {obj.name for objects in plan.objects for obj in objects}
    missing = None
    unsettled = 0
    for preparation in verified_preparations:
        for name, object_state, present, grant_state, granted in preparation["states"]:
            if name not in names:
                continue
            if object_state == "entered":
                step, observed = "object", present
            elif grant_state == "entered":
                step, observed = "grant", granted
            else:
                continue
            unsettled += 1
            if observed:
                continue
            if preparation["request"] != request_facts:
                raise RecordSchemaUnavailable(
                    "The interrupted schema step belongs to a different preparation."
                )
            missing = name, step
    if missing is not None and unsettled != 1:
        raise RecordSchemaUnavailable("The preparation has more than one unsettled schema step.")
    return missing


def materialization_layouts(layouts):
    pending, ordered = list(layouts), []
    while pending:
        available = {layout.declaration.record_type_id for layout in ordered}
        ready = [
            layout
            for layout in pending
            if all(
                ref.revision_column is None
                or ref.table != layout.root.name
                or ref.target_record_type_id in available
                or ref.target_record_type_id == layout.declaration.record_type_id
                for ref in layout.references
            )
        ]
        if not ready:
            raise RecordSchemaUnavailable(
                "Cyclic historical root-table dependencies are unsupported."
            )
        ordered.extend(ready)
        pending = [layout for layout in pending if layout not in ready]
    return tuple(ordered)
