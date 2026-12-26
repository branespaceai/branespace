"""Actual mounted fixture plugins, selected tool choices and saved Profile.

The existing SQLite fixture only supplies disposable plugin source files and
user intent. Activation, tool selection and Profile persistence below happen
again through the selected provider; no authority/database rows are copied.
"""

import asyncio
import json
from dataclasses import replace
from uuid import uuid4

from branespace.app.services.agents.tools.preparation.options import FunctionToolOptionsCatalog
from branespace.app.services.agents.tools.preparation.profile import prepare_function_tool_profile
from branespace.app.services.extensions.management.lifecycle.commands import (
    activate_plugin,
    enable_plugin,
    install_plugin,
)
from branespace.app.services.extensions.runtime import (
    load_plugin_runtime_providers,
    mount_plugin_runtime,
)
from branespace.app.services.governance.connections.lifecycle import commands as connections
from branespace.bootstrap.home.paths import ensure_home
from branespace.kernel.domain.extensions.plugin_settings import (
    PluginSettingsSchemaArtifact,
    validate_plugin_settings_document,
)
from branespace.kernel.domain.extensions.plugins import PLUGIN_ACTIVATION_SUCCEEDED_EVENT_TYPE
from branespace.kernel.services.composition_presets.sequential_agent_run import (
    SequentialAgentRunCompositionPresetService,
)
from branespace.kernel.services.extensions.plugin_settings.service import PluginSettingsService
from tests.integration.agents.function_tool_preparation.profiles import test_preparation
from tests.integration.agents.function_tools.profiles.test_saved_presets import ORIGIN, TIME
from tests.integration.agents.function_tools.profiles.test_tool_options import MODEL_PLUGIN, QUERY

CONNECTION_TYPE = MODEL_PLUGIN + ".connection.fixture"


def drop_native_namespace(destination):
    """Remove only this test's independently allocated namespace after readers close."""
    from psycopg import sql

    from branespace.data_layer.postgresql.database.connection import open_connection

    with open_connection(destination, namespace_required=False) as connection:
        connection.execute(
            sql.SQL("DROP SCHEMA {} CASCADE").format(sql.Identifier(destination.namespace))
        )


def arrange(test):
    case = test_preparation.FunctionToolProfilePreparationTests()
    case.addCleanup = test.addCleanup
    test.source = source = case.harness(native=False)
    test.home = ensure_home(test.home).resolve()
    test.root = source.root
    # A fixture may replace an agent after adding dependencies. Its latest
    # successful activation gives the order for recreating that configuration.
    activated = tuple(
        reversed(
            tuple(
                dict.fromkeys(
                    event.payload["plugin_id"]
                    for event in reversed(source.events.list_events())
                    if event.event_type == PLUGIN_ACTIVATION_SUCCEEDED_EVENT_TYPE
                )
            )
        )
    )
    asyncio.run(source.mounted.stop())
    if getattr(test, "connection_model", False):
        declare_model_connection(test.root)
    for plugin_id in activated:
        arguments = dict(
            home=test.home,
            plugin_id=plugin_id,
            command_origin="local.cli",
            storage_provider=test.provider,
        )
        install_plugin(plugin_source_roots=(test.root,), **arguments)
        enable_plugin(**arguments)
        activation = activate_plugin(plugin_source_roots=(test.root,), **arguments)
        if activation.failure_code == "activation_record_schema_preparation_required":
            test.prepare_fixture_record_schema(plugin_id)
            activation = activate_plugin(plugin_source_roots=(test.root,), **arguments)
        test.assertTrue(activation.activated, activation.failure_code)
    if getattr(test, "connection_model", False):
        test.connection = connections.create_connection(
            home=test.home,
            plugin_source_roots=(test.root,),
            connection_type_id=CONNECTION_TYPE,
            display_name="Selected fixture connection",
            settings={},
            secret_refs={},
            command_origin="local.cli",
            storage_provider=test.provider,
        )
        connections.set_global_default_connection(
            home=test.home,
            connection_type_id=CONNECTION_TYPE,
            connection_id=test.connection.connection_id,
            command_origin="local.cli",
            storage_provider=test.provider,
        )
    test.mount()
    catalog = test.catalog()
    snapshot = catalog.issue(**QUERY)
    bindings = catalog.resolve(
        tool_options_snapshot_id=snapshot.tool_options_snapshot_id,
        binding_ids=[snapshot.options[0].binding_id],
        **QUERY,
    )
    resources = test.mounted.computer_resources.inspection_records(
        durable_quarantined_physical_resource_lock_ids=()
    )
    test.assertEqual(len(resources), 1)
    selection = test.mounted.computer_resources.resolve_current_selection_id_for_resource_reference(
        resource_reference=resources[0].descriptor.resource_reference,
        durable_quarantined_physical_resource_lock_ids=(),
    )
    test.document = replace(
        source.document, function_tool_bindings=bindings, computer_selection_id=selection
    )
    with test.provider.session() as session:
        test.preset = (
            preset_service(session)
            .create(
                preset_id="preset_" + uuid4().hex,
                document=test.document,
                timestamp=TIME,
                **ORIGIN,
            )
            .record
        )


