"""Resolve one registered inference package and its exact operator-reviewed receipts."""

from collections.abc import Mapping
from contextlib import nullcontext
from dataclasses import dataclass

from branespace.app.services.agents.tools.preparation.storage import profile_read_session
from branespace.app.services.extensions.runtime.loading.dtos import (
    ActivatedPluginManifestDigest,
    ModelInferenceProviderAuthorityDescriptor,
    ProviderContractSidecarResult,
    ProviderHandlerReference,
)
from branespace.kernel.domain.governance.permissions import RiskClass
from branespace.kernel.domain.governance.scoped_permissions import scoped_authority_scope_digest
from branespace.kernel.domain.tools.agent.declarations.facets import (
    model_tool_package_digest,
)
from branespace.kernel.domain.tools.agent.values.primitives import AgentToolContractValidationError
from branespace.kernel.services.capabilities.registry import ActiveCapabilityProviderDescriptor

from .check_scope import model_check_route_in_session, native_tool_check_scope


@dataclass(frozen=True, slots=True)
class ModelCheckRoute:
    provider: ActiveCapabilityProviderDescriptor
    activation: ActivatedPluginManifestDigest
    authority: ModelInferenceProviderAuthorityDescriptor
    contract: ProviderContractSidecarResult
    handler: ProviderHandlerReference

    @property
    def plugin_id(self):
        return self.activation.plugin_id

    @property
    def activated_manifest_digest(self):
        return self.activation.manifest_digest

    @property
    def runtime_artifact_revision(self):
        return self.activation.runtime_artifact_revision


@dataclass(frozen=True, slots=True)
class ReviewedModelCompatibility:
    payload: Mapping
    digest: str


def model_check_route(runtime, provider_id, contract_id, *, provider_plugin_id=None):
    """An exact, connection-bound leaf with a registered implementation of this package."""
    (provider,) = [
        p
        for p in runtime.active_capabilities.descriptors_for("model.infer")
        if p.provider_id == provider_id
    ]
    owner = provider.provider_plugin_id
    if (
        provider_plugin_id is not None and owner != provider_plugin_id
    ) or provider.risk_class is not RiskClass.HIGH:
        raise ValueError("model check provider unavailable")
    (activation,) = [a for a in runtime.activated_manifest_digests if a.plugin_id == owner]
    (authority,) = [
        a
        for a in runtime.model_inference_authorities
        if (a.provider_plugin_id, a.provider_id) == (owner, provider_id)
    ]
    (contract,) = [
        c
        for c in runtime.provider_contract_sidecars
        if (c.provider_plugin_id, c.provider_id, c.capability_name, c.contract_id)
        == (owner, provider_id, "model.infer", contract_id)
    ]
    (handler,) = [
        h
        for h in runtime.provider_handlers
        if (h.provider_plugin_id, h.provider_id, h.capability_name)
        == (owner, provider_id, "model.infer")
    ]
    if (
        not authority.connection_type_id
        or authority.provider_class == "composite_model"
        or authority.data_egress_class == "delegated"
        or not callable(handler.handler)
        or not handler.accepts_context
        or not callable(handler.model_request_preparer)
        or (
            contract.activated_manifest_digest,
            contract.runtime_artifact_revision,
            contract.steward_plugin_id,
            contract.contract_digest,
        )
        != (
            activation.manifest_digest,
            activation.runtime_artifact_revision,
            "ai.branespace.core.models",
            model_tool_package_digest(contract_id),
        )
    ):
        raise ValueError("model check package unavailable")
    return ModelCheckRoute(provider, activation, authority, contract, handler)


def model_compatibility_from_scope(route, model_id, scope):
    from branespace.kernel.domain.substrate.json_values import freeze_json_like
    from branespace.kernel.domain.tools.capabilities.native_tool_checks import (
        validate_native_tool_check_scope,
    )

    scope = validate_native_tool_check_scope(scope)
    expected = {
        "capability_name": "model.infer",
        "provider_id": route.provider.provider_id,
        "provider_plugin_id": route.plugin_id,
        "model_id": model_id,
        "contract_id": route.contract.contract_id,
        "contract_digest": route.contract.contract_digest,
        "manifest_digest": route.activated_manifest_digest,
        "runtime_artifact_revision": route.runtime_artifact_revision,
    }
    if any(scope[key] != value for key, value in expected.items()):
        raise ValueError("model check scope changed")
    return route, ReviewedModelCompatibility(
        freeze_json_like(scope), scoped_authority_scope_digest(scope)
    )


