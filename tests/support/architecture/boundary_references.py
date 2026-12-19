from __future__ import annotations

import ast
import json
from collections.abc import Mapping
from pathlib import Path

from tests.support.architecture.import_references import (
    broad_data_layer_import_references,
    data_layer_import_member_references,
    import_references,
    import_references_with_package_context,
    imports_forbidden_prefix,
    imports_forbidden_prefix_unless_allowed,
)
from tests.support.architecture.paths import (
    PACKAGE_ROOT,
    cached_ast_walk,
    cached_source_text,
    digest_lru_cache,
    display_path,
    relative_display_path,
)
from tests.support.architecture.source_references import (
    disallowed_services_attribute_references,
    text_symbol_references,
)

ADR_075_PROVIDER_RUNTIME_FORBIDDEN_PREFIXES = (
    "openai",
    "anthropic",
    "google",
    "slack_sdk",
    "ollama",
    "brave",
    "importlib",
    "runpy",
    "subprocess",
    "branespace.app.services.extensions.runtime",
    "branespace.app.runtime.plugin_loader",
)

ADR_074_PROVIDER_SDK_FORBIDDEN_PREFIXES = tuple(
    prefix
    for prefix in ADR_075_PROVIDER_RUNTIME_FORBIDDEN_PREFIXES
    if prefix
    not in {
        "importlib",
        "runpy",
        "subprocess",
        "branespace.app.services.extensions.runtime",
        "branespace.app.runtime.plugin_loader",
    }
)

ADR_075_CONCRETE_VAULT_FORBIDDEN_PREFIXES = (
    "branespace.bootstrap.adapters.secrets",
    "branespace.kernel.ports.substrate.secrets",
    "branespace.kernel.services.secrets",
    "keyring",
    "secretstorage",
    "win32cred",
)

ADR_075_TOP_LEVEL_PLUGIN_FORBIDDEN_PREFIXES = ("plugins", "branespace.plugins")


@digest_lru_cache(maxsize=8192)
def _permission_broker_decide_lines(source: str) -> tuple[int, ...]:
    if "PermissionBroker" not in source and "broker" not in source:
        return ()
    nodes = cached_ast_walk(source)
    permission_broker_aliases: set[str] = set()
    permission_broker_module_aliases: set[str] = set()
    broker_variables: set[str] = set()

    for node in nodes:
        if isinstance(node, ast.Import):
            permission_broker_module_aliases.update(
                alias.asname or "branespace"
                for alias in node.names
                if alias.name == "branespace.kernel.services.permissions.broker"
            )
        if (
            isinstance(node, ast.ImportFrom)
            and node.module == "branespace.kernel.services.permissions.broker"
        ):
            permission_broker_aliases.update(
                alias.asname or alias.name
                for alias in node.names
                if alias.name == "PermissionBroker"
            )
        if (
            isinstance(node, ast.ImportFrom)
            and node.module == "branespace.kernel.services.permissions"
        ):
            permission_broker_module_aliases.update(
                alias.asname or alias.name for alias in node.names if alias.name == "broker"
            )

    def is_permission_broker_constructor(node: ast.AST) -> bool:
        if isinstance(node, ast.Name):
            return node.id in permission_broker_aliases
        if not isinstance(node, ast.Attribute):
            return False
        dotted_name = attribute_dotted_name(node)
        return dotted_name.endswith(".services.permissions.broker.PermissionBroker") or (
            node.attr == "PermissionBroker"
            and attribute_root_name(node) in permission_broker_module_aliases
        )

    for node in nodes:
        value: ast.AST | None = None
        targets: tuple[ast.AST, ...] = ()
        if isinstance(node, ast.Assign):
            value = node.value
            targets = tuple(node.targets)
        elif isinstance(node, ast.AnnAssign):
            value = node.value
            targets = (node.target,)
        if not isinstance(value, ast.Call) or not is_permission_broker_constructor(value.func):
            continue
        broker_variables.update(target.id for target in targets if isinstance(target, ast.Name))

    lines: set[int] = set()
    for node in nodes:
        if not isinstance(node, ast.Call) or not isinstance(node.func, ast.Attribute):
            continue
        if node.func.attr != "decide":
            continue
        receiver = node.func.value
        inline_constructor = isinstance(receiver, ast.Call) and is_permission_broker_constructor(
            receiver.func
        )
        retained_broker = isinstance(receiver, ast.Name) and receiver.id in broker_variables
        if inline_constructor or retained_broker:
            lines.add(node.lineno)
    return tuple(sorted(lines))


