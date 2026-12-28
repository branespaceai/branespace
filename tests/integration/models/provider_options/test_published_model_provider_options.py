"""Published source metadata does not freeze current model connection state."""

from __future__ import annotations

import asyncio
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from pathlib import Path
from threading import Event
from unittest.mock import patch

from branespace.app.services.extensions.runtime import mount_plugin_runtime
from branespace.app.services.governance.connections.lifecycle import contract_resolution
from branespace.app.services.models.provider_options import (
    ModelProviderOptionsError,
    resolve_model_provider_option,
)
from branespace.app.services.models.provider_options.queries import _select_model_provider
from branespace.app.services.models.provider_options.storage import (
    model_options_storage,
    published_model_inputs,
)
from branespace.kernel.domain.governance.commands import LOCAL_CLI_COMMAND_ORIGIN
from tests.support.models.provider_options import (
    MODEL_ID,
    PROVIDER_ID,
    _build_fixture,
    _event_types,
    _resolver_body,
)
from tests.support.substrate.home import sqlite_storage_provider


class PublishedModelProviderOptionsTests(unittest.TestCase):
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


if __name__ == "__main__":
    unittest.main()
