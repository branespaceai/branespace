from __future__ import annotations

import ast
import unittest
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
PACKAGE_ROOT = PROJECT_ROOT / "branespace"
MEMORY_OPERATION_APP_ROOT = PACKAGE_ROOT / "app" / "services" / "memory_operations"
MEMORY_OPERATION_BINDINGS_PATH = MEMORY_OPERATION_APP_ROOT / "bindings.py"
MEMORY_OPERATION_DTOS_PATH = MEMORY_OPERATION_APP_ROOT / "dtos.py"
MEMORY_OPERATION_PLANS_PATH = MEMORY_OPERATION_APP_ROOT / "plans.py"
MEMORY_OPERATION_AUTHORITY_COMMANDS_PATH = MEMORY_OPERATION_APP_ROOT / "authority_commands.py"
MEMORY_OPERATION_AUTHORITY_CHECKS_PATH = MEMORY_OPERATION_APP_ROOT / "authority_checks.py"
MEMORY_OPERATION_DATABASE_FACETS_PATH = MEMORY_OPERATION_APP_ROOT / "database_facets.py"
MEMORY_OPERATION_EXECUTION_PROFILES_PATH = MEMORY_OPERATION_APP_ROOT / "execution_profiles.py"
MEMORY_OPERATION_INVOCATION_EVENTS_PATH = MEMORY_OPERATION_APP_ROOT / "invocation_events.py"
MEMORY_OPERATION_OBSERVATIONS_PATH = MEMORY_OPERATION_APP_ROOT / "observations.py"
MEMORY_OPERATION_ACTIVE_GENERATION_PINS_PATH = (
    MEMORY_OPERATION_APP_ROOT / "active_generation_pins.py"
)
MEMORY_OPERATION_FANOUT_PATH = MEMORY_OPERATION_APP_ROOT / "fanout.py"
MEMORY_OBSERVE_INVOCATIONS_PATH = MEMORY_OPERATION_APP_ROOT / "observe_invocations.py"
MEMORY_RECALL_INVOCATIONS_PATH = MEMORY_OPERATION_APP_ROOT / "recall_invocations.py"

_MEMORY_AUTHORITY_MODULE = "branespace.kernel.domain.memory_operation_authority"
_MEMORY_BINDING_CLASS_NAMES = frozenset(
    {
        "MemoryObserveBinding",
        "MemoryRecallBinding",
    }
)
_RAW_MEMORY_BINDING_INPUT_NAMES = frozenset(
    {
        "authority_scope_digest",
        "authority_scope_schema_id",
        "binding_digest",
        "binding_schema_id",
        "caller_activated_manifest_digest",
        "dependency_digest",
        "downstream_flow_digest",
        "limits_digest",
        "memory_scope_digest",
        "provider_activated_manifest_digest",
        "provider_plugin_id",
        "provider_runtime_artifact_revision",
        "raw_scope",
        "recipient_digest",
        "scope_json",
        "policy_digest",
    }
)
_OUTPUT_ONLY_MEMORY_APP_CLASS_NAMES = frozenset(
    {
        "MemoryOperationAuthorityCommandResult",
        "_MemoryObserveFanoutLaneResult",
        "_MemoryObserveFanoutResult",
        "_MemoryRecallAttributedItem",
        "_MemoryRecallFanoutLaneResult",
        "_MemoryRecallFanoutResult",
    }
)
_OPEN_BAG_FIELD_NAMES = frozenset(
    {
        "attributes",
        "context",
        "data",
        "extensions",
        "extra",
        "extras",
        "metadata",
        "options",
        "payload",
    }
)
_SEMANTIC_VALUE_TOKENS = frozenset(
    {
        "body",
        "content",
        "goal",
        "input",
        "message",
        "payload",
        "prompt",
        "text",
    }
)
_CONTENT_IDENTITY_TOKENS = frozenset(
    {
        "checksum",
        "digest",
        "fingerprint",
        "hash",
    }
)


