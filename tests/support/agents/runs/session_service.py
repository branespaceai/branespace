from __future__ import annotations

import tempfile
import threading
import uuid
from contextlib import ExitStack, closing, contextmanager
from dataclasses import replace
from pathlib import Path

from branespace.app.runtime.storage.selection import initialize_selected_core
from branespace.app.services.agents.composition_presets import (
    create_agent_run_composition_preset,
)
from branespace.app.services.agents.conversations.contracts.identities import (
    CORE_MESSAGE_HAS_CONTENT_OBJECT_RELATION_TYPE,
)
from branespace.app.services.agents.sequential_presets import (
    create_sequential_agent_run_composition_preset_v5,
)
from branespace.app.services.agents.sessions import (
    AgentSessionService,
)
from branespace.app.services.agents.sessions.context.operation_workspace import (
    AgentSessionOperationWorkspace,
)
from branespace.app.services.agents.sessions.runtime.sequential_runtime import (
    AgentSessionSequentialRunResult,
)
from branespace.bootstrap.home.paths import ensure_home
from branespace.data_layer.sqlite.database.manager import (
    connect_database,
    database_path,
)
from branespace.data_layer.sqlite.substrate.relations.store import SQLiteRelationStore
from branespace.kernel.domain.agents.runs.agent_run_artifacts import (
    AgentRunArtifactDraft,
    AgentRunNativeImageArtifactDrafts,
)
from branespace.kernel.domain.agents.runs.agent_run_contracts import (
    AgentRunContextualRequest,
    AgentRunRequest,
)
from branespace.kernel.domain.agents.runs.agent_run_primitives import (
    agent_run_execution_profile_is_contextual,
)
from branespace.kernel.domain.agents.sessions.session_turns import (
    CORE_CONVERSATION_TURN_GENERATED_MESSAGE_RELATION_TYPE,
    CORE_CONVERSATION_TURN_SUBMITTED_MESSAGE_RELATION_TYPE,
    AgentSessionTurnRecord,
    new_worker_generation_id,
)
from branespace.kernel.domain.computer.resources.resource_selections import (
    ComputerSelectionId,
)
from branespace.kernel.domain.governance.commands import LOCAL_HTTP_COMMAND_ORIGIN
from branespace.surfaces.http.features.agents.agent_runs.model_profiles import contracts
from tests.support.agents.runs.session_facts import (
    CanonicalAgentRunResult,
    begin_canonical_agent_run,
    finish_canonical_agent_run,
)

REPOSITORY_ROOT = Path(__file__).resolve().parents[4]


CORE_PLUGIN_SOURCE_ROOT = REPOSITORY_ROOT / "plugins"


AUTHORITY_SCOPE = "test:agent-sessions"


PRESET_ID = "preset_11111111111111111111111111111111"


WEB_PRESENTER_SESSION_ID = "00000000-0000-4000-8000-000000000148"


TEST_COMPUTER_SELECTION_ID = ComputerSelectionId("sha256:" + ("c" * 64))


def configured_service(root: Path) -> tuple[AgentSessionService, str, str]:
    app_home = ensure_home(root / ".branespace")
    initialize_selected_core(app_home)
    created = create_agent_run_composition_preset(
        home=app_home,
        display_name="Durable test profile",
        agent_provider_id="ai.example.agent.default",
        agent_provider_plugin_id="ai.example.agent",
        model_provider_id="ai.example.model.default",
        model_provider_plugin_id="ai.example.model",
        model_id="example-model",
        command_origin="local.cli",
        actor_id="local.node.operator",
        preset_id_factory=lambda: PRESET_ID,
    )
    return (
        AgentSessionService(
            app_home=app_home,
            plugin_source_roots=(CORE_PLUGIN_SOURCE_ROOT,),
        ),
        created.preset.preset_id,
        created.preset.revision,
    )


@contextmanager
def managed_session_service():
    with tempfile.TemporaryDirectory() as directory:
        service, preset_id, revision = configured_service(Path(directory))
        with closing(service):
            yield service, preset_id, revision


