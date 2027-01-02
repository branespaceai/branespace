"""Reuse pure model planning inputs behind fresh host dependency and grant checks."""

from __future__ import annotations

from contextlib import contextmanager, nullcontext
from contextvars import ContextVar
from dataclasses import dataclass, field
from threading import Lock, get_ident
from typing import TYPE_CHECKING

from branespace.app.services.models.embedding.multimodal_binding import (
    resolve_projection_embedding_binding,
)
from branespace.kernel.domain.extensions.relevance_declarations import (
    MAX_ACTIVATED_RELEVANCE_SOURCES,
)
from branespace.kernel.domain.relevance.host_projection_jobs import (
    RelevanceHostProjectionRankingDescriptor,
)

from ..maintenance.contracts import RelevanceHostProjectionRouteDrifted
from .embedding_handoff import resolution_capture
from .planner_facts import planner_configuration, require_configuration_embedding_grant
from .query_recovery import _embedding_provider_state

if TYPE_CHECKING:
    from branespace.app.services.models.embedding.binding_evidence import (
        ModelEmbeddingOperationBindingContext,
    )
    from branespace.app.services.models.embedding.multimodal_binding import (
        MultimodalEmbeddingTargetBinding,
    )
    from branespace.kernel.domain.models.model_embedding_authority import (
        ModelEmbeddingAuthorityScope,
        ModelMultimodalProjectionAuthorityScope,
    )
    from branespace.kernel.domain.relevance.host_projection_jobs import (
        RelevanceHostProjectionBaseGeneration,
    )

    from ..maintenance.planner_protocol import RelevanceHostProjectionEmbeddingTarget
    from ..sources.compatibility import RelevancePromotedSourceCompatibility
    from .production import _CurrentPlannerFacts


@dataclass(frozen=True, slots=True, repr=False)
class _SelectedEmbedding:
    facts: _CurrentPlannerFacts = field(repr=False)
    planning_key_digest: str
    selection_digest: str
    target: RelevanceHostProjectionEmbeddingTarget
    binding: ModelEmbeddingOperationBindingContext | MultimodalEmbeddingTargetBinding = field(
        repr=False
    )
    authority_scope: ModelEmbeddingAuthorityScope | ModelMultimodalProjectionAuthorityScope = field(
        repr=False
    )
    compatible_promoted_generation: RelevanceHostProjectionBaseGeneration | None = None
    promoted_source_compatibility: RelevancePromotedSourceCompatibility | None = field(
        default=None, repr=False
    )


@dataclass(frozen=True, slots=True, repr=False)
class _RetainedBinding:
    facts: object
    target: object
    resolution: object
    provider_state: object
    embedding_currentness: object = field(default=None, compare=False, repr=False)


@dataclass(slots=True, repr=False)
class _AttemptBindings:
    owner_thread_id: int
    active: bool = True
    binding: _RetainedBinding | None = None
    selection: tuple[object, object] | None = None
    ranking: tuple[object, object, object] | None = None
    seed: object = None
    resolution_cursor: object = None
    planning_fixed: object = None
    pending_currentness: object = None


@dataclass(frozen=True, slots=True, repr=False)
class _PreparedPlanInputs:
    binding: _RetainedBinding
    selection: tuple[object, object]
    ranking: tuple[object, object, object] | None


