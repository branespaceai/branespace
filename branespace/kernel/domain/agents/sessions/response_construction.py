"""Closed host roles for an explicitly constructed ordinary conversation turn.

The shared public-text operator contract is independent of the producing model
or its support for function tools. These identities govern only the surrounding
ordinary conversation operation and its canonical publication destination.
"""

from __future__ import annotations

from collections.abc import Mapping
from hashlib import sha256

from branespace.kernel.domain.agents.construction.sequential_response_construction import (
    AgentRunSequentialResponseConstructionSelection,
    AgentRunSequentialResponseConstructionStageDisplay,
)
from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes
from branespace.kernel.domain.construction_flows.plans import (
    ConstructionAdapterIdentity,
    ConstructionContractIdentity,
    ConstructionInitiatorBinding,
    ConstructionProfileIdentity,
)
from branespace.kernel.domain.construction_flows.primitives import (
    ConstructionAuthorityBinding,
    ConstructionInitiatorKind,
    Sha256Digest,
)
from branespace.kernel.domain.substrate.json_values import FrozenJsonArray, freeze_json_like

CONSTRUCTION_DISPLAY_SCHEMA = "agent.run.conversation.response_construction.v1"
CONSTRUCTION_EVENT = "kernel.conversation.turn.response_constructed"
CONSTRUCTION_SOURCE = "agent.run.conversation.response_source.v1"
CONSTRUCTION_PORT = "agent.run.conversation.response.before_conversation.v1"
CONSTRUCTION_GATE = "agent.run.conversation.conversation_response_gate.v1"
CONSTRUCTION_SINK = "agent.run.conversation.conversation_response_sink.v1"
CONSTRUCTION_DISCLOSURE = "agent.run.conversation.conversation_disclosure.v1"
CONSTRUCTION_PROFILE = "agent.run.conversation.response_construction.explicit.v1"
CONSTRUCTION_AUTHORITY = "agent.run.conversation.response_construction_authority.v1"
CONSTRUCTION_REVIEW_SCHEMA = "conversation.turn.response_construction_plan.v1"
_ROLES = frozenset(
    {
        CONSTRUCTION_SOURCE,
        CONSTRUCTION_PORT,
        CONSTRUCTION_GATE,
        CONSTRUCTION_SINK,
        CONSTRUCTION_DISCLOSURE,
        CONSTRUCTION_PROFILE,
        CONSTRUCTION_AUTHORITY,
    }
)
CONSTRUCTION_ROLE_REVISION = (
    "sha256:"
    + sha256(
        canonical_json_bytes(
            {
                "schema_version": 1,
                "roles": sorted(_ROLES),
                "source": (
                    "first_live_successful_ordinary_sequential_turn"
                    "_after_terminal_and_memory_readback"
                ),
                "operators": "explicit_required_local_public_text_0_to_32",
                "sink": "one_canonical_conversation_output_with_content_free_provenance",
                "failure": "withhold_without_fallback_retry_or_replay",
            }
        )
    ).hexdigest()
)
_REVIEW_COORDINATES = frozenset(
    {
        "turn_id",
        "conversation_id",
        "challenge_id",
        "presenter_session_id",
        "presenter_nonce",
        "issued_at",
        "expires_at",
        "actor_id",
        "authority_scope",
        "shell_origin",
        "run_plan_commitment",
        "plan_commitment",
        "fingerprint",
    }
)


def construction_selection(value):
    """Presence opts in, including an explicit empty stack; omission does not."""
    return AgentRunSequentialResponseConstructionSelection(value)


def construction_display(*, selection, stages):
    selection = construction_selection(selection)
    return validate_construction_display(
        {
            "schema_id": CONSTRUCTION_DISPLAY_SCHEMA,
            "schema_version": 1,
            "selection": selection.payload,
            "stages": stages,
            "source_adapter_id": CONSTRUCTION_SOURCE,
            "construction_port_id": CONSTRUCTION_PORT,
            "gate_id": CONSTRUCTION_GATE,
            "sink_adapter_id": CONSTRUCTION_SINK,
            "disclosure_schema_id": CONSTRUCTION_DISCLOSURE,
            "host_role_revision": CONSTRUCTION_ROLE_REVISION,
        }
    )