@contextmanager
def restartable_session_service():
    """Keep the original service live and close each reopened one before it."""
    with managed_session_service() as (service, preset_id, revision), ExitStack() as owners:

        def reopen():
            restarted = AgentSessionService(
                app_home=service.app_home, plugin_source_roots=(CORE_PLUGIN_SOURCE_ROOT,)
            )
            owners.callback(restarted.close)
            return restarted

        yield service, preset_id, revision, reopen


def _create_qwen_sequential_preset(
    service: AgentSessionService,
    *,
    agent_provider_plugin_id: str = "ai.example.agent",
):
    return create_sequential_agent_run_composition_preset_v5(
        home=service.app_home,
        display_name="Local Qwen",
        agent_provider_id="ai.example.agent.sequential_trusted_host",
        agent_provider_plugin_id=agent_provider_plugin_id,
        model_provider_id="ai.example.ollama.local",
        model_provider_plugin_id="ai.example.ollama",
        model_id="qwen3.8:27b-mxfp8",
        memory_mode="disabled",
        memory_plugin_id=None,
        memory_recall_provider_id=None,
        memory_observe_provider_id=None,
        memory_scope_id=None,
        computer_selection_id=TEST_COMPUTER_SELECTION_ID,
        image_generation_provider_id=None,
        image_generation_provider_plugin_id=None,
        image_generation_model_id=None,
        web_search_provider_id=None,
        web_search_provider_plugin_id=None,
        web_search_model_id=None,
        command_origin="local.cli",
    ).preset


def _completed_turn_and_claimed_successor(
    service: AgentSessionService,
    *,
    preset_id: str,
    preset_revision: str,
    suffix: str,
) -> tuple[AgentSessionTurnRecord, AgentSessionTurnRecord, str]:
    created = service.create_session(
        command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
        authority_scope=AUTHORITY_SCOPE,
        idempotency_key=f"history-cardinality-create-{suffix}",
    )
    first = service.submit_turn(
        session_id=created.session.session_id,
        preset_id=preset_id,
        preset_revision=preset_revision,
        model_id=None,
        text_blocks=("Completed question",),
        command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
        authority_scope=AUTHORITY_SCOPE,
        idempotency_key=f"history-cardinality-first-{suffix}",
    )
    first_generation_id = new_worker_generation_id()
    first_claimed = service.claim_next_turn(generation_id=first_generation_id)
    if first_claimed is None:
        raise AssertionError("first history-cardinality turn was not claimed")
    fixture = begin_canonical_agent_run(
        app_home=service.app_home,
        authority_scope=AUTHORITY_SCOPE,
        idempotency_key=f"agent-session-turn-{first_claimed.turn_id}",
        agent_provider_id=first_claimed.selection.agent_provider_id,
        model_provider_id=first_claimed.selection.model_provider_id,
        model_id=first_claimed.selection.model_id,
        execution_profile=first_claimed.execution_profile,
        request_payload={
            "schema_version": 1,
            "goal": [{"type": "text", "text": "Completed question"}],
        },
    )
    history = service.read_bounded_conversation_history(
        claimed=first_claimed,
        generation_id=first_generation_id,
        authority_revalidator=lambda _connection, _scope: None,
    )
    result = finish_canonical_agent_run(fixture, outcome="completed")
    lifecycle = result.lifecycle
    completed = service.complete_turn(
        claimed=first_claimed,
        generation_id=first_generation_id,
        response_payload={
            "schema_version": 1,
            "job_id": lifecycle.job_id,
            "run_id": lifecycle.run_id,
            "move_id": lifecycle.move_id,
            "output": [{"type": "text", "text": "Completed answer"}],
        },
        agent_run_invocation_id=result.invocation_id,
        model_invocation_terminal_event_id=result.model_terminal_event_id,
        model_input_message_ids=tuple(message.message_id for message in history.messages),
        agent_run_authority_scope=AUTHORITY_SCOPE,
    )
    service.submit_turn(
        session_id=first.turn.session_id,
        preset_id=preset_id,
        preset_revision=preset_revision,
        model_id=None,
        text_blocks=("Current question",),
        command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
        authority_scope=AUTHORITY_SCOPE,
        idempotency_key=f"history-cardinality-current-{suffix}",
    )
    current_generation_id = new_worker_generation_id()
    current_claimed = service.claim_next_turn(generation_id=current_generation_id)
    if current_claimed is None:
        raise AssertionError("current history-cardinality turn was not claimed")
    return completed, current_claimed, current_generation_id