def permission_broker_decide_references(path: Path) -> tuple[str, ...]:
    display = display_path(path)
    return tuple(
        f"{display} calls PermissionBroker.decide on line {lineno}"
        for lineno in _permission_broker_decide_lines(cached_source_text(path))
    )


def attribute_dotted_name(node: ast.Attribute) -> str:
    parts = [node.attr]
    value: ast.AST = node.value
    while isinstance(value, ast.Attribute):
        parts.append(value.attr)
        value = value.value
    if isinstance(value, ast.Name):
        parts.append(value.id)
    return ".".join(reversed(parts))


def plugin_sibling_import_offenders(root: Path) -> tuple[str, ...]:
    root = root.resolve()
    entrypoint_owners: dict[str, set[Path]] = {}
    plugin_dirs: set[Path] = set()
    for manifest_path in sorted(root.rglob("plugin.json")):
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        entrypoints = manifest.get("entrypoints")
        if not isinstance(entrypoints, Mapping):
            continue
        python_entrypoint = entrypoints.get("python")
        if not isinstance(python_entrypoint, str):
            continue
        module_name, separator, _attribute_name = python_entrypoint.partition(":")
        if separator != ":" or not module_name:
            continue
        module_root = module_name.partition(".")[0]
        plugin_dir = manifest_path.parent.resolve()
        plugin_dirs.add(plugin_dir)
        entrypoint_owners.setdefault(module_root, set()).add(plugin_dir)

    offenders = []
    for plugin_dir in sorted(plugin_dirs):
        for source_path in sorted(plugin_dir.rglob("*.py")):
            if "__pycache__" in source_path.parts:
                continue
            for reference in import_references(source_path):
                module_root = reference.module_name.partition(".")[0]
                sibling_owners = entrypoint_owners.get(module_root, set()) - {plugin_dir}
                if sibling_owners:
                    offenders.append(
                        f"{relative_display_path(source_path, root)} imports sibling "
                        f"entrypoint module {reference.module_name} on line {reference.lineno}"
                    )
    return tuple(offenders)


