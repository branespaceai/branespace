"""Inert direct-resource expectations and existing policy over fresh raw facts.

No runtime, callback, permission decision or storage handle enters this value.
The host fences its mounted publication; each fixed writer independently checks
the canonical inputs, grants, credential parents and exact invocation identity.
"""

from dataclasses import dataclass

from branespace.kernel.domain.agents.runs.capability_invocation_traces import (
    parse_capability_invocation_trace_payload,
)
from branespace.kernel.domain.capabilities.capability_routing import (
    CapabilityRouteRequest,
    CapabilityRouteState,
)
from branespace.kernel.domain.external_authorizations.operations import (
    ExternalAuthorizationLease,
    ExternalAuthorizationState,
)
from branespace.kernel.domain.governance.permissions import (
    PermissionGrantRecord,
    PermissionGrantStatus,
    PermissionRequest,
    RiskClass,
)
from branespace.kernel.domain.tools.agent.declarations.bindings import CONNECTION_COMMITMENT_FIELDS
from branespace.kernel.services.capabilities.registry import (
    ActiveCapabilityProviderDescriptor,
    ActiveCapabilityRegistry,
    ActivePluginDescriptor,
)
from branespace.kernel.services.capabilities.routing import CapabilityRoutePolicy
from branespace.kernel.services.permissions.broker import PermissionBroker

from .._journals.direct_invocations import direct_resource_reservation
from .._journals.effect_events import OAuthMetadataEffectSnapshot
from .._journals.resource_use import resource_commitments
from .._operation_records.events import OAuthOperationSnapshot
from .._protocol.effects import OAUTH_CODE_EXCHANGE, OAUTH_STEWARD_PLUGIN_ID
from .._protocol.protected_resource import OAuthProtectedResourceCompatibility
from .._protocol.values import OAuthContractValidationError, bounded_value, digest, identity, record
from .ceremony_approvals import OAuthCeremonyApproval, ceremony_allows_granted_scopes
from .credentials import BINDING_SCHEMA_ID, OAuthCredentialBundleMetadata
from .source_environment import OAuthSourceEnvironment


def _invalid():
    raise OAuthContractValidationError("oauth_direct_environment_invalid")


def require_resource_state(*, lifecycle, lease, binding, pointer, operations=(), maintenance=False):
    """The same canonical lifecycle check for host resolution and fixed commands."""
    if (
        type(lifecycle) is not ExternalAuthorizationState
        or type(lease) is not ExternalAuthorizationLease
        or type(operations) is not tuple
        or any(type(item) is not OAuthOperationSnapshot for item in operations)
        or type(maintenance) is not bool
        or lifecycle.state not in (("ready", "refreshing") if maintenance else ("ready",))
        or lease.unresolved
        or binding is None
        or pointer is None
        or lease.operation_id is not None
        and not (
            maintenance
            and lifecycle.state == "refreshing"
            and any(
                item.record.payload["operation_id"] == lease.operation_id
                and item.state.kind == "refresh"
                and item.state.stage == "refreshing"
                for item in operations
            )
        )
    ):
        raise OAuthContractValidationError("oauth_resource_authorization_unavailable")


def require_resource_credential(*, metadata, now_epoch_ms, maintenance=False, admission=True):
    """Preserve the admission margin; maintenance may inspect an expired token."""
    if (
        type(metadata) is not OAuthCredentialBundleMetadata
        or type(maintenance) is not bool
        or type(admission) is not bool
        or type(now_epoch_ms) is not int
        or not 0 < now_epoch_ms < 2**63
    ):
        raise OAuthContractValidationError("oauth_resource_authorization_unavailable")
    if not maintenance and not (
        metadata.payload["issued_at_epoch_ms"]
        <= now_epoch_ms
        < metadata.payload["expires_at_epoch_ms"] - (60000 if admission else 0)
    ):
        raise OAuthContractValidationError("oauth_resource_authorization_expired")