def _append_competing_history_relation(
    app_home: Path,
    *,
    completed: AgentSessionTurnRecord,
    corruption: str,
) -> None:
    duplicate = corruption.startswith("duplicate_")
    if duplicate:
        corruption = corruption.removeprefix("duplicate_")
    if completed.output_message_id is None or completed.output_content_object_id is None:
        raise AssertionError("completed history turn has no output graph")
    if corruption == "submitted_message":
        relation_type = CORE_CONVERSATION_TURN_SUBMITTED_MESSAGE_RELATION_TYPE
        anchor_id = completed.turn_id
        replacement_role = "message"
        replacement_target_id = completed.output_message_id
    elif corruption == "generated_message":
        relation_type = CORE_CONVERSATION_TURN_GENERATED_MESSAGE_RELATION_TYPE
        anchor_id = completed.turn_id
        replacement_role = "message"
        replacement_target_id = completed.submitted_message_id
    elif corruption == "submitted_content":
        relation_type = CORE_MESSAGE_HAS_CONTENT_OBJECT_RELATION_TYPE
        anchor_id = completed.submitted_message_id
        replacement_role = "content"
        replacement_target_id = completed.output_content_object_id
    elif corruption == "generated_content":
        relation_type = CORE_MESSAGE_HAS_CONTENT_OBJECT_RELATION_TYPE
        anchor_id = completed.output_message_id
        replacement_role = "content"
        replacement_target_id = completed.submitted_content_object_id
    else:
        raise AssertionError(f"unknown history corruption: {corruption}")

    with closing(connect_database(database_path(app_home))) as connection:
        relations = SQLiteRelationStore(connection)
        canonical = relations.list_relations_for_target_by_types(
            target_type="brane",
            target_id=anchor_id,
            relation_types=(relation_type,),
            limit=2,
        )
        if len(canonical) != 1:
            raise AssertionError("canonical history relation is not unique")
        relation = canonical[0]
        participants = (
            relation.participants
            if duplicate
            else tuple(
                replace(participant, target_id=replacement_target_id)
                if participant.role == replacement_role
                else participant
                for participant in relation.participants
            )
        )
        if not duplicate and participants == relation.participants:
            raise AssertionError("history corruption did not change the relation")
        relations.create_relation(
            relation_id=str(uuid.uuid4()),
            relation_type=relation.relation_type,
            participants=participants,
            source_event_id=relation.source_event_id,
            weight=relation.weight,
            schema_version=relation.schema_version,
        )


def create_and_submit(
    service: AgentSessionService,
    *,
    preset_id: str,
    preset_revision: str,
    suffix: str,
):
    created = service.create_session(
        command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
        authority_scope=AUTHORITY_SCOPE,
        idempotency_key=f"create-{suffix}",
    )
    submitted = service.submit_turn(
        session_id=created.session.session_id,
        preset_id=preset_id,
        preset_revision=preset_revision,
        model_id=None,
        text_blocks=(f"goal-{suffix}",),
        command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
        authority_scope=AUTHORITY_SCOPE,
        idempotency_key=f"submit-{suffix}",
    )
    return submitted.turn


