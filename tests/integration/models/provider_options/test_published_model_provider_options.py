"""Published source metadata does not freeze current model connection state."""

from __future__ import annotations

import asyncio
import json
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from pathlib import Path
from threading import Event
from unittest.mock import patch

from branespace.app.services.extensions.management.lifecycle.commands import (
    activate_plugin,
    disable_plugin,
    enable_plugin,
)
from branespace.app.services.extensions.runtime import mount_plugin_runtime
from branespace.app.services.governance.connections.lifecycle import contract_resolution
from branespace.app.services.governance.connections.lifecycle.commands import (
    create_connection,
    delete_connection,
    disable_connection,
    set_global_default_connection,
    update_connection,
)
from branespace.app.services.governance.connections.lifecycle.queries import (
    resolve_global_default_connection,
)
from branespace.app.services.models.provider_options import (
    ModelProviderOptionsError,
    list_model_provider_options_from_mounted_runtime,
    resolve_model_provider_option,
)
from branespace.app.services.models.provider_options.queries import _select_model_provider
from branespace.app.services.models.provider_options.storage import (
    model_options_storage,
    published_model_inputs,
)
from branespace.kernel.domain.governance.commands import LOCAL_CLI_COMMAND_ORIGIN
from tests.support.models.provider_options import (
    CONNECTION_TYPE_ID,
    MODEL_ID,
    PROVIDER_ID,
    PROVIDER_PLUGIN_ID,
    _build_fixture,
    _event_types,
    _expected_settings,
    _resolver_body,
    _write_json,
)
from tests.support.substrate.home import sqlite_storage_provider


