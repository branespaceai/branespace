#!/usr/bin/env python3
"""Authoritative CLI for qualified Branespace Core release artifacts."""

from __future__ import annotations

import argparse
import os
import sys
from collections.abc import Sequence
from pathlib import Path

# Direct execution uses this tool directory as ``sys.path[0]``.  Add the immutable
# repository root so the same qualified implementation is used by the
# documented ``python tools/core_release/release.py ...`` and module-import forms.
_REPOSITORY_ROOT = Path(__file__).resolve().parents[2]
if str(_REPOSITORY_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPOSITORY_ROOT))
sys.dont_write_bytecode = True
os.environ["PYTHONDONTWRITEBYTECODE"] = "1"

from tools.release_legal import (  # noqa: E402 - direct-script path bootstrap above
    ComplianceIdentity,
    ComplianceSpec,
    ReleaseLegalError,
    generate_compliance,
    verify_compliance,
)
from tools.release_legal.render import (  # noqa: E402 - direct-script path bootstrap above
    canonical_json_bytes,
)
from tools.release_support import (  # noqa: E402 - direct-script path bootstrap above
    CORE_VERSION,
    DEV_REQUIREMENTS,
    SERVER_REQUIREMENTS,
    BundleRepository,
    ReleaseValidationError,
    build_release_artifacts,
    construct_release_bundle,
    create_acceptance_audit,
    create_compatibility_lock,
    create_tag_receipt,
    install_dependencies,
    install_server_environment,
    run_agentic_engine_test_suite,
    run_direct_acceptance_gate,
    run_macos_computer_test_suite,
    run_non_live_release_tests,
    run_plugin_boundary_tests,
    run_regression_artifact_smoke,
    smoke_fresh_install,
    validate_release_compatibility_lock,
    validate_release_inputs,
    verify_clean_source_pins,
    verify_rebuild_artifacts,
    verify_release_bundle,
    verify_tag_receipt,
)
from tools.release_support.identity import (  # noqa: E402 - direct-script path bootstrap above
    DEV_LOCK,
    SERVER_LOCK,
    SOURCE_DATE_EPOCH,
    BuildProfile,
)
from tools.release_support.non_live import NON_LIVE_SCOPES  # noqa: E402
from tools.release_support.smoke import (  # noqa: E402 - direct-script path bootstrap above
    artifacts_from_directory,
)
from tools.web_shell.acceptance.web_shell_acceptance import (  # noqa: E402 - direct-script path bootstrap above
    WebShellAcceptanceSpec,
    run_web_shell_acceptance,
)
from tools.web_shell.accessibility.web_shell_accessibility_preparation import (  # noqa: E402 - direct-script bootstrap
    AccessibilityReviewPreparationSpec,
    prepare_accessibility_review,
)
from tools.web_shell.distribution.web_shell_candidate_preparation import (  # noqa: E402 - direct-script bootstrap
    WebShellCandidatePreparationSpec,
    prepare_web_shell_candidate,
    support_profile_argument,
)

__all__ = (
    "CORE_VERSION",
    "DEV_REQUIREMENTS",
    "SERVER_REQUIREMENTS",
    "main",
    "validate_release_inputs",
)


def _add_runtime_pin_argument(parser: argparse.ArgumentParser, *, builder: bool = False) -> None:
    if builder:
        parser.add_argument(
            "--build-profile",
            type=BuildProfile,
            choices=tuple(BuildProfile),
            default=BuildProfile.ORIGINAL,
            help="select the exact Core build host and matching lock profile",
        )
    parser.add_argument(
        "--runtime-pin",
        required=True,
        help="exact lowercase 40-hex clean Core commit to qualify",
    )


def _add_gate_inputs(parser: argparse.ArgumentParser) -> None:
    _add_runtime_pin_argument(parser)
    parser.add_argument("--compatibility-lock", required=True, type=Path)
    parser.add_argument("--evidence-dir", required=True, type=Path)
    parser.add_argument("--diagnostic-dir", required=True, type=Path)
    parser.add_argument("--dependency-wheelhouse", required=True, type=Path)
    parser.add_argument("--runtime-python", required=True, type=Path)
    parser.add_argument("--external-python", required=True, type=Path)
    _add_external_repository_arguments(parser)


