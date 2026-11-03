"""Pure command reconstruction from complete schedule-owned native fact sets."""

from branespace.kernel.domain.agents.construction.sequential_response_construction import (
    AGENT_RUN_SEQUENTIAL_RESPONSE_CONSTRUCTION_SELECTION_SCHEMA_ID,
    AgentRunSequentialResponseConstructionSelection,
)
from branespace.kernel.domain.agents.inputs.ordinary import OrdinaryCommand, command_kind
from branespace.kernel.domain.agents.inputs.routing import RoutingCommand
from branespace.kernel.domain.agents.inputs.tools import CapturedReadRequest, FunctionToolCommand
from branespace.kernel.domain.agents.sessions.session_run_limits import (
    SequentialConversationRunLimits,
)
from branespace.kernel.domain.agents.sessions.session_turns import AgentSessionTurnAttachment
from branespace.kernel.domain.substrate.objects import ObjectStoreIntegrityError

_ORDINARY_FLAGS = (
    "model_id_present",
    "attachments_present",
    "attachment_egress_confirmed_present",
    "sequential_preset_id_present",
    "sequential_preset_revision_present",
    "run_defaults_present",
    "surface_present",
    "attachment_egress_confirmed",
)
_CONTROL_FLAGS = (
    "attachments_present",
    "attachment_egress_confirmed_present",
    "read_requests_present",
    "response_construction_present",
    "surface_present",
    "attachment_egress_confirmed",
    "response_selection_present",
)


def _flags(fields, names):
    if any(fields[name] not in (0, 1) for name in names):
        raise ObjectStoreIntegrityError("Captured command field presence is invalid.")
    for name in names:
        fields[name] = bool(fields[name])


def _ordered(rows):
    if tuple(row["position"] for row in rows) != tuple(range(1, len(rows) + 1)):
        raise ObjectStoreIntegrityError("Captured command child order is invalid.")


def _group(requests, rows):
    grouped = {row["position"]: [] for row in requests}
    for row in rows:
        if row["request_position"] not in grouped:
            raise ObjectStoreIntegrityError("Captured child has no request.")
        grouped[row["request_position"]].append(row)
    return grouped


def ordinary_value(identity, rows, profiles):
    fields = dict(rows.ordinary[identity])
    _flags(fields, _ORDINARY_FLAGS)
    revision = fields.pop("profile_revision")
    profile = profiles.models.get(revision)
    if profile is None:
        raise ObjectStoreIntegrityError("Captured profile reference is unavailable.")
    fields.update(preset_id=profile.preset_id, preset_revision=revision)
    agent_revision = fields.pop("sequential_revision")
    fields["sequential_preset_id"] = fields["sequential_preset_revision"] = None
    if agent_revision is not None:
        agent = profiles.agents[agent_revision]
        profiles.agent(agent.preset_id, agent_revision, function_tools=False)
        fields.update(
            sequential_preset_id=agent.preset_id, sequential_preset_revision=agent_revision
        )
    texts = rows.texts[identity]
    _ordered(texts)
    fields["text_blocks"] = tuple(row["block_text"] for row in texts)
    fields["attachments"] = tuple(
        AgentSessionTurnAttachment(**row) for row in rows.attachments[identity]
    )
    limits = rows.limits.get(identity)
    fields["run_defaults"] = None
    if limits is not None:
        limits = dict(limits)
        present = limits.pop("response_operators_present")
        operators = rows.ordinary_operators[identity]
        _ordered(operators)
        if present not in (0, 1) or (not present and operators):
            raise ObjectStoreIntegrityError("Captured response operator order is invalid.")
        fields["run_defaults"] = SequentialConversationRunLimits(
            **limits,
            response_operators=[row["provider_id"] for row in operators] if present else None,
        )
    command = OrdinaryCommand(**fields)
    value = command.payload()
    if command_kind(value) != rows.kinds[identity]:
        raise ObjectStoreIntegrityError("Captured command kind differs from its fields.")
    return value


def controlled_value(identity, rows, profiles):
    kind = rows.kinds[identity]
    fields = dict(rows.controls[identity])
    _flags(fields, _CONTROL_FLAGS)
    selection = (rows.tools if kind == "function_tools" else rows.routers)[identity]
    revision = selection["profile_revision"]
    profile = (profiles.agents if kind == "function_tools" else profiles.routers)[revision]
    preset_id = profile.preset_id if kind == "function_tools" else profile.profile_id
    if kind == "function_tools":
        profiles.agent(preset_id, revision, function_tools=True)
    fields.update(preset_id=preset_id, expected_revision=revision)
    texts = rows.texts[identity]
    _ordered(texts)
    fields["text_blocks"] = tuple(row["block_text"] for row in texts)
    fields["attachments"] = tuple(
        AgentSessionTurnAttachment(**row) for row in rows.attachments[identity]
    )
    requests = rows.requests[identity]
    _ordered(requests)
    arguments = _group(requests, rows.arguments[identity])
    linked = _group(requests, rows.bindings[identity])
    binding_ids = {}
    for request in requests:
        position = request["position"]
        candidates = {row["binding_id"] for row in linked[position]}
        if len(candidates) != 1:
            raise ObjectStoreIntegrityError("Captured read binding is ambiguous or missing.")
        binding_ids[position] = next(iter(candidates))
    choices, witnesses = profiles.choices(kind, revision, set(binding_ids.values()))
    values = []
    for request in requests:
        position = request["position"]
        binding_id = binding_ids[position]
        expected = choices[binding_id]
        if {row["binding_digest"] for row in linked[position]} != set(expected):
            raise ObjectStoreIntegrityError(
                "Captured binding alternatives differ from destinations."
            )
        for row in linked[position]:
            profiles.verify_binding(row, expected[row["binding_digest"]], witnesses)
        args = arguments[position]
        _ordered(args)
        values.append(
            CapturedReadRequest(
                binding_id,
                request["maximum_call_count"],
                tuple(row["arguments_json"].encode() for row in args),
            )
        )
    fields["read_requests"] = tuple(values)
    selected = fields.pop("response_selection_present")
    operators = rows.controlled_operators[identity]
    _ordered(operators)
    if operators and not selected:
        raise ObjectStoreIntegrityError("Captured response selection is absent.")
    fields["response_construction"] = (
        None
        if not selected
        else AgentRunSequentialResponseConstructionSelection(
            dict(
                schema_id=AGENT_RUN_SEQUENTIAL_RESPONSE_CONSTRUCTION_SELECTION_SCHEMA_ID,
                schema_version=1,
                operator_provider_ids=[row["provider_id"] for row in operators],
            )
        )
    )
    return (FunctionToolCommand if kind == "function_tools" else RoutingCommand)(**fields).payload()
