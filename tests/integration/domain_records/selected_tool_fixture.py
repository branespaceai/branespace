"""Installed CRM tools and an actual worker against the selected Core store."""

import asyncio
import json
import tempfile
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

from branespace.app.services.agents.runs.function_tools.execution.host_session import (
    FunctionToolWorkerHostSession,
)
from branespace.app.services.agents.sessions.runtime.function_tool_execution import (
    execute_function_tool_cli_turn,
)
from branespace.app.services.extensions.domain_records.authority import CoreLocalRecordStorage
from branespace.app.services.extensions.domain_records.catalog import (
    list_activated_domain_record_types,
)
from branespace.app.services.extensions.domain_records.queries import (
    query_domain_records,
    read_domain_record,
)
from branespace.app.services.extensions.domain_records.tool_service import (
    prepare_domain_record_service,
)
from branespace.app.services.governance.identity.local import initialize_local_identity_in_session
from tests.integration.agents.function_tool_approval.worker.test_remote_worker import FINAL
from tests.integration.agents.function_tool_preparation.storage import fixture
from tests.integration.agents.function_tools.profiles import test_business_plugin_dml as business
from tests.integration.agents.function_tools.profiles.test_saved_presets import ORIGIN, TIME
from tests.integration.agents.function_tools.profiles.test_tool_options import QUERY
from tests.integration.extensions.plugin_views.tool_result_fixture import ToolResultFixture
from tests.integration.models.context.agent_fixture import setup_context_worker


def setup_selected_native_records(test, native_fixture):
    from branespace.bootstrap.home.paths import ensure_home
    from tests.integration.agents.function_tool_preparation.storage.fixture import arrange

    test.native_records = native_fixture
    test.addCleanup(native_fixture.doCleanups)
    native_fixture.setUp()
    test.home = ensure_home(Path(test.enterContext(tempfile.TemporaryDirectory())))
    test.provider = test.reopen()
    arrange(test)


