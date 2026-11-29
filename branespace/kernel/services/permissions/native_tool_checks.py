"""Narrow direct-operator admission for one explicit native-tool compatibility check.

This policy creates no grant and performs no dispatch. The host must validate
the complete check scope, read back its canonical reservation, and consume its
one-use dispatch before calling the selected provider. The reservation below
is that host observation, not proof that persistence or currentness succeeded.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from uuid import UUID

from branespace.kernel.domain.governance.commands import (
    LOCAL_CLI_COMMAND_ORIGIN,
    LOCAL_HTTP_COMMAND_ORIGIN,
    CommandDescriptor,
    CommandRequest,
)
from branespace.kernel.domain.governance.permissions import RiskClass
from branespace.kernel.domain.governance.scoped_permissions import (
    scoped_authority_scope_digest,
    validate_scope_digest,
)
from branespace.kernel.domain.tools.capabilities.image_generation_v2 import (
    IMAGE_GENERATE_CAPABILITY_NAME,
)
from branespace.kernel.domain.tools.capabilities.native_tool_checks import (
    validate_native_tool_check_scope,
)
from branespace.kernel.domain.tools.capabilities.web_search import WEB_SEARCH_CAPABILITY_NAME
from branespace.kernel.services.capabilities.registry import (
    ActiveCapabilityProviderDescriptor,
    ActiveCapabilityRegistry,
)
from branespace.kernel.services.commands.policy import CommandPolicy

NATIVE_TOOL_CHECK_COMMAND = "native_tool.compatibility.check"
_CAPABILITIES = frozenset(
    (IMAGE_GENERATE_CAPABILITY_NAME, WEB_SEARCH_CAPABILITY_NAME, "model.infer")
)
_COMMANDS = CommandPolicy(
    descriptors=(
        CommandDescriptor(
            NATIVE_TOOL_CHECK_COMMAND,
            (LOCAL_CLI_COMMAND_ORIGIN, LOCAL_HTTP_COMMAND_ORIGIN),
        ),
    )
)


class NativeToolCheckDenied(PermissionError):
    def __init__(self):
        super().__init__("native_tool_check_denied")


@dataclass(frozen=True, slots=True)
class NativeToolCheckReservation:
    """Exact host-observed dispatch consumption; never a reusable permission."""

    operation_id: str
    scope_digest: str
    consumed: bool

    def __post_init__(self):
        try:
            _require_operation_id(self.operation_id)
            validate_scope_digest(self.scope_digest)
            if type(self.consumed) is not bool:
                raise ValueError
        except Exception:
            raise NativeToolCheckDenied from None


class NativeToolCheckPolicy:
    @staticmethod
    def require_allowed(
        *,
        command,
        active_capabilities,
        provider,
        operation_id,
        scope,
        scope_digest,
        allow_billable_check,
        reservation,
    ) -> None:
        """Require exact local operator consent and the registered native effect.

        Full scope schema, connection/release freshness, durable one-use
        consumption, and result settlement remain the check owner's duties.
        """
        try:
            _require_operation_id(operation_id)
            if (
                type(command) is not CommandRequest
                or command.command_name != NATIVE_TOOL_CHECK_COMMAND
                or command.actor_id != "local.node.operator"
                or command.caller_plugin_id is not None
                or not _COMMANDS.decide(command).allowed
                or allow_billable_check is not True
                or type(active_capabilities) is not ActiveCapabilityRegistry
                or not active_capabilities.sealed
                or type(provider) is not ActiveCapabilityProviderDescriptor
                or provider.capability_name not in _CAPABILITIES
                or provider.risk_class is not RiskClass.HIGH
                or not active_capabilities.has_plugin(provider.provider_plugin_id)
                or not any(
                    provider is registered
                    for registered in active_capabilities.descriptors_for(provider.capability_name)
                )
                or not isinstance(scope, Mapping)
                or any(
                    scope.get(name) != getattr(provider, name)
                    for name in ("provider_id", "provider_plugin_id", "capability_name")
                )
                or type(scope.get("model_id")) is not str
                or not scope["model_id"]
                or scope["model_id"] != scope["model_id"].strip()
                or type(reservation) is not NativeToolCheckReservation
            ):
                raise NativeToolCheckDenied
            if provider.capability_name == "model.infer":
                validate_native_tool_check_scope(scope)
            validate_scope_digest(scope["template_digest"])
            validate_scope_digest(scope_digest)
            reservation.__post_init__()
            if (
                scoped_authority_scope_digest(scope) != scope_digest
                or reservation.operation_id != operation_id
                or reservation.scope_digest != scope_digest
                or reservation.consumed is not True
            ):
                raise NativeToolCheckDenied
        except Exception:
            raise NativeToolCheckDenied from None


def _require_operation_id(value):
    if type(value) is not str or str(UUID(value)) != value:
        raise NativeToolCheckDenied
