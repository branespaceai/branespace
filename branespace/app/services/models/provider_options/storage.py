"""Pin storage and runtime evidence for transient model-option inspection."""

from branespace.app.services.extensions.runtime.mounted.mounted_currentness import (
    _capture_published_runtime_participant,
)
from branespace.app.services.governance.permissions.storage import (
    permission_read_session,
    select_permission_storage,
)
from branespace.bootstrap.home.paths import resolve_home
from branespace.kernel.ports.governance.permissions import PermissionGrantReadError

from .dtos import MODEL_PROVIDER_OPTIONS_UNAVAILABLE_REASON, ModelProviderOptionsError


def select_model_options_storage(home, storage_provider=None):
    try:
        return select_permission_storage(home, storage_provider)
    except PermissionGrantReadError:
        raise ModelProviderOptionsError(MODEL_PROVIDER_OPTIONS_UNAVAILABLE_REASON) from None


def model_options_storage(home, runtime_snapshot, storage_provider=None, *, revalidate=None):
    publication = runtime_snapshot._publication_metadata
    if (
        publication is None
        or publication.home != resolve_home(home)
        or publication.history is None
        or publication.storage_provider is None
    ):
        raise ModelProviderOptionsError(MODEL_PROVIDER_OPTIONS_UNAVAILABLE_REASON)
    provider = publication.storage_provider if storage_provider is None else storage_provider

    def require_current():
        try:
            with permission_read_session(
                home,
                provider,
                # A captured route supplies its own dependency-scoped runtime
                # check. Keep namespace-wide invalidation for uncaptured reads.
                runtime_loading_result=runtime_snapshot if revalidate is None else None,
            ) as session:
                session.require_coherent_read()
                session.history.require_current(publication.history)
            if revalidate is not None and revalidate() is not None:
                raise ModelProviderOptionsError(MODEL_PROVIDER_OPTIONS_UNAVAILABLE_REASON)
        except Exception:
            raise ModelProviderOptionsError(MODEL_PROVIDER_OPTIONS_UNAVAILABLE_REASON) from None

    return provider, require_current


def model_options_inputs(home, runtime_snapshot, storage_provider=None, **inputs):
    provider, revalidate = model_options_storage(
        home, runtime_snapshot, storage_provider, revalidate=inputs.get("revalidate")
    )
    return {**inputs, "storage_provider": provider, "revalidate": revalidate}


def published_model_inputs(app_home, source_roots, runtime, selected, *, mounted_runtime=None):
    publication = _capture_published_runtime_participant(
        home=app_home,
        plugin_source_roots=source_roots,
        runtime_snapshot=runtime,
        selected_plugin_ids=(selected.provider.provider_plugin_id,),
        mounted_runtime=mounted_runtime,
    )
    if publication is None:
        return {}
    discovery, candidates = publication._source_inputs()
    return {
        "_source_discovery": discovery,
        "_activation_candidates": candidates,
        "revalidate": lambda: publication._require_current(
            runtime_snapshot=runtime, home=app_home, plugin_source_roots=source_roots
        ),
    }
