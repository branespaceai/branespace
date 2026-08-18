#!/usr/bin/env python3
"""Authoritative CLI for qualified Branespace Core release artifacts."""

from __future__ import annotations

import argparse
import os
import sys
from collections.abc import Sequence
from pathlib import Path

# Direct execution sets ``sys.path[0]`` to ``tools/``.  Add the immutable
# repository root so the same qualified implementation is used by the
# documented ``python tools/release.py ...`` and module-import forms.
_REPOSITORY_ROOT = Path(__file__).resolve().parents[1]
if str(_REPOSITORY_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPOSITORY_ROOT))
sys.dont_write_bytecode = True
os.environ["PYTHONDONTWRITEBYTECODE"] = "1"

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
    run_regression_artifact_smoke,
    smoke_fresh_install,
    validate_release_compatibility_lock,
    validate_release_inputs,
    verify_clean_source_pins,
    verify_rebuild_artifacts,
    verify_release_bundle,
    verify_tag_receipt,
)
from tools.release_support.smoke import (  # noqa: E402 - direct-script path bootstrap above
    artifacts_from_directory,
)

__all__ = (
    "CORE_VERSION",
    "DEV_REQUIREMENTS",
    "SERVER_REQUIREMENTS",
    "main",
    "validate_release_inputs",
)


def _add_runtime_pin_argument(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--runtime-pin",
        required=True,
        help="exact lowercase 40-hex clean Core commit to qualify",
    )


