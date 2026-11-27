"""Installed v7 renderer and canonical private turn custody at the HTTP boundary."""

import hashlib
import json
import unittest
from dataclasses import replace
from unittest.mock import patch
from uuid import uuid4

from fastapi.testclient import TestClient

from branespace.app.server.features.extensions.plugin_views.composition import AppPluginViewEndpoint
from branespace.bootstrap.adapters.object_store.local.store import LocalObjectStore
from tests.integration.extensions.plugin_views import test_http_plugin_views as http
from tests.integration.extensions.plugin_views import test_plugin_view_catalog as catalog
from tests.integration.substrate.artifacts import test_selected_acquired_artifacts as acquisition

MEDIA = "application/vnd.branespace.shumbark"
PATH = "/api/v1/plugin-view-file-previews"
COORDINATE = tuple(http.COORDINATE.keys())


def install_preview(home, sources, *, script="void 0", plugin_id="ai.example.preview"):
    catalog._write_plugin(
        sources,
        plugin_id=plugin_id,
        directory_name=plugin_id,
        script=script,
        name="Scene preview",
        view_type_id="shumbark.scene.preview.v1",
    )
    path = sources / plugin_id / "plugin.json"
    manifest = json.loads(path.read_text())
    manifest["view_types"][0].update(
        bridge_version=7,
        placement="contextual",
        operation_access=[],
        subject_access=[
            dict(
                kind="file_version",
                media_type=MEDIA,
                extensions=[".shumbark"],
                magic="SHUMBARK",
                max_bytes=16 * 1024 * 1024,
            )
        ],
    )
    path.write_text(json.dumps(manifest))
    result = catalog._activate(home, sources, plugin_id=plugin_id)
    if not result.activated:
        raise AssertionError(result.failure_detail)


