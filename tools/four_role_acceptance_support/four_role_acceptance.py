#!/usr/bin/env python3
"""Run the exact locked four-role local production acceptance gate."""

from __future__ import annotations

import argparse
import os
import sys
from collections.abc import Sequence
from datetime import UTC, datetime
from pathlib import Path

sys.dont_write_bytecode = True

if __package__ in {None, ""}:
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from tools.four_role_acceptance_support.acceptance_lock import (  # noqa: E402
    FourRoleLock,
    load_four_role_lock,
    validate_catalog_digests,
    validate_catalog_evidence,
)
from tools.four_role_acceptance_support.base import (  # noqa: E402
    DEFAULT_PLUGIN_REPOSITORIES_ROOT,
    REPOSITORY_ROOT,
    SEED_MOVE_TYPES,
    WORKFLOW_MOVE_TYPES,
    AcceptanceConfig,
    AcceptanceOutcome,
    ContentMarkers,
    FourRoleAcceptanceError,
    RepositoryPin,
    canonical_directory,
)
from tools.four_role_acceptance_support.catalog import (  # noqa: E402
    current_role_catalog_digests,
    current_runtime_catalog_digest,
    isolated_workspace,
    materialize_clean_checkouts,
    preflight_runtime,
    stage_catalog,
    validate_ollama_client_executable,
    verify_all_repository_pins,
)
from tools.four_role_acceptance_support.cli import (  # noqa: E402
    initialize_live_home,
    inspect_sequential_cli,
    invoke_sequential_cli,
    start_revectorization,
)
from tools.four_role_acceptance_support.environment import (  # noqa: E402
    RuntimeEnvironmentSnapshot,
    require_runtime_environment_current,
    validate_installed_runtime,
)
from tools.four_role_acceptance_support.evidence import (  # noqa: E402
    assert_all_sqlite_integrity,
    assert_core_lifecycle_rows,
    assert_fact_retained,
    assert_memory_scope_empty,
    assert_private_content_boundary,
    inspect_promoted_generation,
)
from tools.four_role_acceptance_support.evidence_transaction import (  # noqa: E402
    recover_four_role_evidence_directory,
)
from tools.four_role_acceptance_support.http_surface import (  # noqa: E402
    invoke_sequential_http,
)
from tools.four_role_acceptance_support.report import (  # noqa: E402
    prepare_four_role_evidence,
    publish_four_role_evidence,
)


def _argument_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--compatibility-lock",
        required=True,
        help="External final canonical branespace.release_compatibility_lock.v1 file.",
    )
    parser.add_argument("--core-repo", default=str(REPOSITORY_ROOT))
    parser.add_argument(
        "--ollama-provider-repo",
        default=str(DEFAULT_PLUGIN_REPOSITORIES_ROOT / "provider.ollama"),
    )
    parser.add_argument(
        "--public-text-link-filter-repo",
        default=str(DEFAULT_PLUGIN_REPOSITORIES_ROOT / "provider.public_text_link_filter"),
    )
    parser.add_argument(
        "--agentic-engine-repo",
        default=str(DEFAULT_PLUGIN_REPOSITORIES_ROOT / "agentic_engine"),
    )
    parser.add_argument(
        "--memory-repo",
        default=str(DEFAULT_PLUGIN_REPOSITORIES_ROOT / "memory"),
    )
    parser.add_argument(
        "--computer-repo",
        default=str(DEFAULT_PLUGIN_REPOSITORIES_ROOT / "agentic_computer_resource_local"),
    )
    parser.add_argument(
        "--python",
        required=True,
        help="Exact fresh non-editable Branespace artifact-environment Python.",
    )
    parser.add_argument(
        "--dependency-wheelhouse",
        required=True,
        help="Exact closed local development-lock and qualified-pip wheelhouse.",
    )
    parser.add_argument(
        "--evidence-dir",
        required=True,
        help="Existing private directory for nine atomic no-replace gate evidence files.",
    )
    parser.add_argument(
        "--workspace",
        default=None,
        help="New empty workspace path. A secure temporary directory is used by default.",
    )
    parser.add_argument(
        "--keep-workspace",
        action="store_true",
        help="Keep the newly created isolated workspace after the gate.",
    )
    return parser