def _add_closeout_arguments(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--closeout-repository", required=True, type=Path)
    parser.add_argument("--closeout-pin", required=True)


def _closeout_repository(args: argparse.Namespace) -> BundleRepository:
    return BundleRepository("closeout", args.closeout_repository, args.closeout_pin)


def _add_external_repository_arguments(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--agentic-engine-repository", required=True, type=Path)
    parser.add_argument("--memory-repository", required=True, type=Path)
    parser.add_argument("--macos-computer-repository", required=True, type=Path)


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Validate, build, and smoke-test Branespace Core RC artifacts."
    )
    subparsers = parser.add_subparsers(dest="command", required=True)
    validate = subparsers.add_parser(
        "validate",
        help="validate package metadata, exact host, clean runtime pin, and locks",
    )
    _add_runtime_pin_argument(validate)
    non_live = subparsers.add_parser(
        "non-live-tests",
        help="validate inventory and run exact fast and extended test lanes",
    )
    _add_runtime_pin_argument(non_live)
    non_live.add_argument("--dependency-wheelhouse", required=True, type=Path)
    non_live.add_argument("--artifact-dir", required=True, type=Path)
    subparsers.add_parser(
        "regression",
        help="run an unqualified artifact regression and discard its outputs",
    )
    for name, help_text in (
        ("build", "build and inspect wheel/sdist artifacts"),
        ("all", "build artifacts and run the fresh-install smoke"),
    ):
        command = subparsers.add_parser(name, help=help_text)
        _add_runtime_pin_argument(command)
        command.add_argument("--dependency-wheelhouse", required=True, type=Path)
        command.add_argument(
            "--output-dir",
            required=True,
            type=Path,
            help="new directory that will receive immutable release artifacts",
        )
    smoke = subparsers.add_parser("smoke", help="smoke an existing artifact directory")
    _add_runtime_pin_argument(smoke)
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
    verify_rebuild = subparsers.add_parser(
        "verify-rebuild",
        help="rebuild exact R and compare both archives to the final lock",
    )
    _add_runtime_pin_argument(verify_rebuild)
    verify_rebuild.add_argument("--compatibility-lock", required=True, type=Path)
    verify_rebuild.add_argument("--dependency-wheelhouse", required=True, type=Path)
    verify_rebuild.add_argument("--output-dir", required=True, type=Path)
    install_dev = subparsers.add_parser(
        "install-dependencies",
        help="install the exact offline dev-lock closure into a fresh environment",
    )
    _add_runtime_pin_argument(install_dev)
    install_dev.add_argument("--dependency-wheelhouse", required=True, type=Path)
    install_dev.add_argument("--python", required=True, type=Path)
    install_server = subparsers.add_parser(
        "install-server",
        help="install the exact L-bound Core server closure into a fresh environment",
    )
    _add_runtime_pin_argument(install_server)
    install_server.add_argument("--compatibility-lock", required=True, type=Path)
    install_server.add_argument("--dependency-wheelhouse", required=True, type=Path)
    install_server.add_argument("--artifact-dir", required=True, type=Path)
    install_server.add_argument("--python", required=True, type=Path)
    create_lock = subparsers.add_parser(
        "create-lock",
        help="derive and atomically publish the canonical compatibility lock",
    )
    _add_runtime_pin_argument(create_lock)
    create_lock.add_argument("--agentic-engine-repository", required=True, type=Path)
    create_lock.add_argument("--agentic-engine-pin", required=True)
    create_lock.add_argument("--memory-repository", required=True, type=Path)
    create_lock.add_argument("--memory-pin", required=True)
    create_lock.add_argument("--macos-computer-repository", required=True, type=Path)
    create_lock.add_argument("--macos-computer-pin", required=True)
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
    _add_runtime_pin_argument(run_gate)
    run_gate.add_argument("--gate", required=True)
    run_gate.add_argument("--compatibility-lock", required=True, type=Path)
    run_gate.add_argument("--evidence-dir", required=True, type=Path)
    run_gate.add_argument("--diagnostic-dir", required=True, type=Path)
    run_gate.add_argument("--dependency-wheelhouse", required=True, type=Path)
    run_gate.add_argument("--runtime-python", required=True, type=Path)
    run_gate.add_argument("--external-python", required=True, type=Path)
    _add_external_repository_arguments(run_gate)
    run_gate.add_argument("--artifact-dir", type=Path)
    run_gate.add_argument("--verified-rebuild-dir", type=Path)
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
        help="verify exact R/E/M/C pins with no tracked, untracked, or ignored bytes",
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
    bundle.add_argument("--agentic-engine-repository", required=True, type=Path)
    bundle.add_argument("--agentic-engine-pin", required=True)
    bundle.add_argument("--memory-repository", required=True, type=Path)
    bundle.add_argument("--memory-pin", required=True)
    bundle.add_argument("--macos-computer-repository", required=True, type=Path)
    bundle.add_argument("--macos-computer-pin", required=True)
    bundle.add_argument("--output-dir", required=True, type=Path)
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = _build_parser().parse_args(argv)
    try:
        if args.command == "validate":
            validate_release_inputs(runtime_pin=args.runtime_pin)
            print(f"Branespace Core {CORE_VERSION} release inputs are valid.")
            return 0
        if args.command == "non-live-tests":
            run_non_live_release_tests(
                runtime_pin=args.runtime_pin,
                dependency_wheelhouse=args.dependency_wheelhouse,
                artifact_directory=args.artifact_dir,
            )
            print("Exact Core fast and extended non-live test lanes passed.")
            return 0
        if args.command == "smoke":
            artifacts = artifacts_from_directory(args.artifact_dir)
            smoke_fresh_install(
                artifacts,
                runtime_pin=args.runtime_pin,
                dependency_wheelhouse=args.dependency_wheelhouse,
            )
            print(f"Fresh non-editable install smoke passed for {CORE_VERSION}.")
            return 0
        if args.command == "agentic-engine-tests":
            run_agentic_engine_test_suite(
                runtime_pin=args.runtime_pin,
                dependency_wheelhouse=args.dependency_wheelhouse,
                artifact_directory=args.artifact_dir,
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
        if args.command == "verify-rebuild":
            artifacts = verify_rebuild_artifacts(
                args.output_dir,
                compatibility_lock=args.compatibility_lock,
                runtime_pin=args.runtime_pin,
                dependency_wheelhouse=args.dependency_wheelhouse,
            )
            print(f"Exact lock-matching rebuild written to {artifacts.directory}.")
            return 0
        if args.command == "install-dependencies":
            python = install_dependencies(
                runtime_pin=args.runtime_pin,
                dependency_wheelhouse=args.dependency_wheelhouse,
                python=args.python,
            )
            print(f"Exact development dependencies installed into {python.parent.parent}.")
            return 0
        if args.command == "install-server":
            python = install_server_environment(
                runtime_pin=args.runtime_pin,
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
                agentic_engine_repository=args.agentic_engine_repository,
                agentic_engine_pin=args.agentic_engine_pin,
                memory_repository=args.memory_repository,
                memory_pin=args.memory_pin,
                macos_computer_repository=args.macos_computer_repository,
                macos_computer_pin=args.macos_computer_pin,
                artifact_directory=args.artifact_dir,
                ollama_base_url=args.ollama_base_url,
                inference_model_id=args.inference_model,
                embedding_source_model_id=args.embedding_source_model,
                embedding_target_model_id=args.embedding_target_model,
            )
            print(f"Canonical compatibility lock written to {output}.")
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
                agentic_engine_repository=args.agentic_engine_repository,
                memory_repository=args.memory_repository,
                macos_computer_repository=args.macos_computer_repository,
                artifact_directory=args.artifact_dir,
                verified_rebuild_directory=args.verified_rebuild_dir,
            )
            print(f"Canonical direct-gate evidence written to {output}.")
            return 0
        if args.command == "create-audit":
            output = create_acceptance_audit(
                args.output,
                compatibility_lock=args.compatibility_lock,
                evidence_directory=args.evidence_dir,
                runtime_pin=args.runtime_pin,
                agentic_engine_repository=args.agentic_engine_repository,
                memory_repository=args.memory_repository,
                macos_computer_repository=args.macos_computer_repository,
            )
            print(f"Canonical acceptance audit written to {output}.")
            return 0
        if args.command == "verify-clean-pins":
            verify_clean_source_pins(
                runtime_pin=args.runtime_pin,
                compatibility_lock=args.compatibility_lock,
                agentic_engine_repository=args.agentic_engine_repository,
                memory_repository=args.memory_repository,
                macos_computer_repository=args.macos_computer_repository,
            )
            print("Exact R/E/M/C source pins are clean, including ignored material.")
            return 0
        if args.command == "create-tag-receipt":
            output = create_tag_receipt(
                args.output,
                bundle_root=args.bundle_root,
                runtime_pin=args.runtime_pin,
                closeout=_closeout_repository(args),
                agentic_engine_repository=args.agentic_engine_repository,
                memory_repository=args.memory_repository,
                macos_computer_repository=args.macos_computer_repository,
                tag_name=args.tag,
            )
            print(f"Canonical tag receipt written to {output}; no tag was created.")
            return 0
        if args.command == "verify-tag-receipt":
            verify_tag_receipt(
                args.bundle_root,
                runtime_pin=args.runtime_pin,
                closeout=_closeout_repository(args),
                agentic_engine_repository=args.agentic_engine_repository,
                memory_repository=args.memory_repository,
                macos_computer_repository=args.macos_computer_repository,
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
                agentic_engine_repository=args.agentic_engine_repository,
                memory_repository=args.memory_repository,
                macos_computer_repository=args.macos_computer_repository,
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
            dependency_wheelhouse=args.dependency_wheelhouse,
        )
        print(f"Validated release artifacts written to {artifacts.directory}")
        if args.command == "all":
            smoke_fresh_install(
                artifacts,
                runtime_pin=args.runtime_pin,
                dependency_wheelhouse=args.dependency_wheelhouse,
            )
            print(f"Fresh non-editable install smoke passed for {CORE_VERSION}.")
        return 0
    except ReleaseValidationError as exc:
        print(f"release error: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
