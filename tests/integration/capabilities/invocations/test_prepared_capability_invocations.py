from __future__ import annotations

import tempfile
import unittest
from contextlib import ExitStack
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

from branespace.app.services.extensions.runtime import load_plugin_runtime_providers
from branespace.app.services.governance.capabilities.invocations import (
    invoke_prepared_capability_provider,
    prepare_capability_provider_invocation,
)
from branespace.app.services.governance.permissions.commands import (
    grant_permission,
    revoke_permission,
)
from branespace.kernel.domain.governance.commands import LOCAL_CLI_COMMAND_ORIGIN
from tests.support.capabilities.admission import (
    CALLER_PLUGIN_ID,
    CAPABILITY_NAME,
    PLUGIN_SOURCE_ROOT,
    PROVIDER_PLUGIN_ID,
)
from tests.support.capabilities.invocation import (
    CAPTURING_CALLER_PLUGIN_ID,
    CAPTURING_CAPABILITY_NAME,
    CAPTURING_PROVIDER_PLUGIN_ID,
    write_capturing_caller_fixture,
    write_capturing_provider_fixture,
)
from tests.support.plugins.lifecycle import install_enable_activate_plugin
from tests.support.substrate.home import (
    initialized_home,
    pinned_sqlite_provider,
    sqlite_storage_provider,
)


