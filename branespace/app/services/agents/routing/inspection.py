"""Resolve exact router and classifier identities without invoking either provider."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from branespace.app.services.extensions.runtime import load_plugin_runtime_providers
from branespace.app.services.extensions.runtime.loading.queries import (
    _revalidate_exact_provider_runtime_route,
    _seal_exact_provider_runtime_route,
)
from branespace.app.services.extensions.runtime.mounted.mounted_currentness import (
    _capture_published_runtime_participant,
)
from branespace.app.services.governance.permissions.storage import runtime_authority_snapshot
from branespace.kernel.domain.agents.routing.contract import (
    PROFILE_ROUTING_CAPABILITY_NAME,
    PROFILE_ROUTING_CONTRACT_DIGEST,
    PROFILE_ROUTING_CONTRACT_ID,
    PROFILE_ROUTING_CONTRACT_STEWARD_PLUGIN_ID,
    PROFILE_ROUTING_REQUIRED_RISK_CLASS,
)
from branespace.kernel.domain.extensions.plugin_settings import validate_plugin_settings_document
from branespace.kernel.domain.governance.permissions import RiskClass
from branespace.kernel.domain.models.model_inference import (
    MODEL_INFER_CONTRACT_STEWARD_PLUGIN_ID,
    MODEL_INFER_STRUCTURED_CONTRACT_DIGEST,
    MODEL_INFER_STRUCTURED_CONTRACT_ID,
)
from branespace.kernel.domain.models.model_inference_authority import ModelInferenceAuthorityScope
from branespace.kernel.domain.substrate.json_values import freeze_json_like
from branespace.kernel.ports.agents.conversation_storage import ConversationStorageProvider
from branespace.kernel.services.extensions.plugins.activation import manifest_contract_digest


class RouterBindingUnavailable(ValueError):
    """Fixed diagnostic which contains no settings or private routing inputs."""


@dataclass(frozen=True, slots=True, repr=False)
class RouterClassifierBinding:
    provider_id: str
    provider_plugin_id: str
    model_id: str
    authority_scope: ModelInferenceAuthorityScope
    risk_class: RiskClass
    route: Any = field(repr=False)


@dataclass(frozen=True, slots=True, repr=False)
class RouterBinding:
    provider_id: str
    plugin_id: str
    display_name: str
    manifest_digest: str
    runtime_artifact_revision: str
    settings_revision: str | None
    plugin_settings: Mapping[str, Any] = field(repr=False)
    classifier: RouterClassifierBinding | None
    route: Any = field(repr=False)
    runtime: Any = field(repr=False)
    publication: Any = field(repr=False)
    home: Path = field(repr=False)
    source_roots: tuple[Path, ...] = field(repr=False)
    storage_provider: ConversationStorageProvider = field(repr=False)

    def require_current(self, session, *, scope=None):
        self.require_runtime_current(
            self.home, self.source_roots, storage_session=session, transaction_scope=scope
        )
        self.require_session_current(session, scope=scope)

    def require_session_current(self, session, *, scope=None):
        """Check canonical publication/settings using only the caller's snapshot.

        Runtime observation joins this snapshot and uses the immutable
        publication cursor, without borrowing or advancing another reader.
        """
        publication = self.runtime._publication_metadata
        if (
            publication is None
            or publication.storage_provider is not self.storage_provider
            or publication.home != self.home
            or publication.history is None
        ):
            raise RouterBindingUnavailable("Router storage currentness is unavailable.")
        session.require_coherent_read()
        session.history.require_current(publication.history, scope=scope)
        if scope is None:
            changes = session.preparation_changes.read(cursor=publication.cursor, runtime_only=True)
            if changes.invalidate_all or changes.changed_keys:
                raise RouterBindingUnavailable("Router runtime changed.")
        else:
            session.preparation_changes.require_runtime_current(publication.cursor, scope=scope)
        snapshot = session.settings.get(plugin_id=self.plugin_id)
        if (None if snapshot is None else snapshot.revision) != self.settings_revision:
            raise RouterBindingUnavailable("Router settings changed.")
        if snapshot is not None and (
            snapshot.manifest_digest != self.manifest_digest
            or snapshot.settings != self.plugin_settings["settings"]
        ):
            raise RouterBindingUnavailable("Router settings changed.")

    def require_runtime_current(
        self, home, plugin_source_roots=(), *, storage_session=None, transaction_scope=None
    ):
        _revalidate_exact_provider_runtime_route(runtime_snapshot=self.runtime, seal=self.route)
        if self.classifier is not None:
            _revalidate_exact_provider_runtime_route(
                runtime_snapshot=self.runtime, seal=self.classifier.route
            )
        if self.publication is None:
            raise RouterBindingUnavailable("Router runtime currentness is unavailable.")
        self.publication._require_current(
            runtime_snapshot=self.runtime,
            home=home,
            plugin_source_roots=plugin_source_roots,
            storage_session=storage_session,
            transaction_scope=transaction_scope,
        )


def _runtime(home, roots, mounted, *, storage_provider):
    if storage_provider is None:
        raise TypeError("Routing inspection requires a storage provider.")
    if mounted is not None:
        result = mounted.loading_result_for_host(app_home=home, source_roots=roots)
        if result is None:
            raise RouterBindingUnavailable("Router runtime is unavailable.")
        return result
    return load_plugin_runtime_providers(
        home=home, plugin_source_roots=roots, storage_provider=storage_provider
    )


def inspect_router_binding(
    home: Path,
    router_provider_id: str,
    plugin_source_roots: tuple[Path, ...] = (),
    mounted_runtime=None,
    *,
    storage_provider: ConversationStorageProvider,
    storage_session=None,
    transaction_scope=None,
) -> RouterBinding:
    roots = tuple(Path(root) for root in plugin_source_roots)
    runtime = _runtime(Path(home), roots, mounted_runtime, storage_provider=storage_provider)
    try:
        (provider,) = (
            item
            for item in runtime.active_capabilities.descriptors_for(PROFILE_ROUTING_CAPABILITY_NAME)
            if item.provider_id == router_provider_id
        )
        route = _seal_exact_provider_runtime_route(
            runtime_snapshot=runtime,
            provider_id=provider.provider_id,
            provider_plugin_id=provider.provider_plugin_id,
            capability_name=PROFILE_ROUTING_CAPABILITY_NAME,
            risk_class=PROFILE_ROUTING_REQUIRED_RISK_CLASS,
            contract_steward_plugin_id=PROFILE_ROUTING_CONTRACT_STEWARD_PLUGIN_ID,
            contract_id=PROFILE_ROUTING_CONTRACT_ID,
            contract_digest=PROFILE_ROUTING_CONTRACT_DIGEST,
            require_context=True,
        )
        activation = route._activation
        manifest = _manifest(runtime, activation)
        with runtime_authority_snapshot(
            home=home,
            runtime_loading_result=runtime,
            storage_provider=storage_provider,
            storage_session=storage_session,
            transaction_scope=transaction_scope,
        ) as session:
            snapshot = session.settings.get(plugin_id=activation.plugin_id)
            if snapshot is not None and (
                snapshot.plugin_version != manifest.version
                or snapshot.manifest_digest != activation.manifest_digest
            ):
                raise ValueError
            settings = {} if snapshot is None else snapshot.settings
            schema = manifest.settings_schema
            if schema:
                validated = validate_plugin_settings_document(settings, schema)
                if _classifier_selector_count(schema) > 1:
                    raise ValueError
                settings = validated.settings
                selectors = tuple(
                    item
                    for item in validated.model_selectors
                    if item.capability_name == "model.infer"
                )
            elif settings:
                raise ValueError
            else:
                selectors = ()
            if len(selectors) > 1:
                raise ValueError
            classifier = None if not selectors else _classifier(runtime, selectors[0])
            selected = (activation.plugin_id,)
            if classifier is not None:
                selected += (classifier.provider_plugin_id,)
            publication = _capture_published_runtime_participant(
                home=home,
                plugin_source_roots=roots,
                runtime_snapshot=runtime,
                selected_plugin_ids=tuple(dict.fromkeys(selected)),
                mounted_runtime=mounted_runtime,
                storage_session=session,
                transaction_scope=transaction_scope,
            )
            return RouterBinding(
                provider_id=provider.provider_id,
                plugin_id=activation.plugin_id,
                display_name=manifest.name,
                manifest_digest=activation.manifest_digest,
                runtime_artifact_revision=activation.runtime_artifact_revision,
                settings_revision=None if snapshot is None else snapshot.revision,
                plugin_settings=freeze_json_like({"settings": settings}),
                classifier=classifier,
                route=route,
                runtime=runtime,
                publication=publication,
                home=Path(home),
                source_roots=roots,
                storage_provider=storage_provider,
            )
    except Exception:
        raise RouterBindingUnavailable("Router binding is unavailable.") from None


def _manifest(runtime, activation):
    # Mounted publication already verified these inert bytes. Do not rediscover or
    # hash every plugin on each message or while holding a database transaction.
    matches = tuple(
        candidate.manifest
        for candidate in runtime._published_activation_candidates
        if candidate.manifest is not None
        and candidate.plugin_id == activation.plugin_id
        and manifest_contract_digest(candidate.manifest) == activation.manifest_digest
    )
    if len(matches) != 1:
        raise ValueError
    return matches[0]


def _classifier_selector_count(value):
    if not isinstance(value, Mapping):
        return 0
    annotation = value.get("x-branespace-options")
    count = int(
        isinstance(annotation, Mapping)
        and annotation.get("kind") == "capability-model-selector"
        and annotation.get("capability") == "model.infer"
    )
    properties = value.get("properties", {})
    if isinstance(properties, Mapping):
        count += sum(_classifier_selector_count(child) for child in properties.values())
    count += _classifier_selector_count(value.get("items"))
    return count


def _classifier(runtime, selector):
    (provider,) = (
        item
        for item in runtime.active_capabilities.descriptors_for("model.infer")
        if item.provider_id == selector.provider_id
    )
    (authority,) = (
        item
        for item in runtime.model_inference_authorities
        if item.provider_id == provider.provider_id
        and item.provider_plugin_id == provider.provider_plugin_id
    )
    if authority.provider_class == "composite_model" or authority.data_egress_class == "delegated":
        raise ValueError
    scope = ModelInferenceAuthorityScope.from_parts(
        provider_id=provider.provider_id,
        provider_plugin_id=provider.provider_plugin_id,
        provider_class=authority.provider_class,
        model_id=selector.model_id,
        data_egress_class=authority.data_egress_class,
        connection_type_id=authority.connection_type_id,
    )
    route = _seal_exact_provider_runtime_route(
        runtime_snapshot=runtime,
        provider_id=provider.provider_id,
        provider_plugin_id=provider.provider_plugin_id,
        capability_name="model.infer",
        risk_class=RiskClass.HIGH,
        contract_steward_plugin_id=MODEL_INFER_CONTRACT_STEWARD_PLUGIN_ID,
        contract_id=MODEL_INFER_STRUCTURED_CONTRACT_ID,
        contract_digest=MODEL_INFER_STRUCTURED_CONTRACT_DIGEST,
        require_context=True,
    )
    return RouterClassifierBinding(
        provider.provider_id,
        provider.provider_plugin_id,
        selector.model_id,
        scope,
        provider.risk_class,
        route,
    )


def list_router_bindings(
    home,
    plugin_source_roots=(),
    mounted_runtime=None,
    *,
    storage_provider: ConversationStorageProvider,
):
    runtime = _runtime(
        Path(home), tuple(plugin_source_roots), mounted_runtime, storage_provider=storage_provider
    )
    with runtime_authority_snapshot(
        home=home, runtime_loading_result=runtime, storage_provider=storage_provider
    ):
        pass
    result = []
    for provider in sorted(
        runtime.active_capabilities.descriptors_for(PROFILE_ROUTING_CAPABILITY_NAME),
        key=lambda item: item.provider_id,
    ):
        try:
            result.append(
                inspect_router_binding(
                    home,
                    provider.provider_id,
                    plugin_source_roots,
                    mounted_runtime,
                    storage_provider=storage_provider,
                )
            )
        except RouterBindingUnavailable:
            continue
    return tuple(result)
