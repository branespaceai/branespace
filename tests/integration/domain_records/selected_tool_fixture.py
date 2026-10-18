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
