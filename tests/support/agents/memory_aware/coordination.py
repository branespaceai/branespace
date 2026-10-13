from __future__ import annotations

import asyncio
from contextlib import closing, contextmanager, suppress
from pathlib import Path
from unittest.mock import patch

from branespace.app.services.agents.runs.memory_aware import (
    coordinator as memory_aware_coordinator,
)
from branespace.data_layer.sqlite.database.manager import (
    connect_readonly_database,
    database_path,
)
from branespace.data_layer.sqlite.extensions.runtime.store import SQLiteRuntimeStore
from tests.support.agents.memory_aware.execution import (
    _grant_final_model_authority,
    _prepare,
    _request,
)
from tests.support.memory.profiles import profile_fanout as fanout_fixtures
from tests.support.memory.profiles.profile_coordination import _prepare_joined
from tests.support.memory.profiles.profile_fanout import (
    _build_profile_fixture,
    _grant_plan_authorities,
)

_MODEL_OUTPUT_SENTINEL = "Memory-aware coordinator model output 8cb7f"
_ORIGINAL_PROMPT = "fixture input"


@contextmanager
def _prepared_execution(joined):
    recall = observe = prepared = None
    try:
        recall, observe = _prepare_joined(joined)
        _grant_plan_authorities(joined)
        _grant_final_model_authority(joined)
        prepared = _prepare(joined, recall=recall, observe=observe)
        yield prepared
    finally:
        if prepared is not None:
            with suppress(BaseException):
                prepared._revoke()
        else:
            for coordination in (recall, observe):
                if coordination is not None:
                    with suppress(BaseException):
                        coordination._revoke()
        asyncio.run(joined.fixture.mounted_runtime.stop())


def _coordinate_with_observe_probe(*, joined, prepared, invocation_id: str):
    observations: list[tuple[str, tuple[str, ...], str]] = []
    invoke_observe = memory_aware_coordinator._invoke_memory_observe_profile_plan

    def observe_after_terminal(**arguments):
        custody = object.__getattribute__(
            prepared,
            "_PreparedAgentRunMemoryAwareExecution__custody",
        )
        custody_state = object.__getattribute__(
            custody,
            "_AgentRunMemoryAwareOuterInvocationCustody__state",
        )
        runtime_scope = object.__getattribute__(
            custody,
            "_AgentRunMemoryAwareOuterInvocationCustody__runtime_scope",
        )
        if custody_state != "observe_pending" or runtime_scope.active:
            raise AssertionError("handler custody was not quiesced before Observe")
        owner_state = object.__getattribute__(
            arguments["prepared_owner"],
            "_PreparedMemoryProfileCoordination__state",
        )
        if owner_state != "ready":
            raise AssertionError("Observe owner was not live at the terminal boundary")
        observations.append(
            (
                _single_job_state(joined),
                arguments["envelope"].request.text_inputs,
                arguments["envelope"].causal_exclusion_id,
            )
        )
        result = invoke_observe(**arguments)
        if result.fanout_state != "completed":
            raise AssertionError(
                "Observe did not complete: "
                f"{result.fanout_state} {tuple(lane.lane_state for lane in result.lanes)}"
            )
        return result

    with patch.object(
        memory_aware_coordinator,
        "_invoke_memory_observe_profile_plan",
        side_effect=observe_after_terminal,
    ) as observe:
        result = memory_aware_coordinator._coordinate_agent_run_memory_aware_execution(
            prepared_execution=prepared,
            request=_request(),
            agent_run_invocation_id=invocation_id,
            vault=None,
        )
    custody = object.__getattribute__(
        prepared,
        "_PreparedAgentRunMemoryAwareExecution__custody",
    )
    if (
        object.__getattribute__(
            custody,
            "_AgentRunMemoryAwareOuterInvocationCustody__state",
        )
        != "released"
        or object.__getattribute__(
            joined.fixture.outer_prebinding,
            "_AgentRunMemoryAwareOuterPrebinding__state",
        )
        != "revoked"
    ):
        raise AssertionError("final execution cleanup did not revoke outer custody evidence")
    if observe.call_count != 1:
        raise AssertionError(f"expected one post-terminal Observe, got {observe.call_count}")
    return result, tuple(observations)


def _single_job_state(joined) -> str:
    with closing(
        connect_readonly_database(database_path(joined.fixture.memory.app_home))
    ) as connection:
        jobs = SQLiteRuntimeStore(connection).list_jobs()
    if len(jobs) != 1:
        raise AssertionError(f"expected one Job before Observe, got {len(jobs)}")
    return jobs[0].state.value


def _build_profile_fixture_with_model(
    root: Path,
    *,
    model_calls: Path,
    recall_count: int,
    observe_count: int,
    agent_runtime_source: str,
    report_native_statistics: bool = False,
):
    original_writer = fanout_fixtures._ORIGINAL_OUTER_PLUGIN_WRITER

    def write_outer_plugins(source_root: Path) -> None:
        original_writer(source_root)
        model_runtime = source_root / "memory_profile_model" / "runtime.py"
        source = model_runtime.read_text(encoding="utf-8")
        original_handler = """async def handle(request, context):
    raise AssertionError("model handler must not be called")"""
        replacement_handler = f"""def handle(request, context):
    if (
        set(request.payload) != {{"schema_version", "input", "generation", "metadata", "model"}}
        or request.payload["schema_version"] != 1
        or request.payload["generation"] != {{}}
        or request.payload["metadata"] != {{}}
        or set(request.payload["model"]) != {{"requested_model_id"}}
        or any(set(block) != {{"type", "text"}} or block["type"] != "text" for block in request.payload["input"])
    ):
        raise AssertionError("model provider received a non-ordinary or attributed payload")
    if {report_native_statistics!r}:
        context.record_native_stats({{"ai.tokens.input": 3, "ai.tokens.output": 2}})
    with open({str(model_calls)!r}, "a", encoding="utf-8") as stream:
        stream.write(repr(tuple(block["text"] for block in request.payload["input"])) + "\\n")
    return {{
        "schema_version": 1,
        "output": [{{"type": "text", "text": {_MODEL_OUTPUT_SENTINEL!r}}}],
    }}"""
        if source.count(original_handler) != 1:
            raise AssertionError("profile model handler fixture changed")
        model_runtime.write_text(
            source.replace(original_handler, replacement_handler, 1),
            encoding="utf-8",
        )

    with patch.object(
        fanout_fixtures,
        "_ORIGINAL_OUTER_PLUGIN_WRITER",
        new=write_outer_plugins,
    ):
        return _build_profile_fixture(
            root,
            recall_count=recall_count,
            observe_count=observe_count,
            agent_runtime_source=agent_runtime_source,
        )
