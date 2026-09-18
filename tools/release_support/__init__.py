"""Lazy public surface for the authoritative release CLI support modules."""

from __future__ import annotations

from importlib import import_module
from typing import Any

from tools.release_support.identity import (
    CORE_VERSION,
    DEV_REQUIREMENTS,
    SERVER_REQUIREMENTS,
    ReleaseArtifacts,
    ReleaseValidationError,
)

_LAZY_EXPORTS = {
    "BundleRepository": ("tools.release_support.bundle", "BundleRepository"),
    "build_release_artifacts": (
        "tools.release_support.build",
        "build_release_artifacts",
    ),
    "construct_release_bundle": (
        "tools.release_support.bundle",
        "construct_release_bundle",
    ),
    "create_acceptance_audit": (
        "tools.release_support.audit",
        "create_acceptance_audit",
    ),
    "create_compatibility_lock": (
        "tools.release_lock_creation.orchestration",
        "create_compatibility_lock",
    ),
    "create_tag_receipt": ("tools.release_support.receipt", "create_tag_receipt"),
    "install_dependencies": (
        "tools.release_dependency_install.installer",
        "install_dependencies",
    ),
    "install_server_environment": (
        "tools.release_dependency_install.installer",
        "install_server_environment",
    ),
    "run_direct_acceptance_gate": (
        "tools.release_gate_runner.gates",
        "run_direct_acceptance_gate",
    ),
    "run_agentic_engine_test_suite": (
        "tools.release_support.external_tests",
        "run_agentic_engine_test_suite",
    ),
    "run_macos_computer_test_suite": (
        "tools.release_support.external_tests",
        "run_macos_computer_test_suite",
    ),
    "run_plugin_boundary_tests": (
        "tools.release_support.external_tests",
        "run_plugin_boundary_tests",
    ),
    "run_non_live_release_tests": (
        "tools.release_support.non_live",
        "run_non_live_release_tests",
    ),
    "run_regression_artifact_smoke": (
        "tools.release_support.smoke",
        "run_regression_artifact_smoke",
    ),
    "smoke_fresh_install": ("tools.release_support.smoke", "smoke_fresh_install"),
    "validate_release_compatibility_lock": (
        "tools.release_support.compatibility",
        "validate_release_compatibility_lock",
    ),
    "validate_release_inputs": (
        "tools.release_support.inputs",
        "validate_release_inputs",
    ),
    "verify_clean_source_pins": (
        "tools.release_support.clean_pins",
        "verify_clean_source_pins",
    ),
    "verify_rebuild_artifacts": (
        "tools.release_support.rebuild",
        "verify_rebuild_artifacts",
    ),
    "verify_release_bundle": (
        "tools.release_support.compatibility",
        "verify_release_bundle",
    ),
    "verify_tag_receipt": ("tools.release_support.receipt", "verify_tag_receipt"),
}

__all__ = (
    "CORE_VERSION",
    "DEV_REQUIREMENTS",
    "SERVER_REQUIREMENTS",
    "ReleaseArtifacts",
    "ReleaseValidationError",
    *_LAZY_EXPORTS,
)


def __getattr__(name: str) -> Any:
    """Import expensive support leaves only when a public name is requested."""

    target = _LAZY_EXPORTS.get(name)
    if target is None:
        raise AttributeError(name)
    module_name, attribute = target
    value = getattr(import_module(module_name), attribute)
    globals()[name] = value
    return value
