from __future__ import annotations

import unittest

from branespace.kernel.domain.capabilities.capability_routing import (
    CapabilityRouteRequest,
    CapabilityRouteState,
    CapabilityRouteValidationError,
)
from branespace.kernel.domain.governance.permissions import RiskClass
from branespace.kernel.services.capabilities.routing import CapabilityRoutePolicy
from tests.support.capabilities.registry import ProviderSpec, registry_with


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

    def test_routes_without_a_selection(self) -> None:
        model = "model.infer"
        local = ProviderSpec("models.local.default", "models.local", model)
        zed = ProviderSpec("provider.zed", "models.zed", model, RiskClass.HIGH)
        alpha = ProviderSpec("provider.alpha", "models.alpha", model)
        browser = ProviderSpec(
            "browser.local.default", "browser.local", "browser.navigate", RiskClass.HIGH
        )
        for state, specs, requested, candidates, reason in (
            (CapabilityRouteState.NONE, (), None, (), "capability has no active providers."),
            (
                CapabilityRouteState.AMBIGUOUS,
                (zed, alpha),
                None,
                ("provider.alpha", "provider.zed"),
                "capability has multiple active providers.",
            ),
            (
                CapabilityRouteState.INVALID_PROVIDER,
                (local,),
                "missing.provider",
                ("models.local.default",),
                "requested provider is not active.",
            ),
            (
                CapabilityRouteState.CAPABILITY_MISMATCH,
                (local, browser),
                "browser.local.default",
                ("models.local.default",),
                "requested provider does not provide requested capability.",
            ),
        ):
            with self.subTest(state=state):
                request = (
                    CapabilityRouteRequest(model)
                    if requested is None
                    else CapabilityRouteRequest(model, requested)
                )
                decision = CapabilityRoutePolicy(registry_with(*specs)).decide(request)
                self.assertIs(decision.state, state)
                self.assertEqual(decision.reason, reason)
                self.assertEqual(decision.capability_name, model)
                if requested is None:
                    self.assertIsNone(decision.requested_provider_id)
                else:
                    self.assertEqual(decision.requested_provider_id, requested)
                self.assertIsNone(decision.selected_provider)
                self.assertEqual(decision.provider_count, len(candidates))
                self.assertEqual(tuple(p.provider_id for p in decision.providers), candidates)
                if not candidates:
                    self.assertEqual(decision.providers, ())

    def test_single_and_explicit_provider_selection(self) -> None:
        model = "model.infer"
        local = ProviderSpec("models.local.default", "models.local", model, RiskClass.MEDIUM)
        hosted = ProviderSpec("models.hosted.default", "models.hosted", model, RiskClass.MEDIUM)
        for request, specs, expected, reason in (
            (
                CapabilityRouteRequest(model),
                (local,),
                local,
                "exactly one provider matched capability.",
            ),
            (
                CapabilityRouteRequest(model, "models.hosted.default"),
                (ProviderSpec("models.local.default", "models.local", model), hosted),
                hosted,
                "explicit provider matched capability.",
            ),
        ):
            with self.subTest(requested=request.provider_id):
                decision = CapabilityRoutePolicy(registry_with(*specs)).decide(request)
                self.assertIs(decision.state, CapabilityRouteState.SELECTED)
                self.assertEqual(decision.reason, reason)
                self.assertEqual(decision.capability_name, model)
                self.assertEqual(decision.provider_count, len(specs))
                selected = decision.selected_provider
                self.assertIsNotNone(selected)
                self.assertEqual(selected.provider_id, expected.provider_id)
                self.assertEqual(selected.provider_plugin_id, expected.plugin_id)
                self.assertEqual(selected.capability_name, model)
                self.assertEqual(selected.risk_class, "medium")
                if request.provider_id is None:
                    self.assertIsNone(decision.requested_provider_id)
                    self.assertEqual(decision.providers, (selected,))
                else:
                    self.assertEqual(decision.requested_provider_id, "models.hosted.default")
                    self.assertEqual(
                        tuple(p.provider_id for p in decision.providers),
                        ("models.hosted.default", "models.local.default"),
                    )


if __name__ == "__main__":
    unittest.main()
