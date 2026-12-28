"""Profile grants retain exact metadata without running callbacks under the writer."""

from __future__ import annotations

import unittest
from contextlib import contextmanager
from dataclasses import asdict
from unittest.mock import patch

from branespace.app.services.agents.sequential_presets import function_tool_grant_storage
from branespace.app.services.agents.sequential_presets.function_tool_authority import (
    FunctionToolAuthorityUnavailable,
    FunctionToolProfileAuthority,
)
from branespace.app.services.extensions.management.settings import (
    get_plugin_settings,
    replace_plugin_settings,
)
from branespace.app.services.models.provider_options import queries
from branespace.kernel.domain.substrate.json_values import to_json_compatible
from branespace.kernel.services.permissions.scoped_grants import ScopedPermissionGrantService
from tests.integration.agents.function_tool_preparation.profiles import (
    test_grant_review_resources as review_fixture,
)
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

    def test_settings_change_back_during_metadata_prevents_publication(self):
        before = len(self.harness.events.list_events())
        with (
            self.options_callback(self.change_memory_settings_back),
            self.assertRaises(FunctionToolAuthorityUnavailable),
        ):
            self.service.authorize_all(**self.command())
        self.assert_no_new_grants(before)


if __name__ == "__main__":
    unittest.main()
