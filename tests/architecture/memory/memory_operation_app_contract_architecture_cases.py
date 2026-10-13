from __future__ import annotations

import ast
from pathlib import Path
from unittest.mock import patch

from .memory_operation_app_architecture_support import (
    _OPEN_BAG_FIELD_NAMES,
    MEMORY_OPERATION_APP_ROOTS,
    MEMORY_OPERATION_BINDINGS_PATH,
    MEMORY_OPERATION_DTOS_PATH,
    MEMORY_OPERATION_EXECUTION_PROFILES_PATH,
    MEMORY_OPERATION_PLAN_PATHS,
    MEMORY_OPERATION_PLANS_PATH,
    PACKAGE_ROOT,
    _dataclass_options,
    _display_path,
    _memory_binding_from_parts_references,
    _open_annotation,
    _plan_input_shape_references,
    _python_source_files,
    _raw_public_input_references,
    _semantic_content_identity_name,
)


class _MemoryBindingConstructorReferenceHelperCases:
    def test_raw_input_guard_distinguishes_memory_from_other_authority_owners(self):
        generic = "surfaces/http/features/fixture/contracts.py"
        for path, source, expected in (
            (generic, "def inspect_record(*, authority_scope_digest: str): pass", 0),
            (generic, "def check_provider(*, provider_plugin_id: str): pass", 0),
            (
                "surfaces/http/features/memory/contracts.py",
                "def grant(*, authority_scope_digest: str): pass",
                1,
            ),
            (
                generic,
                "from branespace.app.services.memory.operation_authority import grant as add\n"
                "def submit(*, raw_scope: str): pass",
                1,
            ),
            (
                generic,
                "from branespace.kernel.domain import memory as domain\n"
                "def submit(*, raw_scope: str): pass",
                1,
            ),
            (generic, "def grant_memory(*, authority_scope_digest: str): pass", 1),
            (generic, "class MemoryGrantInput:\n    scope_json: str", 1),
            (generic, "def grant(*, memory_scope_id: str, binding_digest: str): pass", 1),
            (generic, 'CAPABILITY = "memory.observe"\ndef grant(*, raw_scope: str): pass', 1),
            (
                generic,
                'parser.add_argument("--memory-scope-id")\nparser.add_argument("--raw-scope")',
                1,
            ),
            (generic, "class MemoryGrantProjection:\n    authority_scope_digest: str", 0),
        ):
            with (
                self.subTest(path=path, source=source),
                patch.object(Path, "read_text", return_value=source),
            ):
                self.assertEqual(len(_raw_public_input_references(PACKAGE_ROOT / path)), expected)

    def test_detects_direct_aliased_module_and_assigned_class_references(self) -> None:
        source = """
from branespace.kernel.domain.memory.memory_operation_authority import (
    MemoryObserveBinding,
    MemoryRecallBinding as Recall,
)
import branespace.kernel.domain.memory.memory_operation_authority as authority

ObserveAlias = MemoryObserveBinding
one = ObserveAlias.from_parts()
two = Recall.from_parts()
three = authority.MemoryObserveBinding.from_parts()
four = getattr(authority.MemoryRecallBinding, "from_parts")
"""
        self.assertEqual(
            _memory_binding_from_parts_references(source),
            (
                ("MemoryObserveBinding", 9),
                ("MemoryRecallBinding", 10),
                ("MemoryObserveBinding", 11),
                ("MemoryRecallBinding", 12),
            ),
        )

    def test_ignores_unrelated_from_parts_and_safe_memory_constructors(self) -> None:
        source = """
from branespace.kernel.domain.memory.memory_operation_authority import MemoryObserveBinding

class Unrelated:
    @classmethod
    def from_parts(cls):
        return cls()

safe = MemoryObserveBinding.from_payload({})
scope = Unrelated.from_parts()
"""

        self.assertEqual(_memory_binding_from_parts_references(source), ())


