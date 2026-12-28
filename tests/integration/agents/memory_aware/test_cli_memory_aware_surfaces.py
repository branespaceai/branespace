from __future__ import annotations

import io
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import ANY, patch

from branespace.app.cli.main import main
from branespace.app.services.agents.runs.core import AgentRunInvocationResult
from branespace.app.services.agents.runs.memory_aware import (
    AgentRunMemoryObserveSelection,
    AgentRunMemoryRecallSelection,
    MemoryAwareAgentRunProfilePlan,
)
from branespace.app.services.memory.operation_contracts.dtos import (
    MemoryOperationAuthorityCommandResult,
)
from branespace.app.services.models.embedding import ModelEmbeddingAuthorityCommandResult
from branespace.kernel.domain.governance.commands import LOCAL_CLI_COMMAND_ORIGIN

APP_HOME = Path("/tmp/cli-memory-aware-home")
SOURCE_ROOT = Path("/tmp/cli-memory-aware-plugins")
AGENT_PROVIDER_ID = "ai.example.agent.default"
MODEL_PROVIDER_ID = "ai.example.model.default"
MODEL_ID = "example-model"
RECALL_PROVIDER_ONE = "ai.example.memory.recall_one"
RECALL_PROVIDER_TWO = "ai.example.memory.recall_two"
OBSERVE_PROVIDER_ONE = "ai.example.memory.observe_one"
OBSERVE_PROVIDER_TWO = "ai.example.memory.observe_two"
PRIVATE_PROMPT = "PRIVATE_MEMORY_AWARE_PROMPT_NEVER_ECHOED"
PRIVATE_FAILURE = "PRIVATE_RUNTIME_FAILURE_NEVER_ECHOED"

EXPECTED_PROFILE = MemoryAwareAgentRunProfilePlan(
    recall=(
        AgentRunMemoryRecallSelection(
            provider_id=RECALL_PROVIDER_ONE,
            memory_scope_id="memory.scope.recall_one",
            required=True,
        ),
        AgentRunMemoryRecallSelection(
            provider_id=RECALL_PROVIDER_TWO,
            memory_scope_id="memory.scope.recall_two",
            required=False,
        ),
    ),
    observe=(
        AgentRunMemoryObserveSelection(
            provider_id=OBSERVE_PROVIDER_ONE,
            memory_scope_id="memory.scope.observe_one",
            required=False,
        ),
        AgentRunMemoryObserveSelection(
            provider_id=OBSERVE_PROVIDER_TWO,
            memory_scope_id="memory.scope.observe_two",
            required=True,
        ),
    ),
)


class MemoryAwareCliSurfaceTests(unittest.TestCase):
    def test_memory_aware_invoke_reads_only_stdin_and_preserves_selector_order(self) -> None:
        result = agent_run_result(
            response_envelope=SimpleNamespace(text_outputs=("safe model output",)),
        )

        with (
            patch("sys.stdin", io.StringIO(PRIVATE_PROMPT)),
            patch(
                "branespace.app.cli.main.invoke_memory_aware_agent_run_in_foreground_from_local_operator",
                return_value=result,
            ) as invoke_service,
        ):
            code, stdout, stderr = self.run_cli(memory_aware_invoke_args())

        self.assertEqual(code, 0)
        self.assertEqual(stderr, "")
        self.assertIn("safe model output", stdout)
        self.assertNotIn(PRIVATE_PROMPT, stdout)
        invoke_service.assert_called_once_with(
            storage_provider=ANY,
            native_stats_repository=None,
            memory_native_vector_layouts=None,
            home=APP_HOME,
            request_payload={
                "schema_version": 1,
                "goal": [{"type": "text", "text": PRIVATE_PROMPT}],
                "metadata": {},
            },
            profile_plan=EXPECTED_PROFILE,
            agent_provider_id=AGENT_PROVIDER_ID,
            model_provider_id=MODEL_PROVIDER_ID,
            model_id=MODEL_ID,
            plugin_source_roots=(SOURCE_ROOT,),
        )

    def test_memory_aware_invoke_never_echoes_prompt_on_foreground_failure(self) -> None:
        with (
            patch("sys.stdin", io.StringIO(PRIVATE_PROMPT)),
            patch(
                "branespace.app.cli.main.invoke_memory_aware_agent_run_in_foreground_from_local_operator",
                side_effect=RuntimeError(f"{PRIVATE_FAILURE}: {PRIVATE_PROMPT}"),
            ),
        ):
            code, stdout, stderr = self.run_cli(memory_aware_invoke_args())

        self.assertEqual(code, 1)
        self.assertEqual(stdout, "")
        self.assertEqual(stderr, "Memory-aware agent run invocation failed.\n")
        self.assertNotIn(PRIVATE_PROMPT, stderr)
        self.assertNotIn(PRIVATE_FAILURE, stderr)

        with patch(
            "branespace.app.cli.main.invoke_memory_aware_agent_run_in_foreground_from_local_operator"
        ) as invoke_service:
            code, stdout, stderr = self.run_cli(
                [*memory_aware_invoke_args(), "--prompt", PRIVATE_PROMPT]
            )

        self.assertEqual(code, 2)
        self.assertEqual(stdout, "")
        self.assertEqual(
            stderr,
            "branespace: error: unrecognized arguments for sensitive command.\n",
        )
        self.assertNotIn(PRIVATE_PROMPT, stderr)
        invoke_service.assert_not_called()

    def run_cli(self, argv: list[str]) -> tuple[int, str, str]:
        stdout = io.StringIO()
        stderr = io.StringIO()
        with patch("sys.stdout", stdout), patch("sys.stderr", stderr):
            try:
                code = main(argv)
            except SystemExit as exc:
                code = int(exc.code)
        return code, stdout.getvalue(), stderr.getvalue()


