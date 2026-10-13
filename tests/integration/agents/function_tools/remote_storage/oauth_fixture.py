"""Selected OAuth ceremony, Profile and gateway; synthetic issuer/Run/consent."""

import asyncio
import json
import shutil
from contextlib import contextmanager
from dataclasses import replace
from uuid import uuid4

from branespace.app.services.agents.tools.authority.admission import FunctionToolLeafScope
from branespace.app.services.agents.tools.preparation.options import FunctionToolOptionsCatalog
from branespace.app.services.agents.tools.preparation.profile import prepare_function_tool_profile
from branespace.app.services.extensions.management.lifecycle.commands import (
    activate_plugin,
    enable_plugin,
    install_plugin,
)
from tests.integration.agents.function_tool_preparation.profiles import test_preparation
from tests.integration.agents.function_tool_preparation.storage import fixture as profiles
from tests.integration.agents.function_tools.remote_storage.fixture import RemoteExecutionFixture
from tests.integration.extensions.authorization.catalog.test_selected_oauth_catalog import (
    SelectedOAuthCatalogContract,
)
from tests.integration.extensions.authorization.registration_storage.selection_fixture import (
    SelectionFixture,
)
from tests.integration.extensions.authorization.registration_storage.test_callback_recovery import (
    CallbackRecoveryFixture,
)
from tests.support.extensions.mcp_gateway import fault_server, reply, tool
from tests.support.plugins.catalog import conformance_plugin_directory
from tools.repository.repository_paths import REPOSITORY_ROOT

TOKEN = "synthetic-selected-catalog-access"


class OAuthToolFixture(CallbackRecoveryFixture, RemoteExecutionFixture):
    authorized = SelectedOAuthCatalogContract.authorized
    new_authority = SelectedOAuthCatalogContract.new_authority
    discover = SelectedOAuthCatalogContract.discover
    authorization_journal = SelectedOAuthCatalogContract.journal

    def arrange(self):
        SelectionFixture.arrange(self)
        asyncio.run(self.mounted.stop())
        case = test_preparation.FunctionToolProfilePreparationTests()
        self.addCleanup(case.doCleanups)
        source = self.model_fixture = case.harness(native=False)
        asyncio.run(source.mounted.stop())
        activated = tuple(
            reversed(
                tuple(
                    dict.fromkeys(
                        e.payload["plugin_id"]
                        for e in reversed(source.events.list_events())
                        if e.event_type == profiles.PLUGIN_ACTIVATION_SUCCEEDED_EVENT_TYPE
                    )
                )
            )
        )
        # Reuse inert fixture packages; all authority is created again through
        # this provider. Its temporary source database is never a Core fallback.
        for directory in source.root.iterdir():
            if directory.is_dir() and not (self.root / directory.name).exists():
                shutil.copytree(directory, self.root / directory.name)
        for name in ("core.tools", "provider.mcp", "core.remote_tool_catalog_caller"):
            target = self.root / name
            if not target.exists():
                original = (
                    conformance_plugin_directory(name)
                    if name == "provider.mcp"
                    else REPOSITORY_ROOT / "plugins" / name
                )
                shutil.copytree(original, target)
        manifests = {json.loads(p.read_text())["id"]: p for p in self.root.glob("*/plugin.json")}
        extra = [
            json.loads((self.root / name / "plugin.json").read_text())["id"]
            for name in ("provider.mcp", "core.remote_tool_catalog_caller")
        ]
        for plugin_id in (*activated, *extra):
            if manifests[plugin_id].parent.name in {"core.connections", "integration.mcp"}:
                continue
            args = dict(
                home=self.home,
                plugin_source_roots=self.roots,
                storage_provider=self.provider,
                plugin_id=plugin_id,
                command_origin="local.cli",
            )
            install_plugin(**args)
            enable_plugin(**args)
            activation = activate_plugin(**args)
            self.assertTrue(activation.activated, activation.failure_code)
        self.document = source.document
        self.remount()

    def check_use(self):
        with self.reopen().session(readonly=True) as session, session.read_snapshot():
            self.authorization_journal(session)._require_resources_idle(
                self.authorization.pointer["binding_digest"]
            )

    @contextmanager
    def ready_profile(self, *, expires_in=3600):
        with self.authorized(allow_refresh=True, expires_in=expires_in):
            self.discovery = self.catalog
            self.generation = self.runtime
            with fault_server(
                self.http, lambda body, _: reply(body, {"tools": [tool("synthetic")]})
            ):
                result = self.discover()
            self.assertEqual(result.status, "observed", result)
            options = FunctionToolOptionsCatalog(
                home=self.home,
                plugin_source_roots=self.roots,
                mounted_runtime=self.mounted,
                remote_catalog=self.catalog,
            )
            self.addCleanup(options.close)
            snapshot = options.issue(
                **profiles.QUERY, remote_catalog_operation_ids=(result.operation_id,)
            )
            bindings = options.resolve(
                **profiles.QUERY,
                tool_options_snapshot_id=snapshot.tool_options_snapshot_id,
                binding_ids=[
                    o.binding_id for o in snapshot.options if o.source_class == "remote_mcp"
                ],
            )
            self.computer_reference = self.mounted.computer_resources.inspection_records(
                durable_quarantined_physical_resource_lock_ids=()
            )[0].descriptor.resource_reference
            selection = (
                self.mounted.computer_resources.resolve_current_selection_id_for_resource_reference(
                    resource_reference=self.computer_reference,
                    durable_quarantined_physical_resource_lock_ids=(),
                )
            )
            with self.provider.session() as storage:
                self.preset = (
                    profiles.preset_service(storage)
                    .create(
                        preset_id="preset_" + uuid4().hex,
                        document=replace(
                            self.document,
                            function_tool_bindings=bindings,
                            computer_selection_id=selection,
                        ),
                        timestamp=profiles.TIME,
                        **profiles.ORIGIN,
                    )
                    .record
                )
            self.profile = prepare_function_tool_profile(
                **self.arguments(), remote_catalog=self.catalog
            )
            self.bindings = self.profile.record.document.function_tool_bindings
            yield

    @contextmanager
    def ready_tool(self, *, expires_in=3600, prepare_execution=True):
        with self.ready_profile(expires_in=expires_in):
            self.outer = self.profile.bind_memory_disabled(computer=self.prepare_computer())
            self.arrange_runtime()
            self.leaves = tuple(
                FunctionToolLeafScope(item.authority_scope.schema_id, item.authority_scope.payload)
                for item in self.profile.remote_tools
            )
            self.gate = self.new_gate()
            self.addCleanup(self.gate.close)
            if prepare_execution:
                self.prepare_execution()
            yield
