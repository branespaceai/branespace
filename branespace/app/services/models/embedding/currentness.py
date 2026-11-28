"""Keep the embedding route's host facts within the model read's own phase."""

from collections.abc import Iterable
from contextlib import contextmanager, nullcontext
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from branespace.app.services.extensions.runtime import (
    ModelEmbeddingProviderAuthorityDescriptor,
    ModelProviderOptionsResolverReference,
    PluginRuntimeLoadingResult,
)
from branespace.app.services.extensions.runtime.loading.queries import (
    _ExactProviderRuntimeRouteSeal,
)
from branespace.app.services.extensions.runtime.mounted.mounted_currentness import (
    _PublishedRuntimeParticipant,
)
from branespace.app.services.extensions.runtime.mounted.observations import (
    _require_publication_changes,
)
from branespace.app.services.extensions.runtime.mounted.publication_metadata import (
    RuntimePublicationMetadata,
)
from branespace.bootstrap.home.paths import resolve_home

from .binding_evidence import (
    MODEL_EMBED_BINDING_UNAVAILABLE_REASON,
    ModelEmbeddingBindingError,
    ModelEmbeddingOperationBindingContext,
    _ModelEmbeddingStaticEvidence,
    _PreparedModelEmbeddingDefinition,
)


@dataclass(slots=True, repr=False, eq=False)
class _EmbeddingDefinitionObservation:
    """Track the configuration used by one resolved metadata definition.

    This frontier is captured before its callback, not after it. Configuration
    change-back also retires it. It is never a grant or an effect approval.
    """

    cursor: object = None
    invalid: bool = False

    def require_observed_current(self, changes, route):
        """Validate supplied facts without publishing a provisional frontier."""
        try:
            _require_publication_changes(self.cursor, changes)
            selected = {
                route.caller_plugin_id,
                route._static.provider_descriptor.provider_plugin_id,
            }
            if (
                self.invalid
                or changes.invalidate_all
                or any(
                    (kind in {"plugin", "plugin_runtime"} and value in selected)
                    or (
                        kind in {"connection", "connection_type"}
                        and route._static.authority_snapshot.connection_type_id is not None
                    )
                    for kind, value in changes.changed_keys
                )
            ):
                raise ValueError("Embedding metadata configuration changed.")
        except Exception:
            raise ModelEmbeddingBindingError(MODEL_EMBED_BINDING_UNAVAILABLE_REASON) from None

    def require_current(self, session, route):
        if self.invalid:
            raise ModelEmbeddingBindingError(MODEL_EMBED_BINDING_UNAVAILABLE_REASON)
        try:
            changes = session.preparation_changes.read(cursor=self.cursor)
            if self.cursor is None and changes.reason == "initial_snapshot":
                self.cursor = changes.cursor
                return
            self.require_observed_current(changes, route)
            self.cursor = changes.cursor
        except Exception:
            self.invalid = True
            raise ModelEmbeddingBindingError(MODEL_EMBED_BINDING_UNAVAILABLE_REASON) from None


@dataclass(frozen=True, slots=True, repr=False, eq=False)
class _ProfileScopedModelEmbeddingRouteCurrentness:
    app_home: Path
    caller_plugin_id: str
    provider_id: str
    model_id: str
    _source_roots: tuple[Path, ...] = field(repr=False)
    _runtime_route: _ExactProviderRuntimeRouteSeal = field(repr=False)
    _static: _ModelEmbeddingStaticEvidence = field(repr=False)
    options_resolver: ModelProviderOptionsResolverReference = field(repr=False)
    options_resolver_callable: Any = field(repr=False, compare=False)
    options_resolver_snapshot: ModelProviderOptionsResolverReference = field(repr=False)
    artifact_identities: tuple[tuple[str, str, tuple[str, ...]], ...] = field(repr=False)
    _publication: _PublishedRuntimeParticipant | None = field(default=None, repr=False)
    _publication_identity: _PublishedRuntimeParticipant | None = field(default=None, repr=False)
    _definition: _PreparedModelEmbeddingDefinition | None = field(default=None, repr=False)
    _metadata_observation: _EmbeddingDefinitionObservation = field(
        default_factory=_EmbeddingDefinitionObservation, repr=False
    )

    def __repr__(self) -> str:
        return "<profile-scoped model embedding route currentness>"


