from __future__ import annotations

import json
import sys
from collections import Counter
from contextlib import contextmanager
from dataclasses import replace
from pathlib import Path
from typing import Any

from branespace.app.runtime.plugins.artifacts import verify_plugin_runtime_artifact_stage
from branespace.app.runtime.plugins.sources import discover_source_plugins
from branespace.app.services.extensions.runtime import (
    ActivatedPluginManifestDigest,
    ModelEmbeddingProviderAuthorityDescriptor,
    ModelProviderOptionsResolverReference,
    PluginRuntimeLoadResult,
    PluginRuntimeLoadState,
    ProviderContractSidecarResult,
    ProviderHandlerReference,
    load_plugin_runtime_providers,
)
from branespace.app.services.extensions.runtime.mounted.publication_metadata import (
    RuntimePublicationMetadata,
)
from branespace.app.services.models.embedding import binding_evidence, bindings
from branespace.kernel.domain.governance.permissions import RiskClass
from branespace.kernel.domain.models.model_embedding import MODEL_EMBED_CAPABILITY_NAME
from branespace.kernel.services.capabilities.registry import (
    ActiveCapabilityProviderDescriptor,
    ActiveCapabilityRegistry,
    ActivePluginDescriptor,
)
from branespace.kernel.services.extensions.plugins.capability_contract_catalog import (
    DeclaredCapabilityContractCatalog,
)
from tests.support.models.embedding_provider import (
    FIXTURE_CALLER_PLUGIN_ID,
    FIXTURE_PROVIDER_ID,
    FIXTURE_PROVIDER_PLUGIN_ID,
    MODEL_EMBED_CONTRACT_DIGEST,
    MODEL_EMBED_CONTRACT_ID,
    MODEL_EMBED_CONTRACT_STEWARD_PLUGIN_ID,
    ModelEmbeddingProviderFixture,
    _copy_contract_steward,
    _write_caller_plugin,
    _write_provider_plugin,
)
from tests.support.plugins.lifecycle import install_enable_activate_plugin
from tests.support.substrate.home import initialized_home

_OTHER_DIGEST = "sha256:" + "f" * 64
_UNRELATED_PLUGIN_ID = "ai.branespace.fixture.unrelated_embedding_provider"
_UNRELATED_PROVIDER_ID = _UNRELATED_PLUGIN_ID + ".provider"


class _HostileUnrelatedEntry:
    def __getattribute__(self, _name: str) -> Any:
        raise AssertionError("unrelated hostile route entry was inspected")


def _runtime(fixture: ModelEmbeddingProviderFixture):
    return load_plugin_runtime_providers(
        home=fixture.app_home,
        plugin_source_roots=(fixture.plugin_source_root,),
    )


