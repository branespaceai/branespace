"""Private command-template validation for compatibility-lock procedures."""

from __future__ import annotations

import re
import shlex
from collections.abc import Mapping, Sequence

from tools.compatibility.compatibility_primitives import CompatibilityLockError

_ZERO_SKIP_TEST_SELECTOR_PATTERN = re.compile(r"tests(?:\.[A-Za-z_][A-Za-z0-9_]*)+")
_ZERO_SKIP_RUNNER_TEMPLATE = "tools/core_release/release_zero_skip_unittest.py"
_NON_LIVE_GATE = "branespace.release.gate.core_non_live_test_suite"
_NON_LIVE_TEST_ARGUMENTS = (
    "{runtime_python}",
    "-I",
    "-S",
    "-B",
    "tools/core_release/release.py",
    "non-live-tests",
    "--runtime-pin",
    "{runtime_pin}",
    "--dependency-wheelhouse",
    "{dependency_wheelhouse}",
    "--artifact-dir",
    "{artifact_directory}",
)
_REPOSITORY_VERIFY_ARGUMENTS = (
    "{installed_python}",
    "-I",
    "-B",
    "scripts/verify.py",
    "--installed-core",
)
_AGENTIC_ENGINE_TEST_ARGUMENTS = (
    "{runtime_python}",
    "-I",
    "-S",
    "-B",
    "{release_tool}",
    "agentic-engine-tests",
    "--runtime-pin",
    "{runtime_pin}",
    "--openai-provider-repository",
    "{openai_provider_repository}",
    "--ollama-provider-repository",
    "{ollama_provider_repository}",
    "--dependency-wheelhouse",
    "{dependency_wheelhouse}",
    "--artifact-dir",
    "{artifact_directory}",
)
_PLUGIN_BOUNDARY_TEST_ARGUMENTS = (
    "{installed_python}",
    "-I",
    "-S",
    "-B",
    "tools/core_release/release.py",
    "plugin-boundary-tests",
    "--runtime-pin",
    "{runtime_pin}",
    "--public-text-link-filter-repository",
    "{public_text_link_filter_repository}",
    "--spatial-local-lexical-repository",
    "{spatial_local_lexical_repository}",
)
_WEB_SHELL_ACCEPTANCE_ARGUMENTS = (
    "{runtime_python}",
    "-I",
    "-S",
    "-B",
    "{release_tool}",
    "web-shell-acceptance",
    "--runtime-pin",
    "{runtime_pin}",
    "--compatibility-lock",
    "{compatibility_lock}",
    "--core-wheel",
    "{core_wheel}",
    "--core-artifact-directory",
    "{artifact_directory}",
    "--dependency-wheelhouse",
    "{dependency_wheelhouse}",
    "--shell-archive",
    "{web_shell_archive}",
    "--shell-compatibility",
    "{web_shell_compatibility}",
    "--expected-shell-compatibility-sha256",
    "{expected_web_shell_compatibility_sha256}",
    "--node-executable",
    "{node_executable}",
    "--npm-cli",
    "{npm_cli}",
    "--npm-cache",
    "{npm_cache}",
    "--integration-contract",
    "{web_shell_integration_contract}",
    "--accessibility-review",
    "{accessibility_review}",
    "--accessibility-review-signature",
    "{accessibility_review_signature}",
    "--rollback-record",
    "{rollback_record}",
    "--diagnostic-dir",
    "{diagnostic_directory}",
    "--ollama-provider-repository",
    "{ollama_provider_repository}",
    "--openai-provider-repository",
    "{openai_provider_repository}",
    "--public-text-link-filter-repository",
    "{public_text_link_filter_repository}",
    "--spatial-local-lexical-repository",
    "{spatial_local_lexical_repository}",
    "--agentic-engine-repository",
    "{agentic_engine_repository}",
    "--memory-repository",
    "{memory_repository}",
    "--macos-computer-repository",
    "{macos_computer_repository}",
    "--result",
    "{web_shell_result}",
)