@dataclass(frozen=True, slots=True, repr=False, eq=False)
class _ProfileScopedModelEmbeddingBindingCurrentness:
    binding: ModelEmbeddingOperationBindingContext = field(repr=False)
    _route: _ProfileScopedModelEmbeddingRouteCurrentness = field(repr=False)
    _verified_binding_digest: str = field(repr=False)

    def __repr__(self) -> str:
        return "<profile-scoped model embedding binding currentness>"


@dataclass(frozen=True, slots=True, repr=False, eq=False)
class _PublishedEmbeddingCurrentness:
    """Closed host checks; the supplied callback runs only after the read closes."""

    route: object
    runtime: object
    host_revalidate: object

    def __post_init__(self):
        if type(self.route) is not _ProfileScopedModelEmbeddingRouteCurrentness:
            raise ModelEmbeddingBindingError(MODEL_EMBED_BINDING_UNAVAILABLE_REASON)

    @property
    def publication(self):
        return self.route._publication

    @contextmanager
    def read_scope(self):
        from branespace.app.services.models.provider_options.storage import (
            _PublishedModelCurrentness,
        )

        if type(self.host_revalidate) is _PublishedModelCurrentness:
            with self.host_revalidate.read_scope(), self.publication._currentness_read_scope():
                yield
        else:
            with self.publication._currentness_read_scope():
                yield

    def require_in_session(self, session):
        from branespace.app.services.memory.operation_coordination.active_generation.binding_resolution import (
            _MemoryProfileCallbackCurrentness,
        )
        from branespace.app.services.models.provider_options.storage import (
            _PublishedModelCurrentness,
        )

        if type(self.host_revalidate) in (
            _PublishedModelCurrentness,
            _MemoryProfileCallbackCurrentness,
        ):
            if self.host_revalidate.runtime is not self.runtime:
                raise ModelEmbeddingBindingError(MODEL_EMBED_BINDING_UNAVAILABLE_REASON)
            self.host_revalidate.require_in_session(session)
        from .bindings import _revalidate_profile_scoped_model_embedding_route_currentness

        _revalidate_profile_scoped_model_embedding_route_currentness(
            plugin_source_roots=self.route._source_roots,
            runtime_snapshot=self.runtime,
            route=self.route,
            storage_session=session,
        )
        if session is not None:
            self.route._metadata_observation.require_current(session, self.route)

    def after_read(self):
        from branespace.app.services.memory.operation_coordination.active_generation.binding_resolution import (
            _MemoryProfileCallbackCurrentness,
        )
        from branespace.app.services.models.provider_options.storage import (
            _PublishedModelCurrentness,
        )

        if type(self.host_revalidate) in (
            _PublishedModelCurrentness,
            _MemoryProfileCallbackCurrentness,
        ):
            return
        if self.host_revalidate() is not None:
            raise ModelEmbeddingBindingError(MODEL_EMBED_BINDING_UNAVAILABLE_REASON)

    def __call__(self):
        self.require_in_session(None)
        self.after_read()


@contextmanager
def _route_preparation_read(home, runtime, *, participant=None):
    """One existing admitted read for static route work, never a resolver callback."""
    from branespace.app.services.governance.permissions.storage import permission_read_session

    if type(runtime) is not PluginRuntimeLoadingResult:
        raise ModelEmbeddingBindingError(MODEL_EMBED_BINDING_UNAVAILABLE_REASON)
    publication = runtime._publication_metadata
    if publication is None:
        yield None
        return
    if type(publication) is not RuntimePublicationMetadata or publication.home != resolve_home(
        home
    ):
        raise ModelEmbeddingBindingError(MODEL_EMBED_BINDING_UNAVAILABLE_REASON)
    with (
        participant._currentness_read_scope() if participant is not None else nullcontext(),
        permission_read_session(
            home,
            publication.storage_provider,
            expected_history=publication.history,
        ) as session,
    ):
        yield session
    cleanup = getattr(session, "_fact_cleanup_receipt", None)
    if (
        runtime._publication_metadata is not publication
        or cleanup is not None
        and cleanup.confirmed is not True
    ):
        raise ModelEmbeddingBindingError(MODEL_EMBED_BINDING_UNAVAILABLE_REASON)


def _require_preparation_owner(route, runtime, roots):
    if route._publication is not None:
        route._publication._require_local_identity(
            runtime_snapshot=runtime,
            home=route.app_home,
            plugin_source_roots=roots,
        )


