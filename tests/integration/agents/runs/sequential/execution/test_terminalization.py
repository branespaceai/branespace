from __future__ import annotations

import tempfile
import unittest
from contextlib import ExitStack, closing
from dataclasses import dataclass
from pathlib import Path
from threading import RLock, get_ident
from typing import Any
from uuid import uuid4

from branespace.app.runtime.agent_worker.recipe import (
    AgentRunSequentialWorkerLaunchRecipe,
)
from branespace.app.runtime.agent_worker.semantic_protocol import (
    AgentRunSequentialWorkerSemanticInput,
)
from branespace.app.runtime.agent_worker.session import (
    launch_agent_run_sequential_worker,
)
from branespace.app.runtime.storage.selection import initialize_selected_core as initialize_database
from branespace.app.runtime.storage.selection import select_core_storage
from branespace.app.services.agents.runs.function_tools.execution.persistence import RunStorage
from branespace.app.services.agents.runs.sequential.execution.host.callback_protocol import (
    _SequentialHostCallbackProtocol,
)
from branespace.app.services.agents.runs.sequential.execution.host.session import (
    SequentialAgentWorkerHostSession,
)
from branespace.app.services.agents.runs.sequential.execution.host.session_contracts import (
    _create_host_callbacks_freeze_proof,
)
from branespace.app.services.agents.runs.sequential.execution.lifecycle.cancellation import (
    SequentialAgentRunCancellationCoordinator,
)
from branespace.app.services.agents.runs.sequential.execution.terminal.integrity import (
    _mint_clean_sequential_worker_termination_proof,
)
from branespace.app.services.agents.runs.sequential.execution.terminal.terminalization import (
    SEQUENTIAL_CANCELLATION_CLOSURE_EVENT_TYPE,
    SequentialAgentRunTerminalizer,
)
from branespace.bootstrap.home.paths import ensure_home
from branespace.data_layer.sqlite.database.manager import (
    connect_existing_database,
    database_path,
)
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from branespace.kernel.domain.agents.sequential.contracts.sequential_session_metadata import (
    SequentialAgentRunBinding,
)
from tests.integration.agents.runs.sequential.execution.test_session_initialization import (
    _binding,
    _initialize,
)
from tests.support.agents.sequential.terminalization import (
    _CancellationOwner,
    _NoopCancellationFence,
    _NoopTerminalFence,
)
from tests.support.agents.sequential.worker import stage_sequential_worker_recipe
from tests.support.computer.resources.descriptors import _descriptor


class SequentialAgentTerminalizationTests(unittest.TestCase):
    def test_cancellation_revocation_custody_waits_and_cas_loser_never_signals(self) -> None:
        with tempfile.TemporaryDirectory() as temporary, ExitStack() as resources:
            arranged = _arrange_clean_worker(Path(temporary), resources=resources)
            with closing(connect_existing_database(database_path(arranged.app_home))) as connection:
                fence = _NoopCancellationFence()
                owner = _CancellationOwner(
                    host_generation_id=arranged.claim.binding.payload["host_generation_id"],
                    worker_session=arranged.worker_session,
                    runtime_evidence=arranged.runtime_evidence,
                    callbacks=arranged.callbacks,
                    effects_known=False,
                )
                storage = _run_storage(resources, arranged.claim)
                coordinator = SequentialAgentRunCancellationCoordinator(
                    storage=storage,
                    fence_for_phase=lambda phase: fence,
                    terminalizer=_terminalizer(storage, _NoopTerminalFence()),
                )

                begun = coordinator.cancel(
                    job_id=arranged.claim.job.id,
                    run_id=arranged.claim.run.id,
                    delegation_id=arranged.claim.delegation.delegation_id,
                    expected_delegation_revision=1,
                    owner=owner,
                    reason_code="operator_cancelled",
                    revoked_at="2026-08-01T12:00:03Z",
                    closed_at="2026-08-01T12:00:04Z",
                )
                self.assertEqual(begun.state, "cancellation_in_progress")
                self.assertEqual(begun.reason_code, "owner_continuation_required")
                self.assertIsNotNone(begun.revocation_custody)
                self.assertEqual((owner.revoke_count, owner.terminate_count), (1, 1))
                owner.effects_known = True
                terminal = coordinator.finish_cancellation(begun.revocation_custody)
                self.assertEqual(terminal.state, "cancelled")
                self.assertEqual((owner.revoke_count, owner.terminate_count), (1, 1))
                self.assertEqual(fence.invalidate_count, 1)
                closure = SQLiteEventStore(connection).list_events_by_type(
                    event_types=(SEQUENTIAL_CANCELLATION_CLOSURE_EVENT_TYPE,)
                )
                self.assertEqual(len(closure), 1)

                repeated = coordinator.cancel(
                    job_id=arranged.claim.job.id,
                    run_id=arranged.claim.run.id,
                    delegation_id=arranged.claim.delegation.delegation_id,
                    expected_delegation_revision=1,
                    owner=owner,
                    reason_code="operator_cancelled",
                    revoked_at="2026-08-01T12:00:05Z",
                    closed_at="2026-08-01T12:00:06Z",
                )
                self.assertEqual(repeated.state, "already_terminal")
                self.assertEqual((owner.revoke_count, owner.terminate_count), (1, 1))


@dataclass(slots=True)
class _Arranged:
    app_home: Path
    claim: Any
    worker: Any
    worker_session: Any
    runtime_evidence: Any
    callbacks: Any
    provider_result: Any


