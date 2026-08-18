"""Focused assertions for the canonical release acceptance-procedure registry."""

from __future__ import annotations

import copy
import json
import unittest

from tools import compatibility_lock as compatibility_tool
from tools.compatibility_lock import (
    ACCEPTANCE_PROCEDURES_BUNDLE_PATH,
    CompatibilityLockError,
    canonical_json_bytes,
    load_acceptance_procedures,
)
from tools.release_gate_runner.coordinates import MAX_DIRECT_GATE_TIMEOUT_SECONDS
from tools.release_support.non_live import (
    AGGREGATE_ENVELOPE_SECONDS,
    EXTENDED_PHASE_TIMEOUT_SECONDS,
    FAST_PHASE_TIMEOUT_SECONDS,
    INVENTORY_PHASE_TIMEOUT_SECONDS,
)

ACCEPTANCE_PROCEDURES_PATH = compatibility_tool.REPOSITORY_ROOT / ACCEPTANCE_PROCEDURES_BUNDLE_PATH
DEPENDENCY_WHEELHOUSE_GATES = {
    "agentic_engine_test_suite",
    "artifact_install_smoke",
    "cli_control_matrix",
    "cli_sigint",
    "computer_t1_process_crash",
    "computer_two_run_contention",
    "core_artifact_build",
    "core_non_live_test_suite",
    "external_clean_pins",
    "four_role_cli_live",
    "four_role_http_live",
    "http_control_matrix",
    "installed_loopback_server_smoke",
    "macos_computer_test_suite",
    "metadata_only_fresh_process",
    "memory_revectorization_live",
    "ollama_embedding_source_live",
    "ollama_embedding_target_live",
    "ollama_inference_live",
    "restart_no_resumption_matrix",
    "sensitive_content_scan",
    "sqlite_integrity_foreign_keys",
}
FOUR_ROLE_GATES = (
    "external_clean_pins",
    "four_role_cli_live",
    "four_role_http_live",
    "memory_revectorization_live",
    "ollama_embedding_source_live",
    "ollama_embedding_target_live",
    "ollama_inference_live",
    "sensitive_content_scan",
    "sqlite_integrity_foreign_keys",
)
EXTERNAL_SUITE_TEMPLATES = {
    "agentic_engine_test_suite": (
        "{runtime_python} -I -S -B {release_tool} "
        "agentic-engine-tests --runtime-pin {runtime_pin} "
        "--dependency-wheelhouse {dependency_wheelhouse} "
        "--artifact-dir {artifact_directory}"
    ),
    "macos_computer_test_suite": (
        "{runtime_python} -I -S -B {release_tool} "
        "macos-computer-tests --runtime-pin {runtime_pin} "
        "--dependency-wheelhouse {dependency_wheelhouse} "
        "--artifact-dir {artifact_directory}"
    ),
    "memory_test_suite": "{external_python} -B -m unittest discover -s tests -v",
}
ZERO_SKIP_CONTROL_TEMPLATES = {
    "cli_control_matrix": (
        "{installed_python} -I -B tools/release_zero_skip_unittest.py "
        "--expected-tests 14 "
        "tests.system.agents.runs.test_cli_sequential_agent_run_controls "
        "tests.system.agents.runs.test_cli_sequential_agent_run_approval "
        "tests.system.agents.runs.test_cli_sequential_response_construction_runtime."
        "SequentialResponseConstructionCliRealRuntimeTests."
        "test_public_forkpty_provider_stage_transforms_before_one_stdout_result"
    ),
    "http_control_matrix": (
        "{installed_python} -I -B tools/release_zero_skip_unittest.py "
        "--expected-tests 12 "
        "tests.system.agents.runs.test_sequential_http_live_inspection_runtime "
        "tests.integration.agents.runs.test_sequential_http_routes "
        "tests.system.agents.runs.test_sequential_response_construction_public_http_runtime."
        "SequentialResponseConstructionPublicHttpRuntimeTests."
        "test_prepare_approve_start_duplicate_and_restart_are_real_http"
    ),
}


