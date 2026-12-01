"""Focused assertions for the canonical release acceptance-procedure registry."""

from __future__ import annotations

import copy
import json
import unittest

from tools.compatibility import compatibility_lock as compatibility_tool
from tools.compatibility.compatibility_lock import (
    ACCEPTANCE_PROCEDURES_SOURCE_PATH,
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

ACCEPTANCE_PROCEDURES_PATH = compatibility_tool.REPOSITORY_ROOT / ACCEPTANCE_PROCEDURES_SOURCE_PATH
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
    "memory_test_suite",
    "memory_revectorization_live",
    "ollama_embedding_source_live",
    "ollama_embedding_target_live",
    "ollama_inference_live",
    "ollama_provider_test_suite",
    "openai_provider_test_suite",
    "plugin_boundaries",
    "restart_no_resumption_matrix",
    "sensitive_content_scan",
    "sqlite_integrity_foreign_keys",
    "web_shell_presenter_contract",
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
        "--openai-provider-repository {openai_provider_repository} "
        "--ollama-provider-repository {ollama_provider_repository} "
        "--dependency-wheelhouse {dependency_wheelhouse} "
        "--artifact-dir {artifact_directory}"
    ),
    "macos_computer_test_suite": (
        "{runtime_python} -I -S -B {release_tool} "
        "macos-computer-tests --runtime-pin {runtime_pin} "
        "--dependency-wheelhouse {dependency_wheelhouse} "
        "--artifact-dir {artifact_directory}"
    ),
    "memory_test_suite": "{installed_python} -I -B scripts/verify.py --installed-core",
    "plugin_boundaries": (
        "{installed_python} -I -S -B tools/core_release/release.py "
        "plugin-boundary-tests --runtime-pin {runtime_pin} "
        "--public-text-link-filter-repository "
        "{public_text_link_filter_repository} "
        "--spatial-local-lexical-repository "
        "{spatial_local_lexical_repository}"
    ),
}
PROVIDER_SUITE_ROLES = {
    "ollama_provider_test_suite": "ollama_provider",
    "openai_provider_test_suite": "openai_provider",
}
PROVIDER_SUITE_TEMPLATE = "{installed_python} -I -B scripts/verify.py --installed-core"
ZERO_SKIP_CONTROL_TEMPLATES = {
    "cli_control_matrix": (
        "{installed_python} -I -B tools/core_release/release_zero_skip_unittest.py "
        "--expected-tests 15 "
        "tests.system.agents.runs.local_access.test_sequential_cli_controls "
        "tests.system.agents.runs.local_access.test_sequential_cli_approval "
        "tests.system.agents.runs.response_construction.test_cli_runtime."
        "SequentialResponseConstructionCliRealRuntimeTests."
        "test_public_forkpty_provider_stage_transforms_before_one_stdout_result "
        "tests.system.construction_flows.test_cli_exact_subject_construction"
    ),
    "http_control_matrix": (
        "{installed_python} -I -B tools/core_release/release_zero_skip_unittest.py "
        "--expected-tests 14 "
        "tests.system.agents.runs.runtime.test_http_live_inspection "
        "tests.integration.agents.runs.sequential.http.test_routes "
        "tests.system.agents.runs.response_construction.test_public_http_runtime."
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
    test.assertEqual(len(direct_generic), 38)
    for procedure in direct_generic.values():
        test.assertIs(type(procedure["timeout_seconds"]), int)
        test.assertIn(" -B ", procedure["command_template"])
    test.assertEqual(
        procedures["adr_corpus"]["command_template"],
        "{runtime_python} -B -m unittest "
        "tests.architecture.repository.test_accepted_runtime_contract_adrs "
        "tests.architecture.repository.test_accepted_construction_operator_adr -v",
    )
    test.assertEqual(
        procedures["core_non_live_test_suite"]["command_template"],
        "{runtime_python} -I -S -B tools/core_release/release.py non-live-tests "
        "--runtime-pin {runtime_pin} "
        "--dependency-wheelhouse {dependency_wheelhouse} "
        "--artifact-dir {artifact_directory} --scope first-stable-blocking",
    )
    test.assertEqual(
        procedures["core_non_live_test_suite"]["procedure_id"],
        "branespace.release.gate.core_non_live_test_suite.v2",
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
        if "tools/core_release/release.py" in procedure["command_template"]
        or "{release_tool}" in procedure["command_template"]
        or "tools/four_role_acceptance_support/four_role_acceptance.py"
        in procedure["command_template"]
    }
    test.assertEqual(len(qualified_templates), 19)
    for template in qualified_templates.values():
        test.assertIn(" -I -S -B ", template)
        test.assertNotIn("{runtime_python} -B tools/core_release/release.py", template)
        test.assertNotIn(
            "{installed_python} -B {core_runtime}/tools/four_role_acceptance_support/four_role_acceptance.py",
            template,
        )
    web_shell = procedures["web_shell_presenter_contract"]
    test.assertEqual(
        web_shell["procedure_id"], "branespace.release.gate.web_shell_presenter_contract.v2"
    )
    test.assertEqual(web_shell["details_kind"], "web_shell")
    test.assertEqual(web_shell["evidence_source"], "direct")
    test.assertEqual(web_shell["working_directory_role"], "core_runtime")
    test.assertEqual(web_shell["timeout_seconds"], 4800)
    test.assertIn("--diagnostic-dir {diagnostic_directory}", web_shell["command_template"])
    test.assertIn("--result {web_shell_result}", web_shell["command_template"])
    dependency_templates = {
        gate_id: procedure["command_template"]
        for gate_id, procedure in procedures.items()
        if "{dependency_wheelhouse}" in procedure["command_template"]
        or procedure["command_template"].startswith("{installed_python} ")
    }
    test.assertEqual(set(dependency_templates), DEPENDENCY_WHEELHOUSE_GATES)
    for gate_id in FOUR_ROLE_GATES:
        test.assertIn(
            "--ollama-provider-repo {ollama_provider_repository} "
            "--public-text-link-filter-repo {public_text_link_filter_repository}",
            procedures[gate_id]["command_template"],
        )
        test.assertIn(
            "--python {installed_python} --dependency-wheelhouse "
            "{dependency_wheelhouse} --evidence-dir {evidence_directory}",
            procedures[gate_id]["command_template"],
        )
        test.assertNotIn("openai", procedures[gate_id]["command_template"].lower())
    test.assertEqual(
        procedures["architecture_contracts"]["command_template"],
        "{runtime_python} -B tools/repository/architecture_guard.py --check",
    )
    for gate_id, expected_template in EXTERNAL_SUITE_TEMPLATES.items():
        test.assertEqual(
            procedures[gate_id]["command_template"],
            expected_template,
        )
    agentic_assertion = procedures["agentic_engine_test_suite"]["required_assertion"]
    test.assertIn("frozen 251-test Core-source profile", agentic_assertion)
    test.assertIn("frozen 28-test profile", agentic_assertion)
    test.assertIn("exact four-manifest Core contract catalog", agentic_assertion)
    test.assertIn("private exact materializations", agentic_assertion)
    test.assertIn("Context Compaction, OpenAI and Ollama", agentic_assertion)
    test.assertIn("exact release runtime commit", agentic_assertion)
    test.assertIn("isolated workers using the matching installed Core artifact", agentic_assertion)
    macos_assertion = procedures["macos_computer_test_suite"]["required_assertion"]
    test.assertIn("repository-owned verifier", macos_assertion)
    test.assertIn("frozen 111-test source profile", macos_assertion)
    test.assertIn("exactly seven historical Debian skips", macos_assertion)
    test.assertIn("24 native tests", macos_assertion)
    test.assertIn("two installed-Core integration tests with zero skips", macos_assertion)
    test.assertIn("exact one-manifest computer-resource contract catalog", macos_assertion)
    memory_assertion = procedures["memory_test_suite"]["required_assertion"]
    test.assertIn("frozen 68-test profile", memory_assertion)
    test.assertIn("Core source discovery suppressed", memory_assertion)
    plugin_assertion = procedures["plugin_boundaries"]["required_assertion"]
    test.assertIn("public-text link-filter's 15-test installed-Core verifier", plugin_assertion)
    test.assertIn(
        "spatial local-lexical provider's 27-test installed-Core verifier", plugin_assertion
    )
    test.assertIn("original Core and both external project pins", plugin_assertion)
    test.assertIn("each private materialized execution checkout", plugin_assertion)
    test.assertIn("90 + 225 + 225 + 60", plugin_assertion)
    test.assertIn("no synthetic catalog", plugin_assertion)
    test.assertNotIn(
        "plugin_boundaries",
        compatibility_tool.REPOSITORY_VERIFIER_GATES,
    )
    for gate_id, working_directory_role in PROVIDER_SUITE_ROLES.items():
        procedure = procedures[gate_id]
        provider_name = "Ollama" if gate_id.startswith("ollama") else "OpenAI"
        test.assertEqual(
            procedure,
            {
                "command_template": PROVIDER_SUITE_TEMPLATE,
                "details_kind": "generic",
                "evidence_source": "direct",
                "procedure_id": f"branespace.release.gate.{gate_id}.v1",
                "required_assertion": (
                    f"The exact {provider_name} provider-owned verifier passes against the "
                    "fresh noneditable R-bound Core artifact with its frozen test count, "
                    "no skips, Ruff lint and format checks, a clean checkout, and Core "
                    "source-tree discovery suppressed."
                ),
                "timeout_seconds": 1800,
                "working_directory_role": working_directory_role,
            },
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
    test.assertIn(
        "--ollama-provider-repository {ollama_provider_repository} "
        "--openai-provider-repository {openai_provider_repository} "
        "--public-text-link-filter-repository {public_text_link_filter_repository}",
        procedures["pre_closeout_clean_source_worktrees"]["command_template"],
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
        ("ollama_provider_test_suite", "-I -B", "-B"),
        ("openai_provider_test_suite", "-I -B", "-I -S -B"),
        ("memory_test_suite", "-I -B", "-B"),
        ("plugin_boundaries", "-I -S -B", "-I -B"),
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
        (
            "openai_provider_test_suite",
            "{installed_python} -I -B",
            "{runtime_python} -B",
            "repository verifier acceptance procedure",
        ),
        (
            "agentic_engine_test_suite",
            " --openai-provider-repository {openai_provider_repository}",
            "",
            "Agentic Engine",
        ),
        (
            "plugin_boundaries",
            " --spatial-local-lexical-repository {spatial_local_lexical_repository}",
            "",
            "plugin-boundary",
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