def _python_source_files(root: Path) -> tuple[Path, ...]:
    return tuple(
        sorted(
            path
            for path in root.rglob("*.py")
            if path.is_file() and "__pycache__" not in path.parts
        )
    )


def _display_path(path: Path) -> str:
    try:
        return path.relative_to(PROJECT_ROOT).as_posix()
    except ValueError:
        return str(path)


def _dotted_name(node: ast.AST) -> str | None:
    parts: list[str] = []
    current = node
    while isinstance(current, ast.Attribute):
        parts.append(current.attr)
        current = current.value
    if not isinstance(current, ast.Name):
        return None
    parts.append(current.id)
    return ".".join(reversed(parts))


def _memory_binding_from_parts_references(
    source: str,
) -> tuple[tuple[str, int], ...]:
    """Return exact Memory binding raw-constructor references in one source file."""

    tree = ast.parse(source)
    class_aliases: dict[str, str] = {}
    module_aliases: set[str] = set()

    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom):
            if node.module == _MEMORY_AUTHORITY_MODULE:
                for alias in node.names:
                    if alias.name in _MEMORY_BINDING_CLASS_NAMES:
                        class_aliases[alias.asname or alias.name] = alias.name
                continue
            if node.module == "branespace.kernel.domain":
                for alias in node.names:
                    if alias.name == "memory_operation_authority":
                        module_aliases.add(alias.asname or alias.name)
                continue
        if isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name != _MEMORY_AUTHORITY_MODULE:
                    continue
                module_aliases.add(alias.asname or alias.name.partition(".")[0])

    def resolved_class(node: ast.AST) -> str | None:
        if isinstance(node, ast.Name):
            return class_aliases.get(node.id)
        if not isinstance(node, ast.Attribute) or node.attr not in _MEMORY_BINDING_CLASS_NAMES:
            return None
        dotted = _dotted_name(node)
        if dotted is None:
            return None
        prefix, _, class_name = dotted.rpartition(".")
        if prefix == _MEMORY_AUTHORITY_MODULE or prefix in module_aliases:
            return class_name
        return None

    assignments = tuple(
        node for node in ast.walk(tree) if isinstance(node, ast.Assign | ast.AnnAssign)
    )
    changed = True
    while changed:
        changed = False
        for assignment in assignments:
            value = assignment.value
            if value is None:
                continue
            class_name = resolved_class(value)
            if class_name is None:
                continue
            targets = (
                assignment.targets if isinstance(assignment, ast.Assign) else (assignment.target,)
            )
            for target in targets:
                if not isinstance(target, ast.Name) or target.id in class_aliases:
                    continue
                class_aliases[target.id] = class_name
                changed = True

    references: set[tuple[str, int]] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Attribute) and node.attr == "from_parts":
            class_name = resolved_class(node.value)
            if class_name is not None:
                references.add((class_name, node.lineno))
            continue
        if not isinstance(node, ast.Call) or not isinstance(node.func, ast.Name):
            continue
        if node.func.id != "getattr" or len(node.args) < 2:
            continue
        member = node.args[1]
        if not (isinstance(member, ast.Constant) and member.value == "from_parts"):
            continue
        class_name = resolved_class(node.args[0])
        if class_name is not None:
            references.add((class_name, node.lineno))

    return tuple(sorted(references, key=lambda item: (item[1], item[0])))


def _function_parameter_names(function: ast.FunctionDef | ast.AsyncFunctionDef) -> tuple[str, ...]:
    arguments = function.args
    names = [argument.arg for argument in arguments.posonlyargs]
    names.extend(argument.arg for argument in arguments.args)
    if arguments.vararg is not None:
        names.append(arguments.vararg.arg)
    names.extend(argument.arg for argument in arguments.kwonlyargs)
    if arguments.kwarg is not None:
        names.append(arguments.kwarg.arg)
    return tuple(names)


def _input_like_class(class_name: str) -> bool:
    return class_name.endswith(("Body", "Command", "Input", "Params", "Query", "Request"))