class PublishedModelProviderOptionsTests(unittest.TestCase):
    def test_connection_type_joins_callback_admission_and_settings_use_one_fresh_read(self):
        from branespace.data_layer.common.transactions.connections import StorageVisitCounter

        counter = StorageVisitCounter()
        with counter.capture():
            option = resolve_model_provider_option(**self.arguments)
        self.assertEqual(option.availability, "available")
        # Fresh admission, connection settings disclosure, and post-callback
        # validation each own one read; declaration checks add no extra visit.
        self.assertEqual(counter.snapshot()["visits"], 3, counter.snapshot())

    def test_cold_options_copy_only_the_bound_connection_declarations(self):
        inputs = published_model_inputs(
            self.fixture.app_home,
            (self.fixture.plugin_source_root,),
            self.runtime,
            _select_model_provider(self.runtime, provider_id=PROVIDER_ID),
        )
        self.assertEqual(
            tuple(record.manifest.id for record in inputs["_source_discovery"].records),
            (PROVIDER_PLUGIN_ID,),
        )
        self.assertEqual(
            tuple(record.plugin_id for record in inputs["_activation_candidates"]),
            (PROVIDER_PLUGIN_ID,),
        )
        option = resolve_model_provider_option(**self.arguments)
        self.assertEqual((option.model_id, option.availability), (MODEL_ID, "available"))

    def model_currentness(self):
        mounted = mount_plugin_runtime(
            home=self.fixture.app_home,
            loading_result=self.runtime,
            source_roots=(self.fixture.plugin_source_root,),
        )
        self.addCleanup(lambda: asyncio.run(mounted.stop()))
        inputs = published_model_inputs(
            self.fixture.app_home,
            (self.fixture.plugin_source_root,),
            self.runtime,
            _select_model_provider(self.runtime, provider_id=PROVIDER_ID),
            mounted_runtime=mounted,
        )
        _, check = model_options_storage(
            self.fixture.app_home, self.runtime, revalidate=inputs["revalidate"]
        )
        return mounted, check

    def test_model_history_and_publication_use_the_same_owned_read(self) -> None:
        mounted, check = self.model_currentness()
        with patch.object(
            mounted._published_currentness.reader,
            "read",
            side_effect=AssertionError("publication opened a second read"),
        ):
            check()
            check()
            disable_plugin(
                **self.command,
                plugin_id=PROVIDER_PLUGIN_ID,
                plugin_source_roots=(self.fixture.plugin_source_root,),
            )
            with self.assertRaises(ModelProviderOptionsError):
                check()
        self.assertEqual(self.fixture.provider_call_count, 0)
        self.assertEqual(self.fixture.query_log(), [])

    def test_concurrent_model_checks_acquire_snapshots_in_frontier_order(self) -> None:
        _, check = self.model_currentness()
        provider = self.runtime._publication_metadata.storage_provider
        phase_session = type(provider).phase_session
        first, second, release, started = Event(), Event(), Event(), Event()

        @contextmanager
        def observed(instance, **options):
            if first.is_set():
                second.set()
            else:
                first.set()
                if not release.wait(5):
                    raise AssertionError("first model read did not resume")
            with phase_session(instance, **options) as owner:
                yield owner

        def concurrent_check():
            started.set()
            check()

        with (
            patch.object(type(provider), "phase_session", observed),
            ThreadPoolExecutor(max_workers=2) as workers,
        ):
            earlier = workers.submit(check)
            try:
                self.assertTrue(first.wait(2))
                later = workers.submit(concurrent_check)
                self.assertTrue(started.wait(2))
                self.assertFalse(second.wait(0.1), "concurrent snapshots can invert the frontier")
            finally:
                release.set()
            earlier.result(timeout=5)
            later.result(timeout=5)
        self.assertTrue(second.is_set())

    def test_mounted_options_keep_loaded_source_but_observe_canonical_disable(self) -> None:
        mounted = mount_plugin_runtime(
            home=self.fixture.app_home,
            loading_result=self.runtime,
            source_roots=(self.fixture.plugin_source_root,),
        )
        self.addCleanup(lambda: asyncio.run(mounted.stop()))
        self.edit_source_contract()
        listed = list_model_provider_options_from_mounted_runtime(
            home=self.fixture.app_home,
            plugin_source_roots=(self.fixture.plugin_source_root,),
            mounted_runtime=mounted,
            provider_id=PROVIDER_ID,
        )
        self.assertEqual(listed.state, "ready", listed.reason)
        exact = resolve_model_provider_option(**self.arguments, _mounted_runtime=mounted)
        self.assertEqual(exact.model_id, MODEL_ID)
        disable_plugin(
            **self.command,
            plugin_id=PROVIDER_PLUGIN_ID,
            plugin_source_roots=(self.fixture.plugin_source_root,),
        )
        with self.assertRaises(ModelProviderOptionsError):
            resolve_model_provider_option(**self.arguments, _mounted_runtime=mounted)
        unavailable = list_model_provider_options_from_mounted_runtime(
            home=self.fixture.app_home,
            plugin_source_roots=(self.fixture.plugin_source_root,),
            mounted_runtime=mounted,
            provider_id=PROVIDER_ID,
        )
        self.assertEqual(unavailable.state, "unavailable")

    def setUp(self) -> None:
        temporary = tempfile.TemporaryDirectory(prefix="branespace-published-model-options-")
        self.addCleanup(temporary.cleanup)
        self.fixture = _build_fixture(
            Path(temporary.name),
            resolver_body=_resolver_body(
                pre_return_source=(
                    "_append_scope_log({'endpoint': settings['endpoint'], "
                    "'timeout_seconds': settings['transport']['timeout_seconds']})"
                ),
            ),
        )
        self.runtime = self.enterContext(self.fixture.load_runtime())
        self.discovery = self.runtime._published_source_discovery
        self.activation_candidates = self.runtime._published_activation_candidates
        self.assertIsNotNone(self.discovery)
        self.assertIsNotNone(self.activation_candidates)
        self.arguments = {
            "home": self.fixture.app_home,
            "plugin_source_roots": (self.fixture.plugin_source_root,),
            "runtime_snapshot": self.runtime,
            "provider_id": PROVIDER_ID,
            "model_id": MODEL_ID,
        }
        self.command = {
            "storage_provider": sqlite_storage_provider(self.fixture.app_home),
            "home": self.fixture.app_home,
            "command_origin": LOCAL_CLI_COMMAND_ORIGIN,
        }

    def resolve(self):
        before = _event_types(self.fixture.app_home)
        with (
            patch.object(
                contract_resolution,
                "discover_source_plugins",
                side_effect=AssertionError("published option resolution rediscovered source files"),
            ) as discover,
            patch.object(
                contract_resolution,
                "discover_activation_manifest_candidates",
                side_effect=AssertionError("published option resolution reread manifest files"),
            ) as activate,
        ):
            try:
                return resolve_model_provider_option(
                    **self.arguments,
                    _source_discovery=self.discovery,
                    _activation_candidates=self.activation_candidates,
                )
            finally:
                discover.assert_not_called()
                activate.assert_not_called()
                self.assertEqual(_event_types(self.fixture.app_home), before)
                self.assertEqual(self.fixture.provider_call_count, 0)

    def assert_unavailable(self) -> None:
        queries = self.fixture.query_log()
        with self.assertRaises(ModelProviderOptionsError) as raised:
            self.resolve()
        self.assertEqual(str(raised.exception), "model provider options unavailable.")
        self.assertEqual(self.fixture.query_log(), queries)

    def edit_source_contract(self) -> None:
        manifest = json.loads(self.fixture.provider_manifest_path.read_text(encoding="utf-8"))
        manifest["connection_types"][0]["settings_schema"]["properties"]["optional_label"] = {
            "type": "string"
        }
        _write_json(self.fixture.provider_manifest_path, manifest)

    def test_first_captured_resolution_after_source_edit_uses_published_contract(self) -> None:
        self.assertEqual(self.fixture.query_log(), [])
        self.edit_source_contract()

        option = self.resolve()

        self.assertEqual((option.provider_id, option.model_id), (PROVIDER_ID, MODEL_ID))
        self.assertEqual(option.availability, "available")
        self.assertIsNotNone(option.vector_space)
        self.assertEqual(
            self.fixture.query_log(), [{"requested_model_id": MODEL_ID, "max_options": 1}]
        )
        before = _event_types(self.fixture.app_home)
        for extra, expected_discoveries in (({}, 1), ({"_source_discovery": self.discovery}, 0)):
            with (
                self.subTest(shared_source=bool(extra)),
                patch.object(
                    contract_resolution,
                    "discover_source_plugins",
                    wraps=contract_resolution.discover_source_plugins,
                ) as discover,
                self.assertRaises(ModelProviderOptionsError),
            ):
                resolve_model_provider_option(**self.arguments, **extra)
            self.assertEqual(discover.call_count, expected_discoveries)
        self.assertEqual(len(self.fixture.query_log()), 1)
        self.assertEqual(_event_types(self.fixture.app_home), before)
        self.assertEqual(self.fixture.provider_call_count, 0)

    def test_cold_resolutions_read_current_settings_default_disable_and_delete(self) -> None:
        default = resolve_global_default_connection(
            storage_provider=sqlite_storage_provider(self.fixture.app_home),
            home=self.fixture.app_home,
            plugin_source_roots=(self.fixture.plugin_source_root,),
            connection_type_id=CONNECTION_TYPE_ID,
        )
        self.assertIsNotNone(default.default_connection_id)
        first_id = default.default_connection_id
        self.resolve()
        updated_settings = _expected_settings() | {"transport": {"timeout_seconds": 8.5}}
        update_connection(
            **self.command,
            plugin_source_roots=(self.fixture.plugin_source_root,),
            connection_id=first_id,
            display_name="Updated fixture default",
            settings=updated_settings,
            secret_refs={"api_key": "env:FIXTURE_API_KEY"},
        )
        self.resolve()
        second_settings = _expected_settings() | {"endpoint": "https://second.options.invalid/v1"}
        second = create_connection(
            **self.command,
            plugin_source_roots=(self.fixture.plugin_source_root,),
            connection_type_id=CONNECTION_TYPE_ID,
            display_name="Second fixture default",
            settings=second_settings,
            secret_refs={"api_key": "env:FIXTURE_API_KEY"},
        )
        set_global_default_connection(
            **self.command,
            connection_type_id=CONNECTION_TYPE_ID,
            connection_id=second.connection_id,
        )
        self.resolve()
        self.assertEqual(
            self.fixture.scope_log(),
            [
                {"endpoint": _expected_settings()["endpoint"], "timeout_seconds": 3.5},
                {"endpoint": _expected_settings()["endpoint"], "timeout_seconds": 8.5},
                {"endpoint": second_settings["endpoint"], "timeout_seconds": 3.5},
            ],
        )
        disable_connection(**self.command, connection_id=second.connection_id)
        self.assert_unavailable()
        set_global_default_connection(
            **self.command, connection_type_id=CONNECTION_TYPE_ID, connection_id=first_id
        )
        self.resolve()
        self.assertEqual(self.fixture.scope_log()[-1]["timeout_seconds"], 8.5)
        delete_connection(**self.command, connection_id=first_id)
        self.assert_unavailable()

    def test_captured_contract_does_not_override_plugin_disable_or_new_activation(self) -> None:
        lifecycle = {
            **self.command,
            "plugin_id": PROVIDER_PLUGIN_ID,
            "plugin_source_roots": (self.fixture.plugin_source_root,),
        }
        self.resolve()
        disable_plugin(**lifecycle)
        self.assert_unavailable()
        enable_plugin(**lifecycle)
        self.edit_source_contract()
        activation = activate_plugin(**lifecycle)
        self.assertTrue(activation.activated)
        self.assertTrue(activation.event_appended)
        self.assert_unavailable()


if __name__ == "__main__":
    unittest.main()
