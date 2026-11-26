from __future__ import annotations

import tempfile
import unittest
from dataclasses import fields, replace
from pathlib import Path
from unittest.mock import patch

from branespace.app.services.extensions.runtime import (
    PluginRuntimeLoadResult,
    PluginRuntimeLoadState,
    RuntimeRegistrationContext,
    load_and_mount_plugin_runtime,
    runtime_admission_unavailable_reason,
)
from branespace.app.services.models.provider_options import (
    MODEL_PROVIDER_OPTION_INSPECTION_REJECTED,
    ModelProviderOption,
    ModelProviderOptionsError,
    ModelProviderOptionsResult,
    inspect_model_provider_option,
    list_model_provider_options,
    list_model_provider_options_from_mounted_runtime,
    resolve_model_provider_option,
)
from branespace.kernel.domain.governance.permissions import RiskClass
from branespace.kernel.domain.models.model_embedding import (
    MODEL_EMBED_CAPABILITY_NAME,
    ModelEmbeddingVectorSpace,
)
from branespace.kernel.domain.models.model_inference import MODEL_INFER_CAPABILITY_NAME
from tests.support.models.provider_options import (
    _UNAVAILABLE_REASON,
    ADDITIONAL_MODEL_EMBED_CONTRACT_ID,
    CONNECTION_TYPE_ID,
    MODEL_ID,
    OTHER_MODEL_ID,
    PROVIDER_ID,
    PROVIDER_PLUGIN_ID,
    _available_embedding_option,
    _build_fixture,
    _event_types,
    _resolver_body,
)

EXTERNAL_RESOLVER_CALL_COUNT = 0


def external_options_resolver(query: object, context: object) -> dict[str, object]:
    global EXTERNAL_RESOLVER_CALL_COUNT
    EXTERNAL_RESOLVER_CALL_COUNT += 1
    return {
        "schema_id": "model.provider_options.v1",
        "provider_id": PROVIDER_ID,
        "capability_name": MODEL_EMBED_CAPABILITY_NAME,
        "options": [_available_embedding_option()],
    }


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
    def test_registration_accepts_one_exact_owned_provider_without_executing_resolver(
        self,
    ) -> None:
        context = _registration_context()

        context.declare_model_provider_options(
            provider_id=PROVIDER_ID,
            resolver=_registration_resolver,
        )

        with self.assertRaises((TypeError, ValueError)):
            context.declare_model_provider_options(
                provider_id=PROVIDER_ID,
                resolver=_registration_resolver,
            )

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

    def test_runtime_rejects_options_resolver_outside_verified_artifact_without_calling_it(
        self,
    ) -> None:
        global EXTERNAL_RESOLVER_CALL_COUNT
        EXTERNAL_RESOLVER_CALL_COUNT = 0
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = _build_fixture(
                Path(tmpdir),
                resolver_source=(
                    "from tests.integration.models.provider_options.test_model_provider_options_facet import "
                    "external_options_resolver as resolve_options\n"
                ),
                resolver_is_complete_source=True,
            )

            result = list_model_provider_options(
                home=fixture.app_home,
                plugin_source_roots=(fixture.plugin_source_root,),
                provider_id=PROVIDER_ID,
            )

        self.assertIs(type(result), ModelProviderOptionsResult)
        self.assertEqual(result.state, "unavailable")
        self.assertEqual(result.reason, _UNAVAILABLE_REASON)
        self.assertEqual(result.options, ())
        self.assertEqual(EXTERNAL_RESOLVER_CALL_COUNT, 0)