def validate_procedure_command(
    procedure: Mapping[str, object], *, release_version: str | None = None
) -> None:
    """Require one shell-free command with the authority-specific Python prefix."""

    command = str(procedure["command_template"])
    try:
        arguments = shlex.split(command, posix=True)
    except ValueError as exc:
        raise CompatibilityLockError("acceptance procedure command is malformed") from exc
    if not arguments or any(
        token in {"&&", "||", ";", "|", "<", ">"} or "`" in token or "$(" in token
        for token in arguments
    ):
        raise CompatibilityLockError("acceptance procedure command is not shell-free")
    release_positions = [
        index
        for index, token in enumerate(arguments)
        if token == "{release_tool}" or token.endswith("tools/core_release/release.py")
    ]
    four_role_positions = [
        index
        for index, token in enumerate(arguments)
        if token.endswith("tools/four_role_acceptance_support/four_role_acceptance.py")
    ]
    zero_skip_positions = [
        index
        for index, token in enumerate(arguments)
        if token.endswith("tools/core_release/release_zero_skip_unittest.py")
    ]
    direct_generic = (
        procedure["details_kind"] == "generic" and procedure["evidence_source"] == "direct"
    )
    direct_owned = (
        procedure["details_kind"] in {"generic", "web_shell"}
        and procedure["evidence_source"] == "direct"
    )
    if "non-live-tests" in arguments or procedure["procedure_id"] in {
        f"{_NON_LIVE_GATE}.v1",
        f"{_NON_LIVE_GATE}.v2",
    }:
        first_stable_non_live = release_version == "0.1.0"
        expected = _NON_LIVE_TEST_ARGUMENTS
        if first_stable_non_live:
            expected += ("--scope", "first-stable-blocking")
        version = "v2" if first_stable_non_live else "v1"
        if (
            tuple(arguments) != expected
            or procedure["procedure_id"] != f"{_NON_LIVE_GATE}.{version}"
            or not direct_generic
            or procedure["working_directory_role"] != "core_runtime"
        ):
            raise CompatibilityLockError(
                "non-live acceptance requires its exact release scope, wheelhouse and Core artifact"
            )
    first_stable = tuple(
        part
        for part in _WEB_SHELL_ACCEPTANCE_ARGUMENTS
        if part not in {"--accessibility-review-signature", "{accessibility_review_signature}"}
    )
    first_stable += (
        "--chrome-history-row",
        "{chrome_history_row}",
        "--expected-chrome-history-row-sha256",
        "{expected_chrome_history_row_sha256}",
    )
    web_shell_command = tuple(arguments) == _WEB_SHELL_ACCEPTANCE_ARGUMENTS or (
        release_version == "0.1.0" and tuple(arguments) == first_stable
    )
    if "web-shell-acceptance" in arguments and (
        procedure["details_kind"] != "web_shell" or not web_shell_command
    ):
        raise CompatibilityLockError(
            "Web Shell acceptance procedure requires the exact fixed internal runner"
        )
    if "agentic-engine-tests" in arguments and (
        not direct_generic or tuple(arguments) != _AGENTIC_ENGINE_TEST_ARGUMENTS
    ):
        raise CompatibilityLockError(
            "Agentic Engine acceptance procedure requires exact provider repositories"
        )
    plugin_boundary_command = tuple(arguments) == _PLUGIN_BOUNDARY_TEST_ARGUMENTS
    if "plugin-boundary-tests" in arguments and (not direct_generic or not plugin_boundary_command):
        raise CompatibilityLockError(
            "plugin-boundary acceptance procedure requires exact external repositories"
        )
    if web_shell_command or plugin_boundary_command:
        pass
    elif tuple(arguments) == _REPOSITORY_VERIFY_ARGUMENTS:
        if not direct_generic:
            raise CompatibilityLockError(
                "repository verifier acceptance procedure requires direct generic evidence"
            )
    elif zero_skip_positions:
        if not direct_generic or not _valid_zero_skip_procedure_command(
            arguments,
            positions=zero_skip_positions,
        ):
            raise CompatibilityLockError(
                "acceptance zero-skip procedure requires exact installed-Core isolation"
            )
    elif release_positions or four_role_positions:
        if release_positions and four_role_positions:
            raise CompatibilityLockError("acceptance procedure authority command is ambiguous")
        expected_prefixes = {
            (
                "{runtime_python}",
                "-I",
                "-S",
                "-B",
                "tools/core_release/release.py",
            ),
            (
                "{runtime_python}",
                "-I",
                "-S",
                "-B",
                "{release_tool}",
            ),
        }
        positions = release_positions
        if four_role_positions:
            expected_prefixes = {
                (
                    "{installed_python}",
                    "-I",
                    "-S",
                    "-B",
                    "{core_runtime}/tools/four_role_acceptance_support/four_role_acceptance.py",
                )
            }
            positions = four_role_positions
        if positions != [4] or tuple(arguments[:5]) not in expected_prefixes:
            raise CompatibilityLockError(
                "acceptance authority procedure requires exact Python -I -S -B isolation"
            )
    elif arguments[0] in {
        "{runtime_python}",
        "{external_python}",
        "{installed_python}",
    } and (
        (arguments[0] == "{installed_python}" and not direct_generic)
        or len(arguments) < 3
        or arguments[1] != "-B"
        or "-I" in arguments[2:]
        or "-S" in arguments[2:]
    ):
        raise CompatibilityLockError(
            "ordinary acceptance Python procedure requires the exact -B prefix"
        )
    if direct_owned != ("timeout_seconds" in procedure):
        raise CompatibilityLockError("acceptance procedure timeout authority is invalid")


