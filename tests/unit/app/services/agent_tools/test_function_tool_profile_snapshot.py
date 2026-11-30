"""Closed metadata copying; these fixtures create no runtime or authority."""

from __future__ import annotations

import unittest
from contextlib import contextmanager
from dataclasses import dataclass, fields, replace
from enum import StrEnum
from pathlib import Path
from types import MappingProxyType, SimpleNamespace
from unittest.mock import patch

from branespace.app.services.agents.tools.preparation import snapshot as subject
from branespace.app.services.governance.connections.lifecycle.storage import connection_read_session
from branespace.kernel.domain.extensions import plugins
from branespace.kernel.domain.model_context.budgets import ModelContextFacts
from branespace.kernel.domain.substrate.json_values import FrozenJsonArray


class CurrentMetadataReadTests(unittest.TestCase):
    def test_selected_phase_failure_never_falls_back_to_unpinned_session(self):
        calls = []

        @contextmanager
        def failed_phase(**options):
            calls.append(options)
            raise RuntimeError("selection_changed")
            yield

        def forbidden_session(**options):
            self.fail("A failed selected read must not reopen without its pin.")

        for coordinate in ("expected_identity", "expected_revision", "expected_history"):
            provider = SimpleNamespace(
                **{coordinate: object()}, phase_session=failed_phase, session=forbidden_session
            )
            with (
                self.subTest(coordinate=coordinate),
                self.assertRaisesRegex(RuntimeError, "selection_changed"),
                connection_read_session(provider),
            ):
                self.fail("Changed selection released metadata.")
        self.assertEqual(len(calls), 3)
        self.assertTrue(all(call["readonly"] for call in calls))

    def test_previously_captured_history_is_passed_to_selected_owner(self):
        history, storage, calls = object(), object(), []

        @contextmanager
        def admitted_read():
            calls.append("admitted")
            try:
                yield storage, object()
            finally:
                calls.append("confirmed")

        @contextmanager
        def phase(**options):
            self.assertIs(options["expected_history"], history)
            self.assertTrue(options["readonly"])
            yield SimpleNamespace(admitted_read=admitted_read)

        with connection_read_session(
            SimpleNamespace(phase_session=phase), expected_history=history
        ) as actual:
            self.assertIs(actual, storage)
            self.assertEqual(calls, ["admitted"])
        self.assertEqual(calls, ["admitted", "confirmed"])


def _dto(cls, **values):
    instance = object.__new__(cls)
    for name, value in values.items():
        object.__setattr__(instance, name, value)
    return instance


