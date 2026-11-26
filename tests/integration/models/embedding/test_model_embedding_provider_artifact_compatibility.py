from __future__ import annotations

import asyncio
import json
import tempfile
import unittest
import uuid
from contextlib import closing
from dataclasses import dataclass, fields, replace
from inspect import signature
from pathlib import Path

from branespace.app.runtime.plugins.artifacts import (
    verify_plugin_runtime_artifact_stage,
)
from branespace.app.runtime.storage.selection import select_core_storage
from branespace.app.services.extensions.management.lifecycle import (
    activate_plugin,
    enable_plugin,
    install_plugin,
)
from branespace.app.services.extensions.runtime import (
    ModelEmbeddingProviderRuntimeArtifactFacet,
    PluginRuntimeLoadingResult,
    load_plugin_runtime_providers,
)
from branespace.app.services.models.embedding import bound_invocations
from branespace.app.services.models.embedding.bindings import (
    ModelEmbeddingBindingError,
    ModelEmbeddingOperationBindingContext,
    _resolve_compatible_model_embedding_operation_binding,
    resolve_model_embedding_operation_binding,
)
from branespace.app.services.models.embedding.provider_artifact_compatibility import (
    ModelEmbeddingProviderArtifactCompatibilityError,
    resolve_compatible_model_embedding_vector_space,
)
from branespace.data_layer.sqlite.database.manager import (
    connect_database,
    database_path,
)
from branespace.data_layer.sqlite.serialization.json_codec import encode_canonical_json
from branespace.data_layer.sqlite.substrate.events.store import (
    SQLiteEventStore,
    read_distinct_plugin_runtime_fallback_events,
)
from branespace.kernel.domain.extensions.plugins import (
    PLUGIN_ACTIVATION_SUCCEEDED_EVENT_TYPE,
    PLUGIN_EVENT_SOURCE,
)
from branespace.kernel.domain.governance.commands import LOCAL_CLI_COMMAND_ORIGIN
from branespace.kernel.domain.models.model_embedding import (
    MODEL_EMBED_CAPABILITY_NAME,
    MODEL_EMBED_QUERY_PURPOSE,
    ModelEmbeddingVectorSpace,
)
from tests.support.models.embedding_invocations import grant_embedding_authority
from tests.support.models.embedding_provider import (
    FIXTURE_CALLER_PLUGIN_ID,
    FIXTURE_MODEL_ID,
    FIXTURE_PROVIDER_ID,
    FIXTURE_PROVIDER_PLUGIN_ID,
    ModelEmbeddingProviderFixture,
    build_model_embedding_fixture,
)
from tests.support.substrate.home import initialized_home

_MISSING = object()


@dataclass(frozen=True)
class _ReplacedProviderFixture:
    fixture: ModelEmbeddingProviderFixture
    historical_vector_space: ModelEmbeddingVectorSpace
    current_runtime: PluginRuntimeLoadingResult
    current_binding: ModelEmbeddingOperationBindingContext
    artifact_facet: ModelEmbeddingProviderRuntimeArtifactFacet

    @property
    def current_vector_space(self) -> ModelEmbeddingVectorSpace:
        return self.current_binding.vector_space


