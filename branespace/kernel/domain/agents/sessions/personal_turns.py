"""Canonical turn facts required before a personal worker acquires custody.

The two native adapters supply events and projections from one snapshot. This
validator owns no storage or authority selection and never infers a principal
from the legacy local event actor.
"""

import re
from dataclasses import asdict

from branespace.kernel.domain.agents.runs.managed_execution import ManagedAgentRunOrigin
from branespace.kernel.domain.agents.sessions.session_turns import (
    AGENT_SESSION_TURN_EVENT_SOURCE,
    AgentSessionTurnState,
    AgentSessionTurnValidationError,
    validate_uuid,
)
from branespace.kernel.domain.governance.identity import LOCAL_OPERATOR_BINDING, PrincipalScope
from branespace.kernel.domain.substrate.json_values import to_json_compatible
from branespace.kernel.domain.tools.agent.authority.initial_consent import (
    validate_function_tool_turn_run_bound,
)

TURN_EVENT_TYPES = tuple(
    "kernel.conversation.turn." + name
    for name in (
        "accepted",
        "dispatch_started",
        "agent_run_bound",
        "cancellation_requested",
        "cancelled",
        "completed",
        "failed",
        "outcome_unknown",
    )
)
ACTIVE_TURN_EVENTS = TURN_EVENT_TYPES[:4]
LOCAL_TURN_ORIGINS = frozenset({"local.cli", "local.http"})
_SELECTION = (
    "preset_id",
    "preset_revision",
    "agent_provider_id",
    "agent_provider_plugin_id",
    "model_provider_id",
    "model_provider_plugin_id",
    "model_id",
)
_EXECUTION_IDS = ("agent_run_invocation_id", "job_id", "run_id", "move_id")


def require_profiles(profiles):
    if (
        type(profiles) is not tuple
        or not profiles
        or len(profiles) > 64
        or any(type(value) is not str or not value for value in profiles)
        or len(set(profiles)) != len(profiles)
    ):
        raise AgentSessionTurnValidationError("Personal worker profiles are invalid.")


def require_turn_facts(record, events):
    """Validate the complete, bounded lifecycle prefix against its projection.

    Return managed attribution only to validate and exclude that other owner.
    Accepted work cannot acquire personal authority merely by changing its row.
    """
    try:
        if not events or len(events) > 8:
            raise ValueError
        accepted, latest = events[0], events[-1]
        payload = accepted.payload
        if (
            accepted.event_type != TURN_EVENT_TYPES[0]
            or record.accepted_event_id != accepted.id
            or record.accepted_event_sequence != accepted.sequence
            or record.latest_event_id != latest.id
            or record.latest_event_sequence != latest.sequence
            or record.revision != len(events)
        ):
            raise ValueError
        for field in (
            "turn_id",
            "conversation_id",
            "submitted_message_id",
            "submitted_content_object_id",
            "execution_profile",
            "command_origin",
        ):
            if payload[field] != getattr(record, field):
                raise ValueError
        for field in _SELECTION:
            if payload[field] != getattr(record.selection, field):
                raise ValueError
        # Historical personal acceptance did not capture the display label.
        if (
            "preset_display_name" in payload
            and payload["preset_display_name"] != record.selection.preset_display_name
        ):
            raise ValueError
        for field in (
            "conversation_authority_agent_provider_id",
            "conversation_authority_agent_provider_plugin_id",
        ):
            fallback = getattr(record.selection, field.removeprefix("conversation_authority_"))
            if payload.get(field, fallback) != getattr(record, field):
                raise ValueError
        if (
            payload.get("web_presenter_session_id") != record.web_presenter_session_id
            or to_json_compatible(payload.get("attachments", []))
            != [asdict(item) for item in record.attachments]
            or type(payload.get("attachment_egress_confirmed", False)) is not bool
            or payload.get("attachment_egress_confirmed", False)
            != record.attachment_egress_confirmed
        ):
            raise ValueError
        managed, state, generation, execution, output = _require_event_lifecycle(events)
        if (
            record.state != AgentSessionTurnState(state)
            or record.claimed_generation_id != generation
            or any(
                getattr(record, key) != value
                for key, value in (*execution.items(), *output.items())
            )
            or (
                managed is not None
                and generation is not None
                and generation != managed.origin_generation_id
            )
        ):
            raise ValueError
        return managed
    except KeyError, TypeError, ValueError, AttributeError:
        raise AgentSessionTurnValidationError(
            "Canonical personal turn facts are unavailable."
        ) from None