class _MemoryOperationAppContractArchitectureCases:
    def test_raw_binding_constructors_have_one_exact_production_seam(self) -> None:
        allowed_path = MEMORY_OPERATION_BINDINGS_PATH
        offenders = []
        allowed_references: tuple[tuple[str, int], ...] = ()

        for path in _python_source_files(PACKAGE_ROOT):
            references = _memory_binding_from_parts_references(path.read_text(encoding="utf-8"))
            if path == allowed_path:
                allowed_references = references
                continue
            offenders.extend(
                f"{_display_path(path)} references {class_name}.from_parts on line {lineno}"
                for class_name, lineno in references
            )

        self.assertEqual(offenders, [])
        self.assertEqual(
            tuple(class_name for class_name, _ in allowed_references),
            ("MemoryObserveBinding", "MemoryRecallBinding"),
        )

    def test_memory_binding_public_inputs_never_accept_raw_digest_or_scope_fields(self) -> None:
        checked_roots = (
            *MEMORY_OPERATION_APP_ROOTS,
            PACKAGE_ROOT / "app" / "cli",
            PACKAGE_ROOT / "app" / "server",
            PACKAGE_ROOT / "surfaces" / "http",
        )
        offenders = []
        for root in checked_roots:
            if not root.exists():
                continue
            for path in _python_source_files(root):
                offenders.extend(_raw_public_input_references(path))

        self.assertEqual(offenders, [])

    def test_public_derivers_require_exact_typed_runtime_evidence_and_profiles(self) -> None:
        tree = ast.parse(MEMORY_OPERATION_BINDINGS_PATH.read_text(encoding="utf-8"))
        functions = {
            node.name: node
            for node in tree.body
            if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef)
        }
        expected_parameters = (
            ("caller_activation", "ActivatedPluginManifestDigest"),
            ("provider", "ActiveCapabilityProviderDescriptor"),
            ("provider_activation", "ActivatedPluginManifestDigest"),
            ("provider_contract", "ProviderContractSidecarResult"),
            ("participant_ordinal", "int"),
            ("participant_required", "bool"),
            ("memory_scope", "MemoryScopeProfile"),
            ("recipient", "MemoryRecipientProfile"),
            ("downstream_flow", "MemoryDownstreamFlowProfile"),
            ("policy", "MemoryPolicyProfile"),
            ("limits", "MemoryLimitsProfile"),
            ("dependency", "MemoryDependencyProfile"),
        )
        expected_returns = {
            "derive_memory_observe_binding": "MemoryObserveBinding",
            "derive_memory_recall_binding": "MemoryRecallBinding",
        }

        for function_name, expected_return in expected_returns.items():
            with self.subTest(function_name=function_name):
                function = functions.get(function_name)
                self.assertIsNotNone(function)
                assert function is not None
                self.assertEqual(function.args.posonlyargs, [])
                self.assertEqual(function.args.args, [])
                self.assertIsNone(function.args.vararg)
                self.assertIsNone(function.args.kwarg)
                self.assertEqual(function.args.kw_defaults, [None] * len(expected_parameters))
                self.assertEqual(
                    tuple(
                        (argument.arg, ast.unparse(argument.annotation))
                        for argument in function.args.kwonlyargs
                    ),
                    expected_parameters,
                )
                self.assertIsNotNone(function.returns)
                assert function.returns is not None
                self.assertEqual(ast.unparse(function.returns), expected_return)

    def test_execution_profile_resolution_stays_private_typed_and_effect_free(self) -> None:
        source = MEMORY_OPERATION_EXECUTION_PROFILES_PATH.read_text(encoding="utf-8")
        tree = ast.parse(source)
        functions = {
            node.name: node
            for node in tree.body
            if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef)
        }
        expected = {
            "_resolve_memory_observe_execution_profile": (
                "PreparedMemoryObserveParticipant",
                "_MemoryObserveExecutionProfile",
            ),
            "_resolve_memory_recall_execution_profile": (
                "PreparedMemoryRecallParticipant",
                "_MemoryRecallExecutionProfile",
            ),
        }
        for function_name, (participant_type, return_type) in expected.items():
            with self.subTest(function_name=function_name):
                function = functions.get(function_name)
                self.assertIsNotNone(function)
                assert function is not None
                self.assertEqual(function.args.posonlyargs, [])
                self.assertEqual(function.args.args, [])
                self.assertIsNone(function.args.vararg)
                self.assertIsNone(function.args.kwarg)
                self.assertEqual(
                    tuple(
                        (argument.arg, ast.unparse(argument.annotation))
                        for argument in function.args.kwonlyargs
                    ),
                    (("participant", participant_type),),
                )
                self.assertEqual(function.args.kw_defaults, [None])
                self.assertIsNotNone(function.returns)
                assert function.returns is not None
                self.assertEqual(ast.unparse(function.returns), return_type)

        all_assignment = next(
            node
            for node in tree.body
            if isinstance(node, ast.AnnAssign)
            and isinstance(node.target, ast.Name)
            and node.target.id == "__all__"
        )
        self.assertEqual(ast.literal_eval(all_assignment.value), ())
        self.assertFalse(
            any(
                isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef)
                and not node.name.startswith("_")
                for node in tree.body
            )
        )

        forbidden_import_prefixes = (
            "asyncio",
            "branespace.app.cli",
            "branespace.app.server",
            "branespace.app.services.governance.capabilities.invocations",
            "branespace.app.services.memory.provider_databases",
            "branespace.app.services.extensions.runtime",
            "branespace.app.services.governance.connection_context",
            "branespace.data_layer",
            "branespace.surfaces",
            "sqlite3",
            "threading",
            "time",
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
                    offenders.append(imported_name)
        self.assertEqual(offenders, [])

    def test_stable_profile_dtos_are_closed_content_free_value_objects(self) -> None:
        tree = ast.parse(MEMORY_OPERATION_DTOS_PATH.read_text(encoding="utf-8"))
        expected_profiles = {
            "MemoryDownstreamFlowProfile": "downstream_flow_id",
            "MemoryLimitsProfile": "limits_id",
            "MemoryPolicyProfile": "policy_id",
            "MemoryRecipientProfile": "recipient_id",
            "MemoryScopeProfile": "memory_scope_id",
        }
        classes = {node.name: node for node in tree.body if isinstance(node, ast.ClassDef)}

        self.assertEqual(expected_profiles.keys() - classes.keys(), set())
        for class_name, expected_field in expected_profiles.items():
            with self.subTest(class_name=class_name):
                class_node = classes[class_name]
                options = _dataclass_options(class_node)
                self.assertIsNotNone(options)
                assert options is not None
                self.assertIs(options.get("frozen"), True)
                self.assertIs(options.get("slots"), True)
                fields = tuple(
                    statement
                    for statement in class_node.body
                    if isinstance(statement, ast.AnnAssign)
                    and isinstance(statement.target, ast.Name)
                )
                self.assertEqual(
                    tuple(statement.target.id for statement in fields),
                    (expected_field,),
                )
                self.assertEqual(
                    tuple(ast.unparse(statement.annotation) for statement in fields),
                    ("str",),
                )

        offenders = []
        for class_node in classes.values():
            for statement in class_node.body:
                if not isinstance(statement, ast.AnnAssign):
                    continue
                if not isinstance(statement.target, ast.Name):
                    continue
                field_name = statement.target.id
                annotation = ast.unparse(statement.annotation)
                if field_name in _OPEN_BAG_FIELD_NAMES:
                    offenders.append(f"{class_node.name}.{field_name} is an open bag")
                if _semantic_content_identity_name(field_name):
                    offenders.append(
                        f"{class_node.name}.{field_name} is a semantic content identity"
                    )
                if _open_annotation(annotation):
                    offenders.append(
                        f"{class_node.name}.{field_name} has open annotation {annotation}"
                    )

        self.assertEqual(offenders, [])

    def test_stable_memory_plan_inputs_have_no_semantic_hashes_or_open_bags(self) -> None:
        offenders = []
        for root in MEMORY_OPERATION_APP_ROOTS:
            for path in _python_source_files(root):
                offenders.extend(_plan_input_shape_references(path))

        self.assertEqual(offenders, [])

    def test_binding_deriver_is_pure_and_has_no_database_facet_dependency(self) -> None:
        source = MEMORY_OPERATION_BINDINGS_PATH.read_text(encoding="utf-8")
        tree = ast.parse(source)
        forbidden_import_prefixes = (
            "branespace.app.server",
            "branespace.app.services.memory.provider_databases",
            "branespace.bootstrap",
            "branespace.data_layer",
            "branespace.surfaces",
            "importlib",
            "os",
            "pathlib",
            "runpy",
            "sqlite3",
            "subprocess",
            "tempfile",
        )
        forbidden_effect_calls = frozenset(
            {
                "_open_memory_provider_database",
                "_prepare_memory_provider_database",
                "append_event",
                "connect_database",
                "database_path",
                "execute",
                "executemany",
                "executescript",
                "initialize_database",
                "invoke_capability_provider",
                "invoke_prepared_capability_provider",
                "invoke_provider_handler",
                "load_and_mount_plugin_runtime",
                "load_plugin_runtime_providers",
                "open",
                "prepare_memory_provider_database_context",
                "read_bytes",
                "read_text",
                "write_bytes",
                "write_text",
            }
        )
        forbidden_symbols = frozenset(
            {
                "MemoryProviderDatabaseContext",
                "MemoryProviderDatabaseOperation",
                "database_binding_digest",
                "operation_binding_digest",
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
            if isinstance(node, ast.Call):
                callee_name: str | None = None
                if isinstance(node.func, ast.Name):
                    callee_name = node.func.id
                elif isinstance(node.func, ast.Attribute):
                    callee_name = node.func.attr
                if callee_name in forbidden_effect_calls:
                    offenders.append(f"calls {callee_name} on line {node.lineno}")
            if isinstance(node, ast.Name) and node.id in forbidden_symbols:
                offenders.append(f"references {node.id} on line {node.lineno}")
            if isinstance(node, ast.Attribute) and node.attr in forbidden_symbols:
                offenders.append(f"references {node.attr} on line {node.lineno}")
            if (
                isinstance(node, ast.Constant)
                and isinstance(node.value, str)
                and node.value in forbidden_symbols
            ):
                offenders.append(f"references {node.value} on line {node.lineno}")

        self.assertEqual(offenders, [])

    def test_prepared_plans_do_not_prepare_or_open_private_databases(self) -> None:
        forbidden_import_prefixes = (
            "branespace.app.services.memory.provider_databases",
            "branespace.data_layer",
            "sqlite3",
        )
        forbidden_calls = frozenset(
            {
                "_open_memory_provider_database",
                "_prepare_memory_provider_database",
                "connect_database",
                "handler",
                "invoke_capability_provider",
                "invoke_prepared_capability_provider",
                "invoke_provider_handler",
                "open_memory_provider_database_context",
                "prepare_memory_provider_database_context",
            }
        )
        forbidden_symbols = frozenset(
            {
                "MemoryProviderDatabaseBinding",
                "MemoryProviderDatabaseContext",
                "database_binding_digest",
                "operation_binding_digest",
            }
        )
        offenders = []

        for path in MEMORY_OPERATION_PLAN_PATHS:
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
                if isinstance(node, ast.Call):
                    callee_name = (
                        node.func.id
                        if isinstance(node.func, ast.Name)
                        else node.func.attr
                        if isinstance(node.func, ast.Attribute)
                        else None
                    )
                    if callee_name in forbidden_calls:
                        offenders.append(f"{display} calls {callee_name} on line {node.lineno}")
                if isinstance(node, ast.Name) and node.id in forbidden_symbols:
                    offenders.append(f"{display} references {node.id} on line {node.lineno}")
                if isinstance(node, ast.Attribute) and node.attr in forbidden_symbols:
                    offenders.append(f"{display} references {node.attr} on line {node.lineno}")

        self.assertEqual(offenders, [])

    def test_prepared_plan_trust_acquisition_returns_fresh_typed_objects(self) -> None:
        tree = ast.parse(MEMORY_OPERATION_PLANS_PATH.read_text(encoding="utf-8"))
        functions = {
            node.name: node
            for node in tree.body
            if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef)
        }
        expected_revalidators = {
            "revalidate_prepared_memory_observe_participant": ("PreparedMemoryObserveParticipant"),
            "revalidate_prepared_memory_recall_participant": ("PreparedMemoryRecallParticipant"),
            "revalidate_prepared_memory_observe_plan": "PreparedMemoryObservePlan",
            "revalidate_prepared_memory_recall_plan": "PreparedMemoryRecallPlan",
        }
        self.assertEqual(
            tuple(
                name
                for name in functions
                if name.startswith("prepared_memory_") and name.endswith("_matches")
            ),
            (),
        )
        for function_name, expected_return in expected_revalidators.items():
            with self.subTest(function_name=function_name):
                function = functions.get(function_name)
                self.assertIsNotNone(function)
                assert function is not None
                self.assertIsNotNone(function.returns)
                assert function.returns is not None
                self.assertEqual(ast.unparse(function.returns), expected_return)