def _build_profile_embedding_fixture(root: Path) -> ModelEmbeddingProviderFixture:
    app_home = initialized_home(root)
    plugin_source_root = root / "plugins"
    _copy_contract_steward(plugin_source_root)
    provider_call_log_path = root / "model-embedding-provider-calls.log"
    provider_manifest_path = _write_provider_plugin(
        plugin_source_root,
        provider_call_log_path=provider_call_log_path,
        behavior="valid",
    )
    caller_manifest_path = _write_caller_plugin(plugin_source_root)
    caller_manifest = json.loads(caller_manifest_path.read_text(encoding="utf-8"))
    caller_manifest["entrypoints"] = {"python": "runtime:register"}
    caller_manifest["runtime_artifacts"] = ["runtime.py"]
    caller_manifest_path.write_text(
        json.dumps(caller_manifest, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    (caller_manifest_path.parent / "runtime.py").write_text(
        "def register(_context):\n    return None\n",
        encoding="utf-8",
    )
    install_enable_activate_plugin(
        app_home,
        FIXTURE_PROVIDER_PLUGIN_ID,
        plugin_source_root,
    )
    install_enable_activate_plugin(
        app_home,
        FIXTURE_CALLER_PLUGIN_ID,
        plugin_source_root,
    )
    return ModelEmbeddingProviderFixture(
        app_home=app_home,
        plugin_source_root=plugin_source_root,
        provider_manifest_path=provider_manifest_path,
        caller_manifest_path=caller_manifest_path,
        provider_call_log_path=provider_call_log_path,
    )


def _selected_provider(runtime: Any) -> ActiveCapabilityProviderDescriptor:
    return next(
        item
        for item in runtime.active_capabilities.descriptors_for(MODEL_EMBED_CAPABILITY_NAME)
        if item.provider_id == FIXTURE_PROVIDER_ID
    )


def _registry_with_selected(
    selected: ActiveCapabilityProviderDescriptor,
    *,
    unrelated_provider_id: str | None = None,
) -> ActiveCapabilityRegistry:
    providers = [selected]
    if unrelated_provider_id is not None:
        providers.append(
            ActiveCapabilityProviderDescriptor(
                provider_id=unrelated_provider_id,
                provider_plugin_id=_UNRELATED_PLUGIN_ID,
                capability_name=MODEL_EMBED_CAPABILITY_NAME,
                risk_class=RiskClass.HIGH,
            )
        )
    registry = ActiveCapabilityRegistry.from_descriptors(
        active_plugins=(
            ActivePluginDescriptor(
                plugin_id=FIXTURE_CALLER_PLUGIN_ID,
                required_capabilities=(MODEL_EMBED_CAPABILITY_NAME,),
            ),
            ActivePluginDescriptor(plugin_id=FIXTURE_PROVIDER_PLUGIN_ID),
            ActivePluginDescriptor(plugin_id=_UNRELATED_PLUGIN_ID),
        ),
        providers=providers,
    )
    registry.seal()
    return registry


def _with_unrelated_route_noise(runtime: Any):
    selected = _selected_provider(runtime)

    def unrelated_handler(_request: Any, _context: Any) -> None:
        raise AssertionError("unrelated handler must not run")

    def unrelated_options(_query: Any, _context: Any) -> None:
        raise AssertionError("unrelated options resolver must not run")

    unrelated_sidecar = ProviderContractSidecarResult(
        provider_id=_UNRELATED_PROVIDER_ID,
        provider_plugin_id=_UNRELATED_PLUGIN_ID,
        capability_name=MODEL_EMBED_CAPABILITY_NAME,
        activated_manifest_digest=_OTHER_DIGEST,
        runtime_artifact_revision=_OTHER_DIGEST,
        steward_plugin_id=MODEL_EMBED_CONTRACT_STEWARD_PLUGIN_ID,
        contract_id=MODEL_EMBED_CONTRACT_ID,
        contract_digest=MODEL_EMBED_CONTRACT_DIGEST,
    )
    hostile = _HostileUnrelatedEntry()
    return replace(
        runtime,
        active_capabilities=_registry_with_selected(
            selected,
            unrelated_provider_id=_UNRELATED_PROVIDER_ID,
        ),
        activated_manifest_digests=(
            *runtime.activated_manifest_digests,
            ActivatedPluginManifestDigest(
                plugin_id=_UNRELATED_PLUGIN_ID,
                manifest_digest=_OTHER_DIGEST,
                runtime_artifact_revision=_OTHER_DIGEST,
            ),
            hostile,
        ),
        provider_handlers=(
            *runtime.provider_handlers,
            ProviderHandlerReference(
                provider_id=_UNRELATED_PROVIDER_ID,
                provider_plugin_id=_UNRELATED_PLUGIN_ID,
                capability_name=MODEL_EMBED_CAPABILITY_NAME,
                handler=unrelated_handler,
            ),
            hostile,
        ),
        provider_contract_sidecars=(
            *runtime.provider_contract_sidecars,
            unrelated_sidecar,
            hostile,
        ),
        model_embedding_authorities=(
            *runtime.model_embedding_authorities,
            ModelEmbeddingProviderAuthorityDescriptor(
                provider_id=_UNRELATED_PROVIDER_ID,
                provider_plugin_id=_UNRELATED_PLUGIN_ID,
                provider_class="unrelated",
                data_egress_class="none",
            ),
            hostile,
        ),
        model_provider_option_resolvers=(
            *runtime.model_provider_option_resolvers,
            ModelProviderOptionsResolverReference(
                provider_id=_UNRELATED_PROVIDER_ID,
                provider_plugin_id=_UNRELATED_PLUGIN_ID,
                capability_name=MODEL_EMBED_CAPABILITY_NAME,
                resolver=unrelated_options,
            ),
            hostile,
        ),
        plugin_results=(
            *runtime.plugin_results,
            PluginRuntimeLoadResult(
                plugin_id=_UNRELATED_PLUGIN_ID,
                state=PluginRuntimeLoadState.LOADED,
                detail="unrelated",
                provider_ids=(_UNRELATED_PROVIDER_ID,),
                provider_handler_ids=(_UNRELATED_PROVIDER_ID,),
                provider_contract_sidecars=(unrelated_sidecar,),
            ),
            hostile,
        ),
    )


@contextmanager
def measure_route_work():
    subjects = {
        DeclaredCapabilityContractCatalog.from_source_records.__func__.__code__: "catalog_compilation",
        binding_evidence.declared_contract_catalog.__code__: "catalog_lookup",
        discover_source_plugins.__code__: "discovery",
        verify_plugin_runtime_artifact_stage.__code__: "stage",
        RuntimePublicationMetadata.source_discovery.__code__: "source_materializer",
        RuntimePublicationMetadata.materialize_activation_candidates.__code__: "activation_materializer",
        bindings._resolve_model_provider_option_with_captured_resolver.__code__: "options",
        bindings._resolve_model_embedding_static_evidence.__code__: "static",
        binding_evidence._contract_package_integrity_matches.__code__: "package_integrity",
        binding_evidence.manifest_contract_digest.__code__: "manifest_digest",
    }
    counts = Counter()
    previous = sys.getprofile()

    def profile(frame, event, argument):
        if event == "call" and frame.f_code in subjects:
            counts[subjects[frame.f_code]] += 1
        if previous is not None:
            previous(frame, event, argument)

    sys.setprofile(profile)
    try:
        yield counts
    finally:
        sys.setprofile(previous)
