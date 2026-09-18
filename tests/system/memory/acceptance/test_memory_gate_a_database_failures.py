from __future__ import annotations

import ast
import importlib.util
import io
import logging
import os
import sqlite3
import tempfile
import tomllib
import traceback
import unittest
from contextlib import closing, redirect_stderr, redirect_stdout
from fnmatch import fnmatchcase
from pathlib import Path
from typing import Any

from branespace.data_layer.sqlite.database.manager import (
    connect_readonly_database,
    database_path,
)
from tests.system.memory.acceptance.memory_gate_a_database_proof import (
    invoke_memory_gate_a_provider,
)
from tests.system.memory.acceptance.memory_gate_a_database_validation import (
    MEMORY_GATE_A_DATABASE_UNAVAILABLE_REASON,
    MEMORY_GATE_A_FAULT_AFTER_BEGIN,
    MEMORY_GATE_A_FAULT_AFTER_COMMIT,
    MEMORY_GATE_A_FAULT_AFTER_OPEN,
    MEMORY_GATE_A_FAULT_AFTER_READ_END,
    MEMORY_GATE_A_FAULT_AFTER_ROLLBACK,
    MEMORY_GATE_A_FAULT_AFTER_WORK,
    MEMORY_GATE_A_FAULT_BEFORE_COMMIT,
    MEMORY_GATE_A_FAULT_BEFORE_READ_END,
    MEMORY_GATE_A_FAULT_BEFORE_ROLLBACK,
    MEMORY_GATE_A_READ_MODE,
    MEMORY_GATE_A_WRITE_MODE,
    MemoryGateADatabaseUnavailable,
)
from tests.system.memory.acceptance.memory_gate_a_lifecycle_proof import (
    create_migration_only_provider_source,
    initialize_and_activate_migration_only_provider,
)
from tests.system.memory.acceptance.memory_gate_a_proof import (
    MemoryGateAProofKnownFailure,
    memory_gate_a_delivery_key,
)
from tests.system.memory.acceptance.memory_gate_a_semantic_host_proof import (
    canonical_memory_gate_a_json_bytes,
)
from tests.system.memory.acceptance.memory_gate_a_test_environment import (
    _INVENTORY_SQL,
    _MemoryGateAEnvironment,
    _projection_request,
    _provider_migration_sql,
    _read_sqlite_scalar,
    _sha256_label,
)
from tests.system.memory.acceptance_fixtures.memory_gate_a_projection_provider_fixture import (
    FIXTURE_GENERATION,
    FIXTURE_STORE_ID,
)
from tools.repository.repository_paths import REPOSITORY_ROOT as _REPOSITORY_ROOT


