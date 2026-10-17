"""Selected-database query custody for focused invocation and completion tests."""

from contextlib import contextmanager
from types import SimpleNamespace
from unittest import TestCase

from branespace.app.services.relevance.persistence.provider_query import (
    SelectedProjectionQueryController,
)
from branespace.app.services.relevance.runtime.context import (
    RelevanceQueryLocalExecutionBinding,
    RelevanceQueryOperationBindingContext,
)
from branespace.plugin_api.contracts.relevance.projection_storage_v1 import (
    ProjectionStorageUnavailable,
)
from tests.integration.relevance.storage.test_projection_generations import (
    ProjectionGenerationContract,
)


class _PublishedProjection(ProjectionGenerationContract, TestCase):
    """Reuse the real native generation lifecycle; no private SQL fixture."""


def local_execution_binding(
    provider,
    *,
    embed_calls: list[tuple[str, ...]],
) -> RelevanceQueryLocalExecutionBinding:
    fixture = _PublishedProjection()
    fixture.provider = provider
    try:
        reserved, building, space, vectors = fixture.initial(with_vectors=True)
        with provider.session() as session, session.transaction() as scope:
            session.message_vectors.publish(
                job_id=reserved.job_id, vector_space=space, vectors=vectors, scope=scope
            )
        completed, progressed = fixture.advance(reserved, building)
        finalized, _ready = fixture.finalize(completed, progressed)
        parent = fixture.promote(finalized)
        with provider.session(readonly=True) as session, session.read_snapshot():
            history = session.history.require_current(None)
    finally:
        fixture.doCleanups()

    @contextmanager
    def snapshot():
        with provider.session(readonly=True) as session, session.read_snapshot():
            yield SimpleNamespace(source=SimpleNamespace(session=session))

    def open_storage(
        operation: RelevanceQueryOperationBindingContext,
        authority_guard: object,
    ) -> SelectedProjectionQueryController:
        def require_authority() -> None:
            if not callable(authority_guard) or authority_guard() is not True:
                raise ProjectionStorageUnavailable("Operation authority unavailable.")

        return SelectedProjectionQueryController(
            operation=operation,
            record=parent,
            vector_space=space,
            history=history,
            open_snapshot=snapshot,
            require_authority=require_authority,
            require_selected_authority=lambda _storage: require_authority(),
        )

    def embed_query(
        _operation: RelevanceQueryOperationBindingContext,
        text_inputs: tuple[str, ...],
        authority_guard: object,
    ) -> tuple[float, ...]:
        if not callable(authority_guard) or authority_guard() is not True:
            raise RuntimeError("Operation authority unavailable.")
        embed_calls.append(text_inputs)
        return (1.0, 0.0, 0.0)

    return RelevanceQueryLocalExecutionBinding(
        vector_space=space,
        open_projection_storage=open_storage,
        embed_query=embed_query,
        revalidate_currentness=lambda: None,
    )


__all__ = ("local_execution_binding",)
