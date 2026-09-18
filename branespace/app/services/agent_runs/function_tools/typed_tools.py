"""Compose ordinary typed reads with the existing Run journal and OAuth context."""

from branespace.app.runtime.oauth_resource_http import OAuthPublicDnsResolver
from branespace.app.services.agent_tools.function_tool_leaf_authority import typed_read_leaf_scope
from branespace.app.services.agent_tools.function_tool_local_execution import (
    LocalFunctionToolExecutor,
    LocalToolSettlement,
    ToolOAuthPreparationUnavailable,
)
from branespace.app.services.agent_tools.function_tool_oauth_context import TypedToolOAuthContext
from branespace.app.services.authorizations.refresh_attempt import (
    OAuthRefreshUnavailable,
    refresh_oauth_authorization,
)
from branespace.app.services.authorizations.resource_authorization import (
    resolve_oauth_typed_binding_authorization,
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
        ).origin.endpoint
    return destination, resolved.family.request_projection.materialize_request(arguments)


def prepare_typed_tool_executor(*, resources, profile, journal, custody, vault):
    if not profile.projections:
        return None
    scope = resources.enter_context(profile.mounted_runtime.open_operation_scope())

    def prepare(binding, deadline):
        try:
            authorization = resolve_oauth_typed_binding_authorization(
                home=profile.home,
                plugin_source_roots=profile.source_roots,
                mounted_runtime=profile.mounted_runtime,
                binding=binding,
                maintenance=True,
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

    executor = LocalFunctionToolExecutor(
        bindings=profile.record.document.function_tool_bindings,
        custody=custody,
        journal=journal,
        prepared=tuple((item, _completed_read) for item in profile.projections),
        oauth_context_factory=context,
        oauth_preparation=prepare,
    )
    resources.callback(executor.close)
    return executor
