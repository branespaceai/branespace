"""Actual sibling plugin tools: installation, Profile binding and canonical CRUD.

This disposable R&D rehearsal needs the independent CRM/ERP source checkouts.
It uses a deterministic fixture model; no network service or user home.
"""

from __future__ import annotations

import asyncio
import json
import os
import shutil
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from dataclasses import replace
from pathlib import Path
from threading import Barrier, local
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

from branespace.app.services.agents.runs.function_tools.inspection.runs import (
    inspect_function_tool_run,
)
from branespace.app.services.agents.tools.execution.context import TypedToolExecutionContext
from branespace.app.services.agents.tools.preparation.configuration import (
    FunctionToolProfileUnavailable,
)
from branespace.app.services.agents.tools.preparation.options import FunctionToolOptionsCatalog
from branespace.app.services.agents.tools.preparation.profile import prepare_function_tool_profile
from branespace.app.services.agents.tools.preparation.services import prepare_tool_services
from branespace.app.services.agents.tools.preparation.tools import resolve_typed_tool_projection
from branespace.app.services.extensions.domain_records.catalog import (
    list_activated_domain_record_types,
)
from branespace.app.services.extensions.domain_records.commands import create_domain_record
from branespace.app.services.extensions.runtime import (
    load_plugin_runtime_providers,
    mount_plugin_runtime,
)
from branespace.data_layer.sqlite.agents.sequential_presets.store import (
    SQLiteSequentialAgentRunCompositionPresetStore,
)
from branespace.data_layer.sqlite.database.manager import connect_database, database_path
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.kernel.domain.governance.commands import LOCAL_CLI_COMMAND_ORIGIN
from branespace.kernel.services.composition_presets.sequential_agent_run import (
    SequentialAgentRunCompositionPresetService,
)
from tests.integration.agents.function_tool_preparation.coordinators import (
    test_typed_coordinator as coordinator,
)
from tests.integration.agents.function_tools.profiles import test_tool_options as fixture
from tests.support.plugins.lifecycle import install_enable_activate_plugin
from tests.support.substrate.home import sqlite_storage_provider
from tools.repository.repository_paths import REPOSITORY_ROOT

SIBLINGS = Path(
    os.environ.get(
        "BRANESPACE_TEST_BUSINESS_PLUGIN_ROOT", REPOSITORY_ROOT.parent / "branespace_plugins"
    )
).resolve()


def install_business_plugins(owner):
    for name in ("core.domain_records", "core.relevance"):
        shutil.copytree(REPOSITORY_ROOT / "plugins" / name, owner.root / name)
    for name in ("crm.simple", "erp.simple"):
        source = SIBLINGS / name
        manifest_data = json.loads((source / "plugin.json").read_text())
        owner.assertTrue(manifest_data["capabilities"].get("contracts"))
        target = owner.root / manifest_data["id"]
        target.mkdir()
        shutil.copyfile(source / "plugin.json", target / "plugin.json")
        for relative in manifest_data["runtime_artifacts"]:
            destination = target / relative
            destination.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(source / relative, destination)
        install_enable_activate_plugin(owner.home, manifest_data["id"], owner.root)


