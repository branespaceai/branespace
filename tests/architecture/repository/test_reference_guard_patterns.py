from __future__ import annotations

import json
import subprocess
import tempfile
import unittest
from pathlib import Path

from tests.support.architecture.boundary_references import (
    invocation_storage_and_mutation_import_offenders,
    runtime_loading_symbol_references,
    trace_storage_and_mutation_import_offenders,
)
from tests.support.architecture.paths import (
    python_source_and_plugin_manifest_files_under,
    repository_source_and_plugin_manifest_files,
    write_temporary_source,
)
from tests.support.architecture.python_ast import (
    source_without_function_symbols,
    source_without_trusted_local_conversation_cli_blocks,
)
from tests.support.architecture.source_references import (
    disallowed_services_attribute_references,
    exact_symbol_references,
    runtime_context_assembly_role_claim_offenders,
)
from tests.support.architecture.web_shell import (
    shell_web_files_containing_header_key,
    shell_web_permission_control_is_present,
)


class RuntimeLoadingSymbolReferenceTests(unittest.TestCase):
    def test_storage_import_exception_requires_explicit_owner_and_fixed_prefix(self) -> None:
        expressions = (
            "'branespace.data_layer.sqlite.database.statements'",
            "f'branespace.data_layer.{dialect}.database.statements'",
            "f'branespace.data_layer.{self.dialect}.database.statements'",
            "'branespace.data_layer.sqlite.store' if selected else "
            "f'branespace.data_layer.{dialect}.store'",
            "f'branespace.data_layer.{dialect}.' + ('first' if selected else 'second')",
        )
        for loader, invocation in (
            ("from importlib import import_module as load", "load"),
            ("import importlib as loader", "loader.import_module"),
        ):
            for expression in expressions:
                with self.subTest(invocation=invocation, expression=expression):
                    path = write_temporary_source(f"{loader}\n{invocation}({expression})\n")
                    self.assertEqual(len(runtime_loading_symbol_references(path)), 1)
                    self.assertEqual(
                        runtime_loading_symbol_references(path, allow_storage_imports=True), ()
                    )

    def test_storage_import_accepts_only_unambiguous_local_string_aliases(self) -> None:
        path = write_temporary_source(
            "from importlib import import_module\n"
            "def components(dialect):\n"
            "    base = f'branespace.data_layer.{dialect}.'\n"
            "    root: str = base\n"
            "    return import_module(root + ('first' if dialect else 'second'))\n"
        )
        self.assertEqual(runtime_loading_symbol_references(path, allow_storage_imports=True), ())

    def test_storage_exception_keeps_unknown_or_escaping_targets_forbidden(self) -> None:
        expressions = (
            "plugin_name", "cls.__module__", "classes[0].__module__",
            "'example_plugin'", "'.relative', 'branespace.data_layer'",
            "name='branespace.data_layer.sqlite.store'",
            "f'{root}.branespace.data_layer.sqlite.store'",
            "'branespace.data_layer_fake.store'",
            "'branespace.data_layer.sqlite.store' if selected else 'example_plugin'",
            "'branespace.data_layer.' + arbitrary_object",
            "make_target('branespace.data_layer.')",
        )
        for expression in expressions:
            with self.subTest(expression=expression):
                path = write_temporary_source(
                    f"from importlib import import_module\nimport_module({expression})\n"
                )
                self.assertEqual(
                    len(runtime_loading_symbol_references(path, allow_storage_imports=True)), 1
                )

    def test_storage_alias_rebinding_shadowing_and_indirection_remain_forbidden(self) -> None:
        bodies = (
            "root = 'branespace.data_layer.'\nroot = plugin_name\nimport_module(root)",
            "root = 'branespace.data_layer.'\nroot += plugin_name\nimport_module(root)",
            "root = 'branespace.data_layer.'\ndel root\nimport_module(root)",
            "root = 'branespace.data_layer.'\nfrom provider import target as root\nimport_module(root)",
            "root = 'branespace.data_layer.'\nimport provider as root\nimport_module(root)",
            "root = 'branespace.data_layer.'\nmatch provider:\n    case root:\n        import_module(root)",
            "root = 'branespace.data_layer.'\n"
            "match provider:\n    case [*root]:\n        import_module(root)",
            "root = 'branespace.data_layer.'\n"
            "match provider:\n    case {**root}:\n        import_module(root)",
            "root = 'branespace.data_layer.'\n"
            "try:\n    load()\nexcept Exception as root:\n    import_module(root)",
            "root = 'branespace.data_layer.'\n"
            "def f(root):\n    import_module(root)",
            "root = 'branespace.data_layer.'\n"
            "def f():\n    global root\n    import_module(root)",
            "root = 'branespace.data_layer.'\n"
            "def f():\n    import_module(root)",
            "def f(root):\n    root = 'branespace.data_layer.'\n    import_module(root)",
            "root, other = ('branespace.data_layer.', plugin_name)\nimport_module(root)",
            "root = other\nother = root\nimport_module(root)",
            "import_module(root)\nroot = 'branespace.data_layer.'",
        )
        for body in bodies:
            with self.subTest(body=body):
                path = write_temporary_source(f"from importlib import import_module\n{body}\n")
                self.assertEqual(
                    len(runtime_loading_symbol_references(path, allow_storage_imports=True)), 1
                )

    def test_storage_exception_does_not_admit_process_or_dunder_loading(self) -> None:
        path = write_temporary_source(
            "import subprocess\nimport runpy\n"
            "__import__('branespace.data_layer.sqlite.store')\n"
            "subprocess.run(['python', 'plugin.py'])\nrunpy.run_path('plugin.py')\n"
        )
        self.assertEqual(
            runtime_loading_symbol_references(path, allow_storage_imports=True),
            runtime_loading_symbol_references(path),
        )

    def test_detects_importlib_import_module_alias_calls(self) -> None:
        source = "\n".join(
            (
                "import importlib as module_loader",
                "import importlib.util",
                "from importlib import import_module as load_module",
                "",
                "module_loader.import_module('example_plugin')",
                "importlib.import_module('example_plugin')",
                "load_module('example_plugin')",
            )
        )
        offenders = runtime_loading_symbol_references(write_temporary_source(source))
        self.assertIn(
            "architecture_helper_fixture.py calls importlib.import_module "
            "via module_loader.import_module on line 5",
            offenders,
        )
        self.assertIn(
            "architecture_helper_fixture.py calls importlib.import_module "
            "via importlib.import_module on line 6",
            offenders,
        )
        self.assertIn(
            "architecture_helper_fixture.py calls importlib.import_module "
            "via load_module on line 7",
            offenders,
        )

    def test_detects_dunder_import_and_runtime_process_modules(self) -> None:
        source = "\n".join(
            (
                "import runpy",
                "import subprocess as process_runner",
                "",
                "__import__('example_plugin')",
                "runpy.run_path('plugin.py')",
                "process_runner.run(['python', 'plugin.py'])",
                "runner = process_runner",
            )
        )
        offenders = runtime_loading_symbol_references(write_temporary_source(source))
        self.assertIn(
            "architecture_helper_fixture.py imports runpy on line 1",
            offenders,
        )
        self.assertIn(
            "architecture_helper_fixture.py imports subprocess on line 2",
            offenders,
        )
        self.assertIn(
            "architecture_helper_fixture.py calls __import__ on line 4",
            offenders,
        )
        self.assertIn(
            "architecture_helper_fixture.py references runpy on line 5",
            offenders,
        )
        self.assertIn(
            "architecture_helper_fixture.py references subprocess via process_runner on line 6",
            offenders,
        )
        self.assertIn(
            "architecture_helper_fixture.py references subprocess via process_runner on line 7",
            offenders,
        )