class SelectedRecordToolFixture(ToolResultFixture):
    # These tests execute public conversation turns, including their exact history source.
    def setup_worker(self, setup):
        # CRM schemas and several DML results must fit; this is not a compaction-budget test.
        return setup_context_worker(self, setup, expand_tool_result=False, context_limit=32768)

    def setup_records(self, setup):
        for name in ("crm.simple", "erp.simple"):
            self.assertTrue((business.SIBLINGS / name / "plugin.json").is_file())
        with patch.object(
            business.fixture.FunctionToolOptionsTests, "setUp", business.business_setup
        ):
            self.setup_worker(setup)
        with self.provider.session() as session, session.transaction() as scope:
            initialize_local_identity_in_session(session, scope=scope)
        catalog = self.catalog()
        options = catalog.issue(**QUERY)
        choices = [item.binding_id for item in options.options if item.public_name == "crm_dml"]
        self.assertEqual(len(choices), 1, [item.public_name for item in options.options])
        bindings = catalog.resolve(
            tool_options_snapshot_id=options.tool_options_snapshot_id,
            binding_ids=choices,
            **QUERY,
        )
        self.document = replace(self.document, function_tool_bindings=bindings)
        with self.provider.session() as session:
            self.preset = (
                fixture.preset_service(session)
                .replace(
                    preset_id=self.preset.preset_id,
                    expected_revision=self.preset.revision,
                    document=self.document,
                    timestamp=TIME,
                    **ORIGIN,
                )
                .record
            )
        (self.binding,) = self.preset.document.function_tool_bindings.bindings
        self.assertEqual(self.binding.payload["public_name"], "crm_dml")
        self.records = CoreLocalRecordStorage(self.home, provider=self.reopen())
        with self.records.snapshot() as session:
            self.record_type = next(
                record
                for record in list_activated_domain_record_types(
                    app_home=self.home, plugin_source_roots=(self.root,), storage_session=session
                )
                if record.declaration.record_type_id == "crm.contact.v2"
            )

    def capture_contact_report_history(self):
        captured = []

        def update():
            (record,) = self.read_contacts().records
            captured.append(record.record_id)
            return dict(
                operation="update",
                record_type_id="crm.contact.v2",
                record_id=record.record_id,
                expected_revision=1,
                document=insert_contact()["document"] | {"full_name": "Changed after report"},
            )

        def remove():
            return dict(
                operation="delete",
                record_type_id="crm.contact.v2",
                record_id=captured[0],
                expected_revision=2,
            )

        turn = self.run_statements(
            [
                insert_contact(),
                {
                    "operation": "report",
                    "title": "Captured contacts",
                    "query_description": "The original contact names",
                    "select": {
                        "record_type_id": "crm.contact.v2",
                        "limit": 5,
                        "where": {"field": "full_name", "op": "contains", "value": "Selected"},
                        "order_by": [{"field": "full_name", "direction": "asc"}],
                    },
                },
                update,
                remove,
            ]
        )
        return turn, captured

    def assert_native_archive_preserves_report(self, archive_api):
        from branespace.kernel.domain.extensions.domain_records import (
            domain_record_declaration_digest,
        )
        from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable

        turn, (contact_id,) = self.capture_contact_report_history()
        self.assertEqual(turn.state.value, "completed")
        request = self.record_type.schema_request
        declaration = next(
            item for item in request.declarations if item.record_type_id == "crm.query_report.v2"
        )
        arguments = self.record_arguments() | {
            "record_type_id": declaration.record_type_id,
            "declaration_digest": domain_record_declaration_digest(request.plugin_id, declaration),
        }
        (saved,) = query_domain_records(**arguments, limit=50, cursor=None).records
        original = read_domain_record(**arguments, record_id=saved.record_id)
        with self.records.snapshot() as session:
            source = session.record_fields.resolve_version(
                request=request, record_type_id="crm.contact.v2", record_id=contact_id, revision=1
            )
        self.assertEqual(original.document["rows"][0]["revision"], 1)
        self.assertEqual(self.read_contacts().records, ())
        asyncio.run(self.mounted.stop())

        native = self.native_records
        history = native.enroll()
        old_provider = native.provider(history)
        old_reader = CoreLocalRecordStorage(
            self.home, provider=old_provider, expected_history=history
        )
        arguments["storage"] = old_reader
        self.assertEqual(
            read_domain_record(**arguments, record_id=saved.record_id).document, original.document
        )
        namespace = native.bound_namespace(history)
        departed = namespace.drain()
        directory = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        archive = directory / "crm.archive"
        with (
            namespace.capture(expected_history=history, departed=departed) as lease,
            lease.snapshot() as snapshot,
        ):
            artifact = archive_api.export_core(snapshot, archive)
        self.assertTrue(
            any(name.lower().startswith("dr_") for name, _ in artifact.fingerprint.table_counts)
        )
        transition = replace(
            native.transition(history, departed),
            backup_digest=artifact.archive_digest,
            fingerprint_digest=artifact.fingerprint.digest,
            backup_event_id=artifact.fingerprint.event_id,
            backup_event_sequence=artifact.fingerprint.event_sequence,
        )
        with namespace.restoration(expected_history=history, departed=departed) as lease:
            with archive_api.prepare_replacement(
                lease,
                archive_path=archive,
                expected_archive_digest=artifact.archive_digest,
                expected_fingerprint=artifact.fingerprint,
            ) as prepared:
                self.assertEqual(prepared.replace(), artifact.fingerprint)
            with lease.transaction() as (_session, scope):
                restored = lease.publish_history(transition, scope=scope)
        namespace.finish_restoration(transition, restored)
        with (
            self.assertRaisesRegex(CoreStorageUnavailable, "history differs"),
            old_provider.session(),
        ):
            self.fail("The prior history reader admitted the replacement.")
        reader = CoreLocalRecordStorage(
            self.home, provider=native.provider(restored), expected_history=restored
        )
        arguments["storage"] = reader
        recovered = read_domain_record(**arguments, record_id=saved.record_id)
        self.assertEqual(recovered.document, original.document)
        self.assertEqual(recovered.record.record_id, saved.record_id)
        with reader.snapshot() as session:
            session.record_fields.require_prepared(request)
            self.assertEqual(
                session.record_fields.resolve_version(
                    request=request,
                    record_type_id="crm.contact.v2",
                    record_id=contact_id,
                    revision=1,
                ),
                source,
            )
            self.assertEqual(
                session.record_fields.read(
                    request=request, record_type_id="crm.contact.v2", version=source.key
                )["full_name"],
                recovered.document["rows"][0]["full_name"],
            )
        self.assertEqual(reader.principal, old_reader.principal)

    def prepare_fixture_record_schema(self, plugin_id):
        from branespace.app.runtime.plugins.sources import (
            discover_activation_manifest_candidates,
            discover_source_plugins,
        )
        from branespace.app.services.extensions.management.lifecycle.commands import (
            activation_runtime_artifact_phase_result,
        )
        from branespace.app.services.extensions.management.lifecycle.record_preparation import (
            prepare_record_schema_under_maintenance,
        )
        from branespace.bootstrap.storage.runtime import personal_storage_maintenance
        from branespace.kernel.domain.domain_records.storage import RecordSchemaRequest
        from branespace.kernel.services.extensions.plugins.activation import (
            activation_candidate_for,
            manifest_contract_digest,
        )

        native = getattr(self, "native_records", None)
        if native is None:
            with personal_storage_maintenance(self.home) as custody:
                prepare_record_schema_under_maintenance(
                    home=self.home,
                    plugin_id=plugin_id,
                    plugin_source_roots=(self.root,),
                    custody=custody,
                )
            return
        candidates = discover_activation_manifest_candidates(discover_source_plugins((self.root,)))
        manifest = activation_candidate_for(plugin_id, candidates).manifest
        phase = activation_runtime_artifact_phase_result(
            app_home=self.home,
            plugin_id=plugin_id,
            activation_candidates=candidates,
        )
        request = RecordSchemaRequest(
            plugin_id,
            manifest.version,
            manifest_contract_digest(manifest),
            None if phase is None else phase.runtime_artifact_revision,
            manifest.domain_record_types,
        )
        native.namespace.drain()
        with native.namespace.maintenance() as custody:
            custody.prepare_record_schema(request)

    def record_arguments(self, *, storage=None):
        return dict(
            app_home=self.home,
            plugin_source_roots=(self.root,),
            storage=self.records if storage is None else storage,
            declaring_plugin_id=self.record_type.declaring_plugin_id,
            record_type_id=self.record_type.declaration.record_type_id,
            declaration_digest=self.record_type.declaration_digest,
        )

    def read_contacts(self):
        return query_domain_records(**self.record_arguments(), limit=50, cursor=None)

    def read_contact(self, record_id):
        return read_domain_record(**self.record_arguments(), record_id=record_id)

    def prepare_record_service(self, *, provider=None):
        return prepare_domain_record_service(
            home=self.home,
            plugin_source_roots=(self.root,),
            mounted_runtime=self.mounted,
            provider_plugin_id=self.record_type.declaring_plugin_id,
            scope={
                "record_access": [
                    {
                        "record_type_id": "crm.contact.v2",
                        "operations": [
                            "describe",
                            "query",
                            "read",
                            "create",
                            "replace",
                            "tombstone",
                        ],
                    }
                ]
            },
            storage_provider=self.reopen() if provider is None else provider,
        )

    def tool_settlements(self):
        with self.reopen().session(readonly=True) as session, session.read_snapshot():
            return session.events.list_events_by_type(
                event_types=("kernel.agent_tool.invocation.settled",)
            )

    def run_statements(self, statements, *, decision=True):
        custody = self.consume()
        original = FunctionToolWorkerHostSession.invoke_bound_tool_model_inference
        self.displays, self.model_responses = [], []

        def model(host, **values):
            index = len(self.model_responses)
            if index < len(statements):
                statement = statements[index]
                if callable(statement):
                    statement = statement()
                response = {
                    "schema_version": 1,
                    "response_kind": "tool_proposal",
                    "proposal": {
                        "tool_alias": self.binding.definition.payload["tool_alias"],
                        "arguments_json": json.dumps({"statement_json": json.dumps(statement)}),
                    },
                }
            else:
                response = FINAL
            self.model_responses.append(response)
            self.source.control.write_text(json.dumps(response))
            return original(host, **values)

        with (
            patch.object(FunctionToolWorkerHostSession, "invoke_bound_tool_model_inference", model),
            self.terminal(decision),
        ):
            self.result_turn = execute_function_tool_cli_turn(custody)
        return self.result_turn