def _storage_module_import(call: ast.Call, parents: dict[ast.AST, ast.AST]) -> bool:
    """Recognize a fixed absolute storage prefix, not an arbitrary import target.

    A string's fixed prefix survives interpolation. Local aliases are accepted
    only with one preceding string assignment and no parameter/rebinding. This
    deliberately rejects opaque expressions, relative imports and type-derived
    module names; it does not execute source or infer trust from a filename.
    """
    if len(call.args) != 1 or call.keywords:
        return False

    def prefix(node, seen=frozenset()):
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            return node.value, True
        if isinstance(node, ast.JoinedStr):
            result = ""
            for part in node.values:
                if not isinstance(part, ast.Constant):
                    return result, False
                result += part.value
            return result, True
        if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
            left, right = prefix(node.left, seen), prefix(node.right, seen)
            if left is not None and right is not None:
                return (left[0] + right[0], right[1]) if left[1] else (left[0], False)
        if isinstance(node, ast.IfExp):
            left, right = prefix(node.body, seen), prefix(node.orelse, seen)
            if left is not None and right is not None:
                shared = ""
                for first, second in zip(left[0], right[0], strict=False):
                    if first != second:
                        break
                    shared += first
                return shared, left == right and left[1]
        if not isinstance(node, ast.Name) or node.id in seen:
            return None
        scope = parents[node]
        while not isinstance(
            scope, (ast.Module, ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda)
        ):
            scope = parents[scope]
        entries = tuple(ast.walk(scope))
        if any(
            isinstance(entry, ast.arg)
            and entry.arg == node.id
            or isinstance(entry, (ast.Global, ast.Nonlocal))
            and node.id in entry.names
            or isinstance(entry, ast.alias)
            and (entry.asname or entry.name.partition(".")[0]) == node.id
            or isinstance(
                entry,
                (
                    ast.FunctionDef,
                    ast.AsyncFunctionDef,
                    ast.ClassDef,
                    ast.ExceptHandler,
                    ast.MatchAs,
                    ast.MatchStar,
                ),
            )
            and entry.name == node.id
            or isinstance(entry, ast.MatchMapping)
            and entry.rest == node.id
            for entry in entries
        ):
            return None
        bindings = [
            entry
            for entry in entries
            if isinstance(entry, ast.Name)
            and entry.id == node.id
            and isinstance(entry.ctx, (ast.Store, ast.Del))
        ]
        if len(bindings) != 1 or bindings[0].lineno >= node.lineno:
            return None
        assignment = parents[bindings[0]]
        if isinstance(assignment, ast.Assign) and len(assignment.targets) == 1:
            return prefix(assignment.value, seen | {node.id})
        if isinstance(assignment, ast.AnnAssign):
            return prefix(assignment.value, seen | {node.id})
        return None

    result = prefix(call.args[0])
    return result is not None and result[0].startswith("branespace.data_layer.")


def runtime_loading_symbol_references(
    path: Path, *, allow_subprocess: bool = False, allow_storage_imports: bool = False
) -> tuple[str, ...]:
    nodes = cached_ast_walk(cached_source_text(path))
    parents = {child: node for node in nodes for child in ast.iter_child_nodes(node)}
    importlib_module_aliases: set[str] = set()
    import_module_aliases: set[str] = set()
    runtime_process_aliases: dict[str, str] = {}
    offenders: list[str] = []

    def add_offender(message: str) -> None:
        if message not in offenders:
            offenders.append(message)

    def runtime_process_reference_message(alias: str, lineno: int) -> str:
        module_name = runtime_process_aliases[alias]
        if alias == module_name:
            return f"{display_path(path)} references {module_name} on line {lineno}"
        return f"{display_path(path)} references {module_name} via {alias} on line {lineno}"

    for node in nodes:
        if isinstance(node, ast.Import):
            for alias in node.names:
                imported_root = alias.name.partition(".")[0]
                local_name = alias.asname or imported_root
                if imported_root == "importlib":
                    importlib_module_aliases.add(local_name)
                if imported_root in {"runpy", "subprocess"} and not (
                    allow_subprocess and imported_root == "subprocess"
                ):
                    runtime_process_aliases[local_name] = imported_root
                    add_offender(
                        f"{display_path(path)} imports {imported_root} on line {node.lineno}"
                    )
            continue

        if isinstance(node, ast.ImportFrom) and node.module is not None:
            imported_root = node.module.partition(".")[0]
            if node.module == "importlib":
                import_module_aliases.update(
                    alias.asname or alias.name
                    for alias in node.names
                    if alias.name == "import_module"
                )
            if imported_root in {"runpy", "subprocess"} and not (
                allow_subprocess and imported_root == "subprocess"
            ):
                add_offender(
                    f"{display_path(path)} imports from {node.module} on line {node.lineno}"
                )
                runtime_process_aliases.update(
                    (alias.asname or alias.name, imported_root) for alias in node.names
                )

    for node in nodes:
        if not isinstance(node, ast.Call):
            continue

        if isinstance(node.func, ast.Name):
            if node.func.id == "__import__":
                add_offender(f"{display_path(path)} calls __import__ on line {node.lineno}")
                continue
            if node.func.id in import_module_aliases:
                if allow_storage_imports and _storage_module_import(node, parents):
                    continue
                add_offender(
                    f"{display_path(path)} calls importlib.import_module "
                    f"via {node.func.id} on line {node.lineno}"
                )
                continue
            if node.func.id in runtime_process_aliases:
                add_offender(runtime_process_reference_message(node.func.id, node.lineno))
                continue

        if isinstance(node.func, ast.Attribute):
            root_name = attribute_root_name(node.func)
            if root_name in importlib_module_aliases and node.func.attr == "import_module":
                if allow_storage_imports and _storage_module_import(node, parents):
                    continue
                add_offender(
                    f"{display_path(path)} calls importlib.import_module "
                    f"via {root_name}.import_module on line {node.lineno}"
                )
                continue
            if root_name in runtime_process_aliases:
                add_offender(runtime_process_reference_message(root_name, node.lineno))

    for node in nodes:
        if (
            isinstance(node, ast.Name)
            and isinstance(node.ctx, ast.Load)
            and node.id in runtime_process_aliases
        ):
            add_offender(runtime_process_reference_message(node.id, node.lineno))

    return tuple(offenders)