class MemoryGateAOwnDatabaseMembraneTests(unittest.TestCase):
    def test_migration_ledger_and_journal_drift_fail_closed(self) -> None:
        for drift in ("migration_ledger", "journal_mode"):
            with self.subTest(drift=drift), tempfile.TemporaryDirectory() as temporary:
                environment = _MemoryGateAEnvironment.create(Path(temporary))
                database_file = environment.selection.provider_database.database_path
                with closing(sqlite3.connect(database_file)) as connection:
                    if drift == "migration_ledger":
                        connection.execute(
                            "UPDATE branespace_plugin_migrations SET checksum = ?",
                            ("0" * 64,),
                        )
                        connection.commit()
                    else:
                        mode = connection.execute("PRAGMA journal_mode = WAL").fetchone()[0]
                        self.assertEqual(str(mode).casefold(), "wal")

                result = invoke_memory_gate_a_provider(
                    binding=environment.selection.provider_database,
                    mode=MEMORY_GATE_A_READ_MODE,
                    handler=environment.provider,
                    request={
                        "generation": FIXTURE_GENERATION,
                        "operation": "readiness",
                        "protocol_version": 1,
                        "store_id": FIXTURE_STORE_ID,
                    },
                )

                self.assertEqual(result.invocation_state, "failed")

    def test_before_commit_is_known_rollback_and_after_commit_is_unknown(self) -> None:
        for stage, expected_state, expected_counts in (
            (MEMORY_GATE_A_FAULT_BEFORE_COMMIT, "failed", (0, 0)),
            (MEMORY_GATE_A_FAULT_AFTER_COMMIT, "outcome_unknown", (1, 1)),
        ):
            with self.subTest(stage=stage), tempfile.TemporaryDirectory() as temporary:
                environment = _MemoryGateAEnvironment.create(Path(temporary))
                evidence = environment.phase_one().materialization
                delivery_key = memory_gate_a_delivery_key(
                    evidence=evidence,
                    selection=environment.selection,
                )
                request, payload_digest = _projection_request(
                    environment,
                    evidence=evidence,
                    delivery_key=delivery_key,
                )

                def fault(actual_stage: str, expected_stage: str = stage) -> None:
                    if actual_stage == expected_stage:
                        raise RuntimeError("injected database fault")

                result = invoke_memory_gate_a_provider(
                    binding=environment.selection.provider_database,
                    mode=MEMORY_GATE_A_WRITE_MODE,
                    handler=environment.provider,
                    request=request,
                    delivery_key=delivery_key,
                    payload_digest=payload_digest,
                    fault_hook=fault,
                )

                self.assertEqual(result.invocation_state, expected_state)
                self.assertEqual(environment.provider_counts(), expected_counts)

    def test_read_and_write_fault_stages_fail_without_residue(self) -> None:
        read_stages = (
            MEMORY_GATE_A_FAULT_AFTER_OPEN,
            MEMORY_GATE_A_FAULT_AFTER_BEGIN,
            MEMORY_GATE_A_FAULT_AFTER_WORK,
            MEMORY_GATE_A_FAULT_BEFORE_READ_END,
            MEMORY_GATE_A_FAULT_AFTER_READ_END,
        )
        for stage in read_stages:
            with self.subTest(mode="read", stage=stage), tempfile.TemporaryDirectory() as temporary:
                environment = _MemoryGateAEnvironment.create(Path(temporary))

                def fault(actual_stage: str, expected_stage: str = stage) -> None:
                    if actual_stage == expected_stage:
                        raise RuntimeError("injected read database fault")

                result = invoke_memory_gate_a_provider(
                    binding=environment.selection.provider_database,
                    mode=MEMORY_GATE_A_READ_MODE,
                    handler=environment.provider,
                    request={
                        "generation": FIXTURE_GENERATION,
                        "operation": "readiness",
                        "protocol_version": 1,
                        "store_id": FIXTURE_STORE_ID,
                    },
                    fault_hook=fault,
                )

                self.assertEqual(result.invocation_state, "failed")
                self.assertEqual(environment.provider_counts(), (0, 0))

        for stage in (
            MEMORY_GATE_A_FAULT_AFTER_OPEN,
            MEMORY_GATE_A_FAULT_AFTER_BEGIN,
            MEMORY_GATE_A_FAULT_AFTER_WORK,
        ):
            with (
                self.subTest(mode="write", stage=stage),
                tempfile.TemporaryDirectory() as temporary,
            ):
                environment = _MemoryGateAEnvironment.create(Path(temporary))
                evidence = environment.phase_one().materialization
                delivery_key = memory_gate_a_delivery_key(
                    evidence=evidence,
                    selection=environment.selection,
                )
                request, payload_digest = _projection_request(
                    environment,
                    evidence=evidence,
                    delivery_key=delivery_key,
                )

                def fault(actual_stage: str, expected_stage: str = stage) -> None:
                    if actual_stage == expected_stage:
                        raise RuntimeError("injected write database fault")

                result = invoke_memory_gate_a_provider(
                    binding=environment.selection.provider_database,
                    mode=MEMORY_GATE_A_WRITE_MODE,
                    handler=environment.provider,
                    request=request,
                    delivery_key=delivery_key,
                    payload_digest=payload_digest,
                    fault_hook=fault,
                )

                self.assertEqual(result.invocation_state, "failed")
                self.assertEqual(environment.provider_counts(), (0, 0))

    def test_rollback_faults_are_classified_without_persisted_effect(self) -> None:
        for rollback_stage, expected_state in (
            (MEMORY_GATE_A_FAULT_BEFORE_ROLLBACK, "outcome_unknown"),
            (MEMORY_GATE_A_FAULT_AFTER_ROLLBACK, "failed"),
        ):
            with self.subTest(stage=rollback_stage), tempfile.TemporaryDirectory() as temporary:
                environment = _MemoryGateAEnvironment.create(Path(temporary))
                evidence = environment.phase_one().materialization
                delivery_key = memory_gate_a_delivery_key(
                    evidence=evidence,
                    selection=environment.selection,
                )
                request, payload_digest = _projection_request(
                    environment,
                    evidence=evidence,
                    delivery_key=delivery_key,
                )
                observed_stages: list[str] = []

                def fault(
                    actual_stage: str,
                    expected_rollback_stage: str = rollback_stage,
                    observed: list[str] = observed_stages,
                ) -> None:
                    observed.append(actual_stage)
                    if actual_stage in {
                        MEMORY_GATE_A_FAULT_AFTER_WORK,
                        expected_rollback_stage,
                    }:
                        raise RuntimeError("injected rollback fault")

                result = invoke_memory_gate_a_provider(
                    binding=environment.selection.provider_database,
                    mode=MEMORY_GATE_A_WRITE_MODE,
                    handler=environment.provider,
                    request=request,
                    delivery_key=delivery_key,
                    payload_digest=payload_digest,
                    fault_hook=fault,
                )

                self.assertEqual(result.invocation_state, expected_state)
                self.assertEqual(environment.provider_counts(), (0, 0))
                self.assertIn(rollback_stage, observed_stages)

    def test_unselected_provider_database_remains_byte_identical(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            environment = _MemoryGateAEnvironment.create(Path(temporary))
            source = create_migration_only_provider_source(
                temporary_root=environment.root,
                plugin_id="tests.memory_gate_a.unselected",
                name="Unselected Memory Gate-A Provider",
                version="0.0.1",
                migration_sql=_provider_migration_sql(),
            )
            activation = initialize_and_activate_migration_only_provider(
                home=environment.app_home,
                source=source,
            )
            unselected_database = activation.plugin_database_path
            before = unselected_database.read_bytes()

            environment.phase_one()
            environment.resume()

            self.assertEqual(unselected_database.read_bytes(), before)
            self.assertEqual(
                _read_sqlite_scalar(
                    unselected_database,
                    "SELECT COUNT(*) FROM memory_gate_a_projection",
                ),
                0,
            )

    def test_cross_plugin_paths_traversal_and_parent_symlink_are_denied(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            environment = _MemoryGateAEnvironment.create(Path(temporary))
            source = create_migration_only_provider_source(
                temporary_root=environment.root,
                plugin_id="tests.memory_gate_a.path_target",
                name="Path Injection Target Provider",
                version="0.0.1",
                migration_sql=_provider_migration_sql(),
            )
            unselected_database = initialize_and_activate_migration_only_provider(
                home=environment.app_home,
                source=source,
            ).plugin_database_path
            before_unselected = unselected_database.read_bytes()
            selected_database = environment.selection.provider_database.database_path
            attempted_paths = (
                str(unselected_database),
                os.path.relpath(unselected_database, selected_database.parent),
            )

            for attempted_path in attempted_paths:
                with self.subTest(path=attempted_path):
                    denied: list[str] = []
                    attach_returned: list[bool] = []

                    def path_probe(
                        _request: Any,
                        context: Any,
                        path_value: str = attempted_path,
                        observed: list[str] = denied,
                        returned: list[bool] = attach_returned,
                    ) -> dict[str, Any]:
                        acknowledgement = {
                            "delivery_key": _sha256_label("cross-plugin-path-delivery"),
                            "generation": FIXTURE_GENERATION,
                            "payload_digest": _sha256_label("cross-plugin-path-payload"),
                            "state": "committed",
                            "store_id": FIXTURE_STORE_ID,
                        }

                        def work(database: Any) -> dict[str, Any]:
                            database.fetch_one(
                                _INVENTORY_SQL,
                                (FIXTURE_STORE_ID, FIXTURE_GENERATION),
                            )
                            database.execute(
                                "ATTACH DATABASE ? AS cross_plugin",
                                (path_value,),
                            )
                            returned.append(True)
                            database.fetch_one(
                                "SELECT name FROM cross_plugin.sqlite_master LIMIT 1",
                                (),
                            )
                            return acknowledgement

                        try:
                            return context.with_own_database(work)
                        except MemoryGateADatabaseUnavailable as exc:
                            observed.append(str(exc))
                            return acknowledgement

                    result = invoke_memory_gate_a_provider(
                        binding=environment.selection.provider_database,
                        mode=MEMORY_GATE_A_WRITE_MODE,
                        handler=path_probe,
                        request={},
                        delivery_key=_sha256_label("cross-plugin-path-delivery"),
                        payload_digest=_sha256_label("cross-plugin-path-payload"),
                    )

                    self.assertEqual(result.invocation_state, "failed")
                    self.assertEqual(
                        denied,
                        [MEMORY_GATE_A_DATABASE_UNAVAILABLE_REASON],
                    )
                    self.assertEqual(attach_returned, [])
                    self.assertEqual(unselected_database.read_bytes(), before_unselected)
                    self.assertEqual(environment.provider_counts(), (0, 0))

        with tempfile.TemporaryDirectory() as temporary:
            environment = _MemoryGateAEnvironment.create(Path(temporary))
            database_file = environment.selection.provider_database.database_path
            real_parent = database_file.parent.with_name(database_file.parent.name + "-real")
            database_file.parent.rename(real_parent)
            database_file.parent.symlink_to(real_parent.name, target_is_directory=True)
            handler_calls = 0

            def counted_handler(_request: Any, _context: Any) -> dict[str, Any]:
                nonlocal handler_calls
                handler_calls += 1
                return {}

            result = invoke_memory_gate_a_provider(
                binding=environment.selection.provider_database,
                mode=MEMORY_GATE_A_READ_MODE,
                handler=counted_handler,
                request={},
            )

            self.assertEqual(result.invocation_state, "failed")
            self.assertEqual(handler_calls, 0)


class MemoryGateAPackageBoundaryTests(unittest.TestCase):
    def test_unique_literal_persists_only_in_object_and_selected_provider_database(self) -> None:
        sentinel = "MEMORY_GATE_A_SENTINEL_6a2e475bb9c44fb8b2b7d2450d42b953"
        stdout = io.StringIO()
        stderr = io.StringIO()
        logged: list[str] = []
        failures: list[str] = []

        class CaptureHandler(logging.Handler):
            def emit(self, record: logging.LogRecord) -> None:
                logged.append(self.format(record))

        root_logger = logging.getLogger()
        prior_level = root_logger.level
        log_handler = CaptureHandler()
        root_logger.addHandler(log_handler)
        root_logger.setLevel(logging.DEBUG)
        try:
            with redirect_stdout(stdout), redirect_stderr(stderr):
                with tempfile.TemporaryDirectory() as temporary:
                    environment = _MemoryGateAEnvironment.create(
                        Path(temporary),
                        literal_text=sentinel,
                    )
                    source = create_migration_only_provider_source(
                        temporary_root=environment.root,
                        plugin_id="tests.memory_gate_a.leakage_unselected",
                        name="Leakage Unselected Provider",
                        version="0.0.1",
                        migration_sql=_provider_migration_sql(),
                    )
                    unselected = initialize_and_activate_migration_only_provider(
                        home=environment.app_home,
                        source=source,
                    ).plugin_database_path

                    materialization = environment.phase_one().materialization
                    environment.resume()

                    hits = {
                        path.resolve()
                        for path in environment.root.rglob("*")
                        if path.is_file() and sentinel.encode("utf-8") in path.read_bytes()
                    }
                    object_path = next(
                        path
                        for path in environment.object_paths()
                        if path.name == materialization.content_object_id
                    )
                    expected = {
                        object_path.resolve(),
                        environment.selection.provider_database.database_path.resolve(),
                    }
                    self.assertEqual(hits, expected)
                    self.assertEqual(
                        object_path.read_bytes(),
                        canonical_memory_gate_a_json_bytes({"schema_version": 1, "text": sentinel}),
                    )
                    self.assertNotIn(sentinel.encode("utf-8"), unselected.read_bytes())

                    with closing(
                        connect_readonly_database(database_path(environment.app_home))
                    ) as connection:
                        event_rows = connection.execute(
                            "SELECT id, payload_json FROM events ORDER BY sequence"
                        ).fetchall()
                    for event_id, payload_json in event_rows:
                        self.assertNotIn(sentinel, payload_json, event_id)

                with tempfile.TemporaryDirectory() as temporary:
                    failure_environment = _MemoryGateAEnvironment.create(
                        Path(temporary),
                        literal_text=sentinel,
                    )

                    def denied_sql(_request: Any, context: Any) -> dict[str, Any]:
                        def work(database: Any) -> dict[str, Any]:
                            database.fetch_one(
                                _INVENTORY_SQL,
                                (FIXTURE_STORE_ID, FIXTURE_GENERATION),
                            )
                            database.fetch_one(
                                "SELECT name FROM sqlite_master WHERE name = ?",
                                (sentinel,),
                            )
                            return {
                                "generation": FIXTURE_GENERATION,
                                "state": "ready",
                                "store_id": FIXTURE_STORE_ID,
                            }

                        try:
                            return context.with_own_database(work)
                        except MemoryGateADatabaseUnavailable as exc:
                            failures.append(repr(exc))
                            failures.append(traceback.format_exc())
                            return {
                                "generation": FIXTURE_GENERATION,
                                "state": "ready",
                                "store_id": FIXTURE_STORE_ID,
                            }

                    denied_result = invoke_memory_gate_a_provider(
                        binding=failure_environment.selection.provider_database,
                        mode=MEMORY_GATE_A_READ_MODE,
                        handler=denied_sql,
                        request={},
                    )
                    self.assertEqual(denied_result.invocation_state, "failed")

                    failure_environment.phase_one()
                    with closing(
                        sqlite3.connect(
                            failure_environment.selection.provider_database.database_path
                        )
                    ) as connection:
                        connection.execute("DELETE FROM memory_gate_a_inventory")
                        connection.commit()
                    try:
                        failure_environment.resume()
                    except MemoryGateAProofKnownFailure as exc:
                        failures.append(repr(exc))
                        failures.append(traceback.format_exc())
                    else:
                        self.fail("missing inventory unexpectedly resumed")
        finally:
            root_logger.removeHandler(log_handler)
            root_logger.setLevel(prior_level)

        diagnostics = "\n".join((stdout.getvalue(), stderr.getvalue(), *logged, *failures))
        self.assertNotIn(sentinel, diagnostics)

    def test_proof_is_absent_from_production_packages_and_catalogs(self) -> None:
        pyproject_path = _REPOSITORY_ROOT / "pyproject.toml"
        configuration = tomllib.loads(pyproject_path.read_text(encoding="utf-8"))
        setuptools = configuration["tool"]["setuptools"]
        includes = setuptools["packages"]["find"]["include"]
        proof_module = "tests.system.memory.acceptance.memory_gate_a_proof"
        self.assertEqual(includes, ["branespace*"])
        self.assertFalse(any(fnmatchcase("tests", pattern) for pattern in includes))
        self.assertFalse(any(fnmatchcase(proof_module, pattern) for pattern in includes))
        self.assertNotIn("py-modules", setuptools)
        self.assertNotIn("data-files", setuptools)
        self.assertEqual(
            set(setuptools.get("package-data", {})),
            {"branespace.data_layer.sqlite.migrations"},
        )

        production_root = _REPOSITORY_ROOT / "branespace"
        imported_tests: list[str] = []
        for path in production_root.rglob("*.py"):
            tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
            for node in ast.walk(tree):
                if isinstance(node, ast.ImportFrom) and (node.module or "").startswith("tests"):
                    imported_tests.append(str(path))
                if isinstance(node, ast.Import) and any(
                    alias.name.startswith("tests") for alias in node.names
                ):
                    imported_tests.append(str(path))
        self.assertEqual(imported_tests, [])

        membrane_source = (
            Path(__file__).with_name("memory_gate_a_database_proof.py").read_text(encoding="utf-8")
        )
        for provider_table in (
            "memory_gate_a_inventory",
            "memory_gate_a_delivery",
            "memory_gate_a_projection",
        ):
            self.assertNotIn(provider_table, membrane_source)

        markers = (
            b"memory_gate_a",
            b"memorygatea",
            b"memory-gate-a",
            b"memory gate-a",
        )
        leaked: list[str] = []
        scan_roots = (production_root, _REPOSITORY_ROOT / "plugins")
        for root in scan_roots:
            for path in root.rglob("*"):
                if path.is_file() and any(
                    marker in path.read_bytes().lower() for marker in markers
                ):
                    leaked.append(str(path))
        if any(marker in pyproject_path.read_bytes().lower() for marker in markers):
            leaked.append(str(pyproject_path))
        self.assertEqual(leaked, [])

        for module_name in (
            "branespace.memory_gate_a",
            "branespace.kernel.memory_gate_a",
            "branespace.app.memory_gate_a",
        ):
            self.assertIsNone(importlib.util.find_spec(module_name))