def _fixture():
    schemas, _, _, opaque, enums, roots = subject._schema()
    classes = {cls.__name__: cls for cls in schemas}
    classes.update({cls.__name__: cls for cls in (*opaque, *enums)})

    def dto(name, /, **values):
        return _dto(classes[name], **values)

    digest = "sha256:" + "a" * 64
    provider = dto(
        "ActiveCapabilityProviderDescriptor",
        provider_id="agent.provider",
        provider_plugin_id="test.agent",
        capability_name="agent.run",
        risk_class=classes["RiskClass"].HIGH,
    )
    activation = dto(
        "ActivatedPluginManifestDigest",
        plugin_id="test.agent",
        manifest_digest=digest,
        runtime_artifact_revision=digest,
    )
    sidecar = dto(
        "ProviderContractSidecarResult",
        **dict(
            zip(
                schemas[classes["ProviderContractSidecarResult"]],
                (
                    "agent.provider",
                    "test.agent",
                    "agent.run",
                    digest,
                    digest,
                    "test.steward",
                    "test.contract",
                    digest,
                ),
                strict=True,
            )
        ),
    )
    recipe = classes["AgentRunSequentialWorkerLaunchRecipe"](
        provider_id="agent.provider",
        provider_plugin_id="test.agent",
        activated_manifest_digest=digest,
        runtime_artifact_revision=digest,
        runtime_artifact_paths=("runtime.py",),
        staged_module_name="runtime",
        handler_name="run",
    )
    requirement = classes["AgentRunSequentialRuntimeRequirementDescriptor"](
        provider_id="agent.provider", provider_plugin_id="test.agent"
    )
    registration = dto(
        "AgentRunSequentialWorkerHandlerRegistration",
        provider_id="agent.provider",
        provider_plugin_id="test.agent",
        capability_name="agent.run",
    )
    facet = dto(
        "AgentRunSequentialWorkerRuntimeFacet",
        _provider=provider,
        _requirement=requirement,
        _recipe=recipe,
        _handler_registration=registration,
    )
    load = classes["PluginRuntimeLoadResult"](
        plugin_id="test.agent", state=classes["PluginRuntimeLoadState"].LOADED, detail="loaded"
    )
    role = dto(
        "_SequentialAgentRoleEvidence",
        facet=facet,
        provider_snapshot=provider,
        activation=activation,
        activation_snapshot=activation,
        load_result=load,
        load_result_snapshot=load,
        runtime_requirement=requirement,
        runtime_requirement_snapshot=requirement,
        worker_recipe=recipe,
        worker_recipe_snapshot=recipe,
        contract_sidecar=sidecar,
        contract_sidecar_snapshot=sidecar,
        handler_registration=registration,
        handler_registration_snapshot=registration,
        plugin_version="1.0.0",
    )
    handler = classes["ProviderHandlerReference"](
        "model.provider", "test.model", "model.infer", lambda request: None
    )
    mount = object.__new__(classes["MountedPluginRuntime"])
    generation = object.__new__(classes["PluginRuntimeLoadingResult"])
    scope = dto(
        "ModelToolsAuthorityScope",
        schema_id="fixture.scope",
        payload=MappingProxyType({"model": {"model_id": "test-model"}}),
    )
    context = dto(
        "ModelInferenceProviderBindingContext",
        state="ready",
        downstream_required=False,
        execution_profile="fixture",
        binding_digest=digest,
        primary=None,
        downstream=None,
        bindings=(),
    )
    model = dto(
        "PreparedFunctionToolModel",
        provider=provider,
        provider_activation=activation,
        provider_contract=sidecar,
        authority_scope=scope,
        binding_context=context,
        model_compatibility_digest=digest,
        reviewed_scope=None,
        handler=handler,
        model_options_observation_digest=digest,
        generation=generation,
        mounted_runtime=mount,
    )
    capabilities = dto(
        "PluginCapabilities", contracts=(), provides=(), requires=(), contract_requirements=()
    )
    manifest_fields = {field.name: () for field in fields(classes["PluginManifest"])}
    manifest_fields.update(
        id="test.agent",
        name="Test",
        version="1.0.0",
        type="runtime",
        entrypoints=MappingProxyType({"runtime": "runtime:register"}),
        capabilities=capabilities,
        domain_record_authority=None,
        settings_schema=MappingProxyType({"choices": FrozenJsonArray(iter(["a"]))}),
    )
    manifest = dto("PluginManifest", **manifest_fields)
    activated = dto(
        "ActivatedPluginManifest",
        plugin_id="test.agent",
        name="Test",
        version="1.0.0",
        manifest_path=Path("/fixture/plugin.json"),
        manifest_digest=digest,
        manifest=manifest,
        runtime_artifact_revision=digest,
    )
    agent = dto(
        "PreparedFunctionToolAgent",
        caller_activation=activated,
        worker_facet_digest=digest,
        role=role,
        model=model,
        generation=generation,
        mounted_runtime=mount,
    )
    document_fields = {
        field.name: None
        for field in fields(classes["SequentialAgentRunFunctionToolPresetDocument"])
    }
    document_fields.update(
        display_name="Profile",
        function_tool_bindings=dto("SavedToolBindingSet", bindings=()),
        memory_mode=classes["SequentialAgentRunMemoryMode"].DISABLED,
        execution_profile="fixture",
    )
    record = dto(
        "SequentialAgentRunCompositionPresetRecord",
        preset_id="profile",
        document=dto("SequentialAgentRunFunctionToolPresetDocument", **document_fields),
        revision="revision",
        status=classes["AgentRunCompositionPresetStatus"].ACTIVE,
        created_at="2026-09-15T00:00:00Z",
        updated_at="2026-09-15T00:00:00Z",
        deleted_at=None,
    )
    settings = dto(
        "AgentRunSequentialWorkerSettings", payload=MappingProxyType({"nested": [1, {"x": "a"}]})
    )
    return (record, agent, settings, "computer.reference", None, None, (), (activated,))


