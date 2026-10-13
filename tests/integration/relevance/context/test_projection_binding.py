"""Projection binding resolves one model option without weakening exact evidence."""

import asyncio
import tempfile
import unittest
from contextvars import copy_context
from dataclasses import replace
from pathlib import Path
from threading import Thread
from types import SimpleNamespace
from unittest.mock import patch

from branespace.app.services.extensions.runtime import mount_plugin_runtime
from branespace.app.services.models.embedding.bindings import (
    ModelEmbeddingBindingError,
    resolve_model_embedding_binding,
)
from branespace.app.services.models.embedding.multimodal_binding import (
    resolve_projection_embedding_binding,
)
from branespace.app.services.models.provider_options import ModelProviderOptionsError, queries
from branespace.app.services.relevance.maintenance.contracts import (
    RelevanceHostProjectionRouteDrifted,
)
from branespace.app.services.relevance.runtime.embedding_plans import (
    ProjectionEmbeddingPlanBindings,
)
from tests.support.models.embedding_provider import (
    FIXTURE_CALLER_PLUGIN_ID,
    FIXTURE_MODEL_ID,
    FIXTURE_PROVIDER_ID,
    build_model_embedding_fixture,
)
from tests.support.models.embedding_routes import _runtime


class ProjectionEmbeddingBindingTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        for target in ("socket.getaddrinfo", "socket.socket.connect", "socket.socket.bind"):
            self.enterContext(patch(target, side_effect=AssertionError("network prohibited")))
        self.fixture = build_model_embedding_fixture(Path(temporary.name))
        self.runtime = _runtime(self.fixture)
        self.options = dict(
            home=self.fixture.app_home,
            plugin_source_roots=(self.fixture.plugin_source_root,),
            runtime_snapshot=self.runtime,
            caller_plugin_id=FIXTURE_CALLER_PLUGIN_ID,
            provider_id=FIXTURE_PROVIDER_ID,
            model_id=FIXTURE_MODEL_ID,
        )
        self.mounted = mount_plugin_runtime(
            home=self.fixture.app_home,
            loading_result=self.runtime,
            source_roots=(self.fixture.plugin_source_root,),
        )
        self.addCleanup(lambda: asyncio.run(self.mounted.stop()))

    def test_one_option_resolution_preserves_exact_text_binding_and_never_embeds(self):
        expected = resolve_model_embedding_binding(**self.options)
        with patch.object(
            queries,
            "_query_selected_model_provider_options",
            wraps=queries._query_selected_model_provider_options,
        ) as options:
            result = resolve_projection_embedding_binding(
                **self.options, _mounted_runtime=self.mounted
            )
        self.assertEqual(options.call_count, 1)
        self.assertEqual(result, expected)
        self.assertEqual(result.binding.payload, expected.binding.payload)
        self.assertEqual(self.fixture.provider_call_count, 0)

    def test_single_option_still_must_match_exact_static_provider_evidence(self):
        option = queries.resolve_model_provider_option(
            **{key: value for key, value in self.options.items() if key != "caller_plugin_id"}
        )
        for changes in (
            {"provider_artifact_digest": "sha256:" + "f" * 64},
            {"provider_id": "example.foreign.provider"},
            {"model_id": "other-model"},
        ):
            with (
                self.subTest(changes=changes),
                patch(
                    "branespace.app.services.models.embedding.multimodal_binding."
                    "resolve_model_provider_option",
                    return_value=replace(option, **changes),
                ),
                self.assertRaises(ModelEmbeddingBindingError),
            ):
                resolve_projection_embedding_binding(**self.options, _mounted_runtime=self.mounted)
        self.assertEqual(self.fixture.provider_call_count, 0)

    def test_stopped_mount_rejects_before_model_option_callback(self):
        asyncio.run(self.mounted.stop())
        with (
            patch.object(
                queries,
                "_query_selected_model_provider_options",
                side_effect=AssertionError("stopped generation must not invoke options"),
            ) as options,
            self.assertRaises(ModelProviderOptionsError),
        ):
            resolve_projection_embedding_binding(**self.options, _mounted_runtime=self.mounted)
        options.assert_not_called()


