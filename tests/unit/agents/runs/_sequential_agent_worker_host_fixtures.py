from __future__ import annotations

import threading
import unittest
from collections.abc import Callable, Mapping
from typing import Any
from unittest import mock

from branespace.app.runtime.agent_worker.evidence import (
    _EVIDENCE_CREATION_GUARD,
    _AgentRunSequentialWorkerTerminationEvidence,
)
from branespace.app.runtime.agent_worker.protocol import (
    _AgentRunSequentialWorkerIdentity,
)
from branespace.app.runtime.agent_worker.session import (
    AgentRunSequentialWorkerBootstrapSession,
)
from branespace.app.services.agents.runs.sequential.callbacks.computer.execution.callback import (
    SequentialAgentComputerCallback,
)
from branespace.app.services.agents.runs.sequential.callbacks.computer.execution.contracts import (
    SequentialComputerCallbackIdentity,
)
from branespace.app.services.agents.runs.sequential.callbacks.model.callback import (
    SequentialAgentModelCallback,
)
from branespace.app.services.agents.runs.sequential.callbacks.model.contracts import (
    SequentialAgentModelCallbackIdentity,
    SequentialAgentModelCallbackUnavailable,
    SequentialAgentResolvedModelLayout,
)
from branespace.app.services.agents.runs.sequential.callbacks.native.callback import (
    SequentialImageGenerationCallback,
    SequentialNativeToolCallbackIdentity,
    SequentialNativeToolCallbackUnavailable,
    SequentialWebSearchCallback,
)
from branespace.app.services.agents.runs.sequential.callbacks.native.custody import (
    SequentialNativeToolEffectCustody,
)
from branespace.app.services.agents.runs.sequential.callbacks.native.preparation import (
    PreparedSequentialNativeTool,
)
from branespace.app.services.agents.runs.sequential.execution.currentness.currentness import (
    SequentialAgentExecutionCurrentnessCustody,
)
from branespace.app.services.agents.runs.sequential.execution.foreground.activity import (
    _bind_sequential_agent_activity_sink,
)
from branespace.app.services.agents.runs.sequential.execution.host.session import (
    SequentialAgentWorkerHostSession,
)
from branespace.app.services.agents.runs.sequential.execution.lifecycle.cancellation import (
    _REVOCATION_CUSTODY_SEAL,
    SequentialCancellationResult,
    SequentialCancellationRevocationCustody,
)
from branespace.app.services.agents.runs.sequential.execution.lifecycle.lifecycle import (
    SequentialAgentMoveLifecycleOwner,
)
from branespace.app.services.agents.runs.sequential.execution.lifecycle.lifecycle_types import (
    SequentialMoveLifecycleSnapshot,
    SequentialMoveOutcomeUnknown,
    SequentialMoveRole,
)
from branespace.app.services.agents.runs.sequential.memory.execution.callback import (
    SequentialMemoryRecallCallback,
    SequentialMemoryRecallFacts,
)
from branespace.app.services.agents.runs.sequential.memory.execution.callback_contracts import (
    SequentialMemoryRecallIdentity,
    SequentialMemoryRecallItem,
    SequentialMemoryRecallResult,
)
from branespace.app.services.agents.runs.sequential.preparation.session.initialization import (
    InitializedSequentialAgentSessionPredicate,
)
from branespace.kernel.domain.agents.sequential.admission.sequential_run_delegations import (
    SequentialRunDelegation,
    SequentialRunDelegationScope,
)
from branespace.kernel.domain.agents.sequential.contracts.sequential_native_tool_bindings import (
    SequentialNativeToolBinding,
)
from branespace.kernel.domain.agents.sequential.contracts.sequential_session_metadata import (
    SequentialAgentRunAuthorityScope,
    SequentialAgentRunBinding,
)
from branespace.kernel.domain.extensions.runtime import (
    Job,
    JobState,
    Move,
    MoveState,
    Run,
    RunState,
)

_RUN_ID = "11111111-1111-4111-8111-111111111111"
_JOB_ID = "22222222-2222-4222-8222-222222222222"
_SESSION_ID = "33333333-3333-4333-8333-333333333333"
_WORKER_GENERATION_ID = "44444444-4444-4444-8444-444444444444"
_HOST_GENERATION_ID = "55555555-5555-4555-8555-555555555555"
_INVOCATION_ID = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"
_DELEGATION_ID = "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb"
_LAUNCH_NONCE = "cccccccc-cccc-4ccc-8ccc-cccccccccccc"
_BINDING_DIGEST = "sha256:" + ("1" * 64)
_AUTHORITY_DIGEST = "sha256:" + ("2" * 64)
_DELEGATION_DIGEST = "sha256:" + ("3" * 64)
_OTHER_DIGEST = "sha256:" + ("9" * 64)
_OTHER_RUN_ID = "88888888-8888-4888-8888-888888888888"
_OTHER_GENERATION_ID = "99999999-9999-4999-8999-999999999999"


