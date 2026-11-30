from __future__ import annotations

import ast
import re
import unittest
from pathlib import Path

from tests.support.architecture.http_routes import (
    registered_http_route_path_methods,
)
from tests.support.architecture.paths import (
    HTTP_SURFACE_ROOT,
    PACKAGE_ROOT,
    PROJECT_ROOT,
    http_route_source_paths,
    python_source_and_plugin_manifest_files_under,
    repository_source_and_plugin_manifest_files,
)
from tests.support.architecture.web_shell import (
    SHELL_WEB_ROOT,
    shell_web_source_map,
)


class ArchitectureBoundaryTests(unittest.TestCase):
    def test_model_authority_and_event_writers_require_supplied_runtime(self):
        from inspect import Parameter, signature

        from branespace.app.services.models.inference import authority_queries, invocation_events

        for reader in (
            authority_queries.decide_model_inference_authority,
            authority_queries.read_exact_model_inference_grant,
        ):
            for argument in ("storage_provider", "runtime_loading_result"):
                self.assertIs(signature(reader).parameters[argument].default, Parameter.empty)
        for writer in (
            invocation_events.record_model_invocation_started_event,
            invocation_events.record_model_invocation_terminal_event,
            invocation_events.record_terminal_event_best_effort,
        ):
            self.assertIs(signature(writer).parameters["runtime_snapshot"].default, Parameter.empty)
        for module in (authority_queries, invocation_events):
            tree = ast.parse(Path(module.__file__).read_text())
            imports = [
                node.module
                for node in ast.walk(tree)
                if isinstance(node, ast.ImportFrom) and node.module
            ] + [
                name.name
                for node in ast.walk(tree)
                if isinstance(node, ast.Import)
                for name in node.names
            ]
            self.assertFalse(
                any(
                    name.startswith(("branespace.data_layer", "branespace.app.runtime.storage"))
                    for name in imports
                ),
                imports,
            )

    def test_model_inspection_requires_supplied_storage_interfaces(self):
        from inspect import Parameter, signature

        from branespace.app.services.models.inference import (
            _invocation_event_inspection,
            binding_inspection,
            invocation_event_queries,
        )

        for operation in (
            binding_inspection.inspect_model_inference_downstream_binding,
            invocation_event_queries.read_model_invocation_terminal_event_after,
            invocation_event_queries.inspect_model_invocation_delegated_model_inference_links,
            invocation_event_queries.inspect_delegated_model_inference_trace_parent_links,
        ):
            self.assertIs(
                signature(operation).parameters["storage_provider"].default, Parameter.empty
            )
        for module in (binding_inspection, invocation_event_queries, _invocation_event_inspection):
            tree = ast.parse(Path(module.__file__).read_text())
            imports = [
                node.module
                for node in ast.walk(tree)
                if isinstance(node, ast.ImportFrom) and node.module
            ] + [
                name.name
                for node in ast.walk(tree)
                if isinstance(node, ast.Import)
                for name in node.names
            ]
            self.assertFalse(
                any(
                    name.startswith(("branespace.data_layer", "branespace.app.runtime.storage"))
                    for name in imports
                ),
                imports,
            )

    def test_delegated_model_inference_relation_literal_stays_contract_scoped(
        self,
    ) -> None:
        relation_type = "core.model_invocation.delegated_model_inference"
        allowed_manifest_path = PROJECT_ROOT / "plugins" / "core.models" / "plugin.json"
        allowed_contract_path = (
            PROJECT_ROOT / "branespace/app/services/models/inference/contracts.py"
        )
        allowed_non_runtime_roots = (
            PROJECT_ROOT / "docs",
            PROJECT_ROOT / "tests",
        )

        offenders: list[str] = []
        for path in repository_source_and_plugin_manifest_files():
            if any(path.is_relative_to(root) for root in allowed_non_runtime_roots):
                continue
            if path in {allowed_manifest_path, allowed_contract_path}:
                continue
            if relation_type in path.read_text(encoding="utf-8"):
                offenders.append(str(path.relative_to(PROJECT_ROOT)))

        self.assertEqual(offenders, [])

    def test_delegated_model_inference_inspection_has_no_cli_http_or_shell_surface(
        self,
    ) -> None:
        forbidden_terms = (
            "inspect_model_invocation_delegated_model_inference_links",
            "inspect_delegated_model_inference_trace_parent_links",
            "delegated-model-inference",
            "delegated_model_inference",
            "core.model_invocation.delegated_model_inference",
        )
        checked_roots = (
            PACKAGE_ROOT / "app" / "cli",
            PACKAGE_ROOT / "app" / "server",
            HTTP_SURFACE_ROOT,
            SHELL_WEB_ROOT,
        )
        offenders: list[str] = []

        for root in checked_roots:
            for path in python_source_and_plugin_manifest_files_under(root):
                relative = path.relative_to(PROJECT_ROOT)
                source = path.read_text(encoding="utf-8", errors="ignore")
                for term in forbidden_terms:
                    if term in source:
                        offenders.append(f"{relative} contains {term}")
            if root == SHELL_WEB_ROOT and root.exists():
                for path in sorted(root.rglob("*")):
                    if not path.is_file() or path.suffix not in {".ts", ".tsx", ".js", ".jsx"}:
                        continue
                    relative = path.relative_to(PROJECT_ROOT)
                    source = path.read_text(encoding="utf-8", errors="ignore")
                    for term in forbidden_terms:
                        if term in source:
                            offenders.append(f"{relative} contains {term}")

        self.assertEqual(offenders, [])

    def test_model_capability_request_causality_relation_literal_stays_runtime_scoped(
        self,
    ) -> None:
        relation_type = "core.model_invocation.requested_capability_invocation"
        allowed_manifest_path = PROJECT_ROOT / "plugins" / "core.conversations" / "plugin.json"
        allowed_contract_path = (
            PROJECT_ROOT / "branespace/app/services/agents/conversations/contracts/identities.py"
        )
        allowed_non_runtime_roots = (
            PROJECT_ROOT / "docs",
            PROJECT_ROOT / "tests",
        )

        offenders: list[str] = []
        for path in repository_source_and_plugin_manifest_files():
            if any(path.is_relative_to(root) for root in allowed_non_runtime_roots):
                continue
            if path in {allowed_manifest_path, allowed_contract_path}:
                continue
            if relation_type in path.read_text(encoding="utf-8"):
                offenders.append(str(path.relative_to(PROJECT_ROOT)))

        self.assertEqual(offenders, [])

    def test_model_capability_request_causality_has_no_http_shell_or_tool_runtime(
        self,
    ) -> None:
        forbidden_terms = (
            "record-model-capability-request",
            "record_model_capability_request_causality",
            "conversations causality",
            "conversations turn-step",
            "inspect_turn_step_chain",
            "inspect_model_invocation_capability_request_links",
            "inspect_capability_invocation_model_request_links",
            "CONVERSATION_RECORD_MODEL_CAPABILITY_REQUEST_COMMAND",
            "kernel.conversations.record_model_capability_request",
            "core.model_invocation.requested_capability_invocation",
        )
        checked_roots = (
            HTTP_SURFACE_ROOT,
            PACKAGE_ROOT / "app" / "server",
            PACKAGE_ROOT / "app" / "services" / "models" / "inference",
            PACKAGE_ROOT / "app/services/governance/capabilities/invocations",
            PACKAGE_ROOT / "app/services/extensions/runtime",
        )
        offenders: list[str] = []

        for root in checked_roots:
            for path in python_source_and_plugin_manifest_files_under(root):
                relative = path.relative_to(PROJECT_ROOT)
                source = path.read_text(encoding="utf-8")
                for term in forbidden_terms:
                    if term in source:
                        offenders.append(f"{relative} contains {term}")
                if HTTP_SURFACE_ROOT in path.parents:
                    for route_path, method in sorted(registered_http_route_path_methods(path)):
                        normalized_route_path = route_path.casefold()
                        if "conversation" in normalized_route_path and (
                            "capability" in normalized_route_path
                            or "model" in normalized_route_path
                            or "causality" in normalized_route_path
                            or "turn-step" in normalized_route_path
                            or "turn_step" in normalized_route_path
                        ):
                            offenders.append(f"{relative} registers {method} {route_path}")

        for relative_path, source in shell_web_source_map(include_tests=False).items():
            if "generated" in Path(relative_path).parts:
                continue
            relative = Path("shell") / "web" / "src" / relative_path
            for term in forbidden_terms:
                if term in source:
                    offenders.append(f"{relative} contains {term}")

        migration_text = "\n".join(
            path.read_text(encoding="utf-8")
            for path in (PACKAGE_ROOT / "data_layer" / "sqlite" / "migrations").rglob("*.sql")
        )
        for term in (
            "model_capability_request",
            "requested_capability_invocation",
            "turn_step_chain",
            "tool_calls",
            "tool_results",
        ):
            if term in migration_text:
                offenders.append(f"sqlite migration contains {term}")

        self.assertEqual(offenders, [])


