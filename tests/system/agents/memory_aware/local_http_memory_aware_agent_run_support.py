from __future__ import annotations

import unittest
from contextlib import closing
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from unittest.mock import patch

from branespace.app.services.agents.runs.memory_aware import (
    AgentRunMemoryObserveSelection,
    AgentRunMemoryRecallSelection,
    MemoryAwareAgentRunInvocationResult,
    MemoryAwareAgentRunLaneResult,
    MemoryAwareAgentRunProfilePlan,
)
from branespace.app.services.extensions.runtime import (
    PluginRuntimeLoadingResult,
    mount_plugin_runtime,
)
from branespace.app.services.governance.local_access.http_memory_aware_agent_runs import (
    invoke_memory_aware_agent_run_from_local_http,
)
from branespace.app.services.memory.operation_contracts.bindings import _profile_digest
from branespace.app.services.memory.operation_contracts.dtos import MEMORY_SCOPE_PROFILE_SCHEMA_ID
from branespace.bootstrap.home.paths import ensure_home
from branespace.data_layer.sqlite.database.manager import (
    connect_database,
    database_path,
    initialize_database,
)
from branespace.kernel.domain.agents.memory_aware.memory_aware_primitives import (
    AGENT_RUN_MEMORY_AWARE_EXECUTION_PROFILE,
    AGENT_RUN_MEMORY_OBSERVE_PROVIDER_ROLE,
    AGENT_RUN_MEMORY_RECALL_PROVIDER_ROLE,
)
from branespace.kernel.domain.agents.runs.agent_run_contracts import AgentRunResponse
from branespace.kernel.domain.agents.runs.agent_run_primitives import (
    AGENT_RUN_INVOKE_COMMAND,
    AGENT_RUN_LOCAL_OPERATOR_ACTOR_ID,
    AGENT_RUN_LOCAL_OPERATOR_INITIATOR_KIND,
)
from branespace.kernel.domain.extensions.runtime import (
    Job,
    JobState,
    Move,
    MoveState,
    Run,
    RunState,
)
from branespace.kernel.domain.governance.commands import LOCAL_HTTP_COMMAND_ORIGIN
from branespace.kernel.domain.memory.memory_operation_authority import (
    MEMORY_OBSERVE_AUTHORITY_SCOPE_SCHEMA_ID,
    MEMORY_OBSERVE_BINDING_SCHEMA_ID,
    MEMORY_RECALL_AUTHORITY_SCOPE_SCHEMA_ID,
    MEMORY_RECALL_BINDING_SCHEMA_ID,
)
from branespace.kernel.domain.memory.memory_operations import (
    MEMORY_OBSERVE_CAPABILITY_NAME,
    MEMORY_RECALL_CAPABILITY_NAME,
)
from branespace.kernel.domain.substrate.events import Event
from branespace.kernel.services.agent_runs import (
    AGENT_RUN_COMPLETED_REASON,
    AgentRunFactValidationResult,
)
from tests.support.substrate.home import sqlite_storage_provider

NOW = datetime(2026, 7, 22, 10, 0, 0, tzinfo=UTC)
IDEMPOTENCY_KEY = "memory-aware-agent-request-1"
AGENT_PROVIDER_ID = "agent.provider.primary"
MODEL_PROVIDER_ID = "model.provider.primary"
MODEL_ID = "model.primary"
PRIVATE_PROMPT_A = "PRIVATE_MEMORY_AWARE_PROMPT_A"
PRIVATE_PROMPT_B = "PRIVATE_MEMORY_AWARE_PROMPT_B"
PRIVATE_OUTPUT = "PRIVATE_MEMORY_AWARE_OUTPUT"
PRIVATE_EXCEPTION = "PRIVATE_MEMORY_AWARE_EXCEPTION_DETAIL"
JOB_ID = "123e4567-e89b-42d3-a456-426614174010"
RUN_ID = "123e4567-e89b-42d3-a456-426614174011"
MOVE_ID = "123e4567-e89b-42d3-a456-426614174012"
CHILD_INVOCATION_ID = "123e4567-e89b-42d3-a456-426614174013"
TRACE_EVENT_ID = "123e4567-e89b-42d3-a456-426614174014"
FOREIGN_JOB_ID = "123e4567-e89b-42d3-a456-426614174020"
FOREIGN_TRACE_EVENT_ID = "123e4567-e89b-42d3-a456-426614174024"

