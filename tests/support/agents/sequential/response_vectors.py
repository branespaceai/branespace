"""Fresh typed display inputs. The independent fixed commitment vector stays literal."""

from __future__ import annotations

from typing import Any

from branespace.kernel.domain.agents.construction import (
    sequential_response_construction as contract,
)


def selection_payload(
    provider_ids: list[str] | None = None,
) -> dict[str, Any]:
    return {
        "schema_id": contract.AGENT_RUN_SEQUENTIAL_RESPONSE_CONSTRUCTION_SELECTION_SCHEMA_ID,
        "schema_version": 1,
        "operator_provider_ids": provider_ids
        if provider_ids is not None
        else [
            "com.example.response.redact",
            "com.example.response.strip_links",
        ],
    }


def stage_payload(
    *,
    ordinal: int,
    provider_id: str,
    provider_plugin_id: str,
    manifest_digest: str,
    runtime_revision: str,
) -> dict[str, Any]:
    return {
        "ordinal": ordinal,
        "provider_id": provider_id,
        "provider_plugin_id": provider_plugin_id,
        "capability_name": contract.AGENT_RUN_SEQUENTIAL_RESPONSE_TRANSFORM_CAPABILITY_NAME,
        "risk_class": "high",
        "activated_manifest_digest": manifest_digest,
        "runtime_artifact_revision": runtime_revision,
        "steward_plugin_id": (
            contract.AGENT_RUN_SEQUENTIAL_RESPONSE_TRANSFORM_CONTRACT_STEWARD_PLUGIN_ID
        ),
        "contract_id": contract.AGENT_RUN_SEQUENTIAL_RESPONSE_TRANSFORM_CONTRACT_ID,
        "contract_digest": contract.AGENT_RUN_SEQUENTIAL_RESPONSE_TRANSFORM_CONTRACT_DIGEST,
        "handler_shape": contract.AGENT_RUN_SEQUENTIAL_RESPONSE_TRANSFORM_HANDLER_SHAPE,
        "configuration_digest": (
            contract.AGENT_RUN_SEQUENTIAL_RESPONSE_TRANSFORM_CONFIGURATION_DIGEST
        ),
    }


def display_payload(
    *,
    sink_adapter_id: str = (
        contract.AGENT_RUN_SEQUENTIAL_PUBLIC_RESPONSE_LOCAL_CLI_SINK_ADAPTER_ID
    ),
    selection: dict[str, Any],
    stages: list[dict[str, Any]],
) -> dict[str, Any]:
    selection_value = contract.AgentRunSequentialResponseConstructionSelection(selection)
    return {
        "schema_id": contract.AGENT_RUN_SEQUENTIAL_RESPONSE_CONSTRUCTION_DISPLAY_SCHEMA_ID,
        "schema_version": 1,
        "profile_id": contract.AGENT_RUN_SEQUENTIAL_RESPONSE_CONSTRUCTION_EXPLICIT_PROFILE_ID,
        "profile_revision": contract.AGENT_RUN_SEQUENTIAL_RESPONSE_CONSTRUCTION_PROFILE_REVISION,
        "selection": selection,
        "selection_digest": (
            contract.agent_run_sequential_response_construction_selection_digest(selection_value)
        ),
        "source_adapter_id": contract.AGENT_RUN_SEQUENTIAL_RESPONSE_SOURCE_ADAPTER_ID,
        "source_response_schema_id": "agent.run.sequential.response.v1",
        "construction_port_id": contract.AGENT_RUN_SEQUENTIAL_RESPONSE_CONSTRUCTION_PORT_ID,
        "subject_id": contract.AGENT_RUN_SEQUENTIAL_PUBLIC_TEXT_SUBJECT_SCHEMA_ID,
        "operator_capability_name": (
            contract.AGENT_RUN_SEQUENTIAL_RESPONSE_TRANSFORM_CAPABILITY_NAME
        ),
        "operator_contract_id": contract.AGENT_RUN_SEQUENTIAL_RESPONSE_TRANSFORM_CONTRACT_ID,
        "operator_contract_digest": (
            contract.AGENT_RUN_SEQUENTIAL_RESPONSE_TRANSFORM_CONTRACT_DIGEST
        ),
        "operator_request_schema_id": (
            contract.AGENT_RUN_SEQUENTIAL_RESPONSE_TRANSFORM_REQUEST_SCHEMA_ID
        ),
        "operator_response_schema_id": (
            contract.AGENT_RUN_SEQUENTIAL_RESPONSE_TRANSFORM_RESPONSE_SCHEMA_ID
        ),
        "stages": stages,
        "execution_location": "local_same_process",
        "mediated_nested_effects": "none",
        "containment": "none",
        "purpose": contract.AGENT_RUN_SEQUENTIAL_RESPONSE_CONSTRUCTION_PURPOSE,
        "gate_id": contract.AGENT_RUN_SEQUENTIAL_PUBLIC_RESPONSE_GATE_ID,
        "sink_contract_id": contract.AGENT_RUN_SEQUENTIAL_PUBLIC_RESPONSE_DISCLOSURE_SCHEMA_ID,
        "sink_adapter_id": sink_adapter_id,
        "command_result_schema_id": (
            contract.AGENT_RUN_SEQUENTIAL_CONSTRUCTED_COMMAND_RESULT_SCHEMA_ID
        ),
        "failure_policy": "withhold",
        "fallback_policy": "none",
        "retry_policy": "none",
    }
