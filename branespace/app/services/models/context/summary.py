"""Separately authorized, journaled summary inference on the resolved model leaf."""

from contextlib import ExitStack
from dataclasses import asdict

from branespace.app.services.extensions.runtime.loading.lifetime import runtime_result_scope
from branespace.app.services.governance.capabilities.invocations.handler_selection import (
    selected_provider_handler,
)
from branespace.app.services.governance.capabilities.invocations.queries import (
    _invoke_typed_model_inference_provider,
)
from branespace.app.services.models.inference.bound_invocations import (
    _CurrentInferenceChildState,
    _exact_grant_state,
    _inspect_current_inference_child,
    _prepared_child_invocation,
    _preseal_model_inference_child,
)
from branespace.app.services.models.inference.commands import (
    _model_response_invalid_result,
)
from branespace.app.services.models.inference.invocation_events import (
    model_invocation_context_from_prepared,
    record_model_invocation_started_event,
    record_terminal_event_best_effort,
)
from branespace.kernel.domain.model_context.budgets import ContextBudgetError
from branespace.kernel.domain.model_context.compaction import CompactionOutcomeUnknown
from branespace.kernel.domain.model_context.native_request import native_request_bytes
from branespace.kernel.domain.models.model_inference import (
    MODEL_INFER_CONTRACT_DIGEST,
    MODEL_INFER_CONTRACT_ID,
    MODEL_INFER_CONTRACT_STEWARD_PLUGIN_ID,
    ModelInferenceContractValidationError,
    ModelInferenceRequest,
    ModelInferenceResponse,
)
from branespace.kernel.domain.models.model_inference_authority import ModelInferenceAuthorityScope
from branespace.kernel.domain.models.model_invocations import (
    MODEL_RESULT_MAX_OUTPUT_TOKENS_REASON,
    MODEL_RESULT_PROVIDER_STOPPED_REASON,
)
from branespace.kernel.ports.substrate.transactions import TransactionOutcomeUnknownError

from .journal import _append
from .measurement import ModelMeasurementSession


def summary_request(model_id, units, instructions, output):
    """Role-labelled data stays separate from the summary's instruction block."""
    return {
        "schema_version": 1,
        "input": [
            {"type": "text", "text": instructions},
            {
                "type": "text",
                "text": native_request_bytes(
                    {
                        "source_context": [
                            {"role": unit.role, "text": unit.materialized_text} for unit in units
                        ]
                    }
                ).decode("utf-8"),
            },
        ],
        "model": {"requested_model_id": model_id},
        "generation": {} if output is None else {"max_output_tokens": output},
        "metadata": {},
    }