def _valid_zero_skip_procedure_command(
    arguments: Sequence[str],
    *,
    positions: Sequence[int],
) -> bool:
    if (
        tuple(positions) != (3,)
        or len(arguments) < 7
        or tuple(arguments[:5])
        != (
            "{installed_python}",
            "-I",
            "-B",
            _ZERO_SKIP_RUNNER_TEMPLATE,
            "--expected-tests",
        )
    ):
        return False
    expected_tests = arguments[5]
    selectors = arguments[6:]
    return (
        expected_tests.isdecimal()
        and str(int(expected_tests)) == expected_tests
        and 1 <= int(expected_tests) <= 10_000
        and len(selectors) == len(set(selectors))
        and all(_ZERO_SKIP_TEST_SELECTOR_PATTERN.fullmatch(value) for value in selectors)
    )


def procedure_uses_installed_python(procedure: Mapping[str, object]) -> bool:
    """Return whether a procedure begins with the installed-Python coordinate."""

    try:
        arguments = shlex.split(str(procedure["command_template"]), posix=True)
    except ValueError as exc:
        raise CompatibilityLockError("acceptance procedure command is malformed") from exc
    return bool(arguments) and arguments[0] == "{installed_python}"


def procedure_uses_dependency_wheelhouse(procedure: Mapping[str, object]) -> bool:
    """Validate and identify a procedure's dependency-wheelhouse coordinate."""

    try:
        arguments = shlex.split(str(procedure["command_template"]), posix=True)
    except ValueError as exc:
        raise CompatibilityLockError("acceptance procedure command is malformed") from exc
    flags = [index for index, token in enumerate(arguments) if token == "--dependency-wheelhouse"]
    placeholders = [
        index for index, token in enumerate(arguments) if token == "{dependency_wheelhouse}"
    ]
    if not flags and not placeholders:
        return (
            procedure["details_kind"] == "generic"
            and procedure["evidence_source"] == "direct"
            and procedure_uses_installed_python(procedure)
        )
    if len(flags) != 1 or placeholders != [flags[0] + 1]:
        raise CompatibilityLockError("acceptance dependency wheelhouse coordinate is invalid")
    return True