class DurableModelInvocationFactsArchitectureTests(unittest.TestCase):
    def _model_storage_reference_findings(self, relative_path: Path, source: str) -> list[str]:
        model_terms = ("model_invocation", "model invocation", "kernel.model.invocation.")
        tree = None
        if relative_path.suffix == ".py":
            tree = ast.parse(source)
            # Prose is not a storage declaration. Keep every executable string
            # and identifier, including SQL outside the admitted read methods.
            for node in ast.walk(tree):
                if (
                    isinstance(
                        node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)
                    )
                    and node.body
                    and isinstance(node.body[0], ast.Expr)
                    and isinstance(node.body[0].value, ast.Constant)
                    and isinstance(node.body[0].value.value, str)
                ):
                    node.body = node.body[1:]
            source = ast.unparse(tree)
        # A standalone JSON correlation field is not a model store declaration.
        # Keep SQL strings and identifiers containing these names fully checked.
        detection = source
        if tree is not None:
            for field in ("child_model_invocation_id", "correlation_child_model_invocation_id"):
                detection = detection.replace(repr(field), "''")
        if not any(term in detection.lower() for term in model_terms):
            return []
        # Baselines also contain unrelated DDL. Model facts must remain event indexes.
        lineage_indexes = {
            Path("data_layer/sqlite/migrations/baseline/0001_substrate.sql"),
            Path("data_layer/postgresql/migrations/baseline/0003_execution.sql"),
            Path("data_layer/postgresql/migrations/baseline/0001_substrate.sql"),
            *(
                Path(f"data_layer/{engine}/migrations/substrate/{revision}_event_correlations.sql")
                for engine, revision in (
                    ("sqlite", "0045"),
                    ("postgresql", "0039"),
                    ("mysql", "0039"),
                    ("oracle", "0047"),
                    ("sqlserver", "0048"),
                )
            ),
        }
        if relative_path in lineage_indexes:
            statements = re.split(r";|^\s*/\s*$", re.sub(r"--[^\n]*", "", source), flags=re.M)
            # The two engines index a generated locator on canonical events;
            # no independently writable model facts or model table is admitted.
            generated = (
                {
                    "mysql": r"ADD\s+COLUMN\s+correlation_child_model_invocation_id\s+BINARY\(32\)"
                    r"\s+GENERATED\s+ALWAYS\s+AS\s*\(.+\)\s+STORED",
                    "sqlserver": r"ADD\s+correlation_child_model_invocation_id\s+AS\s*\(.+\)\s+PERSISTED",
                }.get(relative_path.parts[1])
                if "_event_correlations.sql" in relative_path.name
                else None
            )
            return [
                f"{relative_path}: model lineage may only index canonical events"
                for statement in statements
                if statement.strip()
                and (
                    any(term in statement.lower() for term in model_terms)
                    or re.search(
                        r"\b(?:DELETE\s+FROM|UPDATE|INSERT\s+INTO|TRUNCATE)\s+events\b",
                        statement,
                        re.I,
                    )
                )
                and re.fullmatch(
                    r"\s*CREATE\s+INDEX\s+\w+\s+ON\s+events\s*\([^;]+\)"
                    r"\s*(?:WHERE\s+[^;]+)?\s*",
                    statement,
                    re.IGNORECASE | re.DOTALL,
                )
                is None
                and not (
                    generated
                    and re.fullmatch(
                        r"\s*ALTER\s+TABLE\s+events\s+" + generated + r"\s*", statement, re.I | re.S
                    )
                    and not re.search(
                        r"\b(?:DELETE|DROP|INSERT|MERGE|TRUNCATE|UPDATE)\s", statement, re.I
                    )
                )
            ]

        # ADR-168/175 permit read projections over canonical model facts in each
        # selected store. Native query constants carry the same read-only rule.
        # Keep unrelated methods in those repositories outside this exception.
        readers = {
            Path("data_layer/common/agent_custody/currentness/receipt_parts.py"): None,
            # ADR-079/095/123/175 place model intent, terminal and Context-use
            # facts in their existing canonical command. No direct model DML.
            Path("data_layer/common/agent_custody/model_start/events.py"): "start_events",
            Path(
                "data_layer/common/agent_custody/context_journal/generation_use.py"
            ): "append_context_model_use",
            Path("data_layer/common/agent_custody/terminal/model_settlement.py"): (
                "_model_participants",
                "_write",
                "append_single_model_start",
            ),
            # The fixed command writes canonical events through RuntimeService;
            # it must not introduce model tables or direct mutating model SQL.
            Path("data_layer/common/agent_custody/model_start/command.py"): None,
            # Generic canonical-event validation classifies only unchanged
            # dependencies. It owns no model table or alternate model facts.
            Path("data_layer/common/transactions/canonical_commands/event_commands.py"): None,
            Path("data_layer/sqlite/agents/delegations/inspection.py"): None,
            Path("data_layer/postgresql/agents/inspection/diagnostics.py"): None,
            Path("data_layer/sqlite/substrate/statistics/repository.py"): "read_agent_runs",
            Path("data_layer/postgresql/substrate/statistics.py"): "read_agent_runs",
            **{
                Path(f"data_layer/{engine}/agents/inspection/diagnostics.py"): None
                for engine in ("mysql", "oracle", "sqlserver")
            },
            **{
                Path(f"data_layer/{engine}/substrate/statistics_queries.py"): None
                for engine in ("mysql", "oracle", "sqlserver")
            },
        }
        if relative_path not in readers:
            return [str(relative_path)]
        tree = ast.parse(source) if tree is None else tree
        reader_names = readers[relative_path]
        selected = [tree]
        if reader_names is not None:
            if isinstance(reader_names, str):
                reader_names = (reader_names,)
            matches = [
                node
                for node in ast.walk(tree)
                if isinstance(node, ast.FunctionDef) and node.name in reader_names
            ]
            if sorted(node.name for node in matches) != sorted(reader_names):
                return [f"{relative_path}: expected the named model fact owners"]
            selected = matches
        reader_nodes = {id(node) for owner in selected for node in ast.walk(owner)}
        findings = []
        for node in ast.walk(tree):
            if not isinstance(node, ast.Constant) or not isinstance(node.value, str):
                continue
            if id(node) not in reader_nodes:
                if any(term in node.value.lower() for term in model_terms):
                    findings.append(f"{relative_path}:{node.lineno}: model facts outside reader")
            elif re.search(
                r"\b(?:ALTER|CREATE|DELETE|DROP|INSERT|MERGE|REPLACE|TRUNCATE|UPDATE)\s",
                node.value,
                re.IGNORECASE,
            ):
                findings.append(f"{relative_path}:{node.lineno}: mutating SQL in model reader")
        return findings

    def test_adr_079_model_facts_remain_canonical_with_derived_reads_and_indexes(self) -> None:
        sqlite_reader = PACKAGE_ROOT / "data_layer/sqlite/agents/delegations/inspection.py"
        self.assertIn("connect_readonly_database", sqlite_reader.read_text(encoding="utf-8"))
        offenders = []
        for path in sorted((PACKAGE_ROOT / "data_layer").rglob("*")):
            if path.suffix not in {".py", ".sql"} or not path.is_file():
                continue
            offenders.extend(
                self._model_storage_reference_findings(
                    path.relative_to(PACKAGE_ROOT), path.read_text(encoding="utf-8")
                )
            )
        self.assertEqual(offenders, [])

    def test_model_fact_guard_rejects_new_tables_and_mutating_readers(self) -> None:
        cases = (
            (
                "data_layer/common/agent_custody/model_start/events.py",
                "def start_events():\n    return 'INSERT INTO model_invocations VALUES (1)'",
            ),
            (
                "data_layer/common/agent_custody/context_journal/generation_use.py",
                "def append_context_model_use():\n    return 'kernel.model.invocation.started'\n"
                "def extra():\n    return 'SELECT * FROM model_invocations'",
            ),
            (
                "data_layer/common/agent_custody/terminal/model_settlement.py",
                "def _model_participants(): pass\ndef _write(): pass\n"
                "def append_single_model_start():\n    return 'DELETE FROM model_invocations'",
            ),
            (
                "data_layer/common/agent_custody/model_start/command.py",
                "sql = 'INSERT INTO model_invocations VALUES (1)'",
            ),
            (
                "data_layer/common/agent_custody/currentness/receipt_parts.py",
                "sql = 'WITH model_invocations AS (SELECT 1) DELETE FROM events'",
            ),
            (
                "data_layer/common/transactions/canonical_commands/event_commands.py",
                "sql = 'CREATE TABLE model_invocations(id TEXT)'",
            ),
            (
                "data_layer/common/transactions/canonical_commands/event_commands.py",
                "sql = 'WITH model_invocations AS (SELECT 1) DELETE FROM events'",
            ),
            (
                "data_layer/example/model_invocations.py",
                "sql = 'CREATE TABLE model_invocations(id TEXT)'",
            ),
            (
                "data_layer/sqlite/migrations/baseline/0001_substrate.sql",
                "CREATE TABLE model_invocations(id TEXT);",
            ),
            (
                "data_layer/postgresql/migrations/baseline/0003_execution.sql",
                "CREATE INDEX model_invocation_idx ON other_facts(id);",
            ),
            (
                "data_layer/postgresql/migrations/baseline/0003_execution.sql",
                "CREATE INDEX model_invocation_idx ON events(id); DELETE FROM events;",
            ),
            (
                "data_layer/sqlite/substrate/statistics/repository.py",
                "def read_agent_runs(self):\n"
                "    sql = 'WITH model_invocations AS (SELECT 1) UPDATE events SET id=1'",
            ),
            (
                "data_layer/postgresql/substrate/statistics.py",
                "def read_agent_runs(self):\n    sql = 'SELECT 1'\n"
                "def record(self):\n    sql = 'INSERT INTO model_invocations VALUES (1)'",
            ),
        )
        for path, source in cases:
            with self.subTest(path=path, source=source):
                self.assertTrue(self._model_storage_reference_findings(Path(path), source))

    def test_model_fact_guard_ignores_prose_but_keeps_executable_model_sql(self) -> None:
        path = Path("data_layer/example/vector_values.py")
        prose = (
            'def compare():\n    """Separate model invocations can differ."""\n    return True\n'
        )
        self.assertEqual(self._model_storage_reference_findings(path, prose), [])
        self.assertTrue(
            self._model_storage_reference_findings(
                path, prose + '\nQUERY = "SELECT * FROM model_invocations"\n'
            )
        )

    def test_correlation_fields_and_generated_locators_do_not_admit_model_tables(self):
        path = Path("data_layer/example/correlations.py")
        source = "FIELDS = ('child_model_invocation_id', 'correlation_child_model_invocation_id')"
        self.assertEqual(self._model_storage_reference_findings(path, source), [])
        self.assertTrue(
            self._model_storage_reference_findings(
                path, source + "\nQUERY = 'SELECT * FROM child_model_invocation_id'"
            )
        )
        for engine, revision in (
            ("sqlite", "0045"),
            ("postgresql", "0039"),
            ("mysql", "0039"),
            ("oracle", "0047"),
            ("sqlserver", "0048"),
        ):
            path = Path(
                f"data_layer/{engine}/migrations/substrate/{revision}_event_correlations.sql"
            )
            with self.subTest(engine=engine):
                self.assertEqual(
                    self._model_storage_reference_findings(path, (PACKAGE_ROOT / path).read_text()),
                    [],
                )
                for sql in (
                    "CREATE TABLE model_invocations(id TEXT)",
                    "DELETE FROM events",
                    "CREATE INDEX model_invocation_idx ON other_facts(id)",
                ):
                    self.assertTrue(
                        self._model_storage_reference_findings(
                            path, "CREATE INDEX model_invocation_idx ON events(id);" + sql
                        )
                    )

    def test_native_model_read_projections_reject_mutating_sql(self) -> None:
        for engine in ("mysql", "oracle", "sqlserver"):
            for suffix in ("agents/inspection/diagnostics.py", "substrate/statistics_queries.py"):
                path = Path(f"data_layer/{engine}/{suffix}")
                with self.subTest(path=path):
                    read = "SELECT payload_json FROM events WHERE event_type='kernel.model.invocation.started'"
                    source = f"MODEL_QUERY = {read!r}"
                    self.assertEqual(self._model_storage_reference_findings(path, source), [])
                    for mutation in (
                        "CREATE TABLE model_invocations(id TEXT)",
                        "DELETE FROM events",
                        "UPDATE events SET source='other'",
                        "INSERT INTO events(id) VALUES ('other')",
                    ):
                        with self.subTest(mutation=mutation):
                            self.assertTrue(
                                self._model_storage_reference_findings(
                                    path, source + f"\nMUTATION = {mutation!r}"
                                )
                            )

    def test_adr_080_adds_no_http_model_invocation_routes(self) -> None:
        route_terms = ("model-invocation", "model_invocation", "model/invocation")
        offenders = []
        for path in http_route_source_paths():
            for route_path, method in sorted(registered_http_route_path_methods(path)):
                if any(term in route_path for term in route_terms):
                    offenders.append(
                        f"{path.relative_to(PACKAGE_ROOT)} registers {method} {route_path}"
                    )

        self.assertEqual(offenders, [])

    def test_adr_079_model_invocation_event_code_has_no_content_persistence_terms(
        self,
    ) -> None:
        checked_paths = (
            PACKAGE_ROOT / "kernel" / "domain" / "models" / "model_invocations.py",
            PACKAGE_ROOT / "app" / "services" / "models" / "inference" / "invocation_events.py",
        )
        forbidden_terms = (
            "prompt",
            "output",
            "output_text",
            "model_output",
            "completion",
            "input_blocks",
            "output_blocks",
            "secret_ref",
            "api_key",
            "raw_secret",
            "provider_request",
            "provider_response",
            "response_body",
            "request_body",
            "headers",
            "credential_path",
            "file_path",
            "object_payload",
            "object_path",
            "object_location",
        )
        offenders = []
        for path in checked_paths:
            tree = ast.parse(path.read_text(encoding="utf-8"))
            # ADR-079's structured-result amendment names this fixed, content-free
            # reason. Exempt only its exact declaration, never arbitrary output keys.
            reason_nodes = {
                id(node.value)
                for node in tree.body
                if path == checked_paths[0]
                and isinstance(node, ast.Assign)
                and len(node.targets) == 1
                and isinstance(node.targets[0], ast.Name)
                and node.targets[0].id == "MODEL_RESULT_MAX_OUTPUT_TOKENS_REASON"
                and isinstance(node.value, ast.Constant)
                and node.value.value == "model_result_max_output_tokens"
            }
            literal_values = tuple(
                node.value
                for node in ast.walk(tree)
                if isinstance(node, ast.Constant)
                and isinstance(node.value, str)
                and id(node) not in reason_nodes
            )
            for term in forbidden_terms:
                if any(term in literal_value for literal_value in literal_values):
                    offenders.append(f"{path.relative_to(PACKAGE_ROOT)} contains {term}")

        self.assertEqual(offenders, [])