COMMANDS_MODULE = (
    "branespace.app.services.governance.local_access.http_memory_aware_agent_runs.commands"
)
PRIVATE_INVOKE = f"{COMMANDS_MODULE}._invoke_memory_aware_agent_run_from_local_http_with_id"


def fixed_clock() -> datetime:
    return NOW


def initialized_host(root: Path):
    app_home = ensure_home(root / ".branespace")
    initialize_database(app_home)
    source_root = root / "plugins"
    mounted_runtime = mount_plugin_runtime(
        home=app_home,
        loading_result=PluginRuntimeLoadingResult.empty(),
        source_roots=(source_root,),
    )
    return app_home, source_root, mounted_runtime


def profile_plan() -> MemoryAwareAgentRunProfilePlan:
    return MemoryAwareAgentRunProfilePlan(
        recall=(
            AgentRunMemoryRecallSelection(
                provider_id="memory.recall.primary",
                memory_scope_id="memory.scope.personal",
                required=True,
            ),
            AgentRunMemoryRecallSelection(
                provider_id="memory.recall.secondary",
                memory_scope_id="memory.scope.projects",
                required=False,
            ),
        ),
        observe=(
            AgentRunMemoryObserveSelection(
                provider_id="memory.observe.primary",
                memory_scope_id="memory.scope.personal",
                required=True,
            ),
            AgentRunMemoryObserveSelection(
                provider_id="memory.observe.secondary",
                memory_scope_id="memory.scope.archive",
                required=False,
            ),
        ),
    )


def request_payload(prompt: str) -> dict[str, Any]:
    return {
        "schema_version": 1,
        "goal": [{"type": "text", "text": prompt}],
        "metadata": {},
    }


def invoke_fixture(
    app_home: Path,
    source_root: Path,
    mounted_runtime,
    *,
    authority_scope: str,
    prompt: str,
    plan: MemoryAwareAgentRunProfilePlan | None = None,
    agent_provider_id: str = AGENT_PROVIDER_ID,
    model_provider_id: str = MODEL_PROVIDER_ID,
    model_id: str = MODEL_ID,
    fact_reader: Any = None,
):
    with patch(
        f"{COMMANDS_MODULE}.read_agent_run_facts",
        side_effect=durable_agent_facts if fact_reader is None else fact_reader,
    ):
        return invoke_memory_aware_agent_run_from_local_http(
            storage_provider=sqlite_storage_provider(app_home),
            home=app_home,
            authority_scope=authority_scope,
            idempotency_key=IDEMPOTENCY_KEY,
            request_payload=request_payload(prompt),
            profile_plan=plan or profile_plan(),
            agent_provider_id=agent_provider_id,
            model_provider_id=model_provider_id,
            model_id=model_id,
            mounted_runtime=mounted_runtime,
            plugin_source_roots=(source_root,),
            clock=fixed_clock,
        )


