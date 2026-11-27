"""A real installed chart update presenting a previously completed local tool result."""

import json
import unittest
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from branespace.app.runtime.registry_acquisition.custody import PackageCustody
from branespace.app.services.extensions.management.lifecycle.commands import (
    activate_plugin,
    enable_plugin,
    install_plugin,
    uninstall_plugin,
)
from branespace.app.services.extensions.registry_acquisition import sources
from branespace.kernel.domain.substrate.json_values import to_json_compatible
from branespace.kernel.services.extensions.registry_acquisition.facts import AcquisitionState
from tests.integration.agents.function_tool_preparation.storage import test_profile
from tests.integration.extensions.plugin_views.test_http_plugin_views import AUTHORIZATION
from tests.integration.extensions.plugin_views.tool_result_fixture import ToolResultFixture

PRESENTATION = {"rows": [{"position": [1.6, -0.125, 0], "label": "One\ntile"}]}


class ResultRendererUpdateTests(ToolResultFixture, unittest.TestCase):
    reopen = test_profile.SQLiteProfileTests.reopen

    def setUp(self):
        self.setup_result(test_profile.SQLiteProfileTests.setUp, presentation=PRESENTATION)
        self.conversation = self.run_result().conversation_id
        self.client, self.service = self.result_client()
        (self.original,) = self.offers()
        self.plugin_id = self.original["view"]["declaring_plugin_id"]
        self.folder = self.root / self.plugin_id
        self.lifecycle = dict(
            home=self.home,
            plugin_id=self.plugin_id,
            plugin_source_roots=(self.root,),
            command_origin="local.cli",
            storage_provider=self.reopen(),
        )

    def offers(self):
        response = self.client.get(
            "/api/v1/plugin-view-results",
            params={"conversation_id": self.conversation},
            headers=AUTHORIZATION,
        )
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()["items"]

    def read(self, offer, **options):
        coordinate = {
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
        }
        return self.client.post(
            "/api/v1/plugin-view-results/read",
            headers=AUTHORIZATION,
            json=dict(
                conversation_id=self.conversation,
                result_id=offer["result_id"],
                view=coordinate,
                source_binding_digest=offer["source_binding_digest"],
                **options,
            ),
        )

    def publish(self, version, *, view_type=None):
        path = self.folder / "plugin.json"
        manifest = json.loads(path.read_bytes())
        manifest["version"] = version
        if view_type:
            manifest["view_types"][0]["view_type_id"] = view_type
        path.write_text(json.dumps(manifest))
        with (self.folder / "view.js").open("a") as asset:
            asset.write("\n/* installed renderer update */\n")
        install_plugin(**self.lifecycle)
        enable_plugin(**self.lifecycle)
        activation = activate_plugin(**self.lifecycle)
        self.assertTrue(activation.activated, activation.failure_code)

    def test_only_offers_need_the_conversation_focus_revision(self):
        with self.reopen().session(readonly=True) as session:
            reader = type(session.relevance_messages)
        original = reader.focus_revision
        with patch.object(reader, "focus_revision", autospec=True, side_effect=original) as focus:
            self.assertEqual(self.offers(), [self.original])
            focus.assert_called_once()
            self.assertEqual(focus.call_args.args[1], self.conversation)
            focus.reset_mock()
            response = self.read(self.original)
            self.assertEqual(response.status_code, 200, response.text)
            self.assertTrue(response.json()["data"])
            focus.assert_not_called()

    def test_updated_chart_opens_original_rows_and_retires_the_old_mount(self):
        original_bytes = self.read(self.original).json()
        self.assertEqual(
            self.read(self.original, include_record_labels=True).json(), original_bytes
        )
        self.assertEqual(
            self.read(self.original, record_id=self.original["result_id"]).status_code, 422
        )
        self.publish("2.0.0")
        with patch(
            "branespace.app.services.extensions.views.tool_results.prepare_tool_services",
            side_effect=AssertionError("Reading a chart prepared a live tool"),
        ):
            (updated,) = self.offers()
            self.assertEqual(updated["view"]["plugin_version"], "2.0.0")
            self.assertNotEqual(updated["view"]["assets"], self.original["view"]["assets"])
            self.assertEqual(
                updated["source_binding_digest"], self.original["source_binding_digest"]
            )
            self.assertEqual(updated["result_id"], self.original["result_id"])
            self.assertEqual(self.read(updated).json(), original_bytes)
            self.assertEqual(original_bytes["data"], PRESENTATION)
            self.assertEqual(self.read(self.original).status_code, 503)
        _, event, _ = self.result_facts()
        self.assertEqual(
            event.payload["view"]["plugin_version"], self.original["view"]["plugin_version"]
        )
        self.assertEqual(len(self.source.requests()), 2)

        self.publish("3.0.0")
        (latest,) = self.offers()
        self.assertEqual(self.read(latest).json(), original_bytes)
        self.assertEqual(self.read(updated).status_code, 503)
        uninstall_plugin(**(self.lifecycle | {"command_origin": "local.http"}))
        self.publish("4.0.0")
        self.assertEqual(self.offers(), [])
        self.assertEqual(self.read(latest).status_code, 503)

    def test_only_an_unchanged_result_declaration_and_original_capture_qualify(self):
        self.publish("2.0.0")
        (updated,) = self.offers()
        _, event, _ = self.result_facts()
        with self.reopen().session(readonly=True) as session, session.read_snapshot():
            self.service._require_current(session)
            renderers = self.service._result_renderers(session)
            captured = to_json_compatible(event.payload["view"])
            for changes in (
                {"manifest_digest": updated["view"]["manifest_digest"]},
                {"runtime_artifact_revision": updated["view"]["runtime_artifact_revision"]},
                {"declaration_digest": "sha256:" + "f" * 64},
                {"activation_lifecycle_revision": event.sequence},
                {"declaring_plugin_id": "other.plugin"},
                {"record_access": [{"record_type_id": "other.record.v1"}]},
                {
                    "tool_result_access": captured["tool_result_access"]
                    | {"response_field": "other"}
                },
            ):
                with self.subTest(changes=changes), self.assertRaises(ValueError):
                    self.service._eligible(
                        session,
                        replace(
                            event,
                            payload={
                                **event.payload,
                                "view": captured | changes,
                            },
                        ),
                        renderers,
                        self.conversation,
                    )
        self.publish("3.0.0", view_type="document.result.other.v1")
        self.assertEqual(self.offers(), [])
        self.assertEqual(self.read(updated).status_code, 503)

    def test_update_from_another_local_source_cannot_open_the_result(self):
        self.folder = self.folder.rename(self.root / "other-source")
        self.publish("2.0.0")
        self.assertEqual(self.offers(), [])
        self.assertEqual(self.read(self.original).status_code, 503)