class ModelEmbeddingProviderArtifactCompatibilityTests(unittest.TestCase):
    def test_bound_child_inspection_accepts_fresh_legacy_compatible_binding(self) -> None:
        from branespace.app.services.extensions.runtime import mount_plugin_runtime
        from tests.support.models.embedding_routes import _build_profile_embedding_fixture

        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = _build_profile_embedding_fixture(Path(tmpdir))
            grant_embedding_authority(fixture)
            historical_binding = _resolve_binding(fixture, _load_runtime(fixture))
            stale_child = bound_invocations._PresealedModelEmbeddingChild(
                binding=historical_binding,
                authority_scope=bound_invocations._scope_from_binding(historical_binding),
                purpose=MODEL_EMBED_QUERY_PURPOSE,
            )
            _replace_provider_release(fixture, change_included_artifact=False)
            current_runtime = _load_runtime(fixture)
            current_binding = _resolve_binding(fixture, current_runtime)
            compatible_binding = _resolve_compatible_model_embedding_operation_binding(
                home=fixture.app_home,
                runtime_snapshot=current_runtime,
                binding=current_binding,
                expected_vector_space_digest=historical_binding.vector_space_digest,
            )
            fresh_child = bound_invocations._PresealedModelEmbeddingChild(
                binding=compatible_binding,
                authority_scope=bound_invocations._scope_from_binding(compatible_binding),
                purpose=MODEL_EMBED_QUERY_PURPOSE,
            )
            mounted = mount_plugin_runtime(
                home=fixture.app_home,
                loading_result=current_runtime,
                source_roots=(fixture.plugin_source_root,),
            )
            self.addCleanup(lambda: asyncio.run(mounted.stop()))

            current = bound_invocations._inspect_current_embedding_child(
                app_home=fixture.app_home,
                plugin_source_roots=(fixture.plugin_source_root,),
                child=fresh_child,
                _mounted_runtime=mounted,
                _own_runtime=self.enterContext,
            )
            stale = bound_invocations._inspect_current_embedding_child(
                app_home=fixture.app_home,
                plugin_source_roots=(fixture.plugin_source_root,),
                child=stale_child,
                _own_runtime=self.enterContext,
            )

            self.assertIs(
                current.state,
                bound_invocations._CurrentEmbeddingChildState.READY,
            )
            self.assertIsNotNone(current.runtime)
            self.assertEqual(current._binding_seal.binding, fresh_child.binding)
            for _ in range(2):
                current = bound_invocations._inspect_current_embedding_child(
                    app_home=fixture.app_home,
                    plugin_source_roots=(fixture.plugin_source_root,),
                    child=fresh_child,
                    _previous=current,
                    _mounted_runtime=mounted,
                    _own_runtime=self.enterContext,
                )
                self.assertIs(current.state, bound_invocations._CurrentEmbeddingChildState.READY)
            self.assertIs(
                stale.state,
                bound_invocations._CurrentEmbeddingChildState.DENIED,
            )
            self.assertIsNone(stale.runtime)
            self.assertEqual(fixture.provider_call_count, 0)

    def test_scoped_and_legacy_bindings_reconstruct_from_their_fields(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            arranged = _arrange_replaced_provider(Path(tmpdir))
            legacy_binding = _resolve_historical_binding(arranged)
            init_fields = tuple(
                item for item in fields(ModelEmbeddingOperationBindingContext) if item.init
            )

            self.assertEqual(
                tuple(signature(ModelEmbeddingOperationBindingContext).parameters),
                tuple(item.name for item in init_fields),
            )
            for label, binding in (
                ("scoped", arranged.current_binding),
                ("legacy", legacy_binding),
            ):
                with self.subTest(binding=label):
                    self.assertNotEqual(
                        binding.vector_space.payload["provider_artifact_digest"],
                        binding.provider_runtime_artifact_revision,
                    )
                    reconstructed = ModelEmbeddingOperationBindingContext(
                        **{item.name: getattr(binding, item.name) for item in init_fields}
                    )
                    replaced = replace(binding)

                    self.assertEqual(reconstructed, binding)
                    self.assertEqual(reconstructed.payload, binding.payload)
                    self.assertEqual(reconstructed.digest, binding.digest)
                    self.assertEqual(replaced, binding)
                    self.assertEqual(replaced.payload, binding.payload)
                    self.assertEqual(replaced.digest, binding.digest)

            for field_name in ("provider_id", "provider_plugin_id", "model_id"):
                with (
                    self.subTest(mismatched_vector_identity=field_name),
                    self.assertRaises(ModelEmbeddingBindingError),
                ):
                    replace(arranged.current_binding, **{field_name: "fixture.other"})

    def test_unrelated_release_change_preserves_exact_historical_vector_space(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            arranged = _arrange_replaced_provider(Path(tmpdir))

            historical_revision = arranged.historical_vector_space.payload[
                "provider_artifact_digest"
            ]
            current_revision = arranged.artifact_facet.runtime_artifact_revision
            self.assertNotEqual(current_revision, historical_revision)
            self.assertNotEqual(
                arranged.artifact_facet.provider_artifact_digest,
                historical_revision,
            )
            self.assertNotEqual(
                arranged.current_vector_space.digest,
                arranged.historical_vector_space.digest,
            )
            self.assertEqual(arranged.artifact_facet.artifact_paths, ("runtime.py",))
            self.assertEqual(
                arranged.current_vector_space.payload["provider_artifact_digest"],
                arranged.artifact_facet.provider_artifact_digest,
            )
            self.assertEqual(
                _activation_event_for_revision(
                    arranged.fixture,
                    historical_revision,
                ).payload["provider_runtime_artifacts"],
                [],
            )

            historical_stage = verify_plugin_runtime_artifact_stage(
                app_home=arranged.fixture.app_home,
                plugin_id=FIXTURE_PROVIDER_PLUGIN_ID,
                runtime_artifact_revision=historical_revision,
            )
            current_stage = verify_plugin_runtime_artifact_stage(
                app_home=arranged.fixture.app_home,
                plugin_id=FIXTURE_PROVIDER_PLUGIN_ID,
                runtime_artifact_revision=current_revision,
            )
            self.assertEqual(
                _artifact_digest(historical_stage.artifacts, "runtime.py"),
                _artifact_digest(current_stage.artifacts, "runtime.py"),
            )

            compatible = _resolve_historical_vector_space(arranged)

            self.assertEqual(compatible, arranged.historical_vector_space)
            self.assertEqual(
                compatible.digest,
                arranged.historical_vector_space.digest,
            )
            compatible_binding = _resolve_historical_binding(arranged)
            self.assertEqual(
                compatible_binding.vector_space,
                arranged.historical_vector_space,
            )
            self.assertEqual(
                compatible_binding.vector_space_digest,
                arranged.historical_vector_space.digest,
            )
            self.assertEqual(
                compatible_binding.provider_activated_manifest_digest,
                arranged.current_binding.provider_activated_manifest_digest,
            )
            self.assertEqual(
                compatible_binding.provider_runtime_artifact_revision,
                arranged.current_binding.provider_runtime_artifact_revision,
            )

    def test_shared_source_edit_preserves_unchanged_embedding_semantics(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            arranged = _arrange_replaced_provider(
                Path(tmpdir),
                change_included_artifact=True,
            )
            self.assertEqual(
                _resolve_historical_vector_space(arranged), arranged.historical_vector_space
            )
            self.assertEqual(
                _resolve_historical_binding(arranged).vector_space, arranged.historical_vector_space
            )

    def test_scoped_generation_survives_a_later_shared_source_edit(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            arranged = _arrange_replaced_provider(Path(tmpdir))
            historical = arranged.current_vector_space
            _replace_provider_release(arranged.fixture, change_included_artifact=True)
            runtime = _load_runtime(arranged.fixture)
            current = _resolve_binding(arranged.fixture, runtime)
            result = resolve_compatible_model_embedding_vector_space(
                app_home=arranged.fixture.app_home,
                runtime_snapshot=runtime,
                current_vector_space=current.vector_space,
                artifact_facet=_embedding_artifact_facet(runtime),
                expected_vector_space_digest=historical.digest,
            )
            self.assertEqual(result, historical)

    def test_legacy_activation_without_runtime_revision_is_skipped(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            arranged = _arrange_replaced_provider(Path(tmpdir))
            _append_legacy_activation_without_runtime_revision(arranged.fixture)

            compatible = _resolve_historical_vector_space(arranged)

            self.assertEqual(compatible, arranged.historical_vector_space)

    def test_pre_feature_activation_evidence_is_accepted_for_prior_manifest(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(Path(tmpdir))
            historical_manifest_digest = "sha256:" + "a" * 64
            current_manifest_digest = "sha256:" + "b" * 64
            with closing(connect_database(database_path(app_home))) as connection:
                store = SQLiteEventStore(connection)
                historical = store.append(
                    event_type=PLUGIN_ACTIVATION_SUCCEEDED_EVENT_TYPE,
                    actor_id=None,
                    source=PLUGIN_EVENT_SOURCE,
                    payload={
                        "plugin_id": FIXTURE_PROVIDER_PLUGIN_ID,
                        "manifest_digest": historical_manifest_digest,
                        "runtime_artifact_revision": "sha256:" + "c" * 64,
                    },
                )
                current = store.append(
                    event_type=PLUGIN_ACTIVATION_SUCCEEDED_EVENT_TYPE,
                    actor_id=None,
                    source=PLUGIN_EVENT_SOURCE,
                    payload={
                        "plugin_id": FIXTURE_PROVIDER_PLUGIN_ID,
                        "manifest_digest": current_manifest_digest,
                        "runtime_artifact_revision": "sha256:" + "d" * 64,
                        "provider_runtime_artifacts": [
                            {
                                "provider_id": FIXTURE_PROVIDER_ID,
                                "capability_name": MODEL_EMBED_CAPABILITY_NAME,
                                "artifact_paths": ["runtime.py"],
                            }
                        ],
                    },
                )
                connection.commit()

            candidates = read_distinct_plugin_runtime_fallback_events(
                database_path(app_home),
                event_types=(PLUGIN_ACTIVATION_SUCCEEDED_EVENT_TYPE,),
                event_source=PLUGIN_EVENT_SOURCE,
                plugin_id=FIXTURE_PROVIDER_PLUGIN_ID,
                current_manifest_digest=current_manifest_digest,
                limit=4_097,
            )

            self.assertLess(historical.sequence, current.sequence)
            self.assertEqual(tuple(event.id for event in candidates), (historical.id,))

    def test_absent_evidence_after_explicit_marker_denies_historical_candidate(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            arranged = _arrange_replaced_provider(Path(tmpdir))
            historical_revision = arranged.historical_vector_space.payload[
                "provider_artifact_digest"
            ]
            historical_event = _activation_event_for_revision(
                arranged.fixture,
                historical_revision,
            )
            _append_activation_with_provider_artifact_evidence(
                arranged.fixture,
                runtime_artifact_revision=historical_revision,
                manifest_digest=historical_event.payload["manifest_digest"],
                evidence=_MISSING,
            )

            with self.assertRaises(ModelEmbeddingProviderArtifactCompatibilityError):
                _resolve_historical_vector_space(arranged)

    def test_scoped_activation_cannot_be_reinterpreted_as_whole_runtime_fallback(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            arranged = _arrange_replaced_provider(Path(tmpdir))
            synthesized = _vector_space_with_artifact_digest(
                arranged.current_vector_space,
                arranged.artifact_facet.runtime_artifact_revision,
            )

            with self.assertRaises(ModelEmbeddingProviderArtifactCompatibilityError):
                _resolve_expected_vector_space(arranged, synthesized.digest)

    def test_same_manifest_absent_evidence_is_not_treated_as_pre_feature(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            arranged = _arrange_replaced_provider(Path(tmpdir))
            current_revision = arranged.artifact_facet.runtime_artifact_revision
            _append_activation_with_provider_artifact_evidence(
                arranged.fixture,
                runtime_artifact_revision=current_revision,
                manifest_digest=arranged.artifact_facet.activated_manifest_digest,
                evidence=_MISSING,
            )

            with self.assertRaises(ModelEmbeddingProviderArtifactCompatibilityError):
                _resolve_historical_vector_space(arranged)

    def test_same_manifest_empty_evidence_is_not_treated_as_fallback(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            arranged = _arrange_replaced_provider(Path(tmpdir))
            current_revision = arranged.artifact_facet.runtime_artifact_revision
            _append_activation_with_provider_artifact_evidence(
                arranged.fixture,
                runtime_artifact_revision=current_revision,
                manifest_digest=arranged.artifact_facet.activated_manifest_digest,
                evidence=[],
            )

            with self.assertRaises(ModelEmbeddingProviderArtifactCompatibilityError):
                _resolve_historical_vector_space(arranged)

    def test_malformed_fallback_evidence_denies_valid_historical_candidate(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            arranged = _arrange_replaced_provider(Path(tmpdir))
            _append_activation_with_provider_artifact_evidence(
                arranged.fixture,
                runtime_artifact_revision=arranged.artifact_facet.runtime_artifact_revision,
                manifest_digest=arranged.artifact_facet.activated_manifest_digest,
                evidence={},
            )

            with self.assertRaises(ModelEmbeddingProviderArtifactCompatibilityError):
                _resolve_historical_vector_space(arranged)

    def test_duplicate_provider_artifact_evidence_keys_deny_historical_candidate(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            arranged = _arrange_replaced_provider(Path(tmpdir))
            current_event = _activation_event_for_revision(
                arranged.fixture,
                arranged.artifact_facet.runtime_artifact_revision,
            )
            self.assertNotEqual(current_event.payload["provider_runtime_artifacts"], [])
            _append_activation_payload_with_duplicate_top_level_key(
                arranged.fixture,
                payload=current_event.payload,
                duplicate_key="provider_runtime_artifacts",
                duplicate_value=[],
            )

            with self.assertRaises(ModelEmbeddingProviderArtifactCompatibilityError):
                _resolve_historical_vector_space(arranged)

    def test_duplicate_plugin_id_keys_deny_in_either_direction(self) -> None:
        for selected_plugin_first in (True, False):
            with (
                self.subTest(selected_plugin_first=selected_plugin_first),
                tempfile.TemporaryDirectory() as tmpdir,
            ):
                arranged = _arrange_replaced_provider(Path(tmpdir))
                current_event = _activation_event_for_revision(
                    arranged.fixture,
                    arranged.artifact_facet.runtime_artifact_revision,
                )
                payload = dict(current_event.payload)
                payload["plugin_id"] = (
                    FIXTURE_PROVIDER_PLUGIN_ID
                    if selected_plugin_first
                    else "fixture.other_provider"
                )
                _append_activation_payload_with_duplicate_top_level_key(
                    arranged.fixture,
                    payload=payload,
                    duplicate_key="plugin_id",
                    duplicate_value=(
                        "fixture.other_provider"
                        if selected_plugin_first
                        else FIXTURE_PROVIDER_PLUGIN_ID
                    ),
                )

                with self.assertRaises(ModelEmbeddingProviderArtifactCompatibilityError):
                    _resolve_historical_vector_space(arranged)

    def test_malformed_nonnull_revision_denies_valid_historical_candidate(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            arranged = _arrange_replaced_provider(Path(tmpdir))
            _append_activation_with_provider_artifact_evidence(
                arranged.fixture,
                runtime_artifact_revision="not-a-runtime-revision",
                manifest_digest="sha256:" + "e" * 64,
                evidence=[],
            )

            with self.assertRaises(ModelEmbeddingProviderArtifactCompatibilityError):
                _resolve_historical_vector_space(arranged)

    def test_malformed_nonnull_revision_with_scoped_evidence_denies_candidate(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            arranged = _arrange_replaced_provider(Path(tmpdir))
            _append_activation_with_provider_artifact_evidence(
                arranged.fixture,
                runtime_artifact_revision="not-a-runtime-revision",
                manifest_digest="sha256:" + "e" * 64,
                evidence=[
                    {
                        "provider_id": FIXTURE_PROVIDER_ID,
                        "capability_name": MODEL_EMBED_CAPABILITY_NAME,
                        "artifact_paths": ["runtime.py"],
                    }
                ],
            )

            with self.assertRaises(ModelEmbeddingProviderArtifactCompatibilityError):
                _resolve_historical_vector_space(arranged)

    def test_malformed_manifest_digest_denies_valid_historical_candidate(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            arranged = _arrange_replaced_provider(Path(tmpdir))
            _append_activation_with_provider_artifact_evidence(
                arranged.fixture,
                runtime_artifact_revision=arranged.artifact_facet.runtime_artifact_revision,
                manifest_digest="not-a-manifest-digest",
                evidence=[],
            )

            with self.assertRaises(ModelEmbeddingProviderArtifactCompatibilityError):
                _resolve_historical_vector_space(arranged)

    def test_duplicate_activation_history_does_not_exhaust_candidate_bound(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            arranged = _arrange_replaced_provider(
                Path(tmpdir), activation_payloads=lambda payload: (payload for _ in range(4_097))
            )

            compatible = _resolve_historical_vector_space(arranged)

            self.assertEqual(compatible, arranged.historical_vector_space)

    def test_exact_distinct_candidate_bound_remains_available(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            arranged = _arrange_replaced_provider(
                Path(tmpdir),
                activation_payloads=lambda payload: (
                    payload | {"runtime_artifact_revision": f"sha256:{index:064x}"}
                    for index in range(1, 4_095)
                ),
            )

            compatible = _resolve_historical_vector_space(arranged)

            self.assertEqual(compatible, arranged.historical_vector_space)

    def test_distinct_candidate_history_remains_bounded(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            arranged = _arrange_replaced_provider(
                Path(tmpdir),
                activation_payloads=lambda payload: (
                    payload | {"runtime_artifact_revision": f"sha256:{index:064x}"}
                    for index in range(4_096)
                ),
            )

            with self.assertRaises(ModelEmbeddingProviderArtifactCompatibilityError):
                _resolve_historical_vector_space(arranged)

    def test_missing_historical_stage_fails_closed(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            arranged = _arrange_replaced_provider(Path(tmpdir))
            historical_revision = arranged.historical_vector_space.payload[
                "provider_artifact_digest"
            ]
            historical_stage = verify_plugin_runtime_artifact_stage(
                app_home=arranged.fixture.app_home,
                plugin_id=FIXTURE_PROVIDER_PLUGIN_ID,
                runtime_artifact_revision=historical_revision,
            )
            historical_stage.root_path.rename(
                historical_stage.root_path.with_name("missing-historical-stage")
            )

            with self.assertRaises(ModelEmbeddingProviderArtifactCompatibilityError):
                _resolve_historical_vector_space(arranged)

    def test_corrupted_historical_stage_fails_closed(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            arranged = _arrange_replaced_provider(Path(tmpdir))
            historical_revision = arranged.historical_vector_space.payload[
                "provider_artifact_digest"
            ]
            historical_stage = verify_plugin_runtime_artifact_stage(
                app_home=arranged.fixture.app_home,
                plugin_id=FIXTURE_PROVIDER_PLUGIN_ID,
                runtime_artifact_revision=historical_revision,
            )
            runtime_path = historical_stage.root_path / "runtime.py"
            historical_stage.root_path.chmod(0o700)
            runtime_path.chmod(0o600)
            runtime_path.write_text("CORRUPTED = True\n", encoding="utf-8")

            with self.assertRaises(ModelEmbeddingProviderArtifactCompatibilityError):
                _resolve_historical_vector_space(arranged)

    def test_other_vector_space_leaf_mismatch_fails_closed(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            arranged = _arrange_replaced_provider(Path(tmpdir))
            for field, value in (
                ("revision_id", "different-model-revision"),
                ("dimensions", 37),
                ("query_preprocessing_id", "changed.query.v2"),
                ("document_preprocessing_id", "changed.document.v2"),
                ("model_id", "another-model"),
                ("provider_id", "another.embedding.provider"),
            ):
                with self.subTest(field=field):
                    payload = dict(arranged.historical_vector_space.payload)
                    payload[field] = value
                    mismatched = ModelEmbeddingVectorSpace.from_payload(payload)
                    with self.assertRaises(ModelEmbeddingProviderArtifactCompatibilityError):
                        _resolve_expected_vector_space(arranged, mismatched.digest)


def _arrange_replaced_provider(
    root: Path,
    *,
    change_included_artifact: bool = False,
    activation_payloads=None,
) -> _ReplacedProviderFixture:
    fixture = build_model_embedding_fixture(root)
    historical_runtime = _load_runtime(fixture)
    historical_binding = _resolve_binding(fixture, historical_runtime)
    historical_revision = historical_binding.provider_runtime_artifact_revision
    if historical_binding.vector_space.payload["provider_artifact_digest"] != historical_revision:
        raise AssertionError("legacy fixture did not bind the whole runtime artifact")
    if activation_payloads is not None:
        event = _activation_event_for_revision(fixture, historical_revision)
        _append_activation_payloads(fixture, activation_payloads(dict(event.payload)))

    _replace_provider_release(
        fixture,
        change_included_artifact=change_included_artifact,
    )
    current_runtime = _load_runtime(fixture)
    current_binding = _resolve_binding(fixture, current_runtime)
    artifact_facet = _embedding_artifact_facet(current_runtime)
    return _ReplacedProviderFixture(
        fixture=fixture,
        historical_vector_space=historical_binding.vector_space,
        current_runtime=current_runtime,
        current_binding=current_binding,
        artifact_facet=artifact_facet,
    )


def _replace_provider_release(
    fixture: ModelEmbeddingProviderFixture,
    *,
    change_included_artifact: bool,
) -> None:
    manifest = json.loads(fixture.provider_manifest_path.read_text(encoding="utf-8"))
    manifest["version"] = "0.1." + str(int(manifest["version"].split(".")[-1]) + 1)
    manifest["runtime_artifacts"] = ["runtime.py", "unrelated.py"]
    manifest["provider_runtime_artifacts"] = [
        {
            "provider_id": FIXTURE_PROVIDER_ID,
            "capability_name": MODEL_EMBED_CAPABILITY_NAME,
            "artifact_paths": ["runtime.py"],
        }
    ]
    fixture.provider_manifest_path.write_text(
        json.dumps(manifest, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    provider_dir = fixture.provider_manifest_path.parent
    (provider_dir / "unrelated.py").write_text(
        "WEB_TOOL_RELEASE = 'unrelated-change'\n",
        encoding="utf-8",
    )
    if change_included_artifact:
        runtime_path = provider_dir / "runtime.py"
        runtime_path.write_text(
            runtime_path.read_text(encoding="utf-8") + "\nEMBEDDING_RELEASE = 'included-change'\n",
            encoding="utf-8",
        )
    with select_core_storage(fixture.app_home) as selected:
        provider = selected.conversation_storage()
        for operation in (install_plugin, enable_plugin, activate_plugin):
            arguments = dict(
                home=fixture.app_home,
                plugin_id=FIXTURE_PROVIDER_PLUGIN_ID,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                storage_provider=provider,
            )
            if operation is not enable_plugin:
                arguments["plugin_source_roots"] = (fixture.plugin_source_root,)
            operation(**arguments)


def _load_runtime(fixture: ModelEmbeddingProviderFixture) -> PluginRuntimeLoadingResult:
    return load_plugin_runtime_providers(
        home=fixture.app_home,
        plugin_source_roots=(fixture.plugin_source_root,),
    )


def _resolve_binding(
    fixture: ModelEmbeddingProviderFixture,
    runtime: PluginRuntimeLoadingResult,
):
    return resolve_model_embedding_operation_binding(
        home=fixture.app_home,
        plugin_source_roots=(fixture.plugin_source_root,),
        runtime_snapshot=runtime,
        caller_plugin_id=FIXTURE_CALLER_PLUGIN_ID,
        provider_id=FIXTURE_PROVIDER_ID,
        model_id=FIXTURE_MODEL_ID,
    )


def _embedding_artifact_facet(
    runtime: PluginRuntimeLoadingResult,
) -> ModelEmbeddingProviderRuntimeArtifactFacet:
    facets = tuple(
        facet
        for facet in runtime.model_embedding_runtime_artifact_facets
        if facet.provider_id == FIXTURE_PROVIDER_ID
        and facet.provider_plugin_id == FIXTURE_PROVIDER_PLUGIN_ID
        and facet.capability_name == MODEL_EMBED_CAPABILITY_NAME
    )
    if len(facets) != 1:
        raise AssertionError("fixture did not publish one embedding artifact facet")
    return facets[0]


def _resolve_historical_vector_space(
    arranged: _ReplacedProviderFixture,
) -> ModelEmbeddingVectorSpace:
    return _resolve_expected_vector_space(
        arranged,
        arranged.historical_vector_space.digest,
    )


def _resolve_expected_vector_space(
    arranged: _ReplacedProviderFixture,
    expected_vector_space_digest: str,
) -> ModelEmbeddingVectorSpace:
    return resolve_compatible_model_embedding_vector_space(
        app_home=arranged.fixture.app_home,
        runtime_snapshot=arranged.current_runtime,
        current_vector_space=arranged.current_vector_space,
        artifact_facet=arranged.artifact_facet,
        expected_vector_space_digest=expected_vector_space_digest,
    )


def _resolve_historical_binding(
    arranged: _ReplacedProviderFixture,
) -> ModelEmbeddingOperationBindingContext:
    return _resolve_compatible_model_embedding_operation_binding(
        home=arranged.fixture.app_home,
        runtime_snapshot=arranged.current_runtime,
        binding=arranged.current_binding,
        expected_vector_space_digest=arranged.historical_vector_space.digest,
    )


def _artifact_digest(artifacts, path: str) -> str:
    return next(artifact.content_digest for artifact in artifacts if artifact.path == path)


def _vector_space_with_artifact_digest(
    vector_space: ModelEmbeddingVectorSpace,
    provider_artifact_digest: str,
) -> ModelEmbeddingVectorSpace:
    payload = dict(vector_space.payload)
    payload["provider_artifact_digest"] = provider_artifact_digest
    return ModelEmbeddingVectorSpace.from_payload(payload)


def _activation_event_for_revision(
    fixture: ModelEmbeddingProviderFixture,
    runtime_artifact_revision: str,
):
    with closing(connect_database(database_path(fixture.app_home))) as connection:
        matches = tuple(
            event
            for event in SQLiteEventStore(connection).list_events()
            if event.event_type == PLUGIN_ACTIVATION_SUCCEEDED_EVENT_TYPE
            and event.source == PLUGIN_EVENT_SOURCE
            and event.payload.get("plugin_id") == FIXTURE_PROVIDER_PLUGIN_ID
            and event.payload.get("runtime_artifact_revision") == runtime_artifact_revision
        )
    if len(matches) != 1:
        raise AssertionError("fixture did not persist one exact activation event")
    return matches[0]


def _append_activation_with_provider_artifact_evidence(
    fixture: ModelEmbeddingProviderFixture,
    *,
    runtime_artifact_revision: str,
    manifest_digest: str,
    evidence,
) -> None:
    with closing(connect_database(database_path(fixture.app_home))) as connection:
        events = tuple(
            event
            for event in SQLiteEventStore(connection).list_events()
            if event.event_type == PLUGIN_ACTIVATION_SUCCEEDED_EVENT_TYPE
            and event.source == PLUGIN_EVENT_SOURCE
            and event.payload.get("plugin_id") == FIXTURE_PROVIDER_PLUGIN_ID
        )
    if not events:
        raise AssertionError("fixture did not persist an activation event")
    payload = dict(events[-1].payload)
    payload["runtime_artifact_revision"] = runtime_artifact_revision
    payload["manifest_digest"] = manifest_digest
    if evidence is _MISSING:
        payload.pop("provider_runtime_artifacts", None)
    else:
        payload["provider_runtime_artifacts"] = evidence
    _append_activation_payloads(fixture, (payload,))


def _append_activation_payloads(fixture, payloads) -> None:
    with closing(connect_database(database_path(fixture.app_home))) as connection:
        store = SQLiteEventStore(connection)
        connection.execute("BEGIN")
        try:
            for payload in payloads:
                store.append(
                    event_type=PLUGIN_ACTIVATION_SUCCEEDED_EVENT_TYPE,
                    actor_id=None,
                    source=PLUGIN_EVENT_SOURCE,
                    payload=payload,
                )
        except Exception:
            connection.rollback()
            raise
        connection.commit()


def _append_activation_payload_with_duplicate_top_level_key(
    fixture: ModelEmbeddingProviderFixture,
    *,
    payload,
    duplicate_key: str,
    duplicate_value,
) -> None:
    payload_json = encode_canonical_json(dict(payload))
    duplicate_entry = encode_canonical_json({duplicate_key: duplicate_value})
    if not payload_json.endswith("}") or not duplicate_entry.startswith("{"):
        raise AssertionError("fixture activation payload was not an object")
    corrupt_payload_json = payload_json[:-1] + "," + duplicate_entry[1:]
    with closing(connect_database(database_path(fixture.app_home))) as connection:
        connection.execute(
            """
            INSERT INTO events (id, event_type, actor_id, source, payload_json)
            VALUES (?, ?, NULL, ?, ?)
            """,
            (
                str(uuid.uuid4()),
                PLUGIN_ACTIVATION_SUCCEEDED_EVENT_TYPE,
                PLUGIN_EVENT_SOURCE,
                corrupt_payload_json,
            ),
        )
        connection.commit()


def _append_legacy_activation_without_runtime_revision(
    fixture: ModelEmbeddingProviderFixture,
) -> None:
    with closing(connect_database(database_path(fixture.app_home))) as connection:
        SQLiteEventStore(connection).append(
            event_type=PLUGIN_ACTIVATION_SUCCEEDED_EVENT_TYPE,
            actor_id=None,
            source=PLUGIN_EVENT_SOURCE,
            payload={
                "plugin_id": FIXTURE_PROVIDER_PLUGIN_ID,
                "version": "0.0.9",
                "manifest_path": str(fixture.provider_manifest_path),
                "manifest_digest": "sha256:" + "0" * 64,
                "provider_runtime_artifacts": [],
            },
        )


if __name__ == "__main__":
    unittest.main()