class PreparedCapabilityInvocationTests(unittest.TestCase):
    def test_prepared_invocation_does_not_call_provider_until_invoked(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home = initialized_home(root)
            plugin_source_root = root / "plugins"
            write_capturing_provider_fixture(plugin_source_root)
            write_capturing_caller_fixture(plugin_source_root)
            install_enable_activate_plugin(
                app_home,
                CAPTURING_PROVIDER_PLUGIN_ID,
                plugin_source_root,
            )
            install_enable_activate_plugin(
                app_home,
                CAPTURING_CALLER_PLUGIN_ID,
                plugin_source_root,
            )
            call_log_path = root / "provider-calls.log"

            prepared = prepare_capability_provider_invocation(
                storage_provider=pinned_sqlite_provider(app_home),
                home=app_home,
                caller_plugin_id=CAPTURING_CALLER_PLUGIN_ID,
                capability_name=CAPTURING_CAPABILITY_NAME,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                payload={
                    "call_log_path": str(call_log_path),
                    "nested": {"items": [1]},
                },
                plugin_source_roots=(plugin_source_root,),
            )

            self.assertEqual(prepared.preparation.preparation_state, "ready")
            self.assertIsNotNone(prepared.request_envelope)
            self.assertIsNone(prepared.response_envelope)
            self.assertFalse(call_log_path.exists())

            invoked = invoke_prepared_capability_provider(prepared)

            self.assertEqual(invoked.invocation_state, "succeeded")
            self.assertIsNotNone(invoked.response_envelope)
            self.assertEqual(invoked.response_envelope.data["nested_items"], [1])
            self.assertEqual(call_log_path.read_text(encoding="utf-8"), "called\n")

    def test_prepared_invocation_uses_one_supplied_runtime_generation(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir, ExitStack() as resources:
            root = Path(tmpdir)
            app_home = initialized_home(root)
            plugin_source_root = root / "plugins"
            write_capturing_provider_fixture(plugin_source_root)
            write_capturing_caller_fixture(plugin_source_root)
            install_enable_activate_plugin(
                app_home,
                CAPTURING_PROVIDER_PLUGIN_ID,
                plugin_source_root,
            )
            install_enable_activate_plugin(
                app_home,
                CAPTURING_CALLER_PLUGIN_ID,
                plugin_source_root,
            )
            runtime_generation = resources.enter_context(
                load_plugin_runtime_providers(
                    home=app_home,
                    plugin_source_roots=(plugin_source_root,),
                )
            )
            call_log_path = root / "provider-calls.log"
            prepared = prepare_capability_provider_invocation(
                storage_provider=sqlite_storage_provider(app_home),
                home=app_home,
                caller_plugin_id=CAPTURING_CALLER_PLUGIN_ID,
                capability_name=CAPTURING_CAPABILITY_NAME,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                payload={
                    "call_log_path": str(call_log_path),
                    "nested": {"items": [1]},
                },
                plugin_source_roots=(plugin_source_root,),
                runtime_loading_result=runtime_generation,
            )

            with patch(
                "branespace.app.services.governance.capabilities.invocations.queries."
                "load_plugin_runtime_providers",
                side_effect=AssertionError("prepared invocation reloaded the runtime"),
            ):
                invoked = invoke_prepared_capability_provider(prepared)

            self.assertIs(prepared.runtime_loading_result, runtime_generation)
            self.assertEqual(invoked.invocation_state, "succeeded")
            self.assertEqual(call_log_path.read_text(encoding="utf-8"), "called\n")

    def test_prepared_invocation_revalidates_permission_before_provider_call(self) -> None:
        self._assert_permission_revalidation()

    def test_supplied_runtime_distinct_owner_rechecks_revocation_in_same_history(self):
        self._assert_permission_revalidation(supplied_runtime=True)

    def _assert_permission_revalidation(self, *, supplied_runtime=False):
        with tempfile.TemporaryDirectory() as tmpdir, ExitStack() as resources:
            root = Path(tmpdir)
            app_home = initialized_home(root)
            plugin_source_root = root / "plugins"
            write_capturing_provider_fixture(plugin_source_root, risk_class="high")
            write_capturing_caller_fixture(plugin_source_root)
            install_enable_activate_plugin(
                app_home,
                CAPTURING_PROVIDER_PLUGIN_ID,
                plugin_source_root,
            )
            install_enable_activate_plugin(
                app_home,
                CAPTURING_CALLER_PLUGIN_ID,
                plugin_source_root,
            )
            grant_permission(
                home=app_home,
                caller_plugin_id=CAPTURING_CALLER_PLUGIN_ID,
                capability_name=CAPTURING_CAPABILITY_NAME,
                risk_class="high",
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            )
            call_log_path = root / "provider-calls.log"
            selected = (
                sqlite_storage_provider(app_home)
                if supplied_runtime
                else pinned_sqlite_provider(app_home)
            )
            runtime_generation = None
            if supplied_runtime:
                runtime_generation = resources.enter_context(
                    load_plugin_runtime_providers(
                        home=app_home,
                        plugin_source_roots=(plugin_source_root,),
                    )
                )
                publication = runtime_generation._publication_metadata
                self.assertIsNot(selected, publication.storage_provider)
                with selected.session(readonly=True) as session, session.read_snapshot():
                    self.assertEqual(session.history.current(), publication.history)

            prepared = prepare_capability_provider_invocation(
                storage_provider=selected,
                home=app_home,
                caller_plugin_id=CAPTURING_CALLER_PLUGIN_ID,
                capability_name=CAPTURING_CAPABILITY_NAME,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                payload={
                    "call_log_path": str(call_log_path),
                    "nested": {"items": [1]},
                },
                plugin_source_roots=(plugin_source_root,),
                runtime_loading_result=runtime_generation,
            )

            self.assertEqual(prepared.preparation.preparation_state, "ready")
            revoke_permission(
                home=app_home,
                caller_plugin_id=CAPTURING_CALLER_PLUGIN_ID,
                capability_name=CAPTURING_CAPABILITY_NAME,
                risk_class="high",
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            )

            invoked = invoke_prepared_capability_provider(prepared)

            self.assertEqual(invoked.invocation_state, "admission_denied")
            self.assertIsNone(invoked.response_envelope)
            self.assertFalse(call_log_path.exists())

    def test_ready_preparation_with_missing_mounted_handler_revalidates_handler_missing(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(Path(tmpdir))
            install_enable_activate_plugin(app_home, PROVIDER_PLUGIN_ID)
            install_enable_activate_plugin(app_home, CALLER_PLUGIN_ID)

            prepared = prepare_capability_provider_invocation(
                storage_provider=pinned_sqlite_provider(app_home),
                home=app_home,
                caller_plugin_id=CALLER_PLUGIN_ID,
                capability_name=CAPABILITY_NAME,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                payload={},
                plugin_source_roots=(PLUGIN_SOURCE_ROOT,),
            )
            self.assertEqual(prepared.preparation.preparation_state, "ready")
            runtime_generation = prepared.runtime_loading_result
            self.assertIsNotNone(runtime_generation)
            runtime_without_handlers = replace(runtime_generation, provider_handlers=())

            result = invoke_prepared_capability_provider(
                replace(
                    prepared,
                    runtime_loading_result=runtime_without_handlers,
                )
            )

            self.assertEqual(result.invocation_state, "handler_missing")
            self.assertEqual(
                result.invocation_reason,
                "selected provider has no registered handler.",
            )
            self.assertIsNone(result.request_envelope)
            self.assertIsNone(result.response_envelope)