class ModelProviderOptionsQueryTests(unittest.TestCase):
    def test_mounted_list_uses_the_exact_host_generation_without_reloading(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = _build_fixture(Path(tmpdir))
            mounted = load_and_mount_plugin_runtime(
                home=fixture.app_home,
                plugin_source_roots=(fixture.plugin_source_root,),
            )

            with patch(
                "branespace.app.services.models.provider_options.queries."
                "load_plugin_runtime_providers",
                side_effect=AssertionError("mounted query must not reload providers"),
            ):
                result = list_model_provider_options_from_mounted_runtime(
                    home=fixture.app_home,
                    plugin_source_roots=(fixture.plugin_source_root,),
                    mounted_runtime=mounted,
                    provider_id=PROVIDER_ID,
                    max_options=7,
                )

            query_log = fixture.query_log()

        self.assertEqual(result.state, "ready")
        self.assertEqual(result.provider_id, PROVIDER_ID)
        self.assertEqual(result.capability_name, MODEL_EMBED_CAPABILITY_NAME)
        self.assertEqual(tuple(option.model_id for option in result.options), (MODEL_ID,))
        self.assertEqual(query_log, [{"requested_model_id": None, "max_options": 7}])
        self.assertEqual(fixture.provider_call_count, 0)

    def test_mounted_list_rejects_a_different_host_composition(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = _build_fixture(Path(tmpdir))
            mounted = load_and_mount_plugin_runtime(
                home=fixture.app_home,
                plugin_source_roots=(fixture.plugin_source_root,),
            )

            result = list_model_provider_options_from_mounted_runtime(
                home=fixture.app_home,
                plugin_source_roots=(fixture.plugin_source_root.parent,),
                mounted_runtime=mounted,
                provider_id=PROVIDER_ID,
            )

        self.assertEqual(result.state, "unavailable")
        self.assertEqual(result.reason, _UNAVAILABLE_REASON)
        self.assertEqual(result.options, ())
        self.assertEqual(fixture.query_log(), [])
        self.assertEqual(fixture.provider_call_count, 0)

    def test_list_returns_bounded_closed_host_derived_embedding_options(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = _build_fixture(Path(tmpdir))
            before_events = _event_types(fixture.app_home)

            result = list_model_provider_options(
                home=fixture.app_home,
                plugin_source_roots=(fixture.plugin_source_root,),
                provider_id=PROVIDER_ID,
                max_options=7,
            )

            after_events = _event_types(fixture.app_home)
            query_log = fixture.query_log()

        self.assertIs(type(result), ModelProviderOptionsResult)
        self.assertEqual(result.state, "ready")
        self.assertIsNone(result.reason)
        self.assertEqual(result.provider_id, PROVIDER_ID)
        self.assertEqual(result.provider_plugin_id, PROVIDER_PLUGIN_ID)
        self.assertEqual(result.capability_name, MODEL_EMBED_CAPABILITY_NAME)
        self.assertEqual(len(result.options), 1)
        option = result.options[0]
        self.assertIs(type(option), ModelProviderOption)
        self.assertEqual(option.schema_id, "model.provider_options.v1")
        self.assertEqual(option.provider_id, PROVIDER_ID)
        self.assertEqual(option.provider_plugin_id, PROVIDER_PLUGIN_ID)
        self.assertEqual(option.capability_name, MODEL_EMBED_CAPABILITY_NAME)
        self.assertEqual(option.provider_class, "deterministic_test")
        self.assertEqual(option.data_egress_class, "none")
        self.assertEqual(option.connection_type_id, CONNECTION_TYPE_ID)
        self.assertEqual(option.model_id, MODEL_ID)
        self.assertEqual(option.availability, "available")
        self.assertIs(type(option.vector_space), ModelEmbeddingVectorSpace)
        assert option.vector_space is not None
        self.assertEqual(option.vector_space.dimensions, 4)
        self.assertEqual(option.vector_space.payload["provider_id"], PROVIDER_ID)
        self.assertEqual(
            option.vector_space.payload["provider_plugin_id"],
            PROVIDER_PLUGIN_ID,
        )
        self.assertEqual(option.vector_space.payload["model_id"], MODEL_ID)
        self.assertEqual(query_log, [{"requested_model_id": None, "max_options": 7}])
        self.assertEqual(before_events, after_events)
        self.assertEqual(fixture.provider_call_count, 0)

    def test_exact_resolution_passes_one_selector_and_never_substitutes(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = _build_fixture(Path(tmpdir))
            runtime = fixture.load_runtime()

            option = resolve_model_provider_option(
                home=fixture.app_home,
                plugin_source_roots=(fixture.plugin_source_root,),
                runtime_snapshot=runtime,
                provider_id=PROVIDER_ID,
                model_id=MODEL_ID,
            )
            self.assertEqual(option.model_id, MODEL_ID)
            self.assertEqual(
                fixture.query_log(),
                [{"requested_model_id": MODEL_ID, "max_options": 1}],
            )

            fixture.clear_query_log()
            with self.assertRaises(ModelProviderOptionsError) as raised:
                resolve_model_provider_option(
                    home=fixture.app_home,
                    plugin_source_roots=(fixture.plugin_source_root,),
                    runtime_snapshot=runtime,
                    provider_id=PROVIDER_ID,
                    model_id=OTHER_MODEL_ID,
                )
            substitution_query_log = fixture.query_log()
            provider_call_count = fixture.provider_call_count

        self.assertEqual(str(raised.exception), _UNAVAILABLE_REASON)
        self.assertIsNone(raised.exception.__cause__)
        self.assertEqual(
            substitution_query_log,
            [{"requested_model_id": OTHER_MODEL_ID, "max_options": 1}],
        )
        self.assertEqual(provider_call_count, 0)

    def test_exact_inspection_treats_a_substituted_model_as_trusted_rejection(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = _build_fixture(
                Path(tmpdir),
                resolver_body=_resolver_body(
                    return_source=(
                        "return _envelope([_available_option(model_id='fixture-embedding-2')])"
                    )
                ),
            )
            runtime = fixture.load_runtime()

            inspection = inspect_model_provider_option(
                home=fixture.app_home,
                plugin_source_roots=(fixture.plugin_source_root,),
                runtime_snapshot=runtime,
                provider_id=PROVIDER_ID,
                model_id=MODEL_ID,
                capability_name=MODEL_EMBED_CAPABILITY_NAME,
            )

        self.assertEqual(
            inspection.state,
            MODEL_PROVIDER_OPTION_INSPECTION_REJECTED,
        )
        self.assertIsNone(inspection.option)
        self.assertEqual(fixture.provider_call_count, 0)

    def test_list_rejects_invalid_bounds_before_callback(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = _build_fixture(Path(tmpdir))

            for value in (0, -1, 257, True):
                with self.subTest(max_options=value):
                    result = list_model_provider_options(
                        home=fixture.app_home,
                        plugin_source_roots=(fixture.plugin_source_root,),
                        provider_id=PROVIDER_ID,
                        max_options=value,
                    )
                    self.assertEqual(result.state, "unavailable")
                    self.assertEqual(result.reason, _UNAVAILABLE_REASON)
                    self.assertEqual(result.options, ())
            query_log = fixture.query_log()
            provider_call_count = fixture.provider_call_count

        self.assertEqual(query_log, [])
        self.assertEqual(provider_call_count, 0)

    def test_invalid_or_duplicate_plugin_outputs_fail_closed(self) -> None:
        invalid_outputs = {
            "duplicate": ("return _envelope([_available_option(), _available_option()])"),
            "over_bound": (
                "return _envelope([_available_option(), "
                "_available_option(model_id='fixture-embedding-2')])"
            ),
            "unknown_field": (
                "option = _available_option()\n"
                "    option['provider_override'] = 'must-not-escape'\n"
                "    return _envelope([option])"
            ),
            "missing_embedding_target": (
                "return _envelope([{'model_id': MODEL_ID, "
                "'availability': 'available', 'resolved_target': None}])"
            ),
            "bad_availability": (
                "return _envelope([{'model_id': MODEL_ID, 'availability': 'maybe', "
                "'resolved_target': TARGET}])"
            ),
            "malformed_target": (
                "option = _available_option()\n"
                "    option['resolved_target']['dimensions'] = 0\n"
                "    return _envelope([option])"
            ),
            "callable_escape": (
                "option = _available_option()\n"
                "    option['callable'] = lambda: None\n"
                "    return _envelope([option])"
            ),
            "wrong_envelope_provider": (
                "result = _envelope([_available_option()])\n"
                "    result['provider_id'] = 'ai.branespace.foreign'\n"
                "    return result"
            ),
            "callable_availability": (
                "class AvailabilitySpoof:\n"
                "        def __hash__(self):\n"
                "            return hash('available')\n"
                "        def __eq__(self, other):\n"
                "            return other == 'available'\n"
                "        def __call__(self):\n"
                "            return 'must-not-escape'\n"
                "    option = _available_option()\n"
                "    option['availability'] = AvailabilitySpoof()\n"
                "    return _envelope([option])"
            ),
        }
        for name, return_source in invalid_outputs.items():
            with self.subTest(name=name), tempfile.TemporaryDirectory() as tmpdir:
                fixture = _build_fixture(
                    Path(tmpdir),
                    resolver_body=_resolver_body(return_source=return_source),
                )

                result = list_model_provider_options(
                    home=fixture.app_home,
                    plugin_source_roots=(fixture.plugin_source_root,),
                    provider_id=PROVIDER_ID,
                    max_options=1 if name == "over_bound" else 2,
                )

                self.assertEqual(result.state, "unavailable")
                self.assertEqual(result.reason, _UNAVAILABLE_REASON)
                self.assertEqual(result.options, ())
                self.assertNotIn("must-not-escape", repr(result))
                self.assertEqual(fixture.provider_call_count, 0)

    def test_invalid_provider_selector_never_escapes_its_bound_into_the_result(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = _build_fixture(Path(tmpdir))
            for provider_id in ("x" * 1_000_000, "invalid\ud800selector"):
                with self.subTest(provider_id_length=len(provider_id)):
                    result = list_model_provider_options(
                        home=fixture.app_home,
                        plugin_source_roots=(fixture.plugin_source_root,),
                        provider_id=provider_id,
                    )
                    self.assertEqual(result.state, "unavailable")
                    self.assertEqual(result.requested_provider_id, "unavailable")
                    self.assertEqual(result.options, ())

    def test_inference_option_forbids_embedding_target(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = _build_fixture(
                Path(tmpdir),
                capability_name=MODEL_INFER_CAPABILITY_NAME,
                resolver_body=_resolver_body(
                    return_source="return _envelope([_available_option()])",
                ),
            )

            result = list_model_provider_options(
                home=fixture.app_home,
                plugin_source_roots=(fixture.plugin_source_root,),
                provider_id=PROVIDER_ID,
            )
            provider_call_count = fixture.provider_call_count

        self.assertEqual(result.capability_name, MODEL_INFER_CAPABILITY_NAME)
        self.assertEqual(result.state, "unavailable")
        self.assertEqual(result.reason, _UNAVAILABLE_REASON)
        self.assertEqual(result.options, ())
        self.assertEqual(provider_call_count, 0)

    def test_only_available_inference_models_report_a_boolean_image_input_hint(self) -> None:
        for capability, availability, evidence, expected_state in (
            (MODEL_INFER_CAPABILITY_NAME, "available", True, "ready"),
            (MODEL_INFER_CAPABILITY_NAME, "available", False, "ready"),
            (MODEL_INFER_CAPABILITY_NAME, "available", "true", "unavailable"),
            (MODEL_INFER_CAPABILITY_NAME, "unavailable", True, "unavailable"),
            (MODEL_EMBED_CAPABILITY_NAME, "available", True, "unavailable"),
        ):
            with (
                self.subTest(capability=capability, availability=availability, evidence=evidence),
                tempfile.TemporaryDirectory() as tmpdir,
            ):
                target = "TARGET" if capability == MODEL_EMBED_CAPABILITY_NAME else "None"
                inference = capability == MODEL_INFER_CAPABILITY_NAME
                result_source = (
                    "return _envelope([{'model_id': MODEL_ID, "
                    f"'availability': {availability!r}, 'supports_image_input': {evidence!r}, "
                    f"'resolved_target': {target}}}])"
                )
                fixture = _build_fixture(
                    Path(tmpdir),
                    capability_name=capability,
                    resolver_body=_resolver_body(
                        pre_return_source=f"assert query.include_input_support is {inference}",
                        return_source=result_source,
                    ),
                )
                result = list_model_provider_options(
                    home=fixture.app_home,
                    plugin_source_roots=(fixture.plugin_source_root,),
                    provider_id=PROVIDER_ID,
                )
                self.assertEqual(result.state, expected_state)
                self.assertEqual(fixture.provider_call_count, 0)
                if expected_state == "ready":
                    (option,) = result.options
                    self.assertIs(option.supports_image_input, evidence)
                    self.assertNotIn("supports_image_input", option.binding_observation())
                    prior = replace(option, supports_image_input=None)
                    self.assertEqual(option.binding_observation(), prior.binding_observation())

    def test_inference_and_unavailable_embedding_options_have_no_vector_space(self) -> None:
        inference_source = (
            "return _envelope([{'model_id': MODEL_ID, 'availability': 'available', "
            "'resolved_target': None}])"
        )
        with tempfile.TemporaryDirectory() as inference_tmpdir:
            inference = _build_fixture(
                Path(inference_tmpdir),
                capability_name=MODEL_INFER_CAPABILITY_NAME,
                resolver_body=_resolver_body(return_source=inference_source),
            )
            inference_result = list_model_provider_options(
                home=inference.app_home,
                plugin_source_roots=(inference.plugin_source_root,),
                provider_id=PROVIDER_ID,
            )

        self.assertEqual(inference_result.state, "ready")
        self.assertEqual(len(inference_result.options), 1)
        self.assertEqual(inference_result.options[0].availability, "available")
        self.assertIsNone(inference_result.options[0].vector_space)
        self.assertIsNone(inference_result.options[0].supports_image_input)

        unavailable_source = (
            "return _envelope([{'model_id': MODEL_ID, 'availability': 'unavailable', "
            "'resolved_target': None}])"
        )
        with tempfile.TemporaryDirectory() as unavailable_tmpdir:
            unavailable = _build_fixture(
                Path(unavailable_tmpdir),
                resolver_body=_resolver_body(return_source=unavailable_source),
            )
            unavailable_result = list_model_provider_options(
                home=unavailable.app_home,
                plugin_source_roots=(unavailable.plugin_source_root,),
                provider_id=PROVIDER_ID,
            )
            runtime = unavailable.load_runtime()
            with self.assertRaises(ModelProviderOptionsError) as raised:
                resolve_model_provider_option(
                    home=unavailable.app_home,
                    plugin_source_roots=(unavailable.plugin_source_root,),
                    runtime_snapshot=runtime,
                    provider_id=PROVIDER_ID,
                    model_id=MODEL_ID,
                )

        self.assertEqual(unavailable_result.state, "ready")
        self.assertEqual(len(unavailable_result.options), 1)
        self.assertEqual(unavailable_result.options[0].availability, "unavailable")
        self.assertIsNone(unavailable_result.options[0].vector_space)
        self.assertEqual(str(raised.exception), _UNAVAILABLE_REASON)

    def test_callback_exception_is_sanitized_for_list_and_exact_resolution(self) -> None:
        leaky_body = "raise RuntimeError('OPENAI_API_KEY raw-secret /tmp/private/provider.json')"
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = _build_fixture(Path(tmpdir), resolver_body=leaky_body)

            result = list_model_provider_options(
                home=fixture.app_home,
                plugin_source_roots=(fixture.plugin_source_root,),
                provider_id=PROVIDER_ID,
            )
            runtime = fixture.load_runtime()
            with self.assertRaises(ModelProviderOptionsError) as raised:
                resolve_model_provider_option(
                    home=fixture.app_home,
                    plugin_source_roots=(fixture.plugin_source_root,),
                    runtime_snapshot=runtime,
                    provider_id=PROVIDER_ID,
                    model_id=MODEL_ID,
                )

        self.assertEqual(result.state, "unavailable")
        self.assertEqual(result.reason, _UNAVAILABLE_REASON)
        self.assertNotIn("OPENAI_API_KEY", repr(result))
        self.assertNotIn("/tmp/private", repr(result))
        self.assertEqual(str(raised.exception), _UNAVAILABLE_REASON)
        self.assertIsNone(raised.exception.__cause__)

    def test_runtime_admission_health_failures_deny_list_and_exact_resolution(self) -> None:
        health_cases = (
            ("source_error", {"source_error_count": 1}),
            ("source_conflict", {"source_conflict_count": 1}),
            ("lifecycle_error", {"lifecycle_error": "PRIVATE lifecycle detail"}),
            ("activation_error", {"activation_error": "PRIVATE activation detail"}),
            ("selected_provider_contribution", None),
        )
        for name, overrides in health_cases:
            with self.subTest(name=name), tempfile.TemporaryDirectory() as tmpdir:
                fixture = _build_fixture(Path(tmpdir))
                healthy_runtime = fixture.load_runtime()
                if overrides is None:
                    unhealthy_runtime = replace(
                        healthy_runtime,
                        plugin_results=tuple(
                            replace(
                                result,
                                state=PluginRuntimeLoadState.FAILED_PROVIDER_VALIDATION,
                                detail="PRIVATE selected provider contribution detail",
                            )
                            if result.plugin_id == PROVIDER_PLUGIN_ID
                            else result
                            for result in healthy_runtime.plugin_results
                        ),
                    )
                else:
                    unhealthy_runtime = replace(healthy_runtime, **overrides)

                self.assertIsNotNone(
                    runtime_admission_unavailable_reason(
                        unhealthy_runtime,
                        caller_plugin_id=PROVIDER_PLUGIN_ID,
                    )
                )
                with patch(
                    "branespace.app.services.models.provider_options.queries."
                    "load_plugin_runtime_providers",
                    return_value=unhealthy_runtime,
                ):
                    listed = list_model_provider_options(
                        home=fixture.app_home,
                        plugin_source_roots=(fixture.plugin_source_root,),
                        provider_id=PROVIDER_ID,
                    )
                    with self.assertRaises(ModelProviderOptionsError) as raised:
                        resolve_model_provider_option(
                            home=fixture.app_home,
                            plugin_source_roots=(fixture.plugin_source_root,),
                            runtime_snapshot=unhealthy_runtime,
                            provider_id=PROVIDER_ID,
                            model_id=MODEL_ID,
                        )

                self.assertEqual(listed.state, "unavailable")
                self.assertEqual(listed.reason, _UNAVAILABLE_REASON)
                self.assertEqual(listed.options, ())
                self.assertEqual(str(raised.exception), _UNAVAILABLE_REASON)
                self.assertIsNone(raised.exception.__cause__)
                self.assertNotIn("PRIVATE", repr(listed))
                self.assertEqual(fixture.query_log(), [])
                self.assertEqual(fixture.provider_call_count, 0)

    def test_provider_with_an_additional_valid_contract_sidecar_remains_queryable(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = _build_fixture(Path(tmpdir))
            runtime = fixture.load_runtime()
            canonical_sidecar = next(
                sidecar
                for sidecar in runtime.provider_contract_sidecars
                if sidecar.provider_id == PROVIDER_ID
            )
            additional_sidecar = replace(
                canonical_sidecar,
                contract_id=ADDITIONAL_MODEL_EMBED_CONTRACT_ID,
                contract_digest="sha256:" + "a" * 64,
            )
            runtime_with_additional_sidecar = replace(
                runtime,
                provider_contract_sidecars=(
                    *runtime.provider_contract_sidecars,
                    additional_sidecar,
                ),
            )
            with patch(
                "branespace.app.services.models.provider_options.queries."
                "load_plugin_runtime_providers",
                return_value=runtime_with_additional_sidecar,
            ):
                listed = list_model_provider_options(
                    home=fixture.app_home,
                    plugin_source_roots=(fixture.plugin_source_root,),
                    provider_id=PROVIDER_ID,
                )
                exact = resolve_model_provider_option(
                    home=fixture.app_home,
                    plugin_source_roots=(fixture.plugin_source_root,),
                    runtime_snapshot=runtime_with_additional_sidecar,
                    provider_id=PROVIDER_ID,
                    model_id=MODEL_ID,
                )

            self.assertEqual(listed.state, "ready")
            self.assertEqual([option.model_id for option in listed.options], [MODEL_ID])
            self.assertEqual(exact.model_id, MODEL_ID)
            self.assertEqual(fixture.provider_call_count, 0)

    def test_artifact_owned_bound_method_resolver_remains_queryable(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            query_log_path = root / "options-queries.log"
            resolver_source = f"""
class ArtifactOwnedOptionsResolver:
    def resolve(self, query, context):
        context.require_bound_connection_settings()
        with open({str(query_log_path)!r}, "a", encoding="utf-8") as log:
            log.write(json.dumps({{
                "requested_model_id": query.requested_model_id,
                "max_options": query.max_options,
            }}, sort_keys=True) + "\\n")
        return _envelope([_available_option()])


resolve_options = ArtifactOwnedOptionsResolver().resolve
"""
            fixture = _build_fixture(
                root,
                resolver_source=resolver_source,
                resolver_is_complete_source=True,
            )
            runtime = fixture.load_runtime()

            listed = list_model_provider_options(
                home=fixture.app_home,
                plugin_source_roots=(fixture.plugin_source_root,),
                provider_id=PROVIDER_ID,
            )
            exact = resolve_model_provider_option(
                home=fixture.app_home,
                plugin_source_roots=(fixture.plugin_source_root,),
                runtime_snapshot=runtime,
                provider_id=PROVIDER_ID,
                model_id=MODEL_ID,
            )
            query_log = fixture.query_log()
            provider_call_count = fixture.provider_call_count

        self.assertEqual(listed.state, "ready")
        self.assertEqual([option.model_id for option in listed.options], [MODEL_ID])
        self.assertEqual(exact.model_id, MODEL_ID)
        self.assertEqual(
            query_log,
            [
                {"requested_model_id": None, "max_options": 256},
                {"requested_model_id": MODEL_ID, "max_options": 1},
            ],
        )
        self.assertEqual(provider_call_count, 0)


if __name__ == "__main__":
    unittest.main()
