"""Native captured tool and routing fields under the owning command store."""

from branespace.kernel.domain.agents.construction.sequential_response_construction import (
    AGENT_RUN_SEQUENTIAL_RESPONSE_CONSTRUCTION_SELECTION_SCHEMA_ID,
    AgentRunSequentialResponseConstructionSelection,
)
from branespace.kernel.domain.agents.inputs.routing import RoutingCommand
from branespace.kernel.domain.agents.inputs.tools import CapturedReadRequest, FunctionToolCommand
from branespace.kernel.domain.agents.presets.captured import (
    routing_profile_snapshot,
    sequential_profile_snapshot,
)
from branespace.kernel.domain.agents.presets.sequential_composition_presets import (
    SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_EVENT_SOURCE,
    SEQUENTIAL_AGENT_RUN_FUNCTION_TOOL_PRESET_FAMILY,
)
from branespace.kernel.domain.agents.sessions.session_turns import AgentSessionTurnAttachment
from branespace.kernel.domain.substrate.objects import ObjectStoreIntegrityError

_FLAGS = (
    "attachments_present",
    "attachment_egress_confirmed_present",
    "read_requests_present",
    "response_construction_present",
    "surface_present",
)


def tool_profile(store, sql, preset_id, revision, *, capture=False):
    owner = store._owner
    found = owner._row(
        sql("SELECT * FROM captured_sequential_profile_revisions WHERE revision={}"), (revision,)
    )
    if found is None:
        if not capture:
            raise ObjectStoreIntegrityError("Captured function-tool revision is unavailable.")
        event = owner._models._profile_event(
            preset_id, revision, source=SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_EVENT_SOURCE
        )
    else:
        event = owner._models._events.get_event(found["source_event_id"])
    try:
        profile = sequential_profile_snapshot(event, function_tools=True)
    except ValueError, KeyError, TypeError:
        raise ObjectStoreIntegrityError("Captured function-tool snapshot is invalid.") from None
    expected = dict(
        preset_id=profile.preset_id, revision=profile.revision, source_event_id=event.id
    )
    if (
        profile.preset_id != preset_id
        or profile.revision != revision
        or (found is not None and found != expected)
    ):
        raise ObjectStoreIntegrityError("Captured function-tool identity conflicts.")
    if found is None:
        owner._execute(
            sql(
                "INSERT INTO captured_sequential_profile_revisions(revision,preset_id,"
                "source_event_id) VALUES ({},{},{})"
            ),
            (revision, preset_id, event.id),
        )
    return profile, event.id


def verify_binding(store, row, binding, witnesses):
    if (
        row is None
        or row["binding_digest"] != binding.digest
        or row["binding_id"] != binding.payload["binding_id"]
    ):
        raise ObjectStoreIntegrityError("Captured read binding is unavailable.")
    event_id = row["source_event_id"]
    if event_id not in witnesses:
        event = store._owner._models._events.get_event(event_id)
        try:
            witnesses[event_id] = sequential_profile_snapshot(event, function_tools=True)
        except ValueError, KeyError, TypeError:
            raise ObjectStoreIntegrityError("Captured binding witness is invalid.") from None
    items = witnesses[event_id].document.function_tool_bindings.bindings
    position = row["binding_position"]
    if (
        type(position) is not int
        or not 1 <= position <= len(items)
        or items[position - 1].digest != binding.digest
    ):
        raise ObjectStoreIntegrityError("Captured binding proof differs from the selected tool.")


def execution_profile(store, sql, kind, preset_id, revision, *, capture=False):
    if kind == "function_tools":
        return store._tool_profile(preset_id, revision, capture=capture)
    owner = store._owner
    found = owner._row(
        sql("SELECT * FROM captured_routing_profile_revisions WHERE revision={}"), (revision,)
    )
    if found is None:
        if not capture:
            raise ObjectStoreIntegrityError("Captured router revision is unavailable.")
        event_id, _ = store._routing().event_for_revision(preset_id, revision)
    else:
        event_id = found["source_event_id"]
    event = owner._models._events.get_event(event_id)
    try:
        profile = routing_profile_snapshot(event)
    except ValueError, TypeError, KeyError:
        raise ObjectStoreIntegrityError("Captured router snapshot is invalid.") from None
    expected = dict(
        profile_id=profile.profile_id, revision=profile.revision, source_event_id=event.id
    )
    if (
        profile.profile_id != preset_id
        or profile.revision != revision
        or (found is not None and found != expected)
    ):
        raise ObjectStoreIntegrityError("Captured router reference conflicts.")
    if found is None:
        owner._execute(
            sql(
                "INSERT INTO captured_routing_profile_revisions(revision,profile_id,"
                "source_event_id) VALUES ({},{},{})"
            ),
            (revision, preset_id, event.id),
        )
    return profile, event.id


