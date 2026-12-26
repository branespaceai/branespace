"""Synthetic invocations for testing independent capability identity checks."""

from dataclasses import dataclass
from pathlib import Path
from types import SimpleNamespace

from branespace.app.services.governance.capabilities.invocations import (
    CapabilityProviderInvocationResult,
    PreparedCapabilityProviderInvocation,
)
from branespace.kernel.domain.capabilities.capability_invocations import (
    CapabilityInvocationRequestEnvelope,
)
from branespace.kernel.domain.governance.commands import LOCAL_CLI_COMMAND_ORIGIN


def three_identity_cases(reserved: str, other: str) -> tuple[tuple[str, str, str], ...]:
    """Place the reserved name at each of three independent checks in turn."""
    return ((reserved, other, other), (other, reserved, other), (other, other, reserved))


def four_identity_cases(reserved: str, other: str) -> tuple[tuple[str, str, str, str], ...]:
    return (
        (reserved, other, other, other),
        (other, reserved, other, other),
        (other, other, reserved, other),
        (other, other, other, reserved),
    )


@dataclass(frozen=True)
class GenericInvocationFixture:
    invocation_id: str
    caller_plugin_id: str
    provider_id: str
    provider_plugin_id: str
    app_home: Path = Path("/must/not/be/used")

    def prepared(
        self,
        *,
        preparation_capability_name: str,
        request_capability_name: str | None = None,
        selected_capability_name: str | None = None,
        preparation_state: str = "ready",
        preparation_reason: str = "ready",
        command_origin: str = LOCAL_CLI_COMMAND_ORIGIN,
    ) -> PreparedCapabilityProviderInvocation:
        request = None
        if request_capability_name is not None and selected_capability_name is not None:
            request = CapabilityInvocationRequestEnvelope(
                invocation_id=self.invocation_id,
                command_name="kernel.capability_invocations.invoke",
                command_origin=command_origin,
                caller_plugin_id=self.caller_plugin_id,
                capability_name=request_capability_name,
                requested_provider_id=self.provider_id,
                selected_provider_id=self.provider_id,
                selected_provider_plugin_id=self.provider_plugin_id,
                selected_capability_name=selected_capability_name,
                selected_risk_class="high",
                payload={},
            )
        preparation = SimpleNamespace(
            app_home=self.app_home,
            command_name="kernel.capability_invocations.invoke",
            command_origin=command_origin,
            command_allowed=True,
            command_reason="command origin allowed.",
            caller_plugin_id=self.caller_plugin_id,
            capability_name=preparation_capability_name,
            requested_provider_id=self.provider_id,
            preparation_state=preparation_state,
            preparation_reason=preparation_reason,
            request_envelope=request,
        )
        return PreparedCapabilityProviderInvocation(
            preparation=preparation,
            request_envelope=request,
            response_envelope=None,
            plugin_source_roots=(),
        )

    def forged_result(
        self,
        *,
        result_capability_name: str,
        preparation_capability_name: str,
        request_capability_name: str,
        selected_capability_name: str,
    ) -> CapabilityProviderInvocationResult:
        prepared = self.prepared(
            preparation_capability_name=preparation_capability_name,
            request_capability_name=request_capability_name,
            selected_capability_name=selected_capability_name,
        )
        return CapabilityProviderInvocationResult(
            app_home=Path("/must/not/be/inspected"),
            command_name="kernel.capability_invocations.invoke",
            command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            command_allowed=True,
            command_reason="command origin allowed.",
            caller_plugin_id=self.caller_plugin_id,
            capability_name=result_capability_name,
            requested_provider_id=self.provider_id,
            invocation_state="succeeded",
            invocation_reason="forged",
            preparation=prepared.preparation,
            request_envelope=prepared.request_envelope,
            response_envelope=None,
            provider_error_type=None,
            provider_error_reason=None,
            response_error=None,
        )

    def successful_result(self, capability_name: str) -> CapabilityProviderInvocationResult:
        return CapabilityProviderInvocationResult(
            app_home=None,
            command_name="kernel.capability_invocations.invoke",
            command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            command_allowed=True,
            command_reason="command origin allowed.",
            caller_plugin_id=self.caller_plugin_id,
            capability_name=capability_name,
            requested_provider_id=self.provider_id,
            invocation_state="succeeded",
            invocation_reason="provider handler returned a JSON object.",
            preparation=None,
            request_envelope=None,
            response_envelope=None,
            provider_error_type=None,
            provider_error_reason=None,
            response_error=None,
        )
