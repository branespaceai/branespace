"""Real runtime admission, scoped authority and dispatch for image indexing."""

import io
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from PIL import Image

from branespace.app.services.extensions.runtime import load_plugin_runtime_providers
from branespace.app.services.governance.connection_context.queries import (
    require_immutable_operation_binding_context,
)
from branespace.app.services.models.embedding.bound_invocations import (
    _invoke_presealed_model_embedding,
)
from branespace.app.services.models.embedding.bound_types import (
    _PresealedModelEmbeddingChild,
    _scope_from_binding,
)
from branespace.app.services.models.embedding.multimodal_binding import (
    resolve_projection_embedding_binding,
)
from branespace.app.services.relevance.sources.message_images import raster_block
from branespace.data_layer.sqlite.database.manager import (
    SQLiteDatabaseSessionFactory,
    database_path,
)
from branespace.data_layer.sqlite.governance.permissions.scoped_store import (
    SQLiteScopedPermissionGrantStore,
)
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.kernel.domain.governance.commands import (
    INTERNAL_RELEVANCE_PROJECTION_MAINTENANCE_COMMAND_ORIGIN,
)
from branespace.kernel.domain.governance.permissions import RiskClass
from branespace.kernel.domain.models.model_embedding_authority import ModelEmbeddingAuthorityScope
from branespace.kernel.domain.models.model_embedding_multimodal import (
    MODEL_EMBED_MULTIMODAL_CONTRACT_DIGEST,
    MODEL_EMBED_MULTIMODAL_CONTRACT_ID,
    ModelMultimodalEmbeddingResponse,
)
from branespace.kernel.domain.substrate.json_values import to_json_compatible
from branespace.kernel.services.permissions.scoped_grants import ScopedPermissionGrantService
from tests.contract.models.embedding.test_model_multimodal_embedding_contract import resolved_target
from tests.support.models import embedding_provider as fixture_module
from tests.support.models.embedding_invocations import all_events


def build_multimodal_fixture(root):
    write_provider, write_caller = (
        fixture_module._write_provider_plugin,
        fixture_module._write_caller_plugin,
    )

    def manifest_contract(path):
        path.write_text(
            path.read_text()
            .replace(fixture_module.MODEL_EMBED_CONTRACT_ID, MODEL_EMBED_MULTIMODAL_CONTRACT_ID)
            .replace(
                fixture_module.MODEL_EMBED_CONTRACT_DIGEST, MODEL_EMBED_MULTIMODAL_CONTRACT_DIGEST
            )
        )
        return path

    def provider(*args, **kwargs):
        path = manifest_contract(write_provider(*args, **kwargs))
        runtime = path.parent / "runtime.py"
        source = runtime.read_text()
        start = source.index('"resolved_target": {')
        end = source.index("\n            },", start) + len("\n            }")
        source = (
            source[:start]
            + '"resolved_target": '
            + repr(resolved_target(dimensions=4))
            + source[end:]
        )
        source = source.replace(
            fixture_module.MODEL_EMBED_CONTRACT_ID, MODEL_EMBED_MULTIMODAL_CONTRACT_ID
        )
        source = source.replace(
            fixture_module.MODEL_EMBED_CONTRACT_DIGEST, MODEL_EMBED_MULTIMODAL_CONTRACT_DIGEST
        )
        source = source.replace(
            'values = (float(index + 1), float(len(block["text"])), purpose_value, 1.0)',
            "values = (1.0, 0.0, 0.0, 0.0)",
        )
        runtime.write_text(source)
        return path

    with (
        patch.object(fixture_module, "_write_provider_plugin", provider),
        patch.object(
            fixture_module,
            "_write_caller_plugin",
            lambda *a, **k: manifest_contract(write_caller(*a, **k)),
        ),
    ):
        return fixture_module.build_model_embedding_fixture(root)


def image_material():
    stream = io.BytesIO()
    Image.new("RGB", (4, 3), "red").save(stream, format="PNG")
    return raster_block(stream.getvalue(), "image/png")


def resolve_child(fixture, purpose="retrieval_document"):
    with load_plugin_runtime_providers(
        home=fixture.app_home, plugin_source_roots=(fixture.plugin_source_root,)
    ) as runtime:
        binding = resolve_projection_embedding_binding(
            home=fixture.app_home,
            plugin_source_roots=(fixture.plugin_source_root,),
            runtime_snapshot=runtime,
            caller_plugin_id=fixture_module.FIXTURE_CALLER_PLUGIN_ID,
            provider_id=fixture_module.FIXTURE_PROVIDER_ID,
            model_id=fixture_module.FIXTURE_MODEL_ID,
        ).binding
    return _PresealedModelEmbeddingChild(
        binding=binding, authority_scope=_scope_from_binding(binding), purpose=purpose
    )