def binding_choices(store, sql, kind, profile, event_id, binding_ids, *, capture=False):
    if not binding_ids:
        return {}, {}
    profiles = [(profile, event_id)] if kind == "function_tools" else []
    if kind == "routing":
        seen = set()
        for candidate in profile.document.candidates:
            key = (candidate.preset_id, candidate.preset_revision)
            if candidate.family != SEQUENTIAL_AGENT_RUN_FUNCTION_TOOL_PRESET_FAMILY or key in seen:
                continue
            seen.add(key)
            profiles.append(store._tool_profile(*key, capture=capture))
    witnesses = {event_id: record for record, event_id in profiles}
    choices = {binding_id: {} for binding_id in binding_ids}
    for record, source in profiles:
        for binding in record.document.function_tool_bindings.bindings:
            binding_id = binding.payload["binding_id"]
            if binding_id not in choices or binding.digest in choices[binding_id]:
                continue
            choices[binding_id][binding.digest] = binding
            if capture:
                found = store._owner._row(
                    sql("SELECT * FROM captured_tool_binding_references WHERE binding_digest={}"),
                    (binding.digest,),
                )
                if found is None:
                    store._owner._execute(
                        sql(
                            "INSERT INTO captured_tool_binding_references(binding_digest,"
                            "binding_id,source_event_id,binding_position) VALUES ({},{},"
                            "{},{})"
                        ),
                        (binding.digest, binding_id, source, binding.payload["ordinal"]),
                    )
                else:
                    store._verify_binding(found, binding, witnesses)
    if any(not values for values in choices.values()):
        raise ObjectStoreIntegrityError(
            "Read request has no binding in the captured destination set."
        )
    return choices, witnesses


def capture_execution(store, kind, command):
    profile, event_id = store._profile(
        kind, command.preset_id, command.expected_revision, capture=True
    )
    choices, _ = store._choices(
        kind, profile, event_id, {v.binding_id for v in command.read_requests}, capture=True
    )
    for item in command.attachments:
        store._owner._models._attachment(item)
    return choices


def insert_execution(store, sql, identity, kind, command, choices):
    owner = store._owner
    owner._execute(
        sql(
            "INSERT INTO personal_execution_controls(object_id,computer_allowance,"
            "delegation_lifetime_seconds,attachments_present,attachment_egress_confirmed_present,"
            "read_requests_present,response_construction_present,surface_present,"
            "attachment_egress_confirmed,response_selection_present,authority_scope,shell_origin,"
            "presenter_session_id) VALUES ({},{},{},{},{},{},{},{},{},"
            "{},{},{},{})"
        ),
        (
            identity,
            command.computer_allowance,
            command.delegation_lifetime_seconds,
            *(int(getattr(command, name)) for name in _FLAGS),
            int(command.attachment_egress_confirmed),
            int(command.response_construction is not None),
            command.authority_scope,
            command.shell_origin,
            command.presenter_session_id,
        ),
    )
    statement = (
        sql("INSERT INTO personal_tool_commands(object_id,profile_revision) VALUES ({},{})")
        if kind == "function_tools"
        else sql("INSERT INTO personal_router_commands(object_id,profile_revision) VALUES ({},{})")
    )
    owner._execute(statement, (identity, command.expected_revision))
    for position, text in enumerate(command.text_blocks, 1):
        owner._insert_text(identity, position, text)
    for item in command.attachments:
        owner._execute(
            sql(
                "INSERT INTO personal_command_attachments(object_id,position,artifact_version_id,"
                "display_name,media_type) VALUES ({},{},{},{},{})"
            ),
            (
                identity,
                item.position,
                item.artifact_version_id,
                item.display_name,
                item.media_type,
            ),
        )
    for position, request in enumerate(command.read_requests, 1):
        owner._execute(
            sql(
                "INSERT INTO personal_execution_read_requests(object_id,position,"
                "maximum_call_count) VALUES ({},{},{})"
            ),
            (identity, position, request.maximum_call_count),
        )
        for digest in sorted(choices[request.binding_id]):
            owner._execute(
                sql(
                    "INSERT INTO personal_execution_read_bindings(object_id,request_position,"
                    "binding_digest) VALUES ({},{},{})"
                ),
                (identity, position, digest),
            )
        for argument_position, raw in enumerate(request.arguments, 1):
            store._insert_argument(identity, position, argument_position, raw.decode())
    if command.response_construction is not None:
        for position, provider_id in enumerate(
            command.response_construction.operator_provider_ids, 1
        ):
            owner._execute(
                sql(
                    "INSERT INTO personal_execution_response_operators(object_id,position,"
                    "provider_id) VALUES ({},{},{})"
                ),
                (identity, position, provider_id),
            )