def _raw_public_input_references(path: Path) -> tuple[str, ...]:
    source = path.read_text(encoding="utf-8")
    tree = ast.parse(source)
    relative = path.relative_to(PACKAGE_ROOT)
    is_memory_app_file = relative.parts[:3] == ("app", "services", "memory_operations")
    offenders: set[tuple[int, str]] = set()

    for node in ast.walk(tree):
        if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef):
            for parameter_name in _function_parameter_names(node):
                if parameter_name in _RAW_MEMORY_BINDING_INPUT_NAMES:
                    offenders.add((node.lineno, f"parameter {parameter_name}"))
            continue
        if isinstance(node, ast.ClassDef):
            if is_memory_app_file and node.name in _OUTPUT_ONLY_MEMORY_APP_CLASS_NAMES:
                continue
            if not is_memory_app_file and not _input_like_class(node.name):
                continue
            for statement in node.body:
                if not isinstance(statement, ast.AnnAssign):
                    continue
                if not isinstance(statement.target, ast.Name):
                    continue
                if statement.target.id in _RAW_MEMORY_BINDING_INPUT_NAMES:
                    offenders.add((statement.lineno, f"input field {statement.target.id}"))
            continue
        if not (
            isinstance(node, ast.Constant)
            and isinstance(node.value, str)
            and node.value.startswith("--")
        ):
            continue
        option_name = node.value[2:].replace("-", "_")
        if option_name in _RAW_MEMORY_BINDING_INPUT_NAMES:
            offenders.add((node.lineno, f"CLI option {node.value}"))

    return tuple(
        f"{_display_path(path)} accepts raw Memory {reference} on line {lineno}"
        for lineno, reference in sorted(offenders)
    )


def _semantic_content_identity_name(name: str) -> bool:
    tokens = frozenset(part for part in name.casefold().split("_") if part)
    return bool(tokens & _SEMANTIC_VALUE_TOKENS) and bool(tokens & _CONTENT_IDENTITY_TOKENS)


def _dataclass_options(class_node: ast.ClassDef) -> dict[str, object] | None:
    for decorator in class_node.decorator_list:
        if isinstance(decorator, ast.Name) and decorator.id == "dataclass":
            return {}
        if not isinstance(decorator, ast.Call):
            continue
        if not isinstance(decorator.func, ast.Name) or decorator.func.id != "dataclass":
            continue
        options: dict[str, object] = {}
        for keyword in decorator.keywords:
            if keyword.arg is None or not isinstance(keyword.value, ast.Constant):
                options[keyword.arg or "**"] = ast.unparse(keyword.value)
            else:
                options[keyword.arg] = keyword.value.value
        return options
    return None


def _open_annotation(annotation: str) -> bool:
    return annotation in {"Any", "object"} or any(
        marker in annotation
        for marker in (
            "Mapping[",
            "MutableMapping[",
            "dict[",
        )
    )


def _plan_input_shape_references(path: Path) -> tuple[str, ...]:
    """Reject semantic hashes and open bags from stable public plan inputs."""

    tree = ast.parse(path.read_text(encoding="utf-8"))
    offenders: set[tuple[int, str]] = set()

    def inspect_input(name: str, annotation: ast.expr | None, lineno: int) -> None:
        if name in {"self", "cls"} or name.startswith("_"):
            return
        rendered_annotation = None if annotation is None else ast.unparse(annotation)
        if name in _OPEN_BAG_FIELD_NAMES:
            offenders.add((lineno, f"open input {name}"))
        if _semantic_content_identity_name(name):
            offenders.add((lineno, f"semantic content identity {name}"))
        if rendered_annotation is not None and _open_annotation(rendered_annotation):
            offenders.add((lineno, f"open annotation {name}: {rendered_annotation}"))

    for node in ast.walk(tree):
        if isinstance(node, ast.ClassDef):
            if _dataclass_options(node) is None:
                continue
            for statement in node.body:
                if not isinstance(statement, ast.AnnAssign):
                    continue
                if not isinstance(statement.target, ast.Name):
                    continue
                inspect_input(
                    statement.target.id,
                    statement.annotation,
                    statement.lineno,
                )
            continue
        if not isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef):
            continue
        if not (
            node.name == "__init__"
            or node.name.startswith("derive_")
            or node.name.startswith("for_")
        ):
            continue
        for argument in (
            *node.args.posonlyargs,
            *node.args.args,
            *node.args.kwonlyargs,
        ):
            inspect_input(argument.arg, argument.annotation, argument.lineno)
        if node.args.vararg is not None:
            inspect_input(
                node.args.vararg.arg,
                node.args.vararg.annotation,
                node.args.vararg.lineno,
            )
        if node.args.kwarg is not None:
            inspect_input(
                node.args.kwarg.arg,
                node.args.kwarg.annotation,
                node.args.kwarg.lineno,
            )

    return tuple(
        f"{_display_path(path)} exposes {reference} on line {lineno}"
        for lineno, reference in sorted(offenders)
    )