def declare_model_connection(root):
    manifest_path = root / MODEL_PLUGIN / "plugin.json"
    manifest = json.loads(manifest_path.read_text())
    manifest["connection_types"] = [
        {
            "id": CONNECTION_TYPE,
            "display_name": "Selected model fixture",
            "aliases": [],
            "settings_schema": {
                "type": "object",
                "properties": {},
                "required": [],
                "additionalProperties": False,
            },
            "secret_requirements": {},
            "advertised_roles": ["model.infer"],
            "default_recommended": True,
        }
    ]
    manifest_path.write_text(json.dumps(manifest))
    runtime = manifest_path.parent / "runtime.py"
    runtime.write_text(
        runtime.read_text().replace(
            "connection_type_id=None", f"connection_type_id={CONNECTION_TYPE!r}"
        )
    )


def preset_service(session):
    return SequentialAgentRunCompositionPresetService(
        presets=session.agent_profile_presets,
        revision_use=session.sequential_revision_use,
        events=session.events,
        transactions=session,
    )


def replace_settings(test, activation):
    schema = {"type": "object", "properties": {}, "required": [], "additionalProperties": False}
    artifact = PluginSettingsSchemaArtifact(
        plugin_id=activation.plugin_id,
        plugin_version=activation.version,
        manifest_digest=activation.manifest_digest,
        schema=schema,
    )
    with test.reopen().session() as session:
        previous = session.settings.get(plugin_id=activation.plugin_id)
        return PluginSettingsService(
            settings=session.settings, events=session.events, transactions=session
        ).replace(
            schema_artifact=artifact,
            document=validate_plugin_settings_document(settings={}, schema=schema),
            expected_revision=previous.revision if previous else None,
            actor_id="fixture-settings-user",
            current_schema_artifact=lambda: artifact,
        )


class ProfileFixture:
    def content_store_type(self, provider=None):
        with (self.provider if provider is None else provider).session(readonly=True) as session:
            return type(session.structured_content)

    def mount(self):
        self.generation = load_plugin_runtime_providers(
            home=self.home, plugin_source_roots=(self.root,), storage_provider=self.provider
        )
        self.mounted = mount_plugin_runtime(
            home=self.home, source_roots=(self.root,), loading_result=self.generation
        )
        self.addCleanup(lambda mounted=self.mounted: asyncio.run(mounted.stop()))

    def catalog(self):
        result = FunctionToolOptionsCatalog(
            home=self.home, plugin_source_roots=(self.root,), mounted_runtime=self.mounted
        )
        self.addCleanup(result.close)
        return result

    def arguments(self):
        return dict(
            home=self.home,
            plugin_source_roots=(self.root,),
            mounted_runtime=self.mounted,
            preset_id=self.preset.preset_id,
            expected_revision=self.preset.revision,
        )

    def prepare(self):
        return prepare_function_tool_profile(**self.arguments())

    def events(self):
        with self.reopen().session(readonly=True) as session, session.read_snapshot():
            return session.events.list_events()
