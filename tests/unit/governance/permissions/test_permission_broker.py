from __future__ import annotations

import unittest

from branespace.kernel.domain.governance.permissions import (
    PermissionDecision,
    PermissionGrant,
    PermissionRequest,
    PermissionValidationError,
    RiskClass,
)
from branespace.kernel.services.capabilities.registry import (
    ActiveCapabilityProviderDescriptor,
    ActiveCapabilityRegistry,
    ActivePluginDescriptor,
)
from branespace.kernel.services.permissions.broker import PermissionBroker


class PermissionBrokerTests(unittest.TestCase):
    def test_undeclared_capability_is_denied(self) -> None:
        broker = PermissionBroker(active_capabilities=declared_registry("filesystem.read"))

        decision = broker.decide(chat_request("shell.exec"))

        self.assertFalse(decision.allowed)
        self.assertEqual(decision.reason, "capability has no registered provider.")

    def test_default_denial_for_non_low_risk_capabilities(self) -> None:
        for risk, name, label in (
            (RiskClass.MEDIUM, "browser.open", "medium"),
            (RiskClass.HIGH, "filesystem.write", "high"),
            (RiskClass.CRITICAL, "payment.spend", "critical"),
            (RiskClass.PHYSICAL_OBSERVE, "robot.observe", "physical.observe"),
            (RiskClass.PHYSICAL_SIMULATE, "robot.simulate", "physical.simulate"),
            (RiskClass.PHYSICAL_ACTUATE, "robot.actuate", "physical.actuate"),
            (RiskClass.PHYSICAL_EMERGENCY_STOP, "robot.emergency_stop", "physical.emergency_stop"),
        ):
            with self.subTest(risk_class=risk, capability=name):
                registry = declared_registry(name, risk_class=risk)
                request = chat_request(name)
                decision = PermissionBroker(active_capabilities=registry).decide(request)
                self.assertIs(decision.request, request)
                self.assertFalse(decision.allowed)
                self.assertEqual(decision.reason, f"risk class {label} requires an explicit grant.")

    def test_explicit_grant_allows_declared_capability(self) -> None:
        broker = PermissionBroker(
            active_capabilities=declared_registry("filesystem.write", risk_class=RiskClass.HIGH),
            grants=[
                PermissionGrant(
                    caller_plugin_id="core.chat",
                    capability_name="filesystem.write",
                    risk_class=RiskClass.HIGH,
                )
            ],
        )

        decision = broker.decide(chat_request("filesystem.write"))

        self.assertTrue(decision.allowed)
        self.assertEqual(decision.reason, "explicit grant matched.")

    def test_grant_does_not_allow_undeclared_capability(self) -> None:
        broker = PermissionBroker(
            active_capabilities=declared_registry("filesystem.read"),
            grants=[
                PermissionGrant(
                    caller_plugin_id="core.chat",
                    capability_name="shell.exec",
                    risk_class=RiskClass.HIGH,
                )
            ],
        )

        decision = broker.decide(chat_request("shell.exec"))

        self.assertFalse(decision.allowed)
        self.assertEqual(decision.reason, "capability has no registered provider.")

    def test_decisions_are_deterministic_and_inspectable(self) -> None:
        broker = PermissionBroker(active_capabilities=declared_registry("filesystem.read"))
        request = chat_request("filesystem.read")

        first_decision = broker.decide(request)
        second_decision = broker.decide(request)

        self.assertTrue(first_decision.allowed)
        self.assertEqual(first_decision.reason, "declared low-risk capability allowed.")
        self.assertEqual(first_decision.request.capability_name, "filesystem.read")
        self.assertEqual(first_decision, second_decision)
        self.assertIs(first_decision.request, request)

    def test_selected_low_risk_provider_is_allowed_by_default(self) -> None:
        registry = declared_registry("filesystem.read")
        broker = PermissionBroker(active_capabilities=registry)
        request = chat_request("filesystem.read")

        decision = broker.decide_for_provider(
            request,
            registry.descriptor_for("filesystem.read"),
        )

        self.assertTrue(decision.allowed)
        self.assertEqual(decision.reason, "declared low-risk capability allowed.")
        self.assertIs(decision.request, request)

    def test_selected_provider_allows_explicitly_routed_ambiguous_capability(self) -> None:
        registry = ambiguous_capability_registry()
        broker = PermissionBroker(active_capabilities=registry)
        request = chat_request("filesystem.read")

        implicit_decision = broker.decide(request)
        selected_decision = broker.decide_for_provider(
            request,
            registry.descriptors_for("filesystem.read")[0],
        )

        self.assertIs(implicit_decision.request, request)
        self.assertIs(selected_decision.request, request)
        self.assertFalse(implicit_decision.allowed)
        self.assertEqual(
            implicit_decision.reason,
            "capability has multiple registered providers.",
        )
        self.assertTrue(selected_decision.allowed)
        self.assertEqual(
            selected_decision.reason,
            "declared low-risk capability allowed.",
        )

    def test_mismatched_and_unregistered_providers_are_denied(self) -> None:
        for provider_id, name, reason in (
            (
                "core.provider.shell.exec",
                "shell.exec",
                "selected provider does not provide requested capability.",
            ),
            (
                "core.provider.unregistered.filesystem.read",
                "filesystem.read",
                "selected provider is not registered.",
            ),
        ):
            with self.subTest(provider=provider_id):
                broker = PermissionBroker(active_capabilities=declared_registry("filesystem.read"))
                request = chat_request("filesystem.read")
                provider = ActiveCapabilityProviderDescriptor(
                    provider_id=provider_id,
                    provider_plugin_id="core.provider",
                    capability_name=name,
                    risk_class=RiskClass.LOW,
                )
                decision = broker.decide_for_provider(request, provider)
                self.assertIs(decision.request, request)
                self.assertFalse(decision.allowed)
                self.assertEqual(decision.reason, reason)

    def test_selected_high_risk_provider_requires_matching_grant(self) -> None:
        registry = declared_registry("filesystem.write", risk_class=RiskClass.HIGH)
        request = chat_request("filesystem.write")
        provider = registry.descriptor_for("filesystem.write")

        denied_decision = PermissionBroker(active_capabilities=registry).decide_for_provider(
            request,
            provider,
        )
        allowed_decision = PermissionBroker(
            active_capabilities=registry,
            grants=[
                PermissionGrant(
                    caller_plugin_id="core.chat",
                    capability_name="filesystem.write",
                    risk_class=RiskClass.HIGH,
                )
            ],
        ).decide_for_provider(request, provider)

        self.assertFalse(denied_decision.allowed)
        self.assertEqual(
            denied_decision.reason,
            "risk class high requires an explicit grant.",
        )
        self.assertTrue(allowed_decision.allowed)
        self.assertEqual(allowed_decision.reason, "explicit grant matched.")

    def test_caller_must_be_registered_and_declare_the_capability(self) -> None:
        for caller, reason in (
            ("missing.plugin", "caller plugin is not registered."),
            ("core.chat", "caller plugin did not declare required capability."),
        ):
            for selected in (False, True):
                with self.subTest(caller=caller, selected=selected):
                    registry = capability_registry("filesystem.read")
                    broker = PermissionBroker(active_capabilities=registry)
                    request = PermissionRequest(
                        caller_plugin_id=caller, capability_name="filesystem.read"
                    )
                    if selected:
                        decision = broker.decide_for_provider(
                            request, registry.descriptor_for("filesystem.read")
                        )
                    else:
                        decision = broker.decide(request)
                    self.assertIs(decision.request, request)
                    self.assertFalse(decision.allowed)
                    self.assertEqual(decision.reason, reason)

    def test_selected_provider_argument_must_be_provider_descriptor(self) -> None:
        broker = PermissionBroker(active_capabilities=capability_registry("filesystem.read"))

        with self.assertRaisesRegex(
            PermissionValidationError,
            "provider must be an ActiveCapabilityProviderDescriptor.",
        ):
            broker.decide_for_provider(
                chat_request("filesystem.read"),
                "core.provider.filesystem.read",  # type: ignore[arg-type]
            )

    def test_explicit_grant_does_not_bypass_required_capability_declaration(self) -> None:
        broker = PermissionBroker(
            active_capabilities=capability_registry(
                "filesystem.write",
                risk_class=RiskClass.HIGH,
                caller_requires=(),
            ),
            grants=[
                PermissionGrant(
                    caller_plugin_id="core.chat",
                    capability_name="filesystem.write",
                    risk_class=RiskClass.HIGH,
                )
            ],
        )

        decision = broker.decide(chat_request("filesystem.write"))

        self.assertFalse(decision.allowed)
        self.assertEqual(
            decision.reason,
            "caller plugin did not declare required capability.",
        )

    def test_permission_grant_rejects_invalid_risk_class(self) -> None:
        with self.assertRaises(PermissionValidationError):
            PermissionGrant(
                caller_plugin_id="core.chat",
                capability_name="filesystem.write",
                risk_class="critical ",  # type: ignore[arg-type]
            )

    def test_permission_decision_validates_request_and_allowed_type(self) -> None:
        with self.assertRaises(PermissionValidationError):
            PermissionDecision(
                request="not a permission request",  # type: ignore[arg-type]
                allowed=True,
                reason="ok",
            )

        with self.assertRaises(PermissionValidationError):
            PermissionDecision(
                request=chat_request("filesystem.read"),
                allowed="yes",  # type: ignore[arg-type]
                reason="ok",
            )


