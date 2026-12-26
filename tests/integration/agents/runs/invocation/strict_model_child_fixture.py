"""Local provider setup and failure injection for strict model-child tests."""

from __future__ import annotations

import tempfile
from contextlib import closing, contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from unittest.mock import patch

import branespace.app.services.agents.runs.core.model_child as model_child
from branespace.app.services.agents.runs.core.model_child import execute_strict_model_child
from branespace.app.services.extensions.runtime.loading.lifetime import runtime_result_scope
from branespace.app.services.models.inference import (
    prepare_model_inference_provider_invocation,
)
from branespace.data_layer.sqlite.database.manager import (
    connect_database,
    database_path,
)
from branespace.data_layer.sqlite.governance.permissions.scoped_store import (
    SQLiteScopedPermissionGrantStore,
)
from branespace.data_layer.sqlite.substrate.events import store as event_store
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.kernel.domain.agents.runs.agent_run_facts import (
    agent_run_model_inference_intent_payload,
)
from branespace.kernel.domain.agents.runs.agent_run_primitives import (
    AGENT_RUN_MODEL_INFERENCE_INTENT_EVENT_TYPE,
)
from branespace.kernel.domain.agents.runs.capability_invocation_traces import (
    CAPABILITY_INVOCATION_TRACED_EVENT_TYPE,
)
from branespace.kernel.domain.governance.commands import LOCAL_CLI_COMMAND_ORIGIN
from branespace.kernel.domain.governance.permissions import RiskClass
from branespace.kernel.domain.models.model_inference import MODEL_INFER_CAPABILITY_NAME
from branespace.kernel.domain.models.model_invocations import (
    MODEL_INVOCATION_COMPLETED_EVENT_TYPE,
    MODEL_INVOCATION_FAILED_EVENT_TYPE,
    MODEL_INVOCATION_RESPONSE_INVALID_EVENT_TYPE,
    MODEL_INVOCATION_STARTED_EVENT_TYPE,
)
from branespace.kernel.domain.substrate.events import Event
from branespace.kernel.services.permissions.scoped_grants import (
    ScopedPermissionGrantService,
)
from tests.support.plugins.lifecycle import (
    STRICT_AGENT_PROVIDER_PLUGIN_ID as AGENT_PROVIDER_PLUGIN_ID,
)
from tests.support.plugins.lifecycle import (
    STRICT_MODEL_ID as MODEL_ID,
)
from tests.support.plugins.lifecycle import (
    STRICT_MODEL_PROVIDER_ID as MODEL_PROVIDER_ID,
)
from tests.support.plugins.lifecycle import (
    STRICT_MODEL_PROVIDER_PLUGIN_ID as MODEL_PROVIDER_PLUGIN_ID,
)
from tests.support.plugins.lifecycle import (
    install_enable_activate_plugin,
    model_authority_scope,
    model_request,
    write_agent_model_caller,
    write_leaf_model_provider,
)
from tests.support.substrate.home import initialized_home

AGENT_PROVIDER_ID = "ai.branespace.fixture.strict_agent_provider.default"


ORIGINAL_CALLER_PLUGIN_ID = "ai.branespace.fixture.strict_original_caller"


BINDING_DIGEST = "sha256:" + ("1" * 64)


AGENT_AUTHORITY_SCOPE_DIGEST = "sha256:" + ("2" * 64)


MODEL_INPUT_SENTINEL = "strict-child-private-input"


STRICT_CHILD_EVENT_TYPES = (
    AGENT_RUN_MODEL_INFERENCE_INTENT_EVENT_TYPE,
    MODEL_INVOCATION_STARTED_EVENT_TYPE,
    MODEL_INVOCATION_COMPLETED_EVENT_TYPE,
    MODEL_INVOCATION_FAILED_EVENT_TYPE,
    MODEL_INVOCATION_RESPONSE_INVALID_EVENT_TYPE,
    CAPABILITY_INVOCATION_TRACED_EVENT_TYPE,
)


@dataclass(frozen=True)
class StrictLeafFixture:
    app_home: Path
    plugin_source_root: Path
    call_log_path: Path


def strict_leaf_fixture(root: Path, *, mode: str = "success") -> StrictLeafFixture:
    app_home = initialized_home(root)
    plugin_source_root = root / "plugins"
    call_log_path = root / "strict-leaf-model-calls.log"
    write_leaf_model_provider(
        plugin_source_root,
        call_log_path=call_log_path,
        mode=mode,
    )
    write_agent_model_caller(plugin_source_root)
    install_enable_activate_plugin(
        app_home,
        MODEL_PROVIDER_PLUGIN_ID,
        plugin_source_root,
    )
    install_enable_activate_plugin(
        app_home,
        AGENT_PROVIDER_PLUGIN_ID,
        plugin_source_root,
    )
    grant_model_infer(app_home)
    return StrictLeafFixture(
        app_home=app_home,
        plugin_source_root=plugin_source_root,
        call_log_path=call_log_path,
    )


def grant_model_infer(app_home: Path) -> None:
    mutate_model_grant(app_home, operation="grant")


def revoke_model_grant(app_home: Path) -> None:
    mutate_model_grant(app_home, operation="revoke")


