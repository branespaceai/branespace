from __future__ import annotations

import ast

from .memory_operation_app_architecture_support import (
    MEMORY_OPERATION_AUTHORITY_CHECKS_PATH,
    MEMORY_OPERATION_AUTHORITY_COMMANDS_PATH,
    MEMORY_OPERATION_DATABASE_FACETS_PATH,
    MEMORY_OPERATION_INVOCATION_EVENTS_PATH,
    MEMORY_OPERATION_PACKAGE_INIT_PATHS,
    MEMORY_RECALL_CONTEXT_PATH,
    MEMORY_RECALL_EXECUTION_PATH,
    MEMORY_RECALL_INVOCATION_PATHS,
    _dataclass_options,
    _display_path,
    _function_parameter_names,
)


class _MemoryOperationAppMediationArchitectureCases:
    def test_authority_mutation_never_invokes_providers_or_private_database_facet(
        self,
    ) -> None:
        source = MEMORY_OPERATION_AUTHORITY_COMMANDS_PATH.read_text(encoding="utf-8")
        tree = ast.parse(source)
        forbidden_import_prefixes = (
            "branespace.app.services.governance.capabilities.invocations",
            "branespace.app.services.memory.provider_databases",
            "branespace.app.services.models.embedding.commands",
            "branespace.app.services.models.inference.commands",
            "branespace.data_layer.sqlite.extensions.plugins",
            "branespace.kernel.services.secrets",
        )
        forbidden_calls = frozenset(
            {
                "_open_memory_provider_database",
                "_prepare_memory_provider_database",
                "handler",
                "invoke_capability_provider",
                "invoke_prepared_capability_provider",
                "invoke_provider_handler",
                "open_memory_provider_database_context",
                "prepare_memory_provider_database_context",
                "resolve_secret",
            }
        )
        offenders = []

        for node in ast.walk(tree):
            imported_names: tuple[str, ...] = ()
            if isinstance(node, ast.Import):
                imported_names = tuple(alias.name for alias in node.names)
            elif isinstance(node, ast.ImportFrom) and node.module is not None:
                imported_names = (node.module,)
            for imported_name in imported_names:
                if imported_name.startswith(forbidden_import_prefixes):
                    offenders.append(f"imports {imported_name} on line {node.lineno}")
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
                offenders.append(f"calls {callee_name} on line {node.lineno}")

        self.assertEqual(offenders, [])

    def test_authority_snapshot_gate_is_private_exact_and_effect_free(self) -> None:
        source = MEMORY_OPERATION_AUTHORITY_CHECKS_PATH.read_text(encoding="utf-8")
        tree = ast.parse(source)
        functions = {
            node.name: node
            for node in tree.body
            if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef)
        }
        expected_functions = {
            "_inspect_memory_observe_plan_authority": ("app_home", "runtime_snapshot", "plan"),
            "_inspect_memory_recall_plan_authority": ("app_home", "runtime_snapshot", "plan"),
            "_require_current_memory_observe_authority": (
                "app_home",
                "runtime_snapshot",
                "participant",
            ),
            "_require_current_memory_recall_authority": (
                "app_home",
                "runtime_snapshot",
                "participant",
            ),
        }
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
        for function_name, expected_parameters in expected_functions.items():
            with self.subTest(function_name=function_name):
                function = functions.get(function_name)
                self.assertIsNotNone(function)
                assert function is not None
                self.assertEqual(
                    _function_parameter_names(function),
                    expected_parameters,
                )

        forbidden_import_prefixes = (
            "branespace.app.services.governance.capabilities.invocations",
            "branespace.app.services.memory.operation_authority.authority_commands",
            "branespace.app.services.memory.provider_databases",
            "branespace.app.services.models.embedding",
            "branespace.app.services.models.inference",
            "branespace.kernel.services.permissions",
            "branespace.kernel.services.secrets",
        )
        forbidden_calls = frozenset(
            {
                "_open_memory_operation_database_facet",
                "_open_memory_provider_database",
                "_prepare_memory_provider_database",
                "grant",
                "handler",
                "invoke_capability_provider",
                "invoke_prepared_capability_provider",
                "invoke_provider_handler",
                "resolve_secret",
                "revoke",
            }
        )
        offenders = []
        for node in ast.walk(tree):
            imported_names: tuple[str, ...] = ()
            if isinstance(node, ast.Import):
                imported_names = tuple(alias.name for alias in node.names)
            elif isinstance(node, ast.ImportFrom) and node.module is not None:
                imported_names = (node.module,)
            for imported_name in imported_names:
                if imported_name.startswith(forbidden_import_prefixes):
                    offenders.append(f"imports {imported_name} on line {node.lineno}")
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
                offenders.append(f"calls {callee_name} on line {node.lineno}")

        self.assertEqual(offenders, [])

    def test_invocation_fact_writer_is_private_typed_and_content_blind(self) -> None:
        source = MEMORY_OPERATION_INVOCATION_EVENTS_PATH.read_text(encoding="utf-8")
        tree = ast.parse(source)
        functions = {
            node.name: node
            for node in tree.body
            if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef)
        }
        expected_functions = {
            "_record_memory_operation_intent": (
                "app_home",
                "operation_id",
                "parent_operation_id",
                "participant",
                "participant_snapshot",
                "runtime_snapshot",
            ),
            "_record_memory_operation_outcome": (
                "intent",
                "outcome_state",
                "outcome_reason",
                "recall_item_count",
                "observe_disposition",
            ),
            "_record_memory_observe_persistence_denied_outcome": (
                "app_home",
                "operation_id",
                "parent_operation_id",
                "participant",
                "participant_snapshot",
                "runtime_snapshot",
            ),
        }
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
        for function_name, expected_parameters in expected_functions.items():
            with self.subTest(function_name=function_name):
                function = functions.get(function_name)
                self.assertIsNotNone(function)
                assert function is not None
                self.assertEqual(
                    _function_parameter_names(function),
                    expected_parameters,
                )

        forbidden_parameter_names = frozenset(
            {
                "actor_id",
                "content",
                "event_type",
                "input",
                "metadata",
                "payload",
                "prompt",
                "provider_body",
                "score",
                "source",
                "text",
                "vector",
            }
        )
        for function_name in expected_functions:
            function = functions[function_name]
            self.assertTrue(
                forbidden_parameter_names.isdisjoint(_function_parameter_names(function))
            )

        forbidden_import_prefixes = (
            "branespace.app.services.governance.capabilities.invocations",
            "branespace.app.services.memory.operation_authority.authority_commands",
            "branespace.app.services.memory.provider_databases",
            "branespace.app.services.models.embedding",
            "branespace.app.services.models.inference",
            "branespace.app.services.extensions.runtime",
            "branespace.kernel.services.secrets",
        )
        forbidden_calls = frozenset(
            {
                "_open_memory_operation_database_facet",
                "_open_memory_provider_database",
                "handler",
                "invoke_capability_provider",
                "invoke_prepared_capability_provider",
                "invoke_provider_handler",
                "resolve_secret",
            }
        )
        offenders = []
        for node in ast.walk(tree):
            imported_names: tuple[str, ...] = ()
            if isinstance(node, ast.Import):
                imported_names = tuple(alias.name for alias in node.names)
            elif isinstance(node, ast.ImportFrom) and node.module is not None:
                imported_names = (node.module,)
            for imported_name in imported_names:
                if imported_name.startswith(forbidden_import_prefixes):
                    offenders.append(f"imports {imported_name} on line {node.lineno}")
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
                offenders.append(f"calls {callee_name} on line {node.lineno}")

        self.assertEqual(offenders, [])

    def test_database_facet_bridge_is_private_typed_and_one_way(self) -> None:
        source = MEMORY_OPERATION_DATABASE_FACETS_PATH.read_text(encoding="utf-8")
        tree = ast.parse(source)
        public_definitions = tuple(
            node.name
            for node in tree.body
            if isinstance(node, ast.ClassDef | ast.FunctionDef | ast.AsyncFunctionDef)
            and not node.name.startswith("_")
        )
        self.assertEqual(public_definitions, ())
        self.assertIn("__all__: tuple[str, ...] = ()", source)

        forbidden_import_prefixes = (
            "branespace.app.services.memory.operation_authority.authority_commands",
            "branespace.app.services.models.embedding.commands",
            "branespace.app.services.models.inference.commands",
            "branespace.data_layer.sqlite.extensions.plugins",
            "branespace.kernel.services.permissions",
        )
        forbidden_calls = frozenset(
            {
                "derive_memory_observe_binding",
                "derive_memory_recall_binding",
                "handler",
                "invoke_capability_provider",
                "invoke_prepared_capability_provider",
                "invoke_provider_handler",
                "seal_memory_provider_database_binding",
            }
        )
        offenders = []
        for node in ast.walk(tree):
            imported_names: tuple[str, ...] = ()
            if isinstance(node, ast.Import):
                imported_names = tuple(alias.name for alias in node.names)
            elif isinstance(node, ast.ImportFrom) and node.module is not None:
                imported_names = (node.module,)
            for imported_name in imported_names:
                if imported_name.startswith(forbidden_import_prefixes):
                    offenders.append(f"imports {imported_name} on line {node.lineno}")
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
                offenders.append(f"calls {callee_name} on line {node.lineno}")

        self.assertEqual(offenders, [])

    def test_recall_invocation_is_one_private_non_routing_execution_seam(self) -> None:
        sources = {
            path: path.read_text(encoding="utf-8") for path in MEMORY_RECALL_INVOCATION_PATHS
        }
        execution_tree = ast.parse(sources[MEMORY_RECALL_EXECUTION_PATH])
        context_tree = ast.parse(sources[MEMORY_RECALL_CONTEXT_PATH])
        package_source = "\n".join(
            path.read_text(encoding="utf-8") for path in MEMORY_OPERATION_PACKAGE_INIT_PATHS
        )

        self.assertNotIn("recall_invocations", package_source)
        self.assertNotIn("_invoke_memory_recall_participant", package_source)
        self.assertNotIn("_invoke_memory_recall_profile_participant", package_source)
        for path, source in sources.items():
            with self.subTest(private_recall_owner=_display_path(path)):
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
                "_invoke_memory_recall_participant",
                "_invoke_memory_recall_profile_participant",
            ),
        )
        entrypoint = next(
            candidate
            for candidate in entrypoints
            if candidate.name == "_invoke_memory_recall_participant"
        )
        expected_parameters = (
            "app_home",
            "plugin_source_roots",
            "mounted_runtime",
            "participant",
            "text_inputs",
            "operation_id",
            "parent_operation_id",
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
            "_MemoryRecallParticipantInvocationResult",
        )

        profile_entrypoint = next(
            candidate
            for candidate in entrypoints
            if candidate.name == "_invoke_memory_recall_profile_participant"
        )
        expected_profile_parameters = (
            "app_home",
            "plugin_source_roots",
            "mounted_runtime",
            "prepared_owner",
            "lane_custody",
            "participant",
            "operation_id",
            "text_inputs",
            "parent_operation_id",
            "command_origin",
            "vault",
            "revalidate_outer_flow",
            "proven_intent",
            "revalidate_outer_in_session",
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
            profile_entrypoint.args.kw_defaults[:-2],
            [None] * (len(expected_profile_parameters) - 2),
        )
        for optional_default in profile_entrypoint.args.kw_defaults[-2:]:
            self.assertIsInstance(optional_default, ast.Constant)
            assert isinstance(optional_default, ast.Constant)
            self.assertIsNone(optional_default.value)
        self.assertIsNotNone(profile_entrypoint.returns)
        assert profile_entrypoint.returns is not None
        self.assertEqual(
            ast.unparse(profile_entrypoint.returns),
            "_MemoryRecallParticipantInvocationResult",
        )

        context_class = next(
            node
            for node in context_tree.body
            if isinstance(node, ast.ClassDef) and node.name == "_MemoryRecallProviderContext"
        )
        context_properties = tuple(
            node.name
            for node in context_class.body
            if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef)
            and any(
                isinstance(decorator, ast.Name) and decorator.id == "property"
                for decorator in node.decorator_list
            )
        )
        self.assertEqual(
            context_properties,
            (
                "memory_scope_id",
                "causal_exclusion_id",
                "provider_database",
                "embed_query",
                "embedding_generation",
            ),
        )
        self.assertEqual(
            tuple(
                node.name
                for node in context_class.body
                if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef)
                and not node.name.startswith("_")
            ),
            context_properties,
        )
        forbidden_exposed_names = frozenset(
            {
                "capability",
                "connection",
                "invoke",
                "model",
                "model_id",
                "model_override",
                "options",
                "provider_id",
                "provider_override",
                "route",
                "routing",
                "secret",
                "target",
            }
        )
        self.assertTrue(forbidden_exposed_names.isdisjoint(context_properties))

        result_class = next(
            node
            for node in context_tree.body
            if isinstance(node, ast.ClassDef)
            and node.name == "_MemoryRecallParticipantInvocationResult"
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

        forbidden_import_prefixes = (
            "branespace.app.cli",
            "branespace.app.server",
            "branespace.app.services.governance.capabilities.invocations",
            "branespace.app.services.governance.connection_context",
            "branespace.data_layer",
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
        offenders = []
        for path, source in sources.items():
            display = _display_path(path)
            for forbidden_symbol in (
                "ProviderInvocationContext",
                "invoke_capability_provider",
                "invoke_capability_provider_with_trace",
                "invoke_prepared_capability_provider",
                "invoke_provider_handler",
            ):
                if forbidden_symbol in source:
                    offenders.append(f"{display} references {forbidden_symbol}")
            tree = ast.parse(source)
            for node in ast.walk(tree):
                imported_names: tuple[str, ...] = ()
                if isinstance(node, ast.Import):
                    imported_names = tuple(alias.name for alias in node.names)
                elif isinstance(node, ast.ImportFrom) and node.module is not None:
                    imported_names = (node.module,)
                for imported_name in imported_names:
                    if imported_name.startswith(forbidden_import_prefixes):
                        offenders.append(f"{display} imports {imported_name} on line {node.lineno}")
                if isinstance(node, ast.Name) and node.id == "ProviderInvocationContext":
                    offenders.append(
                        f"{display} references ProviderInvocationContext on line {node.lineno}"
                    )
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

        handler_call_sites = tuple(
            sorted(
                (
                    function.name,
                    ast.unparse(node.func),
                    tuple(ast.unparse(argument) for argument in node.args),
                    tuple((keyword.arg, ast.unparse(keyword.value)) for keyword in node.keywords),
                )
                for function in execution_tree.body
                if isinstance(function, ast.FunctionDef | ast.AsyncFunctionDef)
                for node in ast.walk(function)
                if isinstance(node, ast.Call)
                and isinstance(node.func, ast.Attribute)
                and node.func.attr == "handler"
                and isinstance(node.func.value, ast.Attribute)
                and node.func.value.attr == "handler"
            )
        )
        self.assertEqual(
            handler_call_sites,
            (
                (
                    "_run_memory_recall_participant",
                    "provider_participant.handler.handler",
                    ("request", "provider_context"),
                    (),
                ),
                (
                    "_run_memory_recall_profile_participant",
                    "metadata.handler.handler",
                    ("request", "provider_context"),
                    (),
                ),
            ),
        )
