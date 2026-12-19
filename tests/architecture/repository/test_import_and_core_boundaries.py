from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from tests.support.architecture.boundary_references import (
    forbidden_call_references,
    permission_broker_decide_references,
    plugin_sibling_import_offenders,
    runtime_loading_symbol_references,
    shell_authority_handoff_route_offenders,
    shell_authority_handoff_service_offenders,
)
from tests.support.architecture.import_references import (
    ImportReference,
    broad_data_layer_import_references,
    import_references,
    import_references_with_package_context,
    imported_module_names,
    imports_forbidden_prefix,
    imports_forbidden_prefix_unless_allowed,
    normalized_dependency_name,
    prompt_decode_composition_imports,
    sqlite_boundary_reasons,
)
from tests.support.architecture.paths import (
    HTTP_SURFACE_ROOT,
    PACKAGE_ROOT,
    PROJECT_ROOT,
    executable_plugin_source_files,
    python_source_files,
)
from tests.support.plugins.catalog import CONFORMANCE_PLUGIN_SOURCE_ROOT

_KERNEL_EXCLUDES = (
    "branespace.app",
    "branespace.bootstrap",
    "branespace.data_layer",
    "branespace.surfaces",
)


def _layer_offenders(package_root: Path, layer: str, prefixes: tuple[str, ...]) -> list[str]:
    return [
        f"{path.relative_to(package_root)} imports {name}"
        for path in (package_root / layer).rglob("*.py")
        for name in imported_module_names(path, package_root=package_root)
        if name.startswith(prefixes)
    ]


def _service_offenders(package_root: Path) -> list[str]:
    service_root = package_root / "kernel" / "services" / "extensions" / "plugins"
    forbidden_imports = (
        "glob",
        "importlib.resources",
        "io",
        "json.load",
        "json.loads",
        "os",
        "pathlib",
        "shutil",
        "tempfile",
    )
    forbidden_methods = (
        "exists",
        "glob",
        "is_dir",
        "is_file",
        "iterdir",
        "load",
        "loads",
        "open",
        "read_bytes",
        "read_text",
        "rglob",
        "write_bytes",
        "write_text",
    )
    offenders = []

    source_paths = sorted(service_root.rglob("*.py"))
    if not source_paths:
        raise AssertionError(f"No kernel plugin services found at {service_root}")
    for path in source_paths:
        for reference in import_references(path):
            if imports_forbidden_prefix(reference.module_name, forbidden_imports):
                offenders.append(
                    f"{path.relative_to(package_root)} imports "
                    f"{reference.module_name} on line {reference.lineno}"
                )
        offenders.extend(
            forbidden_call_references(
                path,
                forbidden_calls=("open",),
                package_root=package_root,
                forbidden_methods=forbidden_methods,
            )
        )

    return offenders


def _sqlite_offenders(project_root: Path) -> list[str]:
    package_root = project_root / "branespace"
    offenders = []
    for path in (*python_source_files(package_root), *executable_plugin_source_files(project_root)):
        if path.is_relative_to(package_root):
            relative_path = path.relative_to(package_root)
            if relative_path.parts[:1] == ("data_layer",):
                continue
        else:
            relative_path = path.relative_to(project_root)
        text = path.read_text(encoding="utf-8")
        for reason in sqlite_boundary_reasons(text):
            offenders.append(f"{relative_path} contains {reason}")

    return offenders


