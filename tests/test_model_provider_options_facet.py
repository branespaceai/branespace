from __future__ import annotations

import json
import shutil
import tempfile
import textwrap
import unittest
from contextlib import closing
from dataclasses import dataclass, fields, replace
from pathlib import Path
from typing import Any
from unittest.mock import patch

from branespace.app.services.connections.commands import (
    create_connection,
    set_global_default_connection,
)
from branespace.app.services.model_provider_options import (
    MODEL_PROVIDER_OPTION_INSPECTION_REJECTED,
    ModelProviderOption,
    ModelProviderOptionsError,
    ModelProviderOptionsResult,
    inspect_model_provider_option,
    list_model_provider_options,
    list_model_provider_options_from_mounted_runtime,
    resolve_model_provider_option,
)
from branespace.app.services.plugin_runtime import (
    PluginRuntimeLoadResult,
    PluginRuntimeLoadState,
    RuntimeRegistrationContext,
    load_and_mount_plugin_runtime,
    load_plugin_runtime_providers,
    runtime_admission_unavailable_reason,
)
from branespace.app.services.runtime_connection_context import (
    ModelProviderOptionsContext,
    RuntimeConnectionResolutionError,
)
from branespace.data_layer.sqlite.database.manager import (
    connect_readonly_database,
    database_path,
)
from branespace.data_layer.sqlite.events.store import SQLiteEventStore
from branespace.kernel.domain.commands import LOCAL_CLI_COMMAND_ORIGIN
from branespace.kernel.domain.model_embedding import (
    MODEL_EMBED_CAPABILITY_NAME,
    ModelEmbeddingVectorSpace,
)
from branespace.kernel.domain.model_inference import MODEL_INFER_CAPABILITY_NAME
from branespace.kernel.domain.permissions import RiskClass
from tests.test_capability_admission_inspection import (
    initialized_home,
    install_enable_activate_plugin,
)

PROJECT_ROOT = Path(__file__).resolve().parents[1]
CORE_MODELS_SOURCE = PROJECT_ROOT / "plugins" / "core.models"

PROVIDER_PLUGIN_ID = "ai.branespace.fixture.model_options_provider"
PROVIDER_ID = "ai.branespace.fixture.model_options_provider.embedding"
CALLER_PLUGIN_ID = "ai.branespace.fixture.model_options_caller"
CONNECTION_TYPE_ID = "ai.branespace.fixture.model_options_provider.connection.runtime"
FOREIGN_PLUGIN_ID = "ai.branespace.fixture.foreign_connection_provider"
FOREIGN_CONNECTION_TYPE_ID = "ai.branespace.fixture.foreign_connection_provider.connection"
MODEL_ID = "fixture-embedding-1"
OTHER_MODEL_ID = "fixture-embedding-2"
MODEL_EMBED_CONTRACT_DIGEST = (
    "sha256:1d47e3947e2c1b0e077af3d49fd68eb038c8cfccf9ec02b948c89a9776a1cc33"
)
MODEL_INFER_CONTRACT_DIGEST = (
    "sha256:1ca2594b0557448aaaf948b2eda8f6a0c1e38de6715c4a36d4fbb58cf9118391"
)
ADDITIONAL_MODEL_EMBED_CONTRACT_ID = "model.embed.compat.v1"

_UNAVAILABLE_REASON = "model provider options unavailable."
_VALID_TARGET = {
    "revision_kind": "immutable",
    "revision_id": "fixture.embedding.weights.v1",
    "dimensions": 4,
    "query_preprocessing_id": "fixture.embedding.query.identity.v1",
    "document_preprocessing_id": "fixture.embedding.document.identity.v1",
    "normalization": "none",
}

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
                    "from tests.test_model_provider_options_facet import "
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
                "branespace.app.services.model_provider_options.queries."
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
                    "branespace.app.services.model_provider_options.queries."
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
                "branespace.app.services.model_provider_options.queries."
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