def attribute_root_name(node: ast.Attribute) -> str | None:
    value: ast.AST = node
    while isinstance(value, ast.Attribute):
        value = value.value
    if isinstance(value, ast.Name):
        return value.id
    return None


def shell_authority_handoff_route_offenders(
    route_path: Path,
    *,
    package_root: Path = PACKAGE_ROOT,
) -> list[str]:
    forbidden_prefixes = (
        "branespace.app",
        "branespace.data_layer",
        "branespace.kernel.ports",
        "branespace.kernel.services",
        "branespace.app.services.extensions.runtime",
        "plugins",
    )
    forbidden_symbols = (
        "SQLite",
        "connect_database",
        "database_path",
        "initialize_database",
        "append_event",
        "PermissionGrantStore",
        "EventStore",
        "EventLedger",
        "CommandIdempotencyStore",
        "CapabilityProviderInvocation",
        "CapabilityInvocationRequestEnvelope",
        "CapabilityInvocationResponseEnvelope",
        "CommandAdmission",
        "CommandPolicy",
        "invoke_capability_provider",
        "load_and_mount_plugin_runtime",
        "record_plugin_runtime_observation",
    )
    offenders = []
    for reference in import_references_with_package_context(route_path, package_root):
        if imports_forbidden_prefix(reference.module_name, forbidden_prefixes):
            offenders.append(
                f"{display_path(route_path)} imports "
                f"{reference.module_name} on line {reference.lineno}"
            )
    offenders.extend(text_symbol_references(route_path, forbidden_symbols))
    offenders.extend(
        disallowed_services_attribute_references(
            route_path,
            allowed_attributes={"shell_authority_handoff_command"},
        )
    )
    return offenders