def _native_tool_binding_payload(
    role: SequentialMoveRole,
    *,
    legacy_image_contract: bool = False,
) -> dict[str, Any]:
    capability_name = {
        SequentialMoveRole.IMAGE_GENERATION: "image.generate",
        SequentialMoveRole.WEB_SEARCH: "web.search",
    }[role]
    payload = {
        "schema_id": f"agent.run.sequential.{role.value}_binding.v1",
        "schema_version": 1,
        "capability_name": capability_name,
        "provider_id": f"fixture.{role.value}",
        "provider_plugin_id": "fixture.tools",
        "model_id": "fixture-model",
        "activated_manifest_digest": "sha256:" + ("4" * 64),
        "runtime_artifact_revision": "fixture-tool-revision",
        "contract_steward_plugin_id": "ai.branespace.core.tools",
        "contract_id": f"{capability_name}.v1",
        "contract_digest": "sha256:" + ("5" * 64),
        "runtime_sidecar_steward_plugin_id": "ai.branespace.core.tools",
        "runtime_sidecar_contract_id": f"{capability_name}.v1",
        "runtime_sidecar_contract_digest": "sha256:" + ("5" * 64),
        "provider_class": "remote",
        "data_egress_class": "bounded",
        "connection_type_id": "fixture.connection",
        "authority_scope_schema_id": f"{capability_name}.authority_scope.v1",
        "authority_scope_digest": "sha256:" + ("6" * 64),
    }
    if role is SequentialMoveRole.IMAGE_GENERATION and not legacy_image_contract:
        payload.update(
            {
                "schema_id": "agent.run.sequential.image_generation_binding.v2",
                "schema_version": 2,
                "contract_id": "image.generate.v2",
                "contract_digest": (
                    "sha256:1667c849d3ac0ea6fcb2088ebe2fe818fe311e809ca32ddd0b1123d0473653ad"
                ),
                "runtime_sidecar_contract_id": "image.generate.v2",
                "runtime_sidecar_contract_digest": (
                    "sha256:1667c849d3ac0ea6fcb2088ebe2fe818fe311e809ca32ddd0b1123d0473653ad"
                ),
                "authority_scope_schema_id": "image.generate.authority_scope.v2",
            }
        )
    return payload


class _FakeSessionPredicate:
    def __init__(self) -> None:
        self.current = True
        self.frozen = False
        self.frame_checks: list[tuple[SequentialMoveRole, int]] = []

    def frame_delivery_is_current(
        self,
        *,
        role: SequentialMoveRole,
        callback_ordinal: int,
    ) -> bool:
        self.frame_checks.append((role, callback_ordinal))
        return self.current and not self.frozen

    def freeze(self) -> None:
        self.frozen = True


class _FakeLifecycle:
    def __init__(self) -> None:
        self.revoke_count = 0
        self.freeze_count = 0
        self.snapshot = SequentialMoveLifecycleSnapshot(
            callback_attempt_count=0,
            callback_return_count=0,
            records=(),
            poisoned=False,
            outcome_unknown=False,
            cancellation_revoked=False,
        )

    def revoke_for_cancellation(self) -> None:
        self.revoke_count += 1

    def freeze(self) -> SequentialMoveLifecycleSnapshot:
        self.freeze_count += 1
        return self.snapshot


class _FakeModelCallback:
    def __init__(self, *, next_sequence: int) -> None:
        self.layouts: list[SequentialAgentResolvedModelLayout] = []
        self.generations: list[dict[str, Any]] = []
        self.failure_reason: str | None = None
        self.frozen = False
        self.next_sequence = next_sequence
        self.terminal_move: Move | None = None

    def invoke(
        self,
        *,
        layout: SequentialAgentResolvedModelLayout,
        generation: dict[str, Any],
    ) -> dict[str, Any]:
        move_state = MoveState.FAILED if self.failure_reason is not None else MoveState.COMPLETED
        self.terminal_move = Move(
            id=f"77777777-7777-4777-8777-{self.next_sequence:012d}",
            run_id=_RUN_ID,
            sequence=self.next_sequence,
            move_type="agent.run.model_inference.v1",
            state=move_state,
            payload={},
            created_at="2026-08-01T00:00:00Z",
            updated_at="2026-08-01T00:00:01Z",
        )
        self.next_sequence += 1
        if self.failure_reason is not None:
            raise SequentialAgentModelCallbackUnavailable(self.failure_reason)
        self.layouts.append(layout)
        self.generations.append(generation)
        return {
            "schema_id": "agent.run.sequential.model_callback_result.v1",
            "schema_version": 1,
            "output": [
                {
                    "type": "text",
                    "text": f"model output {len(self.layouts)}",
                }
            ],
            "stop_reason": None,
        }

    def freeze(self) -> None:
        self.frozen = True


