from __future__ import annotations

import tempfile
import unittest
from contextlib import ExitStack

from branespace.app.runtime.storage.selection import select_core_storage
from branespace.app.services.agents.runs.sequential.execution.lifecycle.lifecycle_types import (
    SequentialMoveRole,
)
from branespace.data_layer.sqlite.agents.delegations.inspection import (
    SQLiteSequentialMoveFactRows,
)
from branespace.kernel.domain.agents.runs.capability_invocation_traces import (
    CAPABILITY_INVOCATION_TRACE_EVENT_SOURCE,
    CAPABILITY_INVOCATION_TRACED_EVENT_TYPE,
    capability_invocation_trace_payload,
)
from branespace.kernel.domain.agents.sequential.contracts.sequential_native_tool_bindings import (
    SEQUENTIAL_IMAGE_GENERATION_BINDING_SCHEMA_ID,
    SEQUENTIAL_WEB_SEARCH_BINDING_SCHEMA_ID,
    SequentialNativeToolBinding,
)
from branespace.kernel.domain.agents.sequential.contracts.sequential_native_tool_facts import (
    SEQUENTIAL_NATIVE_TOOL_EVENT_SOURCE,
    SEQUENTIAL_NATIVE_TOOL_INTENT_EVENT_TYPE,
    SEQUENTIAL_NATIVE_TOOL_RELATION_TYPE,
    sequential_native_tool_intent_payload,
    sequential_native_tool_relation_participants,
)
from branespace.kernel.domain.agents.sequential.contracts.sequential_requirements import (
    AGENT_RUN_SEQUENTIAL_CONVERSATION_TOOLS_TRUSTED_HOST_EXECUTION_PROFILE,
    AgentRunSequentialRuntimeRequirementDescriptor,
    agent_run_sequential_contract_digest,
)
from branespace.kernel.domain.agents.sequential.contracts.sequential_session_metadata import (
    SequentialAgentRunBinding,
    validate_sequential_agent_run_job_metadata,
)
from branespace.kernel.domain.extensions.runtime import Move, MoveState
from branespace.kernel.domain.substrate.branes import Relation
from branespace.kernel.domain.substrate.events import Event
from branespace.kernel.domain.tools.capabilities.image_generation_authority_v2 import (
    ImageGenerationAuthorityScope,
)
from branespace.kernel.domain.tools.capabilities.image_generation_v2 import (
    IMAGE_GENERATE_CAPABILITY_NAME,
    IMAGE_GENERATE_CONTRACT_DIGEST,
    IMAGE_GENERATE_CONTRACT_ID,
    IMAGE_GENERATE_CONTRACT_STEWARD_PLUGIN_ID,
)
from branespace.kernel.domain.tools.capabilities.web_search import (
    WEB_SEARCH_CAPABILITY_NAME,
    WEB_SEARCH_CONTRACT_DIGEST,
    WEB_SEARCH_CONTRACT_ID,
    WEB_SEARCH_CONTRACT_STEWARD_PLUGIN_ID,
)
from branespace.kernel.domain.tools.capabilities.web_search_authority import WebSearchAuthorityScope
from tests.integration.agents.runs.sequential.execution.test_session_initialization import (
    _binding,
    _initialize,
)
from tests.support.agents.storage_inspection.runs import (
    SequentialInspectionStructuralInvalid,
    _move_evidence,
)
from tests.support.substrate.home import initialized_home

_DIGEST_1 = "sha256:" + ("a" * 64)
_DIGEST_2 = "sha256:" + ("b" * 64)
_NOW = "2026-08-01T12:00:00Z"


class SequentialNativeToolTerminalFactTests(unittest.TestCase):
    def test_sqlite_projection_accepts_only_exact_native_terminal_shapes(self) -> None:
        with tempfile.TemporaryDirectory() as temporary, ExitStack() as resources:
            app_home = initialized_home(temporary)
            selected = resources.enter_context(select_core_storage(app_home))
            initialized = _initialize(
                app_home,
                storage_provider=selected.conversation_storage(),
                binding=_tool_binding(),
            )
            assert initialized.custody is not None
            claim = initialized.custody.claim_for_worker_launch()
        metadata = validate_sequential_agent_run_job_metadata(claim.job.payload)

        for role in (
            SequentialMoveRole.IMAGE_GENERATION,
            SequentialMoveRole.WEB_SEARCH,
        ):
            for state in (MoveState.COMPLETED, MoveState.FAILED, MoveState.RUNNING):
                with self.subTest(role=role.value, state=state.value):
                    bundle = _fact_bundle(
                        role=role,
                        state=state,
                        metadata=metadata,
                        claim=claim,
                    )
                    evidence = _move_evidence(
                        bundle,
                        metadata=metadata,
                        delegation=claim.delegation,
                    )

                    self.assertEqual(evidence.intent_event_id, bundle.events[0].id)
                    self.assertIsNone(evidence.terminal_event_id)
                    self.assertEqual(
                        evidence.trace_event_id,
                        None if state is MoveState.RUNNING else bundle.events[1].id,
                    )
                    self.assertEqual(
                        evidence.relation_id,
                        bundle.relations[0].id if state is MoveState.COMPLETED else None,
                    )

        completed = _fact_bundle(
            role=SequentialMoveRole.IMAGE_GENERATION,
            state=MoveState.COMPLETED,
            metadata=metadata,
            claim=claim,
        )
        trace = completed.events[1]
        drifted_payload = dict(trace.payload)
        drifted_payload["selected_provider_id"] = "provider.foreign"
        drifted = Event(
            sequence=trace.sequence,
            id=trace.id,
            event_type=trace.event_type,
            actor_id=trace.actor_id,
            source=trace.source,
            payload=drifted_payload,
            created_at=trace.created_at,
        )
        with self.assertRaises(SequentialInspectionStructuralInvalid):
            _move_evidence(
                SQLiteSequentialMoveFactRows(
                    move=completed.move,
                    events=(completed.events[0], drifted),
                    relations=completed.relations,
                    prior_recall_move=None,
                    prior_computer_move_count=0,
                ),
                metadata=metadata,
                delegation=claim.delegation,
            )


