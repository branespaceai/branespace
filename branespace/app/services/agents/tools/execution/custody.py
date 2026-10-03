"""Host-private ordered tool material. This object is never a worker or provider context."""

from __future__ import annotations

import threading
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any
from uuid import uuid4

from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes
from branespace.kernel.domain.governance.agent_run_policy import (
    HISTORICAL_MAXIMUM_MODEL_ROUNDS,
    AgentRunPolicy,
)
from branespace.kernel.domain.tools.agent.authority.scopes import (
    CONTEXTUAL_FUNCTION_TOOLS_PROFILE,
    CONTEXTUAL_MODEL_TOOLS_SCOPE_ID,
    FUNCTION_TOOLS_PROFILE,
    INSTRUCTION_CONTEXT_FUNCTION_TOOLS_PROFILE,
    INSTRUCTION_CONTEXT_MODEL_TOOLS_SCOPE_ID,
    MODEL_TOOLS_SCOPE_ID,
    OPTIONAL_CONTEXT_FUNCTION_TOOLS_PROFILE,
    OPTIONAL_CONTEXT_MODEL_TOOLS_SCOPE_ID,
    UNIFIED_FUNCTION_TOOLS_PROFILE,
    UNIFIED_MODEL_TOOLS_SCOPE_ID,
    ModelToolsAuthorityScope,
    ToolUseAuthorityScope,
)
from branespace.kernel.domain.tools.agent.declarations.arguments import AgentToolArgumentsSchema
from branespace.kernel.domain.tools.agent.declarations.bindings import (
    SavedToolBinding,
    SavedToolBindingSet,
)
from branespace.kernel.domain.tools.agent.execution.exchange import (
    MALFORMED_PROPOSAL_CODES,
    ModelToolObservationFrame,
    ModelToolResultFrame,
    validate_tool_exchange,
)
from branespace.kernel.domain.tools.agent.execution.worker_values import (
    BoundToolDefinition,
    ToolHandle,
    ToolObservation,
    ToolProposalHandle,
    ToolResultHandle,
    ToolTranscriptHandle,
    ValidatedToolProposal,
)
from branespace.kernel.domain.tools.agent.values.json_values import (
    bounded_json_value,
    tool_value_digest,
)
from branespace.kernel.domain.tools.agent.values.primitives import (
    MAX_PROPOSALS,
    AgentToolContractValidationError,
    require_correlation_id,
    require_digest,
    tool_timestamp,
)


class ToolCustodyError(RuntimeError):
    """Closed invariant failure; raw proposal/result bytes never enter the reason."""


@dataclass(frozen=True, slots=True, repr=False)
class _Proposal:
    binding: SavedToolBinding
    tool: ToolHandle
    model_call_id: str
    source_model_move_id: str
    arguments: Mapping[str, Any]
    commitment: str


@dataclass(frozen=True, slots=True, repr=False)
class _Result:
    binding: SavedToolBinding
    source_move_id: str
    frame: ModelToolResultFrame
    material_digest: str
    response_admission_digest: str | None


class _KnownResultSeal:
    """One host-owned staged result, released only after known settlement commits."""

    __slots__ = ()

    def __copy__(self):
        raise TypeError("tool_known_result_seal_is_identity_only")

    def __deepcopy__(self, memo):
        raise TypeError("tool_known_result_seal_is_identity_only")

    def __reduce__(self):
        raise TypeError("tool_known_result_seal_is_nonserializable")

    def __repr__(self) -> str:
        return "<private staged tool result>"


@dataclass(frozen=True, slots=True, repr=False)
class _StagedKnownResult:
    proposal: ToolProposalHandle
    transcript: tuple[Mapping[str, Any], ...]
    result: _Result | None
    stop_tools: bool
    disabled_binding_digest: str | None


class _ReleaseSeal:
    __slots__ = ("_consumed", "_digest")

    def __init__(self, value: Mapping[str, Any]) -> None:
        self._consumed = False
        self._digest = tool_value_digest("agent.run.tool_result_release.v1", value)

    def consume(self) -> None:
        if self._consumed:
            raise ToolCustodyError("tool_result_release_already_consumed")
        self._consumed = True

    def __reduce__(self):
        raise TypeError("tool_result_release_is_nonserializable")

    def __copy__(self):
        raise TypeError("tool_result_release_is_identity_only")

    def __deepcopy__(self, memo):
        raise TypeError("tool_result_release_is_identity_only")

    def __repr__(self) -> str:
        return "<private tool result release>"


