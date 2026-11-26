"""Projection binding resolves one model option without weakening exact evidence."""

import asyncio
import tempfile
import unittest
from contextlib import contextmanager, nullcontext
from contextvars import copy_context
from dataclasses import replace
from pathlib import Path
from threading import Thread
from types import SimpleNamespace
from unittest.mock import Mock, PropertyMock, patch

from branespace.app.services.extensions.runtime import mount_plugin_runtime
from branespace.app.services.extensions.runtime.mounted.scopes import (
    PluginRuntimeOperationScopeRegistry,
)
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

    def test_published_caller_metadata_must_belong_to_configured_source_roots(self):
        discovery = self.runtime._published_source_discovery
        altered = replace(
            discovery,
            records=tuple(
                replace(record, source_root=str(self.fixture.app_home / "foreign"))
                if record.manifest.id == FIXTURE_CALLER_PLUGIN_ID
                else record
                for record in discovery.records
            ),
        )
        with (
            patch.object(
                type(self.runtime),
                "_published_source_discovery",
                new_callable=PropertyMock,
                return_value=altered,
            ),
            self.assertRaises(ModelEmbeddingBindingError),
        ):
            resolve_projection_embedding_binding(**self.options, _mounted_runtime=self.mounted)
        self.assertEqual(self.fixture.provider_call_count, 0)

    def test_planner_targets_use_the_loaded_provider_publication(self):
        from branespace.app.services.relevance.runtime.production import (
            _ProductionRelevanceResolver,
        )
        from branespace.kernel.domain.extensions.plugin_settings import (
            PluginSettingsModelSelector,
            ValidatedPluginSettingsDocument,
        )

        resolver = _ProductionRelevanceResolver(
            app_home=self.fixture.app_home,
            plugin_source_roots=(self.fixture.plugin_source_root,),
            mounted_runtime=self.mounted,
            vault=None,
        )
        document = ValidatedPluginSettingsDocument(
            {},
            (
                PluginSettingsModelSelector(
                    ("embedding",), "model.embed", FIXTURE_PROVIDER_ID, FIXTURE_MODEL_ID
                ),
            ),
        )
        original = resolver._eligible_embedding_targets(document, runtime_snapshot=self.runtime)
        self.assertEqual(len(original), 1)
        # Editable source may advertise a future release. It cannot change the
        # provider identity already published by this exact mounted runtime.
        self.fixture.provider_manifest_path.write_text("invalid future source")
        self.assertEqual(
            resolver._eligible_embedding_targets(document, runtime_snapshot=self.runtime), original
        )
        with (
            patch.object(
                type(self.runtime),
                "_publication_metadata",
                new_callable=PropertyMock,
                return_value=None,
            ),
            self.assertRaises(ValueError),
        ):
            resolver._eligible_embedding_targets(document, runtime_snapshot=self.runtime)
        self.assertEqual(self.fixture.provider_call_count, 0)