def _config_from_args(
    args: argparse.Namespace,
    *,
    workspace: Path,
    lock: FourRoleLock,
) -> AcceptanceConfig:
    core_repo = canonical_directory(Path(args.core_repo), label="Core repository")
    if not Path(__file__).resolve().is_relative_to(core_repo):
        raise FourRoleAcceptanceError("Live harness must execute from the pinned Core repository.")
    python = Path(sys.executable).absolute()
    requested_python = Path(args.python).expanduser().absolute()
    if requested_python != python or not python.is_file() or not os.access(python, os.X_OK):
        raise FourRoleAcceptanceError("Branespace Python is unavailable.")
    return AcceptanceConfig(
        core=RepositoryPin("Core", core_repo, lock.core_commit),
        ollama_provider=RepositoryPin(
            "Ollama provider",
            canonical_directory(
                Path(args.ollama_provider_repo),
                label="Ollama provider repository",
            ),
            lock.ollama_provider_commit,
        ),
        public_text_link_filter=RepositoryPin(
            "public-text link filter",
            canonical_directory(
                Path(args.public_text_link_filter_repo),
                label="public-text link-filter repository",
            ),
            lock.public_text_link_filter_commit,
        ),
        agentic_engine=RepositoryPin(
            "Agentic Engine",
            canonical_directory(
                Path(args.agentic_engine_repo),
                label="Agentic Engine repository",
            ),
            lock.agentic_engine_commit,
        ),
        memory=RepositoryPin(
            "Memory",
            canonical_directory(Path(args.memory_repo), label="Memory repository"),
            lock.memory_commit,
        ),
        computer=RepositoryPin(
            "macOS computer provider",
            canonical_directory(Path(args.computer_repo), label="computer repository"),
            lock.computer_commit,
        ),
        python=python,
        dependency_wheelhouse=canonical_directory(
            Path(args.dependency_wheelhouse),
            label="dependency wheelhouse",
        ),
        ollama_base_url=lock.ollama_base_url,
        source_embedding_model_id=lock.source_embedding_model.model_id,
        source_embedding_model_digest=lock.source_embedding_model.manifest_sha256.removeprefix(
            "sha256:"
        ),
        workspace=workspace,
        memory_scope_id=lock.memory_scope_id,
        memory_plugin_id=lock.memory_plugin_id,
        memory_recall_provider_id=lock.memory_recall_provider_id,
        memory_observe_provider_id=lock.memory_observe_provider_id,
    )


def _require_authority_interpreter() -> None:
    if not (
        sys.flags.isolated
        and sys.flags.no_site
        and sys.flags.dont_write_bytecode
        and sys.dont_write_bytecode
    ):
        raise FourRoleAcceptanceError("Live harness authority requires Python -I -S -B isolation.")