class BoundSummaryModel:
    def __init__(
        self,
        *,
        home,
        roots,
        runtime,
        storage_provider,
        compactor_plugin_id,
        model_provider_id,
        model_plugin_id,
        model_id,
        command_origin,
        require_current,
        vault=None,
        usage_scope=None,
        reasoning_effort=None,
    ):
        self.home, self.roots, self.runtime, self.storage = home, roots, runtime, storage_provider
        self.usage_scope = usage_scope
        self.caller, self.provider_id, self.plugin_id = (
            compactor_plugin_id,
            model_provider_id,
            model_plugin_id,
        )
        self.model_id, self.origin, self._outer, self.vault = (
            model_id,
            command_origin,
            require_current,
            vault,
        )
        self.initial_payload = summary_request(
            model_id, (), "Prepare a continuation summary.", None
        )
        authorities = tuple(
            item
            for item in runtime.model_inference_authorities
            if (item.provider_id, item.provider_plugin_id) == (self.provider_id, self.plugin_id)
        )
        if len(authorities) != 1:
            raise ContextBudgetError("summary model authority unavailable")
        authority = authorities[0]
        self.scope = ModelInferenceAuthorityScope.from_parts(
            provider_id=self.provider_id,
            provider_plugin_id=self.plugin_id,
            provider_class=authority.provider_class,
            model_id=model_id,
            data_egress_class=authority.data_egress_class,
            connection_type_id=authority.connection_type_id,
        )
        activations = tuple(
            item for item in runtime.activated_manifest_digests if item.plugin_id == self.plugin_id
        )
        if len(activations) != 1:
            raise ContextBudgetError("summary model activation unavailable")
        callers = tuple(
            item for item in runtime.activated_manifest_digests if item.plugin_id == self.caller
        )
        providers = tuple(
            item
            for item in runtime.active_capabilities.descriptors_for("model.infer")
            if (item.provider_id, item.provider_plugin_id) == (self.provider_id, self.plugin_id)
        )
        contracts = tuple(
            item
            for item in runtime.provider_contract_sidecars
            if (
                item.provider_id,
                item.provider_plugin_id,
                item.capability_name,
                item.steward_plugin_id,
                item.contract_id,
                item.contract_digest,
            )
            == (
                self.provider_id,
                self.plugin_id,
                "model.infer",
                MODEL_INFER_CONTRACT_STEWARD_PLUGIN_ID,
                MODEL_INFER_CONTRACT_ID,
                MODEL_INFER_CONTRACT_DIGEST,
            )
        )
        if any(len(items) != 1 for items in (callers, providers, contracts)):
            raise ContextBudgetError("independent plain summary model contract required")
        self.child = _preseal_model_inference_child(
            caller_activation=callers[0],
            provider=providers[0],
            provider_activation=activations[0],
            provider_contract=contracts[0],
            authority_scope=self.scope,
            loading_result=runtime,
            app_home=home,
            plugin_source_roots=roots,
            mounted_runtime=None,
            storage_provider=storage_provider,
        )
        if self.child.binding_context.downstream_required:
            raise ContextBudgetError("summary model must be the resolved leaf")
        self.initial = self._prepare(self.initial_payload)
        self.measurement = ModelMeasurementSession(
            reasoning_effort=reasoning_effort,
            home=home,
            roots=roots,
            storage_provider=storage_provider,
            handler=selected_provider_handler(
                runtime.provider_handlers, request_envelope=self.initial.request_envelope
            ),
            envelope=self.initial.request_envelope,
            authority_scope=self.scope,
            require_current=self.require_current,
            release_revision=activations[0].runtime_artifact_revision,
            vault=vault,
            discovery=(
                None
                if runtime._publication_metadata is None
                else runtime._publication_metadata.model_fact_discovery()
            ),
        )
        self.journal = None

    def _prepare(self, payload):
        self.require_current()
        return _prepared_child_invocation(
            app_home=self.home,
            command_origin=self.origin,
            request=ModelInferenceRequest.from_payload(payload),
            child=self.child,
            plugin_source_roots=self.roots,
            vault=self.vault,
            runtime=self.runtime,
        )

    def require_current(self):
        self._outer()
        with ExitStack() as owned:
            observed = _inspect_current_inference_child(
                app_home=self.home,
                plugin_source_roots=self.roots,
                child=self.child,
                _own_runtime=lambda runtime: owned.enter_context(
                    runtime_result_scope(runtime, owned=True)
                ),
            )
            if (
                observed.state is not _CurrentInferenceChildState.READY
                or observed.runtime is not self.runtime
                or _exact_grant_state(
                    app_home=self.home, child=self.child, runtime_snapshot=self.runtime
                )
                is not _CurrentInferenceChildState.READY
            ):
                raise ContextBudgetError("summary model authority changed")
            return True

    def invoke(self, payload, plan, require_plan_current, selected):
        if self.journal is None:
            raise ContextBudgetError("summary journal unavailable")
        prepared = self._prepare(payload)
        plan.require_core_request(payload)
        context = model_invocation_context_from_prepared(prepared)
        if context is None:
            raise ContextBudgetError("summary model invocation identity unavailable")

        def guard():
            self.require_current()
            require_plan_current(plan)
            return True

        guard()
        journal = self.journal
        # Intent is durable before generation. Inputs are metadata-only rows;
        # publication later binds generated summary bodies to their lineage.
        with self.storage.session() as session, session.transactions.transaction() as scope:
            session.require_participants(scope)
            journal._require_owned(session)
            _append(
                session,
                scope,
                "kernel.context.summary.requested",
                self.caller,
                {
                    "operation_id": journal.operation_id,
                    "invocation_id": context.invocation_id,
                    "request_digest": plan.measurement.request_digest,
                    "model_authority_digest": self.scope.digest,
                    "child_model_invocation_id": context.invocation_id,
                    "model_provider_id": self.provider_id,
                    "model_provider_plugin_id": self.plugin_id,
                    **(
                        {}
                        if self.usage_scope is None
                        else {
                            "agent_run_invocation_id": self.usage_scope.invocation_id,
                            "job_id": self.usage_scope.job_id,
                            "run_id": self.usage_scope.run_id,
                        }
                    ),
                },
            )
            for position, unit in enumerate(selected):
                for source_position, source in enumerate(unit.sources):
                    _append(
                        session,
                        scope,
                        "kernel.context.summary.input_recorded",
                        self.caller,
                        {
                            "operation_id": journal.operation_id,
                            "invocation_id": context.invocation_id,
                            "position": position,
                            "source_position": source_position,
                            "handle": unit.handle,
                            "role": unit.role,
                            "content_digest": unit.content_digest,
                            **asdict(source),
                        },
                    )
        record_model_invocation_started_event(
            app_home=self.home,
            context=context,
            runtime_snapshot=self.runtime,
        )
        try:
            result = _invoke_typed_model_inference_provider(
                prepared,
                expected_command_origin=self.origin,
                expected_authority_scope=self.scope,
                native_model_request=plan,
                model_reasoning_effort=self.measurement.reasoning_effort,
                operation_authority_guard=guard,
                connection_record_validator=self.measurement.validate_connection,
            )
            if result.invocation_state == "outcome_unknown":
                raise CompactionOutcomeUnknown("summary model outcome unknown")
            response = None
            if result.invocation_state == "succeeded" and result.response_envelope is not None:
                try:
                    response = ModelInferenceResponse.from_payload(result.response_envelope.data)
                except ModelInferenceContractValidationError:
                    result = _model_response_invalid_result(
                        result=result, reason="model response contract is invalid."
                    )
            terminal = record_terminal_event_best_effort(
                app_home=self.home,
                context=context,
                result=result,
                runtime_snapshot=self.runtime,
                terminal_reason=(
                    None
                    if response is None
                    else {
                        "max_output_tokens": MODEL_RESULT_MAX_OUTPUT_TOKENS_REASON,
                        "provider_stopped": MODEL_RESULT_PROVIDER_STOPPED_REASON,
                    }.get(response.payload.get("stop_reason"))
                ),
            )
            if terminal is None:
                raise CompactionOutcomeUnknown("summary terminal publication unknown")
            if (
                result.invocation_state != "succeeded"
                or response is None
                or response.payload.get("stop_reason") != "complete"
            ):
                raise ContextBudgetError("summary_failed")
            return "\n\n".join(block["text"] for block in response.payload["output"])
        except TransactionOutcomeUnknownError:
            raise CompactionOutcomeUnknown("summary transaction outcome unknown") from None
