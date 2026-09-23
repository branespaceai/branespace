"""Generated-artifact material comes from canonical message facts and brane relations."""

import base64
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

from branespace.app.services.agents.sessions import AgentSessionUnavailable
from branespace.app.services.relevance.maintenance.materialization import _materialize_message
from branespace.app.services.relevance.sources.message_images import read_message_image
from branespace.bootstrap.adapters.object_store.local.store import LocalObjectStore
from branespace.data_layer.sqlite.database.manager import connect_database, database_path
from branespace.data_layer.sqlite.relevance.projections.message_source import (
    SQLiteMessageRelevanceSource,
)
from branespace.data_layer.sqlite.substrate.branes.store import SQLiteBraneStore
from branespace.data_layer.sqlite.substrate.relations.store import SQLiteRelationStore
from branespace.kernel.domain.extensions.relevance_declarations import SemanticFacetDeclaration
from branespace.kernel.domain.models.model_embedding import ModelEmbeddingVectorSpace
from branespace.kernel.domain.substrate.branes import RelationParticipant, RelationTargetType
from branespace.kernel.domain.substrate.message_content import message_content_bytes_from_text
from tests.contract.models.embedding.test_model_multimodal_embedding_contract import vector_space
from tests.integration.relevance.context.test_multimodal_embedding import image_material
from tests.support.models.embedding_provider import PROJECT_ROOT
from tests.support.substrate.home import initialized_home


def text_space():
    return ModelEmbeddingVectorSpace.from_parts(
        provider_id="tests.embedding.provider",
        provider_plugin_id="tests.embedding.plugin",
        provider_artifact_digest="sha256:" + "a" * 64,
        model_id="tests.text",
        revision_kind="immutable",
        revision_id="tests.weights.v1",
        dimensions=3,
        query_preprocessing_id="tests.query.v1",
        document_preprocessing_id="tests.document.v1",
        normalization="unit_l2",
    )


def identity():
    return str(uuid4())


class GeneratedMessageImageTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.home = initialized_home(Path(self.temporary.name))
        self.connection = connect_database(database_path(self.home))
        self.addCleanup(self.connection.close)
        self.objects = LocalObjectStore(root=self.home / "objects")
        manifest = json.loads((PROJECT_ROOT / "plugins/core.conversations/plugin.json").read_text())
        self.source = SimpleNamespace(
            source_plugin_id=manifest["id"],
            semantic_facets=tuple(
                SemanticFacetDeclaration(**x) for x in manifest["semantic_facets"]
            ),
        )

    def generated_message(self):
        content = self.objects.put(message_content_bytes_from_text("Here is the image."))
        raw = base64.b64decode(image_material()["data_base64_chunks"][0])
        image = self.objects.put(raw)
        artifact = dict(
            position=1,
            artifact_id=identity(),
            artifact_version_id=identity(),
            content_object_id=image.object_id.value,
            display_name="red.png",
            media_type="image/png",
            size_bytes=len(raw),
        )
        event, turn, message, conversation = identity(), identity(), identity(), identity()
        self.connection.execute(
            "INSERT INTO events(id,event_type,source,payload_json) VALUES(?,?,?,?)",
            (
                event,
                "kernel.conversation.turn.completed",
                "kernel.conversation.runtime",
                json.dumps(
                    {
                        "conversation_id": conversation,
                        "turn_id": turn,
                        "output_message_id": message,
                        "output_content_object_id": content.object_id.value,
                        "output_artifacts": [artifact],
                    }
                ),
            ),
        )
        branes = SQLiteBraneStore(self.connection)
        for brane_id, brane_type in [
            (turn, "core.conversation.turn"),
            (artifact["artifact_id"], "core.artifact"),
            (artifact["artifact_version_id"], "core.artifact.version"),
        ]:
            branes.create_brane(brane_id=brane_id, brane_type=brane_type, source_event_id=event)
        graph = [
            (
                "core.conversation.turn.generated_artifact_version",
                [
                    ("turn", turn),
                    ("artifact", artifact["artifact_id"]),
                    ("version", artifact["artifact_version_id"]),
                ],
            ),
            (
                "core.artifact.has_version",
                [
                    ("artifact", artifact["artifact_id"]),
                    ("version", artifact["artifact_version_id"]),
                ],
            ),
            (
                "core.artifact.has_content_object",
                [("version", artifact["artifact_version_id"]), ("content", image.object_id.value)],
            ),
        ]
        for relation_type, entries in graph:
            SQLiteRelationStore(self.connection).create_relation(
                relation_id=identity(),
                relation_type=relation_type,
                participants=tuple(
                    RelationParticipant(
                        role=role,
                        target_id=target,
                        position=index,
                        target_type=RelationTargetType.OBJECT
                        if role == "content"
                        else RelationTargetType.BRANE,
                    )
                    for index, (role, target) in enumerate(entries, 1)
                ),
                source_event_id=event,
            )
        feed = SQLiteMessageRelevanceSource(self.connection)
        return (
            feed.list_changes(
                after_revision=0, through_revision=feed.current_revision()[0], limit=10
            )[0],
            artifact,
            raw,
        )

    def prepared(self, space):
        return SimpleNamespace(
            source=self.source,
            provider_plan=SimpleNamespace(
                document_embedding_child=SimpleNamespace(
                    binding=SimpleNamespace(vector_space=space)
                )
            ),
        )

    def test_generated_image_and_text_remain_attached_to_the_producing_message(self):
        change, artifact, raw = self.generated_message()
        material, provenance = read_message_image(
            app_home=self.home, source=change.source, position=1
        )
        self.assertEqual(base64.b64decode(material["data_base64_chunks"][0]), raw)
        self.assertEqual(provenance["artifact_version_id"], artifact["artifact_version_id"])
        items, tombstones, _ = _materialize_message(
            self.home, self.prepared(vector_space()), change
        )
        self.assertEqual(len(items), 2)
        self.assertEqual(len(tombstones), 3)
        self.assertEqual(items[1]["target"], change.source.reference)
        self.assertEqual(items[1]["presentable_parent"], change.source.reference)
        self.assertIn("document_material", items[1])

    def test_text_only_model_does_not_read_images_and_archiving_removes_all_facets(self):
        change, _, _ = self.generated_message()
        with patch(
            "branespace.app.services.relevance.maintenance.materialization.read_message_image",
            side_effect=AssertionError("text model read an image"),
        ):
            items, tombstones, _ = _materialize_message(
                self.home, self.prepared(text_space()), change
            )
        self.assertEqual(len(items), 1)
        self.assertEqual(len(tombstones), 4)
        self.connection.execute(
            "INSERT INTO events(id,event_type,source,payload_json) VALUES(?,?,?,?)",
            (
                identity(),
                "kernel.conversation.session.archived",
                "kernel.conversation.runtime",
                json.dumps({"session_id": change.source.conversation_id}),
            ),
        )
        feed = SQLiteMessageRelevanceSource(self.connection)
        changes = feed.list_changes(
            after_revision=change.corpus_revision,
            through_revision=feed.current_revision()[0],
            limit=10,
        )
        items, tombstones, _ = _materialize_message(
            self.home, self.prepared(vector_space()), changes[-1]
        )
        self.assertEqual(items, ())
        self.assertEqual(len(tombstones), 5)

    def test_missing_artifact_graph_does_not_fall_back_to_a_text_only_success(self):
        change, _, _ = self.generated_message()
        self.connection.execute(
            "DELETE FROM relations WHERE relation_type='core.artifact.has_version'"
        )
        with self.assertRaises(AgentSessionUnavailable):
            _materialize_message(self.home, self.prepared(vector_space()), change)