def validate_construction_display(value):
    if not isinstance(value, Mapping) or set(value) != {
        "schema_id",
        "schema_version",
        "selection",
        "stages",
        "source_adapter_id",
        "construction_port_id",
        "gate_id",
        "sink_adapter_id",
        "disclosure_schema_id",
        "host_role_revision",
    }:
        raise ValueError("conversation_construction_display_invalid")
    fixed = {
        "schema_id": CONSTRUCTION_DISPLAY_SCHEMA,
        "source_adapter_id": CONSTRUCTION_SOURCE,
        "construction_port_id": CONSTRUCTION_PORT,
        "gate_id": CONSTRUCTION_GATE,
        "sink_adapter_id": CONSTRUCTION_SINK,
        "disclosure_schema_id": CONSTRUCTION_DISCLOSURE,
        "host_role_revision": CONSTRUCTION_ROLE_REVISION,
    }
    if any(value[key] != item for key, item in fixed.items()) or (
        type(value["schema_version"]) is not int or value["schema_version"] != 1
    ):
        raise ValueError("conversation_construction_display_invalid")
    selected = construction_selection(value["selection"])
    if not isinstance(value["stages"], (tuple, list, FrozenJsonArray)):
        raise ValueError("conversation_construction_display_invalid")
    stages = tuple(
        AgentRunSequentialResponseConstructionStageDisplay(item) for item in value["stages"]
    )
    if tuple(
        stage.payload["provider_id"] for stage in stages
    ) != selected.operator_provider_ids or (
        tuple(stage.ordinal for stage in stages) != tuple(range(1, len(stages) + 1))
    ):
        raise ValueError("conversation_construction_display_invalid")
    result = {
        **fixed,
        "schema_version": 1,
        "selection": selected.payload,
        "stages": [stage.payload for stage in stages],
    }
    if len(canonical_json_bytes(result)) > 131_072:
        raise ValueError("conversation_construction_display_invalid")
    return freeze_json_like(result)


def construction_contract(role):
    if role not in _ROLES:
        raise ValueError("conversation_construction_role_invalid")
    return ConstructionContractIdentity(
        steward_id="ai.branespace.core.agent_runtime",
        contract_id=role,
        contract_digest=Sha256Digest(CONSTRUCTION_ROLE_REVISION),
    )


def construction_adapter(role):
    if role not in {CONSTRUCTION_SOURCE, CONSTRUCTION_GATE, CONSTRUCTION_SINK}:
        raise ValueError("conversation_construction_role_invalid")
    return ConstructionAdapterIdentity(
        adapter_id=role, adapter_revision=Sha256Digest(CONSTRUCTION_ROLE_REVISION)
    )


def construction_profile():
    return ConstructionProfileIdentity(
        profile_id=CONSTRUCTION_PROFILE,
        profile_revision=Sha256Digest(CONSTRUCTION_ROLE_REVISION),
    )


def construction_authority_binding(review):
    """Bind the complete signed review; its live approval is checked by its owner.

    A digest correlates this exact destination and displayed Run/construction
    plan. It is not itself approval, a bearer credential, or replay authority.
    """
    if not isinstance(review, Mapping) or set(review) != _REVIEW_COORDINATES | {
        "schema_id",
        "schema_version",
        "construction_display",
    }:
        raise ValueError("conversation_construction_review_invalid")
    if (
        review["schema_id"] != CONSTRUCTION_REVIEW_SCHEMA
        or type(review["schema_version"]) is not int
        or review["schema_version"] != 1
        or review["actor_id"] != "local.node.operator"
        or any(type(review[key]) is not str or not review[key] for key in _REVIEW_COORDINATES)
    ):
        raise ValueError("conversation_construction_review_invalid")
    validate_construction_display(review["construction_display"])
    encoded = canonical_json_bytes(review)
    if len(encoded) > 262_144:
        raise ValueError("conversation_construction_review_invalid")
    return ConstructionAuthorityBinding(
        authority_contract=construction_contract(CONSTRUCTION_AUTHORITY),
        scope_commitment=Sha256Digest("sha256:" + sha256(encoded).hexdigest()),
    )


def construction_host_initiator_binding(review):
    return ConstructionInitiatorBinding(
        kind=ConstructionInitiatorKind.HOST,
        initiator_id="local.node.operator",
        initiator_revision=Sha256Digest(CONSTRUCTION_ROLE_REVISION),
        authority=construction_authority_binding(review),
    )
