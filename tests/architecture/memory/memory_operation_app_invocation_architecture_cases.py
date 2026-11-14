from __future__ import annotations

import ast
import unittest

from .memory_operation_app_architecture_support import (
    MEMORY_OBSERVE_CONTEXT_PATH,
    MEMORY_OBSERVE_EXECUTION_PATH,
    MEMORY_OBSERVE_INVOCATION_PATHS,
    MEMORY_OPERATION_APP_ROOTS,
    MEMORY_OPERATION_FANOUT_PATH,
    MEMORY_OPERATION_OBSERVATIONS_PATH,
    MEMORY_OPERATION_PACKAGE_INIT_PATHS,
    MEMORY_OPERATION_PARTICIPANT_MATERIALIZATION_PATH,
    MEMORY_RECALL_CONTEXT_PATH,
    MEMORY_RECALL_EXECUTION_PATH,
    PACKAGE_ROOT,
    _dataclass_options,
    _display_path,
    _python_source_files,
)


class _MemoryOperationAppInvocationArchitectureCases:
    def test_observe_envelope_is_one_private_init_disabled_host_seal(self) -> None:
        source = MEMORY_OPERATION_OBSERVATIONS_PATH.read_text(encoding="utf-8")
        tree = ast.parse(source)
        package_source = "\n".join(
            path.read_text(encoding="utf-8") for path in MEMORY_OPERATION_PACKAGE_INIT_PATHS
        )

        self.assertIn("__all__: tuple[str, ...] = ()", source)
        self.assertNotIn("observations", package_source)
        self.assertNotIn("_SealedMemoryObserveEnvelope", package_source)
        self.assertNotIn("_seal_memory_observe_envelope", package_source)
        self.assertEqual(
            tuple(
                node.name
                for node in tree.body
                if isinstance(node, ast.ClassDef | ast.FunctionDef | ast.AsyncFunctionDef)
                and not node.name.startswith("_")
            ),
            (),
        )

        envelope_class = next(
            node
            for node in tree.body
            if isinstance(node, ast.ClassDef) and node.name == "_SealedMemoryObserveEnvelope"
        )
        self.assertEqual(
            _dataclass_options(envelope_class),
            {"frozen": True, "slots": True, "repr": False, "init": False},
        )
        self.assertEqual(
            tuple(
                (statement.target.id, ast.unparse(statement.annotation))
                for statement in envelope_class.body
                if isinstance(statement, ast.AnnAssign) and isinstance(statement.target, ast.Name)
            ),
            (
                ("request", "MemoryObserveRequest"),
                ("observation_id", "str"),
                ("causal_exclusion_id", "str"),
            ),
        )
        constructor = next(
            node
            for node in envelope_class.body
            if isinstance(node, ast.FunctionDef) and node.name == "__init__"
        )
        self.assertEqual(tuple(argument.arg for argument in constructor.args.args), ("self",))
        self.assertEqual(constructor.args.kwonlyargs, [])
        self.assertIsNone(constructor.args.vararg)
        self.assertIsNone(constructor.args.kwarg)

        factory = next(
            node
            for node in tree.body
            if isinstance(node, ast.FunctionDef) and node.name == "_seal_memory_observe_envelope"
        )
        self.assertEqual(factory.args.posonlyargs, [])
        self.assertEqual(factory.args.args, [])
        self.assertEqual(
            tuple(argument.arg for argument in factory.args.kwonlyargs),
            ("text_inputs", "causal_exclusion_id"),
        )
        self.assertEqual(factory.args.kw_defaults, [None, None])
        self.assertIsNone(factory.args.vararg)
        self.assertIsNone(factory.args.kwarg)
        self.assertIsNotNone(factory.returns)
        assert factory.returns is not None
        self.assertEqual(ast.unparse(factory.returns), "_SealedMemoryObserveEnvelope")
        self.assertEqual(
            sum(
                1
                for node in ast.walk(factory)
                if isinstance(node, ast.Call)
                and isinstance(node.func, ast.Name)
                and node.func.id == "uuid4"
            ),
            1,
        )

    def test_observe_invocation_is_one_private_non_routing_execution_seam(self) -> None:
        sources = {
            path: path.read_text(encoding="utf-8") for path in MEMORY_OBSERVE_INVOCATION_PATHS
        }
        execution_tree = ast.parse(sources[MEMORY_OBSERVE_EXECUTION_PATH])
        context_tree = ast.parse(sources[MEMORY_OBSERVE_CONTEXT_PATH])
        package_source = "\n".join(
            path.read_text(encoding="utf-8") for path in MEMORY_OPERATION_PACKAGE_INIT_PATHS
        )

        self.assertNotIn("observe_invocations", package_source)
        self.assertNotIn("_invoke_memory_observe_participant", package_source)
        self.assertNotIn("_invoke_memory_observe_profile_participant", package_source)
        for path, source in sources.items():
            with self.subTest(private_observe_owner=_display_path(path)):
                tree = ast.parse(source)
                self.assertIn("__all__: tuple[str, ...] = ()", source)
                self.assertEqual(
                    tuple(
                        node.name
                        for node in tree.body
                        if isinstance(node, ast.ClassDef | ast.FunctionDef | ast.AsyncFunctionDef)
                        and not node.name.startswith("_")
                    ),
                    (),
                )

        entrypoints = tuple(
            node
            for node in execution_tree.body
            if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef)
            and node.name.startswith("_invoke_")
        )
        self.assertEqual(
            tuple(entrypoint.name for entrypoint in entrypoints),
            (
                "_invoke_memory_observe_participant",
                "_invoke_memory_observe_profile_participant",
            ),
        )
        entrypoint = next(
            candidate
            for candidate in entrypoints
            if candidate.name == "_invoke_memory_observe_participant"
        )
        expected_parameters = (
            "app_home",
            "plugin_source_roots",
            "mounted_runtime",
            "participant",
            "envelope",
            "operation_id",
            "command_origin",
            "vault",
            "revalidate_outer_flow",
        )
        self.assertEqual(entrypoint.args.posonlyargs, [])
        self.assertEqual(entrypoint.args.args, [])
        self.assertIsNone(entrypoint.args.vararg)
        self.assertIsNone(entrypoint.args.kwarg)
        self.assertEqual(
            tuple(argument.arg for argument in entrypoint.args.kwonlyargs),
            expected_parameters,
        )
        self.assertEqual(entrypoint.args.kw_defaults, [None] * len(expected_parameters))
        self.assertIsNotNone(entrypoint.returns)
        assert entrypoint.returns is not None
        self.assertEqual(
            ast.unparse(entrypoint.returns),
            "_MemoryObserveParticipantInvocationResult",
        )

        profile_entrypoint = next(
            candidate
            for candidate in entrypoints
            if candidate.name == "_invoke_memory_observe_profile_participant"
        )
        expected_profile_parameters = (
            "app_home",
            "plugin_source_roots",
            "mounted_runtime",
            "prepared_owner",
            "lane_custody",
            "participant",
            "operation_id",
            "envelope",
            "command_origin",
            "vault",
            "revalidate_outer_flow",
            "proven_intent",
        )
        self.assertEqual(profile_entrypoint.args.posonlyargs, [])
        self.assertEqual(profile_entrypoint.args.args, [])
        self.assertIsNone(profile_entrypoint.args.vararg)
        self.assertIsNone(profile_entrypoint.args.kwarg)
        self.assertEqual(
            tuple(argument.arg for argument in profile_entrypoint.args.kwonlyargs),
            expected_profile_parameters,
        )
        self.assertEqual(
            profile_entrypoint.args.kw_defaults[:-1],
            [None] * (len(expected_profile_parameters) - 1),
        )
        proven_intent_default = profile_entrypoint.args.kw_defaults[-1]
        self.assertIsInstance(proven_intent_default, ast.Constant)
        assert isinstance(proven_intent_default, ast.Constant)
        self.assertIsNone(proven_intent_default.value)
        self.assertIsNotNone(profile_entrypoint.returns)
        assert profile_entrypoint.returns is not None
        self.assertEqual(
            ast.unparse(profile_entrypoint.returns),
            "_MemoryObserveParticipantInvocationResult",
        )

        context_classes = {
            node.name: node for node in context_tree.body if isinstance(node, ast.ClassDef)
        }
        shared_name = "_MemoryObserveSharedProviderContext"
        shared = context_classes[shared_name]
        self.assertEqual(shared.bases, [])
        common_properties = {
            "memory_scope_id",
            "causal_exclusion_id",
            "observation_id",
            "operation_binding_digest",
            "provider_database",
            "embed_documents",
            "embedding_generation",
        }
        for context_name, retention in (
            ("_MemoryObserveProviderContext", "infer_retention"),
            ("_MemoryObserveStructuredProviderContext", "infer_retention_structured"),
        ):
            with self.subTest(context=context_name):
                context_class = context_classes[context_name]
                self.assertEqual([ast.unparse(base) for base in context_class.bases], [shared_name])
                context_properties = set()
                for owner, expected in ((shared, common_properties), (context_class, {retention})):
                    properties = {
                        node.name
                        for node in owner.body
                        if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef)
                        and any(
                            isinstance(decorator, ast.Name) and decorator.id == "property"
                            for decorator in node.decorator_list
                        )
                    }
                    self.assertEqual(properties, expected)
                    self.assertEqual(
                        {
                            node.name
                            for node in owner.body
                            if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef)
                            and not node.name.startswith("_")
                        },
                        properties,
                    )
                    context_properties.update(properties)
        forbidden_exposed_names = frozenset(
            {
                "capability",
                "connection",
                "connection_id",
                "connection_override",
                "invoke",
                "model",
                "model_id",
                "model_override",
                "options",
                "path",
                "provider_id",
                "provider_override",
                "route",
                "routing",
                "secret",
                "secret_ref",
                "target",
            }
        )
        self.assertTrue(forbidden_exposed_names.isdisjoint(context_properties))

        result_class = next(
            node
            for node in context_tree.body
            if isinstance(node, ast.ClassDef)
            and node.name == "_MemoryObserveParticipantInvocationResult"
        )
        self.assertEqual(
            _dataclass_options(result_class),
            {"frozen": True, "slots": True, "repr": False},
        )
        response_field = next(
            node
            for node in result_class.body
            if isinstance(node, ast.AnnAssign)
            and isinstance(node.target, ast.Name)
            and node.target.id == "response"
        )
        self.assertIsInstance(response_field.value, ast.Call)
        assert isinstance(response_field.value, ast.Call)
        self.assertIsInstance(response_field.value.func, ast.Name)
        assert isinstance(response_field.value.func, ast.Name)
        self.assertEqual(response_field.value.func.id, "field")
        response_field_options = {
            keyword.arg: ast.literal_eval(keyword.value)
            for keyword in response_field.value.keywords
            if keyword.arg is not None
        }
        self.assertIs(response_field_options.get("repr"), False)

    def test_observe_invocation_has_no_public_or_generic_invocation_path(self) -> None:
        forbidden_import_prefixes = (
            "branespace.app.cli",
            "branespace.app.server",
            "branespace.app.services.governance.capabilities.admissions",
            "branespace.app.services.governance.capabilities.invocations",
            "branespace.app.services.governance.capabilities.routes",
            "branespace.app.services.governance.connection_context",
            "branespace.data_layer",
            "branespace.kernel.domain.capabilities.capability_routing",
            "branespace.kernel.services.capabilities.routing",
            "branespace.surfaces",
            "fastapi",
            "sqlalchemy",
            "sqlite3",
            "starlette",
            "uvicorn",
        )
        forbidden_calls = frozenset(
            {
                "cursor",
                "execute",
                "executemany",
                "executescript",
                "invoke_capability_provider",
                "invoke_capability_provider_with_trace",
                "invoke_prepared_capability_provider",
                "invoke_provider_handler",
            }
        )
        forbidden_symbols = frozenset(
            {
                "ProviderInvocationContext",
                "invoke_capability_provider",
                "invoke_capability_provider_with_trace",
                "invoke_prepared_capability_provider",
                "invoke_provider_handler",
            }
        )
        offenders = []
        for path in MEMORY_OBSERVE_INVOCATION_PATHS:
            tree = ast.parse(path.read_text(encoding="utf-8"))
            display = _display_path(path)
            for node in ast.walk(tree):
                imported_names: tuple[str, ...] = ()
                if isinstance(node, ast.Import):
                    imported_names = tuple(alias.name for alias in node.names)
                elif isinstance(node, ast.ImportFrom) and node.module is not None:
                    imported_names = (node.module,)
                for imported_name in imported_names:
                    if imported_name.startswith(forbidden_import_prefixes):
                        offenders.append(f"{display} imports {imported_name} on line {node.lineno}")
                if isinstance(node, ast.Name) and node.id in forbidden_symbols:
                    offenders.append(f"{display} references {node.id} on line {node.lineno}")
                if isinstance(node, ast.Attribute) and node.attr in forbidden_symbols:
                    offenders.append(f"{display} references {node.attr} on line {node.lineno}")
                if not isinstance(node, ast.Call):
                    continue
                callee_name = (
                    node.func.id
                    if isinstance(node.func, ast.Name)
                    else node.func.attr
                    if isinstance(node.func, ast.Attribute)
                    else None
                )
                if callee_name in forbidden_calls:
                    offenders.append(f"{display} calls {callee_name} on line {node.lineno}")
        self.assertEqual(offenders, [])

        forbidden_references = (
            "branespace.app.services.memory.operation_invocations.observe_execution",
            "_invoke_memory_observe_participant",
        )
        public_or_generic_roots = (
            PACKAGE_ROOT / "app" / "cli",
            PACKAGE_ROOT / "app" / "server",
            PACKAGE_ROOT / "app/services/governance/capabilities/admissions",
            PACKAGE_ROOT / "app/services/governance/capabilities/invocation_envelopes",
            PACKAGE_ROOT / "app/services/governance/capabilities/invocation_preflights",
            PACKAGE_ROOT / "app/services/governance/capabilities/invocation_traces",
            PACKAGE_ROOT / "app/services/governance/capabilities/invocations",
            PACKAGE_ROOT / "app/services/governance/capabilities/routes",
            PACKAGE_ROOT / "app/services/governance/local_access/http_capability_invocations",
            PACKAGE_ROOT / "surfaces" / "http",
        )
        exposed = []
        for root in public_or_generic_roots:
            if not root.exists():
                continue
            for path in _python_source_files(root):
                candidate = path.read_text(encoding="utf-8")
                for reference in forbidden_references:
                    if reference in candidate:
                        exposed.append(f"{_display_path(path)} references {reference}")
        self.assertEqual(exposed, [])

    def test_embedding_generation_facades_confirm_without_exposing_the_raw_pin(self) -> None:
        confirmation_fields = (
            "generation_pin",
            "embedding_provider_id",
            "embedding_model_id",
            "vector_space_schema_id",
            "vector_space_digest",
        )
        for path, class_name, public_names in (
            (
                MEMORY_RECALL_CONTEXT_PATH,
                "_MemoryRecallEmbeddingGeneration",
                (
                    "state",
                    "desired_embedding_settings_revision",
                    "confirm_current",
                ),
            ),
            (
                MEMORY_OBSERVE_CONTEXT_PATH,
                "_MemoryObserveEmbeddingGeneration",
                (
                    "state",
                    "desired_embedding_settings_revision",
                    "confirm_current",
                    "prepare_initial",
                    "confirm_established",
                ),
            ),
        ):
            with self.subTest(class_name=class_name):
                tree = ast.parse(path.read_text(encoding="utf-8"))
                facade = next(
                    node
                    for node in tree.body
                    if isinstance(node, ast.ClassDef) and node.name == class_name
                )
                public = tuple(
                    node
                    for node in facade.body
                    if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef)
                    and not node.name.startswith("_")
                )
                self.assertEqual(tuple(node.name for node in public), public_names)
                properties = tuple(
                    node.name
                    for node in public
                    if any(
                        isinstance(decorator, ast.Name) and decorator.id == "property"
                        for decorator in node.decorator_list
                    )
                )
                self.assertEqual(
                    properties,
                    ("state", "desired_embedding_settings_revision"),
                )
                confirm_current = next(node for node in public if node.name == "confirm_current")
                self.assertEqual(
                    tuple(argument.arg for argument in confirm_current.args.kwonlyargs),
                    confirmation_fields,
                )
                self.assertIsNone(confirm_current.args.vararg)
                self.assertIsNone(confirm_current.args.kwarg)
                if class_name == "_MemoryObserveEmbeddingGeneration":
                    prepare_initial = next(
                        node for node in public if node.name == "prepare_initial"
                    )
                    self.assertEqual(
                        tuple(argument.arg for argument in prepare_initial.args.kwonlyargs),
                        ("generation",),
                    )
                    self.assertIsNone(prepare_initial.args.vararg)
                    self.assertIsNone(prepare_initial.args.kwarg)
                    confirm_established = next(
                        node for node in public if node.name == "confirm_established"
                    )
                    self.assertEqual(
                        tuple(argument.arg for argument in confirm_established.args.kwonlyargs),
                        (*confirmation_fields, "desired_embedding_settings_revision"),
                    )
                    self.assertIsNone(confirm_established.args.vararg)
                    self.assertIsNone(confirm_established.args.kwarg)

    def test_observe_invocation_calls_one_exact_memory_handler_directly(self) -> None:
        tree = ast.parse(MEMORY_OBSERVE_EXECUTION_PATH.read_text(encoding="utf-8"))
        handler_call_sites = tuple(
            sorted(
                (
                    function.name,
                    ast.unparse(node.func),
                    tuple(ast.unparse(argument) for argument in node.args),
                    tuple((keyword.arg, ast.unparse(keyword.value)) for keyword in node.keywords),
                )
                for function in tree.body
                if isinstance(function, ast.FunctionDef | ast.AsyncFunctionDef)
                for node in ast.walk(function)
                if isinstance(node, ast.Call)
                and (
                    (isinstance(node.func, ast.Name) and node.func.id == "handler")
                    or (isinstance(node.func, ast.Attribute) and node.func.attr == "handler")
                )
            )
        )
        self.assertEqual(
            handler_call_sites,
            (
                (
                    "_run_memory_observe_participant",
                    "provider_participant.handler.handler",
                    ("request", "provider_context"),
                    (),
                ),
                (
                    "_run_memory_observe_profile_participant",
                    "metadata.handler.handler",
                    ("envelope.request", "provider_context"),
                    (),
                ),
            ),
        )


