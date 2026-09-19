from __future__ import annotations

import unittest

from branespace.app.services.extensions.registry_sources import (
    DEVELOPMENT_MODE_ENVIRONMENT_VARIABLE,
    DEVELOPMENT_REGISTRY_URL_ENVIRONMENT_VARIABLE,
    OFFICIAL_PLUGIN_REGISTRY_BASE_URL,
    PluginRegistryRecommendationConfigurationError,
    plugin_registry_source_recommendation_from_environment,
)


class PluginRegistryRecommendationTests(unittest.TestCase):
    def test_empty_environment_returns_the_source_owned_official_recommendation(
        self,
    ) -> None:
        result = plugin_registry_source_recommendation_from_environment({})

        self.assertEqual(result.kind, "official")
        self.assertEqual(result.base_url, OFFICIAL_PLUGIN_REGISTRY_BASE_URL)
        self.assertFalse(result.allow_insecure_http)
        self.assertTrue(result.requires_explicit_confirmation)

    def test_explicit_development_mode_admits_only_a_loopback_recommendation(
        self,
    ) -> None:
        result = plugin_registry_source_recommendation_from_environment(
            {
                DEVELOPMENT_MODE_ENVIRONMENT_VARIABLE: "1",
                DEVELOPMENT_REGISTRY_URL_ENVIRONMENT_VARIABLE: "http://127.0.0.1:5179/",
            }
        )

        self.assertEqual(result.kind, "custom")
        self.assertEqual(result.base_url, "http://127.0.0.1:5179")
        self.assertTrue(result.allow_insecure_http)
        self.assertEqual(result.display_name, "Local development Registry")

    def test_development_registry_without_explicit_mode_fails_closed(self) -> None:
        with self.assertRaisesRegex(
            PluginRegistryRecommendationConfigurationError,
            "requires BRANESPACE_DEVELOPMENT_MODE=1",
        ):
            plugin_registry_source_recommendation_from_environment(
                {DEVELOPMENT_REGISTRY_URL_ENVIRONMENT_VARIABLE: ("http://127.0.0.1:5179")}
            )

    def test_non_loopback_or_official_development_recommendations_fail_closed(
        self,
    ) -> None:
        for value in (
            "http://registry.company.test:5179",
            OFFICIAL_PLUGIN_REGISTRY_BASE_URL,
        ):
            with (
                self.subTest(value=value),
                self.assertRaises(PluginRegistryRecommendationConfigurationError),
            ):
                plugin_registry_source_recommendation_from_environment(
                    {
                        DEVELOPMENT_MODE_ENVIRONMENT_VARIABLE: "1",
                        DEVELOPMENT_REGISTRY_URL_ENVIRONMENT_VARIABLE: value,
                    }
                )

    def test_malformed_development_mode_fails_even_without_a_registry_url(self) -> None:
        with self.assertRaisesRegex(
            PluginRegistryRecommendationConfigurationError,
            "must be exactly 1",
        ):
            plugin_registry_source_recommendation_from_environment(
                {DEVELOPMENT_MODE_ENVIRONMENT_VARIABLE: "true"}
            )


if __name__ == "__main__":
    unittest.main()