class _SuccessfulAgentRunCommand:
    outcome = "completed"
    result_state = "completed"
    result_reason = "completed"
    invocation_state = "succeeded"
    invocation_reason = "completed"
    finalize_idempotency = True

    def __init__(self, *, app_home: Path, storage_provider=None) -> None:
        self._app_home = app_home
        self._storage_provider = storage_provider
        self.invocation_count = 0
        self.calls: list[dict[str, object]] = []
        self.history_sources: list[object] = []
        self.run_results: list[CanonicalAgentRunResult] = []

    def contextual_materialization_authority(self, *, claimed):
        # This deterministic command double models admitted authority. Real
        # grant and runtime checks are exercised by the selected worker tests.
        return lambda session, scope: session.require_participants(scope)

    @property
    def latest_result(self) -> CanonicalAgentRunResult:
        if not self.run_results:
            raise AssertionError("canonical Agent Run has not completed")
        return self.run_results[-1]

    @property
    def invocation_id(self) -> str:
        return self.latest_result.invocation_id

    @property
    def job_id(self) -> str:
        return self.latest_result.lifecycle.job_id

    @property
    def run_id(self) -> str:
        return self.latest_result.lifecycle.run_id

    @property
    def move_id(self) -> str:
        return self.latest_result.lifecycle.move_id

    def invoke(self, **kwargs) -> contracts.AgentRunCommandProjection:
        request_type = (
            AgentRunContextualRequest
            if agent_run_execution_profile_is_contextual(kwargs["execution_profile"])
            else AgentRunRequest
        )
        request_type.from_payload(kwargs["request_payload"])
        self.invocation_count += 1
        self.calls.append(dict(kwargs))
        fixture = begin_canonical_agent_run(
            app_home=self._app_home,
            storage_provider=self._storage_provider,
            authority_scope=kwargs["authority_scope"],
            idempotency_key=kwargs["idempotency_key"],
            agent_provider_id=kwargs["agent_provider_id"],
            model_provider_id=kwargs["model_provider_id"],
            model_id=kwargs["model_id"],
            execution_profile=kwargs["execution_profile"],
            request_payload=kwargs["request_payload"],
        )
        history = kwargs["conversation_history_source"](lambda _connection, _scope: None)
        self.history_sources.append(history)
        self._after_history_selected()
        result = finish_canonical_agent_run(
            fixture,
            outcome=self.outcome,
            finalize_idempotency=self.finalize_idempotency,
        )
        self.run_results.append(result)
        return self._projection(kwargs, history=history, result=result)

    def _after_history_selected(self) -> None:
        return None

    def _projection(
        self,
        kwargs,
        *,
        history,
        result: CanonicalAgentRunResult,
    ) -> contracts.AgentRunCommandProjection:
        lifecycle = result.lifecycle
        response_payload = (
            {
                "schema_version": 1,
                "job_id": lifecycle.job_id,
                "run_id": lifecycle.run_id,
                "move_id": lifecycle.move_id,
                "output": [{"type": "text", "text": "durable model output"}],
            }
            if self.result_state == "completed"
            else None
        )
        return contracts.AgentRunCommandProjection(
            command_name="kernel.agent_runs.invoke",
            command_origin="local.http",
            initiator_kind="local_operator",
            initiator_id="local.node.operator",
            capability_name="agent.run",
            requested_agent_provider_id=kwargs["agent_provider_id"],
            requested_model_provider_id=kwargs["model_provider_id"],
            selected_model_id=kwargs["model_id"],
            result_state=self.result_state,
            result_reason=self.result_reason,
            idempotency_state="reserved",
            idempotency_reason="reserved",
            idempotency_record_state=result.idempotency_record.state.value,
            idempotency_failure_category=None,
            idempotency_failure_reason=None,
            invocation_state=self.invocation_state,
            invocation_reason=self.invocation_reason,
            agent_run_invocation_id=result.invocation_id,
            job_id=lifecycle.job_id,
            run_id=lifecycle.run_id,
            move_id=lifecycle.move_id,
            child_model_invocation_id=result.child_model_invocation_id,
            response_payload=response_payload,
            trace_event_id=result.outer_trace_event_id,
            trace_event_sequence=result.outer_trace_event_sequence,
            model_invocation_terminal_event_id=result.model_terminal_event_id,
            model_input_message_ids=tuple(message.message_id for message in history.messages),
        )


