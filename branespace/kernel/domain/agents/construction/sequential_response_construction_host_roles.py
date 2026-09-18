"""Fixed internal ADR-125 host-role identities and ADR-124 bindings."""

from __future__ import annotations

import hashlib
from collections.abc import Mapping
from typing import Any

from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes
from branespace.kernel.domain.capabilities.contract_primitives import CANONICAL_JSON_PROTOCOL
from branespace.kernel.domain.construction_flows.plans import ConstructionInitiatorBinding
from branespace.kernel.domain.construction_flows.primitives import (
    ConstructionAdapterIdentity,
    ConstructionAuthorityBinding,
    ConstructionContractIdentity,
    ConstructionInitiatorKind,
    ConstructionProfileIdentity,
    Sha256Digest,
)

from ..sequential.contracts.sequential_contract_primitives import (
    AgentRunSequentialContractValidationError,
    freeze,
)
from ..sequential.contracts.sequential_session_metadata import (
    SEQUENTIAL_AGENT_RUN_AUTHORITY_SCOPE_DIGEST_PROTOCOL,
    SEQUENTIAL_AGENT_RUN_AUTHORITY_SCOPE_SCHEMA_ID,
    SequentialAgentRunAuthorityScope,
)

__all__ = (
    "AGENT_RUN_SEQUENTIAL_RESPONSE_CONSTRUCTION_AUTHORITY_CONTRACT_ID",
    "AGENT_RUN_SEQUENTIAL_RESPONSE_CONSTRUCTION_HOST_ROLES",
    "AGENT_RUN_SEQUENTIAL_RESPONSE_CONSTRUCTION_HOST_ROLE_REVISION",
    "AGENT_RUN_SEQUENTIAL_RESPONSE_CONSTRUCTION_HOST_ROLE_REVISION_DIGEST_PROTOCOL",
    "AGENT_RUN_SEQUENTIAL_RESPONSE_SOURCE_RESULT_COMMITMENT_PROTOCOL",
    "agent_run_sequential_response_construction_adapter_identity",
    "agent_run_sequential_response_construction_authority_binding",
    "agent_run_sequential_response_construction_contract_identity",
    "agent_run_sequential_response_construction_host_initiator_binding",
    "agent_run_sequential_response_construction_host_role_revision",
    "agent_run_sequential_response_construction_profile_identity",
)

_STEWARD_ID = "ai.branespace.core.agent_runtime"
_SOURCE_ID = "agent.run.sequential.response_source.v1"
_PORT_ID = "agent.run.sequential.response.before_disclosure.v1"
_SUBJECT_ID = "agent.run.sequential.public_text_subject.v1"
_TRANSFORM_ID = "agent.run.sequential.response.transform.public_text.v1"
_TRANSFORM_DIGEST = "sha256:7ed9728c3260937476d825bd7b03d7756ca33e2e44fd264272e4039a1c0f716b"
_PROFILE_ID = "agent.run.sequential.response_construction.explicit.v1"
_PROFILE_REVISION = "sha256:794fa721ff2d1c64b192363c414a4b94b81be43c606edc39114f560f55d59596"
_GATE_ID = "agent.run.sequential.public_response_gate.v1"
_SINK_ID = "agent.run.sequential.public_response_disclosure.v1"
_CLI_ADAPTER_ID = "agent.run.sequential.public_response_sink.local_cli.v1"
_HTTP_ADAPTER_ID = "agent.run.sequential.public_response_sink.local_http.v1"
_COMMAND_RESULT_ID = "agent.run.sequential.command_result.v2"
AGENT_RUN_SEQUENTIAL_RESPONSE_SOURCE_RESULT_COMMITMENT_PROTOCOL = (
    "agent.run.sequential.response_source_result_commitment.v1"
)

AGENT_RUN_SEQUENTIAL_RESPONSE_CONSTRUCTION_HOST_ROLE_REVISION_DIGEST_PROTOCOL = (
    "agent.run.sequential.response_construction.host_role_revision.v1"
)
AGENT_RUN_SEQUENTIAL_RESPONSE_CONSTRUCTION_HOST_ROLE_REVISION = (
    "sha256:dcf51ff387c4a187d4f1b986b34eda77e8e68f89203a741f06eecffedb916f29"
)
AGENT_RUN_SEQUENTIAL_RESPONSE_CONSTRUCTION_AUTHORITY_CONTRACT_ID = (
    "agent.run.sequential.response_construction.authority.v1"
)