class ProjectionEmbeddingPlanScopeTests(unittest.TestCase):
    def setUp(self):
        self.plans = ProjectionEmbeddingPlanBindings()
        self.scopes = PluginRuntimeOperationScopeRegistry()
        self.addCleanup(self.scopes.stop)
        changes = SimpleNamespace(cursor=object(), invalidate_all=False, changed_keys=())
        self.configuration = SimpleNamespace(
            storage=object(),
            session=SimpleNamespace(preparation_changes=SimpleNamespace(read=lambda **_: changes)),
        )
        self.resolver = SimpleNamespace(
            _app_home=Path("/unused"),
            _plugin_source_roots=(),
            _mounted_runtime=SimpleNamespace(open_operation_scope=self.scopes.open_scope),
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
                return_value=SimpleNamespace(
                    binding=SimpleNamespace(
                        provider_plugin_id="example.model",
                        connection_type_id=None,
                    )
                ),
            )
        )
        self.dependencies = self.enterContext(
            patch(
                prefix + "_embedding_provider_state",
                return_value=("lifecycle-1", "settings-1", "connection-1"),
            )
        )

    def resolve(self, **changes):
        values = {"resolver": self.resolver, "facts": self.facts, "target": self.target, **changes}
        if not self.plans.has_retained_binding():
            self.plans.prepare_resolution(self.configuration)
        resolution = self.plans.resolve(**values)
        if not self.plans.has_retained_binding() and self.plans._active_attempt() is not None:
            with (
                patch(
                    "branespace.app.services.relevance.runtime.embedding_plans.planner_configuration",
                    return_value=nullcontext(self.configuration),
                ),
                self.plans.observe_binding(**values, resolution=resolution),
            ):
                pass
        return resolution

    def test_failed_binding_observation_cannot_warm_the_attempt(self):
        values = dict(resolver=self.resolver, facts=self.facts, target=self.target)

        @contextmanager
        def observation(resolver):
            self.assertIs(resolver, self.resolver)
            yield self.configuration
            raise RuntimeError("snapshot confirmation failed")

        for failure in ("permission", "confirmation"):
            with self.subTest(failure=failure), self.plans.scope():
                self.plans.prepare_resolution(self.configuration)
                resolution = self.plans.resolve(**values)
                self.assertFalse(self.plans.has_retained_binding())
                with (
                    patch(
                        "branespace.app.services.relevance.runtime.embedding_plans."
                        "planner_configuration",
                        side_effect=observation,
                    ),
                    self.assertRaises(RuntimeError),
                    self.plans.observe_binding(**values, resolution=resolution),
                ):
                    if failure == "permission":
                        raise RuntimeError("permission unavailable")
                self.assertFalse(self.plans.has_retained_binding())
                before = self.metadata.call_count
                self.resolve()
                self.assertEqual(self.metadata.call_count, before + 1)

    def test_binding_observation_cannot_replace_changed_dependencies(self):
        values = dict(resolver=self.resolver, facts=self.facts, target=self.target)
        with self.plans.scope():
            resolution = self.resolve()
            self.dependencies.return_value = ("changed provider state",)
            with (
                patch(
                    "branespace.app.services.relevance.runtime.embedding_plans.planner_configuration",
                    return_value=nullcontext(SimpleNamespace(storage=object())),
                ),
                self.assertRaises(RelevanceHostProjectionRouteDrifted),
                self.plans.observe_binding(**values, resolution=resolution),
            ):
                self.fail("Changed dependency evidence was accepted")
            with self.assertRaises(RelevanceHostProjectionRouteDrifted):
                self.plans.resolve_retained(**values)
            self.assertEqual(self.metadata.call_count, 1)

    def test_retained_only_lookup_never_resolves_new_metadata(self):
        values = dict(resolver=self.resolver, facts=self.facts, target=self.target)
        self.assertIsNone(self.plans.resolve_retained(**values))
        with self.plans.scope():
            self.assertIsNone(self.plans.resolve_retained(**values))
            self.metadata.assert_not_called()
            first = self.resolve()
            self.assertIs(self.plans.resolve_retained(**values), first)
            copied = copy_context()
            results = []
            thread = Thread(
                target=lambda: results.append(copied.run(self.plans.resolve_retained, **values))
            )
            thread.start()
            thread.join(1)
            self.assertFalse(thread.is_alive())
            self.assertEqual(results, [None])
        self.assertIsNone(copied.run(self.plans.resolve_retained, **values))
        self.assertEqual(self.metadata.call_count, 1)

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

    def _source_selection(self, source, purpose="query"):
        self.metadata.return_value.binding.digest = "binding"
        with self.plans.source_scope(source, purpose):
            selected = self.plans.resolve_selection(
                resolver=self.resolver,
                facts=self.facts,
                request=source,
                configuration=self.configuration,
            )
            if selected is None:
                selected = SimpleNamespace(
                    target=self.target,
                    binding=self.resolve().binding,
                    authority_scope=object(),
                )
                self.plans.retain_selection(source, selected)
            return selected

    def test_source_scopes_reuse_only_exact_inputs_and_fresh_grants(self):
        prefix = "branespace.app.services.relevance.runtime.embedding_plans."
        with patch(prefix + "require_configuration_embedding_grant") as grant:
            first = self._source_selection("source-a")
            self._source_selection("source-b")
            self._source_selection("source-a", "inspection")
            self.assertIs(self._source_selection("source-a"), first)
            self.assertEqual(self.metadata.call_count, 3)
            grant.assert_called_once()
            grant.side_effect = RuntimeError("revoked")
            with self.assertRaisesRegex(RuntimeError, "revoked"):
                self._source_selection("source-a")
            grant.side_effect = None
            self.dependencies.return_value = ("changed provider",)
            self.assertIsNot(self._source_selection("source-a"), first)
            self.assertEqual(self.metadata.call_count, 4)

    def test_source_inputs_are_bounded_and_older_or_failed_reads_cannot_publish(self):
        prefix = "branespace.app.services.relevance.runtime.embedding_plans."
        with patch(prefix + "MAX_ACTIVATED_RELEVANCE_SOURCES", 1):
            for source in ("a", "b", "c"):
                self._source_selection(source)
        self.assertEqual(set(self.plans._source_inputs), {("b", "query"), ("c", "query")})
        with self.plans.scope(reuse_prepared=True, source_key=("a", "query")):
            self._source_selection("a")
            with self.plans.scope(reuse_prepared=True, source_key=("a", "query")):
                self._source_selection("a")
            newer = self.plans._source_inputs[("a", "query")]
        self.assertIs(self.plans._source_inputs[("a", "query")], newer)
        with self.assertRaisesRegex(RuntimeError, "failed"), self.plans.source_scope("d", "query"):
            self._source_selection("d")
            raise RuntimeError("failed")
        self.assertNotIn(("d", "query"), self.plans._source_inputs)

    def test_selection_cannot_escape_attempt_or_move_to_another_thread(self):
        self.metadata.return_value.binding.digest = "binding"
        values = dict(
            resolver=self.resolver,
            facts=self.facts,
            request="same pure request",
            configuration=SimpleNamespace(storage=object()),
        )
        with (
            self.plans.scope(),
            patch(
                "branespace.app.services.relevance.runtime.embedding_plans."
                "require_configuration_embedding_grant"
            ) as grant,
        ):
            resolution = self.resolve()
            selected = SimpleNamespace(
                target=self.target, binding=resolution.binding, authority_scope=object()
            )
            self.plans.retain_selection(values["request"], selected)
            self.assertIs(self.plans.resolve_selection(**values), selected)
            copied, results = copy_context(), []
            thread = Thread(
                target=lambda: results.append(copied.run(self.plans.resolve_selection, **values))
            )
            thread.start()
            thread.join(1)
            self.assertFalse(thread.is_alive())
            self.assertEqual(results, [None])
            grant.assert_called_once()
        self.assertIsNone(copied.run(self.plans.resolve_selection, **values))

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

        owner = SimpleNamespace(
            _provider_planning_scope=self.plans.scope,
            _storage=SimpleNamespace(phase_scope=nullcontext),
        )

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


