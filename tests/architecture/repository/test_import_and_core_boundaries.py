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
    write_temporary_source,
)
from tests.support.plugins.catalog import CONFORMANCE_PLUGIN_SOURCE_ROOT


class ImportReferenceTests(unittest.TestCase):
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
        offenders = permission_broker_decide_references(write_temporary_source(source))
        self.assertEqual(
            offenders,
            (
                "architecture_helper_fixture.py calls PermissionBroker.decide on line 3",
                "architecture_helper_fixture.py calls PermissionBroker.decide on line 5",
            ),
        )

    def test_plugin_sibling_import_guard_uses_entrypoint_module_ownership(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            first = root / "first"
            second = root / "second"
            first.mkdir()
            second.mkdir()
            (first / "plugin.json").write_text(
                json.dumps(
                    {
                        "id": "fixture.first",
                        "entrypoints": {"python": "first_runtime:register"},
                    }
                ),
                encoding="utf-8",
            )
            (second / "plugin.json").write_text(
                json.dumps(
                    {
                        "id": "fixture.second",
                        "entrypoints": {"python": "second_runtime:register"},
                    }
                ),
                encoding="utf-8",
            )
            (first / "first_runtime.py").write_text(
                "import second_runtime\n",
                encoding="utf-8",
            )
            (second / "second_runtime.py").write_text("", encoding="utf-8")
            offenders = plugin_sibling_import_offenders(root)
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
        references = import_references(write_temporary_source(source))
        self.assertIn(
            ImportReference(
                module_name="branespace.app.services.extensions",
                lineno=1,
            ),
            references,
        )
        self.assertIn(
            ImportReference(
                module_name="branespace.app.services.extensions.runtime",
                lineno=1,
            ),
            references,
        )
        self.assertIn(
            ImportReference(
                module_name="branespace.app.services",
                lineno=2,
            ),
            references,
        )
        self.assertNotIn(
            ImportReference(
                module_name="branespace.app.services.*",
                lineno=2,
            ),
            references,
        )
        self.assertIn(
            ImportReference(
                module_name="branespace.app.services.extensions.runtime",
                lineno=3,
            ),
            references,
        )
        self.assertIn(
            ImportReference(
                module_name="branespace.app.services.extensions.runtime.commands",
                lineno=3,
            ),
            references,
        )

    def test_import_references_with_package_context_resolves_relative_imports(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as directory:
            package_root = Path(directory) / "branespace"
            source_path = (
                package_root
                / "app/services/governance/local_access/shell_authority_handoff/commands.py"
            )
            source_path.parent.mkdir(parents=True)
            source_path.write_text(
                "\n".join(
                    (
                        "from .dtos import ShellAuthorityHandoffResult",
                        "from ....substrate_inspection.events import queries",
                    )
                ),
                encoding="utf-8",
            )
            references = import_references_with_package_context(source_path, package_root)
        self.assertIn(
            ImportReference(
                module_name="branespace.app.services.governance.local_access.shell_authority_handoff.dtos",
                lineno=1,
            ),
            references,
        )
        self.assertIn(
            ImportReference(
                module_name=(
                    "branespace.app.services.governance.local_access.shell_authority_handoff.dtos."
                    "ShellAuthorityHandoffResult"
                ),
                lineno=1,
            ),
            references,
        )
        self.assertIn(
            ImportReference(
                module_name="branespace.app.services.substrate_inspection.events",
                lineno=2,
            ),
            references,
        )
        self.assertIn(
            ImportReference(
                module_name="branespace.app.services.substrate_inspection.events.queries",
                lineno=2,
            ),
            references,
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
        source_path = PACKAGE_ROOT / "kernel" / "_architecture_relative_import_fixture.py"
        try:
            source_path.write_text(
                "from ..data_layer.sqlite import database\n",
                encoding="utf-8",
            )
            names = imported_module_names(source_path)
        finally:
            source_path.unlink(missing_ok=True)
        self.assertIn("branespace.data_layer.sqlite", names)

    def test_imported_module_names_includes_absolute_and_relative_import_from_members(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as directory:
            package_root = Path(directory) / "branespace"
            source_path = package_root / "kernel" / "services" / "fixture.py"
            source_path.parent.mkdir(parents=True)
            source_path.write_text(
                "from branespace import data_layer\nfrom ... import app\n",
                encoding="utf-8",
            )
            names = imported_module_names(source_path, package_root=package_root)
        self.assertIn("branespace.data_layer", names)
        self.assertIn("branespace.app", names)

    def test_kernel_boundary_rejects_import_from_member_bypasses(self) -> None:
        source_path = PACKAGE_ROOT / "kernel" / "_architecture_member_import_fixture.py"
        bypasses = (
            "from branespace import data_layer\n",
            "from .. import app\n",
        )
        try:
            for source in bypasses:
                with self.subTest(source=source):
                    source_path.write_text(source, encoding="utf-8")
                    with self.assertRaises(AssertionError):
                        ArchitectureBoundaryTests(
                            "test_kernel_does_not_import_concrete_layers"
                        ).test_kernel_does_not_import_concrete_layers()
        finally:
            source_path.unlink(missing_ok=True)

    def test_sqlite_boundary_rejects_raw_sql_literals_outside_data_layer(self) -> None:
        source_path = PACKAGE_ROOT / "app" / "_architecture_sql_fixture.py"
        try:
            source_path.write_text(
                'QUERY = "SELECT * FROM events"\n',
                encoding="utf-8",
            )

            with self.assertRaises(AssertionError):
                ArchitectureBoundaryTests(
                    "test_sqlite_code_lives_only_in_data_layer"
                ).test_sqlite_code_lives_only_in_data_layer()
        finally:
            source_path.unlink(missing_ok=True)

    def test_sqlite_boundary_rejects_raw_sql_literals_in_executable_plugin_sources(
        self,
    ) -> None:
        fixture_dir = PROJECT_ROOT / "plugins" / "_architecture_sql_fixture"
        source_path = fixture_dir / "runtime.py"
        try:
            fixture_dir.mkdir()
            source_path.write_text(
                'QUERY = "SELECT * FROM events"\n',
                encoding="utf-8",
            )

            with self.assertRaises(AssertionError):
                ArchitectureBoundaryTests(
                    "test_sqlite_code_lives_only_in_data_layer"
                ).test_sqlite_code_lives_only_in_data_layer()
        finally:
            source_path.unlink(missing_ok=True)
            fixture_dir.rmdir()

    def test_executable_plugin_source_guard_rejects_import_from_member_bypasses(
        self,
    ) -> None:
        fixture_dir = PROJECT_ROOT / "plugins" / "_architecture_coupling_fixture"
        source_path = fixture_dir / "runtime.py"
        try:
            fixture_dir.mkdir()
            source_path.write_text(
                "from branespace import app, data_layer\n",
                encoding="utf-8",
            )

            with self.assertRaises(AssertionError):
                ArchitectureBoundaryTests(
                    "test_executable_plugin_sources_do_not_import_app_or_data_layer"
                ).test_executable_plugin_sources_do_not_import_app_or_data_layer()
        finally:
            source_path.unlink(missing_ok=True)
            fixture_dir.rmdir()

    def test_executable_plugin_source_guard_rejects_dynamic_import_bypasses(self) -> None:
        fixture_dir = PROJECT_ROOT / "plugins" / "_architecture_dynamic_import_fixture"
        source_path = fixture_dir / "runtime.py"
        bypasses = (
            '__import__("branespace.data_layer")\n',
            'import importlib\nimportlib.import_module("branespace.app")\n',
        )
        try:
            fixture_dir.mkdir()
            for source in bypasses:
                with self.subTest(source=source):
                    source_path.write_text(source, encoding="utf-8")
                    with self.assertRaises(AssertionError):
                        ArchitectureBoundaryTests(
                            "test_executable_plugin_sources_do_not_import_app_or_data_layer"
                        ).test_executable_plugin_sources_do_not_import_app_or_data_layer()
        finally:
            source_path.unlink(missing_ok=True)
            fixture_dir.rmdir()

    def test_kernel_plugin_service_guard_rejects_relocated_manifest_io(self) -> None:
        source_path = (
            PACKAGE_ROOT
            / "kernel"
            / "services"
            / "extensions"
            / "plugins"
            / "_architecture_manifest_io_fixture.py"
        )
        try:
            source_path.write_text(
                "import json\nfrom pathlib import Path\n"
                'MANIFEST = json.loads(Path("plugin.json").read_text())\n',
                encoding="utf-8",
            )

            with self.assertRaises(AssertionError):
                ArchitectureBoundaryTests(
                    "test_kernel_plugin_services_perform_no_filesystem_or_json_loading"
                ).test_kernel_plugin_services_perform_no_filesystem_or_json_loading()
        finally:
            source_path.unlink(missing_ok=True)

    def test_shell_handoff_route_guard_resolves_relative_imports(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            package_root = Path(directory) / "branespace"
            route_path = package_root / "surfaces/http/features/governance/local_access/routes.py"
            route_path.parent.mkdir(parents=True)
            route_path.write_text(
                "from ......kernel.ports import events\n",
                encoding="utf-8",
            )

            offenders = shell_authority_handoff_route_offenders(
                route_path,
                package_root=package_root,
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
        with tempfile.TemporaryDirectory() as directory:
            package_root = Path(directory) / "branespace"
            service_path = (
                package_root
                / "app/services/governance/local_access/shell_authority_handoff/commands.py"
            )
            service_path.parent.mkdir(parents=True)
            service_path.write_text(
                "from ......kernel.domain import branes\n",
                encoding="utf-8",
            )

            offenders = shell_authority_handoff_service_offenders(
                (service_path,),
                package_root=package_root,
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

        references = broad_data_layer_import_references(write_temporary_source(source))

        self.assertIn(
            ImportReference(
                module_name="branespace.data_layer",
                lineno=1,
            ),
            references,
        )
        self.assertIn(
            ImportReference(
                module_name="branespace.data_layer.sqlite",
                lineno=3,
            ),
            references,
        )
        self.assertNotIn(
            ImportReference(
                module_name="branespace.app",
                lineno=2,
            ),
            references,
        )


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
        service_root = PACKAGE_ROOT / "kernel" / "services" / "extensions" / "plugins"
        forbidden_imports = (
            "glob",
            "importlib.resources",
            "io",
            "os",
            "pathlib",
            "shutil",
            "tempfile",
        )
        forbidden_json_imports = ("json.load", "json.loads")
        forbidden_calls = ("open",)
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
        self.assertTrue(source_paths, f"No kernel plugin services found at {service_root}")
        for path in source_paths:
            for reference in import_references(path):
                if imports_forbidden_prefix(
                    reference.module_name,
                    (*forbidden_imports, *forbidden_json_imports),
                ):
                    offenders.append(
                        f"{path.relative_to(PACKAGE_ROOT)} imports "
                        f"{reference.module_name} on line {reference.lineno}"
                    )
            offenders.extend(
                forbidden_call_references(
                    path,
                    forbidden_calls=forbidden_calls,
                    forbidden_methods=forbidden_methods,
                )
            )

        self.assertEqual(offenders, [])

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
        offenders = []
        for path in (*python_source_files(), *executable_plugin_source_files()):
            if path.is_relative_to(PACKAGE_ROOT):
                relative_path = path.relative_to(PACKAGE_ROOT)
                if relative_path.parts[:1] == ("data_layer",):
                    continue
            else:
                relative_path = path.relative_to(PROJECT_ROOT)
            text = path.read_text(encoding="utf-8")
            for reason in sqlite_boundary_reasons(text):
                offenders.append(f"{relative_path} contains {reason}")

        self.assertEqual(offenders, [])

    def test_kernel_does_not_import_concrete_layers(self) -> None:
        forbidden_prefixes = (
            "branespace.app",
            "branespace.bootstrap",
            "branespace.data_layer",
            "branespace.surfaces",
        )
        offenders = []
        for path in (PACKAGE_ROOT / "kernel").rglob("*.py"):
            for imported_name in imported_module_names(path):
                if imported_name.startswith(forbidden_prefixes):
                    offenders.append(f"{path.relative_to(PACKAGE_ROOT)} imports {imported_name}")

        self.assertEqual(offenders, [])

    def test_data_layer_does_not_import_app_bootstrap_or_surfaces(self) -> None:
        forbidden_prefixes = (
            "branespace.app",
            "branespace.bootstrap",
            "branespace.surfaces",
        )
        offenders = []
        for path in (PACKAGE_ROOT / "data_layer").rglob("*.py"):
            for imported_name in imported_module_names(path):
                if imported_name.startswith(forbidden_prefixes):
                    offenders.append(f"{path.relative_to(PACKAGE_ROOT)} imports {imported_name}")

        self.assertEqual(offenders, [])

    def test_bootstrap_does_not_import_app_data_layer_or_surfaces(self) -> None:
        forbidden_prefixes = (
            "branespace.app",
            "branespace.data_layer",
            "branespace.surfaces",
        )
        offenders = []
        for path in (PACKAGE_ROOT / "bootstrap").rglob("*.py"):
            for imported_name in imported_module_names(path):
                if imported_name.startswith(forbidden_prefixes):
                    offenders.append(f"{path.relative_to(PACKAGE_ROOT)} imports {imported_name}")

        self.assertEqual(offenders, [])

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
        forbidden_prefixes = (
            "branespace.app",
            "branespace.data_layer",
        )
        opaque_external_snapshot_roots = (
            CONFORMANCE_PLUGIN_SOURCE_ROOT / "provider.ollama",
            CONFORMANCE_PLUGIN_SOURCE_ROOT / "provider.openai",
        )
        offenders = []

        for path in executable_plugin_source_files():
            for reference in import_references(path):
                if imports_forbidden_prefix(reference.module_name, forbidden_prefixes):
                    offenders.append(
                        f"{path.relative_to(PROJECT_ROOT)} imports "
                        f"{reference.module_name} on line {reference.lineno}"
                    )
            # ADR-130 treats independently released provider snapshots as
            # opaque interoperability inputs. Their private process custody is
            # verified in provider-owned repositories, not by Core source
            # inspection.
            if not any(path.is_relative_to(root) for root in opaque_external_snapshot_roots):
                offenders.extend(runtime_loading_symbol_references(path))

        self.assertEqual(offenders, [])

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