AGENT_RUN_SEQUENTIAL_RESPONSE_CONSTRUCTION_HOST_ROLES: Mapping[str, Any] = freeze(
    {
        "steward_plugin_id": _STEWARD_ID,
        "initiator": {"kind": "host", "initiator_id": "local.node.operator"},
        "profile": {"profile_id": _PROFILE_ID, "profile_revision": _PROFILE_REVISION},
        "source": {
            "adapter_id": _SOURCE_ID,
            "contract_id": _SOURCE_ID,
            "response_schema_id": "agent.run.sequential.response.v1",
            "source_result_commitment_protocol": (
                AGENT_RUN_SEQUENTIAL_RESPONSE_SOURCE_RESULT_COMMITMENT_PROTOCOL
            ),
            "subject_contract_id": _SUBJECT_ID,
            "supported_port_contract_ids": [_PORT_ID],
        },
        "port": {
            "contract_id": _PORT_ID,
            "subject_contract_id": _SUBJECT_ID,
            "transform_protocol": {
                "steward_plugin_id": _STEWARD_ID,
                "contract_id": _TRANSFORM_ID,
                "contract_digest": _TRANSFORM_DIGEST,
            },
            "sink_contract_id": _SINK_ID,
        },
        "subject": {"contract_id": _SUBJECT_ID},
        "gate": {
            "adapter_id": _GATE_ID,
            "contract_id": _GATE_ID,
            "subject_contract_id": _SUBJECT_ID,
        },
        "sink": {
            "adapter_by_origin": {"local.cli": _CLI_ADAPTER_ID, "local.http": _HTTP_ADAPTER_ID},
            "contract_id": _SINK_ID,
            "subject_contract_id": _SUBJECT_ID,
            "command_result_schema_id": _COMMAND_RESULT_ID,
            "destination_scope_commitment_source": "outer_sequential_authority_scope_digest",
        },
        "authority": {
            "contract_id": AGENT_RUN_SEQUENTIAL_RESPONSE_CONSTRUCTION_AUTHORITY_CONTRACT_ID,
            "scope_schema_id": SEQUENTIAL_AGENT_RUN_AUTHORITY_SCOPE_SCHEMA_ID,
            "scope_digest_protocol": SEQUENTIAL_AGENT_RUN_AUTHORITY_SCOPE_DIGEST_PROTOCOL,
            "binding_scope_commitment_source": "outer_sequential_authority_scope_digest",
        },
        "failure_policy": "withhold",
        "fallback_policy": "none",
        "retry_policy": "none",
    }
)

_HOST_ROLE_CONTRACT_IDS = frozenset(
    {
        _SOURCE_ID,
        _PORT_ID,
        _SUBJECT_ID,
        _GATE_ID,
        _SINK_ID,
        AGENT_RUN_SEQUENTIAL_RESPONSE_CONSTRUCTION_AUTHORITY_CONTRACT_ID,
    }
)
_HOST_ROLE_ADAPTER_IDS = frozenset({_SOURCE_ID, _GATE_ID, _CLI_ADAPTER_ID, _HTTP_ADAPTER_ID})


def agent_run_sequential_response_construction_host_role_revision() -> str:
    envelope = {
        "canonical_json_protocol": CANONICAL_JSON_PROTOCOL,
        "digest_protocol": (
            AGENT_RUN_SEQUENTIAL_RESPONSE_CONSTRUCTION_HOST_ROLE_REVISION_DIGEST_PROTOCOL
        ),
        "host_roles": AGENT_RUN_SEQUENTIAL_RESPONSE_CONSTRUCTION_HOST_ROLES,
    }
    return "sha256:" + hashlib.sha256(canonical_json_bytes(envelope)).hexdigest()


def agent_run_sequential_response_construction_contract_identity(
    contract_id: str,
) -> ConstructionContractIdentity:
    if type(contract_id) is not str or contract_id not in _HOST_ROLE_CONTRACT_IDS | {_TRANSFORM_ID}:
        raise AgentRunSequentialContractValidationError(
            "contract_id is not a fixed response-construction contract."
        )
    digest = (
        _TRANSFORM_DIGEST
        if contract_id == _TRANSFORM_ID
        else (AGENT_RUN_SEQUENTIAL_RESPONSE_CONSTRUCTION_HOST_ROLE_REVISION)
    )
    return ConstructionContractIdentity(
        steward_id=_STEWARD_ID,
        contract_id=contract_id,
        contract_digest=Sha256Digest(digest),
    )


def agent_run_sequential_response_construction_adapter_identity(
    adapter_id: str,
) -> ConstructionAdapterIdentity:
    if type(adapter_id) is not str or adapter_id not in _HOST_ROLE_ADAPTER_IDS:
        raise AgentRunSequentialContractValidationError(
            "adapter_id is not a fixed response-construction adapter."
        )
    return ConstructionAdapterIdentity(
        adapter_id=adapter_id,
        adapter_revision=Sha256Digest(
            AGENT_RUN_SEQUENTIAL_RESPONSE_CONSTRUCTION_HOST_ROLE_REVISION
        ),
    )


def agent_run_sequential_response_construction_profile_identity() -> ConstructionProfileIdentity:
    return ConstructionProfileIdentity(
        profile_id=_PROFILE_ID,
        profile_revision=Sha256Digest(_PROFILE_REVISION),
    )


def agent_run_sequential_response_construction_authority_binding(
    scope: SequentialAgentRunAuthorityScope,
) -> ConstructionAuthorityBinding:
    if type(scope) is not SequentialAgentRunAuthorityScope:
        raise AgentRunSequentialContractValidationError(
            "scope must be an exact sequential agent authority scope."
        )
    return ConstructionAuthorityBinding(
        authority_contract=agent_run_sequential_response_construction_contract_identity(
            AGENT_RUN_SEQUENTIAL_RESPONSE_CONSTRUCTION_AUTHORITY_CONTRACT_ID
        ),
        scope_commitment=Sha256Digest(scope.digest),
    )


def agent_run_sequential_response_construction_host_initiator_binding(
    scope: SequentialAgentRunAuthorityScope,
) -> ConstructionInitiatorBinding:
    return ConstructionInitiatorBinding(
        kind=ConstructionInitiatorKind.HOST,
        initiator_id="local.node.operator",
        initiator_revision=Sha256Digest(
            AGENT_RUN_SEQUENTIAL_RESPONSE_CONSTRUCTION_HOST_ROLE_REVISION
        ),
        authority=agent_run_sequential_response_construction_authority_binding(scope),
    )
