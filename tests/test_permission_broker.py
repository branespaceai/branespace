from __future__ import annotations

import unittest

from branespace.kernel.domain.permissions import (
    PermissionGrant,
    PermissionRequest,
    PermissionValidationError,
    RiskClass,
)
from branespace.kernel.domain.plugins import PluginManifest
from branespace.kernel.services.capabilities.registry import CapabilityRegistry
from branespace.kernel.services.permissions.broker import PermissionBroker


class PermissionBrokerTests(unittest.TestCase):
    def test_declared_low_risk_capability_is_allowed_by_default(self) -> None:
        broker = PermissionBroker(capabilities=capability_registry("filesystem.read"))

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
        broker = PermissionBroker(capabilities=capability_registry("filesystem.read"))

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
            capabilities=capability_registry("browser.open", risk_class=RiskClass.MEDIUM)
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
                capabilities=capability_registry(capability_name, risk_class=risk_class)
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
            capabilities=capability_registry("filesystem.write", risk_class=RiskClass.HIGH),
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
            capabilities=capability_registry("filesystem.read"),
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
        broker = PermissionBroker(capabilities=capability_registry("filesystem.read"))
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
            capabilities=capability_registry("payment.spend", risk_class=RiskClass.CRITICAL)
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
        broker = PermissionBroker(
            capabilities=CapabilityRegistry.from_manifests(
                [
                    plugin_manifest("core.provider_a", provides=("filesystem.read",)),
                    plugin_manifest("core.provider_b", provides=("filesystem.read",)),
                ]
            )
        )

        decision = broker.decide(
            PermissionRequest(
                caller_plugin_id="core.chat",
                capability_name="filesystem.read",
            )
        )

        self.assertFalse(decision.allowed)
        self.assertEqual(decision.reason, "capability has multiple registered providers.")

    def test_permission_grant_rejects_invalid_risk_class(self) -> None:
        with self.assertRaises(PermissionValidationError):
            PermissionGrant(
                caller_plugin_id="core.chat",
                capability_name="filesystem.write",
                risk_class="critical ",  # type: ignore[arg-type]
            )


def capability_registry(
    capability_name: str,
    *,
    risk_class: RiskClass = RiskClass.LOW,
) -> CapabilityRegistry:
    return CapabilityRegistry.from_manifests(
        [plugin_manifest("core.provider", provides=(capability_name,), risk_class=risk_class)]
    )


def plugin_manifest(
    plugin_id: str,
    *,
    provides: tuple[str, ...] = (),
    risk_class: RiskClass = RiskClass.LOW,
) -> PluginManifest:
    return PluginManifest.from_mapping(
        {
            "id": plugin_id,
            "name": plugin_id,
            "version": "0.1.0",
            "type": "feature",
            "entrypoints": {"python": "missing.module:Plugin"},
            "capabilities": {
                "provides": [
                    {"name": capability_name, "risk_class": risk_class.value}
                    for capability_name in provides
                ],
                "requires": [],
            },
            "brane_types": [],
            "relation_types": [],
            "event_types": [],
            "projections": [],
            "streams": [],
            "permissions": [],
            "migrations": [],
            "settings_schema": {},
        }
    )


if __name__ == "__main__":
    unittest.main()