def _unchanged_memory_option_inputs(current):
    """Check the result of a connectionless resolver at a fresh cut of every participating cursor."""
    from branespace.app.runtime.storage.managed_history import has_native_phase_reader
    from branespace.app.services.extensions.runtime.mounted.observations import (
        RuntimePublicationObservation,
        _publication_locks,
    )
    from branespace.app.services.memory.operation_coordination.active_generation.binding_resolution import (
        _MemoryProfileCallbackCurrentness,
    )

    from .bindings import _revalidate_profile_scoped_model_embedding_route_currentness

    host, route, runtime = current.host_revalidate, current.route, current.runtime
    if (
        type(host) is not _MemoryProfileCallbackCurrentness
        or host.runtime is not runtime
        or route._static.authority_snapshot.connection_type_id is not None
    ):
        return False
    metadata = route._metadata_observation
    participants = tuple(dict.fromkeys((route._publication, *host.publications())))
    publication = runtime._publication_metadata
    if (
        metadata.invalid
        or metadata.cursor is None
        or publication is None
        or any(
            type(p) is not _PublishedRuntimeParticipant or p._state.publication is not publication
            for p in participants
        )
        or not has_native_phase_reader(publication.storage_provider)
    ):
        return False
    provider = publication.storage_provider
    acquire = getattr(type(provider), "host_preparation_frontiers", None)
    if acquire is None:
        return False
    for p in participants:
        p._require_local_identity(
            runtime_snapshot=runtime, home=p._home, plugin_source_roots=p._roots
        )
    with _publication_locks(participants):
        cursors = tuple(p._state.cursor for p in participants)
        metadata_cursor = metadata.cursor
    frontiers = tuple(
        dict.fromkeys((*((cursor, True) for cursor in cursors), (metadata_cursor, False)))
    )
    # A reader that already owns storage can need these same participants.
    # Capture the frontiers, release the locks, then validate the returned cut.
    result = acquire(provider, publication.history, frontiers)
    if result is NotImplemented:
        return False
    changes, _ = result
    observed = RuntimePublicationObservation(participants, cursors, (changes,) * len(participants))
    try:
        host.require_observed(observed)
        _revalidate_profile_scoped_model_embedding_route_currentness(
            plugin_source_roots=route._source_roots,
            runtime_snapshot=runtime,
            route=route,
            runtime_observation=observed,
        )
        with _publication_locks(participants):
            observed.finish(publish=False)
            if metadata.cursor != metadata_cursor:
                return False
            metadata.require_observed_current(changes, route)
            metadata.cursor = changes.cursor
    finally:
        observed.close()
    return True


