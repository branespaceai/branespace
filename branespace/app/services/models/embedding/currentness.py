"""Keep the embedding route's host facts within the model read's own phase."""

from collections.abc import Iterable
from contextlib import contextmanager, nullcontext
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from branespace.app.services.extensions.runtime import (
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
            if self.invalid or changes.invalidate_all or any(
                (kind in {"plugin", "plugin_runtime"} and value in selected)
                or (kind in {"connection", "connection_type"}
                    and route._static.authority_snapshot.connection_type_id is not None)
                for kind, value in changes.changed_keys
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
        from branespace.app.services.models.provider_options.storage import (
            _PublishedModelCurrentness,
        )

        if type(self.host_revalidate) is _PublishedModelCurrentness:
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
        from branespace.app.services.models.provider_options.storage import (
            _PublishedModelCurrentness,
        )

        if type(self.host_revalidate) is _PublishedModelCurrentness:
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
    if type(publication) is not RuntimePublicationMetadata or publication.home != resolve_home(home):
        raise ModelEmbeddingBindingError(MODEL_EMBED_BINDING_UNAVAILABLE_REASON)
    with (
        participant._currentness_read_scope() if participant is not None else nullcontext(),
        permission_read_session(
            home, publication.storage_provider, expected_history=publication.history,
        ) as session,
    ):
        yield session
    cleanup = getattr(session, "_fact_cleanup_receipt", None)
    if (
        runtime._publication_metadata is not publication
        or cleanup is not None and cleanup.confirmed is not True
    ):
        raise ModelEmbeddingBindingError(MODEL_EMBED_BINDING_UNAVAILABLE_REASON)


def _require_preparation_owner(route, runtime, roots):
    if route._publication is not None:
        route._publication._require_local_identity(
            runtime_snapshot=runtime, home=route.app_home, plugin_source_roots=roots,
        )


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
            route.app_home, runtime_snapshot, participant=route._publication,
        ) as session:
            bindings._revalidate_profile_scoped_model_embedding_route_currentness(
                plugin_source_roots=roots, runtime_snapshot=runtime_snapshot,
                route=route, storage_session=session,
            )
            bindings._require_profile_scoped_model_embedding_binding_matches_route(
                binding=binding, route=route,
            )
            seal = _ProfileScopedModelEmbeddingBindingCurrentness(
                binding=binding, _route=route, _verified_binding_digest=binding.digest,
            )
        _require_preparation_owner(route, runtime_snapshot, roots)
        return seal
    except ModelEmbeddingBindingError:
        raise
    except AttributeError, OSError, RuntimeError, TypeError, ValueError:
        raise ModelEmbeddingBindingError(MODEL_EMBED_BINDING_UNAVAILABLE_REASON) from None