class _ThrowingActivityHub:
    def __init__(self) -> None:
        self.sink_calls = 0
        self.delivery_attempts = 0

    def sink_for(self, **_kwargs):
        self.sink_calls += 1

        def fail(_kind, _payload) -> None:
            self.delivery_attempts += 1
            raise MemoryError("transient activity sink unavailable")

        return fail


class _RecordingSequentialRunner:
    def __init__(self) -> None:
        self.calls: list[dict[str, object]] = []

    def revalidate_conversation_history_authority(self, **_kwargs) -> None:
        return None

    def invoke(self, **kwargs) -> AgentSessionSequentialRunResult:
        self.calls.append(dict(kwargs))
        return AgentSessionSequentialRunResult(
            state="failed",
            reason_code="test_sequential_stop",
        )


class _ExpiredComputerApprovalSequentialRunner:
    def __init__(self) -> None:
        self.invocation_count = 0

    def revalidate_conversation_history_authority(self, **_kwargs) -> None:
        return None

    def invoke(self, **_kwargs) -> AgentSessionSequentialRunResult:
        self.invocation_count += 1
        return AgentSessionSequentialRunResult(
            state="failed",
            reason_code="computer_operation_approval_expired",
        )


class _PreparationUnavailableSequentialRunner:
    def __init__(self, *, reason_code: str = "sequential_run_preparation_unavailable") -> None:
        self.invocation_count = 0
        self.reason_code = reason_code

    def revalidate_conversation_history_authority(self, **_kwargs) -> None:
        return None

    def invoke(self, **_kwargs) -> AgentSessionSequentialRunResult:
        self.invocation_count += 1
        return AgentSessionSequentialRunResult(
            state="unavailable",
            reason_code=self.reason_code,
        )


class _UnpublishableSuccessfulSequentialRunner:
    def __init__(self) -> None:
        self.invocation_count = 0
        self.invocation_id = str(uuid.uuid4())
        self.job_id = str(uuid.uuid4())
        self.run_id = str(uuid.uuid4())

    def revalidate_conversation_history_authority(self, **_kwargs) -> None:
        return None

    def invoke(self, **_kwargs) -> AgentSessionSequentialRunResult:
        self.invocation_count += 1
        return AgentSessionSequentialRunResult(
            state="succeeded",
            reason_code="succeeded",
            agent_run_invocation_id=self.invocation_id,
            response_payload={
                "schema_id": "agent.run.sequential.response.v1",
                "schema_version": 1,
                "job_id": self.job_id,
                "run_id": self.run_id,
                "move_count": 0,
                "final_move_id": None,
                "output": [{"type": "text", "text": "Hello."}],
            },
        )


class _PublishableSuccessfulSequentialRunner:
    def __init__(self, *, job_id: str, run_id: str, move_id: str) -> None:
        self.invocation_count = 0
        self.invocation_id = str(uuid.uuid4())
        self.job_id = job_id
        self.run_id = run_id
        self.move_id = move_id

    def revalidate_conversation_history_authority(self, **_kwargs) -> None:
        return None

    def invoke(self, **_kwargs) -> AgentSessionSequentialRunResult:
        self.invocation_count += 1
        return AgentSessionSequentialRunResult(
            state="succeeded",
            reason_code="succeeded",
            agent_run_invocation_id=self.invocation_id,
            job_id=self.job_id,
            run_id=self.run_id,
            response_payload={
                "schema_id": "agent.run.sequential.response.v1",
                "schema_version": 1,
                "job_id": self.job_id,
                "run_id": self.run_id,
                "move_count": 1,
                "final_move_id": self.move_id,
                "output": [{"type": "text", "text": "Hello."}],
            },
        )


