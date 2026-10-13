"""Compose declared typed tools with existing Run, service and OAuth owners."""

from branespace.app.runtime.oauth.resource_http import OAuthPublicDnsResolver
from branespace.app.services.agents.tools.authority.leaf import typed_read_leaf_scope
from branespace.app.services.agents.tools.execution.context import TypedToolExecutionContext
from branespace.app.services.agents.tools.execution.local import (
    LocalFunctionToolExecutor,
    LocalToolSettlement,
    ToolOAuthPreparationUnavailable,
)
from branespace.app.services.agents.tools.execution.oauth_context import TypedToolOAuthContext
from branespace.app.services.agents.tools.preparation.services import prepare_tool_services
from branespace.app.services.agents.tools.preparation.storage import runtime_storage_provider
from branespace.app.services.extensions.views.tool_results import ToolViewResultService
from branespace.app.services.governance.authorizations.lifecycle.readiness import (
    resolve_oauth_typed_binding_authorization,
)
from branespace.app.services.governance.authorizations.lifecycle.refresh import (
    OAuthRefreshUnavailable,
    refresh_oauth_authorization,
)
from branespace.plugin_api.contracts.connection_authorization_oauth_v1._authorization.credentials import (
    POINTER_SCHEMA_ID,
)
from branespace.plugin_api.contracts.connection_authorization_oauth_v1._protocol.values import (
    value_digest,
)


def _completed_read(_validated_response):
    # The executor validates the complete ordinary package before this call.
    # Business status is response data, not an inferred effect/failure label.
    return LocalToolSettlement("succeeded")


def typed_tool_review(profile, binding, arguments):
    resolved = next(
        item
        for item in profile.projections
        if item.projection.payload["projection_id"] == binding.payload["projection_id"]
    )
    typed_read_leaf_scope(binding, resolved)
    destination = binding.payload["provider_id"]
    if binding.payload["authentication_class"] == "oauth_bearer":
        destination = resolve_oauth_typed_binding_authorization(
            home=profile.home,
            plugin_source_roots=profile.source_roots,
            mounted_runtime=profile.mounted_runtime,
            binding=binding,
            maintenance=True,
            storage_provider=runtime_storage_provider(profile.home, profile.agent.generation),
        ).origin.endpoint
    return destination, resolved.family.request_projection.materialize_request(arguments)


def prepare_typed_tool_executor(*, resources, profile, journal, custody, vault):
    if not profile.projections:
        return None
    provider = runtime_storage_provider(profile.home, profile.agent.generation)
    scope = resources.enter_context(profile.mounted_runtime.open_operation_scope())

    def prepare(binding, deadline):
        try:
            authorization = resolve_oauth_typed_binding_authorization(
                home=profile.home,
                plugin_source_roots=profile.source_roots,
                mounted_runtime=profile.mounted_runtime,
                binding=binding,
                maintenance=True,
                storage_provider=provider,
            )
            if authorization.snapshot.lifecycle.state == "refreshing" or (
                authorization.metadata.payload["refresh_available"]
                and authorization.metadata.payload["expires_at_epoch_ms"] <= deadline + 60000
            ):
                refreshed = refresh_oauth_authorization(
                    home=profile.home,
                    plugin_source_roots=profile.source_roots,
                    mounted_runtime=profile.mounted_runtime,
                    connection_id=authorization.origin.connection_id,
                    expected_pointer_digest=value_digest(
                        POINTER_SCHEMA_ID, authorization.snapshot.pointer
                    ),
                    operation_deadline_epoch_ms=deadline,
                    vault=vault,
                    storage_provider=provider,
                )
                if refreshed.lifecycle.state == "outcome_unknown" or refreshed.lease.unresolved:
                    raise ToolOAuthPreparationUnavailable("authorization_reconciliation_required")
                if (
                    refreshed.lifecycle.state != "ready"
                    or refreshed.pointer == authorization.snapshot.pointer
                ):
                    raise ValueError
            elif authorization.metadata.payload["expires_at_epoch_ms"] <= deadline + 60000:
                raise ValueError
        except OAuthRefreshUnavailable, ValueError:
            raise ToolOAuthPreparationUnavailable from None

    def context(binding, seal):
        journal.revalidate(seal)
        authorization = resolve_oauth_typed_binding_authorization(
            home=profile.home,
            plugin_source_roots=profile.source_roots,
            mounted_runtime=profile.mounted_runtime,
            binding=binding,
            storage_provider=provider,
        )
        return TypedToolOAuthContext(
            journal=journal,
            seal=seal,
            binding=binding,
            authorization=authorization,
            runtime_scope=scope,
            resolver=OAuthPublicDnsResolver(),
            vault=vault,
        )

    def execution_context(binding, seal, envelope):
        journal.revalidate(seal)
        resolved = next(
            item
            for item in profile.projections
            if item.projection.payload["projection_id"] == binding.payload["projection_id"]
        )
        services = prepare_tool_services(
            home=profile.home,
            plugin_source_roots=profile.source_roots,
            mounted_runtime=profile.mounted_runtime,
            resolved=resolved,
            binding=binding,
            vault=vault,
            storage_provider=provider,
        )

        def require_current():
            journal.revalidate(seal)
            services.require_current()

        result = TypedToolExecutionContext(
            service_ids=tuple(identity for identity, _ in services.services),
            require_current=require_current,
        )
        opened = {}
        try:
            for identity, service in services.services:
                opened[identity] = service.open(
                    invocation_id=envelope.invocation_id,
                    caller_plugin_id=envelope.caller_plugin_id,
                    actor_id=envelope.caller_plugin_id,
                    command_origin=envelope.command_origin,
                    require_current=require_current,
                    on_effect=result.record_effect,
                )
            result.bind_services(opened)
            return result
        except Exception:
            for service in opened.values():
                service.close()
            result.close()
            raise

    executor = LocalFunctionToolExecutor(
        bindings=profile.record.document.function_tool_bindings,
        custody=custody,
        journal=journal,
        prepared=tuple((item, _completed_read) for item in profile.projections),
        oauth_context_factory=context,
        oauth_preparation=prepare,
        execution_context_factory=execution_context,
        presentation_capture=(
            ToolViewResultService(
                home=profile.home,
                source_roots=profile.source_roots,
                mounted_runtime=profile.mounted_runtime,
                storage_provider=provider,
            ).capture
            if _has_result_view(profile)
            else None
        ),
    )
    resources.callback(executor.close)
    return executor


def _has_result_view(profile):
    coordinates = {
        tuple(
            binding.payload[key]
            for key in ("provider_id", "capability_name", "contract_id", "contract_digest")
        )
        for binding in profile.record.document.function_tool_bindings.bindings
    }
    for plugin in profile._manifests:
        for view in plugin.manifest.view_types:
            access = view.tool_result_access
            if (
                access is not None
                and (
                    access.provider_id,
                    access.capability_name,
                    access.contract_reference.contract_id,
                    access.contract_reference.contract_digest,
                )
                in coordinates
            ):
                return True
    return False
