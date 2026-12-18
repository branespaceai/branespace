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
    "BundleRepository": "tools.release_support.bundle",
    "build_release_artifacts": "tools.release_support.build",
    "construct_release_bundle": "tools.release_support.bundle",
    "create_acceptance_audit": "tools.release_support.audit",
    "create_compatibility_lock": "tools.release_lock_creation.orchestration",
    "create_tag_receipt": "tools.release_support.receipt",
    "install_dependencies": "tools.release_dependency_install.installer",
    "install_server_environment": "tools.release_dependency_install.installer",
    "run_direct_acceptance_gate": "tools.release_gate_runner.gates",
    "run_agentic_engine_test_suite": "tools.release_support.external_tests",
    "run_macos_computer_test_suite": "tools.release_support.external_tests",
    "run_plugin_boundary_tests": "tools.release_support.external_tests",
    "run_non_live_release_tests": "tools.release_support.non_live",
    "run_regression_artifact_smoke": "tools.release_support.smoke",
    "smoke_fresh_install": "tools.release_support.smoke",
    "validate_release_compatibility_lock": "tools.release_support.compatibility",
    "validate_release_inputs": "tools.release_support.inputs",
    "verify_clean_source_pins": "tools.release_support.clean_pins",
    "verify_rebuild_artifacts": "tools.release_support.rebuild",
    "verify_release_bundle": "tools.release_support.compatibility",
    "verify_tag_receipt": "tools.release_support.receipt",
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

    module_name = _LAZY_EXPORTS.get(name)
    if module_name is None:
        raise AttributeError(name)
    value = getattr(import_module(module_name), name)
    globals()[name] = value
    return value
