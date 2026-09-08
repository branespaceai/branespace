"""Direct operator effects with consumed review and an exact held writer.

This is a conjunctive policy check, not a grant or dispatch token. The host
must join the review and scope to canonical parents and consume a durable
effect reservation before invoking the selected registered provider.
"""

from __future__ import annotations

from dataclasses import dataclass

from branespace.kernel.domain.external_authorizations.approvals import ExternalApprovalState
from branespace.kernel.domain.external_authorizations.operations import ExternalAuthorizationLease
from branespace.kernel.domain.governance.commands import CommandRequest
from branespace.kernel.domain.governance.permissions import RiskClass
from branespace.kernel.domain.governance.scoped_permissions import scoped_authority_scope_digest
from branespace.kernel.services.capabilities.registry import (
    ActiveCapabilityProviderDescriptor,
    ActiveCapabilityRegistry,
)
from branespace.kernel.services.commands.policy import CommandPolicy


class OneShotEffectDenied(PermissionError):
    def __init__(self):
        super().__init__("one_shot_effect_denied")


@dataclass(frozen=True, slots=True)
class OneShotEffectRule:
    command_name: str
    provider_id: str
    provider_plugin_id: str
    capability_name: str
    risk_class: RiskClass
    authority_scope_schema_id: str

    def __post_init__(self):
        if type(self.risk_class) is not RiskClass or any(
            type(value) is not str or not value or value.strip() != value
            for value in (
                self.command_name,
                self.provider_id,
                self.provider_plugin_id,
                self.capability_name,
                self.authority_scope_schema_id,
            )
        ):
            raise OneShotEffectDenied


class OneShotEffectPolicy:
    """Configured independently of the request; never falls back to low risk."""

    def __init__(self, *, command_policy, active_capabilities, rule):
        if (
            type(command_policy) is not CommandPolicy
            or type(active_capabilities) is not ActiveCapabilityRegistry
            or type(rule) is not OneShotEffectRule
        ):
            raise OneShotEffectDenied
        self._commands, self._registry, self._rule = command_policy, active_capabilities, rule

    def require_allowed(
        self,
        *,
        command,
        provider,
        approval_state,
        lease,
        operation_id,
        lease_generation,
        authority_scope_schema_id,
        authority_scope,
        authority_scope_digest,
    ):
        rule = self._rule
        if (
            type(command) is not CommandRequest
            or command.command_name != rule.command_name
            or command.actor_id != "local.node.operator"
            or command.caller_plugin_id is not None
            or not self._commands.decide(command).allowed
            or not self._registry.sealed
            or type(provider) is not ActiveCapabilityProviderDescriptor
            or not any(
                provider is registered
                for registered in self._registry.descriptors_for(rule.capability_name)
            )
            or not self._registry.has_plugin(rule.provider_plugin_id)
            or (
                provider.provider_id,
                provider.provider_plugin_id,
                provider.capability_name,
                provider.risk_class,
            )
            != (rule.provider_id, rule.provider_plugin_id, rule.capability_name, rule.risk_class)
            or type(approval_state) is not ExternalApprovalState
            or approval_state != ExternalApprovalState("consumed", 3)
            or type(lease) is not ExternalAuthorizationLease
            or lease.unresolved
            or type(operation_id) is not str
            or lease.operation_id != operation_id
            or type(lease_generation) is not int
            or lease.generation != lease_generation
            or authority_scope_schema_id != rule.authority_scope_schema_id
            or scoped_authority_scope_digest(authority_scope) != authority_scope_digest
        ):
            raise OneShotEffectDenied