class FilePreviewTests(unittest.TestCase):
    def setUp(self):
        self.fixture = acquisition.SQLiteAcquiredArtifactHttpTests()
        self.addCleanup(self.fixture.doCleanups)
        self.fixture.setUp()
        self.sources = self.fixture.home / "sources"
        install_preview(self.fixture.home, self.sources)
        self.endpoint = AppPluginViewEndpoint(
            app_home=self.fixture.home,
            plugin_source_roots=(self.sources,),
            storage_provider=self.fixture.storage,
        )
        self.client = self.enterContext(TestClient(http._route_app(self.endpoint)))

    def post(self, suffix="", **data):
        return self.client.post(PATH + suffix, headers=http.AUTHORIZATION, json=data)

    def offers(self, record):
        response = self.post(conversation_id=record.conversation_id, turn_ids=[record.turn_id])
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()["items"]

    def test_exact_read_in_its_conversation_and_later_explicit_attachment(self):
        fixture = self.fixture
        data = b"SHUMBARK private saved scene"
        artifact = fixture.acquire(
            data, name="Desk.shumbark", media_type="application/octet-stream"
        )
        original = fixture.record
        (offer,) = self.offers(original)
        self.assertEqual(offer["name"], "Desk.shumbark")
        self.assertEqual(offer["media_type"], MEDIA)
        self.assertEqual(offer["version_id"], artifact.artifact_version_id)
        self.assertEqual(offer["sha256"], hashlib.sha256(data).hexdigest())
        request = {
            key: offer[key] for key in ("conversation_id", "turn_id", "version_id", "sha256")
        }
        request["view"] = {key: offer["view"][key] for key in COORDINATE}
        response = self.post("/read", **request)
        self.assertEqual(response.content, data, response.text)
        self.assertEqual(response.headers["cache-control"], "no-store")
        self.assertEqual(fixture.disclosures, {})
        with fixture.storage.session() as writer, writer.transaction() as scope:
            job = writer.runtime.create_job(job_type="fixture.attachment", payload={})
            run = writer.runtime.create_run(job_id=job.id)
            fixture.accepted_attachments = (artifact.attachment(),)
            other = fixture.create_record(scope, job, run, writer)
        for change in (
            dict(conversation_id=other.conversation_id),
            dict(turn_id=other.turn_id),
            dict(version_id=str(uuid4())),
            dict(sha256="0" * 64),
            dict(view=request["view"] | {"plugin_version": "0.2.0"}),
        ):
            with self.subTest(change=change):
                self.assertEqual(self.post("/read", **(request | change)).status_code, 404)
        (attached,) = self.offers(other)
        self.assertEqual(attached["version_id"], offer["version_id"])
        self.assertEqual(
            self.post(
                "/read",
                **(request | dict(conversation_id=other.conversation_id, turn_id=other.turn_id)),
            ).content,
            data,
        )
        self.assertEqual(self.client.post(PATH + "/read", json=request).status_code, 401)
        self.assertEqual(self.post("/read", **request, path="/some/file").status_code, 422)
        fixture.remove_owner()
        self.assertEqual(self.post("/read", **request).status_code, 404)

    def test_changed_private_space_ownership_blocks_a_previously_offered_preview(self):
        f = self.fixture
        f.acquire(b"SHUMBARK saved", name="Desk.shumbark", media_type=MEDIA)
        (offer,) = self.offers(f.record)
        with f.storage.session(readonly=True) as session, session.read_snapshot():
            identity = session.local_identity.read()
        f.edit_projection(
            "UPDATE relations SET source_event_id=? WHERE id=?",
            (f.record.accepted_event_id, identity.ownership_relation_id),
        )
        selector = {
            key: offer[key] for key in ("conversation_id", "turn_id", "version_id", "sha256")
        }
        selector["view"] = {key: offer["view"][key] for key in COORDINATE}
        with patch.object(
            LocalObjectStore, "get_bounded", side_effect=AssertionError("private bytes")
        ):
            self.assertNotEqual(self.post("/read", **selector).status_code, 200)
            self.assertNotEqual(
                self.post(
                    conversation_id=f.record.conversation_id, turn_ids=[f.record.turn_id]
                ).status_code,
                200,
            )

    def test_matching_name_with_wrong_bytes_is_ineligible(self):
        self.fixture.acquire(b"OTHER_MAGIC", name="Desk.shumbark", media_type=MEDIA)
        self.assertEqual(self.offers(self.fixture.record), [])

    def test_owner_withdrawn_during_read_prevents_delivery(self):
        content = b"SHUMBARK local only"
        self.fixture.acquire(content, name="Desk.shumbark", media_type=MEDIA)
        (offer,) = self.offers(self.fixture.record)
        request = {
            key: offer[key] for key in ("conversation_id", "turn_id", "version_id", "sha256")
        }
        request["view"] = {key: offer["view"][key] for key in COORDINATE}
        read = LocalObjectStore.get_bounded

        def withdraw(store, object_id, *, max_bytes):
            value = read(store, object_id, max_bytes=max_bytes)
            if object_id.value == offer["sha256"]:
                self.fixture.remove_owner()
            return value

        with patch.object(LocalObjectStore, "get_bounded", withdraw):
            response = self.post("/read", **request)
        self.assertEqual(response.status_code, 404)
        self.assertNotIn(content, response.content)
        self.assertEqual(self.fixture.disclosures, {})

    def test_unavailable_file_does_not_hide_an_independent_attachment(self):
        fixture = self.fixture
        first = fixture.acquire(b"SHUMBARK table", name="Table.shumbark", media_type=MEDIA)
        fixture.prepare()
        second = fixture.acquire(b"SHUMBARK ball", name="Ball.shumbark", media_type=MEDIA)
        fixture.accepted_attachments = (
            first.attachment(),
            replace(second.attachment(), position=2),
        )
        with fixture.storage.session() as writer, writer.transaction() as scope:
            job = writer.runtime.create_job(job_type="fixture.two.attachments", payload={})
            turn = fixture.create_record(
                scope, job, writer.runtime.create_run(job_id=job.id), writer
            )
        fixture.remove_owner()
        self.assertEqual([item["name"] for item in self.offers(turn)], ["Table.shumbark"])

    def test_two_active_matching_plugins_never_receive_an_automatic_offer(self):
        install_preview(self.fixture.home, self.sources, plugin_id="ai.example.other")
        self.fixture.acquire(b"SHUMBARK scene", name="Desk.shumbark", media_type=MEDIA)
        self.assertEqual(self.offers(self.fixture.record), [])