class ProjectionEmbeddingPlanScopeTests(unittest.TestCase):
    def setUp(self):
        self.plans = ProjectionEmbeddingPlanBindings()
        self.resolver = SimpleNamespace(
            _app_home=Path("/unused"),
            _plugin_source_roots=(),
            _mounted_runtime=object(),
            _storage=SimpleNamespace(_provider=None),
        )
        self.facts = SimpleNamespace(
            runtime_snapshot=object(),
            activated_provider=SimpleNamespace(plugin_id="example.relevance"),
            settings_revision="1",
        )
        self.target = SimpleNamespace(provider_id="example.model", model_id="model")
        prefix = "branespace.app.services.relevance.runtime.embedding_plans."
        self.metadata = self.enterContext(
            patch(
                prefix + "resolve_projection_embedding_binding",
                return_value=SimpleNamespace(binding=object()),
            )
        )
        self.dependencies = self.enterContext(
            patch(
                prefix + "_embedding_provider_state",
                return_value=("lifecycle-1", "settings-1", "connection-1"),
            )
        )

    def resolve(self, **changes):
        return self.plans.resolve(
            **{"resolver": self.resolver, "facts": self.facts, "target": self.target, **changes}
        )

    def test_many_plan_rechecks_resolve_metadata_once_per_attempt(self):
        with self.plans.scope():
            first = self.resolve()
            for _ in range(12):
                self.assertIs(self.resolve(), first)
            self.assertEqual(self.metadata.call_count, 1)
            self.assertEqual(self.dependencies.call_count, 13)
        with self.plans.scope():
            self.resolve()
        self.assertEqual(self.metadata.call_count, 2)
        self.resolve()
        self.resolve()
        self.assertEqual(self.metadata.call_count, 4, "outside attempts metadata stays fresh")

    def test_local_settings_target_and_connection_drift_reject_without_metadata_replay(self):
        with self.plans.scope():
            self.resolve()
            changes = (
                {"facts": SimpleNamespace(**{**vars(self.facts), "settings_revision": "2"})},
                {"target": SimpleNamespace(provider_id="example.model", model_id="other")},
            )
            for change in changes:
                with (
                    self.subTest(change=change),
                    self.assertRaises(RelevanceHostProjectionRouteDrifted),
                ):
                    self.resolve(**change)
            for state in (
                ("lifecycle-2", "settings-1", "connection-1"),
                ("lifecycle-1", "settings-2", "connection-1"),
                ("lifecycle-1", "settings-1", "connection-2"),
            ):
                self.dependencies.return_value = state
                with (
                    self.subTest(state=state),
                    self.assertRaises(RelevanceHostProjectionRouteDrifted),
                ):
                    self.resolve()
            self.assertEqual(self.metadata.call_count, 1)

    def test_exception_and_other_thread_cannot_reuse_attempt_binding(self):
        with self.assertRaisesRegex(RuntimeError, "test"), self.plans.scope():
            self.resolve()
            thread = Thread(target=self.resolve)
            thread.start()
            thread.join(1)
            self.assertFalse(thread.is_alive())
            self.assertEqual(self.metadata.call_count, 2)
            raise RuntimeError("test")
        self.resolve()
        self.assertEqual(self.metadata.call_count, 3)

    def test_copied_context_cannot_extend_attempt_lifetime_or_cross_threads(self):
        with self.plans.scope():
            self.resolve()
            copied = copy_context()
            thread = Thread(target=lambda: copied.run(self.resolve))
            thread.start()
            thread.join(1)
            self.assertFalse(thread.is_alive())
            self.assertEqual(self.metadata.call_count, 2)
            self.resolve()
            self.assertEqual(self.metadata.call_count, 2)
        copied.run(self.resolve)
        self.assertEqual(self.metadata.call_count, 3)

    def test_owner_scopes_each_run_once_and_exact_recovery_attempt(self):
        from branespace.app.services.relevance.maintenance.runtime import run_maintenance_attempt

        owner = SimpleNamespace(_provider_planning_scope=self.plans.scope)

        def drive(*_, **__):
            for _ in range(8):
                self.resolve()
            return "result"

        with patch(
            "branespace.app.services.relevance.maintenance.runtime._run_maintenance_attempt",
            side_effect=drive,
        ):
            self.assertEqual(run_maintenance_attempt(owner), "result")
            self.assertEqual(run_maintenance_attempt(owner, target=object()), "result")
        self.assertEqual(self.metadata.call_count, 2)
        self.resolve()
        self.assertEqual(self.metadata.call_count, 3)
