"""A retained result may identify its own historical rows for the person's table."""

import unittest
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

from branespace.app.services.extensions.views import record_labels
from branespace.kernel.domain.extensions.plugins import PLUGIN_ACTIVATION_SUCCEEDED_EVENT_TYPE
from branespace.kernel.domain.substrate.json_values import freeze_json_like


class HistoricalResultLabelTests(unittest.TestCase):
    def test_private_labels_follow_exact_saved_versions_and_the_original_read_scope(self):
        from tests.integration.domain_records.test_selected_records import SQLiteSelectedRecordTests

        fixture = SQLiteSelectedRecordTests()
        self.addCleanup(fixture.doCleanups)
        fixture.setUp()
        fixture.prepare()
        created, _ = fixture.create("Original name")
        foreign = fixture.foreign_record(created["record_id"])
        with fixture.storage.session(readonly=True) as session, session.read_snapshot():
            activation = next(
                event
                for event in session.events.list_events_by_type(
                    event_types=(PLUGIN_ACTIVATION_SUCCEEDED_EVENT_TYPE,)
                )
                if event.payload["plugin_id"] == fixture.declaration.declaring_plugin_id
            )
            capture_sequence = max(event.sequence for event in session.events.list_events()) + 1
        response = fixture.send(
            "replace",
            action_id=str(uuid4()),
            record_id=created["record_id"],
            expected_revision=1,
            document={"title": "Renamed", "note": "Private"},
        )
        self.assertEqual(response.status_code, 200, response.text)
        record = fixture.declaration
        record_type = record.declaration.record_type_id
        view = dict(
            declaring_plugin_id=record.declaring_plugin_id,
            manifest_digest=record.manifest_digest,
            runtime_artifact_revision=record.runtime_artifact_revision,
            activation_lifecycle_revision=activation.sequence,
        )
        contract = {
            key: key
            for key in (
                "provider_id",
                "capability_name",
                "contract_id",
                "contract_digest",
                "contract_steward_plugin_id",
            )
        }
        access = {"record_type_id": record_type, "operations": ["read"]}
        services = [
            {"service_id": "domain.records.service.v1", "scope": {"record_access": [access]}}
        ]
        binding = dict(
            contract,
            projection_id="fixture",
            execution_context_digest="scope",
            host_service_bindings=[{"service_id": services[0]["service_id"]}],
        )
        event = SimpleNamespace(
            sequence=capture_sequence, payload={"binding": binding, "view": view}
        )
        resolved = SimpleNamespace(
            family=SimpleNamespace(
                execution_context_digest="scope", execution_context={"host_services": services}
            ),
            projection=SimpleNamespace(payload=contract),
            provider_contribution=SimpleNamespace(
                plugin_id=record.declaring_plugin_id,
                activated_manifest_digest=record.manifest_digest,
                runtime_artifact_revision=record.runtime_artifact_revision,
            ),
        )
        rows = [
            {"record_id": created["record_id"], "revision": 1},
            {"record_id": foreign.record_id, "revision": 1},
            {"record_id": str(uuid4()), "revision": 1},
        ]
        data = {"record_type_id": record_type, "rows": rows, "columns": ["note"]}

        def read():
            with fixture.storage.session(readonly=True) as session, session.read_snapshot():
                return record_labels.historical_result_labels(
                    home=fixture.home,
                    roots=(fixture.root,),
                    runtime=fixture.mounted,
                    session=session,
                    principal=fixture.principal,
                    event=event,
                    view=view,
                    data=freeze_json_like(data),
                )

        with patch.object(record_labels, "resolve_typed_tool_projection", return_value=resolved):
            self.assertEqual(read(), ["Original name", None, None])
            rows[0]["revision"] = 2
            self.assertIsNone(read())
            rows[0]["revision"] = 1
            access["operations"] = ["query"]
            self.assertIsNone(read())
            access["operations"] = ["read"]
            binding["execution_context_digest"] = "changed"
            self.assertIsNone(read())
            binding["execution_context_digest"] = "scope"
            data["columns"] = ["title"]
            with patch.object(
                record_labels,
                "resolve_historical_version",
                side_effect=AssertionError("Unnecessary record read"),
            ):
                self.assertIsNone(read())
        with patch.object(
            record_labels,
            "resolve_typed_tool_projection",
            side_effect=AssertionError("Unnecessary catalog check"),
        ):
            for row in rows:
                row["record_label"] = "Already captured"
            self.assertIsNone(read())