def run_acceptance(
    config: AcceptanceConfig,
    *,
    lock: FourRoleLock,
    markers: ContentMarkers | None = None,
) -> tuple[AcceptanceOutcome, RuntimeEnvironmentSnapshot]:
    source_dimensions = lock.source_embedding_model.dimensions
    target_dimensions = lock.target_embedding_model.dimensions
    if source_dimensions is None or target_dimensions is None:
        raise FourRoleAcceptanceError("Locked embedding dimensions are incomplete.")

    print("[1/9] exact lock, repositories, host, Ollama, and models")
    verify_all_repository_pins(config)
    runtime_snapshot = validate_installed_runtime(config, lock=lock)
    actual_source_dimensions, actual_target_dimensions, ollama_client_snapshot = preflight_runtime(
        config,
        expected_ollama_client_version=lock.ollama_client_version,
        expected_ollama_server_version=lock.ollama_server_version,
        expected_ollama_client_path=lock.ollama_client_executable_path,
        expected_ollama_client_sha256=lock.ollama_client_executable_sha256,
        expected_source_dimensions=source_dimensions,
        expected_target_dimensions=target_dimensions,
    )

    print("[2/9] pinned manifest-whitelist catalogs and locked plugin activation")
    catalog = stage_catalog(config)
    validate_catalog_evidence(lock, catalog)
    source_settings_revision = initialize_live_home(
        config,
        locked_plugins=lock.plugins,
    )
    assert_memory_scope_empty(config)
    markers = markers or ContentMarkers.create(computer_cwd=config.computer_cwd)

    print("[3/9] empty-scope CLI seed and terminal Observe")
    seed = invoke_sequential_cli(
        config,
        goal=markers.seed_goal,
        expected_move_types=SEED_MOVE_TYPES,
        expected_marker=None,
    )
    inspect_sequential_cli(config, seed)
    assert_fact_retained(config, marker=markers.marker)

    print("[4/9] restarted CLI Recall and computer-model-computer")
    cli_recall = invoke_sequential_cli(
        config,
        goal=markers.workflow_goal,
        expected_move_types=WORKFLOW_MOVE_TYPES,
        expected_marker=markers.marker,
    )
    inspect_sequential_cli(config, cli_recall)

    print("[5/9] authenticated HTTP lock projection, approval, Run, and retry")
    http_run, http_secrets = invoke_sequential_http(
        config,
        goal=markers.workflow_goal,
        expected_marker=markers.marker,
        idempotency_key=markers.http_idempotency_key,
        locked_plugins=lock.plugins,
        locked_sidecars=lock.provider_sidecars,
    )
    inspect_sequential_cli(config, http_run)

    print("[6/9] qwen3-embedding:4b to qwen3-embedding:0.6b promotion")
    revectorization_job_id, target_settings_revision = start_revectorization(
        config,
        source_settings_revision=source_settings_revision,
    )
    generation = inspect_promoted_generation(
        config,
        revectorization_job_id=revectorization_job_id,
        target_settings_revision=target_settings_revision,
        expected_source_dimensions=actual_source_dimensions,
        expected_target_dimensions=actual_target_dimensions,
    )

    print("[7/9] post-promotion restarted CLI Recall")
    post_revectorization = invoke_sequential_cli(
        config,
        goal=markers.workflow_goal,
        expected_move_types=WORKFLOW_MOVE_TYPES,
        expected_marker=markers.marker,
    )
    inspect_sequential_cli(config, post_revectorization)

    print("[8/9] durable metadata, private-content boundary, and SQLite integrity")
    identities = (seed, cli_recall, http_run, post_revectorization)
    assert_core_lifecycle_rows(
        config,
        identities=identities,
        revectorization_job_id=revectorization_job_id,
    )
    assert_private_content_boundary(
        config,
        private_values=(
            markers.marker,
            markers.fact,
            markers.seed_goal,
            markers.workflow_goal,
            markers.first_computer_prompt,
            *http_secrets,
        ),
        http_idempotency_key=markers.http_idempotency_key,
    )
    sqlite_count = assert_all_sqlite_integrity(config.home)

    print("[9/9] final source-pin and catalog custody")
    verify_all_repository_pins(config)
    validate_installed_runtime(
        config,
        lock=lock,
        expected_snapshot=runtime_snapshot,
    )
    role_catalog_digests = current_role_catalog_digests(config)
    validate_catalog_digests(lock, role_catalog_digests)
    if current_runtime_catalog_digest(config) != catalog.combined_tree_sha256:
        raise FourRoleAcceptanceError("Runtime plugin catalog changed during acceptance.")
    validate_ollama_client_executable(
        expected_path=lock.ollama_client_executable_path,
        expected_sha256=lock.ollama_client_executable_sha256,
        expected_snapshot=ollama_client_snapshot,
    )
    return (
        AcceptanceOutcome(
            compatibility_lock_sha256=lock.sha256,
            catalog_sha256=catalog.combined_tree_sha256,
            role_catalog_sha256=role_catalog_digests,
            fact_sha256=markers.fact_sha256,
            cli_seed=seed,
            cli_recall=cli_recall,
            http_run=http_run,
            post_revectorization=post_revectorization,
            revectorization_job_id=revectorization_job_id,
            source_vector_space_digest=generation.source_vector_space_digest,
            source_dimensions=generation.source_dimensions,
            target_vector_space_digest=generation.target_vector_space_digest,
            target_dimensions=generation.target_dimensions,
            sqlite_database_count=sqlite_count,
        ),
        runtime_snapshot,
    )