class _MemorySemanticAdmissionArchitectureCases:
    def test_only_the_admission_service_constructs_semantic_lane_wrappers(self) -> None:
        wrapper_names = {
            "_CertifiedUnpinnedMemoryObserveParticipant",
            "_CertifiedUnpinnedMemoryRecallParticipant",
            "_MaterializedMemoryObserveParticipant",
            "_MaterializedMemoryRecallParticipant",
        }
        offenders: list[str] = []
        for root in MEMORY_OPERATION_APP_ROOTS:
            for path in _python_source_files(root):
                if path == MEMORY_OPERATION_PARTICIPANT_MATERIALIZATION_PATH:
                    continue
                tree = ast.parse(path.read_text(encoding="utf-8"))
                for node in ast.walk(tree):
                    if not isinstance(node, ast.Call) or not isinstance(node.func, ast.Name):
                        continue
                    if node.func.id in wrapper_names:
                        offenders.append(f"{_display_path(path)}:{node.lineno}:{node.func.id}")
        self.assertEqual(offenders, [])

    def test_semantic_entrypoints_accept_only_admitted_lane_wrappers(self) -> None:
        cases = (
            (
                MEMORY_RECALL_EXECUTION_PATH,
                "_invoke_memory_recall_participant",
                "_MaterializedMemoryRecallParticipant",
                "_CertifiedUnpinnedMemoryRecallParticipant",
            ),
            (
                MEMORY_OBSERVE_EXECUTION_PATH,
                "_invoke_memory_observe_participant",
                "_MaterializedMemoryObserveParticipant",
                "_CertifiedUnpinnedMemoryObserveParticipant",
            ),
        )
        for path, function_name, materialized_name, unpinned_name in cases:
            with self.subTest(function_name=function_name):
                tree = ast.parse(path.read_text(encoding="utf-8"))
                function = next(
                    node
                    for node in tree.body
                    if isinstance(node, ast.FunctionDef) and node.name == function_name
                )
                participant = next(
                    argument
                    for argument in function.args.kwonlyargs
                    if argument.arg == "participant"
                )
                annotation = ast.unparse(participant.annotation)
                self.assertIn(materialized_name, annotation)
                self.assertIn(unpinned_name, annotation)
                self.assertNotIn("PreparedMemory", annotation)

    def test_fanout_dispatches_the_admitted_wrapper_not_its_participant(self) -> None:
        tree = ast.parse(MEMORY_OPERATION_FANOUT_PATH.read_text(encoding="utf-8"))
        calls = tuple(
            node
            for node in ast.walk(tree)
            if isinstance(node, ast.Call)
            and isinstance(node.func, ast.Name)
            and node.func.id
            in {"_invoke_memory_recall_participant", "_invoke_memory_observe_participant"}
        )
        self.assertEqual(len(calls), 2)
        for call in calls:
            participant = next(
                keyword.value for keyword in call.keywords if keyword.arg == "participant"
            )
            self.assertEqual(ast.unparse(participant), "admitted_lane")


if __name__ == "__main__":
    unittest.main()