class _ConflictingArtifactSuccessfulSequentialRunner:
    def __init__(
        self,
        *,
        conflict_kind: str,
        job_id: str,
        run_id: str,
        move_id: str,
    ) -> None:
        if conflict_kind not in {"duplicate_name", "combined_count"}:
            raise ValueError("invalid artifact conflict fixture")
        self.conflict_kind = conflict_kind
        self.invocation_count = 0
        self.invocation_id = str(uuid.uuid4())
        self.job_id = job_id
        self.run_id = run_id
        self.move_id = move_id

    def revalidate_conversation_history_authority(self, **_kwargs) -> None:
        return None

    def invoke(self, **kwargs) -> AgentSessionSequentialRunResult:
        self.invocation_count += 1
        workspace = kwargs["workspace"]
        if type(workspace) is not AgentSessionOperationWorkspace:
            raise AssertionError("exact operation workspace was not provided")
        if self.conflict_kind == "duplicate_name":
            (workspace.outputs / "generated.png").write_bytes(b"workspace")
            generated = AgentRunNativeImageArtifactDrafts(
                (
                    AgentRunArtifactDraft(
                        1,
                        "generated.png",
                        "image/png",
                        b"\x89PNG\r\n\x1a\nnative",
                    ),
                )
            )
        else:
            for ordinal in range(1, 4):
                (workspace.outputs / f"workspace-{ordinal}.txt").write_bytes(b"workspace")
            generated = AgentRunNativeImageArtifactDrafts(
                tuple(
                    AgentRunArtifactDraft(
                        ordinal,
                        f"generated-{ordinal}.png",
                        "image/png",
                        b"\x89PNG\r\n\x1a\nnative",
                    )
                    for ordinal in range(1, 3)
                )
            )
        return AgentSessionSequentialRunResult(
            state="succeeded",
            reason_code="succeeded",
            agent_run_invocation_id=self.invocation_id,
            job_id=self.job_id,
            run_id=self.run_id,
            response_payload={
                "schema_id": "agent.run.sequential.response.v1",
                "schema_version": 1,
                "job_id": self.job_id,
                "run_id": self.run_id,
                "move_count": 1,
                "final_move_id": self.move_id,
                "output": [{"type": "text", "text": "Done."}],
            },
            generated_artifacts=generated,
        )


class _BlockingSuccessfulAgentRunCommand(_SuccessfulAgentRunCommand):
    def __init__(self, *, app_home: Path) -> None:
        super().__init__(app_home=app_home)
        self.started = threading.Event()
        self.release = threading.Event()

    def _after_history_selected(self) -> None:
        self.started.set()
        if not self.release.wait(timeout=1.0):
            raise TimeoutError("test provider release was not signalled")


class _FailedAgentRunCommand(_SuccessfulAgentRunCommand):
    outcome = "failed"
    result_state = "failed"
    invocation_state = "provider_failed"

    def __init__(self, *, app_home: Path, reason: str) -> None:
        super().__init__(app_home=app_home)
        self.result_reason = reason
        self.invocation_reason = reason


class _OutcomeUnknownAgentRunCommand(_SuccessfulAgentRunCommand):
    result_state = "outcome_unknown"
    result_reason = "agent run idempotency outcome is unknown."
    finalize_idempotency = False


