"""Native role choices are current provider metadata, never invocation authority."""

from __future__ import annotations

import unittest
from dataclasses import replace
from unittest.mock import patch

from fastapi.testclient import TestClient

from branespace.app.server.features.onboarding.composition import AppOnboardingReader
from branespace.app.services.agents.tools.native.provider_options import (
    list_available_agent_tool_provider_options,
)
from branespace.surfaces.http.features.onboarding.contracts import NativeToolOptionProjection
from tests.integration.agents.function_tool_preparation.profiles import test_preparation
from tests.integration.onboarding.test_http_onboarding import _app

PATH = "/api/v1/onboarding/native-tool-options"
HEADERS = {"Authorization": "Bearer test"}


class NativeToolOptionsHttpTests(unittest.TestCase):
    def test_real_mounted_native_options_track_provider_availability_without_effects(self):
        support = test_preparation.FunctionToolProfilePreparationTests()
        self.addCleanup(support.doCleanups)
        fixture = support.harness(native=True)
        reader = self.enterContext(
            AppOnboardingReader(
                app_home=fixture.home,
                plugin_source_roots=(fixture.root,),
                mounted_runtime=fixture.mounted,
            )
        )
        client = TestClient(_app(reader))
        self.addCleanup(client.close)
        before = fixture.events.list_events()
        with patch("socket.getaddrinfo", side_effect=AssertionError("Choices must not use DNS")):
            available = client.get(PATH, headers=HEADERS)
            fixture.native_control.write_text("unavailable")
            unavailable = client.get(PATH, headers=HEADERS)
            fixture.native_control.write_text("available")
            recovered = client.get(PATH, headers=HEADERS)
        self.assertEqual(available.status_code, 200, available.text)
        self.assertEqual(available.headers["cache-control"], "no-store")
        self.assertEqual(
            available.json(),
            {
                "schema_version": 1,
                "options": [
                    {
                        "capability_name": "image.generate",
                        "provider_id": "ai.fixture.native.image_generate",
                        "provider_plugin_id": "ai.fixture.native",
                        "model_id": "fixture.native",
                    },
                    {
                        "capability_name": "web.search",
                        "provider_id": "ai.fixture.native.web_search",
                        "provider_plugin_id": "ai.fixture.native",
                        "model_id": "fixture.native",
                    },
                ],
            },
        )
        self.assertEqual(unavailable.status_code, 200, unavailable.text)
        self.assertEqual(unavailable.json()["options"], [])
        self.assertEqual(recovered.json(), available.json())

        # An older image contract cannot be presented as a current image role.
        def legacy_image_options(**kwargs):
            return tuple(
                replace(item, contract=replace(item.contract, contract_id="image.generate.v1"))
                if kwargs["capability_name"] == "image.generate"
                else item
                for item in list_available_agent_tool_provider_options(**kwargs)
            )

        with patch(
            "branespace.app.server.features.onboarding.composition."
            "list_available_agent_tool_provider_options",
            side_effect=legacy_image_options,
        ):
            legacy = client.get(PATH, headers=HEADERS)
        self.assertEqual(legacy.status_code, 200, legacy.text)
        self.assertEqual(
            [item["capability_name"] for item in legacy.json()["options"]],
            ["web.search"],
        )
        self.assertEqual(fixture.events.list_events(), before)

    def test_authority_and_closed_query_precede_reader(self):
        class Reader:
            def list_native_tool_options(self):
                raise AssertionError("Reader must not run before authority and query admission")

        with TestClient(_app(Reader())) as client:
            self.assertEqual(client.get(PATH).status_code, 401)
            self.assertEqual(
                client.get(PATH, headers=[("Authorization", "Bearer test")] * 2).status_code, 401
            )
            self.assertEqual(
                client.get(PATH + "?unexpected=secret", headers=HEADERS).status_code, 422
            )

    def test_missing_duplicate_invalid_and_failing_options_are_sanitized(self):
        option = NativeToolOptionProjection("image.generate", "fixture.image", "fixture", "model")
        for value in (
            (option, option),
            (replace(option, capability_name="model.infer"),),
            (replace(option, model_id=" PRIVATE "),),
            (option,) * 257,
            RuntimeError("PRIVATE"),
        ):
            with self.subTest(value=value):

                class Reader:
                    def __init__(self, result):
                        self.result = result

                    def list_native_tool_options(self):
                        if isinstance(self.result, Exception):
                            raise self.result
                        return self.result

                with TestClient(_app(Reader(value))) as client:
                    response = client.get(PATH, headers=HEADERS)
                self.assertEqual(response.status_code, 503, response.text)
                self.assertEqual(response.headers["cache-control"], "no-store")
                self.assertNotIn("PRIVATE", response.text)
        with TestClient(_app(object())) as client:
            self.assertEqual(client.get(PATH, headers=HEADERS).status_code, 503)


if __name__ == "__main__":
    unittest.main()