class ProjectionEmbeddingPlanBindings:
    """Resolver-owned pure planning inputs, never an embedding dispatch authority.

    Identical pure target and ranking requests may reuse their results after
    fresh host dependency and grant checks. Cardinality and native index facts
    are read afresh before constructing each ranking request.
    Source revision and cardinality do not enter these binding dependencies, so
    the existing source-growth fences remain their sole owner. Actual embedding
    calls independently validate model metadata and do not consume this scope.
    Maintenance stages may retain one completed set of pure inputs. A new
    attempt adopts it only for the identical request and freshly checked
    provider dependencies. It never retains source counts or a storage session.
    Independent inspections and queries retain separate bounded inputs per
    source, with the same exact-request and fresh-dependency adoption rules.
    One raw fixed-fact comparison input may live within an attempt; it is never
    authority until a fresh acquisition proves complete equality and host policy
    reruns. Concurrent attempts do not share their mutable observations.
    """

    def __init__(self, *, review_target=None):
        self._review_target = review_target
        self._retained: ContextVar[_AttemptBindings | None] = ContextVar(
            "relevance_projection_embedding_plan", default=None
        )
        self._lock = Lock()
        self._prepared = None
        self._source_inputs = {}

    def source_scope(self, source_plugin_id, purpose):
        """Reuse pure inputs for independent reads, without replacing an owned attempt."""
        if self._active_attempt() is not None:
            return nullcontext()
        if self._review_target is not None:
            return self.scope()
        return self.scope(reuse_prepared=True, source_key=(source_plugin_id, purpose))

    @contextmanager
    def scope(self, *, reuse_prepared=False, source_key=None):
        with self._lock:
            previous = (
                (self._prepared if source_key is None else self._source_inputs.get(source_key))
                if reuse_prepared
                else None
            )
        attempt = _AttemptBindings(get_ident(), seed=previous)
        token = self._retained.set(attempt)
        try:
            yield
            if reuse_prepared and attempt.binding is not None and attempt.selection is not None:
                completed = _PreparedPlanInputs(attempt.binding, attempt.selection, attempt.ranking)
                with self._lock:
                    if source_key is None and self._prepared is previous:
                        self._prepared = completed
                    elif source_key is not None and self._source_inputs.get(source_key) is previous:
                        self._source_inputs.pop(source_key, None)
                        self._source_inputs[source_key] = completed
                        # At most one inspection and one query recipe per catalog source.
                        while len(self._source_inputs) > 2 * MAX_ACTIVATED_RELEVANCE_SOURCES:
                            self._source_inputs.pop(next(iter(self._source_inputs)))
        finally:
            attempt.active = False
            attempt.binding = None
            attempt.selection = None
            attempt.ranking = None
            attempt.seed = None
            attempt.resolution_cursor = None
            attempt.pending_currentness = None
            self._retained.reset(token)

    def _active_attempt(self):
        attempt = self._retained.get()
        if attempt is not None and (not attempt.active or attempt.owner_thread_id != get_ident()):
            return None
        return attempt

    def planning_selection(self):
        """Return only prior exact selectors, never their earlier authority."""
        attempt = self._active_attempt()
        if attempt is None:
            return None
        selection = attempt.selection
        if selection is None and type(attempt.seed) is _PreparedPlanInputs:
            selection = attempt.seed.selection
        return None if selection is None else selection[1]

    def has_retained_binding(self, *, include_prepared=False):
        attempt = self._active_attempt()
        return attempt is not None and (
            attempt.binding is not None or include_prepared and attempt.seed is not None
        )

    def describe_ranking(self, *, resolver, facts, request):
        """Memoize only the pure description; the caller owns fresh authorization."""
        retained = self.retained_ranking(resolver=resolver, facts=facts, request=request)
        if retained is not None:
            return retained
        response = resolver._invoke_planner(facts.planner, request)
        descriptor = response.ranking_descriptor
        if type(descriptor) is not RelevanceHostProjectionRankingDescriptor:
            raise ValueError("relevance ranking descriptor is unavailable")
        attempt = self._active_attempt()
        if attempt is not None:
            attempt.ranking = (facts, request, descriptor)
        return descriptor

    def retained_ranking(self, *, resolver, facts, request):
        """Return only already validated pure output; never invoke provider code."""
        attempt = self._active_attempt()
        if attempt is not None and attempt.ranking is not None:
            previous_facts, previous_request, descriptor = attempt.ranking
            if facts == previous_facts and request == previous_request:
                scope = resolver._mounted_runtime.open_operation_scope()
                try:
                    return scope._run_while_active(lambda: descriptor)
                finally:
                    scope.revoke()
        return None

    def resolve_selection(self, *, resolver, facts, request, configuration):
        """Reuse a pure decision, never the grant that admitted its earlier use."""
        attempt = self._active_attempt()
        if attempt is not None and attempt.selection is None and attempt.seed is not None:
            seed, attempt.seed = attempt.seed, None
            if (
                seed.selection[0] == request
                and seed.binding.facts == facts
                and _embedding_provider_state(
                    resolver, seed.binding.resolution.binding, configuration=configuration
                )
                == seed.binding.provider_state
            ):
                attempt.binding, attempt.selection, attempt.ranking = (
                    seed.binding,
                    seed.selection,
                    seed.ranking,
                )
        if attempt is None or attempt.selection is None or attempt.selection[0] != request:
            return None
        selected = attempt.selection[1]
        resolution = self.resolve_retained(
            resolver=resolver, facts=facts, target=selected.target, configuration=configuration
        )
        if resolution is None or resolution.binding != selected.binding:
            raise RelevanceHostProjectionRouteDrifted("retained embedding selection changed")
        require_configuration_embedding_grant(
            caller_plugin_id=facts.activated_provider.plugin_id,
            authority_scope=selected.authority_scope,
            binding_digest=selected.binding.digest,
            storage=resolver._storage,
            configuration=configuration,
        )
        scope = resolver._mounted_runtime.open_operation_scope()
        try:
            return scope._run_while_active(lambda: selected)
        finally:
            scope.revoke()

    def retain_selection(self, request, selected):
        attempt = self._active_attempt()
        if attempt is not None:
            attempt.selection = (request, selected)

    def prepare_resolution(self, configuration):
        """Capture the dependency frontier in the caller's existing host observation."""
        attempt = self._active_attempt()
        if attempt is not None:
            attempt.resolution_cursor = configuration.session.preparation_changes.read().cursor

    def resolve_retained(self, *, resolver, facts, target, configuration=None):
        """Recheck retained metadata with host facts, without invoking a provider."""
        attempt = self._active_attempt()
        if attempt is not None and attempt.binding is not None:
            previous = attempt.binding
            if (
                facts != previous.facts
                or target != previous.target
                or _embedding_provider_state(
                    resolver, previous.resolution.binding, configuration=configuration
                )
                != previous.provider_state
            ):
                raise RelevanceHostProjectionRouteDrifted(
                    "relevance projection embedding dependencies changed"
                )
            return previous.resolution
        return None

    def resolve(self, *, resolver, facts, target):
        """Resolve metadata outside storage; its owner observes dependencies afterward."""
        retained = self.resolve_retained(resolver=resolver, facts=facts, target=target)
        if retained is not None:
            return retained
        attempt = self._active_attempt()
        if attempt is not None and attempt.resolution_cursor is None:
            raise RelevanceHostProjectionRouteDrifted("embedding definition observation is missing")
        capture = None if attempt is None else resolution_capture(resolver, facts, target)
        hooks = {}
        if capture is not None:
            hooks = {
                "_before_current_read": capture.before_read,
                "_after_current_read": capture.after_read,
            }
        if self._review_target is not None:
            # One-shot CLI inspection. Check inside the provider-options read
            # before looking up metadata, including after terminal confirmation.
            if self._review_target != (
                facts.activated_provider.plugin_id,
                target.provider_id,
                target.model_id,
            ):
                raise RelevanceHostProjectionRouteDrifted("Embedding review target changed.")
            cursor = facts.runtime_snapshot._publication_metadata.cursor

            def require_current(session):
                changes = session.preparation_changes.read(cursor=cursor)
                if changes.invalidate_all or changes.changed_keys:
                    raise RelevanceHostProjectionRouteDrifted("Embedding review settings changed.")

                if capture is not None:
                    capture.before_read(session)

            hooks["_before_current_read"] = require_current
        result = resolve_projection_embedding_binding(
            home=resolver._app_home,
            plugin_source_roots=resolver._plugin_source_roots,
            runtime_snapshot=facts.runtime_snapshot,
            caller_plugin_id=facts.activated_provider.plugin_id,
            provider_id=target.provider_id,
            model_id=target.model_id,
            _mounted_runtime=resolver._mounted_runtime,
            storage_provider=resolver._storage._provider,
            **hooks,
        )
        if attempt is not None and capture is not None:
            attempt.pending_currentness = result, capture.finish(result)
        return result

    @contextmanager
    def observe_binding(self, *, resolver, facts, target, resolution):
        """Share fresh binding dependencies with the caller's exact permission read.

        Only host reads belong here. Provider metadata runs before entry, and
        retained metadata is published only after successful snapshot closure.
        A failed permission check or storage confirmation cannot warm the scope.
        """
        attempt = self._active_attempt()
        with (
            planner_configuration(resolver) if attempt is not None else resolver._storage.read()
        ) as observation:
            if attempt is not None:
                if attempt.resolution_cursor is not None:
                    changes = observation.session.preparation_changes.read(
                        cursor=attempt.resolution_cursor
                    )
                    plugins = {
                        facts.activated_provider.plugin_id,
                        resolution.binding.provider_plugin_id,
                    }
                    if changes.invalidate_all or any(
                        kind in {"plugin", "plugin_runtime"}
                        and value in plugins
                        or kind in {"connection", "connection_type"}
                        and resolution.binding.connection_type_id is not None
                        for kind, value in changes.changed_keys
                    ):
                        raise RelevanceHostProjectionRouteDrifted(
                            "embedding definition changed during resolution"
                        )
                state = _embedding_provider_state(
                    resolver, resolution.binding, configuration=observation
                )
                currentness = None
                if attempt.binding is not None and attempt.binding.resolution is resolution:
                    currentness = attempt.binding.embedding_currentness
                elif (
                    attempt.pending_currentness is not None
                    and attempt.pending_currentness[0] is resolution
                ):
                    currentness = attempt.pending_currentness[1]
                candidate = _RetainedBinding(facts, target, resolution, state, currentness)
                if attempt.binding is not None and attempt.binding != candidate:
                    raise RelevanceHostProjectionRouteDrifted(
                        "relevance projection embedding dependencies changed"
                    )
            yield observation.storage if attempt is not None else observation
        if attempt is not None:
            if self._active_attempt() is not attempt:
                raise RelevanceHostProjectionRouteDrifted("embedding planning scope changed")
            attempt.binding = candidate
            attempt.resolution_cursor = None
            attempt.pending_currentness = None


_PLANNING_SELECTOR_PROGRAMS = tuple(
    (name, vars(ProjectionEmbeddingPlanBindings)[name])
    for name in ("planning_selection", "_active_attempt")
)