def _fact_bundle(
    *,
    role: SequentialMoveRole,
    state: MoveState,
    metadata: object,
    claim: object,
) -> SQLiteSequentialMoveFactRows:
    binding_field = (
        "image_generation_binding"
        if role is SequentialMoveRole.IMAGE_GENERATION
        else "web_search_binding"
    )
    tool = SequentialNativeToolBinding(metadata["binding"][binding_field])
    move_id = _id(100 if role is SequentialMoveRole.IMAGE_GENERATION else 200)
    move = Move(
        id=move_id,
        run_id=claim.run.id,
        sequence=1,
        move_type=role.move_type,
        state=state,
        payload=_move_metadata(
            role=role,
            metadata=metadata,
            delegation=claim.delegation,
            tool=tool,
        ),
        created_at=_NOW,
        updated_at=_NOW,
    )
    intent = Event(
        sequence=5,
        id=_id(301),
        event_type=SEQUENTIAL_NATIVE_TOOL_INTENT_EVENT_TYPE,
        actor_id=metadata["agent_provider_plugin_id"],
        source=SEQUENTIAL_NATIVE_TOOL_EVENT_SOURCE,
        payload=sequential_native_tool_intent_payload(
            {
                "schema_id": "agent.run.sequential.native_tool_intent.v1",
                "schema_version": 1,
                "invocation_id": metadata["invocation_id"],
                "job_id": claim.job.id,
                "run_id": claim.run.id,
                "move_id": move.id,
                "move_role": role.value,
                "capability_name": tool.payload["capability_name"],
                "agent_provider_id": metadata["agent_provider_id"],
                "agent_provider_plugin_id": metadata["agent_provider_plugin_id"],
                "provider_id": tool.payload["provider_id"],
                "provider_plugin_id": tool.payload["provider_plugin_id"],
                "model_id": tool.payload["model_id"],
                "execution_profile": metadata["execution_profile"],
                "binding_digest": metadata["binding_digest"],
                "role_binding_digest": tool.digest,
                "authority_scope_schema_id": tool.payload["authority_scope_schema_id"],
                "authority_scope_digest": tool.payload["authority_scope_digest"],
                "payload_persisted": False,
                "response_data_persisted": False,
            }
        ),
        created_at=_NOW,
    )
    if state is MoveState.RUNNING:
        return SQLiteSequentialMoveFactRows(
            move=move,
            events=(intent,),
            relations=(),
            prior_recall_move=None,
            prior_computer_move_count=0,
        )
    trace = Event(
        sequence=6,
        id=_id(302),
        event_type=CAPABILITY_INVOCATION_TRACED_EVENT_TYPE,
        actor_id=metadata["agent_provider_plugin_id"],
        source=CAPABILITY_INVOCATION_TRACE_EVENT_SOURCE,
        payload=capability_invocation_trace_payload(
            invocation_id=move.id,
            command_name="capability.invoke",
            command_origin=metadata["initiator"]["command_origin"],
            caller_plugin_id=metadata["agent_provider_plugin_id"],
            capability_name=tool.payload["capability_name"],
            requested_provider_id=tool.payload["provider_id"],
            selected_provider_id=tool.payload["provider_id"],
            selected_provider_plugin_id=tool.payload["provider_plugin_id"],
            selected_capability_name=tool.payload["capability_name"],
            selected_risk_class="high",
            invocation_state=("succeeded" if state is MoveState.COMPLETED else "unavailable"),
            invocation_reason="Bound native-tool invocation completed.",
            provider_error_type=None,
            provider_error_reason=None,
            response_error=None,
        ),
        created_at=_NOW,
    )
    relations = ()
    if state is MoveState.COMPLETED:
        relations = (
            Relation(
                id=_id(303),
                relation_type=SEQUENTIAL_NATIVE_TOOL_RELATION_TYPE,
                participants=sequential_native_tool_relation_participants(
                    move_id=move.id,
                    intent_event_id=intent.id,
                    trace_event_id=trace.id,
                ),
                source_event_id=_id(304),
                created_at=_NOW,
            ),
        )
    return SQLiteSequentialMoveFactRows(
        move=move,
        events=(intent, trace),
        relations=relations,
        prior_recall_move=None,
        prior_computer_move_count=0,
    )


