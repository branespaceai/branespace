from __future__ import annotations

import unittest
from dataclasses import fields

from branespace.app.services.extensions.runtime import (
    PluginRuntimeLoadResult,
    RuntimeRegistrationContext,
)
from branespace.kernel.domain.governance.permissions import RiskClass
from branespace.kernel.domain.models.model_embedding import (
    MODEL_EMBED_CAPABILITY_NAME,
)
from branespace.kernel.domain.models.model_inference import MODEL_INFER_CAPABILITY_NAME
from tests.support.models.provider_options import (
    _UNAVAILABLE_REASON,
    PROVIDER_ID,
    PROVIDER_PLUGIN_ID,
    _options_fixture,
)


def _registration_handler(request: object, context: object) -> dict[str, object]:
    raise AssertionError("model provider handler must not run during options registration")


def _registration_resolver(query: object, context: object) -> tuple[dict[str, object], ...]:
    raise AssertionError("model provider options resolver must not run during registration")


def _registration_context() -> RuntimeRegistrationContext:
    context = RuntimeRegistrationContext(plugin_id=PROVIDER_PLUGIN_ID)
    context.provide_capability(
        provider_id=PROVIDER_ID,
        capability_name=MODEL_EMBED_CAPABILITY_NAME,
        risk_class=RiskClass.HIGH,
        handler=_registration_handler,
    )
    return context


class ModelProviderOptionsRegistrationTests(unittest.TestCase):
    def test_registration_rejects_missing_or_foreign_provider_and_invalid_signature(
        self,
    ) -> None:
        async def async_resolver(query: object, context: object) -> tuple[object, ...]:
            return ()

        invalid_resolvers = (
            None,
            lambda query: (),
            lambda query, context, extra: (),
            lambda query, context=None: (),
            lambda *args: (),
            async_resolver,
        )
        for resolver in invalid_resolvers:
            with self.subTest(resolver=resolver):
                context = _registration_context()
                with self.assertRaises((TypeError, ValueError)):
                    context.declare_model_provider_options(
                        provider_id=PROVIDER_ID,
                        resolver=resolver,
                    )

        for provider_id in ("ai.branespace.missing", " padded "):
            with self.subTest(provider_id=provider_id):
                context = _registration_context()
                with self.assertRaises((TypeError, ValueError)):
                    context.declare_model_provider_options(
                        provider_id=provider_id,
                        resolver=_registration_resolver,
                    )

    def test_diagnostic_plugin_result_never_carries_options_resolver_callable(self) -> None:
        field_names = {item.name for item in fields(PluginRuntimeLoadResult)}

        self.assertFalse(any("provider_options" in name for name in field_names))
        self.assertFalse(any("options_resolver" in name for name in field_names))


class ModelProviderOptionsQueryTests(unittest.TestCase):
    def test_invalid_provider_selector_never_escapes_its_bound_into_the_result(self) -> None:
        with _options_fixture() as fixture:
            for provider_id in ("x" * 1_000_000, "invalid\ud800selector"):
                with self.subTest(provider_id_length=len(provider_id)):
                    result = fixture.list_options(provider_id=provider_id)
                    self.assertEqual(result.state, "unavailable")
                    self.assertEqual(result.requested_provider_id, "unavailable")
                    self.assertEqual(result.options, ())

    def test_inference_option_forbids_embedding_target(self) -> None:
        with _options_fixture(
            capability_name=MODEL_INFER_CAPABILITY_NAME,
            return_source="return _envelope([_available_option()])",
        ) as fixture:
            result = fixture.list_options()
            provider_call_count = fixture.provider_call_count

        self.assertEqual(result.capability_name, MODEL_INFER_CAPABILITY_NAME)
        self.assertEqual(result.state, "unavailable")
        self.assertEqual(result.reason, _UNAVAILABLE_REASON)
        self.assertEqual(result.options, ())
        self.assertEqual(provider_call_count, 0)


if __name__ == "__main__":
    unittest.main()
