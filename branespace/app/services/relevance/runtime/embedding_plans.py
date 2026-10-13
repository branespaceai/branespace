"""Retain exact model metadata only within one host maintenance attempt."""

from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from threading import get_ident

from branespace.app.services.models.embedding.multimodal_binding import (
    resolve_projection_embedding_binding,
)

from ..maintenance.contracts import RelevanceHostProjectionRouteDrifted
from .query_recovery import _embedding_provider_state


@dataclass(frozen=True, slots=True, repr=False)
class _RetainedBinding:
    facts: object
    target: object
    resolution: object
    provider_state: object


@dataclass(slots=True, repr=False)
class _AttemptBindings:
    owner_thread_id: int
    active: bool = True
    binding: _RetainedBinding | None = None


class ProjectionEmbeddingPlanBindings:
    """Per-resolver, per-attempt metadata; never an embedding dispatch authority.

    Pure target/ranking planning and live grants still run at every boundary.
    Source revision and cardinality do not enter these binding dependencies, so
    the existing source-growth fences remain their sole owner. Actual embedding
    calls independently validate model metadata and do not consume this scope.
    """

    def __init__(self):
        self._retained: ContextVar[_AttemptBindings | None] = ContextVar(
            "relevance_projection_embedding_plan", default=None
        )

    @contextmanager
    def scope(self):
        attempt = _AttemptBindings(get_ident())
        token = self._retained.set(attempt)
        try:
            yield
        finally:
            attempt.active = False
            attempt.binding = None
            self._retained.reset(token)

    def resolve(self, *, resolver, facts, target):
        attempt = self._retained.get()
        if attempt is not None and (not attempt.active or attempt.owner_thread_id != get_ident()):
            attempt = None
        if attempt is not None and attempt.binding is not None:
            previous = attempt.binding
            if (
                facts != previous.facts
                or target != previous.target
                or _embedding_provider_state(resolver, previous.resolution.binding)
                != previous.provider_state
            ):
                raise RelevanceHostProjectionRouteDrifted(
                    "relevance projection embedding dependencies changed"
                )
            return previous.resolution
        resolution = resolve_projection_embedding_binding(
            home=resolver._app_home,
            plugin_source_roots=resolver._plugin_source_roots,
            runtime_snapshot=facts.runtime_snapshot,
            caller_plugin_id=facts.activated_provider.plugin_id,
            provider_id=target.provider_id,
            model_id=target.model_id,
            _mounted_runtime=resolver._mounted_runtime,
            storage_provider=resolver._storage._provider,
        )
        if attempt is not None:
            state = _embedding_provider_state(resolver, resolution.binding)
            attempt.binding = _RetainedBinding(facts, target, resolution, state)
        return resolution