def _plugin_offenders(project_root: Path) -> list[str]:
    forbidden_prefixes = (
        "branespace.app",
        "branespace.data_layer",
    )
    catalog = project_root / CONFORMANCE_PLUGIN_SOURCE_ROOT.relative_to(PROJECT_ROOT)
    opaque_external_snapshot_roots = (
        catalog / "provider.ollama",
        catalog / "provider.openai",
    )
    offenders = []

    for path in executable_plugin_source_files(project_root):
        for reference in import_references(path):
            if imports_forbidden_prefix(reference.module_name, forbidden_prefixes):
                offenders.append(
                    f"{path.relative_to(project_root)} imports "
                    f"{reference.module_name} on line {reference.lineno}"
                )
        # ADR-130 treats independently released provider snapshots as
        # opaque interoperability inputs. Their private process custody is
        # verified in provider-owned repositories, not by Core source
        # inspection.
        if not any(path.is_relative_to(root) for root in opaque_external_snapshot_roots):
            offenders.extend(runtime_loading_symbol_references(path))

    return offenders


class ImportReferenceTests(unittest.TestCase):
    def setUp(self) -> None:
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.package_root = self.root / "branespace"

    def _source(self, source: str, relative: str = "architecture_helper_fixture.py") -> Path:
        path = self.root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(source, encoding="utf-8")
        return path

    def test_prompt_decode_composition_admits_only_exact_inert_helpers(self):
        source = (
            "from branespace.data_layer.common.transactions.connections import PROMPT_DEPENDENCIES\n"
            "from branespace.data_layer.common.transactions.canonical_commands.event_commands import "
            "StoredEventDecodeMemo, bind_stored_event_decoding\n"
        )
        imports = prompt_decode_composition_imports(source)
        self.assertEqual(len(imports), 5)
        statements = source.splitlines(keepends=True)
        self.assertEqual(prompt_decode_composition_imports("".join(reversed(statements))), imports)
        disallowed_statements = (
            statements[0],
            "from branespace.data_layer.common.transactions.phase import StorageObservationPhase",
            "import branespace.data_layer.common.transactions.canonical_commands.event_commands",
            "open('unexpected.db')",
            "query = 'SELECT * FROM events'",
            "cursor.execute(statement)",
            "import sqlite3",
            "import psycopg",
            "import psycopg2",
            "import oracledb",
            "import pymysql",
            "import mysql.connector",
            "import pyodbc",
        )
        for candidate in (
            source.replace("StoredEventDecodeMemo,", "StoredEventDecodeMemo as substituted,"),
            source.replace("StoredEventDecodeMemo, bind_stored_event_decoding", "*"),
            source.replace("StoredEventDecodeMemo,", "read_stored_event, StoredEventDecodeMemo,"),
            *(source + statement for statement in disallowed_statements),
        ):
            with self.subTest(source=candidate):
                self.assertEqual(prompt_decode_composition_imports(candidate), frozenset())

    def test_sqlite_detector_accepts_confirmation_prefixes_and_non_executable_text(self) -> None:
        for source in (
            'confirmation_prefix = "SELECT "',
            'confirmation = f"SELECT {source_id}"',
            '# import sqlite3\nexample = "connection.execute(statement)"',
        ):
            with self.subTest(source=source):
                self.assertEqual(sqlite_boundary_reasons(source), ())

    def test_sqlite_detector_retains_import_literal_and_execution_signals(self) -> None:
        for source, reason in (
            ("import os, sqlite3 as database", "sqlite3 import"),
            ("from sqlite3 import connect as open_database", "sqlite3 import"),
            ('query = "SELECT 1"', "SQL literal"),
            ('query = "SELECT * FROM events"', "SQL literal"),
            ('query = f"SELECT {columns} FROM {table}"', "SQL literal"),
            ('query = "INSERT INTO events VALUES (?)"', "SQL literal"),
            ("connection.execute(statement)", "SQLite execution call"),
            ("connection.execute (statement)", "SQLite execution call"),
            ("worker.execute(statement)", "SQLite execution call"),
            ("cursor.executemany(statement, rows)", "SQLite execution call"),
            ("connection.executescript(script)", "SQLite execution call"),
        ):
            with self.subTest(source=source):
                self.assertIn(reason, sqlite_boundary_reasons(source))

    def test_sqlite_detector_accepts_only_worker_receivers_with_factory_provenance(self) -> None:
        source = "\n".join(
            (
                "from branespace.app.runtime.agent_worker.session import (",
                "    launch_agent_run_sequential_worker as launch,",
                ")",
                "def run():",
                "    worker = launch(home=home, recipe=recipe)",
                "    retained = worker",
                "    return _invoke(worker=retained)",
                "def _invoke(worker):",
                "    return worker.execute(semantic_input=semantic, host_callbacks=host)",
            )
        )
        self.assertEqual(sqlite_boundary_reasons(source), ())
        for changed in (
            source.replace("worker = launch(home=home, recipe=recipe)", "worker = connect(path)"),
            source.replace("retained = worker", "retained = worker\n    retained = database"),
            source + "\n_invoke(connection)",
            source + "\ncallback = _invoke",
            source + "\nfrom another_owner import make_connection as launch",
            source + "\ndef launch(**kwargs):\n    return connection",
            source.replace("def run():", "def run(launch):"),
            source.replace("def _invoke(worker):", "def _invoke(worker):\n    worker = connection"),
            source.replace("branespace.app.runtime.agent_worker.session", "unreviewed.worker"),
            source.replace(
                "worker.execute(semantic_input=semantic, host_callbacks=host)",
                "worker.executemany(statement, rows)",
            ),
        ):
            with self.subTest(source=changed):
                self.assertIn("SQLite execution call", sqlite_boundary_reasons(changed))

    def test_sqlite_detector_follows_real_function_tool_worker_provenance(self) -> None:
        coordinator = (
            PACKAGE_ROOT / "app/services/agents/runs/function_tools/execution/coordinator.py"
        )
        self.assertEqual(sqlite_boundary_reasons(coordinator.read_text(encoding="utf-8")), ())

    def test_permission_broker_decide_reference_finds_inline_and_retained_brokers(
        self,
    ) -> None:
        source = "\n".join(
            (
                "from branespace.kernel.services.permissions.broker import PermissionBroker",
                "",
                "PermissionBroker(active_capabilities=registry).decide(request)",
                "broker = PermissionBroker(active_capabilities=registry)",
                "broker.decide(request)",
                "broker.decide_for_provider(request, provider)",
            )
        )
        offenders = permission_broker_decide_references(self._source(source))
        self.assertEqual(
            offenders,
            (
                "architecture_helper_fixture.py calls PermissionBroker.decide on line 3",
                "architecture_helper_fixture.py calls PermissionBroker.decide on line 5",
            ),
        )

    def test_plugin_sibling_import_guard_uses_entrypoint_module_ownership(self) -> None:
        for name in ("first", "second"):
            self._source(
                json.dumps(
                    {"id": f"fixture.{name}", "entrypoints": {"python": f"{name}_runtime:register"}}
                ),
                f"{name}/plugin.json",
            )
        self._source("import second_runtime\n", "first/first_runtime.py")
        self._source("", "second/second_runtime.py")
        offenders = plugin_sibling_import_offenders(self.root)
        self.assertEqual(
            offenders,
            ("first/first_runtime.py imports sibling entrypoint module second_runtime on line 1",),
        )

    def test_normalized_dependency_name_handles_versions_extras_and_direct_references(
        self,
    ) -> None:
        self.assertEqual(normalized_dependency_name("httpx>=0.27"), "httpx")
        self.assertEqual(normalized_dependency_name("Anthropic[bedrock] ~= 1.0"), "anthropic")
        self.assertEqual(
            normalized_dependency_name("google.cloud.aiplatform>=1"),
            "google-cloud-aiplatform",
        )
        self.assertEqual(
            normalized_dependency_name("httpx @ https://example.invalid/httpx.whl"), "httpx"
        )
        self.assertEqual(normalized_dependency_name("httpx2"), "httpx2")

    def test_forbidden_import_prefix_can_allow_narrow_package(self) -> None:
        forbidden_roots = ("branespace.app.services",)
        allowed_roots = ("branespace.app.services.governance.local_access.shell_authority_handoff",)
        self.assertFalse(
            imports_forbidden_prefix_unless_allowed(
                "branespace.app.services.governance.local_access.shell_authority_handoff.commands",
                forbidden_roots,
                allowed_roots,
            )
        )
        self.assertTrue(
            imports_forbidden_prefix_unless_allowed(
                "branespace.app.services.extensions.management.lifecycle",
                forbidden_roots,
                allowed_roots,
            )
        )

    def test_import_references_include_import_from_member_names_and_lines(self) -> None:
        source = "\n".join(
            (
                "from branespace.app.services.extensions import runtime",
                "from branespace.app.services import *",
                "from branespace.app.services.extensions.runtime import commands",
            )
        )
        references = import_references(self._source(source))
        self.assertEqual(
            references,
            (
                ImportReference("branespace.app.services.extensions", 1),
                ImportReference("branespace.app.services.extensions.runtime", 1),
                ImportReference("branespace.app.services", 2),
                ImportReference("branespace.app.services.extensions.runtime", 3),
                ImportReference("branespace.app.services.extensions.runtime.commands", 3),
            ),
        )

    def test_import_references_with_package_context_resolves_relative_imports(
        self,
    ) -> None:
        source_path = self._source(
            "from .dtos import ShellAuthorityHandoffResult\nfrom ....substrate_inspection.events import queries",
            "branespace/app/services/governance/local_access/shell_authority_handoff/commands.py",
        )
        references = import_references_with_package_context(source_path, self.package_root)
        dtos = "branespace.app.services.governance.local_access.shell_authority_handoff.dtos"
        events = "branespace.app.services.substrate_inspection.events"
        self.assertEqual(
            references,
            (
                ImportReference(dtos, 1),
                ImportReference(f"{dtos}.ShellAuthorityHandoffResult", 1),
                ImportReference(events, 2),
                ImportReference(f"{events}.queries", 2),
            ),
        )
        self.assertEqual(
            tuple(
                reference.module_name
                for reference in references
                if imports_forbidden_prefix_unless_allowed(
                    reference.module_name,
                    ("branespace.app.services",),
                    ("branespace.app.services.governance.local_access.shell_authority_handoff",),
                )
            ),
            (
                "branespace.app.services.substrate_inspection.events",
                "branespace.app.services.substrate_inspection.events.queries",
            ),
        )

    def test_imported_module_names_resolves_relative_imports_under_package_root(self) -> None:
        path = self._source(
            "from ..data_layer.sqlite import database\n", "branespace/kernel/fixture.py"
        )
        self.assertIn(
            "branespace.data_layer.sqlite", imported_module_names(path, self.package_root)
        )

    def test_imported_module_names_includes_absolute_and_relative_import_from_members(self) -> None:
        path = self._source(
            "from branespace import data_layer\nfrom ... import app\n",
            "branespace/kernel/services/fixture.py",
        )
        names = imported_module_names(path, self.package_root)
        self.assertIn("branespace.data_layer", names)
        self.assertIn("branespace.app", names)

    def test_kernel_boundary_rejects_import_from_member_bypasses(self) -> None:
        for source, name in (
            ("from branespace import data_layer\n", "data_layer"),
            ("from .. import app\n", "app"),
        ):
            with self.subTest(source=source):
                self._source(source, "branespace/kernel/fixture.py")
                self.assertEqual(
                    _layer_offenders(self.package_root, "kernel", _KERNEL_EXCLUDES),
                    [f"{Path('kernel/fixture.py')} imports branespace.{name}"],
                )

    def test_sqlite_boundary_rejects_raw_sql_literals_outside_data_layer(self) -> None:
        self._source('QUERY = "SELECT * FROM events"\n', "branespace/app/fixture.py")
        self.assertEqual(
            _sqlite_offenders(self.root), [f"{Path('app/fixture.py')} contains SQL literal"]
        )

    def test_sqlite_boundary_rejects_raw_sql_literals_in_executable_plugin_sources(self) -> None:
        relative = "plugins/sample/runtime.py"
        self._source('QUERY = "SELECT * FROM events"\n', relative)
        self.assertEqual(_sqlite_offenders(self.root), [f"{Path(relative)} contains SQL literal"])

    def test_executable_plugin_source_guard_rejects_import_from_member_bypasses(self) -> None:
        relative = "plugins/sample/runtime.py"
        self._source("from branespace import app, data_layer\n", relative)
        self.assertEqual(
            _plugin_offenders(self.root),
            [
                f"{Path(relative)} imports branespace.{name} on line 1"
                for name in ("app", "data_layer")
            ],
        )

    def test_executable_plugin_source_guard_rejects_dynamic_import_bypasses(self) -> None:
        for source, message in (
            ('__import__("branespace.data_layer")\n', "calls __import__ on line 1"),
            (
                'import importlib\nimportlib.import_module("branespace.app")\n',
                "calls importlib.import_module via importlib.import_module on line 2",
            ),
        ):
            with self.subTest(source=source):
                self._source(source, "plugins/sample/runtime.py")
                self.assertIn(f"runtime.py {message}", _plugin_offenders(self.root))

    def test_kernel_plugin_service_guard_rejects_relocated_manifest_io(self) -> None:
        relative = "kernel/services/extensions/plugins/fixture.py"
        self._source(
            "import json\nfrom pathlib import Path\n"
            'MANIFEST = json.loads(Path("plugin.json").read_text())\n',
            f"branespace/{relative}",
        )
        offenders = _service_offenders(self.package_root)
        self.assertIn(f"{Path(relative)} calls loads on line 3", offenders)
        self.assertIn(f"{Path(relative)} calls read_text on line 3", offenders)

    def test_shell_handoff_route_guard_resolves_relative_imports(self) -> None:
        route_path = self._source(
            "from ......kernel.ports import events\n",
            "branespace/surfaces/http/features/governance/local_access/routes.py",
        )
        offenders = shell_authority_handoff_route_offenders(
            route_path, package_root=self.package_root
        )
        self.assertEqual(
            offenders,
            [
                "routes.py imports branespace.kernel.ports on line 1",
                "routes.py imports branespace.kernel.ports.events on line 1",
            ],
        )

    def test_shell_handoff_service_guard_catches_relative_kernel_domain_imports(
        self,
    ) -> None:
        service_path = self._source(
            "from ......kernel.domain import branes\n",
            "branespace/app/services/governance/local_access/shell_authority_handoff/commands.py",
        )
        offenders = shell_authority_handoff_service_offenders(
            (service_path,), package_root=self.package_root
        )
        self.assertEqual(
            offenders,
            [
                "commands.py imports branespace.kernel.domain on line 1",
                "commands.py imports branespace.kernel.domain.branes on line 1",
            ],
        )

    def test_broad_data_layer_import_references_include_package_member_import(
        self,
    ) -> None:
        source = "\n".join(
            (
                "from branespace import data_layer",
                "from branespace import app",
                "import branespace.data_layer.sqlite",
            )
        )

        references = broad_data_layer_import_references(self._source(source))

        self.assertIn(ImportReference("branespace.data_layer", 1), references)
        self.assertIn(ImportReference("branespace.data_layer.sqlite", 3), references)
        self.assertNotIn(ImportReference("branespace.app", 2), references)


