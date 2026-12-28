"""Private tool-aware model effect, invoked only inside a current model Move.

The Move owner records and confirms settlement before publishing this value.
No generic invocation path, worker, or provider receives this custody object.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import replace
from pathlib import Path
from types import FunctionType
from typing import Any
from uuid import uuid4

from branespace.app.services.agents.debugging.capture import publish_model_input
from branespace.app.services.agents.debugging.values import capture_model_input
from branespace.app.services.agents.runs.core.model_child import validate_model_result
from branespace.app.services.agents.runs.function_tools.execution.persistence import (
    RunStorage,
    RunStoragePhase,
)
from branespace.app.services.agents.runs.sequential.callbacks.model.contracts import (
    SequentialAgentModelCallbackIdentity,
    SequentialAgentModelCallbackUnavailable,
    SequentialAgentResolvedModelLayout,
    SequentialBoundModelSessionCustody,
)
from branespace.app.services.agents.runs.sequential.execution.lifecycle.lifecycle_types import (
    SequentialMoveOutcomeUnknown,
)
from branespace.app.services.agents.tools.authority.admission import (
    FunctionToolAdmissionError,
    FunctionToolRunAdmission,
)
from branespace.app.services.agents.tools.execution.artifact_custody import (
    RunArtifactCustody,
    RunArtifactCustodyUnavailable,
)
from branespace.app.services.agents.tools.execution.custody import RunToolCustody
from branespace.app.services.agents.tools.preparation.model import (
    FunctionToolModelUnavailable,
    PreparedFunctionToolModel,
)
from branespace.app.services.agents.tools.preparation.profile import PreparedFunctionToolProfile
from branespace.app.services.governance.capabilities.invocation_envelopes.dtos import (
    CapabilityInvocationEnvelopePreparationResult,
)
from branespace.app.services.governance.capabilities.invocation_preflights import (
    CAPABILITY_INVOCATION_COMMAND,
)
from branespace.app.services.governance.capabilities.invocations.diagnostics import (
    report_invocation_failure,
)
from branespace.app.services.governance.capabilities.invocations.dtos import (
    CapabilityProviderInvocationResult,
)
from branespace.app.services.governance.capabilities.invocations.queries import (
    _invoke_provider_handler_membrane,
)
from branespace.app.services.models.context.provider import ContextAuthorityDenied
from branespace.app.services.models.inference.invocation_events import ModelInvocationEventContext
from branespace.kernel.domain.agents.presets.sequential_composition_presets import (
    SequentialAgentRunFunctionToolPresetDocument,
)
from branespace.kernel.domain.agents.runs.capability_invocation_traces import (
    CAPABILITY_INVOCATION_SUCCEEDED_REASON,
)
from branespace.kernel.domain.capabilities.capability_invocations import (
    CapabilityInvocationRequestEnvelope,
)
from branespace.kernel.domain.extensions.runtime import Move
from branespace.kernel.domain.models.model_inference_tools import (
    MODEL_INFER_CONTEXTUAL_TOOLS_REQUEST_SCHEMA_ID,
    MODEL_INFER_CONTEXTUAL_TOOLS_V2_REQUEST_SCHEMA_ID,
    MODEL_INFER_CONTEXTUAL_TOOLS_V3_REQUEST_SCHEMA_ID,
    MODEL_INFER_CONTEXTUAL_TOOLS_V4_REQUEST_SCHEMA_ID,
    MODEL_INFER_TOOLS_REQUEST_SCHEMA_ID,
    ContextualModelInferenceToolsRequest,
    ContextualModelInferenceToolsRequestV2,
    ContextualModelInferenceToolsRequestV3,
    ContextualModelInferenceToolsRequestV4,
    ModelInferenceToolsRequest,
    ModelInferenceToolsResponse,
    ModelInferenceUnifiedToolsResponse,
    unified_tool_definition_set_digest,
)
from branespace.kernel.domain.models.model_invocations import MODEL_RESPONSE_CONTRACT_INVALID_REASON
from branespace.kernel.domain.substrate.native_stats import AgentRunStatsScope
from branespace.kernel.domain.substrate.storage import CoreHistoryAdmission
from branespace.kernel.domain.tools.agent.authority.scopes import (
    CONTEXTUAL_FUNCTION_TOOLS_PROFILE,
    FUNCTION_TOOLS_PROFILE,
    INSTRUCTION_CONTEXT_FUNCTION_TOOLS_PROFILE,
    OPTIONAL_CONTEXT_FUNCTION_TOOLS_PROFILE,
    UNIFIED_FUNCTION_TOOLS_PROFILE,
    function_tool_profile_accepts_artifacts,
)
from branespace.kernel.domain.tools.agent.execution.worker_values import ToolTranscriptHandle
from branespace.kernel.ports.substrate.secrets import SecretVault
from branespace.kernel.ports.substrate.transactions import (
    ScopedTransactionManager,
    TransactionOutcomeUnknownError,
)
from branespace.kernel.ports.tools.currentness import FunctionToolCurrentnessFacts

__all__: tuple[str, ...] = ()


class _BoundFunctionToolModel:
    """Exact host composition. The mandatory session proves outer egress and worker custody."""

    def __init__(
        self,
        *,
        home: Path,
        plugin_source_roots: tuple[Path, ...],
        document: SequentialAgentRunFunctionToolPresetDocument,
        prepared: PreparedFunctionToolModel,
        admission: FunctionToolRunAdmission,
        custody: RunToolCustody,
        identity: SequentialAgentModelCallbackIdentity,
        session: SequentialBoundModelSessionCustody,
        connection: Any = None,
        transactions: ScopedTransactionManager | None = None,
        storage: RunStorage,
        expected_history: CoreHistoryAdmission | None = None,
        vault: SecretVault | None = None,
        artifact_inputs: tuple[Mapping[str, Any], ...] = (),
        artifact_custody: RunArtifactCustody | None = None,
        configured_profile: PreparedFunctionToolProfile | None = None,
        model_input_capture=None,
        capture_profile=None,
        conversation_source=None,
        context_activity=None,
    ):
        if (
            type(document) is not SequentialAgentRunFunctionToolPresetDocument
            or type(prepared) is not PreparedFunctionToolModel
            or type(admission) is not FunctionToolRunAdmission
            or type(custody) is not RunToolCustody
            or type(identity) is not SequentialAgentModelCallbackIdentity
            or type(artifact_inputs) is not tuple
            or not callable(getattr(session, "model_effect_currentness", None))
            or not callable(getattr(session, "require_callback_delegation_revision", None))
        ):
            raise ValueError("function_tool_model_binding_invalid")
        binding = admission.require_model_session(
            connection=connection,
            transactions=transactions,
            storage=storage,
            expected_history=expected_history,
            binding_digest=identity.binding_digest,
            job_id=identity.job_id,
            run_id=identity.run_id,
            worker_generation=identity.worker_generation_id,
        )
        self._storage, self._history = storage, expected_history
        self._storage_provider = None
        publication = prepared.generation._publication_metadata
        if (
            document.execution_profile
            not in {
                FUNCTION_TOOLS_PROFILE,
                CONTEXTUAL_FUNCTION_TOOLS_PROFILE,
                OPTIONAL_CONTEXT_FUNCTION_TOOLS_PROFILE,
                INSTRUCTION_CONTEXT_FUNCTION_TOOLS_PROFILE,
                UNIFIED_FUNCTION_TOOLS_PROFILE,
            }
            or identity.command_origin not in {"local.cli", "local.http", "remote.channel"}
            or publication is None
            or publication.home != home
            or (publication.cursor.store_id, publication.cursor.history_id)
            != (expected_history.identity.store_id, expected_history.history_id)
        ):
            raise ValueError("function_tool_model_storage_lane_unavailable")
        transactions = None
        self._storage_provider = publication.storage_provider
        value = binding.payload
        for key in (
            "execution_profile",
            "agent_provider_id",
            "agent_provider_plugin_id",
            "model_provider_id",
            "model_provider_plugin_id",
            "model_id",
            "memory_mode",
        ):
            selected = getattr(document, key)
            if getattr(identity, key) != value[key] or selected != value[key]:
                raise ValueError("function_tool_model_binding_invalid")
        if (
            prepared.authority_scope != admission.model_scope
            or identity.model_authority_scope_schema_id != admission.model_scope.schema_id
            or identity.model_authority_scope_digest != admission.model_scope.digest
            or prepared.provider_activation.manifest_digest != value["model_manifest_digest"]
            or prepared.provider_activation.runtime_artifact_revision
            != value["model_runtime_artifact_revision"]
            or prepared.provider_contract.contract_id != value["model_contract_id"]
            or prepared.provider_contract.contract_digest != value["model_contract_digest"]
        ):
            raise ValueError("function_tool_model_binding_invalid")
        prepared.authority_scope.require_binding_set(document.function_tool_bindings)
        custody.require_run_binding(
            run_id=identity.run_id,
            worker_generation=identity.worker_generation_id,
            bindings=document.function_tool_bindings,
            model_scope=admission.model_scope,
        )
        self.home, self.roots, self.document = home, plugin_source_roots, document
        self.prepared, self.admission, self.custody = prepared, admission, custody
        self._configured_profile = configured_profile
        self._conversation_source = conversation_source
        self._pending_context = None
        self._retained_tools = None
        if conversation_source is not None and context_activity is not None:
            self._conversation_source = replace(
                conversation_source,
                context_owner=replace(
                    conversation_source.context_owner,
                    progress_sink=context_activity.emit,
                ),
            )
        self._model_input_capture, self._capture_profile = model_input_capture, capture_profile
        if configured_profile is not None:
            self._require_configured_model_identity()
            self.prepared._require_loaded_route(self.document, metadata_only=True)
        self.identity, self.session, self.transactions, self.vault = (
            identity,
            session,
            transactions,
            vault,
        )
        self.app_run = None
        self.unified_custody = None
        if not function_tool_profile_accepts_artifacts(
            document.execution_profile, bool(artifact_inputs)
        ):
            raise ValueError("function_tool_model_artifacts_invalid")
        self.request_type, self.request_schema_id, self.request_version = {
            FUNCTION_TOOLS_PROFILE: (
                ModelInferenceToolsRequest,
                MODEL_INFER_TOOLS_REQUEST_SCHEMA_ID,
                1,
            ),
            CONTEXTUAL_FUNCTION_TOOLS_PROFILE: (
                ContextualModelInferenceToolsRequest,
                MODEL_INFER_CONTEXTUAL_TOOLS_REQUEST_SCHEMA_ID,
                1,
            ),
            OPTIONAL_CONTEXT_FUNCTION_TOOLS_PROFILE: (
                ContextualModelInferenceToolsRequestV2,
                MODEL_INFER_CONTEXTUAL_TOOLS_V2_REQUEST_SCHEMA_ID,
                2,
            ),
            INSTRUCTION_CONTEXT_FUNCTION_TOOLS_PROFILE: (
                ContextualModelInferenceToolsRequestV3,
                MODEL_INFER_CONTEXTUAL_TOOLS_V3_REQUEST_SCHEMA_ID,
                3,
            ),
            UNIFIED_FUNCTION_TOOLS_PROFILE: (
                ContextualModelInferenceToolsRequestV4,
                MODEL_INFER_CONTEXTUAL_TOOLS_V4_REQUEST_SCHEMA_ID,
                4,
            ),
        }[document.execution_profile]
        # Validate and freeze accepted artifact blocks before retaining them. The
        # outer session must independently prove exact artifact custody and egress.
        self.artifacts = tuple(
            self.request(
                ("validation",),
                artifact_inputs,
                {},
                (),
                instructions="validation" if self.request_version in (3, 4) else None,
            ).payload["input"][1:]
        )
        self._connection = connection
        self.artifact_custody = None
        if artifact_custody is not None:
            self.bind_artifact_custody(artifact_custody)

    def bind_artifact_custody(self, custody: RunArtifactCustody) -> None:
        """Compose optional exact acquisition without changing initial attachment facts."""
        if (
            type(custody) is not RunArtifactCustody
            or self.artifact_custody is not None
            or self.document.execution_profile
            not in {
                OPTIONAL_CONTEXT_FUNCTION_TOOLS_PROFILE,
                INSTRUCTION_CONTEXT_FUNCTION_TOOLS_PROFILE,
                UNIFIED_FUNCTION_TOOLS_PROFILE,
            }
        ):
            raise ValueError("function_tool_model_acquisition_unavailable")
        custody.require_model_binding(
            connection=self._connection,
            transactions=None,
            home=self.home,
            identity=self.identity,
            model_scope=self.admission.model_scope,
            initial_artifacts=self.artifacts,
            storage=self._storage,
            expected_history=self._history,
        )
        self.artifact_custody = custody

    def context(self) -> ModelInvocationEventContext:
        scope = self.admission.model_scope.payload
        return ModelInvocationEventContext(
            invocation_id=str(uuid4()),
            command_name=CAPABILITY_INVOCATION_COMMAND,
            command_origin=self.identity.command_origin,
            caller_plugin_id=self.identity.agent_provider_plugin_id,
            capability_name="model.infer",
            selected_provider_id=self.identity.model_provider_id,
            selected_provider_plugin_id=self.identity.model_provider_plugin_id,
            selected_model_id=self.identity.model_id,
            request_schema_id=self.request_schema_id,
            provider_class=scope["provider"]["provider_class"],
            data_egress_class=scope["data_egress"]["class"],
            connection_type_id=scope["connection"]["connection_type_id"],
            authority_scope_schema_id=self.admission.model_scope.schema_id,
            authority_scope_digest=self.admission.model_scope.digest,
        )

    def require_current(self, phase: RunStoragePhase, move: Move | None = None) -> None:
        self._storage.require_phase(phase)
        scope = phase.scope
        if self._configured_profile is None:
            self.prepared.require_current(
                home=self.home,
                plugin_source_roots=self.roots,
                mounted_runtime=self.prepared.mounted_runtime,
                document=self.document,
            )
        else:
            # The exact Profile owns immutable model metadata and observes its
            # committed dependencies. Re-running provider options here would
            # hold the writer during plugin work without adding authority.
            try:
                # This block compares host-owned route facts only. The later
                # admission separately brackets real participant callbacks.
                with self._configured_profile._configuration_in_storage(
                    phase.session,
                    scope=phase.scope,
                ):
                    self._require_configured_model_identity()
                    self.prepared._require_loaded_route(self.document, session=phase.session)
            except Exception:
                raise FunctionToolModelUnavailable("function_tool_model_stale") from None
        if self.app_run is not None:
            self.app_run.require_current(phase.session)
        self.admission.require_model_release(
            phase=phase,
            scope=scope,
            source_binding_digests=self.custody.result_source_binding_digests(),
        )
        if move is not None:
            reason = self.session.model_effect_currentness(
                run_id=self.identity.run_id,
                move_id=move.id,
                callback_ordinal=move.sequence,
                binding_digest=self.identity.binding_digest,
                worker_generation_id=self.identity.worker_generation_id,
                phase=phase,
            )
            if reason == "outcome_unknown":
                raise SequentialMoveOutcomeUnknown("function_tool_model_currentness_unknown")
            if reason is not None:
                raise SequentialAgentModelCallbackUnavailable(
                    reason
                    if reason in {"cancelled", "authority_denied", "binding_changed", "unavailable"}
                    else "unavailable"
                )

    def _require_configured_model_identity(self):
        profile = self._configured_profile
        if (
            type(profile) is not PreparedFunctionToolProfile
            or profile.agent.model is not self.prepared
            or profile.record.document is not self.document
            or profile.home != self.home
            or profile.source_roots != self.roots
            or profile.mounted_runtime is not self.prepared.mounted_runtime
        ):
            raise ValueError("function_tool_model_profile_mismatch")

    def _require_closed_currentness(
        self,
        *,
        moves,
        parents,
        model_policy,
        model_round_ordinal,
        read_steering_inputs=False,
        context_request=None,
        provider_entry=False,
    ) -> FunctionToolCurrentnessFacts:
        self._require_configured_model_identity()
        self.prepared._require_loaded_route(self.document, metadata_only=True)
        self.session._affinity(
            self.identity.run_id, self.identity.binding_digest, self.identity.worker_generation_id
        )
        facts = self.session.require_closed_model_currentness(
            admission=self.admission,
            moves=moves,
            parents=parents,
            model_policy=model_policy,
            model_round_ordinal=model_round_ordinal,
            sources=self.custody.result_source_binding_digests(),
            read_steering_inputs=read_steering_inputs,
            context_request=context_request,
            provider_entry=provider_entry,
        )
        self._require_configured_model_identity()
        self.prepared._require_loaded_route(self.document, metadata_only=True)
        self.session._affinity(
            self.identity.run_id, self.identity.binding_digest, self.identity.worker_generation_id
        )
        return facts

    def _require_current_boundary(
        self,
        *,
        move,
        require_move,
        require_closed_current,
        artifacts,
        read_steering_inputs=False,
        context_request=None,
        provider_entry=False,
    ):
        return self._require_closed_current_boundary(
            move=move,
            require_move=require_move,
            require_closed_current=require_closed_current,
            artifacts=artifacts,
            read_steering_inputs=read_steering_inputs,
            context_request=context_request,
            provider_entry=provider_entry,
        )

    def _require_generic_current_boundary(
        self, *, move, require_move, require_closed_current, artifacts, read_steering_inputs=False
    ):
        with self._storage.read("model_authority_current") as phase:
            require_move(phase, move)
            self.require_current(phase, move)
            if self.artifact_custody is not None and artifacts is not None:
                try:
                    self.artifact_custody.require_model_inputs_current(
                        phase=phase,
                        scope=phase.scope,
                        artifacts=artifacts,
                    )
                except RunArtifactCustodyUnavailable:
                    raise SequentialAgentModelCallbackUnavailable("authority_denied") from None

    def _require_closed_current_boundary(
        self,
        *,
        move,
        require_move,
        require_closed_current,
        artifacts,
        read_steering_inputs=False,
        context_request=None,
        provider_entry=False,
    ):
        """Share current raw facts while preserving participant callback boundaries."""
        from branespace.app.services.agents.runs.function_tools.execution.currentness import (
            FunctionToolRunCurrentness,
        )

        profile = self._configured_profile
        if (
            profile is None
            or profile._configuration is None
            or type(self.session) is not FunctionToolRunCurrentness
            or self.session._turn is None
        ):
            return self._require_generic_current_boundary(
                move=move,
                require_move=require_move,
                require_closed_current=require_closed_current,
                artifacts=artifacts,
                read_steering_inputs=read_steering_inputs,
            )
        # Empty local membership releases no artifact bytes or provenance.
        # Recheck it at every boundary; acquired/disclosed inputs still use
        # their full authority path. Model/Run checks below remain mandatory.
        if (
            self.artifact_custody is not None
            and artifacts is not None
            and (artifacts or self.artifact_custody.has_model_inputs)
        ):
            with self._storage.read("model_artifact_currentness") as phase:
                try:
                    self.artifact_custody.require_model_inputs_current(
                        phase=phase,
                        scope=phase.scope,
                        artifacts=artifacts,
                    )
                except RunArtifactCustodyUnavailable:
                    raise SequentialAgentModelCallbackUnavailable("authority_denied") from None
        if context_request is not None:
            return require_closed_current(
                context_request=context_request,
                provider_entry=provider_entry,
            ).context
        if read_steering_inputs:
            return require_closed_current(read_steering_inputs=True, provider_entry=provider_entry)
        require_closed_current(provider_entry=provider_entry)

    @property
    def history_text(self):
        if self._conversation_source is None:
            return ()
        from branespace.app.services.models.context.agent_layout import history_reference

        return (history_reference(self._conversation_source),)

    def request(
        self, texts, artifacts, generation, exchange, *, text_composition=None, instructions=None
    ):
        # None is structural input preflight, before any transcript release.
        # Actual provider requests always supply the custody-released sequence.
        if text_composition == "ordered_text.v1":
            texts = ("\n\n".join(texts),)
        elif text_composition is not None:
            raise ValueError("function_tool_model_composition_invalid")
        if self.request_version not in (3, 4) and instructions is not None:
            raise ValueError("function_tool_model_instructions_invalid")
        payload = {
            "schema_version": self.request_version,
            **({"instructions": instructions} if self.request_version in (3, 4) else {}),
            "input": [*({"type": "text", "text": text} for text in texts), *artifacts],
            "generation": generation,
            "model": {"requested_model_id": self.identity.model_id},
            "metadata": {},
            "tool_definitions": [
                binding.definition.payload
                for binding in self.document.function_tool_bindings.bindings
            ],
            "tool_definition_set_digest": self.admission.model_scope.payload["tool_context"][
                "tool_definition_set_digest"
            ],
            "tool_exchange": [] if exchange is None else list(exchange),
        }
        if self.request_version == 4:
            unified = self.unified_custody
            if unified is None:
                # Constructor-only artifact validation precedes callback composition.
                # invoke_in_move refuses to call a provider until custody is sealed.
                payload["tool_definition_set_digest"] = unified_tool_definition_set_digest(
                    self.document.function_tool_bindings.digest,
                    self.identity.binding_digest,
                    payload["tool_definitions"],
                )
            else:
                payload.update(
                    tool_definitions=unified.definitions,
                    tool_definition_set_digest=unified.digest,
                    tool_exchange=() if exchange is None else unified.merge(exchange),
                )
        return self.request_type(payload)

    def model_steering_pending(self, phase: RunStoragePhase) -> bool:
        """Observe the local queue inside model claim, without another lease."""
        if self.identity.command_origin not in {"local.cli", "local.http"}:
            return False
        from branespace.app.services.agents.sessions.lifecycle.personal_storage import (
            require_personal_scope,
        )

        from .model_claim_inputs import current_claim_inputs

        phase.require()
        inputs = current_claim_inputs(phase)
        if inputs is not None:
            return inputs.steering(self)
        principal = require_personal_scope(phase.session)
        store = phase.session.personal_inputs.bound(principal, phase.scope)
        turn = store.turn_for_run(self.identity.run_id)
        return turn is not None and any(
            item.mode == "steer"
            and item.target_turn_id == turn.turn_id
            and item.state in {"pending", "applied"}
            for item in store.list(turn.conversation_id)
        )

    def invoke_in_move(
        self,
        *,
        move: Move,
        context: ModelInvocationEventContext,
        layout: SequentialAgentResolvedModelLayout,
        generation: Mapping[str, Any],
        transcript: ToolTranscriptHandle,
        ordinal: int,
        now: str,
        deadline: str,
        require_move: Callable[[RunStoragePhase, Move], None],
        require_closed_current: Callable[..., FunctionToolCurrentnessFacts],
        steering_pending: bool,
    ) -> tuple[CapabilityProviderInvocationResult, ModelInferenceToolsResponse | None, str | None]:
        artifacts = None
        if self.request_version == 4 and self.unified_custody is None:
            raise SequentialAgentModelCallbackUnavailable("unified_tool_custody_unavailable")

        def current(*, read_steering_inputs=False, context_request=None, provider_entry=False):
            return self._require_current_boundary(
                move=move,
                require_move=require_move,
                require_closed_current=require_closed_current,
                artifacts=artifacts,
                read_steering_inputs=read_steering_inputs,
                context_request=context_request,
                provider_entry=provider_entry,
            )

        artifacts = self.artifacts
        if self.artifact_custody is not None and (
            artifacts or self.artifact_custody.has_model_inputs
        ):
            with self._storage.write("model_artifact_inputs") as phase:
                scope = phase.scope
                require_move(phase, move)
                self.require_current(phase, move)
                try:
                    artifacts = self.artifact_custody.materialize_for_model(
                        phase=phase, scope=scope
                    )
                except RunArtifactCustodyUnavailable:
                    raise SequentialAgentModelCallbackUnavailable("authority_denied") from None
        from branespace.app.services.agents.sessions.inputs.service import PendingInputs

        # Local steering belongs to its controlling surface. A paired remote
        # Run retains route authority and cannot acquire that local queue.
        local_steering = self.identity.command_origin in {"local.cli", "local.http"}
        # Claim observed steering. Transcript materialization below is host-only;
        # a steering write or provider disclosure retains its own fresh checks.
        exchange = self.custody.release_for_model(
            transcript,
            model_scope=self.admission.model_scope,
            source_scopes=self.admission.agent_use_scopes,
            model_call_ordinal=ordinal,
            now=now,
            deadline=deadline,
        )
        if local_steering:
            from branespace.app.services.agents.sessions.lifecycle.personal_storage import (
                require_personal_scope,
            )
            from branespace.app.services.agents.sessions.personal.storage import (
                PersonalExecutionStorage,
            )

            if not steering_pending:
                updates = ()
            else:
                inputs = PendingInputs(
                    self.home,
                    execution=PersonalExecutionStorage(self._storage_provider),
                )
                with self._storage.write("model_steering_inputs") as phase:
                    scope = phase.scope
                    require_move(phase, move)
                    self.require_current(phase, move)
                    principal = require_personal_scope(phase.session)
                    updates = inputs.model_updates_in_current_transaction(
                        store=phase.session.personal_inputs.bound(principal, scope),
                        content=phase.session.structured_content,
                        run_id=self.identity.run_id,
                        invocation_id=context.invocation_id,
                    )
        else:
            updates = ()
        request = self.request(
            (*layout.text_inputs, *updates),
            artifacts,
            generation,
            exchange,
            text_composition=layout.text_composition,
            instructions="\n\n".join(layout.instruction_texts)
            if layout.instruction_texts
            else None,
        )
        envelope = CapabilityInvocationRequestEnvelope(
            invocation_id=context.invocation_id,
            command_name=context.command_name,
            command_origin=context.command_origin,
            caller_plugin_id=context.caller_plugin_id,
            capability_name="model.infer",
            requested_provider_id=context.selected_provider_id,
            selected_provider_id=context.selected_provider_id,
            selected_provider_plugin_id=context.selected_provider_plugin_id,
            selected_capability_name="model.infer",
            selected_risk_class="high",
            payload=request.payload,
        )
        preparation = CapabilityInvocationEnvelopePreparationResult(
            app_home=self.home,
            command_name=envelope.command_name,
            command_origin=envelope.command_origin,
            command_allowed=True,
            command_reason="bound function-tool model origin admitted",
            caller_plugin_id=envelope.caller_plugin_id,
            capability_name="model.infer",
            requested_provider_id=envelope.requested_provider_id,
            preparation_state="ready",
            preparation_reason="exact function-tool model authority matched",
            payload_error=None,
            preflight=None,
            request_envelope=envelope,
        )

        native = context_journal = validate_connection = None
        if (
            self._conversation_source is not None
            and self._conversation_source.context_owner is not None
        ):
            from branespace.app.services.models.context.agent_layout import AgentContextLayout
            from branespace.app.services.models.context.composition import (
                prepare_conversation_request,
            )
            from branespace.kernel.domain.model_context.compaction import CompactionOutcomeUnknown

            if self._conversation_source is None:
                raise SequentialAgentModelCallbackUnavailable("unavailable")
            from branespace.app.services.models.context.tool_retention import RetainedToolContext

            if self._retained_tools is None:
                self._retained_tools = RetainedToolContext(
                    self._conversation_source.context_owner,
                    self.identity.run_id,
                )

            def retain_sources(require_authority):
                exchange = request.payload["tool_exchange"]
                if self.app_run:
                    exchange = self.app_run.for_retention(exchange)
                return self._retained_tools.units(
                    (*context_layout.settled_exchange(), *exchange),
                    disclosure_move_id=move.id,
                    disclosure_invocation_id=context.invocation_id,
                    require_authority=require_authority,
                )

            context_layout = AgentContextLayout.capture(
                restore_exchange=(
                    lambda retained: self.app_run.restore_live_exchange(
                        request.payload["tool_exchange"], retained
                    )
                )
                if self.app_run
                else None,
                source=self._conversation_source,
                layout=layout,
                updates=updates,
                build_request=lambda texts: self.request(
                    texts,
                    artifacts,
                    generation,
                    exchange,
                    text_composition=layout.text_composition,
                    instructions="\n\n".join(layout.instruction_texts)
                    if layout.instruction_texts
                    else None,
                ),
            )
            try:
                native, context_journal, validate_connection = prepare_conversation_request(
                    layout=context_layout,
                    home=self.home,
                    roots=self.roots,
                    runtime=self.prepared.generation,
                    request=envelope,
                    model_scope=self.admission.model_scope,
                    require_model_current=current,
                    read_model_context_current=(
                        (lambda request: current(context_request=request))
                        if context_layout.owner.storage_provider is self._storage.provider
                        else None
                    ),
                    read_model_context_dispatch=(
                        (lambda request: current(context_request=request, provider_entry=True))
                        if context_layout.owner.storage_provider is self._storage.provider
                        else None
                    ),
                    vault=self.vault,
                    retain_sources=retain_sources,
                    usage_scope=AgentRunStatsScope(
                        self.identity.invocation_id, self.identity.job_id, self.identity.run_id
                    ),
                )
            except CompactionOutcomeUnknown:
                raise SequentialMoveOutcomeUnknown("context_compaction_outcome_unknown") from None
            request = self.request_type(native.payload)
            envelope = replace(envelope, payload=request.payload)
            preparation = replace(preparation, request_envelope=envelope)

        fence_unknown = False

        def pre_handler():
            nonlocal fence_unknown
            pending = capture_model_input(
                self._model_input_capture,
                profile=self._capture_profile,
                identity=self.identity,
                move=move,
                request=request.payload,
                layout=layout,
                request_schema_id=self.request_schema_id,
                model_contract_id=self.prepared.provider_contract.contract_id,
                model_contract_digest=self.prepared.provider_contract.contract_digest,
            )
            try:
                # The admission cut follows all host callbacks, including the
                # separately opted-in passive input observer.
                if authority_guard(provider_entry=True) is not True:
                    return "authority_denied"
            except SequentialMoveOutcomeUnknown, TransactionOutcomeUnknownError:
                # The shared membrane sanitizes pre-handler exceptions. Retain
                # uncertainty separately so it cannot become a known denial.
                fence_unknown = True
                raise
            publish_model_input(pending)
            return None

        def authority_guard(*, provider_entry=False):
            try:
                if native is not None:
                    # Entry resolves role participants. Each later request or
                    # credential disclosure owns a fresh combined authority read.
                    if provider_entry:
                        native.require_dispatch()
                    else:
                        native.require_release()
                else:
                    current()
            except ContextAuthorityDenied:
                return False
            except FunctionToolAdmissionError as error:
                if error.args not in (
                    ("tool_scoped_grant_required",),
                    ("tool_scoped_grant_invalid",),
                ):
                    raise
                return False
            except SequentialAgentModelCallbackUnavailable as error:
                if error.reason_code not in {"authority_denied", "binding_changed"}:
                    raise
                return False
            return True

        try:
            raw = _invoke_provider_handler_membrane(
                preparation=preparation,
                request_envelope=envelope,
                handler_ref=self.prepared.handler,
                plugin_source_roots=self.roots,
                vault=self.vault,
                storage_provider=self._storage_provider,
                operation_binding_context=self.prepared.binding_context,
                enforce_bound_connection_type=True,
                bound_connection_type_id=context.connection_type_id,
                provider_exception_is_outcome_unknown=True,
                pre_handler_check=pre_handler,
                operation_authority_guard=authority_guard,
                native_model_request=None if native is None else native.native_request,
                model_reasoning_effort=(
                    self._configured_profile.reasoning_effort
                    if self._configured_profile is not None
                    else None
                ),
                connection_record_validator=(
                    validate_connection
                    if native is None
                    else native.connection_validator(authority_guard, fallback=validate_connection)
                ),
            )
        except BaseException:
            report_invocation_failure(
                invocation_id=context.invocation_id,
                phase="model_membrane",
                outcome="outcome_unknown",
            )
            raise SequentialMoveOutcomeUnknown("function_tool_model_outcome_unknown") from None
        if (
            fence_unknown
            or type(raw) is not CapabilityProviderInvocationResult
            or raw.invocation_state == "outcome_unknown"
        ):
            report_invocation_failure(
                invocation_id=context.invocation_id,
                phase="model_authority" if fence_unknown else "model_membrane",
                outcome="outcome_unknown",
            )
            raise SequentialMoveOutcomeUnknown("function_tool_model_outcome_unknown")
        if raw.invocation_state in {"unavailable", "admission_denied"}:
            report_invocation_failure(
                invocation_id=context.invocation_id,
                phase="model_authority",
                outcome=raw.invocation_state,
            )
            raise SequentialAgentModelCallbackUnavailable(
                "authority_denied" if raw.invocation_state == "admission_denied" else "unavailable"
            )
        try:
            classified = _classify_model_response(
                raw,
                response_type=ModelInferenceUnifiedToolsResponse
                if self.request_version == 4
                else ModelInferenceToolsResponse,
            )
        except BaseException:
            report_invocation_failure(
                invocation_id=context.invocation_id,
                phase="model_response",
                outcome="outcome_unknown",
            )
            raise SequentialMoveOutcomeUnknown("function_tool_model_outcome_unknown") from None
        if classified[0].invocation_state != "succeeded":
            report_invocation_failure(
                invocation_id=context.invocation_id,
                phase="model_response",
                outcome=classified[0].invocation_state,
                code=classified[0].provider_error_reason,
            )
        if native is not None:
            self._pending_context = (context.invocation_id, native, context_journal)
        return classified

    def record_context_use(self, context, *, terminal, phase):
        """Join exact Context lineage to its model settlement's original writer."""
        self._storage.require_phase(phase)
        pending, self._pending_context = self._pending_context, None
        if pending is None:
            return
        invocation_id, native, journal = pending
        if invocation_id != context.invocation_id or journal.provider is not self._storage.provider:
            raise SequentialMoveOutcomeUnknown("context_model_identity_changed")
        if terminal is None or terminal.payload.get("invocation_id") != invocation_id:
            raise SequentialMoveOutcomeUnknown("context_model_terminal_unknown")
        try:
            journal.record_model_use_in_session(
                native, terminal, session=phase.session, scope=phase.scope
            )
        except Exception:
            raise SequentialMoveOutcomeUnknown("context_model_lineage_unknown") from None


def _classify_model_response(raw, *, response_type=ModelInferenceToolsResponse):
    """Only a validated response or a membrane-authored failure proves a known outcome."""
    if raw.invocation_state == "succeeded":
        try:
            response = response_type(raw.response_envelope.data)
        except Exception:
            raw = replace(raw, invocation_state="response_invalid", response_envelope=None)
            result, _ = validate_model_result(raw)
            return result, None, MODEL_RESPONSE_CONTRACT_INVALID_REASON
        return (
            replace(
                raw,
                invocation_reason=CAPABILITY_INVOCATION_SUCCEEDED_REASON,
                provider_error_type=None,
                provider_error_reason=None,
                response_error=None,
            ),
            response,
            None,
        )
    if raw.invocation_state not in {"provider_failed", "response_invalid"}:
        raise SequentialMoveOutcomeUnknown("function_tool_model_outcome_unknown")
    result, reason = validate_model_result(raw)
    return result, None, reason


_MODEL_CLAIM_DISPATCH = tuple(
    (name, value)
    for name, value in vars(_BoundFunctionToolModel).items()
    if type(value) in (FunctionType, staticmethod, classmethod, property)
)