class _LayoutMode(StrEnum):
    GRID = "grid"
    LIST = "list"


@dataclass(frozen=True)
class _Layout:
    mode: _LayoutMode
    children: tuple[_Layout, ...] = ()


type _Layouts = tuple[_Layout | None, ...]


@dataclass(frozen=True)
class _ExtendedManifest(plugins.PluginManifest):
    layouts: _Layouts = ()


class ProfileMetadataSnapshotTests(unittest.TestCase):
    def test_manifest_schema_change_alone_supports_new_nested_declarations(self):
        original = _fixture()
        activation = original[7][0]
        leaf = _Layout(_LayoutMode.GRID)
        manifest = _ExtendedManifest(
            **{
                field.name: getattr(activation.manifest, field.name)
                for field in fields(activation.manifest)
            },
            layouts=(None, _Layout(_LayoutMode.LIST, (leaf,))),
        )
        object.__setattr__(activation, "manifest", manifest)

        # Rebuild the process-local index against the simulated next Core schema.
        for cache in (subject._schema, subject._schema_index):
            cache.cache_clear()
            self.addCleanup(cache.cache_clear)
        with patch.object(plugins, "PluginManifest", _ExtendedManifest):
            for retained in (True, False):
                with self.subTest(retained=retained):
                    snapshot = subject.capture_profile_metadata(*original, retained=retained)
                    acquired = snapshot.materialize()
                    captured = acquired[7][0].manifest.layouts[1].children[0]
                    self.assertIsNot(captured, leaf)
                    self.assertIs(captured.mode, _LayoutMode.GRID)
                    snapshot.require_matches(*acquired)
                    object.__setattr__(captured, "mode", _LayoutMode.LIST)
                    with self.assertRaises(subject._ProfileMetadataUnavailable):
                        snapshot.require_matches(*acquired)
                    snapshot.require_matches(*original)

            class UndeclaredLayout(_Layout):
                pass

            object.__setattr__(manifest, "settings_schema", {"layout": UndeclaredLayout(leaf.mode)})
            for retained in (True, False):
                with (
                    self.subTest(retained=retained),
                    self.assertRaises(subject._ProfileMetadataUnavailable),
                ):
                    subject.capture_profile_metadata(*original, retained=retained)

    def test_workspace_and_file_preview_declarations_survive_profile_permission_preparation(self):
        from branespace.kernel.domain.extensions.plugin_views import (
            PluginViewAgentAccess,
            PluginViewFileSubject,
            PluginViewResourceDeclaration,
            PluginViewTypeDeclaration,
        )

        workspace = PluginViewTypeDeclaration(
            view_type_id="scene.workspace.v1",
            title="Studio",
            description="Edit a scene.",
            script_path="web/studio.js",
            record_access=(),
            bridge_version=6,
            resources=(PluginViewResourceDeclaration("palette", "web/palette.json", "data"),),
            agent_access=PluginViewAgentAccess("scene.describe.v1", "scene.propose.v1"),
        )
        preview = PluginViewTypeDeclaration(
            view_type_id="scene.preview.v1",
            title="Preview",
            description="View a scene.",
            script_path="web/preview.js",
            record_access=(),
            bridge_version=7,
            placement="contextual",
            subject_access=(
                PluginViewFileSubject(
                    "file_version", "application/octet-stream", (".scene",), "SCENE", 1024
                ),
            ),
        )
        original = _fixture()
        object.__setattr__(original[7][0].manifest, "view_types", (workspace, preview))
        for retained in (True, False):
            with self.subTest(retained=retained):
                snapshot = subject.capture_profile_metadata(*original, retained=retained)
                acquired = snapshot.materialize()
                studio, card = acquired[7][0].manifest.view_types
                snapshot.require_matches(*acquired)
                for actual, expected, field in (
                    (studio.resources[0], workspace.resources[0], "path"),
                    (studio.agent_access, workspace.agent_access, "propose"),
                    (card.subject_access[0], preview.subject_access[0], "magic"),
                ):
                    self.assertEqual(actual, expected)
                    self.assertIsNot(actual, expected)
                    object.__setattr__(actual, field, "changed")
                    with self.assertRaises(subject._ProfileMetadataUnavailable):
                        snapshot.require_matches(*acquired)
                    object.__setattr__(actual, field, getattr(expected, field))
                snapshot.require_matches(*original)

    def test_contextual_view_metadata_is_detached_and_changes_are_detected(self):
        from branespace.kernel.domain.capabilities.contract_declarations import (
            CapabilityContractReference,
        )
        from branespace.kernel.domain.extensions.plugin_views import (
            PluginViewOperationDeclaration,
            PluginViewSubjectAccessDeclaration,
            PluginViewToolResultAccessDeclaration,
        )

        reference = CapabilityContractReference(
            "test.steward", "records.dml.v1", "sha256:" + "a" * 64
        )
        declarations = (
            PluginViewSubjectAccessDeclaration("domain_record", "crm.contact.v2"),
            PluginViewOperationDeclaration(
                "records.read", "test.provider", "records.dml", reference
            ),
            PluginViewToolResultAccessDeclaration(
                "test.provider", "records.dml", reference, "result"
            ),
        )
        original = _fixture()
        object.__setattr__(original[2], "payload", {"view_metadata": declarations})
        snapshot = subject.capture_profile_metadata(*original)
        first, second = snapshot.materialize(), snapshot.materialize()
        for index, declaration in enumerate(declarations):
            captured = first[2].payload["view_metadata"][index]
            self.assertEqual(captured, declaration)
            self.assertIsNot(captured, declaration)
            self.assertIsNot(captured, second[2].payload["view_metadata"][index])
        for index, name in enumerate(("record_type_id", "operation_id", "response_field")):
            fresh = snapshot.materialize()
            object.__setattr__(fresh[2].payload["view_metadata"][index], name, "changed")
            with self.assertRaises(subject._ProfileMetadataUnavailable):
                snapshot.require_matches(*fresh)
        snapshot.require_matches(*second)

    def test_immutable_snapshot_carrier_rejects_object_setattr(self):
        snapshot = subject.capture_profile_metadata(*_fixture())
        for name in ("_tree", "_leaves", "_nodes"):
            with self.subTest(name=name), self.assertRaises(AttributeError):
                object.__setattr__(snapshot, name, ())
        with self.assertRaises(TypeError):
            snapshot[0] = ()
        snapshot.require_matches(*snapshot.materialize())

    def test_real_native_and_typed_profile_metadata_acquisitions_are_detached(self):
        from branespace.app.services.agents.tools.preparation.profile import (
            prepare_function_tool_profile,
        )
        from tests.integration.agents.function_tool_preparation.profiles.test_preparation import (
            FunctionToolProfilePreparationTests,
        )

        case = FunctionToolProfilePreparationTests()
        self.addCleanup(case.doCleanups)
        harness = case.harness(native=True)
        prepared = prepare_function_tool_profile(**case.arguments(harness))
        snapshot = subject.capture_profile_metadata(
            prepared.record,
            prepared.agent,
            prepared.worker_settings,
            prepared.computer_resource_reference,
            prepared.image_generation,
            prepared.web_search,
            prepared.projections,
            prepared._manifests,
        )
        first, second = snapshot.materialize(), snapshot.materialize()
        self.assertIsNotNone(first[4])
        self.assertIsNotNone(first[5])
        self.assertEqual(len(first[6]), 1)
        snapshot.require_matches(*first)
        self.assertIs(first[4].resolved.handler, prepared.image_generation.resolved.handler)
        self.assertIs(first[4].resolved.resolver, prepared.image_generation.resolved.resolver)
        schema = first[6][0].family.request_projection.arguments_schema
        expected_digest = second[6][0].family.request_projection.arguments_schema.digest
        object.__setattr__(schema, "digest", "forged")
        object.__setattr__(first[4].binding, "payload", MappingProxyType({"forged": True}))
        with self.assertRaises(subject._ProfileMetadataUnavailable):
            snapshot.require_matches(*first)
        snapshot.require_matches(*second)
        self.assertEqual(
            second[6][0].family.request_projection.arguments_schema.digest, expected_digest
        )
        self.assertEqual(harness.requests(), [])
        self.assertFalse(harness.computer_calls.exists())
        repeated = list(second)
        repeated[6] = tuple(replace(second[6][0]) for _ in range(40))
        shared = subject.capture_profile_metadata(*repeated)
        self.assertLess(len(shared._nodes) - len(snapshot._nodes), 80)
        acquired = shared.materialize()
        shared.require_matches(*acquired)
        self.assertIs(acquired[6][0].provider_contribution, acquired[6][-1].provider_contribution)
        self.assertIs(acquired[6][0].family, acquired[6][-1].family)
        object.__setattr__(acquired[6][0].provider_contribution, "plugin_id", "forged")
        with self.assertRaises(subject._ProfileMetadataUnavailable):
            shared.require_matches(*acquired)
        shared.require_matches(*shared.materialize())

    def test_each_acquisition_is_detached_and_preserves_operational_identity(self):
        original = _fixture()
        snapshot = subject.capture_profile_metadata(*original)
        first, second = snapshot.materialize(), snapshot.materialize()
        snapshot.require_matches(*first)
        snapshot.require_matches(*second)
        path = original[7][0].manifest_path
        self.assertIs(type(first[7][0].manifest_path), type(path))
        self.assertEqual(first[7][0].manifest_path, path)
        self.assertIsNot(first[0], second[0])
        self.assertIsNot(first[1].role, second[1].role)
        self.assertIsNot(
            first[1].role.worker_recipe_snapshot, second[1].role.worker_recipe_snapshot
        )
        self.assertIs(first[1].role.worker_recipe, original[1].role.worker_recipe)
        self.assertIs(first[1].role.facet, original[1].role.facet)
        self.assertIs(first[1].model.handler, original[1].model.handler)
        self.assertIs(first[1].generation, original[1].generation)
        first[2].payload["nested"][1]["x"] = "changed"
        object.__setattr__(first[7][0].manifest.settings_schema["choices"], "_values", ("changed",))
        self.assertEqual(second[2].payload["nested"][1]["x"], "a")
        self.assertEqual(tuple(second[7][0].manifest.settings_schema["choices"]), ("a",))
        with self.assertRaises(subject._ProfileMetadataUnavailable):
            snapshot.require_matches(*first)
        snapshot.require_matches(*second)

    def test_source_dto_mutation_does_not_change_future_acquisitions(self):
        original = _fixture()
        snapshot = subject.capture_profile_metadata(*original)
        object.__setattr__(original[7][0].manifest, "name", "forged")
        with self.assertRaises(subject._ProfileMetadataUnavailable):
            snapshot.require_matches(*original)
        self.assertEqual(snapshot.materialize()[7][0].manifest.name, "Test")

    def test_model_handler_with_declared_context_limits_can_be_reviewed(self):
        original = _fixture()
        facts = ModelContextFacts(revision="model-v1", context_window_tokens=8192)
        handler = replace(
            original[1].model.handler,
            model_request_preparer=lambda query, context: self.fail("Review invoked the model"),
            static_model_context=(facts, "provider_reported"),
        )
        object.__setattr__(original[1].model, "handler", handler)

        snapshot = subject.capture_profile_metadata(*original)
        acquired = snapshot.materialize()
        snapshot.require_matches(*acquired)
        self.assertIs(acquired[1].model.handler, handler)
        self.assertEqual(handler.static_model_context, (facts, "provider_reported"))

        object.__setattr__(handler.static_model_context[0], "context_window_tokens", 4096)
        with self.assertRaises(subject._ProfileMetadataUnavailable):
            snapshot.require_integrity()

    def test_retained_handler_and_recipe_mutations_fail_integrity(self):
        for kind in ("handler", "recipe", "registration", "requirement"):
            with self.subTest(kind=kind):
                original = _fixture()
                snapshot = subject.capture_profile_metadata(*original)
                target, name = {
                    "handler": (original[1].model.handler, "provider_id"),
                    "recipe": (original[1].role.worker_recipe, "_handler_name"),
                    "registration": (original[1].role.handler_registration, "provider_id"),
                    "requirement": (original[1].role.runtime_requirement, "_provider_id"),
                }[kind]
                object.__setattr__(target, name, "forged")
                with self.assertRaises(subject._ProfileMetadataUnavailable):
                    snapshot.materialize()

    def test_handler_callable_and_equal_identity_replacements_are_rejected(self):
        original = _fixture()
        snapshot = subject.capture_profile_metadata(*original)
        acquired = snapshot.materialize()
        activation = acquired[1].role.activation
        replacement = _dto(
            type(activation),
            plugin_id=activation.plugin_id,
            manifest_digest=activation.manifest_digest,
            runtime_artifact_revision=activation.runtime_artifact_revision,
        )
        object.__setattr__(acquired[1].role, "activation", replacement)
        with self.assertRaises(subject._ProfileMetadataUnavailable):
            snapshot.require_matches(*acquired)
        object.__setattr__(original[1].model.handler, "handler", lambda: None)
        with self.assertRaises(subject._ProfileMetadataUnavailable):
            snapshot.require_integrity()

    def test_foreign_dto_and_container_substitutions_fail_without_callbacks(self):
        class ForeignMeta(type):
            def __hash__(self):
                raise AssertionError("foreign class executed")

            def __eq__(self, other):
                raise AssertionError("foreign class executed")

        class Foreign(metaclass=ForeignMeta):
            pass

        class ForeignDict(dict):
            def items(self):
                raise AssertionError("foreign mapping executed")

            def __len__(self):
                raise AssertionError("foreign mapping executed")

        for value in (
            SimpleNamespace(payload={}),
            Foreign(),
            ForeignDict(),
            MappingProxyType(ForeignDict()),
        ):
            with self.subTest(value_type=type(value)):
                original = _fixture()
                object.__setattr__(original[2], "payload", value)
                with self.assertRaises(subject._ProfileMetadataUnavailable):
                    subject.capture_profile_metadata(*original)

    def test_class_index_retains_only_exact_static_vocabulary_without_foreign_callbacks(self):
        schemas, retained, implicit, opaque, enums, _ = subject._schema()
        index = subject._schema_index()
        expected = {id(cls): cls for cls in (*schemas, *opaque, *enums)}
        self.assertEqual(set(index), set(expected))
        for identity, cls in expected.items():
            shape = index[identity]
            self.assertIs(shape.cls, cls)
            self.assertEqual(shape.names, schemas.get(cls))
            self.assertEqual(shape.retained, retained.get(cls, frozenset()))
            self.assertEqual(shape.kind == "opaque", any(cls is item for item in opaque))
            self.assertEqual(shape.kind == "identity", any(cls is item for item in implicit))

        class ForeignMeta(type):
            def __hash__(self):
                raise AssertionError("foreign metaclass hash invoked")

            def __eq__(self, other):
                raise AssertionError("foreign metaclass equality invoked")

            def __getattribute__(self, name):
                raise AssertionError("foreign metaclass attribute invoked")

        class ForeignScalar(str, metaclass=ForeignMeta):
            pass

        for _ in range(100):
            foreign = ForeignMeta("PreparedFunctionToolModel", (), {})
            for value in (object.__new__(foreign), str.__new__(ForeignScalar, "ordinary text")):
                encoder = subject._Encoder()
                with self.assertRaises(subject._ProfileMetadataUnavailable):
                    encoder.encode(value)
                with self.assertRaises(subject._ProfileMetadataUnavailable):
                    encoder.descriptor(value, 0)
        self.assertIs(index, subject._schema_index())
        self.assertEqual(set(index), set(expected))
        with self.assertRaises(TypeError):
            index[0] = None

    def test_repeated_snapshot_work_does_not_rescan_the_class_schema(self):
        original = _fixture()
        subject._schema_index()
        with (
            patch.object(subject, "_exact_class", side_effect=AssertionError("schema rescanned")),
            patch.object(subject, "get_type_hints", side_effect=AssertionError("hints rescanned")),
        ):
            snapshot = subject.capture_profile_metadata(*original)
            snapshot.require_matches(*snapshot.materialize())
            snapshot.require_integrity()

    def test_scalar_fast_path_preserves_retention_and_all_capture_budgets(self):
        def bounded_encoder():
            # Retained capture supplies limits; uncached witnesses use the same encoder.
            return subject._Encoder(
                limits=(subject._MAX_NODES, subject._MAX_BYTES, subject._MAX_DEPTH)
            )

        self.assertEqual(bounded_encoder().encode(None, retain=True), ("scalar", type(None), None))
        for value in (0, True, 1.25, "value", b"value"):
            with self.subTest(value=value):
                self.assertEqual(bounded_encoder().encode(value), ("scalar", type(value), value))
                with self.assertRaises(subject._ProfileMetadataUnavailable):
                    bounded_encoder().encode(value, retain=True)
        for value in (1 << 256, float("inf"), float("-inf"), float("nan")):
            with self.assertRaises(subject._ProfileMetadataUnavailable):
                bounded_encoder().encode(value)
        with (
            patch.object(subject, "_MAX_BYTES", 3),
            self.assertRaises(subject._ProfileMetadataUnavailable),
        ):
            bounded_encoder().encode("éé")
        with patch.object(subject, "_MAX_BYTES", 4):
            encoder = bounded_encoder()
            self.assertEqual(encoder.encode("éé"), ("scalar", str, "éé"))
            self.assertEqual(encoder.bytes, 4)
            with self.assertRaises(subject._ProfileMetadataUnavailable):
                encoder.encode(b"x")
        with patch.object(subject, "_MAX_NODES", 1):
            encoder = bounded_encoder()
            encoder.encode(None)
            with self.assertRaises(subject._ProfileMetadataUnavailable):
                encoder.encode(None)
        with (
            patch.object(subject, "_MAX_DEPTH", 0),
            self.assertRaises(subject._ProfileMetadataUnavailable),
        ):
            bounded_encoder().encode(1, depth=1)

    def test_exact_scalar_container_types_and_aba(self):
        original = _fixture()
        snapshot = subject.capture_profile_metadata(*original)
        acquired = snapshot.materialize()
        acquired[2].payload["nested"][0] = True
        with self.assertRaises(subject._ProfileMetadataUnavailable):
            snapshot.require_matches(*acquired)
        acquired[2].payload["nested"][0] = 1
        snapshot.require_matches(*acquired)
        object.__setattr__(acquired[2], "payload", {"nested": [1, {"x": "a"}]})
        with self.assertRaises(subject._ProfileMetadataUnavailable):
            snapshot.require_matches(*acquired)

    def test_bounds_and_cycles_are_fixed_content_free_failures(self):
        for mutation in ("depth", "bytes", "cycle"):
            with self.subTest(mutation=mutation):
                original = _fixture()
                payload = original[2].payload["nested"]
                if mutation == "cycle":
                    payload.append(payload)
                elif mutation == "bytes":
                    payload.append("sentinel secret" * 100)
                else:
                    for _ in range(70):
                        child = []
                        payload.append(child)
                        payload = child
                with (
                    patch.object(
                        subject, "_MAX_BYTES", 1024 if mutation == "bytes" else 8 * 1024 * 1024
                    ),
                    self.assertRaises(subject._ProfileMetadataUnavailable) as caught,
                ):
                    subject.capture_profile_metadata(*original)
                self.assertEqual(str(caught.exception), "Profile metadata is unavailable.")

    def test_direct_comparison_preserves_alias_expansion_and_resource_limits(self):
        shared = {"unicode": ["é😀", False, 7]}
        original = (shared, shared)
        encoder = subject._Encoder()
        tree = encoder.encode(original)

        def equal_copy():
            return {"unicode": ["é😀", False, 7]}

        cycle = []
        cycle.append(cycle)
        candidates = (
            original,
            (equal_copy(), equal_copy()),
            (shared, {"unicode": ["é😀", 0, 7]}),
            (shared, {"unicode": ["é😀", False, 7.0]}),
            (shared, MappingProxyType(equal_copy())),
            (shared, {"unicode": cycle}),
        )
        for limits in (
            (encoder.nodes, encoder.bytes, encoder.depth),
            (1000, 1000, 64),
            (encoder.nodes - 1, 1000, 64),
            (1000, encoder.bytes - 1, 64),
            (1000, 1000, encoder.depth - 1),
        ):
            for index, value in enumerate(candidates):
                with self.subTest(limits=limits, candidate=index):
                    reference = subject._Encoder((), limits=limits)
                    try:
                        actual = reference.encode(value)
                        expected = subject._same_tree(tree, encoder.table, actual, reference.table)
                    except subject._ProfileMetadataUnavailable:
                        expected = False
                    matcher = subject._Matcher((), encoder.table, limits=limits)
                    try:
                        matched = matcher.matches(tree, value)
                    except subject._ProfileMetadataUnavailable:
                        matched = False
                    self.assertEqual(matched, expected)
        distinct = subject._Encoder()
        distinct_tree = distinct.encode((equal_copy(), equal_copy()))
        self.assertTrue(
            subject._Matcher((), distinct.table, limits=(1000, 1000, 64)).matches(
                distinct_tree,
                original,
            )
        )

    def test_direct_comparison_rejects_foreign_backing_without_callbacks(self):
        class ForeignDict(dict):
            def items(self):
                raise AssertionError("foreign mapping executed")

            def __len__(self):
                raise AssertionError("foreign length executed")

        original = _fixture()
        snapshot = subject.capture_profile_metadata(*original)
        for value in (ForeignDict(), MappingProxyType(ForeignDict())):
            acquired = snapshot.materialize()
            object.__setattr__(acquired[2], "payload", value)
            with self.assertRaises(subject._ProfileMetadataUnavailable):
                snapshot.require_matches(*acquired)

    def test_only_capture_ineligibility_is_eligible_for_cold_fallback(self):
        original = _fixture()
        with (
            patch.object(subject, "_MAX_NODES", 1),
            self.assertRaises(subject._ProfileMetadataCacheIneligible),
        ):
            subject.capture_profile_metadata(*original)
        snapshot = subject.capture_profile_metadata(*original)
        object.__setattr__(original[1].model.handler, "provider_id", "forged")
        with self.assertRaises(subject._ProfileMetadataUnavailable) as caught:
            snapshot.require_integrity()
        self.assertNotIsInstance(caught.exception, subject._ProfileMetadataCacheIneligible)


if __name__ == "__main__":
    unittest.main()