class RegistryRendererSourceTests(unittest.TestCase):
    def test_both_package_receipts_must_come_from_one_registry_in_this_history(self):
        home = Path("sample-home").absolute()
        custody = PackageCustody(home)
        plugin_id = "example.chart"
        session = SimpleNamespace(admitted_history=SimpleNamespace(history_id="local-history"))
        releases = []
        # Each acquired version has its own content-addressed source directory.
        receipts = {}
        for version, digest in (("1.0.0", "a" * 64), ("2.0.0", "b" * 64)):
            root = custody.source_root(digest)
            manifest = str(root / plugin_id / "plugin.json")
            releases.append(dict(plugin_id=plugin_id, version=version, manifest_path=manifest))
            receipts[(plugin_id, version)] = dict(
                package_sha256=digest, source_root=str(root), manifest_path=manifest
            )
        original, active = releases
        state = AcquisitionState(
            "first", "publisher", history_id="local-history", receipts=receipts
        )
        second_receipt = {(plugin_id, "2.0.0"): receipts[(plugin_id, "2.0.0")]}
        first_receipt = {(plugin_id, "1.0.0"): receipts[(plugin_id, "1.0.0")]}
        for states, expected in (
            ([state], True),
            ([replace(state, history_id="previous-history")], False),
            (
                [
                    replace(state, receipts=first_receipt),
                    replace(state, source_id="second", receipts=second_receipt),
                ],
                False,
            ),
            ([replace(state, receipts=second_receipt)], False),
        ):
            with (
                self.subTest(states=states),
                patch.object(
                    sources, "_source_states", return_value=[(None, entry) for entry in states]
                ),
            ):
                self.assertEqual(
                    sources.same_plugin_release_source(home, session, original, active), expected
                )
