"""Profile grants retain exact metadata without running callbacks under the writer."""

from __future__ import annotations

import asyncio
import json
import sqlite3
import tempfile
import unittest
from contextlib import closing, contextmanager
from dataclasses import asdict, replace
from pathlib import Path
from unittest.mock import patch

from branespace.app.services.agents.runs.sequential.memory.preparation import child_authority
from branespace.app.services.agents.sequential_presets import function_tool_grant_storage
from branespace.app.services.agents.sequential_presets.function_tool_authority import (
    FunctionToolAuthorityUnavailable,
    FunctionToolProfileAuthority,
)
from branespace.app.services.extensions.management.settings import (
    get_plugin_settings,
    replace_plugin_settings,
)
from branespace.app.services.extensions.runtime import (
    ModelProviderOptionsResolverReference,
    load_plugin_runtime_providers,
    mount_plugin_runtime,
)
from branespace.app.services.extensions.runtime.loading.lifetime import runtime_result_handoff
from branespace.app.services.governance.connections.lifecycle.commands import (
    create_connection,
    set_global_default_connection,
    update_connection,
)
from branespace.app.services.models.provider_options import queries
from branespace.data_layer.sqlite.database.manager import database_path
from branespace.kernel.domain.substrate.json_values import to_json_compatible
from branespace.kernel.services.permissions.scoped_grants import ScopedPermissionGrantService
from tests.integration.agents.function_tool_preparation.profiles import (
    test_grant_review_resources as review_fixture,
)
from tests.support.extensions.runtime_loading import mount_handoff
from tests.support.memory.operations import operation_plan_dependencies as memory_fixture
from tests.support.memory.operations.operation_plans import _provider_id
from tests.support.models import provider_options
from tests.support.plugins.lifecycle import install_enable_activate_plugin
from tests.support.substrate.home import sqlite_storage_provider