def durable_agent_facts(*, app_home: Path, job_id: str) -> AgentRunFactValidationResult:
    rows = tuple(
        row
        for row in command_idempotency_rows(app_home)
        if row["profile_namespace"] == AGENT_RUN_MEMORY_AWARE_EXECUTION_PROFILE
    )
    if len(rows) != 1:
        raise AssertionError("expected one Memory-aware idempotency reservation")
    timestamp = "2026-07-22T10:00:00Z"
    result = invocation_result(
        app_home=app_home,
        invocation_id=rows[0]["invocation_id"],
        agent_provider_id=AGENT_PROVIDER_ID,
        model_provider_id=MODEL_PROVIDER_ID,
        model_id=MODEL_ID,
    )
    return AgentRunFactValidationResult(
        validation_state="completed",
        reason_code=AGENT_RUN_COMPLETED_REASON,
        errors=(),
        job=Job(
            id=JOB_ID,
            job_type="agent.run",
            state=JobState.COMPLETED,
            payload={
                "agent_provider_id": result.requested_agent_provider_id,
                "agent_provider_plugin_id": result.agent_provider_plugin_id,
                "execution_profile": result.execution_profile,
                "binding_digest": result.binding_digest,
                "agent_authority_scope_schema_id": result.authority_scope_schema_id,
                "agent_authority_scope_digest": result.authority_scope_digest,
                "memory_recall_providers": durable_lane_slots(result.memory_recall_lanes),
                "memory_observe_providers": durable_lane_slots(result.memory_observe_lanes),
            },
            created_at=timestamp,
            updated_at=timestamp,
        ),
        run=Run(
            id=RUN_ID,
            job_id=JOB_ID,
            state=RunState.COMPLETED,
            created_at=timestamp,
            updated_at=timestamp,
        ),
        move=Move(
            id=MOVE_ID,
            run_id=RUN_ID,
            sequence=1,
            move_type="model.infer",
            state=MoveState.COMPLETED,
            payload={
                "agent_provider_id": result.requested_agent_provider_id,
                "agent_provider_plugin_id": result.agent_provider_plugin_id,
                "model_provider_id": result.requested_model_provider_id,
                "model_provider_plugin_id": result.model_provider_plugin_id,
                "selected_model_id": result.selected_model_id,
                "execution_profile": result.execution_profile,
                "binding_digest": result.binding_digest,
                "model_authority_scope_schema_id": (result.model_authority_scope_schema_id),
                "model_authority_scope_digest": result.model_authority_scope_digest,
            },
            created_at=timestamp,
            updated_at=timestamp,
        ),
        agent_run_invocation_id=rows[0]["invocation_id"],
        child_model_invocation_id=CHILD_INVOCATION_ID,
        outer_trace_event=Event(
            sequence=41,
            id=TRACE_EVENT_ID,
            event_type="test.agent.trace",
            actor_id=None,
            source="test",
            payload={},
            created_at=timestamp,
        ),
    )


def failed_facts_without_durable_child(
    *,
    app_home: Path,
    job_id: str,
) -> AgentRunFactValidationResult:
    return replace(
        durable_agent_facts(app_home=app_home, job_id=job_id),
        validation_state="failed",
        reason_code="agent_provider_failed",
        child_model_invocation_id=None,
    )


def invocation_result(
    *,
    app_home: Path,
    invocation_id: str | None,
    agent_provider_id: str,
    model_provider_id: str,
    model_id: str,
    invocation_state: str = "succeeded",
    invocation_reason: str = "agent run completed.",
) -> MemoryAwareAgentRunInvocationResult:
    plan = profile_plan()
    succeeded = invocation_state == "succeeded"
    job_id = JOB_ID if succeeded else None
    run_id = RUN_ID if succeeded else None
    move_id = MOVE_ID if succeeded else None
    response = (
        AgentRunResponse.from_payload(
            {
                "schema_version": 1,
                "job_id": job_id,
                "run_id": run_id,
                "move_id": move_id,
                "output": [{"type": "text", "text": PRIVATE_OUTPUT}],
            }
        )
        if succeeded
        else None
    )
    return MemoryAwareAgentRunInvocationResult(
        app_home=app_home,
        command_name=AGENT_RUN_INVOKE_COMMAND,
        command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
        command_allowed=True,
        command_reason="direct local HTTP command admitted.",
        initiator_kind=AGENT_RUN_LOCAL_OPERATOR_INITIATOR_KIND,
        initiator_id=AGENT_RUN_LOCAL_OPERATOR_ACTOR_ID,
        caller_plugin_id=None,
        requested_agent_provider_id=agent_provider_id,
        requested_model_provider_id=model_provider_id,
        selected_model_id=model_id,
        invocation_state=invocation_state,
        invocation_reason=invocation_reason,
        agent_run_invocation_id=invocation_id,
        job_id=job_id,
        run_id=run_id,
        move_id=move_id,
        child_model_invocation_id=(CHILD_INVOCATION_ID if succeeded else None),
        response_envelope=response,
        trace_event_id=(TRACE_EVENT_ID if succeeded else None),
        trace_event_sequence=(41 if succeeded else None),
        execution_profile=AGENT_RUN_MEMORY_AWARE_EXECUTION_PROFILE,
        agent_provider_plugin_id="plugin.agent.primary",
        model_provider_plugin_id="plugin.model.primary",
        binding_schema_id="agent.run.memory_aware.binding.v1",
        binding_digest="sha256:" + "a" * 64,
        authority_scope_schema_id="agent.run.memory_aware.authority_scope.v1",
        authority_scope_digest="sha256:" + "b" * 64,
        model_authority_scope_schema_id="model.infer.authority_scope.v1",
        model_authority_scope_digest="sha256:" + "c" * 64,
        runtime_requirement_digest="sha256:" + "d" * 64,
        memory_recall_lanes=memory_lane_results(
            plan.recall,
            role=AGENT_RUN_MEMORY_RECALL_PROVIDER_ROLE,
            capability_name=MEMORY_RECALL_CAPABILITY_NAME,
            binding_schema_id=MEMORY_RECALL_BINDING_SCHEMA_ID,
            authority_scope_schema_id=MEMORY_RECALL_AUTHORITY_SCOPE_SCHEMA_ID,
        ),
        memory_observe_lanes=memory_lane_results(
            plan.observe,
            role=AGENT_RUN_MEMORY_OBSERVE_PROVIDER_ROLE,
            capability_name=MEMORY_OBSERVE_CAPABILITY_NAME,
            binding_schema_id=MEMORY_OBSERVE_BINDING_SCHEMA_ID,
            authority_scope_schema_id=MEMORY_OBSERVE_AUTHORITY_SCOPE_SCHEMA_ID,
        ),
    )