def read_execution(store, sql, identity, kind):
    owner = store._owner
    fields = owner._row(
        sql(
            "SELECT computer_allowance,delegation_lifetime_seconds,attachments_present,"
            "attachment_egress_confirmed_present,read_requests_present,"
            "response_construction_present,surface_present,attachment_egress_confirmed,"
            "response_selection_present,authority_scope,shell_origin,presenter_session_id FROM "
            "personal_execution_controls WHERE object_id={}"
        ),
        (identity,),
    )
    if fields is None or any(
        fields[name] not in (0, 1)
        for name in (*_FLAGS, "attachment_egress_confirmed", "response_selection_present")
    ):
        raise ObjectStoreIntegrityError("Captured execution fields are unavailable.")
    for name in (*_FLAGS, "attachment_egress_confirmed", "response_selection_present"):
        fields[name] = bool(fields[name])
    selection = owner._row(
        (
            sql(
                "SELECT p.preset_id,c.profile_revision AS expected_revision FROM "
                "personal_tool_commands c JOIN captured_sequential_profile_revisions p ON "
                "p.revision=c.profile_revision WHERE c.object_id={}"
            )
            if kind == "function_tools"
            else (
                sql(
                    "SELECT p.profile_id AS preset_id,c.profile_revision AS expected_revision FROM "
                    "personal_router_commands c JOIN captured_routing_profile_revisions p ON "
                    "p.revision=c.profile_revision WHERE c.object_id={}"
                )
            )
        ),
        (identity,),
    )
    if selection is None:
        raise ObjectStoreIntegrityError("Captured execution selection is unavailable.")
    fields.update(selection)
    profile, event_id = store._profile(kind, fields["preset_id"], fields["expected_revision"])
    texts = owner._texts(identity)
    store._ordered(texts)
    fields["text_blocks"] = tuple(v["block_text"] for v in texts)
    attachments = owner._rows(
        sql(
            "SELECT a.position,v.artifact_id,a.artifact_version_id,v.content_object_id,"
            "a.display_name,a.media_type,o.size_bytes FROM personal_command_attachments a JOIN "
            "captured_artifact_versions v ON v.artifact_version_id=a.artifact_version_id JOIN "
            "captured_file_objects o ON o.object_id=v.content_object_id WHERE a.object_id={} "
            "ORDER BY a.position"
        ),
        (identity,),
    )
    fields["attachments"] = tuple(AgentSessionTurnAttachment(**v) for v in attachments)
    requests = owner._rows(
        sql(
            "SELECT position,maximum_call_count FROM personal_execution_read_requests WHERE "
            "object_id={} ORDER BY position"
        ),
        (identity,),
    )
    store._ordered(requests)
    arguments = store._arguments(identity)
    if len(arguments) > 32:
        raise ObjectStoreIntegrityError("Captured arguments exceed their aggregate row bound.")
    arguments_by_request = store._group(requests, arguments)
    links = store._binding_links(identity)
    if len(links) > 1024:
        raise ObjectStoreIntegrityError("Captured binding alternatives exceed their bound.")
    linked = store._group(requests, links)
    ids = {}
    for row in requests:
        entries = linked[row["position"]]
        binding_ids = {v["binding_id"] for v in entries}
        if len(binding_ids) != 1:
            raise ObjectStoreIntegrityError(
                "Captured read request binding is ambiguous or missing."
            )
        ids[row["position"]] = next(iter(binding_ids))
    choices, witnesses = store._choices(kind, profile, event_id, set(ids.values()))
    values = []
    for row in requests:
        position = row["position"]
        binding_id = ids[position]
        expected = choices[binding_id]
        if {v["binding_digest"] for v in linked[position]} != set(expected):
            raise ObjectStoreIntegrityError(
                "Captured binding alternatives differ from the saved destinations."
            )
        for link in linked[position]:
            store._verify_binding(link, expected[link["binding_digest"]], witnesses)
        args = arguments_by_request[position]
        store._ordered(args)
        values.append(
            CapturedReadRequest(
                binding_id,
                row["maximum_call_count"],
                tuple(v["arguments_json"].encode() for v in args),
            )
        )
    fields["read_requests"] = tuple(values)
    selected = fields.pop("response_selection_present")
    operators = owner._rows(
        sql(
            "SELECT position,provider_id FROM personal_execution_response_operators WHERE "
            "object_id={} ORDER BY position"
        ),
        (identity,),
    )
    store._ordered(operators)
    if operators and not selected:
        raise ObjectStoreIntegrityError("Captured response selection is absent.")
    fields["response_construction"] = (
        None
        if not selected
        else AgentRunSequentialResponseConstructionSelection(
            dict(
                schema_id=AGENT_RUN_SEQUENTIAL_RESPONSE_CONSTRUCTION_SELECTION_SCHEMA_ID,
                schema_version=1,
                operator_provider_ids=[v["provider_id"] for v in operators],
            )
        )
    )
    return (FunctionToolCommand if kind == "function_tools" else RoutingCommand)(**fields)


def group_requests(requests, rows):
    grouped = {v["position"]: [] for v in requests}
    for row in rows:
        if row["request_position"] not in grouped:
            raise ObjectStoreIntegrityError("Captured child has no request.")
        grouped[row["request_position"]].append(row)
    return grouped