def memory_aware_profile_args() -> list[str]:
    return [
        "--home",
        str(APP_HOME),
        "--plugin-source-root",
        str(SOURCE_ROOT),
        "--agent-provider-id",
        AGENT_PROVIDER_ID,
        "--model-provider-id",
        MODEL_PROVIDER_ID,
        "--model-id",
        MODEL_ID,
        "--memory-recall",
        RECALL_PROVIDER_ONE,
        "memory.scope.recall_one",
        "required",
        "--memory-recall",
        RECALL_PROVIDER_TWO,
        "memory.scope.recall_two",
        "optional",
        "--memory-observe",
        OBSERVE_PROVIDER_ONE,
        "memory.scope.observe_one",
        "optional",
        "--memory-observe",
        OBSERVE_PROVIDER_TWO,
        "memory.scope.observe_two",
        "required",
    ]


def memory_aware_invoke_args() -> list[str]:
    return ["agent-runs", "memory-aware-invoke", *memory_aware_profile_args()]


def memory_authority_args(
    *,
    operation: str,
    role: str,
    target_provider: str,
) -> list[str]:
    return [
        "agent-runs",
        "memory-authority",
        operation,
        *memory_aware_profile_args(),
        "--memory-role",
        role,
        "--memory-provider-id",
        target_provider,
        "--actor-id",
        "local-user",
    ]


def embedding_authority_args(operation: str) -> list[str]:
    return [
        "model-embedding",
        "authority",
        operation,
        "--home",
        str(APP_HOME),
        "--plugin-source-root",
        str(SOURCE_ROOT),
        "--caller-plugin-id",
        "ai.example.memory",
        "--provider-id",
        MODEL_PROVIDER_ID,
        "--model-id",
        "embed-example",
        "--actor-id",
        "local-user",
    ]


def agent_run_result(*, response_envelope: object) -> AgentRunInvocationResult:
    return AgentRunInvocationResult(
        app_home=APP_HOME,
        command_name="kernel.agent_runs.invoke",
        command_origin=LOCAL_CLI_COMMAND_ORIGIN,
        command_allowed=True,
        command_reason="allowed",
        initiator_kind="plugin",
        initiator_id="ai.example.caller",
        caller_plugin_id="ai.example.caller",
        requested_agent_provider_id=AGENT_PROVIDER_ID,
        requested_model_provider_id=MODEL_PROVIDER_ID,
        selected_model_id=MODEL_ID,
        invocation_state="succeeded",
        invocation_reason="agent run completed.",
        agent_run_invocation_id="agent-invocation-1",
        job_id="job-1",
        run_id="run-1",
        move_id="move-1",
        child_model_invocation_id="model-invocation-1",
        response_envelope=response_envelope,
        trace_event_id="event-1",
        trace_event_sequence=1,
    )


def memory_authority_result(
    *,
    operation: str,
    provider_id: str,
    capability_name: str,
) -> MemoryOperationAuthorityCommandResult:
    return MemoryOperationAuthorityCommandResult(
        app_home=APP_HOME,
        operation=operation,
        caller_plugin_id="ai.example.agent",
        capability_name=capability_name,
        risk_class="high",
        provider_id=provider_id,
        provider_plugin_id=provider_id.rsplit(".", maxsplit=1)[0],
        participant_ordinal=1,
        participant_required=True,
        binding_schema_id=f"{capability_name}.binding.v1",
        binding_digest="sha256:" + ("c" * 64),
        authority_scope_schema_id=f"{capability_name}.authority_scope.v1",
        authority_scope_digest="sha256:" + ("d" * 64),
        status="active" if operation == "grant" else "revoked",
        grant_found=operation == "revoke",
    )


def embedding_authority_result(*, operation: str) -> ModelEmbeddingAuthorityCommandResult:
    return ModelEmbeddingAuthorityCommandResult(
        app_home=APP_HOME,
        operation=operation,
        caller_plugin_id="ai.example.memory",
        capability_name="model.embed",
        risk_class="high",
        provider_id=MODEL_PROVIDER_ID,
        provider_plugin_id="ai.example.model",
        provider_class="local_runtime",
        model_id="embed-example",
        data_egress_class="local_process",
        connection_type_id="ai.example.model.connection.runtime",
        vector_space_schema_id="model.embed.vector_space.v1",
        vector_space_digest="sha256:" + ("e" * 64),
        authority_scope_schema_id="model.embed.authority_scope.v1",
        authority_scope_digest="sha256:" + ("f" * 64),
        status="active" if operation == "grant" else "revoked",
        grant_found=operation == "revoke",
    )


if __name__ == "__main__":
    unittest.main()