def insert_contact():
    return dict(
        operation="insert",
        record_type_id="crm.contact.v2",
        document={"full_name": "Selected private contact", "lifecycle_stage": "lead"},
    )


class GenericApplicationFixture:
    """Two unfamiliar declared apps using the unchanged public record SDK.

    Callers supply their retained selected provider and admitted schema-maintenance
    boundary. This fixture contains no engine selection or private database path.
    """

    PLUGINS = ("ai.fixture.spectrometry_a", "ai.fixture.spectrometry_b")
    SAMPLE = "fixture.spectrometry.sample.v1"
    OBSERVATION = "fixture.spectrometry.observation.v1"

    def __init__(self, test, *, home, provider, prepare_schema, collide_declarations=False):
        from branespace.app.runtime.plugins.sources import (
            discover_activation_manifest_candidates,
            discover_source_plugins,
        )
        from branespace.app.services.extensions.management.lifecycle.commands import (
            activate_plugin,
            activation_runtime_artifact_phase_result,
            enable_plugin,
            install_plugin,
        )
        from branespace.app.services.extensions.runtime.loading.runtime_loading import (
            load_plugin_runtime_providers,
        )
        from branespace.app.services.extensions.runtime.mounted.mount import mount_plugin_runtime
        from branespace.kernel.domain.domain_records.storage import RecordSchemaRequest
        from branespace.kernel.services.extensions.plugins.activation import (
            activation_candidate_for,
            manifest_contract_digest,
        )
        from tests.integration.domain_records.test_domain_record_commands import (
            _write_relational_plugin,
        )

        self.test, self.home, self.provider = test, home, provider
        self.roots = tuple(home / "generic-app-sources" / str(index) for index in range(2))
        for index, (plugin_id, root) in enumerate(zip(self.PLUGINS, self.roots, strict=True)):
            _write_relational_plugin(root)
            path = root / "catalog_item" / "plugin.json"
            manifest = json.loads(path.read_text())
            manifest = json.loads(
                json.dumps(manifest)
                .replace("example.account", f"spectrometry{index}.sample")
                .replace("example.contact", f"spectrometry{index}.observation")
            )
            manifest.update(
                id=plugin_id,
                name=f"Disposable Spectrometry {index}",
                entrypoints={"python": "spectrometer:register"},
                runtime_artifacts=["spectrometer.py"],
                settings_schema={
                    "type": "object",
                    "additionalProperties": False,
                    "properties": {
                        "precision": {"type": "integer", "minimum": 0},
                        "storage_mode": {"type": "string", "enum": ["local"]},
                    },
                    "required": ["storage_mode"],
                },
                domain_record_authority={
                    "selector_setting": "/storage_mode",
                    "default_mode": "local",
                    "modes": [{"id": "local", "kind": "core_local"}],
                },
            )
            for record, type_id in zip(
                manifest["domain_record_types"], (self.SAMPLE, self.OBSERVATION), strict=True
            ):
                record["record_type_id"] = (
                    type_id if collide_declarations else self.type_id(index, type_id)
                )
                record["record_schema_id"] = type_id.removesuffix(".v1") + ".schema.v1"
                properties = record["record_schema"]["properties"]
                properties["sample_label"] = properties.pop("name")
                record["record_schema"]["required"][0] = "sample_label"
                record["display"]["label_field"] = "/sample_label"
                record["semantic_fields"] = ["/sample_label"]
                properties.update(
                    signal={"type": "integer"},
                    enabled={"type": "boolean"},
                    bands={
                        "type": "array",
                        "items": {"type": "string", "maxLength": 24},
                        "maxItems": 4,
                    },
                )
                if "account_id" in properties:
                    properties["anchor_id"] = properties.pop("account_id")
                    record["record_schema"]["required"][1] = "anchor_id"
                    record["record_references"][0].update(
                        field="anchor_id",
                        target_record_type_id=(
                            self.SAMPLE
                            if collide_declarations
                            else self.type_id(index, self.SAMPLE)
                        ),
                    )
            path.write_text(json.dumps(manifest))
            (path.parent / "spectrometer.py").write_text("def register(context):\n    pass\n")
        test.assertEqual(discover_source_plugins(self.roots).errors, ())
        for plugin in self.PLUGINS:
            values = dict(
                home=home,
                plugin_source_roots=self.roots,
                plugin_id=plugin,
                command_origin="local.cli",
                storage_provider=provider,
            )
            install_plugin(**values)
            enable_plugin(**values)
            candidates = discover_activation_manifest_candidates(
                discover_source_plugins(self.roots)
            )
            manifest = activation_candidate_for(plugin, candidates).manifest
            phase = activation_runtime_artifact_phase_result(
                app_home=home, plugin_id=plugin, activation_candidates=candidates
            )
            prepare_schema(
                RecordSchemaRequest(
                    manifest.id,
                    manifest.version,
                    manifest_contract_digest(manifest),
                    phase.runtime_artifact_revision,
                    manifest.domain_record_types,
                )
            )
            result = activate_plugin(**values)
            if collide_declarations and plugin == self.PLUGINS[1]:
                test.assertFalse(result.activated)
                test.assertEqual(result.failure_code, "activation_declaration_identity_drift")
                return
            test.assertTrue(result.activated, result.failure_code)
        with provider.session() as session, session.transaction() as scope:
            initialize_local_identity_in_session(session, scope=scope)
        self.loading = load_plugin_runtime_providers(
            home=home, plugin_source_roots=self.roots, storage_provider=provider
        )
        self.mounted = mount_plugin_runtime(
            home=home, source_roots=self.roots, loading_result=self.loading
        )
        test.addCleanup(lambda: asyncio.run(self.mounted.stop()))
        self.prepared = tuple(
            prepare_domain_record_service(
                home=home,
                plugin_source_roots=self.roots,
                mounted_runtime=self.mounted,
                provider_plugin_id=plugin,
                scope={
                    "record_access": [
                        {
                            "record_type_id": self.type_id(index, record),
                            "operations": [
                                "describe",
                                "query",
                                "read",
                                "create",
                                "replace",
                                "tombstone",
                            ],
                        }
                        for record in (self.SAMPLE, self.OBSERVATION)
                    ]
                },
                storage_provider=provider,
            )
            for index, plugin in enumerate(self.PLUGINS)
        )
        self.settings_revisions = [None, None]

    @staticmethod
    def type_id(index, record):
        return record if index == 0 else record.replace("spectrometry.", "spectrometry_b.")

    def open(self, index, *, invocation=None):
        from uuid import uuid4

        from branespace.plugin_api.runtime.domain_records.service_v1 import DomainRecordServiceV1
        from tests.integration.domain_records.test_domain_record_tool_service import _Broker

        effects = []
        adapter = self.prepared[index].open(
            invocation_id=invocation or str(uuid4()),
            caller_plugin_id="fixture.public.consumer",
            actor_id="fixture.public.consumer",
            command_origin="agent.tool",
            require_current=lambda: None,
            on_effect=effects.append,
        )
        return adapter, DomainRecordServiceV1(_Broker(adapter)), effects

    @staticmethod
    def document(label):
        return {
            "sample_label": label,
            "signal": 125,
            "enabled": True,
            "bands": ["infrared", "visible"],
        }

    def replace_settings(self, index, value):
        from branespace.app.services.extensions.management.settings.commands import (
            replace_plugin_settings,
        )

        result = replace_plugin_settings(
            home=self.home,
            plugin_source_roots=self.roots,
            plugin_id=self.PLUGINS[index],
            settings={"precision": value, "storage_mode": "local"},
            expected_revision=self.settings_revisions[index],
            command_origin="local.cli",
            storage_provider=self.provider,
        )
        self.settings_revisions[index] = result.revision
        return result

    def historical(self, index, record_id, revision):
        prepared = self.prepared[index]
        record_type = self.type_id(index, self.SAMPLE)
        request = prepared._records[record_type].schema_request
        with prepared._storage.snapshot() as session:
            version = session.record_fields.resolve_version(
                request=request, record_type_id=record_type, record_id=record_id, revision=revision
            )
            return session.record_fields.read(
                request=request, record_type_id=record_type, version=version.key
            )

    def settings(self, index):
        with self.provider.session(readonly=True) as session:
            return session.settings.get(plugin_id=self.PLUGINS[index])

    def make_shared_private_owner_ambiguous(self):
        """Publish a competing canonical owner through the existing graph service."""
        from branespace.kernel.domain.governance.identity import (
            PRIVATE_SPACE_OWNERSHIP_RELATION_TYPE,
        )
        from branespace.kernel.domain.substrate.branes import (
            RelationParticipant,
            RelationTargetType,
        )
        from branespace.kernel.services.branes.service import BraneRegistryService

        with self.provider.session() as session, session.transaction() as scope:
            identity = session.local_identity.read()
            registry = BraneRegistryService(
                branes=session.branes,
                relations=session.relations,
                events=session.events,
                transactions=session,
            )
            registry.create_relation_in_current_transaction(
                scope=scope,
                relation_type=PRIVATE_SPACE_OWNERSHIP_RELATION_TYPE,
                participants=(
                    RelationParticipant(
                        "owner", RelationTargetType.BRANE, identity.principal_id, 1
                    ),
                    RelationParticipant(
                        "space", RelationTargetType.BRANE, identity.private_space_id, 2
                    ),
                ),
                actor_id="fixture.operator",
            )


