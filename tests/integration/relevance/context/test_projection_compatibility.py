"""Historical vectors keep exact semantics under current projection authority."""

import json
import tempfile
import unittest
from contextlib import ExitStack
from dataclasses import fields, replace
from pathlib import Path
from unittest.mock import patch

from branespace.app.runtime.plugins.artifacts import verify_plugin_runtime_artifact_stage
from branespace.app.services.models.embedding import bound_invocations
from branespace.app.services.models.embedding.binding_evidence import ModelEmbeddingBindingError
from branespace.app.services.models.embedding.multimodal_binding import (
    _resolve_compatible_projection_embedding_binding,
    resolve_projection_embedding_binding,
)
from branespace.data_layer.sqlite.substrate.events.store import EventReadError
from branespace.kernel.domain.governance.commands import (
    INTERNAL_RELEVANCE_PROJECTION_MAINTENANCE_COMMAND_ORIGIN,
)
from branespace.kernel.domain.substrate.json_values import to_json_compatible
from tests.integration.models.embedding import (
    test_model_embedding_provider_artifact_compatibility as history,
)
from tests.integration.relevance.context.test_multimodal_embedding import (
    build_multimodal_fixture,
    grant_child,
    image_material,
)
from tests.support.models import embedding_provider as fixtures
from tests.support.models.embedding_invocations import all_events
from tests.support.plugins.lifecycle import install_enable_activate_plugin


def _resolve(fixture, runtime):
    return resolve_projection_embedding_binding(
        home=fixture.app_home,
        plugin_source_roots=(fixture.plugin_source_root,),
        runtime_snapshot=runtime,
        caller_plugin_id=fixtures.FIXTURE_CALLER_PLUGIN_ID,
        provider_id=fixtures.FIXTURE_PROVIDER_ID,
        model_id=fixtures.FIXTURE_MODEL_ID,
    )


def _original_binding(directory, multimodal):
    build = build_multimodal_fixture if multimodal else fixtures.build_model_embedding_fixture
    fixture = build(Path(directory))
    with history._load_runtime(fixture) as runtime:
        return fixture, _resolve(fixture, runtime)


