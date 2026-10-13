"""Generated-artifact material comes from canonical message facts and brane relations."""

import base64
import json
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from branespace.app.services.relevance.maintenance.materialization import _materialize_message
from branespace.app.services.relevance.persistence.projections import RelevanceProjectionStorage
from branespace.app.services.relevance.sources.message_images import read_message_image
from branespace.data_layer.sqlite.database.manager import (
    connect_database,
    database_path,
)
from branespace.data_layer.sqlite.relevance.projections.message_source import (
    SQLiteMessageRelevanceSource,
)
from branespace.kernel.domain.extensions.relevance_declarations import SemanticFacetDeclaration
from branespace.kernel.domain.governance.identity import ResourceAuthorityError
from branespace.kernel.domain.models.model_embedding import ModelEmbeddingVectorSpace
from tests.contract.models.embedding.test_model_multimodal_embedding_contract import vector_space
from tests.integration.relevance.context.test_selected_message_images import (
    SelectedMessageImageContract,
)
from tests.integration.relevance.custody import test_selected_sources as sources
from tests.support.models.embedding_provider import PROJECT_ROOT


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


class GeneratedMessageImageTests(unittest.TestCase):
    graph = staticmethod(SelectedMessageImageContract.graph)

    def setUp(self):
        sources.SQLiteSelectedSourcesTests.setUp(self)
        SelectedMessageImageContract.arrange(self)
        self.connection = connect_database(database_path(self.home))
        self.addCleanup(self.connection.close)
        self.projection_storage = RelevanceProjectionStorage(
            self.home, storage_provider=self.storage
        )
        manifest = json.loads((PROJECT_ROOT / "plugins/core.conversations/plugin.json").read_text())
        self.source = SimpleNamespace(
            source_plugin_id=manifest["id"],
            semantic_facets=tuple(
                SemanticFacetDeclaration(**x) for x in manifest["semantic_facets"]
            ),
        )

    def open(self, *, readonly=False):
        return self.projection_storage.open(readonly=readonly)

    def generated_message(self):
        return SelectedMessageImageContract.generated_message(self)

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
            storage=self, app_home=self.home, source=change.source, position=1
        )
        self.assertEqual(base64.b64decode(material["data_base64_chunks"][0]), raw)
        self.assertEqual(provenance["artifact_version_id"], artifact.artifact_version_id)
        items, tombstones, _ = _materialize_message(
            self.home, self.prepared(vector_space()), change, source_storage=self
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
                self.home, self.prepared(text_space()), change, source_storage=self
            )
        self.assertEqual(len(items), 1)
        self.assertEqual(len(tombstones), 4)
        with self.storage.session() as session, session.transaction():
            session.events.append(
                event_type="kernel.conversation.session.archived",
                source="kernel.conversation.runtime",
                actor_id=self.principal.principal_id,
                payload={"session_id": change.source.conversation_id},
            )
        feed = SQLiteMessageRelevanceSource(self.connection)
        changes = feed.list_changes(
            after_revision=change.corpus_revision,
            through_revision=feed.current_revision()[0],
            limit=10,
        )
        items, tombstones, _ = _materialize_message(
            self.home, self.prepared(vector_space()), changes[-1], source_storage=self
        )
        self.assertEqual(items, ())
        self.assertEqual(len(tombstones), 5)

    def test_missing_artifact_graph_does_not_fall_back_to_a_text_only_success(self):
        change, _, _ = self.generated_message()
        self.connection.execute(
            "DELETE FROM relations WHERE relation_type='core.artifact.has_version'"
        )
        with self.assertRaises(ResourceAuthorityError):
            _materialize_message(
                self.home, self.prepared(vector_space()), change, source_storage=self
            )