def assert_acceptance_procedure_registry(test: unittest.TestCase) -> None:
    registry = load_acceptance_procedures(ACCEPTANCE_PROCEDURES_PATH)
    procedures = registry["procedures"]

    test.assertEqual(set(procedures), set(compatibility_tool.acceptance_gate_names()))
    test.assertEqual(
        ACCEPTANCE_PROCEDURES_PATH.read_bytes(),
        canonical_json_bytes(registry),
    )
    direct_generic = {
        gate_id: procedure
        for gate_id, procedure in procedures.items()
        if procedure["evidence_source"] == "direct" and procedure["details_kind"] == "generic"
    }
    test.assertEqual(len(direct_generic), 37)
    for procedure in direct_generic.values():
        test.assertIs(type(procedure["timeout_seconds"]), int)
        test.assertIn(" -B ", procedure["command_template"])
    test.assertEqual(
        procedures["core_non_live_test_suite"]["command_template"],
        "{runtime_python} -I -S -B tools/release.py non-live-tests "
        "--runtime-pin {runtime_pin} "
        "--dependency-wheelhouse {dependency_wheelhouse} "
        "--artifact-dir {artifact_directory}",
    )
    core_non_live_timeout = procedures["core_non_live_test_suite"]["timeout_seconds"]
    test.assertEqual(
        core_non_live_timeout,
        INVENTORY_PHASE_TIMEOUT_SECONDS
        + FAST_PHASE_TIMEOUT_SECONDS
        + EXTENDED_PHASE_TIMEOUT_SECONDS
        + AGGREGATE_ENVELOPE_SECONDS,
    )
    test.assertEqual(core_non_live_timeout, MAX_DIRECT_GATE_TIMEOUT_SECONDS)
    qualified_templates = {
        gate_id: procedure["command_template"]
        for gate_id, procedure in procedures.items()
        if "tools/release.py" in procedure["command_template"]
        or "{release_tool}" in procedure["command_template"]
        or "tools/four_role_acceptance.py" in procedure["command_template"]
    }
    test.assertEqual(len(qualified_templates), 17)
    for template in qualified_templates.values():
        test.assertIn(" -I -S -B ", template)
        test.assertNotIn("{runtime_python} -B tools/release.py", template)
        test.assertNotIn(
            "{installed_python} -B {core_runtime}/tools/four_role_acceptance.py",
            template,
        )
    dependency_templates = {
        gate_id: procedure["command_template"]
        for gate_id, procedure in procedures.items()
        if "{dependency_wheelhouse}" in procedure["command_template"]
        or procedure["command_template"].startswith("{installed_python} -B ")
        or procedure["command_template"].startswith("{installed_python} -I -B ")
    }
    test.assertEqual(set(dependency_templates), DEPENDENCY_WHEELHOUSE_GATES)
    for gate_id in FOUR_ROLE_GATES:
        test.assertIn(
            "--python {installed_python} --dependency-wheelhouse "
            "{dependency_wheelhouse} --evidence-dir {evidence_directory}",
            procedures[gate_id]["command_template"],
        )
    test.assertEqual(
        procedures["architecture_contracts"]["command_template"],
        "{runtime_python} -B tools/architecture_guard.py --check",
    )
    for gate_id, expected_template in EXTERNAL_SUITE_TEMPLATES.items():
        test.assertEqual(
            procedures[gate_id]["command_template"],
            expected_template,
        )
    for gate_id, expected_template in ZERO_SKIP_CONTROL_TEMPLATES.items():
        test.assertEqual(procedures[gate_id]["command_template"], expected_template)
        test.assertIn(" -I -B ", expected_template)
        test.assertNotIn(" -S ", expected_template)
    test.assertNotIn(" -I -S ", procedures["architecture_contracts"]["command_template"])
    test.assertIn("--no-cache", procedures["ruff_lint"]["command_template"])
    test.assertIn("--no-cache", procedures["ruff_format"]["command_template"])
    test.assertEqual(
        procedures["pre_closeout_clean_source_worktrees"]["evidence_source"],
        "direct",
    )
    test.assertEqual(
        sum(
            procedure["evidence_source"] == "four_role_derived" for procedure in procedures.values()
        ),
        7,
    )


def assert_qualified_python_flag_mutations_fail(test: unittest.TestCase) -> None:
    registry = json.loads(ACCEPTANCE_PROCEDURES_PATH.read_bytes())
    mutations = (
        ("core_release_validation", "-I -S -B", "-B"),
        ("four_role_cli_live", "-I -S -B", "-I -B"),
        ("cli_control_matrix", "-I -B", "-B"),
        ("http_control_matrix", "-I -B", "-I -S -B"),
    )

    for gate_id, expected, replacement in mutations:
        with test.subTest(gate_id=gate_id):
            mutated = copy.deepcopy(registry)
            procedure = mutated["procedures"][gate_id]
            procedure["command_template"] = procedure["command_template"].replace(
                expected, replacement, 1
            )
            with test.assertRaises(CompatibilityLockError):
                compatibility_tool.validate_acceptance_procedures_bytes(
                    canonical_json_bytes(mutated)
                )


def assert_dependency_wheelhouse_mutations_fail(test: unittest.TestCase) -> None:
    registry = json.loads(ACCEPTANCE_PROCEDURES_PATH.read_bytes())
    mutations = (
        (
            "core_non_live_test_suite",
            " --dependency-wheelhouse {dependency_wheelhouse}",
            "",
            "wheelhouse",
        ),
        (
            "four_role_cli_live",
            " --dependency-wheelhouse {dependency_wheelhouse}",
            "",
            "wheelhouse",
        ),
        (
            "architecture_contracts",
            " --check",
            " --check --dependency-wheelhouse {dependency_wheelhouse}",
            "wheelhouse",
        ),
        (
            "artifact_install_smoke",
            "--dependency-wheelhouse {dependency_wheelhouse}",
            "--dependency-wheelhouse {runtime_pin}",
            "wheelhouse",
        ),
        (
            "cli_control_matrix",
            "{installed_python}",
            "{runtime_python}",
            "installed-Core",
        ),
    )

    for gate_id, expected, replacement, diagnostic in mutations:
        with test.subTest(gate_id=gate_id):
            mutated = copy.deepcopy(registry)
            procedure = mutated["procedures"][gate_id]
            procedure["command_template"] = procedure["command_template"].replace(
                expected, replacement, 1
            )
            with test.assertRaisesRegex(CompatibilityLockError, diagnostic):
                compatibility_tool.validate_acceptance_procedures_bytes(
                    canonical_json_bytes(mutated)
                )