def shell_authority_handoff_service_offenders(
    handoff_paths: tuple[Path, ...],
    *,
    package_root: Path = PACKAGE_ROOT,
) -> list[str]:
    forbidden_import_roots = (
        "branespace.data_layer",
        "branespace.surfaces",
        "branespace.app.server",
        "branespace.app.services",
        "branespace.kernel.domain",
        "branespace.kernel.ports",
        "branespace.kernel.services",
        "sqlite3",
        "plugins",
        "shelve",
        "dbm",
        "pickle",
        "tempfile",
        "pathlib",
        "os",
    )
    allowed_import_roots = (
        "branespace.app.services.governance.local_access.shell_authority_handoff",
    )
    forbidden_symbols = (
        "database_path",
        "connect_database",
        "initialize_database",
        "SQLite",
        "append_event",
        "EventAppender",
        "PluginLifecycleStore",
        "PermissionGrantService",
        "CommandIdempotency",
        "CommandIdempotencyStore",
        "Idempotency",
        "LocalHttpCapabilityInvocation",
        "CapabilityRoutePolicy",
        "CapabilityRouteRequest",
        "CapabilityAdmissionInspectionResult",
        "CapabilityInvocationRequestEnvelope",
        "CapabilityInvocationResponseEnvelope",
        "RuntimeJobService",
        "RuntimeRunService",
        "RuntimeMoveService",
        "ObjectStore",
        "SecretVault",
        "BraneStore",
        "RelationStore",
        "TransactionManager",
        "UnitOfWork",
        "SettingStore",
        "EventStore",
        "EventLedger",
        "invoke_capability_provider",
        "install_plugin",
        "enable_plugin",
        "disable_plugin",
        "load_plugin_runtime_providers",
        "load_and_mount_plugin_runtime",
        "record_plugin_runtime_observation",
        "localStorage",
        "sessionStorage",
        "indexedDB",
        "document.cookie",
        "open(",
        ".write_text(",
        ".write_bytes(",
        ".touch(",
        "NamedTemporaryFile",
        "TemporaryDirectory",
        "shelve.",
        "dbm.",
        "pickle.",
    )
    offenders = []

    for path in handoff_paths:
        for reference in import_references_with_package_context(path, package_root):
            if imports_forbidden_prefix_unless_allowed(
                reference.module_name,
                forbidden_import_roots,
                allowed_import_roots,
            ):
                offenders.append(
                    f"{display_path(path)} imports "
                    f"{reference.module_name} on line {reference.lineno}"
                )
        offenders.extend(text_symbol_references(path, forbidden_symbols))

    return offenders


def trace_storage_and_mutation_import_offenders(
    trace_paths: tuple[Path, ...],
    *,
    trace_root: Path,
) -> list[str]:
    forbidden_import_roots = (
        "branespace.app.server",
        "branespace.app.services.governance.permissions.commands",
        "branespace.app.services.extensions.management.lifecycle.commands",
        "branespace.kernel.ports.substrate.events",
        "branespace.kernel.ports.governance.permissions",
        "branespace.kernel.services.substrate.events",
        "branespace.kernel.services.permissions.grants",
        "branespace.kernel.services.extensions.runtime",
        "branespace.surfaces.http",
        "plugins",
    )
    forbidden_symbols = (
        "EventAppender",
        "EventBus",
        "EventPublisher",
        "InMemoryEventBus",
        "PermissionGrantService",
        "PermissionGrantStore",
        "PublishingEventAppender",
        "PublishingTransactionManager",
        "SQLitePermissionGrantStore",
        "SQLitePluginLifecycleStore",
        "SQLiteRuntimeStore",
        "RuntimeService",
        "activate_plugin",
        "append_event",
        "create_job",
        "create_run",
        "create_move",
        "disable_plugin",
        "enable_plugin",
        "grant_permission",
        "install_plugin",
        "record_plugin_runtime_observation",
    )
    query_forbidden_symbols = {
        "SQLiteEventStore",
        "connect_database",
        "connect_existing_database",
        "initialize_database",
        "invoke_capability_provider",
        "invoke_capability_provider_with_trace",
        "load_plugin_runtime",
        "load_plugin_runtime_providers",
        "deliver_app_lifecycle_signal",
    }
    offenders = []

    for path in trace_paths:
        trace_path = path.relative_to(trace_root)
        display = trace_path.as_posix()
        read_module = "branespace.kernel.ports.substrate.events"
        read_lines = {
            node.lineno
            for node in cached_ast_walk(cached_source_text(path))
            if trace_path == Path("queries.py")
            and isinstance(node, ast.ImportFrom)
            and node.module == read_module
            and tuple(alias.name for alias in node.names) == ("EventReadResult",)
        }
        for reference in data_layer_import_member_references(path):
            offenders.append(
                f"{display} imports {reference.module_name} on line {reference.lineno}"
            )
        for reference in broad_data_layer_import_references(path):
            offenders.append(
                f"{display} imports {reference.module_name} on line {reference.lineno}"
            )
        for reference in import_references(path):
            if imports_forbidden_prefix(reference.module_name, forbidden_import_roots):
                if reference.lineno in read_lines and reference.module_name in {
                    read_module,
                    read_module + ".EventReadResult",
                }:
                    continue
                offenders.append(
                    f"{display} imports {reference.module_name} on line {reference.lineno}"
                )
        offenders.extend(text_symbol_references(path, forbidden_symbols))
        if trace_path == Path("queries.py"):
            offenders.extend(text_symbol_references(path, query_forbidden_symbols))

    return offenders


