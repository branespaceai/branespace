from __future__ import annotations

import asyncio
import unittest
from dataclasses import fields

from fastapi.testclient import TestClient

from branespace.app.server.features.models.composition import AppModelProviderOptionsReader
from branespace.app.services.extensions.runtime import (
    PluginRuntimeLoadResult,
    RuntimeRegistrationContext,
    mount_plugin_runtime,
)
from branespace.app.services.models.provider_options import ModelProviderOptionsError
from branespace.kernel.domain.governance.permissions import RiskClass
from branespace.kernel.domain.model_context.metadata import model_context_facts_payload
from branespace.kernel.domain.models.model_embedding import (
    MODEL_EMBED_CAPABILITY_NAME,
)
from branespace.kernel.domain.models.model_inference import MODEL_INFER_CAPABILITY_NAME
from branespace.kernel.domain.substrate.status import KernelStatus
from branespace.surfaces.http.application.asgi import create_asgi_app
from branespace.surfaces.http.application.services import HttpServices
from tests.support.http.fakes import FakeAuthorityVerifier, StaticStatusService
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
    def test_local_advice_requires_explicit_discovery_and_preserves_binding(self) -> None:
        target = model_context_facts_payload(model_revision="model-r1")
        advice = {
            "memory_fit": "tight",
            "parameter_count": 4_000_000_000,
            "supports_thinking": False,
        }
        resolver = f"""
context.require_bound_connection_settings()
_append_query_log({{"requested": query.include_model_advice}})
row = _available_option()
row["resolved_target"] = {target!r}
row["supports_image_input"] = True
if query.include_model_advice:
    row["model_advice"] = {advice!r}
return _envelope([row])
"""
        fixture = self.enterContext(
            _options_fixture(
                capability_name=MODEL_INFER_CAPABILITY_NAME,
                local_runtime=True,
                resolver_body=resolver,
            )
        )
        runtime = self.enterContext(fixture.load_runtime())
        roots = (fixture.plugin_source_root,)
        mounted = mount_plugin_runtime(
            home=fixture.app_home, loading_result=runtime, source_roots=roots
        )
        self.addCleanup(lambda: asyncio.run(mounted.stop()))
        reader = AppModelProviderOptionsReader(
            app_home=fixture.app_home,
            plugin_source_roots=roots,
            mounted_runtime=mounted,
        )
        services = HttpServices(
            status_service=StaticStatusService(KernelStatus(checks=())),
            local_http_command_authority_verifier=FakeAuthorityVerifier(),
            model_provider_options_reader=reader,
        )
        client = self.enterContext(TestClient(create_asgi_app(services=services)))
        path = f"/api/v1/model-provider-options/{PROVIDER_ID}"
        headers = {"Authorization": "Bearer test-authority"}
        accept = {"Accept": "application/json; profile=model-advice"}
        self.assertEqual(client.get(path, headers=accept).status_code, 401)
        plain = client.get(path, headers=headers)
        hinted = client.get(path, headers=headers | accept)
        self.assertEqual(plain.status_code, 200, plain.text)
        self.assertEqual(hinted.status_code, 200, hinted.text)
        self.assertEqual(hinted.headers["cache-control"], "no-store")
        payload = hinted.json()
        self.assertEqual(payload["options"][0].pop("model_advice"), advice)
        self.assertEqual(payload, plain.json())
        self.assertEqual(fixture.query_log(), [{"requested": False}, {"requested": True}])
        model = payload["options"][0]["model_id"]
        before = fixture.resolve_option(runtime, model)
        after = fixture.resolve_option(runtime, model, include_model_advice=True)
        self.assertIsNotNone(after.model_advice)
        self.assertIs(after.model_advice.supports_thinking, False)
        self.assertTrue(after.supports_image_input)
        self.assertEqual(before, after)
        self.assertEqual(hash(before), hash(after))
        self.assertEqual(before.binding_observation(), after.binding_observation())
        self.assertNotIn("model_advice", after.binding_observation())
        self.assertEqual(fixture.provider_call_count, 0)

    def test_only_local_inference_resolvers_receive_the_advice_request(self) -> None:
        resolver = """
context.require_bound_connection_settings()
_append_query_log({"requested": query.include_model_advice})
row = _available_option(query.requested_model_id)
if CAPABILITY_NAME == "model.infer":
    row["resolved_target"] = None
return _envelope([row])
"""
        for capability, local in (
            (MODEL_EMBED_CAPABILITY_NAME, True),
            (MODEL_INFER_CAPABILITY_NAME, False),
        ):
            with (
                self.subTest(capability=capability),
                _options_fixture(
                    capability_name=capability,
                    local_runtime=local,
                    resolver_body=resolver,
                ) as fixture,
                fixture.load_runtime() as runtime,
            ):
                option = fixture.resolve_option(runtime, "legacy", include_model_advice=True)
                self.assertIsNone(option.model_advice)
                self.assertEqual(fixture.query_log(), [{"requested": False}])
                self.assertEqual(fixture.provider_call_count, 0)

    def test_unknown_or_malformed_advice_cannot_enter_discovery(self) -> None:
        target = model_context_facts_payload(model_revision="model-r2")
        valid = {"memory_fit": "unknown", "parameter_count": None}
        invalid = {
            "null": None,
            "zero": {**valid, "parameter_count": 0},
            "bool": {**valid, "parameter_count": True},
            "large": {**valid, "parameter_count": 2**53},
            "fraction": {**valid, "parameter_count": 1.5},
            "bad-fit": {**valid, "memory_fit": "private"},
            "extra": {**valid, "other": "private"},
            "missing": {"memory_fit": "tight"},
            "thinking-null": {**valid, "supports_thinking": None},
            "thinking-int": {**valid, "supports_thinking": 1},
            "thinking-text": {**valid, "supports_thinking": "false"},
        }
        resolver = f"""
context.require_bound_connection_settings()
name = query.requested_model_id
row = _available_option(name)
row["resolved_target"] = {target!r}
if name == "legacy":
    return _envelope([row])
if name == "unversioned":
    row["resolved_target"]["model_revision"] = None
if name == "unavailable":
    row["availability"] = "unavailable"
row["model_advice"] = {invalid!r}.get(name, {valid!r})
return _envelope([row])
"""
        for local in (True, False):
            with (
                _options_fixture(
                    capability_name=MODEL_INFER_CAPABILITY_NAME,
                    local_runtime=local,
                    resolver_body=resolver,
                ) as fixture,
                fixture.load_runtime() as runtime,
            ):
                legacy = fixture.resolve_option(runtime, "legacy", include_model_advice=True)
                self.assertIsNone(legacy.model_advice)
                with self.assertRaises(ModelProviderOptionsError):
                    fixture.resolve_option(runtime, "unsolicited")
                if not local:
                    with self.assertRaises(ModelProviderOptionsError):
                        fixture.resolve_option(runtime, "foreign", include_model_advice=True)
                    self.assertEqual(fixture.provider_call_count, 0)
                    continue
                option = fixture.resolve_option(runtime, "valid", include_model_advice=True)
                self.assertIsNone(option.model_advice.parameter_count)
                self.assertIsNone(option.model_advice.supports_thinking)
                for name in (*invalid, "unversioned", "unavailable"):
                    with self.subTest(name=name), self.assertRaises(ModelProviderOptionsError):
                        fixture.resolve_option(runtime, name, include_model_advice=True)
                self.assertEqual(fixture.provider_call_count, 0)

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