def _add_closeout_arguments(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--closeout-repository", required=True, type=Path)
    parser.add_argument("--closeout-pin", required=True)


def _closeout_repository(args: argparse.Namespace) -> BundleRepository:
    return BundleRepository("closeout", args.closeout_repository, args.closeout_pin)


def _add_external_repository_arguments(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--ollama-provider-repository", required=True, type=Path)
    parser.add_argument("--openai-provider-repository", required=True, type=Path)
    parser.add_argument("--public-text-link-filter-repository", required=True, type=Path)
    parser.add_argument("--agentic-engine-repository", required=True, type=Path)
    parser.add_argument("--memory-repository", required=True, type=Path)
    parser.add_argument("--macos-computer-repository", required=True, type=Path)
    parser.add_argument("--spatial-local-lexical-repository", required=True, type=Path)


def _add_core_legal_arguments(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--compatibility-lock", required=True, type=Path)
    parser.add_argument("--artifact-dir", required=True, type=Path)
    parser.add_argument("--dependency-wheelhouse", required=True, type=Path)
    parser.add_argument(
        "--document-namespace",
        required=True,
        help="exact public HTTPS namespace for the SPDX 2.3 document",
    )


def _core_legal_spec(args: argparse.Namespace, *, output: Path) -> ComplianceSpec:
    artifacts = artifacts_from_directory(args.artifact_dir)
    return ComplianceSpec(
        output=output,
        core_wheel=artifacts.wheel,
        core_sdist=artifacts.sdist,
        compatibility_lock=args.compatibility_lock,
        server_lock=SERVER_LOCK,
        dev_lock=DEV_LOCK,
        wheelhouse=args.dependency_wheelhouse,
        source_date_epoch=SOURCE_DATE_EPOCH,
        document_namespace=args.document_namespace,
        strict_public=True,
        redistribute_wheelhouse=False,
        core_source_license=_REPOSITORY_ROOT / "LICENSE",
        core_source_notice=_REPOSITORY_ROOT / "docs/legal/NOTICE",
        core_source_copyright=_REPOSITORY_ROOT / "docs/legal/COPYRIGHT",
        core_source_licensing=_REPOSITORY_ROOT / "LICENSING.md",
    )


def _print_core_legal_identity(identity: ComplianceIdentity) -> None:
    print(
        canonical_json_bytes(
            {
                "legal_tree_sha256": identity.legal_tree_sha256,
                "manifest_sha256": identity.manifest_sha256,
                "notices_sha256": identity.notices_sha256,
                "output": str(identity.output),
                "spdx_sha256": identity.spdx_sha256,
            }
        ).decode("utf-8"),
        end="",
    )


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Validate, build, and smoke-test Branespace Core RC artifacts."
    )
    subparsers = parser.add_subparsers(dest="command", required=True)
    validate = subparsers.add_parser(
        "validate",
        help="validate package metadata, exact host, clean runtime pin, and locks",
    )
    _add_runtime_pin_argument(validate, builder=True)
    non_live = subparsers.add_parser(
        "non-live-tests",
        help="run the full non-live suite or a fixed first-stable test scope",
    )
    _add_runtime_pin_argument(non_live)
    non_live.add_argument("--dependency-wheelhouse", required=True, type=Path)
    non_live.add_argument("--artifact-dir", required=True, type=Path)
    non_live.add_argument(
        "--scope",
        choices=NON_LIVE_SCOPES,
        default="full",
        help="full by default; 0.1.0 separately runs its blocking tests and remaining extended tests",
    )
    subparsers.add_parser(
        "regression",
        help="run an unqualified artifact regression and discard its outputs",
    )
    for name, help_text in (
        ("build", "build and inspect wheel/sdist artifacts"),
        ("all", "build artifacts and run the fresh-install smoke"),
    ):
        command = subparsers.add_parser(name, help=help_text)
        _add_runtime_pin_argument(command, builder=True)
        command.add_argument("--dependency-wheelhouse", required=True, type=Path)
        command.add_argument(
            "--output-dir",
            required=True,
            type=Path,
            help="new directory that will receive immutable release artifacts",
        )
    smoke = subparsers.add_parser("smoke", help="smoke an existing artifact directory")
    _add_runtime_pin_argument(smoke, builder=True)
    smoke.add_argument("--dependency-wheelhouse", required=True, type=Path)
    smoke.add_argument("artifact_dir", type=Path)
    agentic_engine_tests = subparsers.add_parser(
        "agentic-engine-tests",
        help="run the Agentic Engine suite under an exact installed Core artifact",
    )
    _add_runtime_pin_argument(agentic_engine_tests)
    agentic_engine_tests.add_argument(
        "--dependency-wheelhouse",
        required=True,
        type=Path,
    )
    agentic_engine_tests.add_argument(
        "--openai-provider-repository",
        required=True,
        type=Path,
    )
    agentic_engine_tests.add_argument(
        "--ollama-provider-repository",
        required=True,
        type=Path,
    )
    agentic_engine_tests.add_argument("--artifact-dir", required=True, type=Path)
    macos_computer_tests = subparsers.add_parser(
        "macos-computer-tests",
        help="run the macOS provider suite under an exact installed Core artifact",
    )
    _add_runtime_pin_argument(macos_computer_tests)
    macos_computer_tests.add_argument(
        "--dependency-wheelhouse",
        required=True,
        type=Path,
    )
    macos_computer_tests.add_argument("--artifact-dir", required=True, type=Path)
    plugin_boundary_tests = subparsers.add_parser(
        "plugin-boundary-tests",
        help="run Core and external plugin-boundary verifiers against installed Core",
    )
    _add_runtime_pin_argument(plugin_boundary_tests)
    plugin_boundary_tests.add_argument(
        "--public-text-link-filter-repository",
        required=True,
        type=Path,
    )
    plugin_boundary_tests.add_argument(
        "--spatial-local-lexical-repository",
        required=True,
        type=Path,
    )
    verify_rebuild = subparsers.add_parser(
        "verify-rebuild",
        help="rebuild exact R and compare both archives to the final lock",
    )
    _add_runtime_pin_argument(verify_rebuild, builder=True)
    verify_rebuild.add_argument("--compatibility-lock", required=True, type=Path)
    verify_rebuild.add_argument("--dependency-wheelhouse", required=True, type=Path)
    verify_rebuild.add_argument("--output-dir", required=True, type=Path)
    create_core_legal = subparsers.add_parser(
        "create-core-legal",
        help="generate strict public Core SPDX and third-party-notice evidence",
    )
    _add_core_legal_arguments(create_core_legal)
    create_core_legal.add_argument("--output-dir", required=True, type=Path)
    verify_core_legal = subparsers.add_parser(
        "verify-core-legal",
        help="independently verify strict public Core legal evidence",
    )
    _add_core_legal_arguments(verify_core_legal)
    verify_core_legal.add_argument("legal_dir", type=Path)
    install_dev = subparsers.add_parser(
        "install-dependencies",
        help="install the exact offline dev-lock closure into a fresh environment",
    )
    _add_runtime_pin_argument(install_dev, builder=True)
    install_dev.add_argument("--dependency-wheelhouse", required=True, type=Path)
    install_dev.add_argument("--python", required=True, type=Path)
    install_server = subparsers.add_parser(
        "install-server",
        help="install the exact L-bound Core server closure into a fresh environment",
    )
    _add_runtime_pin_argument(install_server, builder=True)
    install_server.add_argument("--compatibility-lock", required=True, type=Path)
    install_server.add_argument("--dependency-wheelhouse", required=True, type=Path)
    install_server.add_argument("--artifact-dir", required=True, type=Path)
    install_server.add_argument("--python", required=True, type=Path)
    create_lock = subparsers.add_parser(
        "create-lock",
        help="derive and atomically publish the canonical compatibility lock",
    )
    _add_runtime_pin_argument(create_lock, builder=True)
    create_lock.add_argument("--ollama-provider-repository", required=True, type=Path)
    create_lock.add_argument("--ollama-provider-pin", required=True)
    create_lock.add_argument("--openai-provider-repository", required=True, type=Path)
    create_lock.add_argument("--openai-provider-pin", required=True)
    create_lock.add_argument(
        "--public-text-link-filter-repository",
        required=True,
        type=Path,
    )
    create_lock.add_argument("--public-text-link-filter-pin", required=True)
    create_lock.add_argument("--agentic-engine-repository", required=True, type=Path)
    create_lock.add_argument("--agentic-engine-pin", required=True)
    create_lock.add_argument("--memory-repository", required=True, type=Path)
    create_lock.add_argument("--memory-pin", required=True)
    create_lock.add_argument("--macos-computer-repository", required=True, type=Path)
    create_lock.add_argument("--macos-computer-pin", required=True)
    create_lock.add_argument(
        "--spatial-local-lexical-repository",
        required=True,
        type=Path,
    )
    create_lock.add_argument("--spatial-local-lexical-pin", required=True)
    create_lock.add_argument("--artifact-dir", required=True, type=Path)
    create_lock.add_argument("--ollama-base-url", required=True)
    create_lock.add_argument("--inference-model", required=True)
    create_lock.add_argument("--embedding-source-model", required=True)
    create_lock.add_argument("--embedding-target-model", required=True)
    create_lock.add_argument("--output", required=True, type=Path)
    run_gate = subparsers.add_parser(
        "run-gate",
        help="execute one exact direct acceptance procedure and publish its evidence",
    )
    _add_gate_inputs(run_gate)
    run_gate.add_argument("--gate", required=True)
    run_gate.add_argument("--artifact-dir", type=Path)
    run_gate.add_argument("--verified-rebuild-dir", type=Path)
    run_gate.add_argument("--web-shell-archive", type=Path)
    run_gate.add_argument("--web-shell-compatibility", type=Path)
    run_gate.add_argument("--expected-web-shell-compatibility-sha256")
    run_gate.add_argument("--node-executable", type=Path)
    run_gate.add_argument("--npm-cli", type=Path)
    run_gate.add_argument("--npm-cache", type=Path)
    run_gate.add_argument("--web-shell-integration-contract", type=Path)
    run_gate.add_argument("--accessibility-review", type=Path)
    run_gate.add_argument("--accessibility-review-signature", type=Path)
    run_gate.add_argument("--chrome-history-row", type=Path)
    run_gate.add_argument("--expected-chrome-history-row-sha256")
    run_gate.add_argument("--rollback-record", type=Path)
    batch = subparsers.add_parser(
        "run-independent-gates", help="run independent direct gates with bounded parallelism"
    )
    _add_gate_inputs(batch)
    batch.add_argument("--artifact-dir", type=Path, required=True)
    batch.add_argument("--jobs", type=int, choices=range(1, 5), default=2)
    web_shell_candidate = subparsers.add_parser(
        "web-shell-prepare-candidate",
        help="derive and atomically publish the initial strict Web Shell receipt/archive pair",
    )
    _add_runtime_pin_argument(web_shell_candidate)
    web_shell_candidate.add_argument("--node-executable", required=True, type=Path)
    web_shell_candidate.add_argument("--npm-cli", required=True, type=Path)
    web_shell_candidate.add_argument("--npm-cache", required=True, type=Path)
    web_shell_candidate.add_argument("--output-directory", required=True, type=Path)
    web_shell_candidate.add_argument("--support-profile-json", type=support_profile_argument)
    accessibility_review = subparsers.add_parser(
        "web-shell-prepare-accessibility-review",
        help="qualify and deliver two secret-safe installed-product accessibility probes",
    )
    _add_runtime_pin_argument(accessibility_review)
    accessibility_review.add_argument("--compatibility-lock", required=True, type=Path)
    accessibility_review.add_argument("--core-wheel", required=True, type=Path)
    accessibility_review.add_argument("--core-artifact-directory", required=True, type=Path)
    accessibility_review.add_argument("--dependency-wheelhouse", required=True, type=Path)
    accessibility_review.add_argument("--shell-archive", required=True, type=Path)
    accessibility_review.add_argument("--shell-compatibility", required=True, type=Path)
    accessibility_review.add_argument("--expected-shell-compatibility-sha256", required=True)
    accessibility_review.add_argument("--node-executable", required=True, type=Path)
    accessibility_review.add_argument("--npm-cli", required=True, type=Path)
    accessibility_review.add_argument("--npm-cache", required=True, type=Path)
    accessibility_review.add_argument("--integration-contract", required=True, type=Path)
    accessibility_review.add_argument("--review-directory", required=True, type=Path)
    _add_external_repository_arguments(accessibility_review)
    web_shell_acceptance = subparsers.add_parser(
        "web-shell-acceptance",
        help="run the fixed Web Shell production-acceptance procedure",
    )
    _add_runtime_pin_argument(web_shell_acceptance)
    web_shell_acceptance.add_argument("--compatibility-lock", required=True, type=Path)
    web_shell_acceptance.add_argument("--core-wheel", required=True, type=Path)
    web_shell_acceptance.add_argument("--core-artifact-directory", required=True, type=Path)
    web_shell_acceptance.add_argument("--dependency-wheelhouse", required=True, type=Path)
    web_shell_acceptance.add_argument("--shell-archive", required=True, type=Path)
    web_shell_acceptance.add_argument("--shell-compatibility", required=True, type=Path)
    web_shell_acceptance.add_argument("--expected-shell-compatibility-sha256", required=True)
    web_shell_acceptance.add_argument("--node-executable", required=True, type=Path)
    web_shell_acceptance.add_argument("--npm-cli", required=True, type=Path)
    web_shell_acceptance.add_argument("--npm-cache", required=True, type=Path)
    web_shell_acceptance.add_argument("--integration-contract", required=True, type=Path)
    web_shell_acceptance.add_argument("--accessibility-review", required=True, type=Path)
    web_shell_acceptance.add_argument("--accessibility-review-signature", type=Path)
    web_shell_acceptance.add_argument("--chrome-history-row", type=Path)
    web_shell_acceptance.add_argument("--expected-chrome-history-row-sha256")
    web_shell_acceptance.add_argument("--rollback-record", required=True, type=Path)
    web_shell_acceptance.add_argument("--diagnostic-dir", required=True, type=Path)
    _add_external_repository_arguments(web_shell_acceptance)
    web_shell_acceptance.add_argument("--result", required=True, type=Path)
    create_audit = subparsers.add_parser(
        "create-audit",
        help="construct the canonical acceptance audit from exact evidence",
    )
    _add_runtime_pin_argument(create_audit)
    create_audit.add_argument("--compatibility-lock", required=True, type=Path)
    create_audit.add_argument("--evidence-dir", required=True, type=Path)
    _add_external_repository_arguments(create_audit)
    create_audit.add_argument("--output", required=True, type=Path)
    verify_clean = subparsers.add_parser(
        "verify-clean-pins",
        help="verify exact Core and plugin pins with no undeclared worktree bytes",
    )
    _add_runtime_pin_argument(verify_clean)
    verify_clean.add_argument("--compatibility-lock", required=True, type=Path)
    _add_external_repository_arguments(verify_clean)
    create_receipt = subparsers.add_parser(
        "create-tag-receipt",
        help="generate a canonical receipt without creating the release tag",
    )
    _add_runtime_pin_argument(create_receipt)
    _add_closeout_arguments(create_receipt)
    _add_external_repository_arguments(create_receipt)
    create_receipt.add_argument("--tag", required=True)
    create_receipt.add_argument("--output", required=True, type=Path)
    create_receipt.add_argument("bundle_root", type=Path)
    verify_receipt = subparsers.add_parser(
        "verify-tag-receipt",
        help="verify the annotated tag receipt against exact K and its bundle",
    )
    _add_runtime_pin_argument(verify_receipt)
    _add_closeout_arguments(verify_receipt)
    _add_external_repository_arguments(verify_receipt)
    verify_receipt.add_argument("--tag", required=True)
    verify_receipt.add_argument("bundle_root", type=Path)
    verify_lock = subparsers.add_parser(
        "verify-lock",
        help="validate and correlate the final compatibility lock",
    )
    _add_runtime_pin_argument(verify_lock)
    _add_closeout_arguments(verify_lock)
    verify_lock.add_argument("lock", type=Path)
    verify_bundle = subparsers.add_parser(
        "verify-bundle",
        help="validate and correlate the complete closed release bundle",
    )
    _add_runtime_pin_argument(verify_bundle)
    _add_closeout_arguments(verify_bundle)
    _add_external_repository_arguments(verify_bundle)
    verify_bundle.add_argument("bundle_root", type=Path)
    bundle = subparsers.add_parser(
        "bundle",
        help="construct and self-verify the complete closed release bundle",
    )
    _add_runtime_pin_argument(bundle)
    _add_closeout_arguments(bundle)
    bundle.add_argument("--compatibility-lock", required=True, type=Path)
    bundle.add_argument("--artifact-dir", required=True, type=Path)
    bundle.add_argument("--evidence-dir", required=True, type=Path)
    bundle.add_argument("--ollama-provider-repository", required=True, type=Path)
    bundle.add_argument("--ollama-provider-pin", required=True)
    bundle.add_argument("--openai-provider-repository", required=True, type=Path)
    bundle.add_argument("--openai-provider-pin", required=True)
    bundle.add_argument(
        "--public-text-link-filter-repository",
        required=True,
        type=Path,
    )
    bundle.add_argument("--public-text-link-filter-pin", required=True)
    bundle.add_argument("--agentic-engine-repository", required=True, type=Path)
    bundle.add_argument("--agentic-engine-pin", required=True)
    bundle.add_argument("--memory-repository", required=True, type=Path)
    bundle.add_argument("--memory-pin", required=True)
    bundle.add_argument("--macos-computer-repository", required=True, type=Path)
    bundle.add_argument("--macos-computer-pin", required=True)
    bundle.add_argument(
        "--spatial-local-lexical-repository",
        required=True,
        type=Path,
    )
    bundle.add_argument("--spatial-local-lexical-pin", required=True)
    bundle.add_argument("--output-dir", required=True, type=Path)
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = _build_parser().parse_args(argv)
    try:
        if args.command == "validate":
            validate_release_inputs(runtime_pin=args.runtime_pin, build_profile=args.build_profile)
            print(f"Branespace Core {CORE_VERSION} release inputs are valid.")
            return 0
        if args.command == "non-live-tests":
            run_non_live_release_tests(
                runtime_pin=args.runtime_pin,
                dependency_wheelhouse=args.dependency_wheelhouse,
                artifact_directory=args.artifact_dir,
                scope=args.scope,
            )
            if args.scope == "full":
                print("Exact Core fast and extended non-live test lanes passed.")
            else:
                print(f"Core non-live test scope {args.scope} passed.")
            return 0
        if args.command == "smoke":
            artifacts = artifacts_from_directory(args.artifact_dir)
            smoke_fresh_install(
                artifacts,
                runtime_pin=args.runtime_pin,
                build_profile=args.build_profile,
                dependency_wheelhouse=args.dependency_wheelhouse,
            )
            print(f"Fresh non-editable install smoke passed for {CORE_VERSION}.")
            return 0
        if args.command == "agentic-engine-tests":
            run_agentic_engine_test_suite(
                runtime_pin=args.runtime_pin,
                dependency_wheelhouse=args.dependency_wheelhouse,
                artifact_directory=args.artifact_dir,
                openai_provider_repository=args.openai_provider_repository,
                ollama_provider_repository=args.ollama_provider_repository,
            )
            print("Exact Agentic Engine test suite passed.")
            return 0
        if args.command == "macos-computer-tests":
            run_macos_computer_test_suite(
                runtime_pin=args.runtime_pin,
                dependency_wheelhouse=args.dependency_wheelhouse,
                artifact_directory=args.artifact_dir,
            )
            print("Exact macOS computer-resource test suite passed.")
            return 0
        if args.command == "plugin-boundary-tests":
            run_plugin_boundary_tests(
                runtime_pin=args.runtime_pin,
                public_text_link_filter_repository=(args.public_text_link_filter_repository),
                spatial_local_lexical_repository=(args.spatial_local_lexical_repository),
            )
            print("Exact Core and external plugin-boundary suites passed.")
            return 0
        if args.command == "verify-rebuild":
            artifacts = verify_rebuild_artifacts(
                args.output_dir,
                compatibility_lock=args.compatibility_lock,
                runtime_pin=args.runtime_pin,
                build_profile=args.build_profile,
                dependency_wheelhouse=args.dependency_wheelhouse,
            )
            print(f"Exact lock-matching rebuild written to {artifacts.directory}.")
            return 0
        if args.command == "create-core-legal":
            identity = generate_compliance(_core_legal_spec(args, output=args.output_dir))
            _print_core_legal_identity(identity)
            return 0
        if args.command == "verify-core-legal":
            identity = verify_compliance(_core_legal_spec(args, output=args.legal_dir))
            _print_core_legal_identity(identity)
            return 0
        if args.command == "install-dependencies":
            python = install_dependencies(
                runtime_pin=args.runtime_pin,
                build_profile=args.build_profile,
                dependency_wheelhouse=args.dependency_wheelhouse,
                python=args.python,
            )
            print(f"Exact development dependencies installed into {python.parent.parent}.")
            return 0
        if args.command == "install-server":
            python = install_server_environment(
                runtime_pin=args.runtime_pin,
                build_profile=args.build_profile,
                compatibility_lock=args.compatibility_lock,
                dependency_wheelhouse=args.dependency_wheelhouse,
                artifact_directory=args.artifact_dir,
                python=args.python,
            )
            print(f"Exact Core server environment installed into {python.parent.parent}.")
            return 0
        if args.command == "create-lock":
            output = create_compatibility_lock(
                args.output,
                runtime_pin=args.runtime_pin,
                build_profile=args.build_profile,
                ollama_provider_repository=args.ollama_provider_repository,
                ollama_provider_pin=args.ollama_provider_pin,
                openai_provider_repository=args.openai_provider_repository,
                openai_provider_pin=args.openai_provider_pin,
                public_text_link_filter_repository=(args.public_text_link_filter_repository),
                public_text_link_filter_pin=args.public_text_link_filter_pin,
                agentic_engine_repository=args.agentic_engine_repository,
                agentic_engine_pin=args.agentic_engine_pin,
                memory_repository=args.memory_repository,
                memory_pin=args.memory_pin,
                macos_computer_repository=args.macos_computer_repository,
                macos_computer_pin=args.macos_computer_pin,
                spatial_local_lexical_repository=(args.spatial_local_lexical_repository),
                spatial_local_lexical_pin=args.spatial_local_lexical_pin,
                artifact_directory=args.artifact_dir,
                ollama_base_url=args.ollama_base_url,
                inference_model_id=args.inference_model,
                embedding_source_model_id=args.embedding_source_model,
                embedding_target_model_id=args.embedding_target_model,
            )
            print(f"Canonical compatibility lock written to {output}.")
            return 0
        if args.command == "run-independent-gates":
            from tools.release_gate_runner.batch import run_batch

            common = []
            for field in (
                "runtime_pin",
                "compatibility_lock",
                "evidence_dir",
                "diagnostic_dir",
                "dependency_wheelhouse",
                "runtime_python",
                "external_python",
                "ollama_provider_repository",
                "openai_provider_repository",
                "public_text_link_filter_repository",
                "spatial_local_lexical_repository",
                "agentic_engine_repository",
                "memory_repository",
                "macos_computer_repository",
            ):
                common.extend(("--" + field.replace("_", "-"), str(getattr(args, field))))
            run_batch(
                runtime_pin=args.runtime_pin,
                lock=args.compatibility_lock,
                artifact_dir=args.artifact_dir,
                jobs=args.jobs,
                common=common,
            )
            return 0
        if args.command == "run-gate":
            output = run_direct_acceptance_gate(
                gate_id=args.gate,
                compatibility_lock=args.compatibility_lock,
                evidence_directory=args.evidence_dir,
                diagnostic_directory=args.diagnostic_dir,
                dependency_wheelhouse=args.dependency_wheelhouse,
                runtime_pin=args.runtime_pin,
                runtime_python=args.runtime_python,
                external_python=args.external_python,
                ollama_provider_repository=args.ollama_provider_repository,
                openai_provider_repository=args.openai_provider_repository,
                public_text_link_filter_repository=(args.public_text_link_filter_repository),
                agentic_engine_repository=args.agentic_engine_repository,
                memory_repository=args.memory_repository,
                macos_computer_repository=args.macos_computer_repository,
                spatial_local_lexical_repository=(args.spatial_local_lexical_repository),
                artifact_directory=args.artifact_dir,
                verified_rebuild_directory=args.verified_rebuild_dir,
                web_shell_archive=args.web_shell_archive,
                web_shell_compatibility=args.web_shell_compatibility,
                expected_web_shell_compatibility_sha256=(
                    args.expected_web_shell_compatibility_sha256
                ),
                node_executable=args.node_executable,
                npm_cli=args.npm_cli,
                npm_cache=args.npm_cache,
                web_shell_integration_contract=args.web_shell_integration_contract,
                accessibility_review=args.accessibility_review,
                accessibility_review_signature=args.accessibility_review_signature,
                chrome_history_row=args.chrome_history_row,
                expected_chrome_history_row_sha256=args.expected_chrome_history_row_sha256,
                rollback_record=args.rollback_record,
            )
            print(f"Canonical direct-gate evidence written to {output}.")
            return 0
        if args.command == "web-shell-prepare-candidate":
            identity = prepare_web_shell_candidate(
                WebShellCandidatePreparationSpec(
                    runtime_pin=args.runtime_pin,
                    node_executable=args.node_executable,
                    npm_cli=args.npm_cli,
                    npm_cache=args.npm_cache,
                    output_directory=args.output_directory,
                    support_profile=args.support_profile_json,
                )
            )
            print(
                "Initial strict Web Shell candidate prepared at "
                f"{identity.output_directory}; archive={identity.archive_sha256}; "
                f"receipt={identity.qualified_build_receipt_sha256}."
            )
            return 0
        if args.command == "web-shell-prepare-accessibility-review":
            identity = prepare_accessibility_review(
                AccessibilityReviewPreparationSpec(
                    runtime_pin=args.runtime_pin,
                    compatibility_lock=args.compatibility_lock,
                    core_wheel=args.core_wheel,
                    core_artifact_directory=args.core_artifact_directory,
                    dependency_wheelhouse=args.dependency_wheelhouse,
                    shell_archive=args.shell_archive,
                    shell_compatibility=args.shell_compatibility,
                    expected_shell_compatibility_sha256=(args.expected_shell_compatibility_sha256),
                    node_executable=args.node_executable,
                    npm_cli=args.npm_cli,
                    npm_cache=args.npm_cache,
                    integration_contract=args.integration_contract,
                    review_directory=args.review_directory,
                    repositories={
                        "ollama_provider": args.ollama_provider_repository,
                        "openai_provider": args.openai_provider_repository,
                        "public_text_link_filter": args.public_text_link_filter_repository,
                        "spatial_local_lexical": args.spatial_local_lexical_repository,
                        "agentic_engine": args.agentic_engine_repository,
                        "memory": args.memory_repository,
                        "macos_computer": args.macos_computer_repository,
                    },
                )
            )
            print(
                "Accessibility review inputs prepared; "
                f"coordinates={identity.coordinates_sha256}; "
                f"ordinary={identity.ordinary_probe_evidence_sha256}; "
                f"reduced={identity.reduced_probe_evidence_sha256}."
            )
            return 0
        if args.command == "web-shell-acceptance":
            output = run_web_shell_acceptance(
                WebShellAcceptanceSpec(
                    runtime_pin=args.runtime_pin,
                    compatibility_lock=args.compatibility_lock,
                    core_wheel=args.core_wheel,
                    core_artifact_directory=args.core_artifact_directory,
                    dependency_wheelhouse=args.dependency_wheelhouse,
                    shell_archive=args.shell_archive,
                    shell_compatibility=args.shell_compatibility,
                    expected_shell_compatibility_sha256=(args.expected_shell_compatibility_sha256),
                    node_executable=args.node_executable,
                    npm_cli=args.npm_cli,
                    npm_cache=args.npm_cache,
                    integration_contract=args.integration_contract,
                    accessibility_review=args.accessibility_review,
                    accessibility_review_signature=args.accessibility_review_signature,
                    chrome_history_row=args.chrome_history_row,
                    expected_chrome_history_row_sha256=args.expected_chrome_history_row_sha256,
                    rollback_record=args.rollback_record,
                    diagnostic_directory=args.diagnostic_dir,
                    repositories={
                        "ollama_provider": args.ollama_provider_repository,
                        "openai_provider": args.openai_provider_repository,
                        "public_text_link_filter": (args.public_text_link_filter_repository),
                        "spatial_local_lexical": args.spatial_local_lexical_repository,
                        "agentic_engine": args.agentic_engine_repository,
                        "memory": args.memory_repository,
                        "macos_computer": args.macos_computer_repository,
                    },
                    result=args.result,
                )
            )
            print(f"Canonical Web Shell acceptance result written to {output}.")
            return 0
        if args.command == "create-audit":
            output = create_acceptance_audit(
                args.output,
                compatibility_lock=args.compatibility_lock,
                evidence_directory=args.evidence_dir,
                runtime_pin=args.runtime_pin,
                ollama_provider_repository=args.ollama_provider_repository,
                openai_provider_repository=args.openai_provider_repository,
                public_text_link_filter_repository=(args.public_text_link_filter_repository),
                agentic_engine_repository=args.agentic_engine_repository,
                memory_repository=args.memory_repository,
                macos_computer_repository=args.macos_computer_repository,
                spatial_local_lexical_repository=(args.spatial_local_lexical_repository),
            )
            print(f"Canonical acceptance audit written to {output}.")
            return 0
        if args.command == "verify-clean-pins":
            verify_clean_source_pins(
                runtime_pin=args.runtime_pin,
                compatibility_lock=args.compatibility_lock,
                ollama_provider_repository=args.ollama_provider_repository,
                openai_provider_repository=args.openai_provider_repository,
                public_text_link_filter_repository=(args.public_text_link_filter_repository),
                agentic_engine_repository=args.agentic_engine_repository,
                memory_repository=args.memory_repository,
                macos_computer_repository=args.macos_computer_repository,
                spatial_local_lexical_repository=(args.spatial_local_lexical_repository),
            )
            print("Exact Core and plugin source pins are clean, including ignored material.")
            return 0
        if args.command == "create-tag-receipt":
            output = create_tag_receipt(
                args.output,
                bundle_root=args.bundle_root,
                runtime_pin=args.runtime_pin,
                closeout=_closeout_repository(args),
                ollama_provider_repository=args.ollama_provider_repository,
                openai_provider_repository=args.openai_provider_repository,
                public_text_link_filter_repository=(args.public_text_link_filter_repository),
                agentic_engine_repository=args.agentic_engine_repository,
                memory_repository=args.memory_repository,
                macos_computer_repository=args.macos_computer_repository,
                spatial_local_lexical_repository=(args.spatial_local_lexical_repository),
                tag_name=args.tag,
            )
            print(f"Canonical tag receipt written to {output}; no tag was created.")
            return 0
        if args.command == "verify-tag-receipt":
            verify_tag_receipt(
                args.bundle_root,
                runtime_pin=args.runtime_pin,
                closeout=_closeout_repository(args),
                ollama_provider_repository=args.ollama_provider_repository,
                openai_provider_repository=args.openai_provider_repository,
                public_text_link_filter_repository=(args.public_text_link_filter_repository),
                agentic_engine_repository=args.agentic_engine_repository,
                memory_repository=args.memory_repository,
                macos_computer_repository=args.macos_computer_repository,
                spatial_local_lexical_repository=(args.spatial_local_lexical_repository),
                tag_name=args.tag,
            )
            print(f"Annotated tag {args.tag} and its release bundle are valid.")
            return 0
        if args.command == "verify-lock":
            validate_release_compatibility_lock(
                args.lock,
                runtime_pin=args.runtime_pin,
                closeout=_closeout_repository(args),
            )
            print(f"Compatibility lock is valid for Core {args.runtime_pin}.")
            return 0
        if args.command == "verify-bundle":
            verify_release_bundle(
                args.bundle_root,
                runtime_pin=args.runtime_pin,
                closeout=_closeout_repository(args),
                ollama_provider_repository=args.ollama_provider_repository,
                openai_provider_repository=args.openai_provider_repository,
                public_text_link_filter_repository=(args.public_text_link_filter_repository),
                agentic_engine_repository=args.agentic_engine_repository,
                memory_repository=args.memory_repository,
                macos_computer_repository=args.macos_computer_repository,
                spatial_local_lexical_repository=(args.spatial_local_lexical_repository),
            )
            print(f"Release bundle is valid for Core {args.runtime_pin}.")
            return 0
        if args.command == "bundle":
            output = construct_release_bundle(
                args.output_dir,
                runtime_pin=args.runtime_pin,
                compatibility_lock=args.compatibility_lock,
                artifact_directory=args.artifact_dir,
                evidence_directory=args.evidence_dir,
                closeout=_closeout_repository(args),
                ollama_provider=BundleRepository(
                    "ollama_provider",
                    args.ollama_provider_repository,
                    args.ollama_provider_pin,
                ),
                openai_provider=BundleRepository(
                    "openai_provider",
                    args.openai_provider_repository,
                    args.openai_provider_pin,
                ),
                public_text_link_filter=BundleRepository(
                    "public_text_link_filter",
                    args.public_text_link_filter_repository,
                    args.public_text_link_filter_pin,
                ),
                agentic_engine=BundleRepository(
                    "agentic_engine",
                    args.agentic_engine_repository,
                    args.agentic_engine_pin,
                ),
                memory=BundleRepository(
                    "memory",
                    args.memory_repository,
                    args.memory_pin,
                ),
                macos_computer=BundleRepository(
                    "macos_computer_resource",
                    args.macos_computer_repository,
                    args.macos_computer_pin,
                ),
                spatial_local_lexical=BundleRepository(
                    "spatial_local_lexical",
                    args.spatial_local_lexical_repository,
                    args.spatial_local_lexical_pin,
                ),
            )
            print(f"Closed release bundle written to {output}.")
            return 0
        if args.command == "regression":
            run_regression_artifact_smoke()
            print(
                "Unqualified target-compatible artifact regression passed; "
                "all regression artifacts were discarded."
            )
            return 0
        artifacts = build_release_artifacts(
            args.output_dir,
            runtime_pin=args.runtime_pin,
            build_profile=args.build_profile,
            dependency_wheelhouse=args.dependency_wheelhouse,
        )
        print(f"Validated release artifacts written to {artifacts.directory}")
        if args.command == "all":
            smoke_fresh_install(
                artifacts,
                runtime_pin=args.runtime_pin,
                build_profile=args.build_profile,
                dependency_wheelhouse=args.dependency_wheelhouse,
            )
            print(f"Fresh non-editable install smoke passed for {CORE_VERSION}.")
        return 0
    except (ReleaseValidationError, ReleaseLegalError) as exc:
        print(f"release error: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
