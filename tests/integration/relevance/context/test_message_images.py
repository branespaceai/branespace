"""Generated-artifact material comes from canonical message facts and brane relations."""

import base64
import json
import unittest
from types import SimpleNamespace

from branespace.app.services.relevance.maintenance.materialization import _materialize_message
from branespace.app.services.relevance.persistence.projections import RelevanceProjectionStorage
from branespace.app.services.relevance.sources.message_images import read_message_image
from branespace.data_layer.sqlite.database.manager import (
    connect_database,
    database_path,
)
from branespace.kernel.domain.extensions.relevance_declarations import SemanticFacetDeclaration
from branespace.kernel.domain.governance.identity import ResourceAuthorityError
from tests.contract.models.embedding.test_model_multimodal_embedding_contract import vector_space
from tests.integration.relevance.context.test_selected_message_images import (
    SelectedMessageImageContract,
)
from tests.integration.relevance.custody import test_selected_sources as sources
from tests.support.models.embedding_provider import PROJECT_ROOT


class GeneratedMessageImageTests(unittest.TestCase):
    graph = staticmethod(SelectedMessageImageContract.graph)
    generated_message = SelectedMessageImageContract.generated_message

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

    def materialize(self, change, space):
        prepared = SimpleNamespace(
            source=self.source,
            provider_plan=SimpleNamespace(
                document_embedding_child=SimpleNamespace(
                    binding=SimpleNamespace(vector_space=space)
                )
            ),
        )
        return _materialize_message(
            self.home, prepared, change, source_storage=self.projection_storage
        )

    def test_generated_image_and_text_remain_attached_to_the_producing_message(self):
        change, artifact, raw = self.generated_message()
        material, provenance = read_message_image(
            storage=self.projection_storage, app_home=self.home, source=change.source, position=1
        )
        self.assertEqual(base64.b64decode(material["data_base64_chunks"][0]), raw)
        self.assertEqual(provenance["artifact_version_id"], artifact.artifact_version_id)
        items, tombstones, _ = self.materialize(change, vector_space())
        self.assertEqual(len(items), 2)
        self.assertEqual(len(tombstones), 3)
        self.assertEqual(items[1]["target"], change.source.reference)
        self.assertEqual(items[1]["presentable_parent"], change.source.reference)
        self.assertIn("document_material", items[1])

    def test_missing_artifact_graph_does_not_fall_back_to_a_text_only_success(self):
        change, _, _ = self.generated_message()
        self.connection.execute(
            "DELETE FROM relations WHERE relation_type='core.artifact.has_version'"
        )
        with self.assertRaises(ResourceAuthorityError):
            self.materialize(change, vector_space())