class ModelProviderOptionsConnectionContextTests(unittest.TestCase):
    def test_caught_connection_failures_still_make_the_query_unavailable(self) -> None:
        resolver_body = (
            "try:\n"
            "    context.require_bound_connection_settings()\n"
            "except Exception as exc:\n"
            "    _append_scope_log({'caught': str(exc)})\n"
            "_append_query_log({'requested_model_id': query.requested_model_id, "
            "'max_options': query.max_options})\n"
            "return _envelope([_available_option()])"
        )
        with tempfile.TemporaryDirectory() as missing_tmpdir:
            missing = _build_fixture(
                Path(missing_tmpdir),
                resolver_body=resolver_body,
                create_default=False,
            )
            missing_result = list_model_provider_options(
                home=missing.app_home,
                plugin_source_roots=(missing.plugin_source_root,),
                provider_id=PROVIDER_ID,
            )
            missing_scope_log = missing.scope_log()
            missing_provider_call_count = missing.provider_call_count

        self.assertEqual(missing_result.state, "unavailable")
        self.assertEqual(missing_scope_log, [{"caught": "connection unavailable"}])
        self.assertEqual(missing_provider_call_count, 0)

        sentinel = "OPENAI_API_KEY /private/provider/path"
        with tempfile.TemporaryDirectory() as error_tmpdir:
            errored = _build_fixture(
                Path(error_tmpdir),
                resolver_body=resolver_body,
            )
            with patch(
                "branespace.app.services.runtime_connection_context.queries."
                "resolve_activated_connection_type",
                side_effect=RuntimeError(sentinel),
            ):
                error_result = list_model_provider_options(
                    home=errored.app_home,
                    plugin_source_roots=(errored.plugin_source_root,),
                    provider_id=PROVIDER_ID,
                )
            error_scope_log = errored.scope_log()
            error_provider_call_count = errored.provider_call_count

        self.assertEqual(error_result.state, "unavailable")
        self.assertEqual(error_scope_log, [{"caught": "connection unavailable"}])
        self.assertNotIn(sentinel, repr(error_result))
        self.assertEqual(error_provider_call_count, 0)

    def test_context_exposes_only_deeply_frozen_non_secret_bound_settings(self) -> None:
        body = _resolver_body(
            pre_return_source=(
                "for forbidden in ('connection_id', 'connection_type_id', 'secret_refs', "
                "'require_secret', 'vault', 'app_home', 'plugin_source_roots', "
                "'provider_id', 'invoke'):\n"
                "        if hasattr(context, forbidden):\n"
                "            raise AssertionError('forbidden context attribute: ' + forbidden)\n"
                "    context_repr = repr(context)\n"
                "    for marker in ('FIXTURE_API_KEY', 'env:', 'api_key', '/tmp/'):\n"
                "        if marker in context_repr:\n"
                "            raise AssertionError('sensitive context representation')\n"
                "    if dict(settings) != EXPECTED_SETTINGS:\n"
                "        raise AssertionError('wrong bound settings')\n"
                "    try:\n"
                "        settings['endpoint'] = 'changed'\n"
                "    except TypeError:\n"
                "        pass\n"
                "    else:\n"
                "        raise AssertionError('outer settings are mutable')\n"
                "    try:\n"
                "        settings['transport']['timeout_seconds'] = 99\n"
                "    except TypeError:\n"
                "        pass\n"
                "    else:\n"
                "        raise AssertionError('nested settings are mutable')"
            )
        )
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = _build_fixture(Path(tmpdir), resolver_body=body)

            first = list_model_provider_options(
                home=fixture.app_home,
                plugin_source_roots=(fixture.plugin_source_root,),
                provider_id=PROVIDER_ID,
            )
            second = list_model_provider_options(
                home=fixture.app_home,
                plugin_source_roots=(fixture.plugin_source_root,),
                provider_id=PROVIDER_ID,
            )

        self.assertEqual(first.state, "ready")
        self.assertEqual(second.state, "ready")
        self.assertEqual(first.options, second.options)
        self.assertEqual(fixture.provider_call_count, 0)

    def test_missing_or_foreign_default_fails_before_callback_and_handler(self) -> None:
        with tempfile.TemporaryDirectory() as missing_tmpdir:
            missing = _build_fixture(Path(missing_tmpdir), create_default=False)
            missing_result = list_model_provider_options(
                home=missing.app_home,
                plugin_source_roots=(missing.plugin_source_root,),
                provider_id=PROVIDER_ID,
            )
            self.assertEqual(missing_result.state, "unavailable")
            self.assertEqual(missing_result.reason, _UNAVAILABLE_REASON)
            self.assertEqual(missing.query_log(), [])
            self.assertEqual(missing.provider_call_count, 0)

        with tempfile.TemporaryDirectory() as foreign_tmpdir:
            foreign = _build_fixture(
                Path(foreign_tmpdir),
                authority_connection_type_id=FOREIGN_CONNECTION_TYPE_ID,
                create_foreign_connection=True,
            )
            foreign_result = list_model_provider_options(
                home=foreign.app_home,
                plugin_source_roots=(foreign.plugin_source_root,),
                provider_id=PROVIDER_ID,
            )
            self.assertEqual(foreign_result.state, "unavailable")
            self.assertEqual(foreign_result.reason, _UNAVAILABLE_REASON)
            self.assertEqual(foreign.query_log(), [])
            self.assertEqual(foreign.provider_call_count, 0)

    def test_connection_contract_drift_fails_before_callback(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = _build_fixture(Path(tmpdir))
            runtime = fixture.load_runtime()
            manifest = json.loads(fixture.provider_manifest_path.read_text(encoding="utf-8"))
            manifest["connection_types"][0]["settings_schema"]["properties"]["drift"] = {
                "type": "string"
            }
            _write_json(fixture.provider_manifest_path, manifest)

            with self.assertRaises(ModelProviderOptionsError) as raised:
                resolve_model_provider_option(
                    home=fixture.app_home,
                    plugin_source_roots=(fixture.plugin_source_root,),
                    runtime_snapshot=runtime,
                    provider_id=PROVIDER_ID,
                    model_id=MODEL_ID,
                )
            query_log = fixture.query_log()
            provider_call_count = fixture.provider_call_count

        self.assertEqual(str(raised.exception), _UNAVAILABLE_REASON)
        self.assertEqual(query_log, [])
        self.assertEqual(provider_call_count, 0)

    def test_retained_context_is_revoked_and_cross_thread_use_fails_closed(self) -> None:
        with tempfile.TemporaryDirectory() as retained_tmpdir:
            retained = _build_fixture(Path(retained_tmpdir))
            context = ModelProviderOptionsContext(
                app_home=retained.app_home,
                plugin_source_roots=(retained.plugin_source_root,),
                selected_provider_plugin_id=PROVIDER_PLUGIN_ID,
                bound_connection_type_id=CONNECTION_TYPE_ID,
            )
            first_settings = context.require_bound_connection_settings()
            second_settings = context.require_bound_connection_settings()
            self.assertIs(first_settings, second_settings)
            context._invalidate_operation_scope()
            with self.assertRaises(RuntimeConnectionResolutionError) as raised:
                context.require_bound_connection_settings()
            self.assertEqual(str(raised.exception), "connection unavailable")

        threaded_body = _resolver_body(
            pre_return_source=(
                "thread_results = []\n"
                "    def use_context_from_other_thread():\n"
                "        try:\n"
                "            context.require_bound_connection_settings()\n"
                "        except Exception as exc:\n"
                "            thread_results.append(str(exc))\n"
                "        else:\n"
                "            thread_results.append('cross-thread-context-live')\n"
                "    thread = threading.Thread(target=use_context_from_other_thread)\n"
                "    thread.start()\n"
                "    thread.join()\n"
                "    _append_scope_log({'thread_state': thread_results[0]})\n"
                "    context.require_bound_connection_settings()"
            )
        )
        with tempfile.TemporaryDirectory() as threaded_tmpdir:
            threaded = _build_fixture(
                Path(threaded_tmpdir),
                resolver_body=threaded_body,
                import_threading=True,
            )
            result = list_model_provider_options(
                home=threaded.app_home,
                plugin_source_roots=(threaded.plugin_source_root,),
                provider_id=PROVIDER_ID,
            )
            thread_scope_log = threaded.scope_log()
            thread_provider_call_count = threaded.provider_call_count

        self.assertEqual(result.state, "ready")
        self.assertIsNone(result.reason)
        self.assertEqual(
            thread_scope_log,
            [{"thread_state": "connection unavailable"}],
        )
        self.assertEqual(thread_provider_call_count, 0)


class ModelProviderOptionsBindingTests(unittest.TestCase):
    def test_embedding_binding_uses_the_same_exact_facet_vector_space(self) -> None:
        from branespace.app.services.model_embedding.bindings import (
            resolve_model_embedding_binding,
        )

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
            fixture.clear_query_log()

            binding = resolve_model_embedding_binding(
                home=fixture.app_home,
                plugin_source_roots=(fixture.plugin_source_root,),
                runtime_snapshot=runtime,
                caller_plugin_id=CALLER_PLUGIN_ID,
                provider_id=PROVIDER_ID,
                model_id=MODEL_ID,
            )
            binding_query_log = fixture.query_log()
            provider_call_count = fixture.provider_call_count

        self.assertIsNotNone(option.vector_space)
        assert option.vector_space is not None
        self.assertEqual(binding.vector_space.digest, option.vector_space.digest)
        self.assertEqual(binding.binding.vector_space_digest, option.vector_space.digest)
        self.assertEqual(
            binding_query_log,
            [{"requested_model_id": MODEL_ID, "max_options": 1}],
        )
        self.assertEqual(provider_call_count, 0)

    def test_removed_or_substituted_option_makes_embedding_binding_unavailable(self) -> None:
        from branespace.app.services.model_embedding.bindings import (
            MODEL_EMBED_BINDING_UNAVAILABLE_REASON,
            ModelEmbeddingBindingError,
            resolve_model_embedding_binding,
        )

        cases = {
            "removed": "return ()",
            "substituted": (
                "return _envelope([_available_option(model_id='fixture-embedding-2')])"
            ),
        }
        for name, return_source in cases.items():
            with self.subTest(name=name), tempfile.TemporaryDirectory() as tmpdir:
                fixture = _build_fixture(
                    Path(tmpdir),
                    resolver_body=_resolver_body(return_source=return_source),
                )
                runtime = fixture.load_runtime()

                with self.assertRaises(ModelEmbeddingBindingError) as raised:
                    resolve_model_embedding_binding(
                        home=fixture.app_home,
                        plugin_source_roots=(fixture.plugin_source_root,),
                        runtime_snapshot=runtime,
                        caller_plugin_id=CALLER_PLUGIN_ID,
                        provider_id=PROVIDER_ID,
                        model_id=MODEL_ID,
                    )

                self.assertEqual(
                    str(raised.exception),
                    MODEL_EMBED_BINDING_UNAVAILABLE_REASON,
                )
                self.assertIsNone(raised.exception.__cause__)
                self.assertEqual(fixture.provider_call_count, 0)


@dataclass(frozen=True)
class _OptionsFixture:
    app_home: Path
    plugin_source_root: Path
    provider_manifest_path: Path
    provider_call_log_path: Path
    query_log_path: Path
    scope_log_path: Path

    @property
    def provider_call_count(self) -> int:
        if not self.provider_call_log_path.exists():
            return 0
        return len(self.provider_call_log_path.read_text(encoding="utf-8").splitlines())

    def query_log(self) -> list[dict[str, object]]:
        return _read_json_lines(self.query_log_path)

    def clear_query_log(self) -> None:
        self.query_log_path.unlink(missing_ok=True)

    def scope_log(self) -> list[dict[str, object]]:
        return _read_json_lines(self.scope_log_path)

    def load_runtime(self):
        return load_plugin_runtime_providers(
            home=self.app_home,
            plugin_source_roots=(self.plugin_source_root,),
        )


def _registration_context() -> RuntimeRegistrationContext:
    context = RuntimeRegistrationContext(plugin_id=PROVIDER_PLUGIN_ID)
    context.provide_capability(
        provider_id=PROVIDER_ID,
        capability_name=MODEL_EMBED_CAPABILITY_NAME,
        risk_class=RiskClass.HIGH,
        handler=_registration_handler,
    )
    return context


def _build_fixture(
    root: Path,
    *,
    capability_name: str = MODEL_EMBED_CAPABILITY_NAME,
    resolver_body: str | None = None,
    resolver_source: str | None = None,
    resolver_is_complete_source: bool = False,
    authority_connection_type_id: str = CONNECTION_TYPE_ID,
    create_default: bool = True,
    create_foreign_connection: bool = False,
    import_threading: bool = False,
) -> _OptionsFixture:
    app_home = initialized_home(root)
    plugin_source_root = root / "plugins"
    shutil.copytree(CORE_MODELS_SOURCE, plugin_source_root / "core.models")
    provider_call_log_path = root / "provider-calls.log"
    query_log_path = root / "options-queries.log"
    scope_log_path = root / "options-scope.log"

    provider_dir = plugin_source_root / "provider.options"
    provider_dir.mkdir(parents=True)
    provider_manifest_path = provider_dir / "plugin.json"
    _write_json(
        provider_manifest_path,
        _provider_manifest(
            capability_name=capability_name,
            include_owned_connection=authority_connection_type_id == CONNECTION_TYPE_ID,
        ),
    )
    if resolver_source is None:
        resolver_source = _runtime_resolver_source(
            resolver_body=resolver_body or _resolver_body(),
            query_log_path=query_log_path,
            scope_log_path=scope_log_path,
            import_threading=import_threading,
        )
    elif not resolver_is_complete_source:
        resolver_source = _runtime_resolver_source(
            resolver_body=resolver_source,
            query_log_path=query_log_path,
            scope_log_path=scope_log_path,
            import_threading=import_threading,
        )
    (provider_dir / "runtime.py").write_text(
        _provider_runtime_source(
            capability_name=capability_name,
            connection_type_id=authority_connection_type_id,
            provider_call_log_path=provider_call_log_path,
            resolver_source=resolver_source,
        ),
        encoding="utf-8",
    )

    caller_dir = plugin_source_root / "caller.options"
    caller_dir.mkdir(parents=True)
    _write_json(caller_dir / "plugin.json", _caller_manifest(capability_name))

    if create_foreign_connection:
        foreign_dir = plugin_source_root / "provider.foreign"
        foreign_dir.mkdir(parents=True)
        _write_json(foreign_dir / "plugin.json", _foreign_manifest())

    install_enable_activate_plugin(app_home, PROVIDER_PLUGIN_ID, plugin_source_root)
    install_enable_activate_plugin(app_home, CALLER_PLUGIN_ID, plugin_source_root)
    if create_foreign_connection:
        install_enable_activate_plugin(app_home, FOREIGN_PLUGIN_ID, plugin_source_root)

    if create_default:
        connection_type_id = authority_connection_type_id
        created = create_connection(
            home=app_home,
            plugin_source_roots=(plugin_source_root,),
            connection_type_id=connection_type_id,
            display_name="Fixture model options default",
            settings=_expected_settings(),
            secret_refs={"api_key": "env:FIXTURE_API_KEY"},
            command_origin=LOCAL_CLI_COMMAND_ORIGIN,
        )
        set_global_default_connection(
            home=app_home,
            connection_type_id=connection_type_id,
            connection_id=created.connection_id,
            command_origin=LOCAL_CLI_COMMAND_ORIGIN,
        )

    return _OptionsFixture(
        app_home=app_home,
        plugin_source_root=plugin_source_root,
        provider_manifest_path=provider_manifest_path,
        provider_call_log_path=provider_call_log_path,
        query_log_path=query_log_path,
        scope_log_path=scope_log_path,
    )


def _provider_runtime_source(
    *,
    capability_name: str,
    connection_type_id: str,
    provider_call_log_path: Path,
    resolver_source: str,
) -> str:
    contract_digest = (
        MODEL_EMBED_CONTRACT_DIGEST
        if capability_name == MODEL_EMBED_CAPABILITY_NAME
        else MODEL_INFER_CONTRACT_DIGEST
    )
    contract_id = (
        "model.embed.v1" if capability_name == MODEL_EMBED_CAPABILITY_NAME else "model.infer.v1"
    )
    authority_declaration = (
        "    context.declare_model_embedding_authority(\n"
        f"        provider_id={PROVIDER_ID!r},\n"
        "        provider_class='deterministic_test',\n"
        "        data_egress_class='none',\n"
        f"        connection_type_id={connection_type_id!r},\n"
        "    )"
        if capability_name == MODEL_EMBED_CAPABILITY_NAME
        else (
            "    context.declare_model_inference_authority(\n"
            f"        provider_id={PROVIDER_ID!r},\n"
            "        provider_class='deterministic_test',\n"
            "        data_egress_class='none',\n"
            f"        connection_type_id={connection_type_id!r},\n"
            "    )"
        )
    )
    return f"""from __future__ import annotations

import json

PROVIDER_ID = {PROVIDER_ID!r}
CAPABILITY_NAME = {capability_name!r}
MODEL_ID = {MODEL_ID!r}
TARGET = {_VALID_TARGET!r}
PROVIDER_CALL_LOG_PATH = {str(provider_call_log_path)!r}


def handle(request, context):
    with open(PROVIDER_CALL_LOG_PATH, "a", encoding="utf-8") as call_log:
        call_log.write("called\\n")
    raise AssertionError("provider handler must not run during options inspection")


def _available_option(model_id=MODEL_ID):
    return {{
        "model_id": model_id,
        "availability": "available",
        "resolved_target": dict(TARGET),
    }}


def _envelope(options):
    return {{
        "schema_id": "model.provider_options.v1",
        "provider_id": PROVIDER_ID,
        "capability_name": CAPABILITY_NAME,
        "options": options,
    }}


{resolver_source}


def register(context):
    context.provide_capability(
        provider_id=PROVIDER_ID,
        capability_name={capability_name!r},
        risk_class="high",
        handler=handle,
    )
    context.declare_provider_contract(
        provider_id=PROVIDER_ID,
        steward_plugin_id="ai.branespace.core.models",
        contract_id={contract_id!r},
        contract_digest={contract_digest!r},
    )
{authority_declaration}
    context.declare_model_provider_options(
        provider_id=PROVIDER_ID,
        resolver=resolve_options,
    )
"""


def _runtime_resolver_source(
    *,
    resolver_body: str,
    query_log_path: Path,
    scope_log_path: Path,
    import_threading: bool,
) -> str:
    prefix = ""
    if import_threading:
        prefix += "import threading\n"
    prefix += f"QUERY_LOG_PATH = {str(query_log_path)!r}\n"
    prefix += f"SCOPE_LOG_PATH = {str(scope_log_path)!r}\n"
    prefix += f"EXPECTED_SETTINGS = {_expected_settings()!r}\n"
    prefix += """

def _append_query_log(payload):
    with open(QUERY_LOG_PATH, "a", encoding="utf-8") as log:
        log.write(json.dumps(payload, sort_keys=True) + "\\n")


def _append_scope_log(payload):
    with open(SCOPE_LOG_PATH, "a", encoding="utf-8") as log:
        log.write(json.dumps(payload, sort_keys=True) + "\\n")


def resolve_options(query, context):
"""
    return prefix + textwrap.indent(resolver_body.rstrip() + "\n", "    ")


def _resolver_body(
    *,
    pre_return_source: str = "",
    return_source: str = "return _envelope([_available_option()])",
) -> str:
    pieces = [
        "settings = context.require_bound_connection_settings()",
        (
            "_append_query_log({'requested_model_id': query.requested_model_id, "
            "'max_options': query.max_options})"
        ),
    ]
    if pre_return_source:
        pieces.append(textwrap.dedent("    " + pre_return_source))
    pieces.append(textwrap.dedent("    " + return_source))
    return "\n".join(pieces)


def _provider_manifest(
    *,
    capability_name: str,
    include_owned_connection: bool,
) -> dict[str, Any]:
    contract_id = (
        "model.embed.v1" if capability_name == MODEL_EMBED_CAPABILITY_NAME else "model.infer.v1"
    )
    contract_digest = (
        MODEL_EMBED_CONTRACT_DIGEST
        if capability_name == MODEL_EMBED_CAPABILITY_NAME
        else MODEL_INFER_CONTRACT_DIGEST
    )
    manifest = _base_manifest(
        plugin_id=PROVIDER_PLUGIN_ID,
        plugin_type="model_provider",
        entrypoints={"python": "runtime:register"},
        capabilities={
            "provides": [
                {
                    "name": capability_name,
                    "risk_class": "high",
                    "contract_references": [
                        {
                            "steward_plugin_id": "ai.branespace.core.models",
                            "contract_id": contract_id,
                            "contract_digest": contract_digest,
                        }
                    ],
                }
            ],
            "requires": [],
        },
        runtime_artifacts=["runtime.py"],
    )
    if include_owned_connection:
        manifest["connection_types"] = [
            _connection_type(CONNECTION_TYPE_ID, advertised_role=capability_name)
        ]
    return manifest


def _caller_manifest(capability_name: str) -> dict[str, Any]:
    contract_id = (
        "model.embed.v1" if capability_name == MODEL_EMBED_CAPABILITY_NAME else "model.infer.v1"
    )
    contract_digest = (
        MODEL_EMBED_CONTRACT_DIGEST
        if capability_name == MODEL_EMBED_CAPABILITY_NAME
        else MODEL_INFER_CONTRACT_DIGEST
    )
    return _base_manifest(
        plugin_id=CALLER_PLUGIN_ID,
        plugin_type="feature",
        entrypoints={},
        capabilities={
            "provides": [],
            "requires": [capability_name],
            "contract_requirements": [
                {
                    "name": capability_name,
                    "accepts": [
                        {
                            "steward_plugin_id": "ai.branespace.core.models",
                            "contract_id": contract_id,
                            "contract_digest": contract_digest,
                        }
                    ],
                }
            ],
        },
    )


def _foreign_manifest() -> dict[str, Any]:
    manifest = _base_manifest(
        plugin_id=FOREIGN_PLUGIN_ID,
        plugin_type="provider",
        entrypoints={},
        capabilities={"provides": [], "requires": []},
    )
    manifest["connection_types"] = [
        _connection_type(
            FOREIGN_CONNECTION_TYPE_ID,
            advertised_role=MODEL_EMBED_CAPABILITY_NAME,
        )
    ]
    return manifest


def _connection_type(connection_type_id: str, *, advertised_role: str) -> dict[str, Any]:
    return {
        "id": connection_type_id,
        "display_name": "Fixture model options connection",
        "aliases": [],
        "settings_schema": {
            "type": "object",
            "additionalProperties": False,
            "properties": {
                "endpoint": {"type": "string"},
                "transport": {
                    "type": "object",
                    "additionalProperties": False,
                    "properties": {"timeout_seconds": {"type": "number"}},
                    "required": ["timeout_seconds"],
                },
            },
            "required": ["endpoint", "transport"],
        },
        "secret_requirements": {
            "api_key": {
                "kind": "api_key",
                "required": True,
                "display_name": "API key",
            }
        },
        "advertised_roles": [advertised_role],
        "default_recommended": True,
    }


def _expected_settings() -> dict[str, Any]:
    return {
        "endpoint": "https://options.invalid/v1",
        "transport": {"timeout_seconds": 3.5},
    }


def _base_manifest(
    *,
    plugin_id: str,
    plugin_type: str,
    entrypoints: dict[str, str],
    capabilities: dict[str, Any],
    runtime_artifacts: list[str] | None = None,
) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "id": plugin_id,
        "name": plugin_id,
        "version": "0.1.0",
        "type": plugin_type,
        "entrypoints": entrypoints,
        "capabilities": capabilities,
        "brane_types": [],
        "relation_types": [],
        "event_types": [],
        "projections": [],
        "streams": [],
        "migrations": [],
        "settings_schema": {},
    }
    if runtime_artifacts is not None:
        payload["runtime_artifacts"] = runtime_artifacts
    return payload


def _available_embedding_option(*, model_id: str = MODEL_ID) -> dict[str, object]:
    return {
        "model_id": model_id,
        "availability": "available",
        "resolved_target": dict(_VALID_TARGET),
    }


def _event_types(app_home: Path) -> tuple[str, ...]:
    with closing(connect_readonly_database(database_path(app_home))) as connection:
        return tuple(event.event_type for event in SQLiteEventStore(connection).list_events())


def _read_json_lines(path: Path) -> list[dict[str, object]]:
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]


def _write_json(path: Path, payload: dict[str, Any]) -> None:
    path.write_text(
        json.dumps(payload, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )


if __name__ == "__main__":
    unittest.main()