class _FakeMemoryCallback:
    def __init__(self) -> None:
        self.completed_move = Move(
            id="66666666-6666-4666-8666-666666666666",
            run_id=_RUN_ID,
            sequence=1,
            move_type="agent.run.memory_recall.v1",
            state=MoveState.COMPLETED,
            payload={},
            created_at="2026-08-01T00:00:00Z",
            updated_at="2026-08-01T00:00:01Z",
        )
        self.recall_count = 0
        self.revoke_count = 0
        self.terminal_move = self.completed_move

    def recall(self) -> SequentialMemoryRecallResult:
        self.recall_count += 1
        return SequentialMemoryRecallResult(
            state="contributed",
            items=(SequentialMemoryRecallItem(item_ordinal=0, text="recalled text"),),
        )

    def retire_for_host_freeze(self) -> None:
        self.revoke_count += 1


class _FakeComputerCallback:
    def __init__(self) -> None:
        self.frozen = False

    def freeze(self) -> None:
        self.frozen = True


class _FakeNativeToolCallback:
    def __init__(self, *, role: SequentialMoveRole, next_sequence: int) -> None:
        self.role = role
        self.next_sequence = next_sequence
        self.calls: list[dict[str, str]] = []
        self.failure_reason: str | None = None
        self.raise_unexpected = False
        self.frozen = False
        self.terminal_move: Move | None = None
        self.result: dict[str, Any] = (
            {
                "schema_id": "agent.run.sequential.image_generation_result.v1",
                "schema_version": 1,
                "artifact": {
                    "display_name": "generated.png",
                    "media_type": "image/png",
                    "size_bytes": 8,
                    "sha256": "sha256:" + ("a" * 64),
                },
            }
            if role is SequentialMoveRole.IMAGE_GENERATION
            else {
                "schema_id": "agent.run.sequential.web_search_result.v1",
                "schema_version": 1,
                "answer": "Search answer.",
                "sources": [
                    {
                        "source_ordinal": 1,
                        "title": "Primary source",
                        "url": "https://example.com/",
                    }
                ],
            }
        )

    def invoke(self, **payload: str) -> Mapping[str, Any]:
        self.calls.append(dict(payload))
        if self.failure_reason == "outcome_unknown":
            self.terminal_move = self._move(MoveState.RUNNING)
            raise SequentialMoveOutcomeUnknown("fixture outcome is unknown")
        if self.raise_unexpected:
            self.terminal_move = self._move(MoveState.RUNNING)
            raise MemoryError("fixture callback boundary failed")
        if self.failure_reason is not None:
            self.terminal_move = self._move(MoveState.FAILED)
            raise SequentialNativeToolCallbackUnavailable(self.failure_reason)
        self.terminal_move = self._move(MoveState.COMPLETED)
        return self.result

    def freeze(self) -> None:
        self.frozen = True

    def _move(self, state: MoveState) -> Move:
        sequence = self.next_sequence
        self.next_sequence += 1
        return Move(
            id=f"12121212-1212-4212-8212-{sequence:012d}",
            run_id=_RUN_ID,
            sequence=sequence,
            move_type=self.role.move_type,
            state=state,
            payload={},
            created_at="2026-08-01T00:00:00Z",
            updated_at="2026-08-01T00:00:01Z",
        )


class _FakeWorkerSession:
    def __init__(
        self,
        *,
        evidence: _AgentRunSequentialWorkerTerminationEvidence,
    ) -> None:
        self.evidence = evidence
        self.terminate_count = 0
        self.terminated = threading.Event()