def _resolve_published_memory_embedding_binding(
    *,
    home,
    roots,
    runtime,
    caller_plugin_id,
    provider_id,
    model_id,
    mounted,
    host,
):
    """Join route capture/sealing to the Memory option callback's two reads.

    Only the closed Memory host participant selects this path. The resolver
    runs after the first read closes; the second fresh read precedes accepting
    its result. No transaction or authorization survives the callback.
    """
    from branespace.app.services.memory.operation_coordination.active_generation.binding_resolution import (
        _MemoryProfileCallbackCurrentness,
    )
    from branespace.app.services.models.provider_options.queries import (
        _query_selected_model_provider_options,
        _require_identifier,
        _resolved_model_provider_option,
    )
    from branespace.app.services.models.provider_options.storage import captured_model_provider

    from . import bindings

    if (
        type(host) is not _MemoryProfileCallbackCurrentness
        or type(runtime) is not PluginRuntimeLoadingResult
        or runtime._publication_metadata is None
        or host.runtime is not runtime
    ):
        return None
    authorities = tuple(
        item
        for item in runtime.model_embedding_authorities
        if type(item) is ModelEmbeddingProviderAuthorityDescriptor
        and item.provider_id == provider_id
    )
    if len(authorities) != 1 or authorities[0].connection_type_id is not None:
        return None
    model_id = _require_identifier("model_id", model_id)
    with _route_preparation_read(home, runtime) as session:
        route = bindings._resolve_profile_scoped_model_embedding_route_currentness(
            app_home=resolve_home(home),
            plugin_source_roots=roots,
            runtime_snapshot=runtime,
            caller_plugin_id=caller_plugin_id,
            provider_id=provider_id,
            model_id=model_id,
            mounted_runtime=mounted,
            storage_session=session,
        )
        if route._static.authority_snapshot.connection_type_id is not None:
            # Connection-backed metadata retains its existing credential and
            # connection composition. No provider callback has run yet.
            return None
        current = _PublishedEmbeddingCurrentness(route, runtime, host)
        current.require_in_session(session)
    _require_preparation_owner(route, runtime, roots)
    selected = captured_model_provider(
        provider=route._static.provider_descriptor,
        resolver_reference=route.options_resolver,
        resolver_callable=route.options_resolver_callable,
        authority=route._static.authority_snapshot,
        activation=route._static.provider_activation,
        sidecar=route._static.sidecar,
        provider_artifact_digest=route._static.provider_artifact_facet.provider_artifact_digest,
    )
    reads = 0

    def require_current(*, read_facts=None):
        nonlocal reads
        _require_preparation_owner(route, runtime, roots)
        if reads == 0:
            # The initial closed-host read above already acquired these facts.
            # This local branch has no connection-backed facts to acquire.
            if read_facts is not None and read_facts(None) is not None:
                raise ModelEmbeddingBindingError(MODEL_EMBED_BINDING_UNAVAILABLE_REASON)
        elif reads == 1 and _unchanged_memory_option_inputs(current):
            if read_facts is not None and read_facts(None) is not None:
                raise ModelEmbeddingBindingError(MODEL_EMBED_BINDING_UNAVAILABLE_REASON)
        elif reads == 1:
            with _route_preparation_read(home, runtime, participant=route._publication) as session:
                current.require_in_session(session)
                if read_facts is not None and read_facts(session) is not None:
                    raise ModelEmbeddingBindingError(MODEL_EMBED_BINDING_UNAVAILABLE_REASON)
        else:
            raise ModelEmbeddingBindingError(MODEL_EMBED_BINDING_UNAVAILABLE_REASON)
        reads += 1
        _require_preparation_owner(route, runtime, roots)

    result = _query_selected_model_provider_options(
        app_home=route.app_home,
        plugin_source_roots=roots,
        selected=selected,
        requested_model_id=model_id,
        max_options=1,
        resolver_callable=route.options_resolver_callable,
        revalidate=require_current,
        storage_provider=runtime._publication_metadata.storage_provider,
    )
    if reads != 2:
        raise ModelEmbeddingBindingError(MODEL_EMBED_BINDING_UNAVAILABLE_REASON)
    option = _resolved_model_provider_option(result, model_id=model_id)
    vector_space = bindings._model_embedding_vector_space_from_option(
        option=option,
        model_id=model_id,
        static=route._static,
    )
    binding = bindings._binding_from_profile_route(route, vector_space)
    bindings._require_profile_scoped_model_embedding_binding_matches_route(
        binding=binding, route=route
    )
    seal = _ProfileScopedModelEmbeddingBindingCurrentness(binding, route, binding.digest)
    _require_preparation_owner(route, runtime, roots)
    return binding, seal


def _capture_profile_scoped_model_embedding_route_currentness(
    *,
    home: Path | None,
    plugin_source_roots: Iterable[Path],
    runtime_snapshot: PluginRuntimeLoadingResult,
    caller_plugin_id: str,
    provider_id: str,
    model_id: str,
    mounted_runtime=None,
) -> _ProfileScopedModelEmbeddingRouteCurrentness:
    """Capture the exact static route before any provider callback can run."""
    from . import bindings

    try:
        roots = bindings._profile_scoped_source_roots(plugin_source_roots)
        with _route_preparation_read(home, runtime_snapshot) as session:
            route = bindings._resolve_profile_scoped_model_embedding_route_currentness(
                mounted_runtime=mounted_runtime,
                app_home=resolve_home(home),
                plugin_source_roots=roots,
                runtime_snapshot=runtime_snapshot,
                caller_plugin_id=bindings._require_text("caller_plugin_id", caller_plugin_id),
                provider_id=bindings._require_text("provider_id", provider_id),
                model_id=bindings._require_text("model_id", model_id),
                storage_session=session,
            )
        _require_preparation_owner(route, runtime_snapshot, roots)
        return route
    except ModelEmbeddingBindingError:
        raise
    except AttributeError, OSError, RuntimeError, TypeError, ValueError:
        raise ModelEmbeddingBindingError(MODEL_EMBED_BINDING_UNAVAILABLE_REASON) from None