class ArchitectureBoundaryTests(unittest.TestCase):
    def test_node_cli_consumes_selection_without_concrete_database_dependencies(self):
        path = PACKAGE_ROOT / "app/cli/main/node.py"
        self.assertEqual(
            [
                name
                for name in imported_module_names(path)
                if name.startswith("branespace.data_layer")
            ],
            [],
        )

    def test_plugin_activation_requires_selected_storage_without_private_sql_adapters(self):
        import inspect

        from branespace.app.services.extensions.management.lifecycle.selected_activation import (
            activate_selected_plugin,
        )

        signature = inspect.signature(activate_selected_plugin)
        self.assertIs(signature.parameters["storage_provider"].default, inspect.Parameter.empty)
        self.assertNotIn("db_path", signature.parameters)
        for name in ("commands.py", "selected_activation.py"):
            source = PACKAGE_ROOT / "app/services/extensions/management/lifecycle" / name
            self.assertEqual(
                {
                    module
                    for module in imported_module_names(source)
                    if imports_forbidden_prefix(module, ("branespace.data_layer",))
                },
                set(),
            )

    def test_notification_owners_require_supplied_storage_without_engine_imports(self):
        import inspect

        from branespace.app.services.governance.notifications.completions import (
            publish_agent_turn_completion,
        )
        from branespace.app.services.governance.notifications.publication import (
            create_lifecycle_notification_publisher,
            publish_core_notification,
        )

        for consumer in (
            publish_agent_turn_completion,
            publish_core_notification,
            create_lifecycle_notification_publisher,
        ):
            with self.subTest(consumer=consumer.__name__):
                signature = inspect.signature(consumer)
                self.assertIs(
                    signature.parameters["storage_provider"].default, inspect.Parameter.empty
                )
                self.assertNotIn("home", signature.parameters)
                self.assertNotIn("app_home", signature.parameters)
        for source in (PACKAGE_ROOT / "app/services/governance/notifications").glob("*.py"):
            self.assertFalse(
                any(
                    module.startswith(("branespace.data_layer", "branespace.app.runtime.storage"))
                    for module in imported_module_names(source)
                ),
                source,
            )

    def test_remembered_consent_requires_supplied_storage_without_engine_imports(self):
        import inspect

        from branespace.app.server.features.agents.agent_sessions.function_tools import (
            AppFunctionToolWebEndpoint,
        )
        from branespace.app.services.agents.tools.authority.consent_management import (
            RememberedToolConsentService,
            list_remembered_tool_consents,
            revoke_remembered_tool_consent,
        )

        for consumer in (
            RememberedToolConsentService,
            AppFunctionToolWebEndpoint,
            list_remembered_tool_consents,
            revoke_remembered_tool_consent,
        ):
            with self.subTest(consumer=consumer.__name__):
                self.assertIs(
                    inspect.signature(consumer).parameters["storage_provider"].default,
                    inspect.Parameter.empty,
                )
        for name in ("consent_management.py", "remembered_consent.py"):
            source = PACKAGE_ROOT / "app/services/agents/tools/authority" / name
            self.assertFalse(
                any(
                    module.startswith(("branespace.data_layer", "branespace.app.runtime.storage"))
                    for module in imported_module_names(source)
                )
            )

    def test_run_delegation_publication_requires_supplied_storage_without_engine_imports(self):
        import inspect

        from branespace.app.services.agents.runs.function_tools.execution.delegation_custody import (
            publish_function_tool_delegations,
        )

        signature = inspect.signature(publish_function_tool_delegations)
        self.assertIs(signature.parameters["storage"].default, inspect.Parameter.empty)
        self.assertNotIn("connection", signature.parameters)
        source = (
            PACKAGE_ROOT / "app/services/agents/runs/function_tools/execution/delegation_custody.py"
        )
        self.assertFalse(
            any(
                module.startswith(("branespace.data_layer", "branespace.app.runtime.storage"))
                for module in imported_module_names(source)
            )
        )

    def test_spatial_candidates_require_supplied_storage_without_engine_imports(self):
        import inspect

        from branespace.app.services.relevance.spatial_neighborhoods.queries import (
            SpatialSemanticNeighborhoodService,
        )

        self.assertIs(
            inspect.signature(SpatialSemanticNeighborhoodService)
            .parameters["storage_provider"]
            .default,
            inspect.Parameter.empty,
        )
        for name in ("queries.py", "candidates.py", "materialization.py"):
            source = PACKAGE_ROOT / "app/services/relevance/spatial_neighborhoods" / name
            self.assertFalse(
                any(
                    module.startswith(("branespace.data_layer", "branespace.app.runtime.storage"))
                    for module in imported_module_names(source)
                ),
                name,
            )

    def test_runtime_observation_requires_storage_and_history_without_engine_imports(self):
        import inspect

        from branespace.app.services.extensions.runtime.loading.commands import (
            record_plugin_runtime_observation,
        )

        signature = inspect.signature(record_plugin_runtime_observation)
        for name in ("storage_provider", "expected_history"):
            self.assertIs(signature.parameters[name].default, inspect.Parameter.empty)
        self.assertNotIn("home", signature.parameters)
        for relative in (
            "app/services/extensions/runtime/loading/commands.py",
            "app/server/features/extensions/plugin_runtime/composition.py",
            "app/services/governance/capabilities/bindings/queries.py",
        ):
            self.assertFalse(
                any(
                    module.startswith("branespace.data_layer")
                    for module in imported_module_names(PACKAGE_ROOT / relative)
                ),
                relative,
            )

    def test_kernel_plugin_services_perform_no_filesystem_or_json_loading(self) -> None:
        self.assertEqual(_service_offenders(PACKAGE_ROOT), [])

    def test_private_memory_sql_implementation_is_retired(self):
        storage = PACKAGE_ROOT / "data_layer/sqlite/extensions/plugins"
        for module in (
            "provider_database.py",
            "provider_database_access.py",
            "provider_database_bindings.py",
        ):
            with self.subTest(module=module):
                self.assertFalse((storage / module).exists())

    def test_core_consumers_receive_ports_instead_of_native_storage(self):
        # These are local file locks, filesystem health markers and the
        # explicitly SQLite backup format. None selects or opens Core.
        separate_storage = {
            "branespace.data_layer.common.memory_corpus.coordination",
            "branespace.data_layer.sqlite.operational_failures.reporting_health",
            "branespace.data_layer.sqlite.database.snapshot_inspection",
        }
        offenders = []
        for path in python_source_files():
            relative = path.relative_to(PACKAGE_ROOT)
            if relative.parts[0] not in {"app", "bootstrap", "kernel", "surfaces"}:
                continue
            if relative.as_posix() in {
                "app/runtime/storage/selection.py",
                "app/runtime/storage/managed.py",
                "app/runtime/storage_setup/profiles.py",
            }:
                continue  # Explicit personal/managed/setup composition roots.
            composition_imports = frozenset()
            if relative.as_posix() == "app/services/agents/tools/preparation/observations.py":
                # ADR-175/AGENTS permit app composition of these exact pure
                # adapter helpers; the selected provider still owns every row.
                composition_imports = prompt_decode_composition_imports(path.read_text())
                self.assertTrue(
                    composition_imports, "Prompt decoder composition escaped its inert imports"
                )
            for name in imported_module_names(path):
                if name in composition_imports:
                    continue
                if relative.as_posix() == "app/runtime/storage/package_manifest.py" and name in {
                    "branespace.data_layer.common.native_files",
                    "branespace.data_layer.common.native_files.resources",
                }:
                    continue  # Inert package resource addressing, not a Core database consumer.
                if name.startswith("branespace.data_layer") and not any(
                    name == owner or name.startswith(owner + ".") for owner in separate_storage
                ):
                    offenders.append(f"{relative}: {name}")
        self.assertEqual(offenders, [])

    def test_sqlite_code_lives_only_in_data_layer(self) -> None:
        self.assertEqual(_sqlite_offenders(PROJECT_ROOT), [])

    def _assert_layer_excludes(self, layer: str, *prefixes: str) -> None:
        self.assertEqual(_layer_offenders(PACKAGE_ROOT, layer, prefixes), [])

    def test_kernel_does_not_import_concrete_layers(self) -> None:
        self.assertEqual(_layer_offenders(PACKAGE_ROOT, "kernel", _KERNEL_EXCLUDES), [])

    def test_data_layer_does_not_import_app_bootstrap_or_surfaces(self) -> None:
        self._assert_layer_excludes(
            "data_layer", "branespace.app", "branespace.bootstrap", "branespace.surfaces"
        )

    def test_bootstrap_does_not_import_app_data_layer_or_surfaces(self) -> None:
        self._assert_layer_excludes(
            "bootstrap", "branespace.app", "branespace.data_layer", "branespace.surfaces"
        )

    def test_top_level_adapters_package_is_not_used_for_bootstrap(self) -> None:
        adapters_path = PACKAGE_ROOT / "adapters"
        self.assertEqual(tuple(adapters_path.rglob("*.py")), ())

    def test_app_bootstrap_package_is_not_used(self) -> None:
        app_bootstrap_path = PACKAGE_ROOT / "app" / "bootstrap"
        self.assertEqual(tuple(app_bootstrap_path.rglob("*.py")), ())

    def test_infrastructure_package_is_not_used_for_persistence(self) -> None:
        infrastructure_path = PACKAGE_ROOT / "infrastructure"
        self.assertEqual(tuple(infrastructure_path.rglob("*.py")), ())

        offenders = []
        for path in python_source_files():
            for imported_name in imported_module_names(path):
                if imported_name.startswith("branespace.infrastructure"):
                    offenders.append(f"{path.relative_to(PACKAGE_ROOT)} imports {imported_name}")

        self.assertEqual(offenders, [])

    def test_http_surface_does_not_import_concrete_layers(self) -> None:
        http_surface_path = HTTP_SURFACE_ROOT
        self.assertTrue(http_surface_path.is_dir())

        forbidden_prefixes = (
            "plugins",
            "branespace.app",
            "branespace.bootstrap",
            "branespace.data_layer",
            "branespace.plugins",
        )
        offenders = []
        for path in http_surface_path.rglob("*.py"):
            for imported_name in imported_module_names(path):
                if imports_forbidden_prefix(imported_name, forbidden_prefixes):
                    offenders.append(f"{path.relative_to(PACKAGE_ROOT)} imports {imported_name}")

        self.assertEqual(offenders, [])

    def test_top_level_plugins_is_source_catalog_not_python_package(self) -> None:
        plugins_path = PROJECT_ROOT / "plugins"
        self.assertTrue(plugins_path.is_dir())
        self.assertFalse((plugins_path / "__init__.py").exists())

    def test_branespace_source_does_not_import_top_level_plugins(self) -> None:
        offenders = []
        for path in python_source_files():
            for imported_name in imported_module_names(path):
                if imported_name == "plugins" or imported_name.startswith("plugins."):
                    offenders.append(f"{path.relative_to(PACKAGE_ROOT)} imports {imported_name}")

        self.assertEqual(offenders, [])

    def test_executable_plugin_sources_do_not_import_app_or_data_layer(self) -> None:
        self.assertEqual(_plugin_offenders(PROJECT_ROOT), [])

    def test_executable_plugins_do_not_import_sibling_entrypoint_modules(self) -> None:
        self.assertEqual(plugin_sibling_import_offenders(PROJECT_ROOT / "plugins"), ())
        self.assertEqual(
            plugin_sibling_import_offenders(PROJECT_ROOT / "tests" / "fixtures" / "plugin_catalog"),
            (),
        )

    def test_generic_permission_broker_decision_stays_in_permission_service(self) -> None:
        allowed_path = PACKAGE_ROOT / "app/services/governance/permissions/decision_queries.py"
        offenders = []
        for path in python_source_files():
            if path == allowed_path:
                continue
            offenders.extend(permission_broker_decide_references(path))

        self.assertEqual(offenders, [])