def _run_storage(resources: ExitStack, claim) -> RunStorage:
    return resources.enter_context(closing(RunStorage(claim._storage_provider, claim._history)))


def _arrange_initialized(
    root: Path, *, resources: ExitStack
) -> tuple[Path, AgentRunSequentialWorkerLaunchRecipe, Any]:
    app_home, recipe = stage_sequential_worker_recipe(
        root,
        {
            "sequential.py": (
                "def handle(request, context):\n"
                "    return {'schema_version': 1, 'output': "
                "[{'type': 'text', 'text': request['goal'][0]['text']}]}\n"
            )
        },
    )
    ensure_home(app_home)
    initialize_database(app_home)
    payload = dict(_binding().payload)
    payload.update(
        {
            "agent_provider_id": recipe.provider_id,
            "agent_provider_plugin_id": recipe.provider_plugin_id,
            "agent_manifest_digest": recipe.activated_manifest_digest,
            "agent_runtime_artifact_revision": recipe.runtime_artifact_revision,
        }
    )
    provider = resources.enter_context(select_core_storage(app_home)).conversation_storage()
    initialized = _initialize(
        app_home, binding=SequentialAgentRunBinding(payload), storage_provider=provider
    )
    assert initialized.custody is not None
    return app_home, recipe, initialized.custody.claim_for_worker_launch()


def _arrange_clean_worker(root: Path, *, resources: ExitStack) -> _Arranged:
    app_home, recipe, claim = _arrange_initialized(root, resources=resources)
    session_id = str(uuid4())
    with closing(launch_agent_run_sequential_worker(app_home=app_home, recipe=recipe)) as session:
        semantic_input = AgentRunSequentialWorkerSemanticInput(
            request={"schema_version": 1, "goal": [{"type": "text", "text": "goal"}]},
            provider_context={
                "schema_id": "agent.run.sequential.provider_context.v1",
                "schema_version": 1,
                "execution_profile": "agent.run.sequential.trusted_host.v1",
                "binding_digest": claim.binding.digest,
                "memory_mode": "disabled",
                "plugin_settings": {
                    "schema_id": "agent.run.sequential.worker_settings.v1",
                    "schema_version": 1,
                    "plugin_id": recipe.provider_plugin_id,
                    "plugin_version": "1.0.0",
                    "manifest_digest": recipe.activated_manifest_digest,
                    "revision": None,
                    "settings": {},
                },
                "computer_plan": _computer_plan(),
            },
            run_id=claim.run.id,
            session_id=session_id,
        )
        provider_result = session.execute(semantic_input=semantic_input, host_callbacks=object())
    callback_proof = _fixture_host_freeze_proof(
        run=claim.run,
        session_id=session_id,
        worker_generation_id=session.worker_generation_id,
        binding_digest=claim.binding.digest,
        authority_scope_digest=claim.authority_scope.digest,
    )
    worker = _mint_clean_sequential_worker_termination_proof(
        session=session,
        runtime_evidence=session.clean_termination_evidence,
        callbacks=callback_proof,
    )
    return _Arranged(
        app_home=app_home,
        claim=claim,
        worker=worker,
        worker_session=session,
        runtime_evidence=session.termination_evidence,
        callbacks=callback_proof,
        provider_result=provider_result,
    )


def _fixture_host_freeze_proof(
    *,
    run: Any,
    session_id: str,
    worker_generation_id: str,
    binding_digest: str,
    authority_scope_digest: str,
):
    host = object.__new__(SequentialAgentWorkerHostSession)
    lock = RLock()
    predicate = object()
    protocol = _SequentialHostCallbackProtocol(
        run_id=run.id, lock=lock, owner_thread_id=get_ident(), predicate=predicate
    )
    with lock:
        protocol.begin_freeze_locked()
    for field_name, value in (
        ("_lock", lock),
        ("_owner_thread_id", get_ident()),
        ("_predicate", predicate),
        ("_callback_protocol", protocol),
        ("_run", run),
        ("_session_id", session_id),
        ("_worker_generation_id", worker_generation_id),
        ("_binding_digest", binding_digest),
        ("_authority_scope_digest", authority_scope_digest),
    ):
        object.__setattr__(host, field_name, value)
    return _create_host_callbacks_freeze_proof(host_session=host)


def _computer_plan() -> dict[str, Any]:
    return {
        "schema_id": "agent.run.sequential.computer_plan.v1",
        "schema_version": 1,
        "role_alias": "computer",
        "safe_resource_descriptor": _descriptor().payload,
        "approved_cwd": "/tmp",
        "approved_predicates": [
            {
                "schema_id": "computer.execute.predicate.run_delegated.v1",
                "schema_version": 1,
                "predicate_ordinal": 1,
                "approval_requirement": "run_delegated",
                "predicate_kind": "exact_executable",
                "executable": "/bin/printf",
            }
        ],
        "allowance_total": 1,
        "delegation_expires_at": "2026-08-01T12:10:00Z",
        "principal_class": "current_user",
        "computer_output_flow_id": ("computer.output_to_agent_bound_model_and_local_operator.v1"),
        "mediated_callbacks_only": True,
        "agent_worker_containment": "none",
    }


def _terminalizer(storage: RunStorage, fence: Any) -> SequentialAgentRunTerminalizer:
    return SequentialAgentRunTerminalizer(
        storage=storage,
        fence_for_phase=lambda phase: fence,
    )
