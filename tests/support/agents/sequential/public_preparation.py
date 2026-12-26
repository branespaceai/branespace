from __future__ import annotations

import tempfile
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from branespace.app.services.agents.runs.sequential.preparation.initial.preparation import (
    prepare_memory_bound_local_cli_sequential_run,
    prepare_memory_disabled_local_cli_sequential_run,
)
from tests.support.agents.sequential.runtime import (
    AGENT_PROVIDER_ID,
    SequentialRuntimeFixture,
    sequential_runtime_fixture,
)
from tests.support.memory.operations.operation_plan_dependencies import (
    MODEL_INFER_PROVIDER_ID,
    RETENTION_MODEL_ID,
)
from tests.support.secrets.recording_vault import RecordingReadWriteVault

MEMORY_RECALL_PROVIDER_ID = "ai.branespace.fixture.memory_plan_1.recall"
MEMORY_OBSERVE_PROVIDER_ID = "ai.branespace.fixture.memory_plan_1.observe"
MEMORY_SCOPE_ID = "fixture.memory.scope.sequential.v1"
_HANDLER_SOURCE = (
    "def handle(request, context):\n"
    "    return {'schema_version': 1, 'output': "
    "[{'type': 'text', 'text': request['goal'][0]['text']}]}\n"
)


@contextmanager
def public_runtime_fixture(
    *, handler_source: str = _HANDLER_SOURCE, subdirectory: str = "", **options
) -> Iterator[SequentialRuntimeFixture]:
    with (
        tempfile.TemporaryDirectory() as temporary,
        sequential_runtime_fixture(
            Path(temporary) / subdirectory, handler_source=handler_source, **options
        ) as fixture,
    ):
        yield fixture


class _BoundDecisionTerminal:
    def __init__(self, *, approved: bool) -> None:
        self._approved = approved

    def __enter__(self) -> _BoundDecisionTerminal:
        return self

    def __exit__(self, *_values: object) -> None:
        return None

    def present_and_confirm_prepared(
        self,
        *,
        display_bytes: bytes,
        expected_phrase: bytes,
    ) -> bool:
        if b"Memory: bound" not in display_bytes or not expected_phrase.startswith(b"run "):
            raise AssertionError("bound-Memory initial Run plan was not presented exactly")
        return self._approved


class _InterruptingBoundTerminal:
    def __init__(self) -> None:
        self.restored = False

    def __enter__(self) -> _InterruptingBoundTerminal:
        return self

    def __exit__(self, *_values: object) -> None:
        self.restored = True

    def present_and_confirm_prepared(
        self,
        *,
        display_bytes: bytes,
        expected_phrase: bytes,
    ) -> bool:
        if b"Memory: bound" not in display_bytes or not expected_phrase.startswith(b"run "):
            raise AssertionError("bound-Memory interrupt plan was not presented exactly")
        raise KeyboardInterrupt


class _LiveCustodyHookFailure(BaseException):
    pass


def prepare_disabled_fixture(
    fixture: SequentialRuntimeFixture,
    *,
    goal_text: str,
    agent_provider_id: str = AGENT_PROVIDER_ID,
    computer_allowance: int = 2,
    delegation_lifetime_seconds: int = 60,
    vault: object | None = None,
):
    return prepare_memory_disabled_local_cli_sequential_run(
        home=fixture.app_home,
        plugin_source_roots=(fixture.source_root,),
        mounted_runtime=fixture.mounted_runtime,
        runtime_scope=fixture.runtime_scope,
        vault=RecordingReadWriteVault() if vault is None else vault,
        agent_provider_id=agent_provider_id,
        model_provider_id=MODEL_INFER_PROVIDER_ID,
        model_id=RETENTION_MODEL_ID,
        resource_reference=fixture.binding.computer_binding["resource_reference"],
        computer_cwd="/tmp",
        computer_predicates=(_computer_predicate(),),
        computer_allowance=computer_allowance,
        delegation_lifetime_seconds=delegation_lifetime_seconds,
        request_payload=_request_payload(goal_text),
    )


def prepare_bound_fixture(
    fixture: SequentialRuntimeFixture,
    *,
    goal_text: str,
    memory_observe_provider_id: object = MEMORY_OBSERVE_PROVIDER_ID,
    computer_allowance: int = 2,
    vault: object | None = None,
):
    return prepare_memory_bound_local_cli_sequential_run(
        home=fixture.app_home,
        plugin_source_roots=(fixture.source_root,),
        mounted_runtime=fixture.mounted_runtime,
        runtime_scope=fixture.runtime_scope,
        vault=RecordingReadWriteVault() if vault is None else vault,
        agent_provider_id=AGENT_PROVIDER_ID,
        model_provider_id=MODEL_INFER_PROVIDER_ID,
        model_id=RETENTION_MODEL_ID,
        memory_recall_provider_id=MEMORY_RECALL_PROVIDER_ID,
        memory_observe_provider_id=memory_observe_provider_id,
        memory_scope_id=MEMORY_SCOPE_ID,
        resource_reference=fixture.binding.computer_binding["resource_reference"],
        computer_cwd="/tmp",
        computer_predicates=(_computer_predicate(),),
        computer_allowance=computer_allowance,
        delegation_lifetime_seconds=60,
        request_payload=_request_payload(goal_text),
    )


def _computer_predicate() -> dict[str, object]:
    return {
        "schema_id": "computer.execute.predicate.run_delegated.v1",
        "schema_version": 1,
        "predicate_ordinal": 1,
        "approval_requirement": "run_delegated",
        "predicate_kind": "exact_executable",
        "executable": "/bin/printf",
    }


def _request_payload(goal_text: str) -> dict[str, object]:
    return {
        "schema_version": 1,
        "goal": [{"type": "text", "text": goal_text}],
    }