def application_work_observer(apps, *, window):
    """Count real selected-service work, without claiming profile compiler coverage."""
    from collections import Counter
    from contextlib import ExitStack, contextmanager
    from functools import wraps
    from importlib import import_module

    from branespace.app.services.extensions.domain_records import tool_service
    from branespace.data_layer.common.transactions.fact_readers import FactComponents
    from tests.integration.relevance.performance.boundaries import BoundaryMeter

    @contextmanager
    def observe():
        counts = Counter()
        boundaries = BoundaryMeter(Path(__file__).resolve().parents[3], window)
        with apps.provider.session(readonly=True) as session:
            settings_type = type(session.settings)
        dialect = type(apps.provider).__module__.split(".")[2]
        identity = import_module(
            "branespace.data_layer."
            + dialect
            + (
                ".substrate.identity.current"
                if dialect == "sqlite"
                else ".governance.identity.current"
            )
        )
        reader = apps.provider.preparation_reader()
        try:
            preparation = import_module(type(reader).__module__)
        finally:
            reader.close()

        def counted(owner, name, label):
            original = getattr(owner, name)

            @wraps(original)
            def call(*args, **kwargs):
                if window() is not None:
                    counts[label] += 1
                return original(*args, **kwargs)

            return patch.object(owner, name, call)

        original_read = FactComponents.read

        def read_facts(*args, **kwargs):
            rows = original_read(*args, **kwargs)
            if window() is not None:
                counts["fact_acquisitions"] += 1
                # Fresh preparation-feed rows are currentness metadata, not
                # repeated identity/grant payload materialization. Report both.
                counts["preparation_rows"] += sum(
                    row["record_role"].startswith("confirmed_preparation_") for row in rows
                )
                counts["fact_payload_rows"] += sum(
                    not row["record_role"].startswith(
                        ("retention_", "storage_", "confirmed_preparation_")
                    )
                    for row in rows
                )
            return rows

        original_groups = identity._groups

        def legacy_scope_facts(*args, **kwargs):
            groups = original_groups(*args, **kwargs)
            if window() is not None:
                counts["legacy_scope_payload_reads"] += 1
                counts["legacy_scope_payload_rows"] += sum(map(len, groups.values()))
            return groups

        with ExitStack() as resources:
            for owner, name, label in (
                (tool_service.PreparedDomainRecordService, "_capture", "service_captures"),
                (
                    tool_service,
                    "_list_activated_domain_record_types_from_sources",
                    "catalog_rebuilds",
                ),
                (tool_service, "resolve_domain_record_authority", "authority_acquisitions"),
                (preparation, "_read", "preparation_feed_reads"),
                (settings_type, "_read", "settings_payload_reads"),
            ):
                resources.enter_context(counted(owner, name, label))
            resources.enter_context(patch.object(FactComponents, "read", read_facts))
            resources.enter_context(patch.object(identity, "_groups", legacy_scope_facts))
            for name in ("session", "phase_session"):
                resources.enter_context(boundaries.observe(type(apps.provider), name, kind=name))
            yield counts, boundaries

    return observe()
