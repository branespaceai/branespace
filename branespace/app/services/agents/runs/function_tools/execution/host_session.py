"""Run-affine host frame custody for the first remote function-tool lane.

This owner binds the actual worker, original input and callback services. It
linearizes local revocation with frame enqueue. It neither grants outer consent
nor closes durable Jobs, Runs or Moves. Selected native roles retain their
existing effect, custody and durable receipt implementations.
"""

from __future__ import annotations

from contextlib import contextmanager, suppress
from dataclasses import replace
from threading import RLock, get_ident

from branespace.app.runtime.agent_worker.host_protocol import _HostCallbackStopped
from branespace.app.runtime.agent_worker.session import (
    _require_agent_run_sequential_worker_termination_evidence,
)
from branespace.app.runtime.plugins.snapshot_imports import plugin_runtime_callback_gate
from branespace.app.services.agents.runs.function_tools.execution.callbacks import (
    FunctionToolWorkerCallbacks,
)
from branespace.app.services.agents.runs.function_tools.execution.currentness import (
    FunctionToolRunCurrentness,
    FunctionToolSessionUnavailable,
    _FunctionToolCurrentnessReadUnavailable,
)
from branespace.app.services.agents.runs.function_tools.execution.lifecycle import (
    acknowledged_function_tool_lifecycle_records,
    freeze_function_tool_lifecycle,
    function_tool_lifecycle_readback,
)
from branespace.app.services.agents.runs.function_tools.execution.native_roles import (
    FunctionToolNativeRoles,
)
from branespace.app.services.agents.runs.sequential.execution.foreground.activity import (
    _require_sequential_agent_activity_sink,
)
from branespace.app.services.agents.runs.sequential.execution.host.session_contracts import (
    SequentialAgentWorkerHostSessionUnavailable,
    _create_host_callbacks_freeze_proof,
)
from branespace.app.services.agents.runs.sequential.execution.host.session_execution import (
    _SequentialHostExecutionCoordination,
)
from branespace.app.services.agents.runs.sequential.execution.host.session_values import (
    _json_object,
    _require_handle_ordinals,
    _require_original_input,
    _resolved_model_layout,
    _text_blocks,
)
from branespace.app.services.agents.runs.sequential.execution.host.settled_context import (
    SettledContextHandles,
)
from branespace.app.services.agents.runs.sequential.execution.lifecycle.lifecycle_types import (
    SequentialMoveRole,
)
from branespace.app.services.agents.tools.unified_execution.catalogue import (
    bound_operation_definitions,
)
from branespace.app.services.agents.tools.unified_execution.custody import (
    IPC_OPERATIONS,
    RunOperationCustody,
)
from branespace.kernel.domain.agents.sequential.contracts.sequential_worker_contracts import (
    AgentRunSequentialMemoryRecallSizeShadow,
)
from branespace.kernel.domain.extensions.runtime import Move, MoveState
from branespace.kernel.domain.tools.agent.authority.scopes import UNIFIED_FUNCTION_TOOLS_PROFILE
from branespace.kernel.domain.tools.agent.values.json_values import bounded_json_value
from branespace.kernel.ports.substrate.transactions import (
    TransactionCommittedCleanupError,
    TransactionOutcomeUnknownError,
)

_OPERATIONS = frozenset(
    {
        "seal_base",
        "seal_transient",
        "skill_catalog",
        "skill_read",
        "emit_activity",
        "tool_model_inference",
        "tool_model_composed_inference",
        "tool_model_instruction_inference",
        "tool_use",
        "image_generation",
        "web_search",
        "computer_execution",
        "computer_artifact_acquisition",
        "memory_recall",
    }
)
_UNAVAILABLE = "function_tool_host_session_unavailable"


class _DeferredFunctionToolModelFrame:
    """Identity-only access to one settled response under its host's window."""

    __slots__ = ("_host", "_ordinal", "_operation")

    def __init__(self, host, ordinal, operation):
        self._host, self._ordinal, self._operation = host, ordinal, operation

    def materialize_for_callback_delivery(self):
        return self._host._materialize_model_frame(self, self._ordinal, self._operation)

    def __repr__(self):
        return "<private undelivered function-tool model frame>"

    def __copy__(self):
        raise TypeError("function_tool_model_frame_is_identity_only")

    def __deepcopy__(self, memo):
        raise TypeError("function_tool_model_frame_is_identity_only")

    def __reduce_ex__(self, protocol):
        raise TypeError("function_tool_model_frame_is_nonserializable")