class ProjectionEmbeddingCompatibilityTests(unittest.TestCase):
    def setUp(self):
        for target in ("socket.getaddrinfo", "socket.socket.connect", "socket.socket.bind"):
            self.enterContext(patch(target, side_effect=AssertionError("network prohibited")))

    def arrange(self, *, multimodal=True):
        directory = self.enterContext(tempfile.TemporaryDirectory())
        fixture, old = _original_binding(directory, multimodal)
        history._replace_provider_release(fixture, change_included_artifact=True)
        runtime = self.enterContext(history._load_runtime(fixture))
        current = _resolve(fixture, runtime)
        return fixture, old, runtime, current

    def compatible(self, fixture, runtime, current, expected):
        return _resolve_compatible_projection_embedding_binding(
            home=fixture.app_home,
            runtime_snapshot=runtime,
            resolution=current,
            expected_vector_space_digest=expected,
        )

    def test_text_and_multimodal_retain_current_binding_without_metadata_or_effects(self):
        for multimodal in (False, True):
            with self.subTest(multimodal=multimodal):
                fixture, old, runtime, current = self.arrange(multimodal=multimodal)
                events = all_events(fixture)
                with patch(
                    "branespace.app.services.models.embedding.multimodal_binding."
                    "resolve_model_provider_option",
                    side_effect=AssertionError("compatibility repeated metadata"),
                ):
                    result = self.compatible(fixture, runtime, current, old.vector_space.digest)
                self.assertEqual(result.vector_space, old.vector_space)
                self.assertEqual(result.binding.vector_space, old.vector_space)
                self.assertIs(result.provider_descriptor, current.provider_descriptor)
                self.assertIs(result.authority, current.authority)
                for field in fields(current.binding):
                    if field.init and field.name != "vector_space":
                        self.assertEqual(
                            getattr(result.binding, field.name),
                            getattr(current.binding, field.name),
                        )
                self.assertNotEqual(result.binding.digest, old.binding.digest)
                self.assertEqual(all_events(fixture), events)
                self.assertEqual(fixture.provider_call_count, 0)

    def test_no_artifact_declaration_upgrade_uses_the_verified_whole_runtime_facet(self):
        for multimodal in (False, True):
            with self.subTest(multimodal=multimodal), ExitStack() as scope:
                directory = scope.enter_context(tempfile.TemporaryDirectory())
                fixture, old = _original_binding(directory, multimodal)
                manifest = json.loads(fixture.provider_manifest_path.read_text())
                self.assertNotIn("provider_runtime_artifacts", manifest)
                manifest["version"] = "0.1.1"
                fixture.provider_manifest_path.write_text(json.dumps(manifest))
                source = fixture.provider_manifest_path.parent / "runtime.py"
                source.write_text(
                    source.read_text() + "\n# Unrelated release implementation change.\n"
                )
                install_enable_activate_plugin(
                    fixture.app_home,
                    fixtures.FIXTURE_PROVIDER_PLUGIN_ID,
                    fixture.plugin_source_root,
                )
                runtime = scope.enter_context(history._load_runtime(fixture))
                current = _resolve(fixture, runtime)
                facets = runtime.model_embedding_runtime_artifact_facets
                self.assertEqual(len(facets), 1)
                self.assertEqual(
                    facets[0].provider_artifact_digest,
                    current.binding.provider_runtime_artifact_revision,
                )
                self.assertEqual(
                    old.vector_space.payload["provider_artifact_digest"],
                    old.binding.provider_runtime_artifact_revision,
                )
                self.assertNotEqual(old.vector_space.digest, current.vector_space.digest)
                selectors = {
                    "event_types": (history.PLUGIN_ACTIVATION_SUCCEEDED_EVENT_TYPE,),
                    "event_source": history.PLUGIN_EVENT_SOURCE,
                    "plugin_id": fixtures.FIXTURE_PROVIDER_PLUGIN_ID,
                    "current_manifest_digest": facets[0].activated_manifest_digest,
                    "limit": 4097,
                }
                for options in (
                    {},
                    {"include_scoped": True},
                    {
                        "include_scoped": True,
                        "current_fallback_runtime_artifact_revision": (
                            old.binding.provider_runtime_artifact_revision
                        ),
                    },
                ):
                    with self.subTest(unproved_current=options), self.assertRaises(EventReadError):
                        history.read_distinct_plugin_runtime_fallback_events(
                            history.database_path(fixture.app_home), **selectors, **options
                        )
                result = self.compatible(fixture, runtime, current, old.vector_space.digest)
                self.assertEqual(result.vector_space, old.vector_space)
                self.assertEqual(
                    result.binding.provider_runtime_artifact_revision,
                    current.binding.provider_runtime_artifact_revision,
                )
                self.assertNotEqual(result.binding.digest, old.binding.digest)
                self.assertEqual(fixture.provider_call_count, 0)
                for invalid_facets in ((), facets + facets):
                    with self.subTest(invalid_facets=len(invalid_facets)):
                        invalid = replace(
                            runtime, model_embedding_runtime_artifact_facets=invalid_facets
                        )
                        with self.assertRaises(ModelEmbeddingBindingError):
                            self.compatible(fixture, invalid, current, old.vector_space.digest)

    def test_current_and_historical_stages_must_be_present_and_intact(self):
        for stage_name in ("current", "historical"):
            for corruption in ("missing", "modified"):
                with self.subTest(stage=stage_name, corruption=corruption):
                    fixture, old, runtime, current = self.arrange()
                    selected = current if stage_name == "current" else old
                    stage = verify_plugin_runtime_artifact_stage(
                        app_home=fixture.app_home,
                        plugin_id=fixtures.FIXTURE_PROVIDER_PLUGIN_ID,
                        runtime_artifact_revision=selected.binding.provider_runtime_artifact_revision,
                    )
                    if corruption == "missing":
                        stage.root_path.rename(stage.root_path.with_name("missing-stage"))
                    else:
                        stage.root_path.chmod(0o700)
                        entrypoint = stage.root_path / "runtime.py"
                        entrypoint.chmod(0o600)
                        entrypoint.write_text(entrypoint.read_text() + "\nTAMPERED = True\n")
                    with self.assertRaises(ModelEmbeddingBindingError):
                        self.compatible(fixture, runtime, current, old.vector_space.digest)
                    self.assertEqual(fixture.provider_call_count, 0)

    def test_multimodal_semantic_changes_cannot_be_hidden_by_artifact_compatibility(self):
        fixture, old, runtime, current = self.arrange()
        for field, value in (
            ("revision_id", "changed.weights.v2"),
            ("dimensions", 8),
            ("text_query_preprocessing_id", "changed.text.query.v2"),
            ("text_document_preprocessing_id", "changed.text.document.v2"),
            ("raster_query_preprocessing_id", "changed.raster.query.v2"),
            ("raster_document_preprocessing_id", "changed.raster.document.v2"),
            ("normalization", "none"),
            ("retrieval_pairings", ["text:text", "text:raster_image"]),
        ):
            with self.subTest(field=field):
                payload = to_json_compatible(old.vector_space.payload)
                payload[field] = value
                changed = type(old.vector_space).from_payload(payload)
                with self.assertRaises(ModelEmbeddingBindingError):
                    self.compatible(fixture, runtime, current, changed.digest)
        self.assertEqual(fixture.provider_call_count, 0)

    def test_stale_and_mixed_resolution_evidence_cannot_be_rebound(self):
        fixture, old, runtime, current = self.arrange()
        for resolution in (old, replace(current, vector_space=old.vector_space)):
            with self.subTest(resolution=resolution), self.assertRaises(ModelEmbeddingBindingError):
                self.compatible(fixture, runtime, resolution, old.vector_space.digest)
        self.assertEqual(fixture.provider_call_count, 0)

    def test_multimodal_dispatch_requires_fresh_exact_grant_and_preserves_stored_space(self):
        fixture, old, runtime, current = self.arrange()
        compatible = self.compatible(fixture, runtime, current, old.vector_space.digest)

        def child(binding):
            return bound_invocations._PresealedModelEmbeddingChild(
                binding=binding,
                authority_scope=bound_invocations._scope_from_binding(binding),
                purpose="retrieval_document",
            )

        fresh_child, stale_child = child(compatible.binding), child(old.binding)
        grant_child(fixture, stale_child)

        def invoke(selected):
            return bound_invocations._invoke_presealed_model_embedding(
                app_home=fixture.app_home,
                plugin_source_roots=(fixture.plugin_source_root,),
                child=selected,
                material_inputs=(image_material(),),
                command_origin=INTERNAL_RELEVANCE_PROJECTION_MAINTENANCE_COMMAND_ORIGIN,
                vault=None,
                pre_provider_revalidation=lambda: None,
            )

        self.assertEqual(invoke(fresh_child).invocation_state, "authority_denied")
        self.assertEqual(fixture.provider_call_count, 0)
        grant_child(fixture, fresh_child)
        result = invoke(fresh_child)
        self.assertEqual(result.invocation_state, "succeeded")
        self.assertEqual(result.response.vector_space, old.vector_space)
        self.assertEqual(fixture.provider_call_count, 1)
        self.assertEqual(invoke(stale_child).invocation_state, "authority_denied")
        self.assertEqual(fixture.provider_call_count, 1)