class _ConcreteCollaboratorHarness:
    """Patch only behavior while preserving each authority owner's exact type."""

    def __init__(self, test_case: unittest.TestCase) -> None:
        self._predicates: dict[int, _FakeSessionPredicate] = {}
        self._lifecycles: dict[int, _FakeLifecycle] = {}
        self._models: dict[int, _FakeModelCallback] = {}
        self._memories: dict[int, _FakeMemoryCallback] = {}
        self._computers: dict[int, _FakeComputerCallback] = {}
        self._images: dict[int, _FakeNativeToolCallback] = {}
        self._web_searches: dict[int, _FakeNativeToolCallback] = {}
        self._workers: dict[int, _FakeWorkerSession] = {}
        self._binding_digests: dict[int, str] = {}
        self._authority_digests: dict[int, str] = {}
        self.image: _FakeNativeToolCallback | None = None
        self.web: _FakeNativeToolCallback | None = None

        def frame_delivery_is_current(
            predicate: InitializedSequentialAgentSessionPredicate,
            *,
            role: SequentialMoveRole,
            callback_ordinal: int,
        ) -> bool:
            return self._predicates[id(predicate)].frame_delivery_is_current(
                role=role,
                callback_ordinal=callback_ordinal,
            )

        def freeze_predicate(predicate: InitializedSequentialAgentSessionPredicate) -> None:
            self._predicates[id(predicate)].freeze()

        def freeze_lifecycle(
            lifecycle: SequentialAgentMoveLifecycleOwner,
        ) -> SequentialMoveLifecycleSnapshot:
            return self._lifecycles[id(lifecycle)].freeze()

        def revoke_lifecycle(lifecycle: SequentialAgentMoveLifecycleOwner) -> None:
            self._lifecycles[id(lifecycle)].revoke_for_cancellation()

        def invoke_model(
            callback: SequentialAgentModelCallback,
            *,
            layout: SequentialAgentResolvedModelLayout,
            generation: dict[str, Any],
        ) -> dict[str, Any]:
            return self._models[id(callback)].invoke(layout=layout, generation=generation)

        def freeze_model(callback: SequentialAgentModelCallback) -> None:
            self._models[id(callback)].freeze()

        def freeze_computer(callback: SequentialAgentComputerCallback) -> None:
            self._computers[id(callback)].freeze()

        def invoke_image(
            callback: SequentialImageGenerationCallback,
            *,
            prompt: str,
            display_name: str,
        ) -> Mapping[str, Any]:
            return self._images[id(callback)].invoke(
                prompt=prompt,
                display_name=display_name,
            )

        def invoke_web(
            callback: SequentialWebSearchCallback,
            *,
            query: str,
        ) -> Mapping[str, Any]:
            return self._web_searches[id(callback)].invoke(query=query)

        def freeze_image(callback: SequentialImageGenerationCallback) -> None:
            self._images[id(callback)].freeze()

        def freeze_web(callback: SequentialWebSearchCallback) -> None:
            self._web_searches[id(callback)].freeze()

        def recall_memory(
            callback: SequentialMemoryRecallCallback,
        ) -> SequentialMemoryRecallResult:
            return self._memories[id(callback)].recall()

        def retire_memory(callback: SequentialMemoryRecallCallback) -> None:
            self._memories[id(callback)].retire_for_host_freeze()

        def terminate_worker(worker: AgentRunSequentialWorkerBootstrapSession) -> None:
            state = self._workers[id(worker)]
            state.terminate_count += 1
            object.__setattr__(worker, "_termination_evidence", state.evidence)
            state.terminated.set()

        patches = (
            mock.patch.object(
                InitializedSequentialAgentSessionPredicate,
                "frame_delivery_is_current",
                frame_delivery_is_current,
            ),
            mock.patch.object(
                InitializedSequentialAgentSessionPredicate,
                "freeze",
                freeze_predicate,
            ),
            mock.patch.object(
                SequentialAgentMoveLifecycleOwner,
                "freeze",
                freeze_lifecycle,
            ),
            mock.patch.object(
                SequentialAgentMoveLifecycleOwner,
                "revoke_for_cancellation",
                revoke_lifecycle,
            ),
            mock.patch.object(SequentialAgentModelCallback, "invoke", invoke_model),
            mock.patch.object(SequentialAgentModelCallback, "freeze", freeze_model),
            mock.patch.object(SequentialAgentComputerCallback, "freeze", freeze_computer),
            mock.patch.object(SequentialImageGenerationCallback, "invoke", invoke_image),
            mock.patch.object(SequentialImageGenerationCallback, "freeze", freeze_image),
            mock.patch.object(SequentialWebSearchCallback, "invoke", invoke_web),
            mock.patch.object(SequentialWebSearchCallback, "freeze", freeze_web),
            mock.patch.object(
                SequentialImageGenerationCallback,
                "terminal_move",
                property(lambda callback: self._images[id(callback)].terminal_move),
            ),
            mock.patch.object(
                SequentialWebSearchCallback,
                "terminal_move",
                property(lambda callback: self._web_searches[id(callback)].terminal_move),
            ),
            mock.patch.object(
                SequentialAgentModelCallback,
                "terminal_move",
                property(lambda callback: self._models[id(callback)].terminal_move),
            ),
            mock.patch.object(SequentialMemoryRecallCallback, "recall", recall_memory),
            mock.patch.object(
                SequentialMemoryRecallCallback,
                "retire_for_host_freeze",
                retire_memory,
            ),
            mock.patch.object(
                SequentialMemoryRecallCallback,
                "completed_move",
                property(lambda callback: self._memories[id(callback)].completed_move),
            ),
            mock.patch.object(
                SequentialMemoryRecallCallback,
                "terminal_move",
                property(lambda callback: self._memories[id(callback)].terminal_move),
            ),
            mock.patch.object(
                SequentialAgentRunBinding,
                "digest",
                property(lambda binding: self._binding_digests[id(binding)]),
            ),
            mock.patch.object(
                SequentialAgentRunAuthorityScope,
                "digest",
                property(lambda authority: self._authority_digests[id(authority)]),
            ),
            mock.patch.object(
                AgentRunSequentialWorkerBootstrapSession,
                "terminate",
                terminate_worker,
            ),
        )
        for patch in patches:
            test_case.enterContext(patch)

    def host(
        self,
        *,
        memory_mode: str,
        native_roles: tuple[SequentialMoveRole, ...] = (),
        native_execution_profile: str | None = None,
        original_input: tuple[str, ...] = ("goal",),
        substitution: str | None = None,
        activity_sink: Callable[[str, Mapping[str, Any]], None] | None = None,
    ) -> tuple[
        SequentialAgentWorkerHostSession,
        _FakeSessionPredicate,
        _FakeLifecycle,
        _FakeModelCallback,
        _FakeMemoryCallback | None,
    ]:
        run = Run(
            id=_RUN_ID,
            job_id=_JOB_ID,
            state=RunState.RUNNING,
            created_at="2026-08-01T00:00:00Z",
            updated_at="2026-08-01T00:00:00Z",
        )
        other_run = Run(
            id=_OTHER_RUN_ID,
            job_id=_JOB_ID,
            state=RunState.RUNNING,
            created_at="2026-08-01T00:00:00Z",
            updated_at="2026-08-01T00:00:00Z",
        )
        job = Job(
            id=_JOB_ID,
            job_type="agent.run.v1",
            state=JobState.RUNNING,
            payload={},
            created_at="2026-08-01T00:00:00Z",
            updated_at="2026-08-01T00:00:00Z",
        )
        binding = object.__new__(SequentialAgentRunBinding)
        tool_profile = bool(native_roles)
        selected_execution_profile = native_execution_profile or (
            "agent.run.sequential.conversation_tools_trusted_host.v4"
            if tool_profile
            else "agent.run.sequential.trusted_host.v1"
        )
        legacy_image_contract = selected_execution_profile.endswith("_host.v2")
        image_binding_payload = (
            _native_tool_binding_payload(
                SequentialMoveRole.IMAGE_GENERATION,
                legacy_image_contract=legacy_image_contract,
            )
            if SequentialMoveRole.IMAGE_GENERATION in native_roles
            else None
        )
        web_binding_payload = (
            _native_tool_binding_payload(SequentialMoveRole.WEB_SEARCH)
            if SequentialMoveRole.WEB_SEARCH in native_roles
            else None
        )
        binding_payload: dict[str, Any] = {
            "host_generation_id": _HOST_GENERATION_ID,
            "memory_mode": memory_mode,
            "computer_binding": {"host_generation_id": _HOST_GENERATION_ID},
            "agent_provider_id": "fixture.agent",
            "agent_provider_plugin_id": "fixture.plugin",
            "execution_profile": selected_execution_profile,
        }
        if tool_profile:
            binding_payload.update(
                {
                    "image_generation_binding": image_binding_payload,
                    "web_search_binding": web_binding_payload,
                }
            )
        object.__setattr__(
            binding,
            "payload",
            binding_payload,
        )
        authority = object.__new__(SequentialAgentRunAuthorityScope)
        object.__setattr__(
            authority,
            "payload",
            {
                "schema_id": "agent.run.sequential.authority_scope.v1",
                "binding_digest": _BINDING_DIGEST,
            },
        )
        scope = object.__new__(SequentialRunDelegationScope)
        object.__setattr__(
            scope,
            "payload",
            {
                "delegation_id": _DELEGATION_ID,
                "invocation_id": _INVOCATION_ID,
                "job_id": _JOB_ID,
                "run_id": _RUN_ID,
                "agent_binding_digest": _BINDING_DIGEST,
                "command_origin": "local.http",
            },
        )
        delegation = object.__new__(SequentialRunDelegation)
        for field_name, value in (
            ("scope", scope),
            ("delegation_scope_digest", _DELEGATION_DIGEST),
            ("revision", 1),
        ):
            object.__setattr__(delegation, field_name, value)
        worker_identity = _AgentRunSequentialWorkerIdentity(
            provider_id="fixture.agent",
            provider_plugin_id="fixture.plugin",
            activated_manifest_digest=_BINDING_DIGEST,
            runtime_artifact_revision="fixture-revision",
            runtime_artifact_paths=("fixture.py",),
            steward_plugin_id="fixture.steward",
            contract_id=(
                selected_execution_profile
                if tool_profile
                else "agent.run.sequential.trusted_host.v1"
            ),
            contract_digest=_BINDING_DIGEST,
            execution_profile=binding_payload["execution_profile"],
            facet_id="agent.run.worker_handler.sequential.v1",
            staged_module_name="fixture",
            handler_name="handle",
            launch_nonce=_LAUNCH_NONCE,
            worker_generation_id=_WORKER_GENERATION_ID,
            parent_pid=123,
        )
        worker_object = object.__new__(AgentRunSequentialWorkerBootstrapSession)
        for field_name, value in (
            ("_identity", worker_identity),
            ("_lock", threading.RLock()),
            ("_termination_evidence", None),
        ):
            object.__setattr__(worker_object, field_name, value)
        worker_evidence = _AgentRunSequentialWorkerTerminationEvidence(
            exact_pid=456,
            worker_generation_id=_WORKER_GENERATION_ID,
            launch_nonce=_LAUNCH_NONCE,
            provider_id="fixture.agent",
            provider_plugin_id="fixture.plugin",
            run_id=_RUN_ID,
            session_id=_SESSION_ID,
            exit_status=-15,
            normal_exit=False,
            forced_termination=True,
            _creation_guard=_EVIDENCE_CREATION_GUARD,
        )
        self._workers[id(worker_object)] = _FakeWorkerSession(evidence=worker_evidence)
        currentness = object.__new__(SequentialAgentExecutionCurrentnessCustody)
        predicate_object = object.__new__(InitializedSequentialAgentSessionPredicate)
        lifecycle_object = object.__new__(SequentialAgentMoveLifecycleOwner)
        model_object = object.__new__(SequentialAgentModelCallback)
        computer_object = object.__new__(SequentialAgentComputerCallback)
        memory_object = (
            object.__new__(SequentialMemoryRecallCallback) if memory_mode == "bound" else None
        )
        model_identity = object.__new__(SequentialAgentModelCallbackIdentity)
        for field_name, value in (
            ("invocation_id", _INVOCATION_ID),
            ("job_id", _JOB_ID),
            ("run_id", _RUN_ID),
            ("binding_digest", _BINDING_DIGEST),
            ("authority_scope_digest", _AUTHORITY_DIGEST),
            ("delegation_id", _DELEGATION_ID),
            ("delegation_scope_digest", _DELEGATION_DIGEST),
            ("delegation_revision_at_admission", 1),
            ("memory_mode", memory_mode),
            ("worker_generation_id", _WORKER_GENERATION_ID),
        ):
            object.__setattr__(model_identity, field_name, value)
        computer_identity = object.__new__(SequentialComputerCallbackIdentity)
        for field_name, value in (
            ("invocation_id", _INVOCATION_ID),
            ("job_id", _JOB_ID),
            ("run_id", _RUN_ID),
            ("binding_digest", _BINDING_DIGEST),
            ("authority_scope_digest", _AUTHORITY_DIGEST),
            ("delegation_id", _DELEGATION_ID),
            ("delegation_scope_digest", _DELEGATION_DIGEST),
            ("worker_generation_id", _WORKER_GENERATION_ID),
        ):
            object.__setattr__(computer_identity, field_name, value)
        thread_id = threading.get_ident()
        for target, values in (
            (
                currentness,
                {
                    "_job": job,
                    "_run": run,
                    "_binding": binding,
                    "_authority_scope": authority,
                    "_delegation": delegation,
                    "_host_generation_id": _HOST_GENERATION_ID,
                    "_worker_generation_id": _WORKER_GENERATION_ID,
                },
            ),
            (
                predicate_object,
                {
                    "_job": job,
                    "_run": run,
                    "_binding": binding,
                    "_authority_scope": authority,
                    "_delegation": delegation,
                    "_currentness": currentness,
                    "_thread_id": thread_id,
                },
            ),
            (
                lifecycle_object,
                {
                    "_job": job,
                    "_run": run,
                    "_session": predicate_object,
                    "_owner_thread_id": thread_id,
                },
            ),
            (
                model_object,
                {
                    "_identity": model_identity,
                    "_lifecycle": lifecycle_object,
                    "_session": currentness,
                    "_owner_thread_id": thread_id,
                },
            ),
            (
                computer_object,
                {
                    "_identity": computer_identity,
                    "_lifecycle": lifecycle_object,
                    "_currentness": currentness,
                    "_owner_thread_id": thread_id,
                },
            ),
        ):
            for field_name, value in values.items():
                object.__setattr__(target, field_name, value)
        native_objects: dict[SequentialMoveRole, object] = {}
        for role, tool_binding_payload in (
            (SequentialMoveRole.IMAGE_GENERATION, image_binding_payload),
            (SequentialMoveRole.WEB_SEARCH, web_binding_payload),
        ):
            if tool_binding_payload is None:
                continue
            callback_type = (
                SequentialImageGenerationCallback
                if role is SequentialMoveRole.IMAGE_GENERATION
                else SequentialWebSearchCallback
            )
            callback_object = object.__new__(callback_type)
            callback_identity = SequentialNativeToolCallbackIdentity(
                invocation_id=_INVOCATION_ID,
                job_id=_JOB_ID,
                run_id=_RUN_ID,
                agent_provider_id="fixture.agent",
                agent_provider_plugin_id="fixture.plugin",
                binding_digest=_BINDING_DIGEST,
                authority_scope_schema_id="agent.run.sequential.authority_scope.v1",
                authority_scope_digest=_AUTHORITY_DIGEST,
                delegation_id=_DELEGATION_ID,
                delegation_scope_digest=_DELEGATION_DIGEST,
                delegation_revision_at_admission=1,
                worker_generation_id=_WORKER_GENERATION_ID,
                execution_profile=binding_payload["execution_profile"],
                command_origin="local.http",
                role=role,
            )
            tool_binding = object.__new__(SequentialNativeToolBinding)
            object.__setattr__(tool_binding, "payload", tool_binding_payload)
            prepared_tool = object.__new__(PreparedSequentialNativeTool)
            object.__setattr__(prepared_tool, "binding", tool_binding)
            callback_custody = object.__new__(SequentialNativeToolEffectCustody)
            object.__setattr__(callback_custody, "prepared", prepared_tool)
            for field_name, value in (
                ("_identity", callback_identity),
                ("_session", currentness),
                ("_lifecycle", lifecycle_object),
                ("_custody", callback_custody),
                ("_owner_thread_id", thread_id),
            ):
                object.__setattr__(callback_object, field_name, value)
            native_objects[role] = callback_object
        if memory_object is not None:
            memory_identity = object.__new__(SequentialMemoryRecallIdentity)
            for field_name, value in (
                ("invocation_id", _INVOCATION_ID),
                ("run_id", _RUN_ID),
                ("binding_digest", _BINDING_DIGEST),
                ("authority_scope_digest", _AUTHORITY_DIGEST),
                ("delegation_id", _DELEGATION_ID),
                ("delegation_scope_digest", _DELEGATION_DIGEST),
                ("delegation_revision_at_admission", 1),
            ):
                object.__setattr__(memory_identity, field_name, value)
            memory_facts = object.__new__(SequentialMemoryRecallFacts)
            object.__setattr__(memory_facts, "_identity", memory_identity)
            for field_name, value in (
                ("_identity", memory_identity),
                ("_lifecycle", lifecycle_object),
                ("_memory_mode", memory_mode),
                ("_original_input", original_input),
                ("_owner_thread_id", thread_id),
                ("_facts", memory_facts),
                ("_session", currentness),
                ("_worker_generation_id", _WORKER_GENERATION_ID),
            ):
                object.__setattr__(memory_object, field_name, value)
        self._binding_digests[id(binding)] = _BINDING_DIGEST
        self._authority_digests[id(authority)] = _AUTHORITY_DIGEST

        if substitution == "predicate_run":
            object.__setattr__(predicate_object, "_run", other_run)
        elif substitution == "lifecycle_run":
            object.__setattr__(lifecycle_object, "_run", other_run)
        elif substitution == "lifecycle_session":
            object.__setattr__(
                lifecycle_object,
                "_session",
                object.__new__(InitializedSequentialAgentSessionPredicate),
            )
        elif substitution == "model_lifecycle":
            object.__setattr__(
                model_object,
                "_lifecycle",
                object.__new__(SequentialAgentMoveLifecycleOwner),
            )
        elif substitution == "model_invocation":
            object.__setattr__(model_identity, "invocation_id", _OTHER_RUN_ID)
        elif substitution == "model_run":
            object.__setattr__(model_identity, "run_id", _OTHER_RUN_ID)
        elif substitution == "binding_digest":
            self._binding_digests[id(binding)] = _OTHER_DIGEST
        elif substitution == "authority_digest":
            self._authority_digests[id(authority)] = _OTHER_DIGEST
        elif substitution == "host_generation":
            object.__setattr__(currentness, "_host_generation_id", _OTHER_GENERATION_ID)
        elif substitution == "worker_generation":
            object.__setattr__(currentness, "_worker_generation_id", _OTHER_GENERATION_ID)
        elif substitution == "worker_session_generation":
            object.__setattr__(worker_identity, "worker_generation_id", _OTHER_GENERATION_ID)
        elif substitution == "memory_mode":
            object.__setattr__(model_identity, "memory_mode", "disabled")
        elif substitution == "memory_lifecycle" and memory_object is not None:
            object.__setattr__(
                memory_object,
                "_lifecycle",
                object.__new__(SequentialAgentMoveLifecycleOwner),
            )
        elif substitution == "memory_original_input" and memory_object is not None:
            object.__setattr__(memory_object, "_original_input", ("different",))
        elif substitution == "image_missing":
            native_objects.pop(SequentialMoveRole.IMAGE_GENERATION, None)
        elif substitution == "image_lifecycle":
            image_object = native_objects.get(SequentialMoveRole.IMAGE_GENERATION)
            if image_object is not None:
                object.__setattr__(
                    image_object,
                    "_lifecycle",
                    object.__new__(SequentialAgentMoveLifecycleOwner),
                )
        elif substitution == "image_role":
            image_object = native_objects.get(SequentialMoveRole.IMAGE_GENERATION)
            if image_object is not None:
                identity = object.__getattribute__(image_object, "_identity")
                object.__setattr__(identity, "role", SequentialMoveRole.WEB_SEARCH)

        predicate = _FakeSessionPredicate()
        lifecycle = _FakeLifecycle()
        model = _FakeModelCallback(next_sequence=2 if memory_mode == "bound" else 1)
        computer = _FakeComputerCallback()
        memory = _FakeMemoryCallback() if memory_mode == "bound" else None
        image = (
            _FakeNativeToolCallback(
                role=SequentialMoveRole.IMAGE_GENERATION,
                next_sequence=1,
            )
            if SequentialMoveRole.IMAGE_GENERATION in native_objects
            else None
        )
        web = (
            _FakeNativeToolCallback(
                role=SequentialMoveRole.WEB_SEARCH,
                next_sequence=1,
            )
            if SequentialMoveRole.WEB_SEARCH in native_objects
            else None
        )
        self._predicates[id(predicate_object)] = predicate
        self._lifecycles[id(lifecycle_object)] = lifecycle
        self._models[id(model_object)] = model
        self._computers[id(computer_object)] = computer
        if memory_object is not None and memory is not None:
            self._memories[id(memory_object)] = memory
        image_object = native_objects.get(SequentialMoveRole.IMAGE_GENERATION)
        if image_object is not None and image is not None:
            self._images[id(image_object)] = image
        web_object = native_objects.get(SequentialMoveRole.WEB_SEARCH)
        if web_object is not None and web is not None:
            self._web_searches[id(web_object)] = web
        self.image = image
        self.web = web
        host = SequentialAgentWorkerHostSession(
            run=run,
            session_id=_SESSION_ID,
            worker_generation_id=_WORKER_GENERATION_ID,
            host_generation_id=_HOST_GENERATION_ID,
            binding_digest=_BINDING_DIGEST,
            authority_scope_digest=_AUTHORITY_DIGEST,
            memory_mode=memory_mode,
            original_input=original_input,
            worker_session=(object() if substitution == "worker_type" else worker_object),
            session_predicate=(
                _FakeSessionPredicate() if substitution == "predicate_type" else predicate_object
            ),
            lifecycle=_FakeLifecycle() if substitution == "lifecycle_type" else lifecycle_object,
            model_callback=(
                _FakeModelCallback(next_sequence=1)
                if substitution == "model_type"
                else model_object
            ),
            memory_callback=(
                _FakeMemoryCallback() if substitution == "memory_type" else memory_object
            ),
            computer_callback=(object() if substitution == "computer_type" else computer_object),
            image_generation_callback=(
                object()
                if substitution == "image_type"
                else native_objects.get(SequentialMoveRole.IMAGE_GENERATION)
            ),
            web_search_callback=native_objects.get(SequentialMoveRole.WEB_SEARCH),
            activity_sink=_bind_sequential_agent_activity_sink(activity_sink),
        )
        return host, predicate, lifecycle, model, memory

    def worker_state(
        self,
        host: SequentialAgentWorkerHostSession,
    ) -> _FakeWorkerSession:
        return self._workers[id(host.worker_session)]