class MemoryBindingConstructorReferenceHelperTests(unittest.TestCase):
    def test_detects_direct_aliased_module_and_assigned_class_references(self) -> None:
        source = """
from branespace.kernel.domain.memory_operation_authority import (
    MemoryObserveBinding,
    MemoryRecallBinding as Recall,
)
import branespace.kernel.domain.memory_operation_authority as authority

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
from branespace.kernel.domain.memory_operation_authority import MemoryObserveBinding

class Unrelated:
    @classmethod
    def from_parts(cls):
        return cls()

safe = MemoryObserveBinding.from_payload({})
scope = Unrelated.from_parts()
"""

        self.assertEqual(_memory_binding_from_parts_references(source), ())


class MemoryOperationAppArchitectureTests(unittest.TestCase):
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
            MEMORY_OPERATION_APP_ROOT,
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
            "branespace.app.services.capability_invocations",
            "branespace.app.services.memory_provider_databases",
            "branespace.app.services.plugin_runtime",
            "branespace.app.services.runtime_connection_context",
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
        for path in _python_source_files(MEMORY_OPERATION_APP_ROOT):
            offenders.extend(_plan_input_shape_references(path))

        self.assertEqual(offenders, [])

    def test_binding_deriver_is_pure_and_has_no_database_facet_dependency(self) -> None:
        source = MEMORY_OPERATION_BINDINGS_PATH.read_text(encoding="utf-8")
        tree = ast.parse(source)
        forbidden_import_prefixes = (
            "branespace.app.server",
            "branespace.app.services.memory_provider_databases",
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
        source = MEMORY_OPERATION_PLANS_PATH.read_text(encoding="utf-8")
        tree = ast.parse(source)
        forbidden_import_prefixes = (
            "branespace.app.services.memory_provider_databases",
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
                callee_name = (
                    node.func.id
                    if isinstance(node.func, ast.Name)
                    else node.func.attr
                    if isinstance(node.func, ast.Attribute)
                    else None
                )
                if callee_name in forbidden_calls:
                    offenders.append(f"calls {callee_name} on line {node.lineno}")
            if isinstance(node, ast.Name) and node.id in forbidden_symbols:
                offenders.append(f"references {node.id} on line {node.lineno}")
            if isinstance(node, ast.Attribute) and node.attr in forbidden_symbols:
                offenders.append(f"references {node.attr} on line {node.lineno}")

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

    def test_authority_mutation_never_invokes_providers_or_private_database_facet(
        self,
    ) -> None:
        source = MEMORY_OPERATION_AUTHORITY_COMMANDS_PATH.read_text(encoding="utf-8")
        tree = ast.parse(source)
        forbidden_import_prefixes = (
            "branespace.app.services.capability_invocations",
            "branespace.app.services.memory_provider_databases",
            "branespace.app.services.model_embedding.commands",
            "branespace.app.services.model_inference.commands",
            "branespace.data_layer.sqlite.plugins",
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
            "_inspect_memory_observe_plan_authority": ("app_home", "plan"),
            "_inspect_memory_recall_plan_authority": ("app_home", "plan"),
            "_require_current_memory_observe_authority": ("app_home", "participant"),
            "_require_current_memory_recall_authority": ("app_home", "participant"),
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
            "branespace.app.services.capability_invocations",
            "branespace.app.services.memory_operations.authority_commands",
            "branespace.app.services.memory_provider_databases",
            "branespace.app.services.model_embedding",
            "branespace.app.services.model_inference",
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
            "branespace.app.services.capability_invocations",
            "branespace.app.services.memory_operations.authority_commands",
            "branespace.app.services.memory_provider_databases",
            "branespace.app.services.model_embedding",
            "branespace.app.services.model_inference",
            "branespace.app.services.plugin_runtime",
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
            "branespace.app.services.memory_operations.authority_commands",
            "branespace.app.services.model_embedding.commands",
            "branespace.app.services.model_inference.commands",
            "branespace.data_layer.sqlite.plugins",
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
        source = MEMORY_RECALL_INVOCATIONS_PATH.read_text(encoding="utf-8")
        tree = ast.parse(source)
        package_source = (MEMORY_OPERATION_APP_ROOT / "__init__.py").read_text(encoding="utf-8")

        self.assertIn("__all__: tuple[str, ...] = ()", source)
        self.assertNotIn("recall_invocations", package_source)
        self.assertNotIn("_invoke_memory_recall_participant", package_source)
        self.assertNotIn("_invoke_memory_recall_profile_participant", package_source)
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
            for node in tree.body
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
            profile_entrypoint.args.kw_defaults,
            [None] * len(expected_profile_parameters),
        )
        self.assertIsNotNone(profile_entrypoint.returns)
        assert profile_entrypoint.returns is not None
        self.assertEqual(
            ast.unparse(profile_entrypoint.returns),
            "_MemoryRecallParticipantInvocationResult",
        )

        context_class = next(
            node
            for node in tree.body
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
            for node in tree.body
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
            "branespace.app.services.capability_invocations",
            "branespace.app.services.runtime_connection_context",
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
        for forbidden_symbol in (
            "ProviderInvocationContext",
            "invoke_capability_provider",
            "invoke_capability_provider_with_trace",
            "invoke_prepared_capability_provider",
            "invoke_provider_handler",
        ):
            self.assertNotIn(forbidden_symbol, source)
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
            if isinstance(node, ast.Name) and node.id == "ProviderInvocationContext":
                offenders.append(f"references ProviderInvocationContext on line {node.lineno}")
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
                    "participant.handler.handler",
                    ("request", "provider_context"),
                    (),
                ),
            ),
        )

    def test_observe_envelope_is_one_private_init_disabled_host_seal(self) -> None:
        source = MEMORY_OPERATION_OBSERVATIONS_PATH.read_text(encoding="utf-8")
        tree = ast.parse(source)
        package_source = (MEMORY_OPERATION_APP_ROOT / "__init__.py").read_text(encoding="utf-8")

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
        source = MEMORY_OBSERVE_INVOCATIONS_PATH.read_text(encoding="utf-8")
        tree = ast.parse(source)
        package_source = (MEMORY_OPERATION_APP_ROOT / "__init__.py").read_text(encoding="utf-8")

        self.assertIn("__all__: tuple[str, ...] = ()", source)
        self.assertNotIn("observe_invocations", package_source)
        self.assertNotIn("_invoke_memory_observe_participant", package_source)
        self.assertNotIn("_invoke_memory_observe_profile_participant", package_source)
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
            for node in tree.body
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
            profile_entrypoint.args.kw_defaults,
            [None] * len(expected_profile_parameters),
        )
        self.assertIsNotNone(profile_entrypoint.returns)
        assert profile_entrypoint.returns is not None
        self.assertEqual(
            ast.unparse(profile_entrypoint.returns),
            "_MemoryObserveParticipantInvocationResult",
        )

        context_class = next(
            node
            for node in tree.body
            if isinstance(node, ast.ClassDef) and node.name == "_MemoryObserveProviderContext"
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
                "observation_id",
                "operation_binding_digest",
                "provider_database",
                "infer_retention",
                "embed_documents",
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
            for node in tree.body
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
        source = MEMORY_OBSERVE_INVOCATIONS_PATH.read_text(encoding="utf-8")
        tree = ast.parse(source)
        forbidden_import_prefixes = (
            "branespace.app.cli",
            "branespace.app.server",
            "branespace.app.services.capability_admissions",
            "branespace.app.services.capability_invocations",
            "branespace.app.services.capability_routes",
            "branespace.app.services.runtime_connection_context",
            "branespace.data_layer",
            "branespace.kernel.domain.capability_routing",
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
        for node in ast.walk(tree):
            imported_names: tuple[str, ...] = ()
            if isinstance(node, ast.Import):
                imported_names = tuple(alias.name for alias in node.names)
            elif isinstance(node, ast.ImportFrom) and node.module is not None:
                imported_names = (node.module,)
            for imported_name in imported_names:
                if imported_name.startswith(forbidden_import_prefixes):
                    offenders.append(f"imports {imported_name} on line {node.lineno}")
            if isinstance(node, ast.Name) and node.id in forbidden_symbols:
                offenders.append(f"references {node.id} on line {node.lineno}")
            if isinstance(node, ast.Attribute) and node.attr in forbidden_symbols:
                offenders.append(f"references {node.attr} on line {node.lineno}")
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

        forbidden_references = (
            "branespace.app.services.memory_operations.observe_invocations",
            "_invoke_memory_observe_participant",
        )
        public_or_generic_roots = (
            PACKAGE_ROOT / "app" / "cli",
            PACKAGE_ROOT / "app" / "server",
            PACKAGE_ROOT / "app" / "services" / "capability_admissions",
            PACKAGE_ROOT / "app" / "services" / "capability_invocation_envelopes",
            PACKAGE_ROOT / "app" / "services" / "capability_invocation_preflights",
            PACKAGE_ROOT / "app" / "services" / "capability_invocation_traces",
            PACKAGE_ROOT / "app" / "services" / "capability_invocations",
            PACKAGE_ROOT / "app" / "services" / "capability_routes",
            PACKAGE_ROOT / "app" / "services" / "local_http_capability_invocations",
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
                MEMORY_RECALL_INVOCATIONS_PATH,
                "_MemoryRecallEmbeddingGeneration",
                (
                    "state",
                    "desired_embedding_settings_revision",
                    "confirm_current",
                ),
            ),
            (
                MEMORY_OBSERVE_INVOCATIONS_PATH,
                "_MemoryObserveEmbeddingGeneration",
                (
                    "state",
                    "desired_embedding_settings_revision",
                    "confirm_current",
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
        tree = ast.parse(MEMORY_OBSERVE_INVOCATIONS_PATH.read_text(encoding="utf-8"))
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
                    "participant.handler.handler",
                    ("envelope.request", "provider_context"),
                    (),
                ),
            ),
        )


class MemorySemanticAdmissionArchitectureTests(unittest.TestCase):
    def test_only_the_admission_service_constructs_semantic_lane_wrappers(self) -> None:
        wrapper_names = {
            "_CertifiedUnpinnedMemoryObserveParticipant",
            "_CertifiedUnpinnedMemoryRecallParticipant",
            "_MaterializedMemoryObserveParticipant",
            "_MaterializedMemoryRecallParticipant",
        }
        offenders: list[str] = []
        for path in _python_source_files(MEMORY_OPERATION_APP_ROOT):
            if path == MEMORY_OPERATION_ACTIVE_GENERATION_PINS_PATH:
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
                MEMORY_RECALL_INVOCATIONS_PATH,
                "_invoke_memory_recall_participant",
                "_MaterializedMemoryRecallParticipant",
                "_CertifiedUnpinnedMemoryRecallParticipant",
            ),
            (
                MEMORY_OBSERVE_INVOCATIONS_PATH,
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
