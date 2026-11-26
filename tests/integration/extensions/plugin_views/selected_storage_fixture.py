"""Real installed view plugins and HTTP composition over a supplied Core store."""

import asyncio

from fastapi.testclient import TestClient

from branespace.app.server.features.extensions.plugin_views.composition import AppPluginViewEndpoint
from branespace.app.server.features.governance.capabilities import composition as capabilities
from branespace.app.services.extensions.management.lifecycle.commands import activate_plugin
from branespace.app.services.extensions.management.lifecycle.record_preparation import (
    prepare_record_schema_under_maintenance,
)
from branespace.app.services.extensions.runtime import (
    load_plugin_runtime_providers,
    mount_plugin_runtime,
)
from branespace.bootstrap.storage.runtime import personal_storage_maintenance
from branespace.kernel.domain.substrate.status import KernelStatus, StatusCheck, StatusState
from branespace.kernel.services.extensions.plugins.activation import (
    ACTIVATION_RECORD_SCHEMA_REQUIRED,
)
from branespace.surfaces.http.application.asgi import create_asgi_app
from branespace.surfaces.http.application.services import HttpServices
from tests.integration.agents.function_tool_preparation.storage.fixture import drop_native_namespace
from tests.integration.extensions.plugin_views import test_plugin_view_operations as original
from tests.integration.substrate.persistence import test_conversation_storage as persistence
from tests.integration.substrate.persistence import test_runtime_storage as runtime_storage
from tests.support.http.fakes import FakeAuthorityVerifier, StaticStatusService


class SelectedViewFixture:
    request = original.PluginViewOperationTests.request
    invoke = original.PluginViewOperationTests.invoke
    calls = original.PluginViewOperationTests.calls
    activate = runtime_storage.RuntimeStorageContract.activate

    def sqlite_setup(self):
        runtime_storage.SQLiteRuntimeStorageTests.setUp(self)
        self.provider = runtime_storage.SQLiteRuntimeStorageTests.reopen(self)
        self.activate = self.activate_sqlite
        self.arrange()

    def activate_sqlite(self, plugin_id, roots):
        result = runtime_storage.RuntimeStorageContract.activate(self, plugin_id, roots)
        if result.failure_code != ACTIVATION_RECORD_SCHEMA_REQUIRED:
            return result
        with personal_storage_maintenance(self.home.resolve()) as custody:
            prepare_record_schema_under_maintenance(
                home=self.home,
                plugin_id=plugin_id,
                plugin_source_roots=roots,
                custody=custody,
            )
        return activate_plugin(
            home=self.home,
            plugin_id=plugin_id,
            plugin_source_roots=roots,
            command_origin="local.cli",
            storage_provider=self.provider,
        )

    def postgres_setup(self):
        persistence.PostgreSQLConversationStorageTests.setUp(self)
        self.addCleanup(drop_native_namespace, self.destination)
        self.arrange()

    def arrange(self):
        self.sources = self.home / "plugins"
        for plugin_id, capability, bridge in (
            ("example.calendar", "calendar.shift", 2),
            ("example.game", "game.move", 3),
        ):
            original._write_operation_plugin(
                self.sources, plugin_id, capability, bridge_version=bridge
            )
            activated = self.activate(plugin_id, (self.sources,))
            self.assertTrue(activated.activated, activated.failure_detail)
        generation = load_plugin_runtime_providers(
            home=self.home, plugin_source_roots=(self.sources,), storage_provider=self.provider
        )
        self.runtime = mount_plugin_runtime(
            home=self.home, source_roots=(self.sources,), loading_result=generation
        )
        asyncio.run(self.runtime.start())
        self.addCleanup(lambda: asyncio.run(self.runtime.stop()))
        self.endpoint = AppPluginViewEndpoint(
            app_home=self.home,
            plugin_source_roots=(self.sources,),
            mounted_runtime=self.runtime,
            storage_provider=self.provider,
        )
        values = dict(
            app_home=self.home,
            plugin_source_roots=(self.sources,),
            runtime_loading_result=self.runtime,
            storage_provider=self.provider,
        )
        self.command = capabilities.AppCapabilityInvocationCommand(**values)
        self.services = HttpServices(
            status_service=StaticStatusService(
                KernelStatus(
                    checks=(StatusCheck(name="database", state=StatusState.PASS, detail="ok"),)
                )
            ),
            local_http_command_authority_verifier=FakeAuthorityVerifier(allowed=True),
            plugin_view_endpoint=self.endpoint,
            capability_invocation_command=self.command,
            local_http_capability_invocation_preflight_reader=(
                capabilities.AppLocalHttpCapabilityInvocationPreflightReader(**values)
            ),
            capability_invocation_trace_reader=capabilities.AppCapabilityInvocationTraceReader(
                app_home=self.home, storage_provider=self.provider
            ),
        )
        self.client = TestClient(create_asgi_app(services=self.services))
        self.addCleanup(self.client.close)
        self.views = []