class BusinessPluginDmlTests(unittest.TestCase):
    def setUp(self):
        for name in ("crm.simple", "erp.simple"):
            if not (SIBLINGS / name / "plugin.json").is_file():
                self.skipTest("Independent CRM and ERP source checkouts are required")
        fixture.FunctionToolOptionsTests.setUp(self)
        self.catalog.close()
        asyncio.run(self.mounted.stop())
        install_business_plugins(self)
        self.runtime = load_plugin_runtime_providers(
            home=self.home, plugin_source_roots=(self.root,)
        )
        business = {
            item.plugin_id: item.state
            for item in self.runtime.plugin_results
            if item.plugin_id in {"ai.branespace.crm.simple", "ai.branespace.erp.simple"}
        }
        self.assertEqual(
            business,
            {
                "ai.branespace.crm.simple": "loaded",
                "ai.branespace.erp.simple": "loaded",
            },
        )
        self.mounted = mount_plugin_runtime(
            home=self.home, source_roots=(self.root,), loading_result=self.runtime
        )
        self.catalog = FunctionToolOptionsCatalog(
            home=self.home,
            plugin_source_roots=(self.root,),
            mounted_runtime=self.mounted,
        )
        self.addCleanup(self.catalog.close)
        snapshot = self.catalog.issue(**fixture.QUERY)
        options = [item for item in snapshot.options if item.public_name in {"crm_dml", "erp_dml"}]
        self.assertEqual({item.public_name for item in options}, {"crm_dml", "erp_dml"})
        self.selected = self.catalog.resolve(
            tool_options_snapshot_id=snapshot.tool_options_snapshot_id,
            binding_ids=[item.binding_id for item in options],
            **fixture.QUERY,
        )
        self.bindings = {
            binding.payload["public_name"]: binding for binding in self.selected.bindings
        }

    def invoke(self, tool_name, statement):
        binding = self.bindings[tool_name]
        resolved = resolve_typed_tool_projection(
            self.runtime, projection_id=binding.payload["projection_id"]
        )
        services = prepare_tool_services(
            home=self.home,
            plugin_source_roots=(self.root,),
            mounted_runtime=self.mounted,
            resolved=resolved,
            binding=binding,
            storage_provider=sqlite_storage_provider(self.home),
        )
        owner = TypedToolExecutionContext(
            service_ids=tuple(identity for identity, _ in services.services),
            require_current=services.require_current,
        )
        opened = {
            identity: service.open(
                invocation_id=str(uuid4()),
                caller_plugin_id=fixture.STEWARD,
                actor_id="test.local.operator",
                command_origin="agent.tool",
                require_current=services.require_current,
                on_effect=owner.record_effect,
            )
            for identity, service in services.services
        }
        owner.bind_services(opened)
        try:
            response = resolved.handler.handler(
                SimpleNamespace(
                    payload={"schema_version": 1, "statement_json": json.dumps(statement)}
                ),
                owner.provider_context,
            )
        finally:
            owner.close()
        receipt = owner.receipt()
        self.assertIsNotNone(receipt)
        return json.loads(response["result_json"]), receipt, tuple(opened.values())[0].effects

    def test_installed_tools_save_exact_service_bound_profile_without_effects(self):
        with closing(connect_database(database_path(self.home))) as connection:
            events = SQLiteEventStore(connection)
            before = len(events.list_events())
            store = SQLiteSequentialAgentRunCompositionPresetStore(connection)
            service = SequentialAgentRunCompositionPresetService(
                presets=store, events=events, transactions=SQLiteUnitOfWork(connection)
            )
            record = service.create(
                preset_id=fixture.PRESET,
                document=replace(
                    fixture.document(),
                    model_provider_id=fixture.MODEL_PROVIDER,
                    model_provider_plugin_id=fixture.MODEL_PLUGIN,
                    model_id=fixture.MODEL_ID,
                    function_tool_bindings=self.selected,
                ),
                timestamp=fixture.TIME,
                **fixture.ORIGIN,
            ).record
            self.assertEqual(store.get(fixture.PRESET), record)
            self.assertEqual(len(events.list_events()), before + 1)
            for binding in record.document.function_tool_bindings.bindings:
                self.assertEqual(binding.payload["schema_version"], 2)
                self.assertEqual(len(binding.payload["host_service_bindings"]), 1)
                self.assertEqual(
                    binding.payload["effective_policy"]["operation_approval_class"], "per_operation"
                )

        binding = self.bindings["crm_dml"]
        stale = replace(
            binding,
            payload=dict(binding.payload)
            | {
                "host_service_bindings": [
                    {
                        "service_id": "domain.records.service.v1",
                        "binding_fingerprint": "sha256:" + "f" * 64,
                    }
                ]
            },
        )
        resolved = resolve_typed_tool_projection(
            self.runtime, projection_id=binding.payload["projection_id"]
        )
        with self.assertRaisesRegex(ValueError, "tool_host_service_binding_changed"):
            prepare_tool_services(
                home=self.home,
                plugin_source_roots=(self.root,),
                mounted_runtime=self.mounted,
                resolved=resolved,
                binding=stale,
                storage_provider=sqlite_storage_provider(self.home),
            )

    def test_editor_prepares_each_business_tool_once_per_current_observation(self):
        with patch(
            "branespace.app.services.agents.tools.preparation.options.prepare_tool_services",
            wraps=prepare_tool_services,
        ) as prepare:
            snapshot = self.catalog.issue(**fixture.QUERY)
            self.assertEqual(prepare.call_count, 2)
            bindings = self.catalog.resolve(
                tool_options_snapshot_id=snapshot.tool_options_snapshot_id,
                binding_ids=[
                    item.binding_id
                    for item in snapshot.options
                    if item.public_name in {"crm_dml", "erp_dml"}
                ],
                **fixture.QUERY,
            )
            self.assertEqual(prepare.call_count, 4)
        self.assertEqual(len(bindings.bindings), 2)
        self.assertEqual(
            {item.payload["public_name"] for item in bindings.bindings},
            {"crm_dml", "erp_dml"},
        )

    def test_crm_general_reference_query_mutations_conflict_and_tombstone(self):
        schema, receipt, effects = self.invoke("crm_dml", {"operation": "schema"})
        self.assertEqual(
            {item["record_type_id"] for item in schema["record_types"]},
            {
                "crm.account.v1",
                "crm.contact.v2",
                "crm.contact_account_relationship.v1",
                "crm.opportunity.v1",
                "crm.activity.v1",
                "crm.query_report.v2",
            },
        )
        self.assertEqual(receipt["effect_certainty"], "no_effect")
        self.assertEqual(effects, ())
        account, _, _ = self.invoke(
            "crm_dml",
            {
                "operation": "insert",
                "record_type_id": "crm.account.v1",
                "document": {
                    "name": "Bean company",
                    "lifecycle_stage": "customer",
                    "billing_city": "Havířov",
                },
            },
        )
        account_id = account["result"]["record_id"]
        document = {
            "full_name": "Mr. Bean",
            "lifecycle_stage": "lead",
            "primary_account_id": account_id,
            "notes": "Ostrava",
        }
        inserted, receipt, effects = self.invoke(
            "crm_dml",
            {
                "operation": "insert",
                "record_type_id": "crm.contact.v2",
                "document": document,
            },
        )
        record_id = inserted["result"]["record_id"]
        self.assertEqual(receipt["effect_certainty"], "confirmed")
        self.assertEqual(effects[0]["certainty"], "confirmed")
        selected, _, _ = self.invoke(
            "crm_dml",
            {
                "operation": "select",
                "record_type_id": "crm.contact.v2",
                "where": {
                    "field": "primary_account_id.billing_city",
                    "op": "eq",
                    "value": "HAVIROV",
                    "text": "folded",
                },
                "fields": ["full_name", "primary_account_id.billing_city"],
            },
        )
        self.assertEqual(selected["rows"][0]["record_id"], record_id)
        self.assertEqual(
            selected["rows"][0]["document"]["primary_account_id.billing_city"], "Havířov"
        )
        update = {
            "operation": "update",
            "record_type_id": "crm.contact.v2",
            "record_id": record_id,
            "expected_revision": 1,
            "document": document | {"notes": "Havirov and Ostrava"},
        }
        updated, receipt, _ = self.invoke("crm_dml", update)
        self.assertEqual(updated["result"]["result_state"], "updated")
        self.assertEqual(receipt["effect_certainty"], "confirmed")
        notes, _, _ = self.invoke(
            "crm_dml",
            {
                "operation": "select",
                "record_type_id": "crm.contact.v2",
                "where": {
                    "and": [
                        {"field": "notes", "op": "contains", "value": "havirov", "text": "folded"},
                        {"field": "notes", "op": "contains", "value": "OSTRAVA", "text": "folded"},
                    ]
                },
            },
        )
        self.assertEqual([row["record_id"] for row in notes["rows"]], [record_id])
        conflict, receipt, effects = self.invoke("crm_dml", update)
        self.assertEqual(conflict["result"]["result_state"], "revision_conflict")
        self.assertEqual(receipt["effect_certainty"], "no_effect")
        self.assertEqual(effects, ())
        removed, _, _ = self.invoke(
            "crm_dml",
            {
                "operation": "delete",
                "record_type_id": "crm.contact.v2",
                "record_id": record_id,
                "expected_revision": 2,
            },
        )
        self.assertEqual(removed["result"]["lifecycle_state"], "tombstoned")
        empty, _, _ = self.invoke(
            "crm_dml", {"operation": "select", "record_type_id": "crm.contact.v2"}
        )
        self.assertEqual(empty["rows"], [])

    def test_erp_general_tool_uses_its_own_schema_and_canonical_records(self):
        schema, _, _ = self.invoke("erp_dml", {"operation": "schema"})
        self.assertEqual(len(schema["record_types"]), 8)
        result, receipt, _ = self.invoke(
            "erp_dml",
            {
                "operation": "insert",
                "record_type_id": "erp.warehouse.v1",
                "document": {
                    "name": "Presentation stock",
                    "warehouse_code": "DEMO",
                    "status": "active",
                    "city": "Havířov",
                },
            },
        )
        self.assertEqual(result["result"]["result_state"], "created")
        self.assertEqual(receipt["effect_certainty"], "confirmed")
        selected, _, _ = self.invoke(
            "erp_dml",
            {
                "operation": "select",
                "record_type_id": "erp.warehouse.v1",
                "where": {"field": "city", "op": "eq", "value": "havirov", "text": "folded"},
            },
        )
        self.assertEqual(selected["rows"][0]["document"]["name"], "Presentation stock")
        denied, receipt, _ = self.invoke(
            "erp_dml", {"operation": "select", "record_type_id": "crm.contact.v2"}
        )
        self.assertEqual(denied["status"], "rejected")
        self.assertEqual(receipt["effect_certainty"], "no_effect")