class FunctionToolGrantWriterScopeTests(unittest.TestCase):
    def setUp(self):
        self.network = patch("socket.getaddrinfo", side_effect=AssertionError("Unexpected network"))
        self.network.start()
        self.addCleanup(self.network.stop)
        self.fixture = review_fixture.FunctionToolGrantReviewResourceTests()
        self.fixture.addCleanup = self.addCleanup
        self.harness, self.service, self.request, _ = self.fixture.setup_review(memory=True)
        self.review = self.service.inspect(**self.request)

    def command(self):
        return self.fixture.authorize_command(self.request, self.review)

    @contextmanager
    def options_callback(self, before):
        original = queries._query_selected_model_provider_options

        def query(**values):
            callback = values.get("resolver_callable") or values["selected"].resolver.resolve

            def invoke(query, context):
                before()
                return callback(query, context)

            return original(**(values | {"resolver_callable": invoke}))

        with patch.object(queries, "_query_selected_model_provider_options", side_effect=query):
            yield

    @contextmanager
    def after_capture(self, mutate):
        original = FunctionToolProfileAuthority._mutate

        def mutated(authority, *args):
            restore = mutate(authority)
            try:
                return original(authority, *args)
            finally:
                if restore is not None:
                    restore()

        with patch.object(FunctionToolProfileAuthority, "_mutate", mutated):
            yield

    def assert_no_new_grants(self, before):
        self.assertFalse(
            any(
                event.event_type.startswith("kernel.permission.")
                for event in self.harness.events.list_events()[before:]
            )
        )
        self.fixture.assert_released(self.harness, memory=True)

    def change_memory_settings_back(self):
        plugin_id = self.harness.preset.document.memory_plugin_id
        original = get_plugin_settings(
            storage_provider=sqlite_storage_provider(self.harness.home),
            home=self.harness.home,
            plugin_id=plugin_id,
        ).snapshot
        settings = to_json_compatible(original.settings)
        changed = to_json_compatible(original.settings)
        changed["retention_target"]["model_id"] += "-changed"
        revision = original.revision
        for value in (changed, settings):
            replace_plugin_settings(
                storage_provider=sqlite_storage_provider(self.harness.home),
                home=self.harness.home,
                plugin_source_roots=(self.harness.root,),
                plugin_id=plugin_id,
                settings=value,
                expected_revision=revision,
                command_origin="local.cli",
                runtime_snapshot=self.harness.mounted.loading_result_for_host(
                    app_home=self.harness.home, source_roots=(self.harness.root,)
                ),
            )
            revision = get_plugin_settings(
                storage_provider=sqlite_storage_provider(self.harness.home),
                home=self.harness.home,
                plugin_id=plugin_id,
            ).snapshot.revision

    def test_metadata_callback_releases_writer_and_duplicate_revoke_need_no_callback(self):
        observations = []

        def contender():
            with closing(
                sqlite3.connect(database_path(self.harness.home), timeout=0, isolation_level=None)
            ) as connection:
                connection.execute("BEGIN IMMEDIATE")
                observations.append("writer available")
                connection.execute("ROLLBACK")

        command = self.command()
        before = len(self.harness.events.list_events())
        with self.options_callback(contender):
            self.service.authorize_all(**command)
        # Recall, Observe, and retained child authority each resolve embedding metadata.
        # Every callback must permit an independent immediate writer, with no waiting.
        self.assertEqual(observations, ["writer available"] * 3)
        self.assertEqual(
            [event.event_type for event in self.harness.events.list_events()[before:]],
            ["kernel.permission.scoped_granted"] * 4,
        )
        active = self.service.inspect(**self.request)
        retained = next(
            item for item in active.inspection.requirements if item.role == "memory_retention"
        )
        self.fixture.replace_profile(self.harness, display_name="Changed after review")
        with self.options_callback(lambda: self.fail("metadata callback for duplicate/revoke")):
            duplicate = self.service.authorize_all(**command)
            self.assertTrue(duplicate.duplicate)
            self.assertEqual(duplicate.grant_states, ())
            self.service.revoke(**self.fixture.revoke_command(self.request, active, retained))
        self.fixture.assert_released(self.harness, memory=True)

    def test_grant_proof_retains_transaction_revision_before_concurrent_reauthorization(self):
        original = function_tool_grant_storage.grant_writer
        changed, owners = [], []

        @contextmanager
        def acknowledge(*args):
            with original(*args) as phase:
                yield phase
            authority = owners[0]
            request = authority._requirements[0].request
            with (
                authority._storage_provider.session() as session,
                session.transaction() as scope,
            ):
                service = ScopedPermissionGrantService(
                    grants=session.scoped_permissions,
                    events=session.events,
                    transactions=session,
                )
                service.revoke_in_current_transaction(
                    scope=scope, **asdict(request.grant), actor_id="local.node.operator"
                )
                service.grant_many_in_current_transaction(
                    scope=scope, requests=(request,), actor_id="local.node.operator"
                )
                changed.append(
                    (
                        request.grant,
                        *session.scoped_permissions.get_current_with_event_revision(
                            **asdict(request.grant)
                        ),
                    )
                )

        with (
            self.after_capture(lambda authority: owners.append(authority)),
            patch(
                "branespace.app.services.agents.sequential_presets.function_tool_authority.grant_writer",
                acknowledge,
            ),
        ):
            result = self.service.authorize_all(**self.command())
        self.assertFalse(result.duplicate)
        self.assertEqual(len(result.grant_states), len(self.review.inspection.requirements))
        self.assertTrue(
            all(record.status.value == "active" for _, record, _ in result.grant_states)
        )
        self.assertEqual(len(changed), 1)
        original = next(item for item in result.grant_states if item[0] == changed[0][0])
        self.assertLess(original[2], changed[0][2])
        self.assertEqual(self.harness.requests(), [])

    def test_combined_review_expiry_after_write_rolls_back_grants(self):
        checks = []

        def current(*, storage_session):
            checks.append(True)
            if len(checks) == 2:
                raise FunctionToolAuthorityUnavailable("combined_review_expired")

        before = len(self.harness.events.list_events())
        with self.assertRaisesRegex(FunctionToolAuthorityUnavailable, "combined_review_expired"):
            self.service.authorize_all(**self.command(), require_review_current=current)
        self.assertEqual(len(checks), 2)
        self.assert_no_new_grants(before)

    def test_settings_change_back_during_metadata_prevents_publication(self):
        before = len(self.harness.events.list_events())
        with (
            self.options_callback(self.change_memory_settings_back),
            self.assertRaises(FunctionToolAuthorityUnavailable),
        ):
            self.service.authorize_all(**self.command())
        self.assert_no_new_grants(before)

    def test_settings_change_back_between_capture_and_writer_rejects_grants(self):
        before = len(self.harness.events.list_events())
        with (
            self.after_capture(lambda _: self.change_memory_settings_back()),
            self.assertRaises(FunctionToolAuthorityUnavailable),
        ):
            self.service.authorize_all(**self.command())
        self.assert_no_new_grants(before)

    def test_exact_runtime_replacements_after_capture_reject_without_callback(self):
        def mutation(authority, kind):
            owner = authority._memory_child_currentness
            runtime = owner.runtime
            provider_id = (
                owner.embedding.binding.provider_id
                if kind == "embedding_resolver"
                else owner.retention.provider.provider_id
            )
            attribute = {
                "retention_handler": "provider_handlers",
                "retention_authority": "model_inference_authorities",
                "retention_resolver_added": "model_provider_option_resolvers",
                "embedding_resolver": "model_provider_option_resolvers",
            }[kind]
            original = getattr(runtime, attribute)
            if kind == "retention_resolver_added":
                self.assertEqual(owner.retention_references[1], ())
                replacement = (
                    *original,
                    ModelProviderOptionsResolverReference(
                        provider_id=provider_id,
                        provider_plugin_id=owner.retention.provider.provider_plugin_id,
                        capability_name="model.infer",
                        resolver=lambda *_: self.fail("new resolver invoked"),
                    ),
                )
            else:
                replacement = tuple(
                    replace(item) if item.provider_id == provider_id else item for item in original
                )
            object.__setattr__(runtime, attribute, replacement)
            return lambda: object.__setattr__(runtime, attribute, original)

        for kind in (
            "retention_handler",
            "retention_authority",
            "retention_resolver_added",
            "embedding_resolver",
        ):
            with self.subTest(kind=kind):
                before = len(self.harness.events.list_events())
                with (
                    self.after_capture(lambda authority, kind=kind: mutation(authority, kind)),
                    self.assertRaises(FunctionToolAuthorityUnavailable),
                ):
                    self.service.authorize_all(**self.command())
                self.assert_no_new_grants(before)

    def test_runtime_replacement_during_metadata_rejects_capture(self):
        runtime = self.harness.mounted.loading_result_for_host(
            app_home=self.harness.home, source_roots=(self.harness.root,)
        )
        for attribute in ("provider_handlers", "model_inference_authorities"):
            with self.subTest(attribute=attribute):
                original = getattr(runtime, attribute)
                before = len(self.harness.events.list_events())

                def replace_references(attribute=attribute, original=original):
                    object.__setattr__(
                        runtime, attribute, tuple(replace(item) for item in original)
                    )

                try:
                    with (
                        self.options_callback(replace_references),
                        self.assertRaises(FunctionToolAuthorityUnavailable),
                    ):
                        self.service.authorize_all(**self.command())
                finally:
                    object.__setattr__(runtime, attribute, original)
                self.assert_no_new_grants(before)

    def test_post_grant_route_replacement_rolls_back_grants_and_idempotency(self):
        original = ScopedPermissionGrantService.grant_many_in_current_transaction
        authority_owner = []
        restore = []

        def capture(authority):
            authority_owner.append(authority._memory_child_currentness)

        def grant(service, **values):
            result = original(service, **values)
            owner = authority_owner[0]
            runtime, provider_id = owner.runtime, owner.retention.provider.provider_id
            previous = runtime.provider_handlers
            object.__setattr__(
                runtime,
                "provider_handlers",
                tuple(
                    replace(item) if item.provider_id == provider_id else item for item in previous
                ),
            )
            restore.append(lambda: object.__setattr__(runtime, "provider_handlers", previous))
            return result

        before = len(self.harness.events.list_events())
        command = self.command()
        try:
            with (
                self.after_capture(capture),
                patch.object(
                    ScopedPermissionGrantService, "grant_many_in_current_transaction", grant
                ),
                self.assertRaises(FunctionToolAuthorityUnavailable),
            ):
                self.service.authorize_all(**command)
        finally:
            for reset in restore:
                reset()
        self.assert_no_new_grants(before)
        self.service.authorize_all(**command)
        self.assertEqual(
            [event.event_type for event in self.harness.events.list_events()[before:]],
            ["kernel.permission.scoped_granted"] * 4,
        )

    def test_failed_authority_construction_closes_retained_tracker(self):
        closed = []
        original = child_authority._PreparedMemoryChildCurrentness.close

        def close(owner):
            closed.append(owner)
            original(owner)

        with (
            patch.object(child_authority._PreparedMemoryChildCurrentness, "close", close),
            patch.object(
                FunctionToolProfileAuthority, "_derive", side_effect=ValueError("failed authority")
            ),
            self.assertRaises(FunctionToolAuthorityUnavailable),
        ):
            self.service.authorize_all(**self.command())
        self.assertEqual(len(closed), 1)
        with self.assertRaises(child_authority.SequentialMemoryChildAuthorityUnavailable):
            closed[0].require_current(closed[0].authority)
        self.fixture.assert_released(self.harness, memory=True)