def _require_event_lifecycle(events):
    """One lifecycle proof for projected work and terminal work whose row was deleted."""
    try:
        if not events or len(events) > 8 or events[0].event_type != TURN_EVENT_TYPES[0]:
            raise ValueError
        accepted = events[0]
        payload = accepted.payload
        managed = None
        if payload["command_origin"] == "managed.http":
            managed = ManagedAgentRunOrigin.from_payload(payload["managed"])
            actor = managed.principal_id
            if managed.turn_id != payload["turn_id"]:
                raise ValueError
        else:
            if "managed" in payload:
                raise ValueError
            actor = (
                LOCAL_OPERATOR_BINDING
                if payload["command_origin"] in LOCAL_TURN_ORIGINS
                else accepted.actor_id
            )
            if type(actor) is not str or not actor:
                raise ValueError
            if (
                payload["command_origin"] == "remote.channel"
                and re.fullmatch(r"remote\.channel:[0-9a-f]{64}", actor) is None
            ):
                raise ValueError
        state, generation, execution = "queued", None, dict.fromkeys(_EXECUTION_IDS)
        output = {"output_message_id": None, "output_content_object_id": None}
        previous_sequence = 0
        for revision, event in enumerate(events, 1):
            value = event.payload
            suffix = event.event_type.removeprefix("kernel.conversation.turn.")
            expected_actor = actor
            if managed is not None and suffix in {"completed", "failed", "outcome_unknown"}:
                expected_actor = payload["agent_provider_plugin_id"]
            expected_actors = {expected_actor}
            if payload["command_origin"] == "remote.channel":
                # The retained route actor owns admission, dispatch and binding;
                # local recovery never needs a live route or a replacement token.
                if suffix in {"cancellation_requested", "cancelled"}:
                    expected_actors = {actor, LOCAL_OPERATOR_BINDING}
                elif suffix in {"completed", "failed", "outcome_unknown"}:
                    expected_actors = {LOCAL_OPERATOR_BINDING}
            if (
                event.event_type not in TURN_EVENT_TYPES
                or event.source != AGENT_SESSION_TURN_EVENT_SOURCE
                or event.actor_id not in expected_actors
                or event.sequence <= previous_sequence
                or value["turn_id"] != payload["turn_id"]
                or value["conversation_id"] != payload["conversation_id"]
                or type(value["schema_version"]) is not int
                or value["schema_version"] not in ({1, 2, 3} if revision == 1 else {1})
            ):
                raise ValueError
            previous_sequence = event.sequence
            if revision == 1:
                continue
            if (
                type(value["previous_revision"]) is not int
                or value["previous_revision"] != revision - 1
            ):
                raise ValueError
            if suffix == "dispatch_started" and state == "queued":
                generation, state = (
                    validate_uuid("generation_id", value["generation_id"]),
                    "running",
                )
            elif suffix == "agent_run_bound" and state == "running" and execution["run_id"] is None:
                bound = validate_function_tool_turn_run_bound(value)
                if (
                    bound["generation_id"] != generation
                    or bound["accepted_event_id"] != accepted.id
                    or bound["execution_profile"] != payload["execution_profile"]
                    or bound["preset_id"] != payload["preset_id"]
                    or bound["preset_revision"] != payload["preset_revision"]
                ):
                    raise ValueError
                execution.update({key: bound[key] for key in _EXECUTION_IDS if key in bound})
            elif suffix == "cancellation_requested" and state == "running":
                if value.get("generation_id", generation) != generation:
                    raise ValueError
                state = suffix
            elif suffix == "cancelled" and state in {"queued", "running", "cancellation_requested"}:
                state = suffix
                execution.update({key: value[key] for key in _EXECUTION_IDS if key in value})
            elif suffix in {"completed", "failed", "outcome_unknown"} and state in {
                "running",
                "cancellation_requested",
            }:
                if suffix == "completed" and state != "running":
                    raise ValueError
                if value.get("reason_code") == "process_generation_lost" and (
                    managed is not None or value["previous_generation_id"] != generation
                ):
                    raise ValueError
                execution.update({key: value[key] for key in _EXECUTION_IDS if key in value})
                output.update({key: value.get(key) for key in output})
                state = suffix
            else:
                raise ValueError
        if (
            managed is not None
            and generation is not None
            and generation != managed.origin_generation_id
        ):
            raise ValueError
        return managed, state, generation, execution, output
    except KeyError, TypeError, ValueError, AttributeError:
        raise AgentSessionTurnValidationError("Canonical turn lifecycle is unavailable.") from None


