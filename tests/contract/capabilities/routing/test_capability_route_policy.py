from __future__ import annotations

import unittest

from branespace.kernel.domain.capabilities.capability_routing import (
    CapabilityRouteRequest,
    CapabilityRouteState,
    CapabilityRouteValidationError,
)
from branespace.kernel.domain.governance.permissions import RiskClass
from branespace.kernel.services.capabilities.registry import (
    ActiveCapabilityProviderDescriptor,
    ActiveCapabilityRegistry,
    ActivePluginDescriptor,
)
from branespace.kernel.services.capabilities.routing import CapabilityRoutePolicy


class CapabilityRoutePolicyTests(unittest.TestCase):
    def test_request_validates_capability_name_and_provider_id(self) -> None:
        request = CapabilityRouteRequest(
            capability_name="model.infer",
            provider_id="models.local.default",
        )

        self.assertEqual(request.capability_name, "model.infer")
        self.assertEqual(request.provider_id, "models.local.default")

        invalid_requests = (
            {"capability_name": "", "provider_id": None},
            {"capability_name": " model.infer", "provider_id": None},
            {"capability_name": "model.infer ", "provider_id": None},
            {"capability_name": 1, "provider_id": None},
            {"capability_name": "model.infer", "provider_id": ""},
            {"capability_name": "model.infer", "provider_id": " models.local.default"},
            {"capability_name": "model.infer", "provider_id": "models.local.default "},
            {"capability_name": "model.infer", "provider_id": 1},
        )

        for kwargs in invalid_requests:
            with self.subTest(kwargs=kwargs), self.assertRaises(CapabilityRouteValidationError):
                CapabilityRouteRequest(**kwargs)  # type: ignore[arg-type]

    def test_no_provider_returns_none_route(self) -> None:
        decision = CapabilityRoutePolicy(empty_registry()).decide(
            CapabilityRouteRequest(capability_name="model.infer")
        )

        self.assertIs(decision.state, CapabilityRouteState.NONE)
        self.assertEqual(decision.reason, "capability has no active providers.")
        self.assertEqual(decision.capability_name, "model.infer")
        self.assertIsNone(decision.requested_provider_id)
        self.assertEqual(decision.provider_count, 0)
        self.assertIsNone(decision.selected_provider)
        self.assertEqual(decision.providers, ())

    def test_one_provider_without_explicit_provider_id_returns_selected_route(self) -> None:
        registry = registry_with(
            plugins=[active_plugin("models.local")],
            providers=[
                active_provider(
                    "models.local.default",
                    provider_plugin_id="models.local",
                    capability_name="model.infer",
                    risk_class=RiskClass.MEDIUM,
                )
            ],
        )

        decision = CapabilityRoutePolicy(registry).decide(
            CapabilityRouteRequest(capability_name="model.infer")
        )

        self.assertIs(decision.state, CapabilityRouteState.SELECTED)
        self.assertEqual(decision.reason, "exactly one provider matched capability.")
        self.assertEqual(decision.provider_count, 1)
        self.assertIsNotNone(decision.selected_provider)
        self.assertEqual(decision.selected_provider.provider_id, "models.local.default")
        self.assertEqual(decision.selected_provider.provider_plugin_id, "models.local")
        self.assertEqual(decision.selected_provider.capability_name, "model.infer")
        self.assertEqual(decision.selected_provider.risk_class, "medium")
        self.assertEqual(decision.providers, (decision.selected_provider,))

    def test_multiple_providers_without_explicit_provider_id_returns_ambiguous_route(
        self,
    ) -> None:
        registry = registry_with(
            plugins=[
                active_plugin("models.zed"),
                active_plugin("models.alpha"),
            ],
            providers=[
                active_provider(
                    "provider.zed",
                    provider_plugin_id="models.zed",
                    capability_name="model.infer",
                    risk_class=RiskClass.HIGH,
                ),
                active_provider(
                    "provider.alpha",
                    provider_plugin_id="models.alpha",
                    capability_name="model.infer",
                ),
            ],
        )

        decision = CapabilityRoutePolicy(registry).decide(
            CapabilityRouteRequest(capability_name="model.infer")
        )

        self.assertIs(decision.state, CapabilityRouteState.AMBIGUOUS)
        self.assertEqual(decision.reason, "capability has multiple active providers.")
        self.assertEqual(decision.provider_count, 2)
        self.assertIsNone(decision.selected_provider)
        self.assertEqual(
            tuple(provider.provider_id for provider in decision.providers),
            ("provider.alpha", "provider.zed"),
        )

    def test_explicit_provider_id_selects_matching_provider(self) -> None:
        registry = registry_with(
            plugins=[
                active_plugin("models.local"),
                active_plugin("models.hosted"),
            ],
            providers=[
                active_provider(
                    "models.local.default",
                    provider_plugin_id="models.local",
                    capability_name="model.infer",
                ),
                active_provider(
                    "models.hosted.default",
                    provider_plugin_id="models.hosted",
                    capability_name="model.infer",
                    risk_class=RiskClass.MEDIUM,
                ),
            ],
        )

        decision = CapabilityRoutePolicy(registry).decide(
            CapabilityRouteRequest(
                capability_name="model.infer",
                provider_id="models.hosted.default",
            )
        )

        self.assertIs(decision.state, CapabilityRouteState.SELECTED)
        self.assertEqual(decision.reason, "explicit provider matched capability.")
        self.assertEqual(decision.requested_provider_id, "models.hosted.default")
        self.assertEqual(decision.provider_count, 2)
        self.assertIsNotNone(decision.selected_provider)
        self.assertEqual(decision.selected_provider.provider_id, "models.hosted.default")
        self.assertEqual(decision.selected_provider.provider_plugin_id, "models.hosted")
        self.assertEqual(decision.selected_provider.capability_name, "model.infer")
        self.assertEqual(decision.selected_provider.risk_class, "medium")

    def test_unknown_explicit_provider_id_returns_invalid_provider_route(self) -> None:
        registry = registry_with(
            plugins=[active_plugin("models.local")],
            providers=[
                active_provider(
                    "models.local.default",
                    provider_plugin_id="models.local",
                    capability_name="model.infer",
                )
            ],
        )

        decision = CapabilityRoutePolicy(registry).decide(
            CapabilityRouteRequest(
                capability_name="model.infer",
                provider_id="missing.provider",
            )
        )

        self.assertIs(decision.state, CapabilityRouteState.INVALID_PROVIDER)
        self.assertEqual(decision.reason, "requested provider is not active.")
        self.assertEqual(decision.provider_count, 1)
        self.assertIsNone(decision.selected_provider)

    def test_explicit_provider_id_for_another_capability_returns_mismatch_route(self) -> None:
        registry = registry_with(
            plugins=[
                active_plugin("models.local"),
                active_plugin("browser.local"),
            ],
            providers=[
                active_provider(
                    "models.local.default",
                    provider_plugin_id="models.local",
                    capability_name="model.infer",
                ),
                active_provider(
                    "browser.local.default",
                    provider_plugin_id="browser.local",
                    capability_name="browser.navigate",
                    risk_class=RiskClass.HIGH,
                ),
            ],
        )

        decision = CapabilityRoutePolicy(registry).decide(
            CapabilityRouteRequest(
                capability_name="model.infer",
                provider_id="browser.local.default",
            )
        )

        self.assertIs(decision.state, CapabilityRouteState.CAPABILITY_MISMATCH)
        self.assertEqual(
            decision.reason,
            "requested provider does not provide requested capability.",
        )
        self.assertEqual(decision.provider_count, 1)
        self.assertIsNone(decision.selected_provider)


def empty_registry() -> ActiveCapabilityRegistry:
    return ActiveCapabilityRegistry.from_descriptors(active_plugins=[], providers=[])


def registry_with(
    *,
    plugins: list[ActivePluginDescriptor],
    providers: list[ActiveCapabilityProviderDescriptor],
) -> ActiveCapabilityRegistry:
    return ActiveCapabilityRegistry.from_descriptors(
        active_plugins=plugins,
        providers=providers,
    )


def active_plugin(plugin_id: str) -> ActivePluginDescriptor:
    return ActivePluginDescriptor(plugin_id=plugin_id)


def active_provider(
    provider_id: str,
    *,
    provider_plugin_id: str,
    capability_name: str,
    risk_class: RiskClass = RiskClass.LOW,
) -> ActiveCapabilityProviderDescriptor:
    return ActiveCapabilityProviderDescriptor(
        provider_id=provider_id,
        provider_plugin_id=provider_plugin_id,
        capability_name=capability_name,
        risk_class=risk_class,
    )


if __name__ == "__main__":
    unittest.main()