class MemoryChildConnectionCurrentnessTests(unittest.TestCase):
    def test_selected_child_connection_change_back_invalidates_retained_metadata(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        fixture, call_log = memory_fixture._build_dependency_fixture(
            root, with_retention_settings=True
        )
        self.enterContext(fixture.runtime)
        plugin_dir = fixture.source_root / "provider.options"
        plugin_dir.mkdir()
        (plugin_dir / "plugin.json").write_text(
            json.dumps(
                provider_options._provider_manifest(
                    capability_name="model.infer", include_owned_connection=True
                )
            )
        )
        (plugin_dir / "runtime.py").write_text(
            provider_options._provider_runtime_source(
                capability_name="model.infer",
                connection_type_id=provider_options.CONNECTION_TYPE_ID,
                provider_call_log_path=call_log,
                resolver_source="""
def resolve_options(query, context):
    context.require_bound_connection_settings()
    return _envelope([{"model_id": query.requested_model_id,
                       "availability": "available", "resolved_target": None}])
""",
            )
        )
        install_enable_activate_plugin(
            fixture.app_home, provider_options.PROVIDER_PLUGIN_ID, fixture.source_root
        )
        arguments = {
            "storage_provider": sqlite_storage_provider(fixture.app_home),
            "home": fixture.app_home,
            "plugin_source_roots": (fixture.source_root,),
            "command_origin": "local.cli",
        }
        connection = create_connection(
            **arguments,
            connection_type_id=provider_options.CONNECTION_TYPE_ID,
            display_name="Child metadata",
            settings=provider_options._expected_settings(),
            secret_refs={"api_key": "env:FIXTURE_API_KEY"},
        )
        set_global_default_connection(
            storage_provider=sqlite_storage_provider(fixture.app_home),
            home=fixture.app_home,
            connection_type_id=provider_options.CONNECTION_TYPE_ID,
            connection_id=connection.connection_id,
            command_origin="local.cli",
        )
        runtime = load_plugin_runtime_providers(
            home=fixture.app_home, plugin_source_roots=(fixture.source_root,)
        )
        with runtime_result_handoff(runtime, owned=True):
            current = get_plugin_settings(
                storage_provider=sqlite_storage_provider(fixture.app_home),
                home=fixture.app_home,
                plugin_id=memory_fixture.PROVIDER_ONE_PLUGIN_ID,
            )
            settings = to_json_compatible(current.snapshot.settings)
            settings["retention_target"] = {
                "provider_id": provider_options.PROVIDER_ID,
                "model_id": "exact-retention-model",
            }
            replace_plugin_settings(
                **arguments,
                plugin_id=memory_fixture.PROVIDER_ONE_PLUGIN_ID,
                settings=settings,
                expected_revision=current.snapshot.revision,
                runtime_snapshot=runtime,
            )
            mounted = mount_plugin_runtime(
                home=fixture.app_home, source_roots=(fixture.source_root,), loading_result=runtime
            )
        with mount_handoff(mounted):
            self.addCleanup(lambda: asyncio.run(mounted.stop()))
        with patch("socket.getaddrinfo", side_effect=AssertionError("Unexpected network")):
            prepared = child_authority._prepare_sequential_memory_child_authority_currentness(
                preset_id="fixture.profile.child.connection",
                app_home=fixture.app_home,
                source_roots=(fixture.source_root,),
                runtime_snapshot=runtime,
                memory_plugin_id=memory_fixture.PROVIDER_ONE_PLUGIN_ID,
                memory_recall_provider_id=_provider_id(1, "recall"),
                memory_observe_provider_id=_provider_id(1, "observe"),
                memory_scope_id="fixture.memory.scope.v1",
            )
        self.addCleanup(prepared.close)
        prepared.require_current(prepared.authority)
        original_cursor = prepared.cursor
        settings = provider_options._expected_settings()
        for endpoint in ("https://changed.invalid/v1", settings["endpoint"]):
            update_connection(
                **arguments,
                connection_id=connection.connection_id,
                display_name="Child metadata",
                settings=settings | {"endpoint": endpoint},
                secret_refs={"api_key": "env:FIXTURE_API_KEY"},
            )
        with self.assertRaises(child_authority.SequentialMemoryChildAuthorityUnavailable):
            prepared.require_current(prepared.authority)
        self.assertIs(prepared.cursor, original_cursor)
        self.assertFalse(call_log.exists())


if __name__ == "__main__":
    unittest.main()