def memory_lane_results(
    selections: tuple[object, ...],
    *,
    role: str,
    capability_name: str,
    binding_schema_id: str,
    authority_scope_schema_id: str,
) -> tuple[MemoryAwareAgentRunLaneResult, ...]:
    return tuple(
        MemoryAwareAgentRunLaneResult(
            role=role,
            capability_name=capability_name,
            provider_id=selection.provider_id,
            provider_plugin_id=f"plugin.{selection.provider_id}",
            participant_ordinal=ordinal,
            participant_required=selection.required,
            memory_scope_digest=_profile_digest(
                schema_id=MEMORY_SCOPE_PROFILE_SCHEMA_ID,
                identity_field="memory_scope_id",
                identity=selection.memory_scope_id,
            ),
            binding_schema_id=binding_schema_id,
            binding_digest="sha256:" + f"{ordinal + 1:x}" * 64,
            authority_scope_schema_id=authority_scope_schema_id,
            authority_scope_digest="sha256:" + f"{ordinal + 3:x}" * 64,
        )
        for ordinal, selection in enumerate(selections)
    )


def durable_lane_slots(
    lanes: tuple[MemoryAwareAgentRunLaneResult, ...],
) -> list[dict[str, object]]:
    return [
        {
            "provider_id": lane.provider_id,
            "provider_plugin_id": lane.provider_plugin_id,
            "participant_ordinal": lane.participant_ordinal,
            "participant_required": lane.participant_required,
            "binding_digest": lane.binding_digest,
            "authority_scope_schema_id": lane.authority_scope_schema_id,
            "authority_scope_digest": lane.authority_scope_digest,
        }
        for lane in lanes
    ]


def command_idempotency_rows(app_home: Path) -> tuple[dict[str, object], ...]:
    with closing(connect_database(database_path(app_home))) as connection:
        rows = connection.execute(
            """
            SELECT *
            FROM command_idempotency
            ORDER BY profile_namespace, idempotency_key
            """
        ).fetchall()
    return tuple(dict(row) for row in rows)


def assert_no_private_content(
    test: unittest.TestCase,
    rows: tuple[dict[str, object], ...],
) -> None:
    durable = repr(rows)
    for private_value in (
        PRIVATE_PROMPT_A,
        PRIVATE_PROMPT_B,
        PRIVATE_OUTPUT,
        PRIVATE_EXCEPTION,
    ):
        test.assertNotIn(private_value, durable)


if __name__ == "__main__":
    unittest.main()
