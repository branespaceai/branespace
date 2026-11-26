"""Pin storage and runtime evidence for transient model-option inspection."""

from contextlib import contextmanager, nullcontext
from dataclasses import dataclass

from branespace.app.services.extensions.runtime.mounted.mounted_currentness import (
    _PublishedRuntimeParticipant,
    _retain_published_runtime_participant,
)
from branespace.app.services.governance.permissions.storage import (
    permission_read_session,
    permission_storage_scope,
)
from branespace.bootstrap.home.paths import resolve_home
from branespace.kernel.ports.governance.permissions import PermissionGrantReadError

from .dtos import MODEL_PROVIDER_OPTIONS_UNAVAILABLE_REASON, ModelProviderOptionsError


@dataclass(frozen=True, slots=True)
class _PublishedModelCurrentness:
    """Host publication checks that can consume the model read's own inputs.

    This closed implementation runs no provider callback. Generic revalidation
    callables still run after the storage snapshot closes.
    """

    publication: object
    runtime: object
    home: object
    roots: tuple

    def __post_init__(self):
        if type(self.publication) is not _PublishedRuntimeParticipant:
            raise ModelProviderOptionsError(MODEL_PROVIDER_OPTIONS_UNAVAILABLE_REASON)

    def __call__(self):
        return self.require_in_session(None)

    def read_scope(self):
        return self.publication._currentness_read_scope()

    def require_in_session(self, session):
        return self.publication._require_current(
            runtime_snapshot=self.runtime,
            home=self.home,
            plugin_source_roots=self.roots,
            storage_session=session,
        )


@contextmanager
def model_options_storage_scope(home, storage_provider=None):
    try:
        with permission_storage_scope(home, storage_provider) as provider:
            yield provider
    except PermissionGrantReadError:
        raise ModelProviderOptionsError(MODEL_PROVIDER_OPTIONS_UNAVAILABLE_REASON) from None


def model_options_storage(home, runtime_snapshot, storage_provider=None, *, revalidate=None):
    from branespace.app.services.models.embedding.currentness import _PublishedEmbeddingCurrentness

    publication = runtime_snapshot._publication_metadata
    if (
        publication is None
        or publication.home != resolve_home(home)
        or publication.history is None
        or publication.storage_provider is None
    ):
        raise ModelProviderOptionsError(MODEL_PROVIDER_OPTIONS_UNAVAILABLE_REASON)
    provider = publication.storage_provider if storage_provider is None else storage_provider
    shared_publication = (
        type(revalidate) in (_PublishedModelCurrentness, _PublishedEmbeddingCurrentness)
        and revalidate.publication is not None
        and revalidate.runtime is runtime_snapshot
        and provider is publication.storage_provider
    )

    def require_current(*, read_facts=None):
        try:
            with (
                revalidate.read_scope() if shared_publication else nullcontext(),
                permission_read_session(
                    home,
                    provider,
                    # A captured route supplies its own dependency-scoped runtime
                    # check. Keep namespace-wide invalidation for uncaptured reads.
                    runtime_loading_result=runtime_snapshot if revalidate is None else None,
                    expected_history=publication.history,
                ) as session,
            ):
                session.require_coherent_read()
                session.require_observed_history(publication.history)
                if shared_publication and revalidate.require_in_session(session) is not None:
                    raise ModelProviderOptionsError(MODEL_PROVIDER_OPTIONS_UNAVAILABLE_REASON)
                # Host composition may join pure facts to this exact read. Provider
                # resolvers still run only after the phase and its confirmation retire.
                if read_facts is not None and read_facts(session) is not None:
                    raise ModelProviderOptionsError(MODEL_PROVIDER_OPTIONS_UNAVAILABLE_REASON)
            if shared_publication and type(revalidate) is _PublishedEmbeddingCurrentness:
                revalidate.after_read()
            if not shared_publication and revalidate is not None and revalidate() is not None:
                raise ModelProviderOptionsError(MODEL_PROVIDER_OPTIONS_UNAVAILABLE_REASON)
        except Exception:
            raise ModelProviderOptionsError(MODEL_PROVIDER_OPTIONS_UNAVAILABLE_REASON) from None

    return provider, require_current


def model_options_inputs(home, runtime_snapshot, storage_provider=None, **inputs):
    provider, revalidate = model_options_storage(
        home, runtime_snapshot, storage_provider, revalidate=inputs.get("revalidate")
    )
    return {**inputs, "storage_provider": provider, "revalidate": revalidate}


def published_model_currentness(app_home, source_roots, runtime, plugin_ids, *, mounted_runtime):
    publication = _retain_published_runtime_participant(
        home=app_home,
        plugin_source_roots=source_roots,
        runtime_snapshot=runtime,
        selected_plugin_ids=plugin_ids,
        mounted_runtime=mounted_runtime,
    )
    if publication is None:
        return None
    return _PublishedModelCurrentness(publication, runtime, app_home, tuple(source_roots))


def published_model_inputs(app_home, source_roots, runtime, selected, *, mounted_runtime=None):
    # These are inert route inputs. model_options_storage owns the fresh
    # admission before any resolver, connection or credential access.
    currentness = published_model_currentness(
        app_home,
        source_roots,
        runtime,
        (selected.provider.provider_plugin_id,),
        mounted_runtime=mounted_runtime,
    )
    if currentness is None:
        return {}
    discovery, candidates = currentness.publication._connection_inputs(
        selected.authority.connection_type_id
    )
    return {
        "_source_discovery": discovery,
        "_activation_candidates": candidates,
        "revalidate": currentness,
    }


def captured_model_provider(
    *,
    provider,
    resolver_reference,
    resolver_callable,
    authority,
    activation,
    sidecar,
    provider_artifact_digest,
):
    """Materialize the exact captured resolver inputs; acquire no authority."""
    from branespace.app.services.extensions.runtime import (
        ActivatedPluginManifestDigest,
        ModelEmbeddingProviderAuthorityDescriptor,
        ModelProviderOptionsResolverReference,
        ProviderContractSidecarResult,
    )
    from branespace.kernel.services.capabilities.registry import ActiveCapabilityProviderDescriptor

    from .queries import _SelectedModelProvider

    if (
        type(provider) is not ActiveCapabilityProviderDescriptor
        or type(resolver_reference) is not ModelProviderOptionsResolverReference
        or type(authority) is not ModelEmbeddingProviderAuthorityDescriptor
        or type(activation) is not ActivatedPluginManifestDigest
        or type(sidecar) is not ProviderContractSidecarResult
        or object.__getattribute__(resolver_reference, "resolver") is not resolver_callable
    ):
        raise ModelProviderOptionsError(MODEL_PROVIDER_OPTIONS_UNAVAILABLE_REASON)
    return _SelectedModelProvider(
        provider=provider,
        resolver=resolver_reference,
        authority=authority,
        activation=activation,
        sidecars=(sidecar,),
        provider_artifact_digest=provider_artifact_digest,
    )