def require_terminal_turn_event_facts(events, *, preset_id=None, preset_revision=None):
    """Prove terminal closure without inventing a missing mutable turn record."""
    from branespace.kernel.domain.agents.presets.composition_presets import (
        validate_preset_id,
        validate_preset_revision,
    )
    from branespace.kernel.domain.agents.runs.agent_run_primitives import (
        AGENT_RUN_SUPPORTED_SEQUENTIAL_EXECUTION_PROFILES,
        AGENT_RUN_SUPPORTED_SINGLE_MOVE_EXECUTION_PROFILES,
    )
    from branespace.kernel.domain.agents.sessions.session_turns import (
        RECORDED_COMMAND_ORIGINS,
        validate_object_id,
        validate_reason_code,
        validate_uuid,
    )

    try:
        managed, state, generation, execution, output = _require_event_lifecycle(events)
        accepted = events[0].payload
        if state not in {"completed", "failed", "cancelled", "outcome_unknown"}:
            raise ValueError
        accepted_preset_id = validate_preset_id(accepted["preset_id"])
        accepted_preset_revision = validate_preset_revision(accepted["preset_revision"])
        if (preset_id is None) != (preset_revision is None):
            raise ValueError
        if preset_id is not None and (
            accepted_preset_id != preset_id or accepted_preset_revision != preset_revision
        ):
            raise ValueError
        if accepted["command_origin"] not in RECORDED_COMMAND_ORIGINS or accepted[
            "execution_profile"
        ] not in (
            *AGENT_RUN_SUPPORTED_SINGLE_MOVE_EXECUTION_PROFILES,
            *AGENT_RUN_SUPPORTED_SEQUENTIAL_EXECUTION_PROFILES,
        ):
            raise ValueError
        for key in ("turn_id", "conversation_id", "submitted_message_id"):
            validate_uuid(key, accepted[key])
        validate_object_id("submitted_content_object_id", accepted["submitted_content_object_id"])
        for key in _SELECTION[2:]:
            value = accepted[key]
            if (
                type(value) is not str
                or not value
                or value != value.strip()
                or len(value.encode("utf-8")) > 255
                or any(ord(char) < 32 or ord(char) == 127 for char in value)
            ):
                raise ValueError
        if generation is not None:
            validate_uuid("generation_id", generation)
        for key, value in execution.items():
            if value is not None:
                validate_uuid(key, value)
        if state == "completed":
            if any(value is None for value in execution.values()):
                raise ValueError
            validate_uuid("output_message_id", output["output_message_id"])
            validate_object_id("output_content_object_id", output["output_content_object_id"])
        else:
            validate_reason_code(events[-1].payload["reason_code"])
            if any(value is not None for value in output.values()):
                raise ValueError
        return managed
    except KeyError, TypeError, ValueError, AttributeError:
        raise AgentSessionTurnValidationError(
            "Canonical terminal turn closure is unavailable."
        ) from None


def require_local_scope(identity, principal_scope):
    if (
        identity is None
        or type(principal_scope) is not PrincipalScope
        or PrincipalScope(identity.principal_id, identity.private_space_id) != principal_scope
    ):
        raise AgentSessionTurnValidationError(
            "Personal turn identity differs from the local binding."
        )
