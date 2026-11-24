from __future__ import annotations

import ast
import re
import unittest
from collections.abc import Iterable
from pathlib import Path

from tests.support.architecture.import_references import (
    broad_data_layer_import_references,
    data_layer_import_member_references,
    import_references_with_package_context,
    imported_module_names,
    imports_forbidden_prefix,
)
from tests.support.architecture.paths import (
    PACKAGE_ROOT,
    PROJECT_ROOT,
    display_path,
    python_source_files,
    relative_display_path,
)
from tests.support.architecture.python_ast import (
    REQUIRED_KEYWORD_ONLY_DEFAULT,
    _call_callee_name,
    _keyword_only_default_marker,
    _literal_string_sequence,
)
from tests.support.architecture.source_references import (
    exact_symbol_references,
    text_symbol_references,
)


class ModelInferenceDownstreamBindingArchitectureTests(unittest.TestCase):
    def test_composite_delegation_cannot_construct_or_select_storage(self) -> None:
        path = PACKAGE_ROOT / "app/services/models/inference/delegation_runtime.py"
        forbidden = (
            "branespace.data_layer",
            "branespace.bootstrap",
            "branespace.app.runtime.storage",
            "sqlite3",
            "psycopg",
        )
        self.assertEqual(
            [
                name
                for name in imported_module_names(path)
                if imports_forbidden_prefix(name, forbidden)
            ],
            [],
        )

    def _provider_context_symbol_references(
        self,
        *,
        service_path: Path,
        source: str,
        forbidden_symbols: Iterable[str],
    ) -> tuple[str, ...]:
        allowed_model_inference_identifiers = frozenset(
            {
                "_bound_model_inference_invoker",
                "bound_model_inference_invoker",
                "invoke_bound_model_inference",
            }
        )
        identifier_pattern = re.compile(r"\b[A-Za-z_][A-Za-z0-9_]*\b")
        offenders = []

        for lineno, line in enumerate(source.splitlines(), start=1):
            for forbidden_symbol in sorted(forbidden_symbols):
                if forbidden_symbol not in line:
                    continue
                if forbidden_symbol == "model_inference":
                    model_inference_identifiers = tuple(
                        match.group(0)
                        for match in identifier_pattern.finditer(line)
                        if "model_inference" in match.group(0)
                    )
                    if model_inference_identifiers and all(
                        identifier in allowed_model_inference_identifiers
                        for identifier in model_inference_identifiers
                    ):
                        continue
                offenders.append(
                    f"{display_path(service_path)} references {forbidden_symbol} on line {lineno}"
                )

        return tuple(offenders)

    def _delegated_model_invocation_ast_references(self, path: Path) -> tuple[str, ...]:
        tree = ast.parse(path.read_text(encoding="utf-8"))
        display = relative_display_path(path, PROJECT_ROOT)
        forbidden_model_invocation_callees = {
            "invoke_model_inference",
            "invoke_model_inference_with_trace",
        }
        forbidden_local_call_names = {
            callee: callee for callee in forbidden_model_invocation_callees
        }
        forbidden_attribute_call_names: dict[str, str] = {}
        offenders = []

        for node in ast.walk(tree):
            if not isinstance(node, ast.ImportFrom):
                continue
            for alias in node.names:
                if alias.name in forbidden_model_invocation_callees:
                    forbidden_local_call_names[alias.asname or alias.name] = alias.name

        assignment_nodes = tuple(
            node for node in ast.walk(tree) if isinstance(node, ast.Assign | ast.AnnAssign)
        )
        changed = True
        while changed:
            changed = False
            for node in assignment_nodes:
                targets = node.targets if isinstance(node, ast.Assign) else (node.target,)
                if isinstance(node.value, ast.Name):
                    assigned_origin = forbidden_local_call_names.get(node.value.id)
                elif isinstance(node.value, ast.Attribute):
                    assigned_origin = forbidden_local_call_names.get(
                        node.value.attr
                    ) or forbidden_attribute_call_names.get(node.value.attr)
                else:
                    continue
                if assigned_origin is None:
                    continue
                for target in targets:
                    if isinstance(target, ast.Name) and target.id not in forbidden_local_call_names:
                        forbidden_local_call_names[target.id] = assigned_origin
                        changed = True
                    if (
                        isinstance(target, ast.Attribute)
                        and target.attr not in forbidden_attribute_call_names
                    ):
                        forbidden_attribute_call_names[target.attr] = assigned_origin
                        changed = True

        for node in ast.walk(tree):
            if (
                isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef)
                and node.name == "bound_model_inference_invoker_from_prepared"
            ):
                offenders.append(
                    f"{display} defines bound_model_inference_invoker_from_prepared "
                    f"on line {node.lineno}"
                )
                continue
            if not isinstance(node, ast.Call):
                continue

            callee_name = _call_callee_name(node)
            forbidden_origin = (
                forbidden_attribute_call_names.get(node.func.attr)
                if isinstance(node.func, ast.Attribute)
                else None
            ) or forbidden_local_call_names.get(callee_name)
            if forbidden_origin is not None:
                offenders.append(
                    f"{display} calls forbidden delegated model invocation "
                    f"{forbidden_origin} via {callee_name} on line {node.lineno}"
                )

            if forbidden_origin is None:
                continue

            for keyword in node.keywords:
                if (
                    keyword.arg == "caller_plugin_id"
                    and isinstance(keyword.value, ast.Attribute)
                    and keyword.value.attr == "provider_plugin_id"
                ):
                    offenders.append(
                        f"{display} passes caller_plugin_id from provider_plugin_id "
                        f"on line {keyword.value.lineno}"
                    )
                if (
                    keyword.arg == "downstream_provider_id"
                    and isinstance(keyword.value, ast.Constant)
                    and keyword.value.value is None
                ):
                    offenders.append(
                        f"{display} passes downstream_provider_id=None "
                        f"on line {keyword.value.lineno}"
                    )

        return tuple(offenders)

    def test_adr_115_provider_binding_context_runtime_wiring_stays_bounded(
        self,
    ) -> None:
        allowed_paths = {
            Path("app") / "services" / "models" / "inference" / "__init__.py",
            Path("app") / "services" / "models" / "inference" / "binding_inspection.py",
            Path("app") / "services" / "models" / "inference" / "bindings.py",
            Path("app") / "services" / "models" / "inference" / "bound_invocations.py",
            Path("app/services/models/inference/_bound_contracts.py"),
            Path("app") / "services" / "models" / "inference" / "commands.py",
            Path("app/services/governance/capabilities/invocations/queries.py"),
            Path("app/services/memory/operation_contracts/bindings.py"),
            Path("app/services/memory/operation_coordination/plans/currentness.py"),
            # Configured Memory retention uses the same narrow provider binding context.
            Path("app/services/memory/operation_coordination/plans/retention_dependencies.py"),
            # ADR-159 host preparation and detached metadata retain the same binding DTOs.
            Path("app/services/agents/tools/preparation/model.py"),
            Path("app/services/agents/tools/preparation/snapshot.py"),
            Path("app/services/memory/operation_authority/prepared_pair_snapshot.py"),
            # The strict child owns its captured provider-binding plan before claim.
            Path("app/services/agents/runs/core/model_child.py"),
        }
        forbidden_symbols = (
            "ModelInferenceProviderBindingContext",
            "ModelInferenceProviderBindingContextBinding",
            "model_inference_provider_binding_context_from_plan",
        )
        offenders = []

        for path in python_source_files():
            relative_path = path.relative_to(PACKAGE_ROOT)
            if relative_path in allowed_paths:
                continue
            offenders.extend(text_symbol_references(path, forbidden_symbols))

        self.assertEqual(offenders, [])

    def test_adr_112_provider_invocation_context_exposes_only_binding_data(
        self,
    ) -> None:
        service_path = PACKAGE_ROOT / "app/services/governance/connection_context/queries.py"
        source = service_path.read_text(encoding="utf-8")
        forbidden_import_prefixes = (
            "branespace.app.services.governance.capabilities.invocations",
            "branespace.app.services.models.inference",
            "branespace.app.services.extensions.runtime",
            "branespace.data_layer",
            "branespace.kernel.services.capabilities",
            "branespace.kernel.services.substrate.events",
        )
        forbidden_subsystem_symbols = (
            "ModelInference",
            "model_inference",
            "CapabilityProviderTracedInvocationResult",
            "invoke_capability_provider",
            "invoke_prepared_model_inference_provider",
            "load_plugin_runtime_providers",
            "ActiveCapabilityRegistry",
            "ProviderHandlerReference",
            "SQLiteEventStore",
            "active_capabilities",
            "provider_handlers",
            "append_event",
            "trace_capability",
            "database_path",
            "connect_database",
        )
        forbidden_exact_symbols = (
            "invoke_capability_provider",
            "invoke_model_inference",
            "invoke_prepared_model_inference_provider",
        )
        import_offenders = []

        for reference in import_references_with_package_context(service_path, PACKAGE_ROOT):
            if imports_forbidden_prefix(reference.module_name, forbidden_import_prefixes):
                import_offenders.append(
                    f"{service_path.relative_to(PACKAGE_ROOT)} imports "
                    f"{reference.module_name} on line {reference.lineno}"
                )

        self.assertIn("operation_binding_context", source)
        self.assertIn("invoke_bound_model_inference", source)
        self.assertIn("_bound_model_inference_invoker", source)
        self.assertEqual(import_offenders, [])
        self.assertEqual(
            self._provider_context_symbol_references(
                service_path=service_path,
                source=source,
                forbidden_symbols=forbidden_subsystem_symbols,
            ),
            (),
        )
        self.assertEqual(exact_symbol_references(service_path, forbidden_exact_symbols), ())

    def test_adr_115_bound_model_context_api_stays_model_agnostic(self) -> None:
        service_path = PACKAGE_ROOT / "app/services/governance/connection_context/queries.py"
        source = service_path.read_text(encoding="utf-8")
        forbidden_symbols = (
            "ModelInference",
            "model_inference",
            "invoke_capability_provider",
            "invoke_model_inference",
            "invoke_prepared_model_inference_provider",
            "CapabilityProviderTracedInvocationResult",
            "load_plugin_runtime_providers",
            "ActiveCapabilityRegistry",
            "provider_handlers",
            "ProviderHandlerReference",
            "SQLiteEventStore",
            "append_event",
            "trace_capability",
            "database_path",
            "connect_database",
        )

        self.assertIn("invoke_bound_model_inference", source)
        self.assertIn("bound model inference unavailable", source)
        self.assertNotIn("invoke_capability(", source)
        self.assertEqual(
            self._provider_context_symbol_references(
                service_path=service_path,
                source=source,
                forbidden_symbols=forbidden_symbols,
            ),
            (),
        )

    def test_adr_115_provider_invocation_context_api_surface_stays_narrow(
        self,
    ) -> None:
        service_path = PACKAGE_ROOT / "app/services/governance/connection_context/queries.py"
        source = service_path.read_text(encoding="utf-8")
        tree = ast.parse(source)
        context_class = next(
            (
                node
                for node in tree.body
                if isinstance(node, ast.ClassDef) and node.name == "ProviderInvocationContext"
            ),
            None,
        )
        if context_class is None:
            self.fail("ProviderInvocationContext is not defined")
        self.assertEqual(context_class.bases, [])
        self.assertEqual(context_class.keywords, [])

        # ADR-168/170 add scoped statistics/receive callbacks; ADR-071/095 add
        # exact prepared-request custody and explicit compaction operations.
        # No generic downstream provider selector is exposed.
        expected_slots = (
            "_activity_emitter",
            "_bound_model_inference_invoker",
            "_operation_binding_context",
            "_require_default_connection_by_type",
            "_native_stats_recorder",
            "_channel_receive_context",
            "_compaction_context",
            "_prepared_model_request",
            "requested_model_context_tokens",
            "model_response_streaming",
            "model_reasoning_effort",
        )
        slots = None
        public_methods = []
        direct_methods = {}

        for statement in context_class.body:
            if isinstance(statement, ast.Assign) and any(
                isinstance(target, ast.Name) and target.id == "__slots__"
                for target in statement.targets
            ):
                slots = _literal_string_sequence(statement.value)
                continue
            if isinstance(statement, ast.FunctionDef | ast.AsyncFunctionDef):
                direct_methods[statement.name] = statement
                if statement.name == "__init__" or not statement.name.startswith("_"):
                    public_methods.append(statement.name)

        self.assertEqual(slots, expected_slots)
        self.assertEqual(
            tuple(public_methods),
            (
                "__init__",
                "record_native_stats",
                "operation_binding_context",
                "compaction",
                "model_request_prepared",
                "consume_prepared_model_request",
                "consume_prepared_image_fallback",
                "channel_receive",
                "activity_available",
                "require_default_connection",
                "invoke_bound_model_inference",
                "emit_activity",
            ),
        )

        invoke_method = direct_methods["invoke_bound_model_inference"]
        self.assertEqual(invoke_method.args.posonlyargs, [])
        self.assertEqual(
            tuple(parameter.arg for parameter in invoke_method.args.args),
            ("self", "payload"),
        )
        self.assertEqual(invoke_method.args.defaults, [])
        self.assertIsNone(invoke_method.args.vararg)
        self.assertEqual(invoke_method.args.kwonlyargs, [])
        self.assertEqual(invoke_method.args.kw_defaults, [])
        self.assertIsNone(invoke_method.args.kwarg)
        raise_node = next(
            (node for node in ast.walk(invoke_method) if isinstance(node, ast.Raise)),
            None,
        )
        if raise_node is None:
            self.fail("invoke_bound_model_inference does not raise unavailable errors")
        self.assertIsInstance(raise_node.exc, ast.Call)
        assert isinstance(raise_node.exc, ast.Call)
        self.assertEqual(
            _call_callee_name(raise_node.exc),
            "RuntimeConnectionResolutionError",
        )
        self.assertEqual(len(raise_node.exc.args), 1)
        self.assertIsInstance(raise_node.exc.args[0], ast.Constant)
        assert isinstance(raise_node.exc.args[0], ast.Constant)
        self.assertEqual(raise_node.exc.args[0].value, "bound model inference unavailable")
        self.assertIsInstance(raise_node.cause, ast.Constant)
        assert isinstance(raise_node.cause, ast.Constant)
        self.assertIsNone(raise_node.cause.value)

        init_method = direct_methods["__init__"]
        self.assertEqual(init_method.args.posonlyargs, [])
        self.assertEqual(
            tuple(parameter.arg for parameter in init_method.args.args),
            ("self",),
        )
        self.assertEqual(init_method.args.defaults, [])
        self.assertEqual(
            tuple(parameter.arg for parameter in init_method.args.kwonlyargs),
            (
                "app_home",
                "plugin_source_roots",
                "storage_provider",
                "selected_provider_plugin_id",
                "vault",
                "secret_value_recorder",
                "operation_binding_context",
                "bound_model_inference_invoker",
                "enforce_bound_connection_type",
                "bound_connection_type_id",
                "activity_sink",
                "operation_authority_guard",
                "connection_record_validator",
                "native_stats_sink",
                "channel_receive_context",
                "compaction_context",
                "native_model_request",
                "requested_model_context_tokens",
                "model_response_streaming",
                "model_reasoning_effort",
            ),
        )
        self.assertEqual(
            tuple(
                _keyword_only_default_marker(default) for default in init_method.args.kw_defaults
            ),
            (
                REQUIRED_KEYWORD_ONLY_DEFAULT,
                REQUIRED_KEYWORD_ONLY_DEFAULT,
                None,
                REQUIRED_KEYWORD_ONLY_DEFAULT,
                REQUIRED_KEYWORD_ONLY_DEFAULT,
                None,
                None,
                None,
                False,
                None,
                None,
                None,
                None,
                None,
                None,
                None,
                None,
                None,
                False,
                None,
            ),
        )
        self.assertIsNone(init_method.args.vararg)
        self.assertIsNone(init_method.args.kwarg)

    def test_adr_115_bound_model_result_surface_stays_sanitized(self) -> None:
        dto_path = PACKAGE_ROOT / "app" / "services" / "models" / "inference" / "dtos.py"
        dto_tree = ast.parse(dto_path.read_text(encoding="utf-8"))
        result_class = next(
            (
                node
                for node in dto_tree.body
                if isinstance(node, ast.ClassDef)
                and node.name == "BoundModelInferenceInvocationResult"
            ),
            None,
        )
        if result_class is None:
            self.fail("BoundModelInferenceInvocationResult is not defined")

        result_fields = tuple(
            statement.target.id
            for statement in result_class.body
            if isinstance(statement, ast.AnnAssign) and isinstance(statement.target, ast.Name)
        )
        self.assertEqual(
            result_fields,
            (
                "invocation_state",
                "invocation_reason",
                "response_envelope",
                "provider_error_type",
                "provider_error_reason",
                "response_error",
                "trace_state",
                "trace_reason",
                "trace_event_id",
                "trace_event_sequence",
            ),
        )
        self.assertFalse(
            {
                "invocation_result",
                "preparation",
                "request_envelope",
                "preflight",
                "providers",
                "app_home",
                "plugin_source_roots",
            }.intersection(result_fields)
        )

    def test_adr_115_delegated_model_invocation_stays_in_model_app_service(
        self,
    ) -> None:
        allowed_package_paths = {
            Path("app") / "services" / "models" / "inference" / "commands.py",
        }
        plugin_root = PROJECT_ROOT / "plugins"
        plugin_python_files = (
            tuple(
                sorted(
                    path
                    for path in plugin_root.rglob("*.py")
                    if path.is_file() and "__pycache__" not in path.parts
                )
            )
            if plugin_root.exists()
            else ()
        )
        forbidden_symbols = ("bound_model_inference_invoker_from_prepared",)
        offenders = []

        for path in (*python_source_files(), *plugin_python_files):
            if path.is_relative_to(PACKAGE_ROOT) and (
                path.relative_to(PACKAGE_ROOT) in allowed_package_paths
            ):
                continue
            offenders.extend(text_symbol_references(path, forbidden_symbols))
            offenders.extend(self._delegated_model_invocation_ast_references(path))

        self.assertEqual(offenders, [])

    def test_adr_115_delegated_relation_is_durable_and_inspectable(self) -> None:
        source = (
            PROJECT_ROOT
            / "docs"
            / "adr"
            / "decisions/models/ADR-115-composite-model-provider-safety-and-agent-runtime-separation-boundary.md"
        ).read_text(encoding="utf-8")
        normalized_source = re.sub(r"\s+", " ", source)
        required_contract_terms = (
            "core.model_invocation.delegated_model_inference",
            "exact parent terminal model event",
            "child capability trace event",
            "delegation-intent event",
            "terminal relation failure prevents parent success",
            "inspectable",
        )

        self.assertIn("## Status\n\nAccepted", source)
        for term in required_contract_terms:
            with self.subTest(term=term):
                self.assertIn(term, normalized_source)

    def test_adr_115_composite_binding_contract_does_not_depend_on_runtime_loader(
        self,
    ) -> None:
        service_path = PACKAGE_ROOT / "app" / "services" / "models" / "inference" / "bindings.py"
        forbidden_import_prefixes = (
            "branespace.app.cli",
            "branespace.app.server",
            "branespace.app.services.governance.capabilities.invocation_traces",
            "branespace.app.services.governance.capabilities.invocations",
            "branespace.app.services.extensions.runtime",
            "branespace.app.services.extensions.management.lifecycle",
            "branespace.data_layer",
            "branespace.kernel.services.extensions.plugins",
            "branespace.surfaces",
            "fastapi",
            "starlette",
            "uvicorn",
        )
        forbidden_symbols = (
            "APIRouter",
            "HTTPException",
            "ProviderHandler",
            "ProviderInvocationContext",
            "ProviderRuntimeConnectionContext",
            "activate_plugin(",
            "add_parser",
            "append_event",
            "argparse",
            "connect_database",
            "entrypoints",
            "handler(",
            "initialize_database",
            "install_plugin(",
            "load_plugin_runtime_providers",
            "manifest",
            "migrations",
            "plugin.json",
            "provider_handlers",
            "settings_schema",
            "trace_event",
        )
        import_offenders = []

        for reference in import_references_with_package_context(service_path, PACKAGE_ROOT):
            if imports_forbidden_prefix(reference.module_name, forbidden_import_prefixes):
                import_offenders.append(
                    f"{service_path.relative_to(PACKAGE_ROOT)} imports "
                    f"{reference.module_name} on line {reference.lineno}"
                )

        self.assertEqual(import_offenders, [])
        self.assertEqual(text_symbol_references(service_path, forbidden_symbols), ())

    def test_adr_115_composite_model_runtime_has_no_agent_runtime_mutation_power(
        self,
    ) -> None:
        service_paths = (
            PACKAGE_ROOT / "app" / "services" / "models" / "inference" / "commands.py",
            PACKAGE_ROOT / "app" / "services" / "models" / "inference" / "delegation_runtime.py",
        )
        forbidden_import_prefixes = (
            "branespace.kernel.domain.extensions.runtime",
            "branespace.kernel.services.extensions.runtime",
            "branespace.data_layer.sqlite.extensions.runtime",
        )
        forbidden_symbols = (
            "create_job(",
            "transition_job(",
            "create_run(",
            "transition_run(",
            "create_move(",
            "transition_move(",
        )
        offenders = []
        for service_path in service_paths:
            for imported_name in imported_module_names(service_path):
                if imports_forbidden_prefix(imported_name, forbidden_import_prefixes):
                    offenders.append(
                        f"{service_path.relative_to(PACKAGE_ROOT)} imports {imported_name}"
                    )
            offenders.extend(text_symbol_references(service_path, forbidden_symbols))

        self.assertEqual(offenders, [])

    def test_adr_112_downstream_binding_inspection_stays_read_only_app_service(
        self,
    ) -> None:
        service_path = (
            PACKAGE_ROOT / "app" / "services" / "models" / "inference" / "binding_inspection.py"
        )
        allowed_data_layer_member_imports = ()
        forbidden_import_prefixes = (
            "branespace.app.cli",
            "branespace.app.server",
            "branespace.app.services.governance.capabilities.invocation_traces",
            "branespace.app.services.governance.capabilities.invocations",
            "branespace.app.services.extensions.management.lifecycle.commands",
            "branespace.data_layer.sqlite.capability_invocation_traces",
            "branespace.data_layer.sqlite.substrate.events",
            "branespace.data_layer.sqlite.extensions.plugins",
            "branespace.surfaces",
            "fastapi",
            "starlette",
            "uvicorn",
        )
        forbidden_symbols = (
            "APIRouter",
            "HTTPException",
            "ProviderHandler",
            "ProviderInvocationContext",
            "ProviderRuntimeConnectionContext",
            "SQLiteEventStore",
            "SQLitePluginLifecycleStore",
            "activate_plugin(",
            "add_parser",
            "append_event",
            "argparse",
            "brane_types",
            "capability_invocation_trace",
            "connection_types",
            "connect_database",
            "deactivate_plugin(",
            "enable_plugin(",
            "event_types",
            "handler(",
            "initialize_database",
            "install_plugin(",
            "invoke_capability_provider",
            "invoke_local_model_inference",
            "invoke_model_inference",
            "invoke_prepared_model_inference_provider",
            "migrations",
            "plugin.json",
            "provider_handlers",
            "relation_types",
            "settings_schema",
            "trace_event",
            "trace_id",
        )
        import_offenders = []
        source = service_path.read_text(encoding="utf-8")

        data_layer_member_imports = tuple(
            reference.module_name for reference in data_layer_import_member_references(service_path)
        )
        for reference in broad_data_layer_import_references(service_path):
            import_offenders.append(
                f"{service_path.relative_to(PACKAGE_ROOT)} imports "
                f"{reference.module_name} on line {reference.lineno}"
            )
        for reference in import_references_with_package_context(service_path, PACKAGE_ROOT):
            if imports_forbidden_prefix(reference.module_name, forbidden_import_prefixes):
                import_offenders.append(
                    f"{service_path.relative_to(PACKAGE_ROOT)} imports "
                    f"{reference.module_name} on line {reference.lineno}"
                )

        self.assertEqual(data_layer_member_imports, allowed_data_layer_member_imports)
        self.assertEqual(import_offenders, [])
        self.assertIn("plan_model_inference_provider_bindings(", source)
        self.assertNotIn("plan_model_inference_downstream_binding(", source)
        self.assertEqual(text_symbol_references(service_path, forbidden_symbols), ())