class RunToolCustody:
    """Data custody only. The coordinator separately verifies grants and durable state.

    Every method runs on its creating host thread. Selectors are compared by
    object identity; no serializable value reconstructs one. Public model
    frames leave only through release_for_model, after its caller has obtained
    current model/source authority. No material method is exposed to the Engine.
    """

    def __init__(
        self,
        *,
        bindings: SavedToolBindingSet,
        run_id: str,
        worker_generation: str,
        model_scope: ModelToolsAuthorityScope,
        tool_scopes: tuple[ToolUseAuthorityScope, ...],
        expires_at: str,
        maximum_model_rounds: int = HISTORICAL_MAXIMUM_MODEL_ROUNDS,
    ) -> None:
        self._maximum_model_rounds = AgentRunPolicy(maximum_model_rounds).maximum_model_rounds
        if (
            type(bindings) is not SavedToolBindingSet
            or type(model_scope) is not ModelToolsAuthorityScope
        ):
            raise ToolCustodyError("tool_custody_binding_invalid")
        model_scope.require_binding_set(bindings)
        self._run_id = require_correlation_id(run_id)
        self._worker_generation = require_correlation_id(worker_generation)
        self._creator_thread = threading.get_ident()
        self._bindings = bindings
        self._model_scope = model_scope
        self._expires_at = tool_timestamp(expires_at)
        self._sealed_scopes = {}
        provider = None
        for scope in tool_scopes:
            if type(scope) is not ToolUseAuthorityScope:
                raise ToolCustodyError("tool_custody_binding_invalid")
            matches = [
                item
                for item in bindings.bindings
                if item.digest == scope.payload["saved_profile_tool_binding_digest"]
            ]
            if len(matches) != 1 or matches[0].digest in self._sealed_scopes:
                raise ToolCustodyError("tool_custody_binding_invalid")
            expected = ToolUseAuthorityScope.from_binding_set(
                execution_profile=scope.payload["execution_profile"],
                agent_provider=scope.payload["agent_provider"],
                bindings=bindings,
                binding_id=matches[0].payload["binding_id"],
            )
            expected_model_scope = {
                FUNCTION_TOOLS_PROFILE: MODEL_TOOLS_SCOPE_ID,
                CONTEXTUAL_FUNCTION_TOOLS_PROFILE: CONTEXTUAL_MODEL_TOOLS_SCOPE_ID,
                OPTIONAL_CONTEXT_FUNCTION_TOOLS_PROFILE: OPTIONAL_CONTEXT_MODEL_TOOLS_SCOPE_ID,
                INSTRUCTION_CONTEXT_FUNCTION_TOOLS_PROFILE: INSTRUCTION_CONTEXT_MODEL_TOOLS_SCOPE_ID,
                UNIFIED_FUNCTION_TOOLS_PROFILE: UNIFIED_MODEL_TOOLS_SCOPE_ID,
            }[scope.payload["execution_profile"]]
            if (
                scope.payload != expected.payload
                or model_scope.schema_id != expected_model_scope
                or (provider is not None and provider != scope.payload["agent_provider"])
            ):
                raise ToolCustodyError("tool_custody_binding_invalid")
            provider = scope.payload["agent_provider"]
            self._sealed_scopes[matches[0].digest] = scope
        if len(self._sealed_scopes) != len(bindings.bindings):
            raise ToolCustodyError("tool_custody_binding_invalid")
        self._closed = False
        self._worker_callbacks_attached = False
        self._tools_stopped = False
        self._disabled_bindings: set[str] = set()
        self._proposal_count = 0
        self._disclosure_ordinal = 0
        self._tools = {ToolHandle(): item for item in bindings.bindings}
        self._aliases = {
            item.definition.payload["tool_alias"]: handle for handle, item in self._tools.items()
        }
        self._definitions = [item.definition.payload for item in bindings.bindings]
        self._pending: dict[ToolProposalHandle, _Proposal] = {}
        self._staged_result: tuple[_KnownResultSeal, _StagedKnownResult] | None = None
        self._results: dict[ToolResultHandle, _Result] = {}
        self._transcript: list[Mapping[str, Any]] = []
        self._correlations: set[str] = set()
        self._transcript_handle = ToolTranscriptHandle()

    def __repr__(self) -> str:
        return "<private Run tool custody>"

    def __reduce__(self):
        raise TypeError("tool_custody_is_nonserializable")

    def _check(self) -> None:
        if self._closed or threading.get_ident() != self._creator_thread:
            raise ToolCustodyError("tool_custody_unavailable")

    def worker_definitions(self) -> tuple[BoundToolDefinition, ...]:
        self._check()
        return tuple(
            BoundToolDefinition(handle, binding.definition)
            for handle, binding in self._tools.items()
        )

    def require_run_binding(
        self,
        *,
        run_id: str,
        worker_generation: str,
        bindings: SavedToolBindingSet,
        model_scope: ModelToolsAuthorityScope,
    ) -> None:
        """Reject cross-Run material even when both Runs selected identical tools and model."""
        self._check()
        if (
            (run_id, worker_generation) != (self._run_id, self._worker_generation)
            or type(bindings) is not SavedToolBindingSet
            or type(model_scope) is not ModelToolsAuthorityScope
            or bindings != self._bindings
            or model_scope != self._model_scope
        ):
            raise ToolCustodyError("tool_custody_binding_invalid")

    def transcript_handle(self) -> ToolTranscriptHandle:
        self._check()
        return self._transcript_handle

    def result_source_binding_digests(self) -> tuple[str, ...]:
        """Host-only metadata used to recheck every successful result's source."""
        self._check()
        sources = {item.binding.digest for item in self._results.values()}
        return tuple(item.digest for item in self._bindings.bindings if item.digest in sources)

    def _start_proposal(self, model_call_id: str) -> None:
        self._check()
        require_correlation_id(model_call_id)
        if self._pending or model_call_id in self._correlations:
            raise ToolCustodyError("tool_proposal_correlation_invalid")
        if self._tools_stopped:
            raise ToolCustodyError("tool_calls_stopped")
        if self._proposal_count >= MAX_PROPOSALS:
            self.close()
            raise ToolCustodyError("tool_proposal_budget_exhausted")
        self._proposal_count += 1
        self._correlations.add(model_call_id)

    def admit_proposal(
        self, *, source_model_move_id: str, model_call_id: str, tool_alias: str, arguments_json: str
    ) -> ValidatedToolProposal | ModelToolObservationFrame:
        require_correlation_id(source_model_move_id)
        self._start_proposal(model_call_id)
        if not isinstance(tool_alias, str) or tool_alias not in self._aliases:
            return self._reject(model_call_id, "unknown", "unknown_tool_alias")
        tool = self._aliases[tool_alias]
        binding = self._tools[tool]
        if binding.digest in self._disabled_bindings:
            return self._reject(
                model_call_id, tool_alias, "tool_unavailable", recovery="disable_tool"
            )
        schema = AgentToolArgumentsSchema.from_canonical_json(
            binding.payload["arguments_schema_canonical_json"]
        )
        try:
            arguments = schema.parse_arguments(arguments_json)
        except AgentToolContractValidationError as exc:
            code = (
                "arguments_schema_invalid"
                if exc.code == "arguments_schema_invalid"
                else (
                    "arguments_limit_exceeded"
                    if exc.code in ("text_limit_exceeded", "json_limit_exceeded")
                    else "invalid_arguments_json"
                )
            )
            return self._reject(model_call_id, tool_alias, code)
        handle = ToolProposalHandle()
        self._pending[handle] = _Proposal(
            binding,
            tool,
            model_call_id,
            source_model_move_id,
            arguments,
            binding.request_commitment(arguments),
        )
        return ValidatedToolProposal(handle, tool, arguments)

    def reject_malformed(
        self, *, source_model_move_id: str, model_call_id: str, diagnostic_code: str
    ) -> ModelToolObservationFrame:
        require_correlation_id(source_model_move_id)
        if not isinstance(diagnostic_code, str) or diagnostic_code not in MALFORMED_PROPOSAL_CODES:
            raise ToolCustodyError("tool_proposal_diagnostic_invalid")
        self._start_proposal(model_call_id)
        return self._reject(model_call_id, "unknown", diagnostic_code)

    def _reject(
        self, correlation: str, alias: str, code: str, *, recovery: str = "repair"
    ) -> ModelToolObservationFrame:
        frame = ModelToolObservationFrame(
            {
                "schema_version": 1,
                "model_call_id": correlation,
                "tool_alias": alias,
                "settlement": "failed",
                "failure_kind": "rejected",
                "effect_certainty": "no_effect",
                "stage": "proposal",
                "recovery": recovery,
                "diagnostic_code": code,
            }
        )
        self._append([dict(frame.payload) | {"kind": "failure"}])
        return frame

    def require_proposal(
        self, proposal: ToolProposalHandle, *, tool: ToolHandle, arguments: Any
    ) -> tuple[SavedToolBinding, str, str, str]:
        self._check()
        if (
            type(proposal) is not ToolProposalHandle
            or type(tool) is not ToolHandle
            or proposal not in self._pending
        ):
            raise ToolCustodyError("tool_proposal_handle_invalid")
        pending = self._pending[proposal]
        if (
            pending.tool is not tool
            or pending.binding.request_commitment(arguments) != pending.commitment
        ):
            raise ToolCustodyError("tool_proposal_substituted")
        return (
            pending.binding,
            pending.commitment,
            pending.source_model_move_id,
            pending.model_call_id,
        )

    def reject_undelivered_proposal(
        self, proposal: ToolProposalHandle, *, diagnostic_code: str
    ) -> ModelToolObservationFrame:
        """Consume a host-proven ineligible proposal before worker publication.

        The host must prove the completed prefix and absence of a tool Move.
        This local custody transition grants no authority and creates no fact.
        """
        self._check()
        if (
            type(proposal) is not ToolProposalHandle
            or proposal not in self._pending
            or self._staged_result is not None
            or diagnostic_code not in ("tool_unavailable", "budget_exhausted")
        ):
            raise ToolCustodyError("tool_undelivered_proposal_invalid")
        pending = self._pending[proposal]
        frame = self._reject(
            pending.model_call_id,
            pending.binding.definition.payload["tool_alias"],
            diagnostic_code,
            recovery="disable_tool",
        )
        self._disabled_bindings.add(pending.binding.digest)
        del self._pending[proposal]
        return frame

    def reject_before_move(
        self, proposal: ToolProposalHandle, *, observation: ToolObservation
    ) -> ToolTranscriptHandle:
        """Publish a host-proven pre-Move refusal and disable only its selected tool.

        The host must first prove the proposal has no reserved invocation and,
        when an approval exists, acknowledge its terminal denial/expiry. Custody
        does not inspect durable authority or infer an effect outcome. There is
        no result material and no fabricated tool Move or settlement receipt.
        """
        self._check()
        if (
            type(proposal) is not ToolProposalHandle
            or proposal not in self._pending
            or self._staged_result is not None
            or type(observation) is not ToolObservation
        ):
            raise ToolCustodyError("tool_pre_move_observation_invalid")
        pending, value = self._pending[proposal], observation.payload
        if (
            value["settlement"] != "failed"
            or value["effect_certainty"] != "no_effect"
            or value["failure_kind"] not in ("unavailable", "user_action_required", "rejected")
            or value["stage"] not in ("binding", "authorization", "connection")
            or value["recovery"] not in ("tool_disabled_for_run", "user_action_required")
            or value["diagnostic_code"]
            not in (
                "tool_unavailable",
                "binding_drifted",
                "authority_denied",
                "approval_denied",
                "approval_expired",
                "presenter_unavailable",
                "budget_exhausted",
                "catalog_stale",
                "authorization_required",
                "authorization_reconciliation_required",
                "provider_unavailable",
            )
            or (value["model_call_id"], value["tool_alias"])
            != (pending.model_call_id, pending.binding.definition.payload["tool_alias"])
        ):
            raise ToolCustodyError("tool_pre_move_observation_invalid")
        self._append(_proposal_entries(pending, observation.to_model_frame(), success=False))
        self._disabled_bindings.add(pending.binding.digest)
        del self._pending[proposal]
        return self._transcript_handle

    def admit_known_result(
        self,
        proposal: ToolProposalHandle,
        *,
        source_move_id: str,
        frame: ModelToolResultFrame | ModelToolObservationFrame,
        response_admission_digest: str | None = None,
    ) -> tuple[ToolResultHandle | None, ToolTranscriptHandle]:
        """Compatibility helper for a host that already proved known settlement."""
        seal = self.prepare_known_result(
            proposal,
            source_move_id=source_move_id,
            frame=frame,
            response_admission_digest=response_admission_digest,
        )
        return self.publish_known_result(seal)

    def prepare_known_result(
        self,
        proposal: ToolProposalHandle,
        *,
        source_move_id: str,
        frame: ModelToolResultFrame | ModelToolObservationFrame,
        response_admission_digest: str | None = None,
    ) -> _KnownResultSeal:
        """Validate and stage all bytes before a durable settlement transaction.

        This publishes neither a result handle nor a transcript change. If
        settlement fails or its commit is uncertain, close custody and never
        publish the staged material. Staging grants no release authority.
        """
        self._check()
        if self._staged_result is not None:
            raise ToolCustodyError("tool_known_result_already_staged")
        require_correlation_id(source_move_id)
        if type(proposal) is not ToolProposalHandle or proposal not in self._pending:
            raise ToolCustodyError("tool_proposal_handle_invalid")
        pending = self._pending[proposal]
        if type(frame) not in (ModelToolResultFrame, ModelToolObservationFrame) or (
            frame.payload["model_call_id"],
            frame.payload["tool_alias"],
        ) != (pending.model_call_id, pending.binding.definition.payload["tool_alias"]):
            raise ToolCustodyError("tool_result_correlation_invalid")
        success = type(frame) is ModelToolResultFrame
        if success and pending.binding.payload["source_class"] == "typed_capability":
            if frame.payload["content_class"] != "canonical_json":
                raise ToolCustodyError("typed_tool_result_projection_invalid")
            result_schema = AgentToolArgumentsSchema.from_canonical_json(
                pending.binding.payload["result_schema_canonical_json"]
            )
            result_schema.parse_arguments(frame.payload["canonical_json_content"])
        bearer = pending.binding.payload["bearer_response_guard_digest"] is not None
        if success and bearer:
            require_digest(response_admission_digest)
        elif response_admission_digest is not None:
            raise ToolCustodyError("tool_result_admission_invalid")
        if not success and frame.payload["stage"] == "proposal":
            raise ToolCustodyError("tool_result_stage_invalid")
        entries = _proposal_entries(pending, frame, success=success)
        try:
            transcript = tuple(
                validate_tool_exchange(self._transcript + entries, self._definitions)
            )
        except AgentToolContractValidationError:
            self.close()
            raise ToolCustodyError("tool_transcript_invalid_or_exhausted") from None
        result = None
        if success:
            material = {
                "schema_id": "agent.run.sequential.tool_result_material.v1",
                "schema_version": 1,
                "run_id": self._run_id,
                "worker_generation": self._worker_generation,
                "source_move_id": source_move_id,
                "source_model_move_id": pending.source_model_move_id,
                "binding_digest": pending.binding.digest,
                "response_admission_digest": response_admission_digest,
                "frame": frame.payload,
            }
            result = _Result(
                pending.binding,
                source_move_id,
                frame,
                tool_value_digest("agent.run.sequential.tool_result_material.v1", material),
                response_admission_digest,
            )
        seal = _KnownResultSeal()
        self._staged_result = (
            seal,
            _StagedKnownResult(
                proposal,
                transcript,
                result,
                not success and frame.payload["recovery"] == "stop",
                pending.binding.digest
                if not success and frame.payload["recovery"] == "disable_tool"
                else None,
            ),
        )
        return seal

    def publish_known_result(
        self, seal: _KnownResultSeal
    ) -> tuple[ToolResultHandle | None, ToolTranscriptHandle]:
        """Host-only publication after acknowledged durable settlement/readback."""
        self._check()
        if (
            self._staged_result is None
            or seal is not self._staged_result[0]
            or self._staged_result[1].proposal not in self._pending
        ):
            raise ToolCustodyError("tool_known_result_seal_invalid")
        staged = self._staged_result[1]
        handle = None
        if staged.result is not None:
            handle = ToolResultHandle()
            self._results[handle] = staged.result
        self._transcript = list(staged.transcript)
        self._tools_stopped = self._tools_stopped or staged.stop_tools
        if staged.disabled_binding_digest is not None:
            self._disabled_bindings.add(staged.disabled_binding_digest)
        del self._pending[staged.proposal]
        self._staged_result = None
        return handle, self._transcript_handle

    def _append(self, entries: list[Mapping[str, Any]]) -> None:
        try:
            checked = validate_tool_exchange(self._transcript + entries, self._definitions)
        except AgentToolContractValidationError:
            self.close()
            raise ToolCustodyError("tool_transcript_invalid_or_exhausted") from None
        self._transcript = list(checked)

    def release_for_model(
        self,
        handle: ToolTranscriptHandle,
        *,
        model_scope: ModelToolsAuthorityScope,
        source_scopes: tuple[ToolUseAuthorityScope, ...],
        model_call_ordinal: int,
        deadline: str,
        now: str,
    ) -> tuple[Mapping[str, Any], ...]:
        """Host-only materialization after current grants, parent checks and deadline admission.

        The returned frames go directly into the registered model request. A
        worker receives neither this method nor its frames or release seals.
        """
        self._check()
        instant = tool_timestamp(now)
        if not instant < tool_timestamp(deadline) <= self._expires_at:
            raise ToolCustodyError("tool_release_deadline_invalid")
        if (
            type(handle) is not ToolTranscriptHandle
            or handle is not self._transcript_handle
            or self._pending
        ):
            raise ToolCustodyError("tool_transcript_handle_invalid")
        if (
            type(model_scope) is not ModelToolsAuthorityScope
            or model_scope.schema_id != self._model_scope.schema_id
            or model_scope.payload != self._model_scope.payload
        ):
            raise ToolCustodyError("tool_model_scope_substituted")
        if type(model_call_ordinal) is int and model_call_ordinal > self._maximum_model_rounds:
            self.close()
            raise ToolCustodyError("tool_disclosure_budget_exhausted")
        if (
            type(model_call_ordinal) is not int
            or model_call_ordinal != self._disclosure_ordinal + 1
        ):
            raise ToolCustodyError("tool_disclosure_ordinal_invalid")
        scopes = {}
        for scope in source_scopes:
            if (
                type(scope) is not ToolUseAuthorityScope
                or scope.payload["saved_profile_tool_binding_set_digest"] != self._bindings.digest
            ):
                raise ToolCustodyError("tool_result_source_scope_invalid")
            binding_digest = scope.payload["saved_profile_tool_binding_digest"]
            sealed = self._sealed_scopes.get(binding_digest)
            if binding_digest in scopes or sealed is None or scope.payload != sealed.payload:
                raise ToolCustodyError("tool_result_source_scope_invalid")
            scopes[binding_digest] = scope
        seals = []
        for result in self._results.values():
            scope = scopes.get(result.binding.digest)
            if scope is None:
                raise ToolCustodyError("tool_result_source_scope_missing")
            expected = ToolUseAuthorityScope.from_binding_set(
                execution_profile=scope.payload["execution_profile"],
                agent_provider=scope.payload["agent_provider"],
                bindings=self._bindings,
                binding_id=result.binding.payload["binding_id"],
            )
            if scope.payload != expected.payload:
                raise ToolCustodyError("tool_result_source_scope_invalid")
            seals.append(
                _ReleaseSeal(
                    {
                        "run_id": self._run_id,
                        "worker_generation": self._worker_generation,
                        "source_tool_use_scope_digest": scope.digest,
                        "source_move_id": result.source_move_id,
                        "result_material_digest": result.material_digest,
                        "response_admission_digest": result.response_admission_digest,
                        "response_projection_digest": result.binding.payload[
                            "response_projection_digest"
                        ],
                        "destination_model_tools_scope_digest": model_scope.digest,
                        "model_call_ordinal": model_call_ordinal,
                        "disclosure_class": "untrusted_tool_results",
                        "deadline": deadline,
                        "nonce": str(uuid4()),
                    }
                )
            )
        for seal in seals:
            seal.consume()
        self._disclosure_ordinal = model_call_ordinal
        return tuple(bounded_json_value(list(self._transcript), maximum_bytes=262_144))

    def close(self) -> None:
        if threading.get_ident() != self._creator_thread:
            raise ToolCustodyError("tool_custody_unavailable")
        self._closed = True
        self._pending.clear()
        self._disabled_bindings.clear()
        self._staged_result = None
        self._results.clear()
        self._transcript.clear()
        self._correlations.clear()
        self._tools.clear()
        self._aliases.clear()
        self._sealed_scopes.clear()


def _proposal_entries(pending: _Proposal, frame, *, success: bool):
    return [
        {
            "schema_version": 1,
            "kind": "proposal",
            "model_call_id": pending.model_call_id,
            "tool_alias": pending.binding.definition.payload["tool_alias"],
            "arguments_canonical_json": canonical_json_bytes(pending.arguments).decode("utf-8"),
        },
        dict(frame.payload) | {"kind": "success" if success else "failure"},
    ]