class TextSymbolReferenceTests(unittest.TestCase):
    def test_header_key_detection_requires_header_use_not_receipt_stage_vocabulary(self) -> None:
        accepted = {
            "type.ts": 'type Stage = "proposal" | "authorization" | "dispatch";',
            "parser.ts": 'choice(stage, ["binding", "authorization", "dispatch"]);',
            "invalidation.ts": "subscribeRelevanceAuthorizationInvalidation(listener);",
        }
        self.assertEqual(shell_web_files_containing_header_key(accepted, "Authorization"), ())
        for source in (
            "fetch(path, { headers: { Authorization: token } });",
            'fetch(path, { headers: { "authorization": token } });',
            'headers["Authorization"] = token;',
            'const leaked = headers["Authorization"];',
            'requestHeaders.set ("Authorization", token);',
            'headers.append("Authorization", token);',
            'requestHeaders.get("Authorization");',
            'new Headers([["Authorization", token]]);',
            'fetch(path, { headers: [["Authorization", token]] });',
            'const key = "Authorization"; headers[key] = token;',
            'const key: string = "Authorization"; headers[key] = token;',
        ):
            with self.subTest(source=source):
                self.assertEqual(
                    shell_web_files_containing_header_key({"effect.ts": source}, "Authorization"),
                    ("effect.ts",),
                )

    def test_permission_control_detector_distinguishes_other_operation_retries(self) -> None:
        for source in (
            "<button onClick={retry}>Retry connection</button>",
            '<button title="Check recovery outcome">Check outcome</button>',
            '<input aria-label="Review approval digest" />',
            "subscribeRelevanceAuthorizationInvalidation(listener);",
        ):
            with self.subTest(source=source):
                self.assertFalse(shell_web_permission_control_is_present(source))
        for source in (
            'window.prompt("Grant permission");',
            "grantPermission(request);",
            "<button onClick={grant}><span>Grant permission</span></button>",
            '<input aria-label="Revoke permission" />',
            "<button onClick={() => recover(permission)}>Continue</button>",
            "<button>Permission recovery</button>",
        ):
            with self.subTest(source=source):
                self.assertTrue(shell_web_permission_control_is_present(source))

    def test_exact_symbol_references_ignore_longer_identifiers_and_strings(self) -> None:
        source = "\n".join(
            (
                "exception_handler = None",
                "route_handler = None",
                "handler_name = None",
                "handler: str",
                'field = {"handler": "redacted"}',
                "projection.handler",
            )
        )

        offenders = exact_symbol_references(
            write_temporary_source(source),
            {"handler"},
        )

        self.assertEqual(
            offenders,
            (
                "architecture_helper_fixture.py references handler on line 4",
                "architecture_helper_fixture.py references handler on line 5",
                "architecture_helper_fixture.py references handler on line 6",
            ),
        )

    def test_python_source_and_plugin_manifest_files_under_includes_plugin_json_only(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "plugin_a").mkdir()
            (root / "plugin_a" / "plugin.json").write_text("{}", encoding="utf-8")
            (root / "plugin_a" / "package.json").write_text("{}", encoding="utf-8")
            (root / "plugin_a" / "runtime.py").write_text("", encoding="utf-8")
            (root / "__pycache__").mkdir()
            (root / "__pycache__" / "ignored.py").write_text("", encoding="utf-8")

            files = python_source_and_plugin_manifest_files_under(root)

        self.assertEqual(
            tuple(path.relative_to(root) for path in files),
            (
                Path("plugin_a") / "plugin.json",
                Path("plugin_a") / "runtime.py",
            ),
        )

    def test_repository_source_inventory_keeps_owned_files_and_ignores_nested_checkouts(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            subprocess.run(["git", "init", "--quiet", str(root)], check=True, capture_output=True)
            (root / ".gitignore").write_text(".worktrees/\n", encoding="utf-8")
            (root / ".worktrees").mkdir()
            for name in (
                "tracked.py",
                "untracked.py",
                ".worktrees/ignored.py",
                ".worktrees/owned.py",
            ):
                (root / name).write_text("core.message.authored_by\n", encoding="utf-8")
            (root / "plugin.json").write_text("{}", encoding="utf-8")
            (root / "package.json").write_text("{}", encoding="utf-8")
            subprocess.run(
                ["git", "add", "--force", "tracked.py", ".worktrees/owned.py"],
                cwd=root,
                check=True,
                capture_output=True,
            )

            files = repository_source_and_plugin_manifest_files(project_root=root)

            self.assertEqual(
                tuple(path.relative_to(root).as_posix() for path in files),
                (".worktrees/owned.py", "plugin.json", "tracked.py", "untracked.py"),
            )

    def test_runtime_context_assembly_role_claim_offenders_detect_runtime_manifest(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            plugin_dir = root / "context_runtime"
            plugin_dir.mkdir()
            (plugin_dir / "plugin.json").write_text(
                json.dumps(
                    {
                        "id": "fixture.context_runtime",
                        "entrypoints": {"python": "runtime:register"},
                        "capabilities": {
                            "provides": [
                                {
                                    "name": "context.composer",
                                    "risk_class": "high",
                                }
                            ],
                            "requires": [],
                        },
                    }
                ),
                encoding="utf-8",
            )

            offenders = runtime_context_assembly_role_claim_offenders(root)

        self.assertEqual(
            offenders,
            (
                "context_runtime/plugin.json declares runtime entrypoints for "
                "context assembly roles: context.composer",
            ),
        )

    def test_source_without_function_symbols_removes_only_named_symbols(
        self,
    ) -> None:
        source = "\n".join(
            (
                "def print_text_message_creation_result(result):",
                "    print(result.conversation_id)",
                "    print(result.message_id)",
                "    print(result.model_catalog)",
                "",
                "def unrelated(result):",
                "    print(result.conversation_id)",
            )
        )

        cleaned = source_without_function_symbols(
            source,
            "print_text_message_creation_result",
            {"conversation_id", "message_id"},
        )

        self.assertNotIn("result.conversation_id)\n    print(result.message_id)", cleaned)
        self.assertIn("result.model_catalog", cleaned)
        self.assertIn("def unrelated(result):\n    print(result.conversation_id)", cleaned)

    def test_source_without_trusted_local_conversation_cli_blocks_strips_model_turn_ids(
        self,
    ) -> None:
        source = "\n".join(
            (
                "def run_conversations_model_turn(args):",
                "    print(args.conversation_id)",
                "    print(args.message_id)",
                "",
                "def print_conversation_model_turn_result(result):",
                "    print(result.conversation_id)",
                "    print(result.message_id)",
                "",
                "def run_conversations_context_model_turn(args):",
                "    print(args.conversation_id)",
                "",
                "def run_conversations_append_capability_result_message(args):",
                "    print(args.conversation_id)",
                "    print(args.trace_event_id)",
                "",
                "def print_context_bound_conversation_model_turn_result(result):",
                "    print(result.conversation_id)",
                "    print(result.submitted_message_id)",
                "    print(result.selected_context_message_ids)",
                "",
                "def print_capability_result_message_append_result(result):",
                "    print(result.conversation_id)",
                "    print(result.message_id)",
                "    print(result.trace_event_id)",
                "",
                "def run_conversations_context_preview(args):",
                "    print(args.conversation_id)",
                "",
                "def print_context_preview_result(result):",
                "    print(result.conversation_id)",
                "    print(result.message_id)",
                "",
                "def run_conversations_provenance_message(args):",
                "    print(args.message_id)",
                "",
                "def run_conversations_provenance_capability_result_message(args):",
                "    print(args.message_id)",
                "",
                "def run_conversations_provenance_capability_invocation(args):",
                "    print(args.trace_event_id)",
                "",
                "def print_message_model_provenance_result(result):",
                "    print(result.message_id)",
                "",
                "def provenance_relation_payload(relation):",
                "    return {'message_id': relation.message_id}",
                "",
                "def print_message_capability_result_provenance_result(result):",
                "    print(result.message_id)",
                "",
                "def print_capability_invocation_message_links_result(result):",
                "    print(result.trace_event_id)",
                "",
                "def capability_result_provenance_relation_payload(relation):",
                "    return {'message_id': relation.message_id}",
                "",
                "def capability_invocation_trace_event_payload(event):",
                "    return {'event_id': event.event_id}",
                "",
                "def unrelated(result):",
                "    print(result.conversation_id)",
            )
        )

        cleaned = source_without_trusted_local_conversation_cli_blocks(source)

        self.assertNotIn("args.conversation_id", cleaned)
        self.assertNotIn("args.message_id", cleaned)
        self.assertNotIn("args.trace_event_id", cleaned)
        self.assertNotIn("result.conversation_id)\n    print(result.message_id)", cleaned)
        self.assertNotIn("result.message_id", cleaned)
        self.assertNotIn("result.trace_event_id", cleaned)
        self.assertNotIn("relation.message_id", cleaned)
        self.assertIn("def unrelated(result):\n    print(result.conversation_id)", cleaned)


class ServicesAttributeReferenceTests(unittest.TestCase):
    def test_flags_services_attributes_outside_allowlist(self) -> None:
        source = "\n".join(
            (
                "def route(services):",
                "    command = services.shell_authority_handoff_command",
                "    reader = services.event_ledger_reader",
            )
        )

        offenders = disallowed_services_attribute_references(
            write_temporary_source(source),
            allowed_attributes={"shell_authority_handoff_command"},
        )

        self.assertEqual(
            offenders,
            ("architecture_helper_fixture.py accesses services.event_ledger_reader on line 3",),
        )


class TraceArchitectureGuardTests(unittest.TestCase):
    def test_rejects_query_data_layer_module_alias_imports(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            trace_root = Path(directory)
            query_path = trace_root / "queries.py"
            query_path.write_text(
                "\n".join(
                    (
                        "import branespace.data_layer.sqlite.substrate.events.store as event_store",
                        "",
                        "event_store.read_events_by_type('db', event_type='x')",
                    )
                ),
                encoding="utf-8",
            )

            offenders = trace_storage_and_mutation_import_offenders(
                (query_path,),
                trace_root=trace_root,
            )

        self.assertEqual(
            offenders,
            [
                "queries.py imports branespace.data_layer.sqlite.substrate.events.store on line 1",
            ],
        )

    def test_allows_query_read_result_type_without_admitting_event_writers(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            trace_root = Path(directory)
            query_path = trace_root / "queries.py"
            query_path.write_text(
                "\n".join(
                    ("from branespace.kernel.ports.substrate.events import EventReadResult",)
                ),
                encoding="utf-8",
            )

            offenders = trace_storage_and_mutation_import_offenders(
                (query_path,),
                trace_root=trace_root,
            )
            self.assertEqual(offenders, [])
            query_path.write_text(
                "from branespace.kernel.ports.substrate.events import EventReadResult, EventAppender as Reader\n",
                encoding="utf-8",
            )
            self.assertTrue(
                trace_storage_and_mutation_import_offenders(
                    (query_path,),
                    trace_root=trace_root,
                )
            )

    def test_rejects_command_direct_data_layer_member_imports(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            trace_root = Path(directory)
            command_path = trace_root / "commands.py"
            command_path.write_text(
                "\n".join(
                    (
                        (
                            "from branespace.data_layer.sqlite.database.manager import "
                            "connect_existing_database, database_path, inspect_database"
                        ),
                        "from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore",
                        (
                            "from branespace.data_layer.sqlite.governance.authorizations.direct_invocations "
                            "import SQLiteDirectResourceInvocationStore"
                        ),
                        "from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork",
                    )
                ),
                encoding="utf-8",
            )

            offenders = trace_storage_and_mutation_import_offenders(
                (command_path,),
                trace_root=trace_root,
            )

        self.assertTrue(offenders)

    def test_nested_query_basename_does_not_inherit_trace_query_permissions(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            trace_root = Path(directory)
            query_path = trace_root / "nested" / "queries.py"
            query_path.parent.mkdir()
            query_path.write_text(
                "from branespace.data_layer.sqlite.database.manager import database_path\n",
                encoding="utf-8",
            )

            offenders = trace_storage_and_mutation_import_offenders(
                (query_path,),
                trace_root=trace_root,
            )

        self.assertEqual(
            offenders,
            [
                (
                    "nested/queries.py imports "
                    "branespace.data_layer.sqlite.database.manager.database_path on line 1"
                ),
            ],
        )


class OAuthStorageArchitectureGuardTests(unittest.TestCase):
    def test_oauth_dispatch_requires_ports_instead_of_direct_adapter_imports(self) -> None:
        adapter_imports = "\n".join(
            (
                (
                    "from branespace.data_layer.sqlite.governance.authorizations.direct_invocations "
                    "import SQLiteDirectResourceInvocationStore"
                ),
                (
                    "from branespace.data_layer.sqlite.governance.authorizations.resource_use "
                    "import prepare_resource_fences, require_resource_reservation"
                ),
                "from branespace.data_layer.sqlite.database.manager import connect_existing_database, database_path",
                "from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork",
            )
        )
        cases = (
            ("oauth.py", adapter_imports, True),
            ("queries.py", adapter_imports, True),
            ("nested/oauth.py", adapter_imports, True),
            (
                "oauth.py",
                "from branespace.kernel.ports.external_authorizations.resources import ExternalResourceInvocationStore",
                False,
            ),
            (
                "oauth.py",
                "import branespace.data_layer.sqlite.governance.authorizations.direct_invocations as store",
                True,
            ),
            ("oauth.py", "from branespace import data_layer", True),
            (
                "oauth.py",
                "from branespace.data_layer.sqlite.governance.authorizations.direct_invocations import *",
                True,
            ),
            (
                "oauth.py",
                "from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore",
                True,
            ),
            ("oauth.py", adapter_imports + "\nappend_event()", True),
            (
                "oauth.py",
                "from branespace.app.services.governance.permissions.commands import grant_permission",
                True,
            ),
        )
        for relative, source, rejected in cases:
            with (
                self.subTest(path=relative, source=source),
                tempfile.TemporaryDirectory() as directory,
            ):
                root = Path(directory)
                path = root / relative
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(source, encoding="utf-8")

                offenders = invocation_storage_and_mutation_import_offenders(
                    (path,), invocation_root=root
                )

                self.assertEqual(bool(offenders), rejected, offenders)

    def test_direct_settlement_trace_imports_do_not_escape_command_owner(self) -> None:
        store_import = (
            "from branespace.data_layer.sqlite.governance.authorizations.direct_invocations "
            "import SQLiteDirectResourceInvocationStore"
        )
        cases = (
            ("commands.py", store_import, True),
            ("queries.py", store_import, True),
            ("nested/commands.py", store_import, True),
            (
                "commands.py",
                "import branespace.data_layer.sqlite.governance.authorizations.direct_invocations as store",
                True,
            ),
            (
                "commands.py",
                "from branespace.data_layer.sqlite.governance.authorizations.direct_invocations import *",
                True,
            ),
            (
                "commands.py",
                "from branespace.data_layer.sqlite.governance.permissions.store import SQLitePermissionGrantStore",
                True,
            ),
            ("commands.py", store_import + "\ngrant_permission()", True),
        )
        for relative, source, rejected in cases:
            with (
                self.subTest(path=relative, source=source),
                tempfile.TemporaryDirectory() as directory,
            ):
                root = Path(directory)
                path = root / relative
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(source, encoding="utf-8")

                offenders = trace_storage_and_mutation_import_offenders((path,), trace_root=root)

                self.assertEqual(bool(offenders), rejected, offenders)