class ModelCompatibilityReviewRequired(AgentToolContractValidationError):
    """The current route was read successfully but has no matching supported receipt."""

    def __init__(self, scope):
        super().__init__("model_tool_compatibility_unavailable")
        self.plugin_id = scope["provider_plugin_id"]
        self.scope_digest = scoped_authority_scope_digest(scope)


def reviewed_model_compatibility(runtime, provider_id, model_id, contract_id, *, session=None):
    try:
        route = model_check_route(runtime, provider_id, contract_id)
        if session is None:
            owner = profile_read_session(runtime._publication_metadata.home, runtime)
        else:
            owner = nullcontext(session)
        with owner as current:
            fingerprint = model_check_route_in_session(route, current)
            scope = native_tool_check_scope(fingerprint, model_id)
            if model_id in current.native_tool_checks.supported_models(
                scope["route_digest"], model_id=model_id
            ):
                return model_compatibility_from_scope(route, model_id, scope)
    except Exception:
        raise AgentToolContractValidationError("model_tool_compatibility_unavailable") from None
    raise ModelCompatibilityReviewRequired(scope)


def reviewed_model_choices(runtime, contract_id):
    """Read only local terminal receipts for the selected package on each current route."""
    publication = runtime._publication_metadata
    if publication is None:
        return set()
    choices = set()
    with profile_read_session(publication.home, runtime) as session:
        for contract in runtime.provider_contract_sidecars:
            if contract.capability_name != "model.infer" or contract.contract_id != contract_id:
                continue
            try:
                route = model_check_route(runtime, contract.provider_id, contract_id)
                fingerprint = model_check_route_in_session(route, session)
            except ValueError:
                continue
            models = session.native_tool_checks.supported_models(
                scoped_authority_scope_digest(fingerprint), first_page=True
            )
            choices.update((contract.provider_id, model) for model in models)
    return choices


def prepare_model_check(
    *, route, envelope, app_home, roots, storage_provider, authorized, validate_connection, vault
):
    from branespace.app.services.models.context.measurement import ModelMeasurementSession
    from branespace.kernel.domain.models.model_inference import selected_model_id
    from branespace.kernel.domain.models.model_inference_authority import (
        ModelInferenceAuthorityScope,
    )

    def require_current():
        if not authorized():
            raise ValueError("model check authority changed")

    authority = route.authority
    measurement = ModelMeasurementSession(
        home=app_home,
        roots=roots,
        storage_provider=storage_provider,
        handler=route.handler,
        envelope=envelope,
        authority_scope=ModelInferenceAuthorityScope.from_parts(
            provider_id=authority.provider_id,
            provider_plugin_id=authority.provider_plugin_id,
            provider_class=authority.provider_class,
            model_id=selected_model_id(envelope.payload),
            data_egress_class=authority.data_egress_class,
            connection_type_id=authority.connection_type_id,
        ),
        require_current=require_current,
        release_revision=route.activation.runtime_artifact_revision,
        vault=vault,
        connection_record_validator=validate_connection,
    )
    prepared = measurement.prepare(envelope.payload)
    measurement.require_dispatch(prepared)
    return prepared


def review_function_model(
    *,
    app_home,
    source_roots,
    mounted_runtime,
    provider_id,
    provider_plugin_id,
    model_id,
    contract_id,
):
    from branespace.app.services.extensions.runtime.mounted.mounted_currentness import (
        _require_mounted_runtime_current,
    )
    from branespace.kernel.domain.tools.capabilities.native_tool_checks import (
        validate_native_tool_check_scope,
    )

    runtime = _require_mounted_runtime_current(
        home=app_home,
        plugin_source_roots=source_roots,
        mounted_runtime=mounted_runtime,
        selected_plugin_ids=(provider_plugin_id,),
    )
    route = model_check_route(
        runtime, provider_id, contract_id, provider_plugin_id=provider_plugin_id
    )
    with profile_read_session(app_home, runtime) as session:
        fingerprint = model_check_route_in_session(route, session)
        scope = validate_native_tool_check_scope(native_tool_check_scope(fingerprint, model_id))
    return {
        "scope_digest": scoped_authority_scope_digest(scope),
        "connection_id": scope["connection_id"],
    }