@dataclass(frozen=True, slots=True, repr=False)
class OAuthDirectEnvironment:
    source: OAuthSourceEnvironment
    caller: ActivePluginDescriptor
    provider: ActiveCapabilityProviderDescriptor
    provider_plugin: ActivePluginDescriptor
    invocation_id: str
    command_origin: str
    request_digest: str
    deadline_epoch_ms: int
    expected_authority_scope: object
    expected_metadata: OAuthCredentialBundleMetadata
    resource_compatibility: OAuthProtectedResourceCompatibility

    def __post_init__(self):
        if (
            type(self.source) is not OAuthSourceEnvironment
            or type(self.caller) is not ActivePluginDescriptor
            or type(self.provider) is not ActiveCapabilityProviderDescriptor
            or type(self.provider_plugin) is not ActivePluginDescriptor
            or type(self.expected_metadata) is not OAuthCredentialBundleMetadata
            or type(self.resource_compatibility) is not OAuthProtectedResourceCompatibility
            or type(self.command_origin) is not str
            or self.command_origin not in ("local.cli", "local.http")
            or type(self.deadline_epoch_ms) is not int
            or not 0 < self.deadline_epoch_ms < 2**63
            or self.source.selection.payload["consumer_class"] != "typed_capability"
            or self.source.source_coordinates is not None
        ):
            _invalid()
        identity(self.invocation_id)
        digest(self.request_digest)
        scope = record(self.expected_authority_scope, CONNECTION_COMMITMENT_FIELDS)
        for value in scope.values():
            digest(value)
        parent = self.consumer_binding
        resource = self.resource_compatibility.payload
        caller, provider, plugin = self.caller, self.provider, self.provider_plugin
        if (
            any(
                type(value) is not str
                for value in (
                    caller.plugin_id,
                    provider.provider_id,
                    provider.provider_plugin_id,
                    provider.capability_name,
                    plugin.plugin_id,
                )
            )
            or type(provider.risk_class) is not RiskClass
            or any(type(item.required_capabilities) is not tuple for item in (caller, plugin))
            or any(
                type(value) is not str
                for item in (caller, plugin)
                for value in item.required_capabilities
            )
            or (provider.provider_id, provider.provider_plugin_id, provider.capability_name)
            != (parent["provider_id"], parent["provider_plugin_id"], parent["capability_name"])
            or plugin.plugin_id != provider.provider_plugin_id
            or caller.plugin_id == plugin.plugin_id
            and caller != plugin
            or provider.capability_name not in caller.required_capabilities
            or not {caller.plugin_id, plugin.plugin_id}.issubset(
                row[0] for row in self.source.activation_coordinates
            )
            or scope["oauth_protected_resource_compatibility_digest"]
            != parent["protected_resource_compatibility_facet_digest"]
            or self.protected_resource_compatibility_digest
            != parent["protected_resource_compatibility_facet_digest"]
            or any(
                resource[key] != parent[key]
                for key in (
                    "provider_id",
                    "capability_name",
                    "contract_steward_plugin_id",
                    "contract_id",
                    "contract_digest",
                )
            )
            or any(
                resource[key] != self.source.registration.payload[key]
                for key in (
                    "connection_type_id",
                    "connection_type_declaration_digest",
                    "authorization_profile_id",
                    "authorization_profile_digest",
                )
            )
            or scope["oauth_protected_resource_network_policy_digest"]
            != self.protected_resource_network_policy_digest
        ):
            _invalid()
        # Normalize the complete scalar leaves; retain no caller-owned DTO backing.
        object.__setattr__(
            self, "caller", ActivePluginDescriptor(caller.plugin_id, caller.required_capabilities)
        )
        object.__setattr__(
            self,
            "provider_plugin",
            ActivePluginDescriptor(
                plugin.plugin_id,
                plugin.required_capabilities,
            ),
        )
        object.__setattr__(
            self,
            "provider",
            ActiveCapabilityProviderDescriptor(
                provider.provider_id,
                provider.provider_plugin_id,
                provider.capability_name,
                provider.risk_class,
            ),
        )
        object.__setattr__(
            self, "expected_authority_scope", bounded_value(scope, maximum_bytes=8192)
        )
        object.__setattr__(
            self, "expected_metadata", OAuthCredentialBundleMetadata(self.expected_metadata.payload)
        )
        object.__setattr__(
            self, "resource_compatibility", OAuthProtectedResourceCompatibility(resource)
        )

    @property
    def protected_resource_compatibility_digest(self):
        parent = self.consumer_binding
        return self.resource_compatibility.activated_digest(
            **{
                key: parent[key]
                for key in (
                    "provider_plugin_id",
                    "activated_manifest_digest",
                    "runtime_artifact_revision",
                )
            }
        )

    @property
    def protected_resource_network_policy_digest(self):
        return self.resource_compatibility.payload["network_policy_digest"]

    @property
    def consumer_binding(self):
        return self.source.selection.payload["consumer_binding"]

    @property
    def connection_id(self):
        return self.source.connection_id

    @property
    def profile_id(self):
        return self.source.profile_id

    @property
    def plugin_ids(self):
        return self.source.plugin_ids

    def require_current_inputs(self, **values):
        self.source.require_current_inputs(**values)

    def require_policy(self, grants):
        """Use ordinary risk/routing policy with this writer's exact grant records."""
        if (
            type(grants) is not tuple
            or len(grants) > 100
            or any(
                type(item) is not PermissionGrantRecord
                or item.status is not PermissionGrantStatus.ACTIVE
                or (item.caller_plugin_id, item.capability_name)
                != (self.caller.plugin_id, self.provider.capability_name)
                for item in grants
            )
            or len({item.risk_class for item in grants}) != len(grants)
        ):
            _invalid()
        plugins = (
            (self.caller,)
            if self.caller == self.provider_plugin
            else (
                self.caller,
                self.provider_plugin,
            )
        )
        registry = ActiveCapabilityRegistry.from_descriptors(
            active_plugins=plugins,
            providers=(self.provider,),
        )
        registry.seal()
        route = CapabilityRoutePolicy(registry).decide(
            CapabilityRouteRequest(
                self.provider.capability_name,
                self.provider.provider_id,
            )
        )
        decision = PermissionBroker(
            active_capabilities=registry,
            grants=tuple(item.to_grant() for item in grants),
        ).decide_for_provider(
            PermissionRequest(self.caller.plugin_id, self.provider.capability_name),
            self.provider,
        )
        if route.state is not CapabilityRouteState.SELECTED or not decision.allowed:
            _invalid()

    def require_invocation(self, *, base, reservation, now_epoch_ms):
        base, reservation = (
            parse_capability_invocation_trace_payload(base),
            direct_resource_reservation(reservation),
        )
        if (
            type(now_epoch_ms) is not int
            or not 0 < now_epoch_ms < self.deadline_epoch_ms
            or any(
                base[key] != value
                for key, value in {
                    "invocation_id": self.invocation_id,
                    "command_name": "kernel.capability_invocations.invoke",
                    "command_origin": self.command_origin,
                    "caller_plugin_id": self.caller.plugin_id,
                    "capability_name": self.provider.capability_name,
                    "selected_provider_id": self.provider.provider_id,
                    "selected_provider_plugin_id": self.provider.provider_plugin_id,
                    "selected_capability_name": self.provider.capability_name,
                    "selected_risk_class": self.provider.risk_class.value,
                }.items()
            )
            or any(
                reservation[key] != value
                for key, value in {
                    "invocation_id": self.invocation_id,
                    "deadline_epoch_ms": self.deadline_epoch_ms,
                    "request_digest": self.request_digest,
                    "consumer_binding": self.consumer_binding,
                    "authority_scope": self.expected_authority_scope,
                }.items()
            )
        ):
            _invalid()

    def require_authorization(
        self,
        *,
        lifecycle,
        lease,
        binding,
        pointer,
        metadata,
        approval,
        ceremony_operation,
        ceremony_effect,
        now_epoch_ms,
    ):
        from .._protocol.values import value_digest

        require_resource_state(
            lifecycle=lifecycle,
            lease=lease,
            binding=binding,
            pointer=pointer,
        )
        require_resource_credential(metadata=metadata, now_epoch_ms=now_epoch_ms)
        if (
            type(approval) is not OAuthCeremonyApproval
            or type(ceremony_operation) is not OAuthOperationSnapshot
            or type(ceremony_effect) is not OAuthMetadataEffectSnapshot
            or ceremony_effect.pending is None
            or ceremony_effect.record.kind != "code_exchange"
            or metadata != self.expected_metadata
            or binding["ceremony_approval_digest"] != approval.digest
            or pointer["binding_digest"] != value_digest(BINDING_SCHEMA_ID, binding)
            or pointer["candidate_metadata_digest"] != metadata.digest
            or any(
                pointer[key] != metadata.payload[key]
                for key in (
                    "authorization_id",
                    "generation",
                    "bundle_revision",
                )
            )
            or (pointer["authorization_id"], pointer["generation"])
            != (binding["authorization_id"], binding["generation"])
            or ceremony_operation.record.payload["operation_id"] != approval.payload["operation_id"]
            or ceremony_effect.record.payload["operation_id"] != approval.payload["operation_id"]
            or not ceremony_allows_granted_scopes(
                approval=approval, granted_scopes=metadata.payload["granted_scopes"]
            )
        ):
            _invalid()
        exchange = ceremony_effect.record.payload
        activation = next(
            row for row in self.source.activation_coordinates if row[0] == OAUTH_STEWARD_PLUGIN_ID
        )
        if (
            activation[5:]
            != (exchange["activated_manifest_digest"], exchange["runtime_artifact_revision"])
            or exchange["contract_digest"] != OAUTH_CODE_EXCHANGE.contract_digest
        ):
            _invalid()
        self.source.require_parents(
            operation=ceremony_operation.record,
            approval=approval,
            pending=ceremony_effect.pending,
        )
        commitments = resource_commitments(
            binding=binding, approval=approval, selection=self.source.selection
        ) | {
            "oauth_protected_resource_compatibility_digest": self.protected_resource_compatibility_digest,
            "oauth_protected_resource_network_policy_digest": self.protected_resource_network_policy_digest,
        }
        if commitments != self.expected_authority_scope:
            _invalid()