class ProjectionRankingScopeTests(unittest.TestCase):
    def setUp(self):
        from tests.unit.relevance.test_host_projection_jobs import _descriptor

        self.plans = ProjectionEmbeddingPlanBindings()
        self.descriptor = _descriptor()
        self.invoke = Mock(return_value=SimpleNamespace(ranking_descriptor=self.descriptor))
        scope = SimpleNamespace(_run_while_active=lambda work: work(), revoke=lambda: None)
        self.resolver = SimpleNamespace(
            _invoke_planner=self.invoke,
            _mounted_runtime=SimpleNamespace(open_operation_scope=lambda: scope),
        )
        self.facts = SimpleNamespace(planner=object())

    def describe(self, request):
        return self.plans.describe_ranking(
            resolver=self.resolver, facts=self.facts, request=request
        )

    def test_full_request_changes_replace_the_single_retained_result(self):
        with self.plans.scope():
            for request in ((1, "index-a"), (2, "index-a"), (2, "index-b"), (1, "index-a")):
                before = self.invoke.call_count
                self.assertEqual(self.describe(request), self.descriptor)
                self.assertEqual(self.describe(request), self.descriptor)
                self.assertEqual(self.invoke.call_count, before + 1)

    def test_ranking_cannot_leak_through_copied_context_or_an_exception(self):
        request = (1, "index-a")
        with self.assertRaisesRegex(RuntimeError, "fixture"), self.plans.scope():
            self.describe(request)
            copied = copy_context()
            results = []
            thread = Thread(target=lambda: results.append(copied.run(self.describe, request)))
            thread.start()
            thread.join(1)
            self.assertFalse(thread.is_alive())
            self.assertEqual(results, [self.descriptor])
            self.assertEqual(self.invoke.call_count, 2)
            self.describe(request)
            self.assertEqual(self.invoke.call_count, 2)
            raise RuntimeError("fixture")
        copied.run(self.describe, request)
        self.assertEqual(self.invoke.call_count, 3)