_BASE_SETUP = fixture.FunctionToolOptionsTests.setUp


def business_setup(owner):
    _BASE_SETUP(owner)
    install_business_plugins(owner)


class BusinessPluginCoordinatorTests(unittest.TestCase):
    execute = coordinator.TypedFunctionToolCoordinatorTests.execute

    def setUp(self):
        for name in ("crm.simple", "erp.simple"):
            if not (SIBLINGS / name / "plugin.json").is_file():
                self.skipTest("Independent CRM and ERP source checkouts are required")
        with patch.object(fixture.FunctionToolOptionsTests, "setUp", business_setup):
            # Match the business-consent fixture so the full schema fits the model window.
            coordinator.TypedFunctionToolCoordinatorTests.setUp(self, context_limit=65536)
        binding = self.f.owner.profile.record.document.function_tool_bindings.bindings[0]
        self.assertEqual(binding.payload["public_name"], "crm_dml")
        self.assertEqual(binding.payload["schema_version"], 2)
        self.responses[0]["proposal"]["arguments_json"] = json.dumps(
            {
                "statement_json": json.dumps(
                    {
                        "operation": "insert",
                        "record_type_id": "crm.contact.v2",
                        "document": {
                            "full_name": "Mr. Bean",
                            "lifecycle_stage": "lead",
                            "notes": "Havirov and Ostrava",
                        },
                    }
                )
            }
        )

    def test_actual_record_write_uses_parent_executor_and_canonical_agent_lineage(self):
        result = self.execute()
        self.assertEqual(result.state, "succeeded", result.reason_code)
        self.assertEqual(result.response["move_count"], 3)
        self.assertEqual(len(self.displays), 1)
        self.assertIn("Havirov and Ostrava", self.displays[0].decode())
        self.assertNotIn("read-only", self.displays[0].decode())
        self.assertIn("may change data", self.displays[0].decode())
        profile = self.f.owner.profile
        with closing(connect_database(database_path(profile.home))) as connection:
            events = [
                event
                for event in SQLiteEventStore(connection).list_events()
                if event.event_type == "crm.contact.created"
            ]
        self.assertEqual(len(events), 1)
        self.assertEqual(events[0].actor_id, profile.record.document.agent_provider_plugin_id)
        calls = self.f.owner.harness.requests()
        self.assertEqual(len(calls), 2)
        self.assertIn("mutation_result", json.dumps(calls[1]))
        inspected = inspect_function_tool_run(
            storage_provider=sqlite_storage_provider(profile.home),
            home=profile.home,
            job_id=result.job_id,
        )
        self.assertEqual(inspected["classification"], "completed")
        self.assertEqual(inspected["record"]["known_attempt_count"], 1)

    def _execute_read(self, statement, result_marker):
        self.responses[0]["proposal"]["arguments_json"] = json.dumps(
            {"statement_json": json.dumps(statement)}
        )
        result = self.execute()
        self.assertEqual(result.state, "succeeded", result.reason_code)
        self.assertEqual(result.response["move_count"], 3)
        self.assertEqual(len(self.displays), 1)
        self.assertIn("may change data", self.displays[0].decode())
        calls = self.f.owner.harness.requests()
        self.assertEqual(len(calls), 2)
        self.assertIn(result_marker, json.dumps(calls[1]))
        profile = self.f.owner.profile
        inspected = inspect_function_tool_run(
            storage_provider=sqlite_storage_provider(profile.home),
            home=profile.home,
            job_id=result.job_id,
        )
        self.assertEqual(inspected["classification"], "completed")
        self.assertEqual(inspected["record"]["known_attempt_count"], 1)
        with closing(connect_database(database_path(profile.home))) as connection:
            settlements = [
                event.payload
                for event in SQLiteEventStore(connection).list_events()
                if event.event_type == "kernel.agent_tool.invocation.settled"
                and event.payload["run_id"] == result.run_id
            ]
        self.assertEqual(len(settlements), 1)
        self.assertEqual(settlements[0]["settlement"], "succeeded")
        self.assertEqual(settlements[0]["effect_certainty"], "no_effect")

    def test_schema_discovery_settles_no_effect_under_the_write_capable_tool(self):
        self._execute_read({"operation": "schema"}, "crm.contact.v2")

    def test_select_returns_a_canonical_contact_and_settles_no_effect(self):
        profile = self.f.owner.profile
        record = next(
            item
            for item in list_activated_domain_record_types(
                app_home=profile.home, plugin_source_roots=profile.source_roots
            )
            if item.declaration.record_type_id == "crm.contact.v2"
        )
        action_id = str(uuid4())
        created = create_domain_record(
            app_home=profile.home,
            plugin_source_roots=profile.source_roots,
            authority_scope="test.business-plugin-read-fixture",
            idempotency_key=action_id,
            declaring_plugin_id=record.declaring_plugin_id,
            record_type_id=record.declaration.record_type_id,
            declaration_digest=record.declaration_digest,
            action_id=action_id,
            document={"full_name": "Disposable CRM contact", "lifecycle_stage": "lead"},
        )
        self.assertEqual(created.result_state, "created")
        self._execute_read(
            {"operation": "select", "record_type_id": "crm.contact.v2", "fields": ["full_name"]},
            "Disposable CRM contact",
        )

    def _business_profile_arguments(self):
        original = self.f.owner.profile
        with closing(
            FunctionToolOptionsCatalog(
                home=original.home,
                plugin_source_roots=original.source_roots,
                mounted_runtime=original.mounted_runtime,
            )
        ) as catalog:
            options = catalog.issue(**fixture.QUERY)
            selected = catalog.resolve(
                tool_options_snapshot_id=options.tool_options_snapshot_id,
                binding_ids=[
                    item.binding_id
                    for item in options.options
                    if item.public_name in {"crm_dml", "erp_dml"}
                ],
                **fixture.QUERY,
            )
        self.assertEqual(len(selected.bindings), 2)
        with closing(connect_database(database_path(original.home))) as connection:
            service = SequentialAgentRunCompositionPresetService(
                presets=SQLiteSequentialAgentRunCompositionPresetStore(connection),
                events=SQLiteEventStore(connection),
                transactions=SQLiteUnitOfWork(connection),
            )
            record = service.create(
                preset_id="preset_" + uuid4().hex,
                document=replace(original.record.document, function_tool_bindings=selected),
                timestamp=fixture.TIME,
                **fixture.ORIGIN,
            ).record
        return dict(
            home=original.home,
            plugin_source_roots=original.source_roots,
            mounted_runtime=original.mounted_runtime,
            preset_id=record.preset_id,
            expected_revision=record.revision,
        )

    def _business_grant_http(self, arguments):
        from fastapi.testclient import TestClient

        from branespace.app.server.features.agents.sequential_agent_run_composition_presets import (
            function_tool_grants,
        )
        from branespace.app.services.governance.local_access.web_shell_presenter import (
            InMemoryWebShellPresenterRegistry,
            WebShellPresenterBootstrap,
        )
        from branespace.surfaces.http.application.asgi import create_asgi_app
        from tests.integration.agents.function_tools.profiles.test_http_presets import (
            AUTHORIZATION,
            PATH,
            services,
        )
        from tests.support.http.fakes import FakeAuthorityVerifier

        origin, scope = "http://127.0.0.1:18873", f"app_home:{arguments['home']}"
        generation = arguments["mounted_runtime"].computer_resources.host_generation_id
        authority = dict(
            host_generation_id=generation,
            shell_origin=origin,
            actor_id="local.node.operator",
            authority_scope=scope,
        )
        registry = InMemoryWebShellPresenterRegistry(**authority)
        self.addCleanup(registry.close)
        session = registry.redeem(
            bootstrap=WebShellPresenterBootstrap(handoff_code=registry.handoff_code), **authority
        )
        endpoint = function_tool_grants.AppFunctionToolGrantReviews(
            **{key: arguments[key] for key in ("home", "plugin_source_roots", "mounted_runtime")},
            remote_catalog=None,
            presenter_registry=registry,
            shell_origin=origin,
        )
        self.addCleanup(endpoint.close)
        headers = AUTHORIZATION | {"Branespace-Presenter-Session-Id": session.presenter_session_id}
        client = TestClient(
            create_asgi_app(
                services=services(endpoint, verifier=FakeAuthorityVerifier(authority_scope=scope))
            ),
            headers=headers,
        )
        self.addCleanup(client.close)
        query = dict(
            expected_revision=arguments["expected_revision"],
            computer_allowance=16,
            delegation_lifetime_seconds=1800,
        )
        surface = dict(
            authority_scope=scope,
            shell_origin=None,
            presenter_session_id=session.presenter_session_id,
        )
        return (
            client,
            f"{PATH}/{arguments['preset_id']}/grant-requirements",
            query,
            endpoint,
            surface,
        )

    def test_local_settings_save_preserves_saved_profile_and_read_only_review(self):
        from branespace.app.services.agents.tools.preparation.services import (
            require_profile_tool_services,
        )
        from branespace.app.services.extensions.management.settings import replace_plugin_settings
        from branespace.app.services.extensions.management.update_setup.service import (
            UpdateSetupInspection,
        )

        arguments = self._business_profile_arguments()
        prepared = prepare_function_tool_profile(**arguments)
        client, path, query, endpoint, surface = self._business_grant_http(arguments)
        response = client.get(path, params=query)
        self.assertEqual(response.status_code, 200, response.text)
        revision = None
        for _ in range(2):
            revision = replace_plugin_settings(
                storage_provider=sqlite_storage_provider(arguments["home"]),
                home=arguments["home"],
                plugin_source_roots=arguments["plugin_source_roots"],
                plugin_id="ai.branespace.crm.simple",
                settings={"storage_mode": "local"},
                expected_revision=revision,
                command_origin="local.cli",
            ).revision
            require_profile_tool_services(prepared)
        with closing(connect_database(database_path(arguments["home"]))) as database:
            before = database.serialize()
            record = SQLiteSequentialAgentRunCompositionPresetStore(database).get(
                arguments["preset_id"]
            )
        setup = UpdateSetupInspection(
            storage_provider=sqlite_storage_provider(arguments["home"]),
            **{key: arguments[key] for key in ("home", "plugin_source_roots", "mounted_runtime")},
            function_tool_reviews=endpoint,
        )
        with patch("socket.getaddrinfo", side_effect=AssertionError("Review performed DNS")):
            response = client.get(path, params=query)
            self.assertEqual(response.status_code, 200, response.text)
            current = prepare_function_tool_profile(**arguments)
            self.assertEqual(current.record, record)
            self.assertEqual(
                current._host_tool_services[0][1].bindings,
                prepared._host_tool_services[0][1].bindings,
            )
            self.assertNotEqual(setup._agent(record, 16, 1800, surface)[0], "profile_review")
            with patch(
                "branespace.app.services.agents.tools.preparation.services.prepare_domain_record_service",
                side_effect=ValueError("fixture unavailable, not proven binding drift"),
            ):
                unavailable = client.get(path, params=query)
                self.assertEqual(unavailable.status_code, 503, unavailable.text)
                self.assertEqual(
                    setup._agent(record, 16, 1800, surface), ("unavailable", "review_required")
                )
        with closing(connect_database(database_path(arguments["home"]))) as database:
            self.assertEqual(database.serialize(), before)
        self.assertEqual(self.f.owner.harness.requests(), [])
        self.assertFalse(self.f.owner.harness.computer_calls.exists())

    def test_legacy_local_profile_survives_settings_churn_without_rewriting_approval_scope(self):
        from branespace.app.services.extensions.domain_records import authority, tool_service
        from branespace.app.services.extensions.management.settings import replace_plugin_settings

        original = self.f.owner.profile
        settings = dict(
            home=original.home,
            plugin_source_roots=original.source_roots,
            plugin_id="ai.branespace.crm.simple",
            settings={"storage_mode": "local"},
            command_origin="local.cli",
        )
        first = replace_plugin_settings(
            **settings,
            expected_revision=None,
            storage_provider=sqlite_storage_provider(original.home),
        )

        def legacy_coordinate(records, *, selected):
            return authority._local_coordinate_digest(
                records, selected=selected, settings_revision=selected.settings_revision
            )

        # Create a real saved Profile using the previous fingerprint algorithm.
        with patch.object(
            tool_service, "local_domain_record_authority_coordinate_digest", legacy_coordinate
        ):
            arguments = self._business_profile_arguments()
            old = prepare_function_tool_profile(**arguments)
        replace_plugin_settings(
            **settings,
            expected_revision=first.revision,
            storage_provider=sqlite_storage_provider(original.home),
        )
        current = prepare_function_tool_profile(**arguments)
        self.assertEqual(current.record, old.record)
        self.assertEqual(
            current._host_tool_services[0][1].bindings, old._host_tool_services[0][1].bindings
        )
        current.require_current()
        with sqlite_storage_provider(original.home).session(readonly=True) as session:
            settings_store_type = type(session.settings)
        for _, prepared_services in current._host_tool_services:
            for (_, service), binding in zip(
                prepared_services.services, prepared_services.bindings, strict=True
            ):
                if service.fingerprint == binding["binding_fingerprint"]:
                    continue
                # A legacy match must depend on canonical history, not merely
                # on its syntax or the current mutable settings projection.
                with patch.object(settings_store_type, "history", return_value=iter(())):
                    self.assertFalse(
                        service.accepts_binding_fingerprint(binding["binding_fingerprint"])
                    )
                self.assertFalse(service.accepts_binding_fingerprint("sha256:" + "f" * 64))
        # Equivalence is resolved during preparation, never rescanned under a writer.
        with patch.object(
            settings_store_type,
            "history",
            side_effect=AssertionError("History read during dispatch"),
        ):
            current.require_current()

    def test_business_profile_checks_reuse_metadata_inside_writer_but_read_live_authority(self):
        from branespace.app.services.agents.tools.preparation import services
        from branespace.app.services.extensions.domain_records import tool_service

        profile = prepare_function_tool_profile(**self._business_profile_arguments())
        self.assertTrue(profile._configuration.cacheable)
        with (
            patch.object(services, "prepare_tool_services", side_effect=AssertionError),
            patch.object(
                tool_service, "list_activated_domain_record_types", side_effect=AssertionError
            ),
            patch.object(
                tool_service,
                "_list_activated_domain_record_types_from_sources",
                side_effect=AssertionError,
            ),
            patch.object(
                tool_service,
                "resolve_domain_record_authority",
                wraps=tool_service.resolve_domain_record_authority,
            ) as authority,
            closing(connect_database(database_path(profile.home))) as connection,
            SQLiteUnitOfWork(connection).transaction(),
        ):
            profile.require_current()
            profile.require_current()
        self.assertEqual(authority.call_count, 4)
        self.assertEqual(
            {call.kwargs["activated"].declaring_plugin_id for call in authority.call_args_list},
            {"ai.branespace.crm.simple", "ai.branespace.erp.simple"},
        )
        retained = profile._host_tool_services
        with self.assertRaisesRegex(
            FunctionToolProfileUnavailable, "function_tool_profile_unavailable"
        ):
            replace(profile, _host_tool_services=retained[:1]).require_current()
        forged = tuple((key, replace(value, _owner=("foreign",))) for key, value in retained)
        with self.assertRaisesRegex(
            FunctionToolProfileUnavailable, "function_tool_profile_unavailable"
        ):
            replace(profile, _host_tool_services=forged).require_current()
        source = retained[0][1].services[0][1]._source
        with patch.object(
            tool_service,
            "resolve_domain_record_authority",
            return_value=replace(source.selected, settings_revision="changed"),
        ):
            profile.require_current()
        with (
            patch.object(
                tool_service,
                "resolve_domain_record_authority",
                return_value=replace(
                    source.selected, mode=replace(source.selected.mode, id="other")
                ),
            ),
            self.assertRaisesRegex(
                FunctionToolProfileUnavailable, "function_tool_profile_unavailable"
            ),
        ):
            profile.require_current()
        from branespace.app.services.extensions.management.lifecycle.commands import disable_plugin

        disable_plugin(
            home=profile.home,
            plugin_id="ai.branespace.crm.simple",
            plugin_source_roots=profile.source_roots,
            command_origin=LOCAL_CLI_COMMAND_ORIGIN,
        )
        for _ in range(2):
            with self.assertRaises(tool_service.DomainRecordServiceUnavailable):
                retained[0][1].require_current()

    def test_three_business_profiles_check_concurrently_without_catalog_work_inside_writer(self):
        from branespace.app.services.agents.tools.preparation import services
        from branespace.app.services.extensions.domain_records import tool_service

        arguments = self._business_profile_arguments()
        warm = prepare_function_tool_profile(**arguments)
        self.assertTrue(warm._configuration.cacheable)
        barrier, phase = Barrier(3), local()
        original_prepare = services.prepare_tool_services
        original_catalog = tool_service._list_activated_domain_record_types_from_sources

        def outside_writer(callback):
            def checked(*args, **kwargs):
                self.assertFalse(getattr(phase, "writer", False))
                return callback(*args, **kwargs)

            return checked

        def check():
            profile = prepare_function_tool_profile(**arguments)
            self.assertTrue(profile._configuration.cacheable)
            barrier.wait(timeout=10)
            with (
                closing(connect_database(database_path(profile.home))) as connection,
                SQLiteUnitOfWork(connection).transaction(),
            ):
                phase.writer = True
                try:
                    profile.require_current()
                    profile.require_current()
                finally:
                    phase.writer = False
            return profile

        with (
            patch.object(services, "prepare_tool_services", outside_writer(original_prepare)),
            patch.object(
                tool_service,
                "_list_activated_domain_record_types_from_sources",
                outside_writer(original_catalog),
            ),
            patch.object(
                tool_service, "list_activated_domain_record_types", side_effect=AssertionError
            ),
            ThreadPoolExecutor(max_workers=3) as pool,
        ):
            futures = [pool.submit(check) for _ in range(3)]
            profiles = [future.result(timeout=15) for future in futures]
        self.assertEqual(len({id(profile) for profile in profiles}), 3)
        self.assertEqual(len({id(profile._host_tool_services[0][1]) for profile in profiles}), 3)
