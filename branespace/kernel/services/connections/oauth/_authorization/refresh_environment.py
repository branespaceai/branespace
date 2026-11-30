"""Fixed refresh policy over shared inert OAuth source expectations."""

from dataclasses import dataclass

from branespace.kernel.domain.governance.permissions import (
    PermissionGrant,
    PermissionRequest,
    RiskClass,
)
from branespace.kernel.services.capabilities.registry import (
    ActiveCapabilityProviderDescriptor,
    ActiveCapabilityRegistry,
    ActivePluginDescriptor,
)
from branespace.kernel.services.permissions.broker import PermissionBroker

from .._protocol.effects import OAUTH_STEWARD_PLUGIN_ID, OAUTH_TOKEN_REFRESH
from .source_environment import (
    OAuthSourceEnvironment,
    _invalid,
)
from .source_environment import (
    refresh_activation_coordinates as refresh_activation_coordinates,
)
from .source_environment import (
    refresh_source_coordinates as refresh_source_coordinates,
)
from .source_environment import (
    require_saved_parent_values as require_saved_parent_values,
)


@dataclass(frozen=True, slots=True, repr=False)
class OAuthRefreshEnvironment(OAuthSourceEnvironment):
    refresh_provider: ActiveCapabilityProviderDescriptor
    refresh_caller: ActivePluginDescriptor

    def __post_init__(self):
        if (
            type(self.refresh_provider) is not ActiveCapabilityProviderDescriptor
            or type(self.refresh_caller) is not ActivePluginDescriptor
        ):
            _invalid()
        OAuthSourceEnvironment.__post_init__(self)
        self._require_policy_shape()

    def _require_policy_shape(self):
        provider, caller, package = self.refresh_provider, self.refresh_caller, OAUTH_TOKEN_REFRESH
        if (
            any(
                type(value) is not str
                for value in (
                    provider.provider_id,
                    provider.provider_plugin_id,
                    provider.capability_name,
                    caller.plugin_id,
                )
            )
            or type(provider.risk_class) is not RiskClass
            or type(caller.required_capabilities) is not tuple
            or any(type(value) is not str for value in caller.required_capabilities)
            or (
                provider.provider_id,
                provider.provider_plugin_id,
                provider.capability_name,
                provider.risk_class.value,
            )
            != (
                package.provider_id,
                OAUTH_STEWARD_PLUGIN_ID,
                package.capability_name,
                package.risk_class,
            )
            or caller.plugin_id != OAUTH_STEWARD_PLUGIN_ID
            or package.capability_name not in caller.required_capabilities
        ):
            _invalid()
        # Retain only newly normalized inert descriptor records.
        object.__setattr__(
            self,
            "refresh_provider",
            ActiveCapabilityProviderDescriptor(
                provider.provider_id,
                provider.provider_plugin_id,
                provider.capability_name,
                provider.risk_class,
            ),
        )
        object.__setattr__(
            self,
            "refresh_caller",
            ActivePluginDescriptor(
                caller.plugin_id,
                caller.required_capabilities,
            ),
        )

    def require_policy(self):
        registry = ActiveCapabilityRegistry.from_descriptors(
            active_plugins=(self.refresh_caller,),
            providers=(self.refresh_provider,),
        )
        registry.seal()
        package = OAUTH_TOKEN_REFRESH
        result = PermissionBroker(
            active_capabilities=registry,
            grants=(
                PermissionGrant(
                    OAUTH_STEWARD_PLUGIN_ID, package.capability_name, RiskClass(package.risk_class)
                ),
            ),
        ).decide_for_provider(
            PermissionRequest(OAUTH_STEWARD_PLUGIN_ID, package.capability_name),
            self.refresh_provider,
        )
        if not result.allowed:
            _invalid()
