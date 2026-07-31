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
    def test_declared_low_risk_capability_is_allowed_by_default(self) -> None:
        broker = PermissionBroker(
            active_capabilities=capability_registry(
                "filesystem.read",
                caller_requires=("filesystem.read",),
            )
        )

        decision = broker.decide(
            PermissionRequest(
                caller_plugin_id="core.chat",
                capability_name="filesystem.read",
            )
        )

        self.assertTrue(decision.allowed)
        self.assertEqual(decision.reason, "declared low-risk capability allowed.")
        self.assertEqual(decision.request.capability_name, "filesystem.read")

    def test_undeclared_capability_is_denied(self) -> None:
        broker = PermissionBroker(
            active_capabilities=capability_registry(
                "filesystem.read",
                caller_requires=("filesystem.read",),
            )
        )

        decision = broker.decide(
            PermissionRequest(
                caller_plugin_id="core.chat",
                capability_name="shell.exec",
            )
        )

        self.assertFalse(decision.allowed)
        self.assertEqual(decision.reason, "capability has no registered provider.")

    def test_medium_risk_capability_is_denied_by_default(self) -> None:
        broker = PermissionBroker(
            active_capabilities=capability_registry(
                "browser.open",
                risk_class=RiskClass.MEDIUM,
                caller_requires=("browser.open",),
            )
        )

        decision = broker.decide(
            PermissionRequest(
                caller_plugin_id="core.chat",
                capability_name="browser.open",
            )
        )

        self.assertFalse(decision.allowed)
        self.assertEqual(decision.reason, "risk class medium requires an explicit grant.")

    def test_high_critical_and_physical_risk_capabilities_are_denied_by_default(self) -> None:
        cases = (
            (RiskClass.HIGH, "filesystem.write"),
            (RiskClass.CRITICAL, "payment.spend"),
            (RiskClass.PHYSICAL_OBSERVE, "robot.observe"),
            (RiskClass.PHYSICAL_SIMULATE, "robot.simulate"),
            (RiskClass.PHYSICAL_ACTUATE, "robot.actuate"),
            (RiskClass.PHYSICAL_EMERGENCY_STOP, "robot.emergency_stop"),
        )

        for risk_class, capability_name in cases:
            broker = PermissionBroker(
                active_capabilities=capability_registry(
                    capability_name,
                    risk_class=risk_class,
                    caller_requires=(capability_name,),
                )
            )

            with self.subTest(risk_class=risk_class):
                decision = broker.decide(
                    PermissionRequest(
                        caller_plugin_id="core.chat",
                        capability_name=capability_name,
                    )
                )

            self.assertFalse(decision.allowed)
            self.assertEqual(
                decision.reason,
                f"risk class {risk_class.value} requires an explicit grant.",
            )

    def test_explicit_grant_allows_declared_capability(self) -> None:
        broker = PermissionBroker(
            active_capabilities=capability_registry(
                "filesystem.write",
                risk_class=RiskClass.HIGH,
                caller_requires=("filesystem.write",),
            ),
            grants=[
                PermissionGrant(
                    caller_plugin_id="core.chat",
                    capability_name="filesystem.write",
                    risk_class=RiskClass.HIGH,
                )
            ],
        )

        decision = broker.decide(
            PermissionRequest(
                caller_plugin_id="core.chat",
                capability_name="filesystem.write",
            )
        )

        self.assertTrue(decision.allowed)
        self.assertEqual(decision.reason, "explicit grant matched.")

    def test_grant_does_not_allow_undeclared_capability(self) -> None:
        broker = PermissionBroker(
            active_capabilities=capability_registry(
                "filesystem.read",
                caller_requires=("filesystem.read",),
            ),
            grants=[
                PermissionGrant(
                    caller_plugin_id="core.chat",
                    capability_name="shell.exec",
                    risk_class=RiskClass.HIGH,
                )
            ],
        )

        decision = broker.decide(
            PermissionRequest(
                caller_plugin_id="core.chat",
                capability_name="shell.exec",
            )
        )

        self.assertFalse(decision.allowed)
        self.assertEqual(decision.reason, "capability has no registered provider.")

    def test_decisions_are_deterministic_and_inspectable(self) -> None:
        broker = PermissionBroker(
            active_capabilities=capability_registry(
                "filesystem.read",
                caller_requires=("filesystem.read",),
            )
        )
        request = PermissionRequest(
            caller_plugin_id="core.chat",
            capability_name="filesystem.read",
        )

        first_decision = broker.decide(request)
        second_decision = broker.decide(request)

        self.assertEqual(first_decision, second_decision)
        self.assertIs(first_decision.request, request)

    def test_caller_cannot_downgrade_registered_high_risk_capability(self) -> None:
        broker = PermissionBroker(
            active_capabilities=capability_registry(
                "payment.spend",
                risk_class=RiskClass.CRITICAL,
                caller_requires=("payment.spend",),
            )
        )

        decision = broker.decide(
            PermissionRequest(
                caller_plugin_id="core.chat",
                capability_name="payment.spend",
            )
        )

        self.assertFalse(decision.allowed)
        self.assertEqual(decision.reason, "risk class critical requires an explicit grant.")

    def test_ambiguous_capability_provider_is_denied(self) -> None:
        broker = PermissionBroker(active_capabilities=ambiguous_capability_registry())

        decision = broker.decide(
            PermissionRequest(
                caller_plugin_id="core.chat",
                capability_name="filesystem.read",
            )
        )

        self.assertFalse(decision.allowed)
        self.assertEqual(decision.reason, "capability has multiple registered providers.")

    def test_selected_low_risk_provider_is_allowed_by_default(self) -> None:
        registry = capability_registry(
            "filesystem.read",
            caller_requires=("filesystem.read",),
        )
        broker = PermissionBroker(active_capabilities=registry)
        request = PermissionRequest(
            caller_plugin_id="core.chat",
            capability_name="filesystem.read",
        )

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
        request = PermissionRequest(
            caller_plugin_id="core.chat",
            capability_name="filesystem.read",
        )

        implicit_decision = broker.decide(request)
        selected_decision = broker.decide_for_provider(
            request,
            registry.descriptors_for("filesystem.read")[0],
        )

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

    def test_selected_provider_capability_mismatch_is_denied(self) -> None:
        broker = PermissionBroker(
            active_capabilities=capability_registry(
                "filesystem.read",
                caller_requires=("filesystem.read",),
            )
        )

        decision = broker.decide_for_provider(
            PermissionRequest(
                caller_plugin_id="core.chat",
                capability_name="filesystem.read",
            ),
            ActiveCapabilityProviderDescriptor(
                provider_id="core.provider.shell.exec",
                provider_plugin_id="core.provider",
                capability_name="shell.exec",
                risk_class=RiskClass.LOW,
            ),
        )

        self.assertFalse(decision.allowed)
        self.assertEqual(
            decision.reason,
            "selected provider does not provide requested capability.",
        )

    def test_selected_provider_must_be_registered_for_requested_capability(self) -> None:
        registry = capability_registry(
            "filesystem.read",
            caller_requires=("filesystem.read",),
        )
        broker = PermissionBroker(active_capabilities=registry)

        decision = broker.decide_for_provider(
            PermissionRequest(
                caller_plugin_id="core.chat",
                capability_name="filesystem.read",
            ),
            ActiveCapabilityProviderDescriptor(
                provider_id="core.provider.unregistered.filesystem.read",
                provider_plugin_id="core.provider",
                capability_name="filesystem.read",
                risk_class=RiskClass.LOW,
            ),
        )

        self.assertFalse(decision.allowed)
        self.assertEqual(decision.reason, "selected provider is not registered.")

    def test_selected_high_risk_provider_requires_matching_grant(self) -> None:
        registry = capability_registry(
            "filesystem.write",
            risk_class=RiskClass.HIGH,
            caller_requires=("filesystem.write",),
        )
        request = PermissionRequest(
            caller_plugin_id="core.chat",
            capability_name="filesystem.write",
        )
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

    def test_selected_provider_denies_unknown_caller(self) -> None:
        registry = capability_registry("filesystem.read")
        broker = PermissionBroker(active_capabilities=registry)

        decision = broker.decide_for_provider(
            PermissionRequest(
                caller_plugin_id="missing.plugin",
                capability_name="filesystem.read",
            ),
            registry.descriptor_for("filesystem.read"),
        )

        self.assertFalse(decision.allowed)
        self.assertEqual(decision.reason, "caller plugin is not registered.")

    def test_selected_provider_denies_undeclared_caller(self) -> None:
        registry = capability_registry("filesystem.read")
        broker = PermissionBroker(active_capabilities=registry)

        decision = broker.decide_for_provider(
            PermissionRequest(
                caller_plugin_id="core.chat",
                capability_name="filesystem.read",
            ),
            registry.descriptor_for("filesystem.read"),
        )

        self.assertFalse(decision.allowed)
        self.assertEqual(
            decision.reason,
            "caller plugin did not declare required capability.",
        )

    def test_selected_provider_argument_must_be_provider_descriptor(self) -> None:
        broker = PermissionBroker(active_capabilities=capability_registry("filesystem.read"))

        with self.assertRaisesRegex(
            PermissionValidationError,
            "provider must be an ActiveCapabilityProviderDescriptor.",
        ):
            broker.decide_for_provider(
                PermissionRequest(
                    caller_plugin_id="core.chat",
                    capability_name="filesystem.read",
                ),
                "core.provider.filesystem.read",  # type: ignore[arg-type]
            )

    def test_unknown_caller_is_denied_even_for_low_risk_capability(self) -> None:
        broker = PermissionBroker(active_capabilities=capability_registry("filesystem.read"))

        decision = broker.decide(
            PermissionRequest(
                caller_plugin_id="missing.plugin",
                capability_name="filesystem.read",
            )
        )

        self.assertFalse(decision.allowed)
        self.assertEqual(decision.reason, "caller plugin is not registered.")

    def test_caller_must_declare_required_capability(self) -> None:
        broker = PermissionBroker(
            active_capabilities=capability_registry(
                "filesystem.read",
                caller_requires=(),
            )
        )

        decision = broker.decide(
            PermissionRequest(
                caller_plugin_id="core.chat",
                capability_name="filesystem.read",
            )
        )

        self.assertFalse(decision.allowed)
        self.assertEqual(
            decision.reason,
            "caller plugin did not declare required capability.",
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

        decision = broker.decide(
            PermissionRequest(
                caller_plugin_id="core.chat",
                capability_name="filesystem.write",
            )
        )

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
                request=PermissionRequest(
                    caller_plugin_id="core.chat",
                    capability_name="filesystem.read",
                ),
                allowed="yes",  # type: ignore[arg-type]
                reason="ok",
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