def _cancellation_result(
    host: SequentialAgentWorkerHostSession,
    *,
    run_id: str = _RUN_ID,
    owner: object | None = None,
    worker_session: object | None = None,
    runtime_evidence: object | None = None,
    state: str = "revoked",
) -> tuple[SequentialCancellationResult, SequentialCancellationRevocationCustody]:
    selected_worker = host.worker_session if worker_session is None else worker_session
    selected_evidence = (
        host.worker_session.termination_evidence if runtime_evidence is None else runtime_evidence
    )
    custody = SequentialCancellationRevocationCustody(
        job_id=_JOB_ID,
        run_id=run_id,
        delegation_id=_DELEGATION_ID,
        revoked_revision=2,
        owner=host if owner is None else owner,  # type: ignore[arg-type]
        worker_session=selected_worker,  # type: ignore[arg-type]
        runtime_evidence=selected_evidence,
        reason_code="operator_cancelled",
        closed_at="2026-08-01T00:00:02Z",
        _seal=_REVOCATION_CUSTODY_SEAL,
    )
    result = SequentialCancellationResult(
        state=state,
        reason_code=("operator_cancelled" if state == "revoked" else "owner_continuation_required"),
        delegation_revision=2,
        revocation_custody=custody,
    )
    return result, custody


def _replacement_termination_evidence(
    source: _AgentRunSequentialWorkerTerminationEvidence,
    *,
    session_id: str | None = None,
    worker_generation_id: str | None = None,
) -> _AgentRunSequentialWorkerTerminationEvidence:
    return _AgentRunSequentialWorkerTerminationEvidence(
        exact_pid=source.exact_pid,
        worker_generation_id=(worker_generation_id or source.worker_generation_id),
        launch_nonce=source.launch_nonce,
        provider_id=source.provider_id,
        provider_plugin_id=source.provider_plugin_id,
        run_id=source.run_id,
        session_id=session_id or source.session_id,
        exit_status=source.exit_status,
        normal_exit=source.normal_exit,
        forced_termination=source.forced_termination,
        _creation_guard=_EVIDENCE_CREATION_GUARD,
    )


def _seal_payload(texts: tuple[str, ...], *, start: int) -> dict[str, Any]:
    return {
        "blocks": [{"type": "text", "text": text} for text in texts],
        "handle_ordinals": list(range(start, start + len(texts))),
    }


def _model_payload(*references: tuple[str, int]) -> dict[str, Any]:
    return {
        "layout": [{"kind": kind, "handle_ordinal": ordinal} for kind, ordinal in references],
        "generation": {},
    }


def _deliver(
    host: SequentialAgentWorkerHostSession,
    *,
    operation: str,
    ordinal: int,
) -> None:
    with host.callback_delivery_window(
        operation=operation,
        operation_ordinal=ordinal,
    ) as current:
        if not current:
            raise AssertionError("fixture frame unexpectedly suppressed")


if __name__ == "__main__":
    unittest.main()