def mutate_model_grant(app_home: Path, *, operation: str) -> None:
    scope = model_authority_scope()
    with closing(connect_database(database_path(app_home))) as connection:
        service = ScopedPermissionGrantService(
            grants=SQLiteScopedPermissionGrantStore(connection),
            events=event_store.SQLiteEventStore(connection),
            transactions=SQLiteUnitOfWork(connection),
        )
        if operation == "grant":
            service.grant(
                caller_plugin_id=AGENT_PROVIDER_PLUGIN_ID,
                capability_name=MODEL_INFER_CAPABILITY_NAME,
                risk_class=RiskClass.HIGH,
                authority_scope_schema_id=scope.schema_id,
                authority_scope=scope.payload,
                authority_scope_digest=scope.digest,
                actor_id="test-user",
            )
            return
        if operation == "revoke":
            service.revoke(
                caller_plugin_id=AGENT_PROVIDER_PLUGIN_ID,
                capability_name=MODEL_INFER_CAPABILITY_NAME,
                risk_class=RiskClass.HIGH,
                authority_scope_schema_id=scope.schema_id,
                authority_scope_digest=scope.digest,
                actor_id="test-user",
            )
            return
    raise ValueError(f"unsupported grant mutation: {operation}")


@contextmanager
def prepared_leaf(*, mode: str = "success"):
    with tempfile.TemporaryDirectory() as tmpdir:
        fixture = strict_leaf_fixture(Path(tmpdir), mode=mode)
        with prepared_child(fixture) as prepared:
            yield fixture, prepared


@contextmanager
def prepared_child(fixture: StrictLeafFixture, *, input_text: str = MODEL_INPUT_SENTINEL):
    prepared = prepare_model_inference_provider_invocation(
        home=fixture.app_home,
        caller_plugin_id=AGENT_PROVIDER_PLUGIN_ID,
        command_origin=LOCAL_CLI_COMMAND_ORIGIN,
        payload=model_request(input_text),
        provider_id=MODEL_PROVIDER_ID,
        plugin_source_roots=(fixture.plugin_source_root,),
    )
    with runtime_result_scope(prepared.runtime_loading_result, owned=True):
        if prepared.preparation.preparation_state != "ready":
            raise AssertionError(prepared.preparation.preparation_reason)
        if prepared.request_envelope is None:
            raise AssertionError("strict child preparation did not allocate an invocation id")
        yield prepared


def execute_child(prepared: Any):
    return execute_strict_model_child(
        prepared=prepared,
        intent_actor_id=AGENT_PROVIDER_PLUGIN_ID,
        intent_payload_factory=intent_payload,
    )


def intent_payload(child_invocation_id: str):
    return agent_run_model_inference_intent_payload(
        agent_run_invocation_id=f"agent-{child_invocation_id}",
        child_model_invocation_id=child_invocation_id,
        job_id=f"job-{child_invocation_id}",
        run_id=f"run-{child_invocation_id}",
        move_id=f"move-{child_invocation_id}",
        caller_plugin_id=ORIGINAL_CALLER_PLUGIN_ID,
        agent_provider_id=AGENT_PROVIDER_ID,
        agent_provider_plugin_id=AGENT_PROVIDER_PLUGIN_ID,
        model_provider_id=MODEL_PROVIDER_ID,
        model_provider_plugin_id=MODEL_PROVIDER_PLUGIN_ID,
        selected_model_id=MODEL_ID,
        binding_digest=BINDING_DIGEST,
        agent_authority_scope_digest=AGENT_AUTHORITY_SCOPE_DIGEST,
        model_authority_scope_digest=model_authority_scope().digest,
    )


def child_events(
    fixture: StrictLeafFixture,
    child_invocation_id: str,
) -> tuple[Event, ...]:
    events = event_store.read_events_by_type(
        database_path(fixture.app_home),
        event_types=STRICT_CHILD_EVENT_TYPES,
    )
    return tuple(
        event
        for event in events
        if event.payload.get("child_model_invocation_id") == child_invocation_id
        or event.payload.get("invocation_id") == child_invocation_id
    )


def provider_call_count(fixture: StrictLeafFixture) -> int:
    if not fixture.call_log_path.exists():
        return 0
    return len(fixture.call_log_path.read_text(encoding="utf-8").splitlines())


def known_attempt_facts(attempt: Any) -> tuple[Event, ...]:
    return tuple(
        event
        for event in (
            attempt.intent_event,
            attempt.started_event,
            attempt.terminal_event,
            attempt.trace_event,
        )
        if event is not None
    )


@contextmanager
def strict_stage_failure(stage: str, error: BaseException, *, persist_target: bool = False):
    """Fail a real writer, or lose its acknowledgement after the complete commit."""
    if stage not in {"intent", "started", "terminal", "trace"}:
        raise ValueError(f"unsupported strict child stage: {stage}")
    if persist_target:
        target = "single_model.claim" if stage in {"intent", "started"} else "single_model.settle"
        original = model_child.RunStorage.write

        @contextmanager
        def lost_acknowledgement(owner, operation):
            with original(owner, operation) as phase:
                yield phase
            if operation == target:
                raise error

        with patch.object(model_child.RunStorage, "write", lost_acknowledgement):
            yield
        return
    if stage == "terminal":
        name = "_append_model_terminal_in_current_transaction"
        with patch.object(model_child, name, side_effect=error):
            yield
        return
    target = {
        "intent": AGENT_RUN_MODEL_INFERENCE_INTENT_EVENT_TYPE,
        "started": MODEL_INVOCATION_STARTED_EVENT_TYPE,
        "trace": CAPABILITY_INVOCATION_TRACED_EVENT_TYPE,
    }[stage]
    original = model_child._append_event_in_current_transaction

    def fail_selected(**kwargs):
        if kwargs["event_type"] == target:
            raise error
        return original(**kwargs)

    with patch.object(model_child, "_append_event_in_current_transaction", fail_selected):
        if stage not in {"intent", "started"}:
            yield
            return
        append_pair = model_child.append_model_start_in_current_transaction

        def fail_start(**kwargs):
            if stage == "started":
                # The individual-event writer hits fail_selected on its second append.
                # A native batch stages both events here before its transaction commits.
                append_pair(**kwargs)
            raise error

        with patch.object(model_child, "append_model_start_in_current_transaction", fail_start):
            yield
