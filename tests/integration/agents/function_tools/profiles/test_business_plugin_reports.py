"""Explicit CRM report publication through the actual disposable Agent worker.

The fixture model proposes calls; installed plugin code, approvals, settlement,
canonical records, and activated presentation/relevance catalogs are real.
"""

from __future__ import annotations

import unittest
from unittest.mock import patch
from uuid import uuid4

from branespace.app.runtime.storage.selection import select_core_storage
from branespace.app.services.agents.runs.function_tools.inspection.runs import (
    inspect_function_tool_run,
)
from branespace.app.services.extensions.domain_records.catalog import (
    list_activated_domain_record_types,
)
from branespace.app.services.extensions.domain_records.commands import create_domain_record
from branespace.app.services.extensions.domain_records.queries import (
    read_domain_record,
    read_domain_record_relevance_source,
)
from branespace.app.services.extensions.views.catalog import (
    list_activated_plugin_view_types,
    read_activated_plugin_view_asset,
)
from branespace.app.services.extensions.views.tool_results import ToolViewResultService
from branespace.app.services.relevance.sources.catalog import list_activated_relevance_sources
from branespace.app.services.relevance.sources.materialization import (
    RelevanceMaterializationState,
    materialize_domain_record_text_facet,
)
from tests.integration.agents.function_tools.profiles import (
    test_business_plugin_consent as consent,
)
from tests.support.substrate.home import sqlite_storage_provider

REPORT_TYPE = "crm.query_report.v2"


class BusinessPluginReportTests(unittest.TestCase):
    setUp = consent.BusinessPluginRememberedConsentTests.setUp
    _run = consent.BusinessPluginRememberedConsentTests._run

    def _record_arguments(self, record_type):
        profile = self.f.owner.profile
        declaration = next(
            item
            for item in list_activated_domain_record_types(
                app_home=profile.home, plugin_source_roots=profile.source_roots
            )
            if item.declaration.record_type_id == record_type
        )
        return declaration, {
            "app_home": profile.home,
            "plugin_source_roots": profile.source_roots,
            "declaring_plugin_id": declaration.declaring_plugin_id,
            "record_type_id": record_type,
            "declaration_digest": declaration.declaration_digest,
        }

    def _seed_contacts(self):
        _, arguments = self._record_arguments("crm.contact.v2")
        records = []
        for name in ("Report contact A", "Report contact B", "Report contact C"):
            action_id = str(uuid4())
            created = create_domain_record(
                **arguments,
                authority_scope="test.business-plugin-report-fixture",
                idempotency_key=action_id,
                action_id=action_id,
                document={"full_name": name, "lifecycle_stage": "lead"},
            )
            self.assertEqual(created.result_state, "created")
            records.append(created)
        return records

    def _settlements(self, result):
        inspected = inspect_function_tool_run(
            storage_provider=sqlite_storage_provider(self.f.owner.profile.home),
            home=self.f.owner.profile.home,
            job_id=result.job_id,
        )
        self.assertEqual(inspected["classification"], "completed")
        receipts = inspected["record"]["receipts"]["items"]
        self.assertEqual(inspected["record"]["known_attempt_count"], len(receipts))
        self.assertTrue(all(item["settlement"] == "succeeded" for item in receipts))
        self.assertTrue(all(item["display_name"] == "crm_dml" for item in receipts))
        return receipts

    def test_capture_failure_preserves_known_select_settlement_without_replay(self):
        self._seed_contacts()
        with patch.object(
            ToolViewResultService, "capture", side_effect=RuntimeError("private failure")
        ):
            result, _ = self._run(
                [("crm_dml", {"operation": "select", "record_type_id": "crm.contact.v2"})],
                ["once"],
            )
        (receipt,) = self._settlements(result)
        self.assertEqual(receipt["effect_certainty"], "no_effect")
        profile = self.f.owner.profile
        service = ToolViewResultService(
            home=profile.home,
            source_roots=profile.source_roots,
            mounted_runtime=self.f.owner.harness.mounted,
            storage_provider=sqlite_storage_provider(profile.home),
        )
        self.assertEqual(service.list(conversation_id=self.f.turn.conversation_id)["items"], [])

    def _assert_report_discoverable(self, declaration, arguments, record_id):
        profile = self.f.owner.profile
        record = read_domain_record(**arguments, record_id=record_id)
        self.assertIsNotNone(record)
        self.assertEqual(record.record.revision, 1)
        source = read_domain_record_relevance_source(**arguments, record_id=record_id)
        self.assertIsNotNone(source)
        self.assertEqual(source.current_version_brane_id, record.version_brane_id)
        self.assertEqual(source.document, record.document)
        (relevance,) = (
            item
            for item in list_activated_relevance_sources(
                app_home=profile.home, plugin_source_roots=profile.source_roots
            )
            if item.source_plugin_id == declaration.declaring_plugin_id
        )
        facets = [
            facet
            for facet in relevance.semantic_facets
            if facet.stable_brane_type == declaration.declaration.stable_brane_type
        ]
        self.assertTrue(facets)
        for facet in facets:
            self.assertEqual(facet.version_brane_type, declaration.declaration.version_brane_type)
            self.assertEqual(
                facet.has_version_relation_type,
                declaration.declaration.has_version_relation_type,
            )
            materialized = materialize_domain_record_text_facet(
                activated=declaration,
                facet=facet,
                read_current_record=lambda: read_domain_record_relevance_source(
                    **arguments, record_id=record_id
                ),
            )
            self.assertEqual(materialized.state, RelevanceMaterializationState.MATERIALIZED)
            self.assertEqual(materialized.material.target["brane_id"], record_id)
            self.assertEqual(
                materialized.material.target["version_brane_id"], record.version_brane_id
            )
            self.assertEqual(materialized.material.presentable_parent["brane_id"], record_id)

        selected = self.enterContext(select_core_storage(profile.home)).conversation_storage()
        (view,) = (
            item
            for item in list_activated_plugin_view_types(
                app_home=profile.home,
                plugin_source_roots=profile.source_roots,
                storage_provider=selected,
            )
            if item.declaring_plugin_id == declaration.declaring_plugin_id
            and any(subject.record_type_id == REPORT_TYPE for subject in item.subject_access)
        )
        self.assertEqual(view.bridge_version, 3)
        self.assertEqual(view.placement, "contextual")
        (subject,) = view.subject_access
        self.assertEqual(subject.kind, "domain_record")
        self.assertEqual(subject.declaration_digest, declaration.declaration_digest)
        self.assertTrue(view.assets)
        for asset in view.assets:
            read = read_activated_plugin_view_asset(
                app_home=profile.home,
                plugin_source_roots=profile.source_roots,
                declaring_plugin_id=view.declaring_plugin_id,
                plugin_version=view.plugin_version,
                view_type_id=view.view_type_id,
                declaration_digest=view.declaration_digest,
                manifest_digest=view.manifest_digest,
                activation_lifecycle_revision=view.activation_lifecycle_revision,
                runtime_artifact_revision=view.runtime_artifact_revision,
                asset_role=asset.role,
                path=asset.path,
                size_bytes=asset.size_bytes,
                content_digest=asset.content_digest,
                storage_provider=selected,
            )
            self.assertEqual(len(read.content), asset.size_bytes)
        return record