def _move_metadata(
    *,
    role: SequentialMoveRole,
    metadata: object,
    delegation: object,
    tool: SequentialNativeToolBinding,
) -> dict[str, object]:
    prefix = role.value
    return {
        "schema_id": "agent.run.sequential.move_metadata.v1",
        "schema_version": 1,
        "invocation_id": metadata["invocation_id"],
        "agent_provider_id": metadata["agent_provider_id"],
        "agent_provider_plugin_id": metadata["agent_provider_plugin_id"],
        "execution_profile": metadata["execution_profile"],
        "binding_digest": metadata["binding_digest"],
        "authority_scope_schema_id": metadata["authority_scope_schema_id"],
        "authority_scope_digest": metadata["authority_scope_digest"],
        "delegation_id": delegation.delegation_id,
        "delegation_scope_digest": delegation.delegation_scope_digest,
        "delegation_revision_at_admission": 1,
        "move_role": role.value,
        "role_binding_digest": tool.digest,
        f"{prefix}_provider_id": tool.payload["provider_id"],
        f"{prefix}_provider_plugin_id": tool.payload["provider_plugin_id"],
        f"{prefix}_model_id": tool.payload["model_id"],
        f"{prefix}_authority_scope_digest": tool.payload["authority_scope_digest"],
        "payload_persisted": False,
        "response_data_persisted": False,
    }


def _tool_binding() -> SequentialAgentRunBinding:
    profile = AGENT_RUN_SEQUENTIAL_CONVERSATION_TOOLS_TRUSTED_HOST_EXECUTION_PROFILE
    payload = dict(_binding().payload)
    contract_digest = agent_run_sequential_contract_digest(profile)
    payload.update(
        {
            "execution_profile": profile,
            "agent_contract_id": profile,
            "agent_contract_digest": contract_digest,
            "agent_runtime_sidecar_contract_id": profile,
            "agent_runtime_sidecar_contract_digest": contract_digest,
            "image_generation_binding": _native_binding(IMAGE_GENERATE_CAPABILITY_NAME).payload,
            "web_search_binding": _native_binding(WEB_SEARCH_CAPABILITY_NAME).payload,
            "runtime_requirement_digest": AgentRunSequentialRuntimeRequirementDescriptor(
                provider_id=payload["agent_provider_id"],
                provider_plugin_id=payload["agent_provider_plugin_id"],
                execution_profile=profile,
            ).digest,
        }
    )
    return SequentialAgentRunBinding(payload)


def _native_binding(capability_name: str) -> SequentialNativeToolBinding:
    image = capability_name == IMAGE_GENERATE_CAPABILITY_NAME
    provider_id = "provider.image" if image else "provider.web"
    steward = (
        IMAGE_GENERATE_CONTRACT_STEWARD_PLUGIN_ID
        if image
        else WEB_SEARCH_CONTRACT_STEWARD_PLUGIN_ID
    )
    contract_id = IMAGE_GENERATE_CONTRACT_ID if image else WEB_SEARCH_CONTRACT_ID
    contract_digest = IMAGE_GENERATE_CONTRACT_DIGEST if image else WEB_SEARCH_CONTRACT_DIGEST
    authority = (
        ImageGenerationAuthorityScope.from_parts(
            provider_id=provider_id,
            provider_plugin_id="plugin.tools",
            provider_class="cloud_api",
            model_id="tool-model",
            data_egress_class="external_provider",
            connection_type_id="test.connection",
        )
        if image
        else WebSearchAuthorityScope.from_parts(
            provider_id=provider_id,
            provider_plugin_id="plugin.tools",
            provider_class="cloud_api",
            model_id="tool-model",
            data_egress_class="external_provider",
            connection_type_id="test.connection",
        )
    )
    return SequentialNativeToolBinding(
        {
            "schema_id": (
                SEQUENTIAL_IMAGE_GENERATION_BINDING_SCHEMA_ID
                if image
                else SEQUENTIAL_WEB_SEARCH_BINDING_SCHEMA_ID
            ),
            "schema_version": 2 if image else 1,
            "capability_name": capability_name,
            "provider_id": provider_id,
            "provider_plugin_id": "plugin.tools",
            "model_id": "tool-model",
            "activated_manifest_digest": _DIGEST_1,
            "runtime_artifact_revision": _DIGEST_2,
            "contract_steward_plugin_id": steward,
            "contract_id": contract_id,
            "contract_digest": contract_digest,
            "runtime_sidecar_steward_plugin_id": steward,
            "runtime_sidecar_contract_id": contract_id,
            "runtime_sidecar_contract_digest": contract_digest,
            "provider_class": "cloud_api",
            "data_egress_class": "external_provider",
            "connection_type_id": "test.connection",
            "authority_scope_schema_id": authority.schema_id,
            "authority_scope_digest": authority.digest,
        }
    )


def _id(ordinal: int) -> str:
    return f"00000000-0000-4000-8000-{ordinal:012d}"


if __name__ == "__main__":
    unittest.main()