def _seal_profile_scoped_model_embedding_operation_binding(
    *,
    plugin_source_roots: Iterable[Path],
    runtime_snapshot: PluginRuntimeLoadingResult,
    binding: ModelEmbeddingOperationBindingContext,
    route: _ProfileScopedModelEmbeddingRouteCurrentness,
) -> _ProfileScopedModelEmbeddingBindingCurrentness:
    """Join one returned binding to its pre-callback route without callbacks."""
    from . import bindings

    try:
        if type(route) is not _ProfileScopedModelEmbeddingRouteCurrentness:
            raise ModelEmbeddingBindingError(MODEL_EMBED_BINDING_UNAVAILABLE_REASON)
        roots = tuple(plugin_source_roots)
        with _route_preparation_read(
            route.app_home,
            runtime_snapshot,
            participant=route._publication,
        ) as session:
            bindings._revalidate_profile_scoped_model_embedding_route_currentness(
                plugin_source_roots=roots,
                runtime_snapshot=runtime_snapshot,
                route=route,
                storage_session=session,
            )
            bindings._require_profile_scoped_model_embedding_binding_matches_route(
                binding=binding,
                route=route,
            )
            seal = _ProfileScopedModelEmbeddingBindingCurrentness(
                binding=binding,
                _route=route,
                _verified_binding_digest=binding.digest,
            )
        _require_preparation_owner(route, runtime_snapshot, roots)
        return seal
    except ModelEmbeddingBindingError:
        raise
    except AttributeError, OSError, RuntimeError, TypeError, ValueError:
        raise ModelEmbeddingBindingError(MODEL_EMBED_BINDING_UNAVAILABLE_REASON) from None


def _require_embedding_handler_admission(runtime, roots, child):
    """Validate the exact local handler metadata without opening storage."""
    from branespace.app.services.extensions.runtime import (
        ActiveProviderInspectionResult,
        handler_ready_active_capabilities,
        runtime_inspection_from_loading_result,
    )
    from branespace.kernel.domain.models.model_embedding import (
        MODEL_EMBED_CAPABILITY_NAME,
        MODEL_EMBED_REQUIRED_RISK_CLASS,
    )

    ready = handler_ready_active_capabilities(runtime, capability_name=MODEL_EMBED_CAPABILITY_NAME)
    descriptors = tuple(
        item
        for item in ready.descriptors_for(MODEL_EMBED_CAPABILITY_NAME)
        if item.provider_id == child.binding.provider_id
        and item.provider_plugin_id == child.binding.provider_plugin_id
    )
    inspection = runtime_inspection_from_loading_result(runtime, source_roots=roots)
    providers = tuple(
        item
        for item in inspection.active_providers
        if item.provider_id == child.binding.provider_id
        and item.provider_plugin_id == child.binding.provider_plugin_id
        and item.capability_name == MODEL_EMBED_CAPABILITY_NAME
    )
    if (
        len(descriptors) != 1
        or len(providers) != 1
        or type(providers[0]) is not ActiveProviderInspectionResult
        or providers[0].risk_class != MODEL_EMBED_REQUIRED_RISK_CLASS.value
        or providers[0].handler_registered is not True
        or providers[0].handler_accepts_context is not True
    ):
        raise ModelEmbeddingBindingError(MODEL_EMBED_BINDING_UNAVAILABLE_REASON)


