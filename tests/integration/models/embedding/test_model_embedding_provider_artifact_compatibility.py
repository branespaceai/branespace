from __future__ import annotations

import json
import tempfile
import unittest
import uuid
from collections.abc import Iterator
from contextlib import closing, contextmanager
from dataclasses import dataclass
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
from branespace.app.services.models.embedding.bindings import (
    ModelEmbeddingOperationBindingContext,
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
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from branespace.data_layer.sqlite.substrate.events.store import (
    read_distinct_plugin_runtime_fallback_events as read_distinct_plugin_runtime_fallback_events,
)
from branespace.kernel.domain.extensions.plugins import (
    PLUGIN_ACTIVATION_SUCCEEDED_EVENT_TYPE,
    PLUGIN_EVENT_SOURCE,
)
from branespace.kernel.domain.governance.commands import LOCAL_CLI_COMMAND_ORIGIN
from branespace.kernel.domain.models.model_embedding import (
    MODEL_EMBED_CAPABILITY_NAME,
    ModelEmbeddingVectorSpace,
)
from tests.support.models.embedding_provider import (
    FIXTURE_CALLER_PLUGIN_ID,
    FIXTURE_MODEL_ID,
    FIXTURE_PROVIDER_ID,
    FIXTURE_PROVIDER_PLUGIN_ID,
    ModelEmbeddingProviderFixture,
    build_model_embedding_fixture,
)

_MISSING = object()


@dataclass(frozen=True)
class _ReplacedProviderFixture:
    fixture: ModelEmbeddingProviderFixture
    historical_vector_space: ModelEmbeddingVectorSpace
    current_runtime: PluginRuntimeLoadingResult
    current_binding: ModelEmbeddingOperationBindingContext
    artifact_facet: ModelEmbeddingProviderRuntimeArtifactFacet

    @property
    def historical_revision(self) -> str:
        return self.historical_vector_space.payload["provider_artifact_digest"]

    def stage(self, revision):
        return verify_plugin_runtime_artifact_stage(
            app_home=self.fixture.app_home,
            plugin_id=FIXTURE_PROVIDER_PLUGIN_ID,
            runtime_artifact_revision=revision,
        )

    @property
    def current_vector_space(self) -> ModelEmbeddingVectorSpace:
        return self.current_binding.vector_space


class ModelEmbeddingProviderArtifactCompatibilityTests(unittest.TestCase):
    def assert_historical_unavailable(self, arranged):
        with self.assertRaises(ModelEmbeddingProviderArtifactCompatibilityError):
            _resolve_historical_vector_space(arranged)

    def assert_current_evidence_rejected(self, evidence):
        with _arrange_replaced_provider() as arranged:
            _append_activation_with_provider_artifact_evidence(
                arranged.fixture,
                runtime_artifact_revision=arranged.artifact_facet.runtime_artifact_revision,
                manifest_digest=arranged.artifact_facet.activated_manifest_digest,
                evidence=evidence,
            )
            self.assert_historical_unavailable(arranged)

    def test_malformed_fallback_evidence_denies_valid_historical_candidate(self) -> None:
        self.assert_current_evidence_rejected({})

    def test_duplicate_activation_history_does_not_exhaust_candidate_bound(self) -> None:
        with _arrange_replaced_provider(
            activation_payloads=lambda payload: (payload for _ in range(4_097))
        ) as arranged:
            compatible = _resolve_historical_vector_space(arranged)

            self.assertEqual(compatible, arranged.historical_vector_space)


@contextmanager
def _arrange_replaced_provider(
    *,
    change_included_artifact: bool = False,
    activation_payloads=None,
) -> Iterator[_ReplacedProviderFixture]:
    with tempfile.TemporaryDirectory() as tmpdir:
        fixture = build_model_embedding_fixture(Path(tmpdir))
        with _load_runtime(fixture) as historical_runtime:
            historical_binding = _resolve_binding(fixture, historical_runtime)
        historical_revision = historical_binding.provider_runtime_artifact_revision
        if (
            historical_binding.vector_space.payload["provider_artifact_digest"]
            != historical_revision
        ):
            raise AssertionError("legacy fixture did not bind the whole runtime artifact")
        if activation_payloads is not None:
            event = _activation_event_for_revision(fixture, historical_revision)
            _append_activation_payloads(fixture, activation_payloads(dict(event.payload)))

        _replace_provider_release(
            fixture,
            change_included_artifact=change_included_artifact,
        )
        with _load_runtime(fixture) as current_runtime:
            current_binding = _resolve_binding(fixture, current_runtime)
            artifact_facet = _embedding_artifact_facet(current_runtime)
            yield _ReplacedProviderFixture(
                fixture=fixture,
                historical_vector_space=historical_binding.vector_space,
                current_runtime=current_runtime,
                current_binding=current_binding,
                artifact_facet=artifact_facet,
            )


def _provider_artifacts():
    return [
        {
            "provider_id": FIXTURE_PROVIDER_ID,
            "capability_name": MODEL_EMBED_CAPABILITY_NAME,
            "artifact_paths": ["runtime.py"],
        }
    ]


def _replace_provider_release(
    fixture: ModelEmbeddingProviderFixture,
    *,
    change_included_artifact: bool,
) -> None:
    manifest = json.loads(fixture.provider_manifest_path.read_text(encoding="utf-8"))
    manifest["version"] = "0.1." + str(int(manifest["version"].split(".")[-1]) + 1)
    manifest["runtime_artifacts"] = ["runtime.py", "unrelated.py"]
    manifest["provider_runtime_artifacts"] = _provider_artifacts()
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
    corrupt_history: bool = False,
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
    if corrupt_history:
        _insert_corrupt_activation(fixture, encode_canonical_json(payload))
    else:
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


def _insert_corrupt_activation(fixture: ModelEmbeddingProviderFixture, corrupt_payload_json: str):
    """Seed invalid history that the current activation writer rejects before a read."""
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


if __name__ == "__main__":
    unittest.main()
