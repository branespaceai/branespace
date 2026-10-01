"""Prepare and revoke the narrow provider context around actual query dispatch."""

from collections.abc import Callable

from branespace.app.services.extensions.runtime.loading.dtos import ProviderHandlerReference
from branespace.app.services.governance.connection_context import ProviderInvocationContext
from branespace.kernel.domain.capabilities.capability_invocations import (
    CapabilityInvocationRequestEnvelope,
)
from branespace.kernel.domain.capabilities.provider_failures import (
    CapabilityProviderFailure,
    CapabilityProviderFailureCode,
)

from ..query.diagnostics import _RelevanceQueryTimings, report_query_provider_failure
from ..sources.query_access import RelevanceQuerySourceAccess
from ..sources.routes import RelevanceRouteNoLongerCurrent
from .context import (
    RelevanceQueryLocalExecutionBinding,
    RelevanceQueryOperationBindingContext,
    _RelevanceQueryCompletionEvidence,
    _seal_relevance_query_provider_context,
)


def narrow_query_context_handler(
    handler: ProviderHandlerReference,
    *,
    operation_binding_context: RelevanceQueryOperationBindingContext,
    local_execution_binding: RelevanceQueryLocalExecutionBinding | None,
    query_text_inputs: tuple[str, ...],
    source_access: RelevanceQuerySourceAccess | None = None,
    operation_authority_guard: Callable[[], bool],
    before_handler: Callable[[], str | None],
    completion: _RelevanceQueryCompletionEvidence | None = None,
    timings: _RelevanceQueryTimings | None = None,
) -> ProviderHandlerReference:
    if not handler.accepts_context or not callable(operation_authority_guard):
        raise RelevanceRouteNoLongerCurrent

    def invoke_with_relevance_context(
        request_envelope: CapabilityInvocationRequestEnvelope,
        generic_context: ProviderInvocationContext,
    ) -> object:
        try:
            if timings is not None:
                timings.set_phase("provider_setup")
            if type(generic_context) is not ProviderInvocationContext:
                raise RuntimeError("relevance query context unavailable")
            local_execution = (
                None
                if local_execution_binding is None
                else local_execution_binding._open(
                    operation_binding_context,
                    query_text_inputs=query_text_inputs,
                    operation_authority_guard=operation_authority_guard,
                    _completion=completion,
                    _timings=timings,
                )
            )
            context = _seal_relevance_query_provider_context(
                operation_binding_context=operation_binding_context,
                generic_context=generic_context,
                local_execution=local_execution,
                source_access=source_access,
            )
            returned = False
            try:
                # Context preparation is host-only and read-only. Consume the
                # durable dispatch nonce only when the plugin can actually enter.
                if timings is not None:
                    timings.set_phase("provider_admission")
                if before_handler() is not None:
                    return CapabilityProviderFailure(CapabilityProviderFailureCode.ACCESS_DENIED)
                if timings is not None:
                    timings.set_phase("provider_handler")
                response = handler.handler(request_envelope, context)
                returned = True
                return response
            finally:
                context._revoke()
                if completion is not None:
                    completion._returned = returned
        except Exception as error:
            report_query_provider_failure(
                operation_binding_context.operation_id, error, timings=timings
            )
            raise

    return ProviderHandlerReference(
        provider_id=handler.provider_id,
        provider_plugin_id=handler.provider_plugin_id,
        capability_name=handler.capability_name,
        handler=invoke_with_relevance_context,
        _runtime_artifact_snapshot=handler._runtime_artifact_snapshot,
    )
