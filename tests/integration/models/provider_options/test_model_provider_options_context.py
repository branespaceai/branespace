from __future__ import annotations

import json
import tempfile
import unittest
from contextlib import ExitStack
from pathlib import Path
from unittest.mock import patch

from branespace.app.services.governance.connection_context import (
    ModelProviderOptionsContext,
    RuntimeConnectionResolutionError,
)
from branespace.app.services.governance.connections import (
    resolve_global_default_connection,
    update_connection,
)
from branespace.app.services.models.provider_options import (
    ModelProviderOptionsError,
    list_model_provider_options,
    resolve_model_provider_option,
)
from branespace.app.services.models.provider_options.dtos import ModelProviderConnectionReviewNeeded
from tests.support.models.provider_options import (
    _UNAVAILABLE_REASON,
    CALLER_PLUGIN_ID,
    CONNECTION_TYPE_ID,
    FOREIGN_CONNECTION_TYPE_ID,
    MODEL_ID,
    PROVIDER_ID,
    PROVIDER_PLUGIN_ID,
    _build_fixture,
    _resolver_body,
    _write_json,
)
from tests.support.plugins.lifecycle import install_enable_activate_plugin
from tests.support.substrate.home import sqlite_storage_provider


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
                "branespace.app.services.governance.connection_context.queries."
                "resolve_global_default_connection",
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
            provider_call_count = fixture.provider_call_count

        self.assertEqual(first.state, "ready")
        self.assertEqual(second.state, "ready")
        self.assertEqual(first.options, second.options)
        self.assertEqual(provider_call_count, 0)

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
        with tempfile.TemporaryDirectory() as tmpdir, ExitStack() as resources:
            fixture = _build_fixture(Path(tmpdir))
            runtime = resources.enter_context(fixture.load_runtime())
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
        self.assertNotIsInstance(raised.exception, ModelProviderConnectionReviewNeeded)
        self.assertEqual(query_log, [])
        self.assertEqual(provider_call_count, 0)

    def test_activated_definition_change_identifies_the_bound_default_until_reviewed(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = _build_fixture(
                Path(tmpdir),
                resolver_body=(
                    "try:\n    context.require_bound_connection_settings()\n"
                    "except Exception as exc:\n    _append_scope_log({'caught': str(exc)})\n"
                    "return _envelope([_available_option()])"
                ),
            )
            inputs = dict(
                home=fixture.app_home,
                storage_provider=sqlite_storage_provider(fixture.app_home),
                plugin_source_roots=(fixture.plugin_source_root,),
            )
            saved = resolve_global_default_connection(
                **inputs, connection_type_id=CONNECTION_TYPE_ID
            ).connection
            manifest = json.loads(fixture.provider_manifest_path.read_text())
            manifest["version"] = "0.2.0"
            manifest["connection_types"][0]["settings_schema"]["properties"]["new_option"] = {
                "type": "string"
            }
            _write_json(fixture.provider_manifest_path, manifest)
            install_enable_activate_plugin(
                fixture.app_home,
                PROVIDER_PLUGIN_ID,
                fixture.plugin_source_root,
                require_activated=True,
            )
            with fixture.load_runtime() as runtime:
                selection = dict(
                    **inputs, runtime_snapshot=runtime, provider_id=PROVIDER_ID, model_id=MODEL_ID
                )
                with self.assertRaises(ModelProviderConnectionReviewNeeded) as caught:
                    resolve_model_provider_option(**selection)
                review = caught.exception.review
                self.assertEqual(
                    (
                        review.connection_id,
                        review.connection_type_id,
                        review.declaring_plugin_id,
                        review.display_name,
                    ),
                    (
                        saved.connection_id,
                        CONNECTION_TYPE_ID,
                        PROVIDER_PLUGIN_ID,
                        saved.display_name,
                    ),
                )
                self.assertEqual(fixture.scope_log(), [{"caught": "connection unavailable"}])
                self.assertEqual(str(caught.exception), _UNAVAILABLE_REASON)
                update_connection(
                    **inputs,
                    connection_id=saved.connection_id,
                    display_name=saved.display_name,
                    settings=saved.settings,
                    secret_refs=saved.secret_refs,
                    command_origin="local.cli",
                )
                self.assertEqual(resolve_model_provider_option(**selection).model_id, MODEL_ID)
                self.assertEqual(fixture.provider_call_count, 0)

    def test_retained_context_is_revoked_and_cross_thread_use_fails_closed(self) -> None:
        with tempfile.TemporaryDirectory() as retained_tmpdir:
            retained = _build_fixture(Path(retained_tmpdir))
            context = ModelProviderOptionsContext(
                app_home=retained.app_home,
                storage_provider=sqlite_storage_provider(retained.app_home),
                plugin_source_roots=(retained.plugin_source_root,),
                selected_provider_plugin_id=PROVIDER_PLUGIN_ID,
                bound_connection_type_id=CONNECTION_TYPE_ID,
            )
            try:
                first_settings = context.require_bound_connection_settings()
                second_settings = context.require_bound_connection_settings()
                self.assertIs(first_settings, second_settings)
            finally:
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
        from branespace.app.services.models.embedding.bindings import (
            resolve_model_embedding_binding,
        )

        with tempfile.TemporaryDirectory() as tmpdir, ExitStack() as resources:
            fixture = _build_fixture(Path(tmpdir))
            runtime = resources.enter_context(fixture.load_runtime())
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
        from branespace.app.services.models.embedding.bindings import (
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
            with (
                self.subTest(name=name),
                tempfile.TemporaryDirectory() as tmpdir,
                ExitStack() as resources,
            ):
                fixture = _build_fixture(
                    Path(tmpdir),
                    resolver_body=_resolver_body(return_source=return_source),
                )
                runtime = resources.enter_context(fixture.load_runtime())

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


if __name__ == "__main__":
    unittest.main()