def chat_request(capability_name: str) -> PermissionRequest:
    return PermissionRequest(caller_plugin_id="core.chat", capability_name=capability_name)


def declared_registry(
    capability_name: str,
    *,
    risk_class: RiskClass = RiskClass.LOW,
) -> ActiveCapabilityRegistry:
    return capability_registry(
        capability_name,
        risk_class=risk_class,
        caller_requires=(capability_name,),
    )


def capability_registry(
    capability_name: str,
    *,
    risk_class: RiskClass = RiskClass.LOW,
    caller_requires: tuple[str, ...] = (),
) -> ActiveCapabilityRegistry:
    return ActiveCapabilityRegistry.from_descriptors(
        active_plugins=(
            ActivePluginDescriptor(plugin_id="core.provider"),
            ActivePluginDescriptor(
                plugin_id="core.chat",
                required_capabilities=caller_requires,
            ),
        ),
        providers=(
            ActiveCapabilityProviderDescriptor(
                provider_id=f"core.provider.{capability_name}",
                provider_plugin_id="core.provider",
                capability_name=capability_name,
                risk_class=risk_class,
            ),
        ),
    )


def ambiguous_capability_registry() -> ActiveCapabilityRegistry:
    return ActiveCapabilityRegistry.from_descriptors(
        active_plugins=(
            ActivePluginDescriptor(plugin_id="core.provider_a"),
            ActivePluginDescriptor(plugin_id="core.provider_b"),
            ActivePluginDescriptor(
                plugin_id="core.chat",
                required_capabilities=("filesystem.read",),
            ),
        ),
        providers=(
            ActiveCapabilityProviderDescriptor(
                provider_id="core.provider_a.filesystem.read",
                provider_plugin_id="core.provider_a",
                capability_name="filesystem.read",
                risk_class=RiskClass.LOW,
            ),
            ActiveCapabilityProviderDescriptor(
                provider_id="core.provider_b.filesystem.read",
                provider_plugin_id="core.provider_b",
                capability_name="filesystem.read",
                risk_class=RiskClass.LOW,
            ),
        ),
    )


if __name__ == "__main__":
    unittest.main()