def _prepare_published_embedding_inputs(*, home, roots, child, mounted, parent):
    """Resolve one owned text child's metadata between two fresh observations.

    No parent callback is invoked here. The existing exact parent owner selects
    this composition; arbitrary parent callbacks retain their original path.
    The resolver runs after pre-read cleanup and before the fresh post-read.
    Returned grant state remains preflight evidence, never the later claim.
    """
    from branespace.app.services.extensions.runtime.mounted.mount import MountedPluginRuntime
    from branespace.app.services.extensions.runtime.mounted.mounted_currentness import (
        _require_mounted_runtime_current,
    )
    from branespace.app.services.models.provider_options.queries import (
        _query_selected_model_provider_options,
        _resolved_model_provider_option,
    )
    from branespace.app.services.models.provider_options.storage import captured_model_provider

    from . import bindings
    from .bound_storage import _EmbeddingParentRead, _exact_grant_state
    from .bound_types import _scope_from_binding

    if (
        type(parent) is not _EmbeddingParentRead
        or parent.before_read is not None
        or not callable(parent.acquire_writer)
        or type(mounted) is not MountedPluginRuntime
        or type(child.binding) is not ModelEmbeddingOperationBindingContext
        or child.binding.connection_type_id is not None
    ):
        return None
    runtime = mounted.loading_result_for_host(app_home=home, source_roots=roots)
    if type(runtime) is not PluginRuntimeLoadingResult or runtime._publication_metadata is None:
        return None
    try:
        with _route_preparation_read(home, runtime) as session:
            if (
                _require_mounted_runtime_current(
                    home=home,
                    plugin_source_roots=roots,
                    mounted_runtime=mounted,
                    selected_plugin_ids=(
                        child.binding.caller_plugin_id,
                        child.binding.provider_plugin_id,
                    ),
                    storage_session=session,
                )
                is not runtime
            ):
                raise ValueError("Embedding runtime changed.")
            route = bindings._resolve_profile_scoped_model_embedding_route_currentness(
                app_home=home,
                plugin_source_roots=roots,
                runtime_snapshot=runtime,
                caller_plugin_id=child.binding.caller_plugin_id,
                provider_id=child.binding.provider_id,
                model_id=child.binding.model_id,
                mounted_runtime=mounted,
                storage_session=session,
            )
            route._metadata_observation.require_current(session, route)
        _require_preparation_owner(route, runtime, roots)
        if route._static.authority_snapshot.connection_type_id is not None:
            # Connection selection has its own read boundary. Keep its original
            # composition; no resolver has run and no grant was released here.
            return None
        selected = captured_model_provider(
            provider=route._static.provider_descriptor,
            resolver_reference=route.options_resolver,
            resolver_callable=route.options_resolver_callable,
            authority=route._static.authority_snapshot,
            activation=route._static.provider_activation,
            sidecar=route._static.sidecar,
            provider_artifact_digest=route._static.provider_artifact_facet.provider_artifact_digest,
        )

        def require_local_owner(*, read_facts=None):
            # These checks fence the callback's local lifetime. Database facts
            # are owned by the acknowledged read above and the fresh read below.
            _require_preparation_owner(route, runtime, roots)
            if read_facts is not None:
                # This branch admits no connection-backed binding. Honor the
                # options reader's callback; any added fact uses its ordinary
                # fresh reader instead of pretending to own a native session.
                read_facts(None)
                _require_preparation_owner(route, runtime, roots)

        result = _query_selected_model_provider_options(
            app_home=home,
            plugin_source_roots=roots,
            selected=selected,
            requested_model_id=route.model_id,
            max_options=1,
            resolver_callable=route.options_resolver_callable,
            revalidate=require_local_owner,
            storage_provider=runtime._publication_metadata.storage_provider,
        )
        option = _resolved_model_provider_option(result, model_id=route.model_id)
        vector_space = bindings._model_embedding_vector_space_from_option(
            option=option,
            model_id=route.model_id,
            static=route._static,
        )
        binding = bindings._binding_from_profile_route(route, vector_space)
        grant = None
        with _route_preparation_read(home, runtime, participant=route._publication) as session:
            bindings._revalidate_profile_scoped_model_embedding_route_currentness(
                plugin_source_roots=roots,
                runtime_snapshot=runtime,
                route=route,
                storage_session=session,
            )
            route._metadata_observation.require_current(session, route)
            bindings._require_profile_scoped_model_embedding_binding_matches_route(
                binding=binding,
                route=route,
            )
            seal = _ProfileScopedModelEmbeddingBindingCurrentness(binding, route, binding.digest)
            _require_embedding_handler_admission(runtime, roots, child)
            if binding == child.binding and _scope_from_binding(binding) == child.authority_scope:
                grant = _exact_grant_state(
                    app_home=home,
                    child=child,
                    runtime_snapshot=runtime,
                    _session=session,
                )
        _require_preparation_owner(route, runtime, roots)
        # Compatibility, if needed, still owns its historical checks and its
        # later fresh grant read. Never run the options resolver a second time.
        return runtime, binding, seal, grant
    except ModelEmbeddingBindingError:
        raise
    except AttributeError, OSError, RuntimeError, TypeError, ValueError:
        raise ModelEmbeddingBindingError(MODEL_EMBED_BINDING_UNAVAILABLE_REASON) from None