def verify_native_session_title_page(test, provider, home):
    """One real list/source path shared by selected adapter fixtures; no effects."""
    from unittest.mock import Mock, patch

    from branespace.app.services.agents.sessions.lifecycle.personal_storage import (
        require_personal_scope,
    )
    from branespace.app.services.governance.identity.local import (
        initialize_local_identity_in_session,
    )

    ensure_home(home)
    with provider.session() as session, session.transaction() as scope:
        initialize_local_identity_in_session(session, scope=scope)
    preset = create_agent_run_composition_preset(
        home=home,
        storage_provider=provider,
        display_name="Native title source",
        agent_provider_id="ai.example.agent.default",
        agent_provider_plugin_id="ai.example.agent",
        model_provider_id="ai.example.model.default",
        model_provider_plugin_id="ai.example.model",
        model_id="example-model",
        command_origin="local.cli",
        actor_id="local.node.operator",
    ).preset
    service = AgentSessionService(
        app_home=home,
        storage_provider=provider,
        plugin_source_roots=(CORE_PLUGIN_SOURCE_ROOT,),
    )
    test.addCleanup(service.close)
    expected, submissions = {}, []
    for index in range(4):
        text = f"  Unicode  Łódź 東京 {index}  "
        created = service.create_session(
            command_origin="local.http",
            authority_scope=AUTHORITY_SCOPE,
            idempotency_key=f"source-{index}",
        )
        submitted = service.submit_turn(
            session_id=created.session.session_id,
            preset_id=preset.preset_id,
            preset_revision=preset.revision,
            model_id=None,
            text_blocks=(text,),
            command_origin="local.http",
            authority_scope=AUTHORITY_SCOPE,
            idempotency_key=f"submit-source-{index}",
        )
        submissions.append(submitted.turn)
        expected[created.session.session_id] = " ".join(text.split())
    with provider.session(readonly=True) as session:
        ownership_type = type(session.ownership)
        source_reader = type(session.conversations).read_first_submission_content.__globals__[
            "read_first_submission_content"
        ]
    source_globals = source_reader.__globals__
    ownership_globals = ownership_type._require_ownership_facts.__globals__
    original_observe = ownership_globals["read_observed_record"]
    ownership_batches = []

    def observe(reader, *, read, **values):
        def acquire():
            key = values["key"]
            if key[0] == "ownership_graph":
                ownership_batches.append(tuple(fact.resource_id for fact in key[1]))
            return read()

        return original_observe(reader, read=acquire, **values)

    acquired = Mock(wraps=source_globals["_sources"])
    with (
        patch.dict(source_globals, {"_sources": acquired}),
        patch.dict(ownership_globals, {"read_observed_record": observe}),
        patch.object(
            ownership_type,
            "_require_ownership_records",
            wraps=ownership_type._require_ownership_records,
        ) as validate,
    ):
        page = service.list_sessions(limit=100)
    test.assertEqual(acquired.call_count, 1)
    # The unpinned catalog's ordinary snapshot checks each complete page once for
    # metadata and once for title content. Neither path should read per record.
    test.assertEqual(len(ownership_batches), 2)
    for batch in ownership_batches:
        test.assertCountEqual(batch, expected)
    test.assertEqual(validate.call_count, 2 * len(expected))
    test.assertEqual({item.session_id: item.title for item in page}, expected)
    test.assertEqual(
        page, tuple(sorted(page, key=lambda item: (item.updated_at, item.session_id), reverse=True))
    )
    # In a pinned phase both consumers share the same ownership graph acquisition.
    ownership_batches.clear()
    with (
        patch.dict(ownership_globals, {"read_observed_record": observe}),
        provider.phase_session(readonly=True) as owner,
        owner.admitted_read() as (session, _),
    ):
        principal = require_personal_scope(session)
        records = session.conversations.list_private_sessions(
            principal, limit=100, include_archived=False
        )
        test.assertEqual(
            session.conversations.read_first_submission_content(
                principal,
                conversation_ids=tuple(record.conversation_id for record in records),
                max_bytes=1,
            ),
            (None,) * len(expected),
        )
    test.assertEqual(len(ownership_batches), 1)
    test.assertCountEqual(ownership_batches[0], expected)
    # Index candidates must not make a longer or non-string selector equal to
    # the requested UUID. A second exact acceptance must still invalidate it.
    first = submissions[0]
    with provider.session() as session, session.transaction():
        for suffix in (" 東京" * 2000, None):
            session.events.append(
                event_type="kernel.conversation.turn.accepted",
                actor_id="local.node.operator",
                source="test.title.selector",
                payload={
                    "conversation_id": first.session_id + suffix if suffix else 7,
                    "turn_id": first.turn_id + suffix if suffix else 7,
                },
            )
    test.assertEqual({item.session_id: item.title for item in service.list_sessions()}, expected)
    with provider.session() as session, session.transaction():
        session.events.append(
            event_type="kernel.conversation.turn.accepted",
            actor_id="local.node.operator",
            source="test.title.selector",
            payload={"conversation_id": first.session_id, "turn_id": first.turn_id},
        )
    expected[first.session_id] = "Agent session"
    test.assertEqual({item.session_id: item.title for item in service.list_sessions()}, expected)
    service.close()