def forbidden_call_references(
    path: Path,
    *,
    forbidden_calls: tuple[str, ...],
    forbidden_methods: tuple[str, ...],
    package_root: Path = PACKAGE_ROOT,
) -> list[str]:
    offenders = []
    for node in cached_ast_walk(cached_source_text(path)):
        if not isinstance(node, ast.Call):
            continue
        if isinstance(node.func, ast.Name) and node.func.id in forbidden_calls:
            offenders.append(
                f"{path.relative_to(package_root)} calls {node.func.id} on line {node.lineno}"
            )
            continue
        if isinstance(node.func, ast.Attribute) and node.func.attr in forbidden_methods:
            offenders.append(
                f"{path.relative_to(package_root)} calls {node.func.attr} on line {node.lineno}"
            )
    return offenders


def invocation_storage_and_mutation_import_offenders(
    invocation_paths: tuple[Path, ...], *, invocation_root: Path
) -> list[str]:
    forbidden_import_roots = (
        "branespace.app.server",
        "branespace.app.services.governance.permissions.commands",
        "branespace.app.services.extensions.management.lifecycle.commands",
        "branespace.kernel.ports.substrate.events",
        "branespace.kernel.ports.governance.permissions",
        "branespace.kernel.services.substrate.events",
        "branespace.kernel.services.permissions.grants",
        "branespace.kernel.services.extensions.runtime",
        "branespace.surfaces.http",
        "plugins",
    )
    forbidden_symbols = (
        "EventAppender",
        "EventBus",
        "EventPublisher",
        "InMemoryEventBus",
        "PermissionGrantService",
        "PermissionGrantStore",
        "PublishingEventAppender",
        "PublishingTransactionManager",
        "SQLiteEventStore",
        "SQLitePermissionGrantStore",
        "SQLitePluginLifecycleStore",
        "SQLiteRuntimeStore",
        "RuntimeService",
        "activate_plugin",
        "append_event",
        "create_job",
        "create_run",
        "create_move",
        "disable_plugin",
        "enable_plugin",
        "grant_permission",
        "install_plugin",
        "record_plugin_runtime_observation",
    )
    offenders = []

    for path in invocation_paths:
        # ADR-168 permits this optional numeric recorder, not event appenders or
        # a general events-service import at the provider membrane.
        observation_module = "branespace.kernel.services.substrate.events.native_stats"
        observation_lines = {
            node.lineno
            for node in cached_ast_walk(cached_source_text(path))
            if path == invocation_root / "native_stats.py"
            and isinstance(node, ast.ImportFrom)
            and node.module == observation_module
            and tuple(alias.name for alias in node.names) == ("InvocationNativeStats",)
        }
        for reference in data_layer_import_member_references(path):
            offenders.append(
                f"{path.relative_to(invocation_root)} imports "
                f"{reference.module_name} on line {reference.lineno}"
            )
        for reference in broad_data_layer_import_references(path):
            offenders.append(
                f"{path.relative_to(invocation_root)} imports "
                f"{reference.module_name} on line {reference.lineno}"
            )
        for reference in import_references(path):
            if imports_forbidden_prefix(reference.module_name, forbidden_import_roots):
                if reference.lineno in observation_lines and reference.module_name in {
                    observation_module,
                    observation_module + ".InvocationNativeStats",
                }:
                    continue
                offenders.append(
                    f"{path.relative_to(invocation_root)} imports "
                    f"{reference.module_name} on line {reference.lineno}"
                )
        offenders.extend(text_symbol_references(path, forbidden_symbols))

    return offenders