def grant_child(fixture, child):
    scope = child.authority_scope
    with SQLiteDatabaseSessionFactory(database_path(fixture.app_home)).existing() as connection:
        ScopedPermissionGrantService(
            grants=SQLiteScopedPermissionGrantStore(connection),
            events=SQLiteEventStore(connection),
            transactions=SQLiteUnitOfWork(connection),
        ).grant(
            caller_plugin_id=fixture_module.FIXTURE_CALLER_PLUGIN_ID,
            capability_name="model.embed",
            risk_class=RiskClass.HIGH,
            authority_scope_schema_id=scope.schema_id,
            authority_scope=scope.payload,
            authority_scope_digest=scope.digest,
            actor_id="test-user",
        )


class MultimodalProjectionEmbeddingTests(unittest.TestCase):
    def test_real_image_and_text_dispatch_require_distinct_authority_and_leave_content_free_facts(
        self,
    ):
        with tempfile.TemporaryDirectory() as directory:
            fixture = build_multimodal_fixture(Path(directory))
            child = resolve_child(fixture)
            material = image_material()
            checkpoints = []

            def invoke(child=child, **changes):
                args = dict(
                    app_home=fixture.app_home,
                    plugin_source_roots=(fixture.plugin_source_root,),
                    child=child,
                    material_inputs=(
                        {"type": "text", "text": "private synthetic image caption"},
                        material,
                    ),
                    command_origin=INTERNAL_RELEVANCE_PROJECTION_MAINTENANCE_COMMAND_ORIGIN,
                    vault=None,
                    pre_provider_revalidation=lambda: None,
                    before_provider_dispatch=lambda: checkpoints.append("dispatched"),
                )
                args.update(changes)
                return _invoke_presealed_model_embedding(**args)

            self.assertEqual(invoke().invocation_state, "authority_denied")
            self.assertEqual(fixture.provider_call_count, 0)
            old_scope = ModelEmbeddingAuthorityScope.from_parts(
                provider_id=child.binding.provider_id,
                provider_plugin_id=child.binding.provider_plugin_id,
                provider_class=child.binding.provider_class,
                model_id=child.binding.model_id,
                vector_space_digest=child.binding.vector_space_digest,
                data_egress_class=child.binding.data_egress_class,
                connection_type_id=child.binding.connection_type_id,
            )
            grant_child(fixture, SimpleNamespace(authority_scope=old_scope))
            self.assertEqual(invoke().invocation_state, "authority_denied")
            snapshot = require_immutable_operation_binding_context(child.binding)
            snapshot.vector_space.payload["aligned_modalities"]._values = ("text",)
            self.assertEqual(
                list(child.binding.vector_space.payload["aligned_modalities"]),
                ["text", "raster_image"],
            )
            grant_child(fixture, child)
            result = invoke()
            self.assertEqual(result.invocation_state, "succeeded")
            self.assertIs(type(result.response), ModelMultimodalEmbeddingResponse)
            self.assertEqual(len(result.response.payload["vectors"]), 2)
            self.assertEqual(checkpoints, ["dispatched"])
            self.assertEqual(fixture.provider_call_count, 1)
            self.assertEqual(
                invoke(pre_provider_revalidation=lambda: "authority_denied").invocation_state,
                "authority_denied",
            )
            query_child = _PresealedModelEmbeddingChild(
                binding=child.binding,
                authority_scope=child.authority_scope,
                purpose="retrieval_query",
            )
            self.assertEqual(invoke(query_child).invocation_state, "request_invalid")
            self.assertEqual(
                invoke(
                    query_child, material_inputs=({"type": "text", "text": "red image"},)
                ).invocation_state,
                "succeeded",
            )
            facts = all_events(fixture)
            serialized = json.dumps([to_json_compatible(event.payload) for event in facts])
            self.assertNotIn("private synthetic image caption", serialized)
            self.assertNotIn(material["data_base64_chunks"][0], serialized)
            self.assertIn(
                "kernel.model.embedding.multimodal.completed", [event.event_type for event in facts]
            )

    def test_static_raster_is_verified_without_rewriting_and_corrupt_or_animated_material_is_rejected(
        self,
    ):
        material = image_material()
        self.assertEqual((material["width_pixels"], material["height_pixels"]), (4, 3))
        with self.assertRaises(ValueError):
            raster_block(b"not a PNG", "image/png")
        stream = io.BytesIO()
        Image.new("RGB", (4, 3), "red").save(
            stream, format="GIF", save_all=True, append_images=[Image.new("RGB", (4, 3), "blue")]
        )
        with self.assertRaises(ValueError):
            raster_block(stream.getvalue(), "image/gif")