def main(argv: Sequence[str] | None = None) -> int:
    args = _argument_parser().parse_args(argv)
    started_at_utc = _utc_timestamp()
    try:
        _require_authority_interpreter()
        evidence_directory = Path(args.evidence_dir).expanduser()
        recover_four_role_evidence_directory(evidence_directory)
        compatibility_lock = Path(args.compatibility_lock).expanduser()
        lock = load_four_role_lock(compatibility_lock)
        with isolated_workspace(
            configured=args.workspace,
            keep=args.keep_workspace,
        ) as workspace:
            source_config = _config_from_args(args, workspace=workspace, lock=lock)
            config = materialize_clean_checkouts(source_config)
            outcome, runtime_snapshot = run_acceptance(config, lock=lock)
        verify_all_repository_pins(source_config)
        procedure_registry = (
            source_config.core.repository
            / "docs/release/qualification/0.1.0rc1-acceptance-procedures.json"
        )
        prepared = prepare_four_role_evidence(
            compatibility_lock=compatibility_lock,
            procedure_registry=procedure_registry,
            lock=lock,
            outcome=outcome,
            started_at_utc=started_at_utc,
            completed_at_utc=_utc_timestamp(),
        )
        published = publish_four_role_evidence(
            evidence_directory,
            prepared=prepared,
            compatibility_lock=compatibility_lock,
            procedure_registry=procedure_registry,
            require_runtime_current=lambda: require_runtime_environment_current(runtime_snapshot),
        )
        print("Four-role production acceptance: PASS")
        print(f"compatibility_lock_sha256: {outcome.compatibility_lock_sha256}")
        print(f"catalog_sha256: {outcome.catalog_sha256}")
        print(f"fact_sha256: {outcome.fact_sha256}")
        print(f"cli_seed_job_id: {outcome.cli_seed.job_id}")
        print(f"cli_recall_job_id: {outcome.cli_recall.job_id}")
        print(f"http_job_id: {outcome.http_run.job_id}")
        print(f"post_revectorization_job_id: {outcome.post_revectorization.job_id}")
        print(f"revectorization_job_id: {outcome.revectorization_job_id}")
        print(f"source_vector_space_digest: {outcome.source_vector_space_digest}")
        print(f"target_vector_space_digest: {outcome.target_vector_space_digest}")
        print(f"sqlite_database_count: {outcome.sqlite_database_count}")
        print("private_memory_content_boundary: pass")
        print("http_duplicate_suppression: pass")
        print("sqlite_integrity: pass")
        print(f"acceptance_evidence_file_count: {len(published)}")
        return 0
    except KeyboardInterrupt:
        print("Four-role production acceptance interrupted.", file=sys.stderr)
        return 130
    except FourRoleAcceptanceError as exc:
        print(f"Four-role production acceptance failed: {exc}", file=sys.stderr)
        return 1


def _utc_timestamp() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds").replace("+00:00", "Z")


if __name__ == "__main__":
    raise SystemExit(main())
