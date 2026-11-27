"""Explicit CRM report publication through the actual disposable Agent worker.

The fixture model proposes calls; installed plugin code, approvals, settlement,
canonical records, and activated presentation/relevance catalogs are real.
"""

from __future__ import annotations

import json
import unittest
from dataclasses import replace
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
    query_domain_records,
    read_domain_record,
    read_domain_record_relevance_source,
)
from branespace.app.services.extensions.views.catalog import (
    list_activated_plugin_view_types,
    read_activated_plugin_view_asset,
)
from branespace.app.services.extensions.views.tool_results import ToolViewResultService
from branespace.app.services.feedback.commands import LocalFeedbackCommands
from branespace.app.services.relevance.sources.catalog import list_activated_relevance_sources
from branespace.app.services.relevance.sources.materialization import (
    RelevanceMaterializationState,
    materialize_domain_record_text_facet,
)
from branespace.kernel.domain.substrate.feedback import FeedbackCommand, FeedbackReference
from branespace.kernel.domain.substrate.json_values import to_json_compatible
from branespace.kernel.services.feedback import FeedbackConflict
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

    def test_plain_select_stays_effect_free_without_a_saved_report(self):
        self._seed_contacts()
        _, arguments = self._record_arguments(REPORT_TYPE)
        before = query_domain_records(**arguments, limit=50, cursor=None)
        self.assertEqual(before.records, ())

        result, _ = self._run(
            [("crm_dml", {"operation": "select", "record_type_id": "crm.contact.v2"})],
            ["once"],
        )

        (receipt,) = self._settlements(result)
        self.assertEqual(receipt["effect_certainty"], "no_effect")
        after = query_domain_records(**arguments, limit=50, cursor=None)
        self.assertEqual(after.records, ())
        self.assertEqual(after.corpus_revision, before.corpus_revision)
        profile = self.f.owner.profile

        def service():
            return ToolViewResultService(
                home=profile.home,
                source_roots=profile.source_roots,
                mounted_runtime=self.f.owner.harness.mounted,
                storage_provider=sqlite_storage_provider(profile.home),
            )

        conversation = self.f.turn.conversation_id
        (offer,) = service().list(conversation_id=conversation)["items"]
        self.assertNotIn("Report contact", json.dumps(offer))
        self.assertEqual(offer["view"]["bridge_version"], 4)
        read = dict(
            conversation_id=conversation,
            result_id=offer["result_id"],
            source_binding_digest=offer["source_binding_digest"],
            view={
                key: offer["view"][key]
                for key in (
                    "declaring_plugin_id",
                    "plugin_version",
                    "view_type_id",
                    "declaration_digest",
                    "manifest_digest",
                    "activation_lifecycle_revision",
                    "runtime_artifact_revision",
                )
            },
        )
        payload = to_json_compatible(service().read(**read))
        self.assertEqual(payload["subject"]["conversation_id"], conversation)
        self.assertEqual(payload["data"]["selected_count"], 3)
        self.assertEqual(
            {row["values"]["full_name"] for row in payload["data"]["rows"]},
            {"Report contact A", "Report contact B", "Report contact C"},
        )
        self.assertTrue(payload["data"]["scan_complete"])
        # The captured result participates in the same canonical feedback as
        # related records, without a ranker or a private dismissal table.
        feedback = LocalFeedbackCommands(
            profile.home,
            storage_provider=sqlite_storage_provider(profile.home),
        )
        command = FeedbackCommand(
            command_id=str(uuid4()),
            actor_id="local.node.operator",
            context=FeedbackReference(
                "ai.branespace.core.conversations/local", conversation, offer["focus_version_id"]
            ),
            target=FeedbackReference(
                "kernel.plugin_view_results", offer["result_id"], offer["result_id"]
            ),
            kind="context_usefulness",
            direction=-1,
            strength=3,
            expected_revision=0,
        )
        receipt = feedback.record(command)
        self.assertEqual(receipt["assessment"]["revision"], 1)
        self.assertEqual(feedback.record(command), receipt)
        self.assertEqual(feedback.inspect(command), receipt)
        for target in (
            replace(command.target, brane_id=str(uuid4())),
            replace(command.target, version_id=str(uuid4())),
        ):
            with self.assertRaises(FeedbackConflict):
                feedback.record(replace(command, command_id=str(uuid4()), target=target))
        with self.assertRaises(FeedbackConflict):
            feedback.record(
                replace(
                    command,
                    command_id=str(uuid4()),
                    context=replace(command.context, version_id="stale"),
                )
            )
        cleared = feedback.record(
            replace(command, command_id=str(uuid4()), direction=0, strength=0, expected_revision=1)
        )
        self.assertEqual(cleared["assessment"]["revision"], 2)
        self.assertEqual(feedback.record(command), receipt)
        self.assertEqual(service().list(conversation_id=str(uuid4()))["items"], [])
        for replacement in (
            {"conversation_id": str(uuid4())},
            {"source_binding_digest": "sha256:" + "0" * 64},
            {"view": {**read["view"], "runtime_artifact_revision": "sha256:" + "0" * 64}},
        ):
            with self.assertRaises(ValueError):
                service().read(**{**read, **replacement})
        current = service()
        with patch.object(
            current, "_require_capture_provenance", side_effect=ValueError("source changed")
        ):
            self.assertEqual(current.list(conversation_id=conversation)["items"], [])
            with self.assertRaises(ValueError):
                current.read(**read)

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

    def test_settings_churn_preserves_empty_and_populated_historical_result_particles(self):
        from branespace.app.services.extensions.management.lifecycle.commands import disable_plugin
        from branespace.app.services.extensions.management.settings import replace_plugin_settings

        self._seed_contacts()
        result, _ = self._run(
            [
                ("crm_dml", {"operation": "select", "record_type_id": record_type})
                for record_type in ("crm.contact.v2", "crm.account.v1")
            ],
            ["once", "once"],
        )
        self.assertEqual(len(self._settlements(result)), 2)
        profile = self.f.owner.profile
        service = ToolViewResultService(
            home=profile.home,
            source_roots=profile.source_roots,
            mounted_runtime=None,
            storage_provider=sqlite_storage_provider(profile.home),
        )
        conversation = self.f.turn.conversation_id
        offers = service.list(conversation_id=conversation)["items"]
        self.assertEqual(len(offers), 2)
        reads = [
            dict(
                conversation_id=conversation,
                result_id=offer["result_id"],
                source_binding_digest=offer["source_binding_digest"],
                view={
                    key: offer["view"][key]
                    for key in (
                        "declaring_plugin_id",
                        "plugin_version",
                        "view_type_id",
                        "declaration_digest",
                        "manifest_digest",
                        "activation_lifecycle_revision",
                        "runtime_artifact_revision",
                    )
                },
            )
            for offer in offers
        ]
        before = [service.read(**read) for read in reads]
        self.assertEqual(sorted(value["data"]["selected_count"] for value in before), [0, 3])
        revision = None
        for _ in range(2):
            revision = replace_plugin_settings(
                storage_provider=sqlite_storage_provider(profile.home),
                home=profile.home,
                plugin_source_roots=profile.source_roots,
                plugin_id="ai.branespace.crm.simple",
                settings={"storage_mode": "local"},
                expected_revision=revision,
                command_origin="local.cli",
            ).revision
        # A retained snapshot neither prepares nor invokes today's source, even
        # if its current route or tool grants can no longer be prepared.
        with patch(
            "branespace.app.services.extensions.views.tool_results.prepare_tool_services",
            side_effect=AssertionError("Historical read prepared a live tool"),
        ):
            self.assertEqual(service.list(conversation_id=conversation)["items"], offers)
            self._seed_contacts()
            self.assertEqual([service.read(**read) for read in reads], before)
        with service.storage_provider.session(readonly=True) as session, session.read_snapshot():
            principal = service._require_current(session)
            events = session.plugin_view_results.read(
                principal_scope=principal, conversation_id=conversation
            )
            self.assertEqual(len(events), 2)
            event = events[0]
            changed_binding = to_json_compatible(event.payload["binding"])
            changed_binding["host_service_bindings"][0]["binding_fingerprint"] = (
                "sha256:" + "f" * 64
            )
            for forged in (
                replace(event, actor_id="other.actor"),
                replace(event, payload={**event.payload, "binding": changed_binding}),
                replace(event, payload={**event.payload, "settlement_event_id": str(uuid4())}),
                replace(event, payload={**event.payload, "turn_id": str(uuid4())}),
            ):
                with self.subTest(forged=forged.id), self.assertRaises(ValueError):
                    service._eligible(
                        session, forged, service._result_renderers(session), conversation
                    )
        disable_plugin(
            home=profile.home,
            plugin_id="ai.branespace.crm.simple",
            plugin_source_roots=profile.source_roots,
            command_origin="local.cli",
        )
        self.assertEqual(service.list(conversation_id=conversation)["items"], [])
        for read in reads:
            with self.assertRaises(ValueError):
                service.read(**read)

    def test_explicit_report_is_canonical_with_honest_partial_coverage_and_view(self):
        contacts = self._seed_contacts()
        declaration, arguments = self._record_arguments(REPORT_TYPE)
        before = query_domain_records(**arguments, limit=50, cursor=None)
        query = {
            "record_type_id": "crm.contact.v2",
            "where": {"field": "lifecycle_stage", "op": "eq", "value": "lead"},
            "limit": 2,
        }
        result, displays = self._run(
            [
                (
                    "crm_dml",
                    {
                        "operation": "report",
                        "title": "Disposable lead report",
                        "query_description": "Lead contacts in the disposable CRM",
                        "select": query,
                    },
                )
            ],
            ["once"],
        )

        self.assertEqual(len(displays), 1)
        self.assertIn(b"Disposable lead report", displays[0])
        (receipt,) = self._settlements(result)
        self.assertEqual(receipt["effect_certainty"], "confirmed")
        after = query_domain_records(**arguments, limit=50, cursor=None)
        self.assertEqual(after.corpus_revision, before.corpus_revision + 1)
        (summary,) = after.records
        record = self._assert_report_discoverable(declaration, arguments, summary.record_id)
        document = record.document
        self.assertEqual(document["title"], "Disposable lead report")
        self.assertEqual(document["source_record_type"], "crm.contact.v2")
        self.assertEqual(document["source_corpus_revision"], before.corpus_revision)
        self.assertEqual(record.corpus_revision, after.corpus_revision)
        self.assertEqual(document["scanned"], 3)
        self.assertEqual(document["matched_in_window"], 3)
        self.assertEqual(document["returned_count"], 2)
        self.assertEqual(document["offset"], 0)
        self.assertEqual(document["limit"], 2)
        self.assertEqual(document["order_scope"], "scanned_window")
        self.assertTrue(document["scan_complete"])
        self.assertFalse(document["complete"], "The selection limit omitted a matching row")
        self.assertTrue(document["has_more"])
        self.assertEqual(
            set(document["selected_fields"]), {"full_name", "lifecycle_stage", "job_title"}
        )
        self.assertEqual(
            [row["record_id"] for row in document["rows"]],
            sorted(contact.record_id for contact in contacts)[:2],
        )
        self.assertTrue(all(row["revision"] == 1 for row in document["rows"]))
        self.assertEqual(document["schema_version"], 2)
        self.assertEqual(
            to_json_compatible(document["query"]),
            {
                "conditions": [
                    {
                        "kind": "predicate",
                        "field": "lifecycle_stage",
                        "operator": "eq",
                        "text_mode": "exact",
                        "values": [{"kind": "string", "string_value": "lead"}],
                    }
                ],
                "order_by": [],
            },
        )
        self.assertNotIn("conversation_id", document)

        events = self.f.owner.harness.events.list_events()
        (created,) = [
            event
            for event in events
            if event.event_type == declaration.declaration.created_event_type
        ]
        self.assertEqual(created.payload["record_id"], summary.record_id)
        self.assertEqual(created.payload["action_id"], receipt["attempt_id"])
        self.assertEqual(
            created.actor_id, self.f.owner.profile.record.document.agent_provider_plugin_id
        )
        settlements = [
            event.payload
            for event in events
            if event.event_type == "kernel.agent_tool.invocation.settled"
            and event.payload["run_id"] == result.run_id
        ]
        self.assertEqual(len(settlements), 1)
        metadata = json.dumps([dict(value) for value in settlements])
        self.assertNotIn("Disposable lead report", metadata)
        self.assertNotIn("Report contact", metadata)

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
