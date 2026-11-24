"""One canonical request shape for routing reservation and queued-parent proof."""

import hashlib
from uuid import UUID

from branespace.kernel.domain.agents.routing.attempts import RoutingAttemptConflict
from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes


def routing_digest(value):
    return "sha256:" + hashlib.sha256(canonical_json_bytes(value)).hexdigest()


def routed_parent_id(route, original_key, prefix):
    """Resolve a locator from the same request that reserved this route."""
    if type(original_key) is not str or routing_digest(original_key) != route.request_key_digest:
        raise RoutingAttemptConflict("routing_request_key_changed")
    if not original_key.startswith(prefix):
        return None
    identity = original_key.removeprefix(prefix)
    try:
        return identity if str(UUID(identity)) == identity else None
    except ValueError:
        return None


def text_only_image_handoff(command):
    """Reduce only validated image selectors. The reserved request keeps its original digest."""
    from branespace.kernel.domain.agents.sessions.session_turns import (
        AgentSessionTurnAttachment,
        validate_agent_session_turn_attachments,
    )

    attachments = validate_agent_session_turn_attachments(
        tuple(AgentSessionTurnAttachment(**item) for item in command["attachments"]),
        attachment_egress_confirmed=command["attachment_egress_confirmed"],
    )
    if attachments and all(item.media_type.startswith("image/") for item in attachments):
        return {**command, "attachments": [], "attachment_egress_confirmed": False}
    return None


def routing_request(
    *,
    session_id,
    router_profile_id,
    expected_revision,
    text_blocks,
    computer_allowance,
    delegation_lifetime_seconds,
    attachments=(),
    attachment_egress_confirmed=False,
    read_requests=(),
    response_construction=None,
):
    return dict(
        session_id=session_id,
        router_profile_id=router_profile_id,
        expected_revision=expected_revision,
        text_blocks=list(text_blocks),
        attachments=[dict(item) for item in attachments],
        attachment_egress_confirmed=attachment_egress_confirmed,
        computer_allowance=computer_allowance,
        delegation_lifetime_seconds=delegation_lifetime_seconds,
        read_requests=list(read_requests),
        response_construction=response_construction,
    )
