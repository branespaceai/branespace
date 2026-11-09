"""One canonical request shape for routing reservation and queued-parent proof."""

import hashlib

from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes


def routing_digest(value):
    return "sha256:" + hashlib.sha256(canonical_json_bytes(value)).hexdigest()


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
