"""Prepare and revoke the narrow provider context around actual query dispatch."""

from collections.abc import Callable
from contextlib import AbstractContextManager, contextmanager

from branespace.app.services.governance.connection_context import ProviderInvocationContext

from ..query.diagnostics import _RelevanceQueryTimings, report_query_provider_failure
from ..sources.query_access import RelevanceQuerySourceAccess
from .context import (
    RelevanceQueryLocalExecutionBinding,
    RelevanceQueryOperationBindingContext,
    RelevanceQueryProviderContext,
    _RelevanceQueryCompletionEvidence,
    _seal_relevance_query_provider_context,
)


def relevance_query_context_scope(
    *,
    operation_binding_context: RelevanceQueryOperationBindingContext,
    local_execution_binding: RelevanceQueryLocalExecutionBinding | None,
    query_text_inputs: tuple[str, ...],
    source_access: RelevanceQuerySourceAccess | None = None,
    operation_authority_guard: Callable[[], bool],
    completion: _RelevanceQueryCompletionEvidence | None = None,
    timings: _RelevanceQueryTimings | None = None,
) -> Callable[[ProviderInvocationContext], AbstractContextManager[RelevanceQueryProviderContext]]:
    @contextmanager
    def prepare_context(generic_context: ProviderInvocationContext):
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
            try:
                if timings is not None:
                    timings.set_phase("provider_admission")
                yield context
            finally:
                context._revoke()
        except Exception as error:
            report_query_provider_failure(
                operation_binding_context.operation_id, error, timings=timings
            )
            raise

    return prepare_context