class _DeferredUnifiedComputerFrame:
    """Identity-only bridge; computer bytes stay in their owner's custody."""

    __slots__ = ("_host", "_ordinal")

    def __init__(self, host, ordinal):
        self._host, self._ordinal = host, ordinal

    def materialize_for_callback_delivery(self):
        return self._host._materialize_computer_frame(self, self._ordinal)

    def __repr__(self):
        return "<private undelivered unified computer frame>"

    def __copy__(self):
        raise TypeError("unified_computer_frame_is_identity_only")

    def __deepcopy__(self, memo):
        raise TypeError("unified_computer_frame_is_identity_only")

    def __reduce_ex__(self, protocol):
        raise TypeError("unified_computer_frame_is_nonserializable")


class FunctionToolWorkerHostSession(_SequentialHostExecutionCoordination):
    """One host on the owning Run thread; local cancellation may revoke it."""

    # A live cancellation revalidates the exact selected tools and Memory pair.
    # Keep the returned worker's custody until that bounded attempt publishes.
    _cancellation_handoff_max_seconds = 60.0

    def __init__(
        self,
        *,
        currentness,
        callbacks,
        original_input,
        activity_sink=None,
        native_roles=None,
        skill_resources=None,
    ):
        if (
            type(currentness) is not FunctionToolRunCurrentness
            or type(callbacks) is not FunctionToolWorkerCallbacks
            or callbacks._model._bound.session is not currentness
            or callbacks._host_attached
            or callbacks._last_operation
            or native_roles is not None
            and (
                type(native_roles) is not FunctionToolNativeRoles
                or native_roles._callbacks is not callbacks
                or native_roles._currentness is not currentness
            )
        ):
            raise SequentialAgentWorkerHostSessionUnavailable(_UNAVAILABLE)
        currentness._check()
        callbacks._check()
        identity = callbacks._model._bound.identity
        currentness._affinity(
            identity.run_id, identity.binding_digest, identity.worker_generation_id
        )
        currentness._require_live_worker()
        if not currentness._worker.is_ready:
            raise SequentialAgentWorkerHostSessionUnavailable(_UNAVAILABLE)
        _require_original_input(original_input)
        self._activity_sink = _require_sequential_agent_activity_sink(activity_sink)
        self._currentness, self._callbacks = currentness, callbacks
        self._native = native_roles
        self._skill_resources = skill_resources
        self._unified = None
        if identity.execution_profile == UNIFIED_FUNCTION_TOOLS_PROFILE:
            native = native_roles
            operations = bound_operation_definitions(
                computer=native is not None and native._computer is not None,
                image=native is not None and SequentialMoveRole.IMAGE_GENERATION in native._roles,
                web=native is not None and SequentialMoveRole.WEB_SEARCH in native._roles,
                acquisition=native is not None and native._artifact_acquisition is not None,
                skills=skill_resources is not None and bool(skill_resources._skills),
            )
            bound = callbacks._model._bound
            if bound.unified_custody is not None or callbacks._unified is not None:
                raise SequentialAgentWorkerHostSessionUnavailable(_UNAVAILABLE)
            self._unified = RunOperationCustody(
                saved_bindings=bound.document.function_tool_bindings,
                run_binding_digest=identity.binding_digest,
                operations=operations,
                app_definitions=callbacks._app.definitions if callbacks._app else (),
                image_model_id=(
                    currentness._profile.image_generation.binding.payload["model_id"]
                    if currentness._profile.image_generation is not None
                    else None
                ),
            )
            bound.unified_custody = callbacks._unified = self._unified
        self._run = currentness._run
        self._session_id = currentness._session_id
        self._worker_generation_id = currentness._worker_generation
        self._binding_digest = currentness._binding.digest
        self._authority_scope_digest = currentness._authority.digest
        self._host_generation_id = currentness._binding.payload["host_generation_id"]
        self._owner_thread_id, self._lock = get_ident(), RLock()
        self._original_input, self._base_text = original_input, None
        self._transient_text = []
        self._settled_context = SettledContextHandles()
        self._memory_text, self._memory_move = (), None
        self._memory_recalled = False
        self._operation_active = self._pending_frame = None
        self._delivery_active = self._deferred_model = None
        self._deferred_computer = None
        self._delivery_failure_kind = None
        self._semantic_operations = self._delivered_frames = 0
        self._frozen = self._cancellation_revoked = self._poisoned = self._outcome_unknown = False
        self._freeze_proof = None
        self._lifecycle_snapshot = None
        self._bind_worker_execution(
            job_id=self._run.job_id,
            run_id=self._run.id,
            session_id=self._session_id,
            worker_generation_id=self._worker_generation_id,
            owner_thread_id=self._owner_thread_id,
            worker_session=currentness._worker,
        )
        callbacks._host_attached = True

    @property
    def run_id(self):
        return self._run.id

    @property
    def session_id(self):
        return self._session_id

    @property
    def worker_generation_id(self):
        return self._worker_generation_id

    @property
    def host_generation_id(self):
        return self._host_generation_id

    def seal_base_blocks(self, *, operation_ordinal, payload):
        def seal(value):
            if set(value) != {"blocks", "handle_ordinals"}:
                raise ValueError
            texts = _text_blocks(value["blocks"])
            _require_handle_ordinals(value["handle_ordinals"], count=len(texts), start=0)
            with self._lock:
                if self._base_text is not None or texts != self._original_input:
                    raise ValueError
                self._base_text = texts
            return {}

        return self._invoke("seal_base", operation_ordinal, payload, seal)

    def seal_transient_blocks(self, *, operation_ordinal, payload):
        def seal(value):
            with self._lock:
                self._transient_text.extend(
                    self._settled_context.transient_blocks(value, len(self._transient_text))
                )
            return {}

        return self._invoke("seal_transient", operation_ordinal, payload, seal)

    def skill_catalog(self, *, operation_ordinal, payload):
        return self._read_skill("skill_catalog", operation_ordinal, payload)

    def read_skill_resource(self, *, operation_ordinal, payload):
        return self._read_skill("skill_read", operation_ordinal, payload)

    def _read_skill(self, operation, ordinal, payload):
        def read(value):
            if self._skill_resources is None:
                raise ValueError("Skill resources are unavailable.")
            callback = (
                self._skill_resources.catalog
                if operation == "skill_catalog"
                else self._skill_resources.read
            )
            return callback(value)

        return self._invoke(operation, ordinal, payload, read)

    def recall_bound_memory(self, *, operation_ordinal, payload):
        def recall(value):
            if self._native is None or self._memory_recalled:
                raise SequentialAgentWorkerHostSessionUnavailable(_UNAVAILABLE)
            self._memory_recalled = True
            result = self._native.invoke_memory(operation_ordinal=operation_ordinal, payload=value)
            move = self._native.memory_callback.completed_move
            if (
                type(move) is not Move
                or move.run_id != self._run.id
                or move.move_type != "agent.run.memory_recall.v1"
                or move.state is not MoveState.COMPLETED
            ):
                raise SequentialAgentWorkerHostSessionUnavailable(_UNAVAILABLE)
            shadow = AgentRunSequentialMemoryRecallSizeShadow(
                {
                    "schema_id": "agent.run.sequential.memory_recall_size_shadow.v1",
                    "schema_version": 1,
                    "state": result.state,
                    "items": [
                        {
                            "item_ordinal": item.item_ordinal,
                            "text": item.text,
                            "handle_ordinal": item.item_ordinal,
                        }
                        for item in result.items
                    ],
                }
            )
            self._memory_text, self._memory_move = tuple(item.text for item in result.items), move
            return shadow.payload

        return self._invoke("memory_recall", operation_ordinal, payload, recall)

    def invoke_bound_tool_model_inference(self, *, operation_ordinal, payload):
        return self._invoke_model("tool_model_inference", operation_ordinal, payload)

    def invoke_bound_composed_tool_model_inference(self, *, operation_ordinal, payload):
        return self._invoke_model("tool_model_composed_inference", operation_ordinal, payload)

    def invoke_bound_instruction_tool_model_inference(self, *, operation_ordinal, payload):
        return self._invoke_model("tool_model_instruction_inference", operation_ordinal, payload)

    def _invoke_model(self, operation, operation_ordinal, payload):
        def invoke(value):
            with self._lock:
                layout = _resolved_model_layout(
                    value["layout"],
                    base_text=self._base_text,
                    transient_text=tuple(self._transient_text),
                    memory_text=self._memory_text,
                    memory_move=self._memory_move,
                    history_text=self._callbacks._model._bound.history_text,
                )
                if operation in (
                    "tool_model_composed_inference",
                    "tool_model_instruction_inference",
                ):
                    layout = replace(layout, text_composition="ordered_text.v1")
                if operation == "tool_model_instruction_inference":
                    instructions = _resolved_model_layout(
                        value["instructions"],
                        base_text=(),
                        transient_text=tuple(self._transient_text),
                        memory_text=(),
                        memory_move=None,
                    )
                    layout = replace(
                        layout,
                        instruction_references=instructions.references,
                        instruction_texts=instructions.text_inputs,
                    )
                if self._settled_context.handles:
                    layout = self._settled_context.layout(layout)
            self._callbacks._prepare_model(
                operation_ordinal=operation_ordinal,
                payload=value,
                resolved_layout=layout,
                operation=operation,
            )
            with self._lock:
                self._deferred_model = _DeferredFunctionToolModelFrame(
                    self, operation_ordinal, operation
                )
                return self._deferred_model

        return self._invoke(operation, operation_ordinal, payload, invoke)

    def _materialize_model_frame(self, custody, ordinal, operation):
        with self._lock:
            if (
                get_ident() != self._owner_thread_id
                or self._frozen
                or self._deferred_model is not custody
                or self._delivery_active != (operation, ordinal)
                or self._pending_frame is None
                or self._pending_frame[:2] != self._delivery_active
            ):
                raise SequentialAgentWorkerHostSessionUnavailable(_UNAVAILABLE)
            self._currentness._require_live_worker(allow_ready=False)
            self._deferred_model = None
            return self._callbacks._materialize_model(operation_ordinal=ordinal)

    def invoke_bound_tool(self, *, operation_ordinal, payload):
        return self._invoke(
            "tool_use",
            operation_ordinal,
            payload,
            lambda value: self._callbacks.invoke_tool(
                operation_ordinal=operation_ordinal, payload=value
            ),
        )

    def emit_activity(self, *, operation_ordinal, payload):
        def emit(value):
            # Tool activity belongs to the host's actual invocation lifecycle.
            # Engine-authored status/reasoning has no effect or receipt authority.
            fields = {
                "status": {"message"},
                "reasoning_summary": {"summary"},
                "tool_started": {"tool_name", "summary"},
                "tool_progress": {"tool_name", "summary"},
                "tool_completed": {"tool_name", "summary"},
                "tool_failed": {"tool_name", "summary"},
            }.get(value.get("kind"))
            if (
                set(value) != {"kind", "payload"}
                or fields is None
                or type(value["payload"]) is not dict
                or set(value["payload"]) != fields
                or any(
                    type(text) is not str or not text.strip() for text in value["payload"].values()
                )
            ):
                raise ValueError
            if self._activity_sink is not None and value["kind"] in {"status", "reasoning_summary"}:
                with suppress(Exception):
                    self._activity_sink.emit(value["kind"], value["payload"])
            return {}

        return self._invoke("emit_activity", operation_ordinal, payload, emit)

    def generate_bound_image(self, *, operation_ordinal, payload):
        return self._invoke_native(SequentialMoveRole.IMAGE_GENERATION, operation_ordinal, payload)

    def search_bound_web(self, *, operation_ordinal, payload):
        return self._invoke_native(SequentialMoveRole.WEB_SEARCH, operation_ordinal, payload)

    def execute_bound_computer(self, *, operation_ordinal, payload):
        if self._native is None:
            raise SequentialAgentWorkerHostSessionUnavailable(_UNAVAILABLE)
        return self._invoke(
            "computer_execution",
            operation_ordinal,
            payload,
            lambda value: self._native.invoke_computer(
                operation_ordinal=operation_ordinal, payload=value
            ),
        )

    def _materialize_computer_frame(self, custody, ordinal):
        with self._lock:
            pending = self._deferred_computer
            if (
                get_ident() != self._owner_thread_id
                or self._frozen
                or pending is None
                or pending[0] is not custody
                or self._delivery_active != ("computer_execution", ordinal)
                or self._pending_frame is None
                or self._pending_frame[:2] != self._delivery_active
                or self._unified is None
            ):
                raise SequentialAgentWorkerHostSessionUnavailable(_UNAVAILABLE)
            self._currentness._require_live_worker(allow_ready=False)
            self._deferred_computer = None
            _, deferred, payload, prefix = pending
            result = deferred.materialize_for_callback_delivery()
            self._unified.stage_result(
                operation="computer_execution",
                payload=payload,
                result=result,
                completed_prefix=prefix,
            )
            return result

    def acquire_computer_artifact(self, *, operation_ordinal, payload):
        if self._native is None:
            raise SequentialAgentWorkerHostSessionUnavailable(_UNAVAILABLE)
        return self._invoke(
            "computer_artifact_acquisition",
            operation_ordinal,
            payload,
            lambda value: self._native.acquire_computer_artifact(
                operation_ordinal=operation_ordinal, payload=value
            ),
        )

    def _invoke_native(self, role, ordinal, payload):
        def invoke(value):
            if self._native is None:
                raise SequentialAgentWorkerHostSessionUnavailable(_UNAVAILABLE)
            return self._native.invoke(role=role, operation_ordinal=ordinal, payload=value)

        return self._invoke(role.value, ordinal, payload, invoke)

    def _invoke(self, operation, ordinal, payload, invoke):
        with self._lock:
            invalid = (
                get_ident() != self._owner_thread_id
                or operation not in _OPERATIONS
                or type(ordinal) is not int
                or ordinal != self._semantic_operations + 1
                or self._operation_active is not None
                or self._pending_frame is not None
                or self._frozen
            )
            if invalid:
                self._poisoned = self._frozen = True
                self._outcome_unknown |= self._operation_active is not None
                self._clear_content()
            else:
                self._semantic_operations = ordinal
                self._operation_active = (operation, ordinal)
        if invalid:
            self._callbacks.close()
            self._currentness.close()
            raise SequentialAgentWorkerHostSessionUnavailable(_UNAVAILABLE)
        try:
            self._currentness._require_live_worker(allow_ready=False)
            maximum_payload = (
                524_288 + 4096
                if self._unified is not None and operation in IPC_OPERATIONS
                else 524_288
            )
            value = _json_object(bounded_json_value(payload, maximum_bytes=maximum_payload))
            unified_operation = False
            if self._unified is not None and operation in IPC_OPERATIONS:
                unified_operation = self._callbacks._protocol.admit_operation_callback(
                    operation, value
                )
                if unified_operation:
                    self._unified.require_operation(operation, value)
            result = invoke(value)
            try:
                records = acknowledged_function_tool_lifecycle_records(
                    model=self._callbacks._model,
                    journal=self._callbacks._executor._journal,
                    retained=()
                    if self._native is None
                    else tuple(self._native._lifecycle._records),
                )
                prefix = tuple(record.move for record in records)
                if any(move.state is not MoveState.COMPLETED for move in prefix):
                    raise ValueError("function_tool_callback_prefix_incomplete")
            except Exception:
                # Only acknowledged records may stage a response. Delivery owns
                # the fresh durable comparison before any frame can escape.
                with self._lock:
                    self._outcome_unknown = True
                raise
            if self._unified is None and operation in {
                "computer_execution",
                "image_generation",
                "web_search",
            }:
                move = prefix[-1]
                if (
                    move.run_id != self.run_id
                    or move.move_type != SequentialMoveRole(operation).move_type
                ):
                    raise ValueError("function_tool_native_result_move_changed")
                if operation == "computer_execution":
                    # The computer result is private until the delivery window opens.
                    result.observe_delivery(
                        lambda delivered: self._settled_context.record(
                            operation, ordinal, move, value["request"], delivered
                        )
                    )
                else:
                    self._settled_context.record(operation, ordinal, move, value, result)
            with self._lock:
                if self._frozen:
                    # A confirmed turn cancellation can close delivery while the file
                    # review is returning its settled, content-free refusal.
                    if (
                        operation == "computer_artifact_acquisition"
                        and self._cancellation_revoked
                        and not self._poisoned
                        and not self._outcome_unknown
                        and self.failure_kind is None
                        and result.get("state") == "unavailable"
                    ):
                        raise _HostCallbackStopped
                    raise SequentialAgentWorkerHostSessionUnavailable(_UNAVAILABLE)
                # Cancellation clears unified custody under this same lock.
                if unified_operation:
                    if operation == "computer_execution":
                        # Materialization belongs to the current delivery window, after
                        # the computer owner's final one-use custody checks.
                        custody = _DeferredUnifiedComputerFrame(self, ordinal)
                        self._deferred_computer = (custody, result, value, prefix)
                        result = custody
                    else:
                        self._unified.stage_result(
                            operation=operation,
                            payload=value,
                            result=result,
                            completed_prefix=prefix,
                        )
                self._pending_frame = (operation, ordinal, prefix)
            return result
        except BaseException as exc:
            with self._lock:
                self._poisoned = self._frozen = True
                self._outcome_unknown |= isinstance(
                    exc, TransactionOutcomeUnknownError
                ) or self._callbacks.failure_kind in {
                    "tool_outcome_unknown",
                    "model_outcome_unknown",
                    "approval_outcome_unknown",
                    "transaction_outcome_unknown",
                }
            raise
        finally:
            with self._lock:
                self._operation_active = None
                if self._frozen:
                    self._clear_content()
            if self._frozen:
                self._callbacks.close()
                self._currentness.close()

    @property
    def failure_kind(self):
        """Retain the first known callback or delivery failure, not effect evidence."""
        return self._callbacks.failure_kind or self._delivery_failure_kind

    @contextmanager
    def callback_delivery_window(self, *, operation, operation_ordinal):
        """Hold the same local cancellation lock through bounded IPC enqueue."""
        with plugin_runtime_callback_gate(), self._lock:
            pending = self._pending_frame
            if (
                get_ident() != self._owner_thread_id
                or pending is None
                or pending[:2] != (operation, operation_ordinal)
                or type(operation_ordinal) is not int
            ):
                self._poisoned = self._frozen = True
                raise SequentialAgentWorkerHostSessionUnavailable(_UNAVAILABLE)
            current = not self._frozen and not self._cancellation_revoked
            refusal = None
            if current:
                try:
                    self._callbacks._model._clock()
                    self._currentness._require_live_worker(allow_ready=False)
                    # Sealing acknowledges only the worker's own bounded text.
                    # It discloses no stored result and grants no later effect.
                    if operation not in {"seal_base", "seal_transient"}:
                        self._currentness.require_frame_delivery_currentness(pending[2])
                except Exception as error:
                    refusal = error
                    if isinstance(
                        error, (TransactionOutcomeUnknownError, TransactionCommittedCleanupError)
                    ):
                        self._outcome_unknown = True
                    elif isinstance(error, FunctionToolSessionUnavailable) and not isinstance(
                        error, _FunctionToolCurrentnessReadUnavailable
                    ):
                        self._delivery_failure_kind = "binding_or_authority_changed"
                    current = False
            sent = False
            self._delivery_active = (operation, operation_ordinal) if current else None
            try:
                yield current
                sent = current
            except Exception as delivery_error:
                if refusal is not None:
                    raise delivery_error from refusal
                raise
            finally:
                self._delivery_active = None
                self._pending_frame = None
                if sent:
                    if (
                        self._unified is not None
                        and operation in IPC_OPERATIONS
                        and self._callbacks._protocol.pending_operation is not None
                    ):
                        self._unified.acknowledge()
                        self._callbacks._protocol.settle_operation_callback()
                    self._delivered_frames += 1
                else:
                    self._outcome_unknown |= self._callbacks.failure_kind in {
                        "tool_outcome_unknown",
                        "model_outcome_unknown",
                        "approval_outcome_unknown",
                        "transaction_outcome_unknown",
                    }
                    self._poisoned = self._frozen = True
                    self._clear_content()
                    self._callbacks.close()
                    self._currentness.close()

    @contextmanager
    def cancellation_delivery_window(self):
        with self._lock:
            yield None

    def revoke_callbacks_for_cancellation(self, *, active_computer_operation_id=None):
        """Local fence only, invoked after a successful durable cancellation CAS."""
        if active_computer_operation_id is not None and self._native is None:
            raise SequentialAgentWorkerHostSessionUnavailable(_UNAVAILABLE)
        with self._lock:
            self._cancellation_revoked = self._frozen = True
            if self._lifecycle_snapshot is not None:
                self._lifecycle_snapshot = replace(
                    self._lifecycle_snapshot, cancellation_revoked=True
                )
            self._clear_content()
            if self._native is not None:
                self._native.revoke_for_cancellation(
                    active_computer_operation_id=active_computer_operation_id
                )
        self._currentness.close()
        self._callbacks.close()

    def cancellation_freeze_proof(self):
        with self._lock:
            if not self._cancellation_revoked or self._operation_active is not None:
                return None
            if self._freeze_proof is None:
                self._freeze_proof = _create_host_callbacks_freeze_proof(host_session=self)
            return self._freeze_proof

    def freeze_callbacks(self):
        with self._lock:
            if get_ident() != self._owner_thread_id or self._operation_active is not None:
                raise SequentialAgentWorkerHostSessionUnavailable(_UNAVAILABLE)
            if self._pending_frame is not None:
                self._discard_pending_after_worker_loss()
            self._frozen = True
            if self._native is not None:
                self._native.freeze()
            self._callbacks.close()
            self._currentness.close()
            self._clear_content()
            if self._freeze_proof is None:
                self._freeze_proof = _create_host_callbacks_freeze_proof(host_session=self)
            return self._freeze_proof

    def _discard_pending_after_worker_loss(self):
        worker = self._currentness._worker
        try:
            evidence = _require_agent_run_sequential_worker_termination_evidence(
                worker, worker.termination_evidence
            )
        except TypeError, ValueError:
            raise SequentialAgentWorkerHostSessionUnavailable(_UNAVAILABLE) from None
        if (evidence.run_id, evidence.session_id, evidence.worker_generation_id) != (
            self._run.id,
            self._session_id,
            self._worker_generation_id,
        ):
            raise SequentialAgentWorkerHostSessionUnavailable(_UNAVAILABLE)
        try:
            with function_tool_lifecycle_readback(
                model=self._callbacks._model, journal=self._callbacks._executor._journal
            ) as phase:
                if self._callbacks._model._completed_prefix(phase) != self._pending_frame[2]:
                    self._outcome_unknown = True
        except Exception:
            self._outcome_unknown = True
        self._pending_frame = None
        self._poisoned = True

    def freeze(self):
        """Provide the terminalizer a frozen, acknowledged Move prefix."""
        self.freeze_callbacks()
        with self._lock:
            if self._lifecycle_snapshot is None:
                try:
                    retained = None if self._native is None else self._native.freeze()
                    self._lifecycle_snapshot = freeze_function_tool_lifecycle(
                        model=self._callbacks._model,
                        journal=self._callbacks._executor._journal,
                        poisoned=self._poisoned or retained is not None and retained.poisoned,
                        outcome_unknown=self._outcome_unknown
                        or retained is not None
                        and retained.outcome_unknown,
                        cancellation_revoked=self._cancellation_revoked,
                        retained=() if retained is None else retained.records,
                    )
                except Exception:
                    self._outcome_unknown = True
                    raise
                self._outcome_unknown |= self._lifecycle_snapshot.outcome_unknown
            return self._lifecycle_snapshot

    def relevant_effect_outcomes_are_known(self):
        with self._lock:
            return self._operation_active is None and not self._outcome_unknown

    def prior_effect_or_commit_uncertainty_recorded(self):
        with self._lock:
            return self._outcome_unknown

    def terminal_cancellation_requested(self, terminal):
        if terminal is None:
            return False
        if terminal.reason_code == "cancellation_requested":
            return True
        if (
            terminal.state == "outcome_unknown"
            and self.prior_effect_or_commit_uncertainty_recorded()
        ):
            # A frozen uncertain callback stops terminalization before its writer
            # reads the turn. Only the revocation writer can act on a stored request.
            with suppress(Exception):
                return self._currentness._turn_cancellation_requested()
        return False

    def _clear_content(self):
        if self._unified is not None:
            self._unified.close()
        self._memory_text, self._memory_move = (), None
        self._base_text = self._original_input = None
        self._transient_text.clear()
        self._settled_context.clear()
        self._skill_resources = None
        self._deferred_model = None
        self._deferred_computer = None

    def __repr__(self):
        return "<private function-tool worker host session>"

    def __copy__(self):
        raise TypeError("function_tool_host_is_identity_only")

    def __deepcopy__(self, memo):
        raise TypeError("function_tool_host_is_identity_only")

    def __reduce_ex__(self, protocol):
        raise TypeError("function_tool_host_is_nonserializable")
