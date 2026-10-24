"""Build disposable Shell inputs from one exact source and offline npm cache.

This composes the existing Shell builder and legal capture. It does not choose a
support profile, qualify a release, sign an artifact or publish an application.
"""

from __future__ import annotations

import argparse
import json
import shutil
from pathlib import Path

from tools.release_foundation.errors import ReleaseValidationError
from tools.release_foundation.process import run_process_with_logged_output
from tools.release_foundation.repository import verify_exact_pinned_worktree
from tools.release_gate_runner.materialization import materialize_pinned_checkout
from tools.release_support.identity import SOURCE_DATE_EPOCH
from tools.web_shell.distribution.web_shell_candidate_preparation import (
    _build_receipt_bytes,
    _capture_host_toolchain,
    _capture_installed_toolchain,
    _closed_environment,
)
from tools.web_shell.distribution.web_shell_offline_npm import (
    closed_npm_environment,
    install_locked_dependencies,
    run_locked_build,
)
from tools.web_shell.legal.web_shell_legal import LegalBundleSpec, build_legal_bundle
from tools.web_shell.legal.web_shell_legal_inventory import load_lock
from tools.web_shell.legal.web_shell_legal_support import capture_tree
from tools.web_shell.windows.pipeline.inputs import digest


def _copy_node_toolchain(node: Path, npm: Path, output: Path) -> tuple[Path, Path]:
    """Capture the selected Node distribution without unused command aliases."""
    source = node.parent.parent
    if (
        node != source / "bin/node"
        or npm != source / "lib/node_modules/npm/bin/npm-cli.js"
        or output.is_relative_to(source)
    ):
        raise ReleaseValidationError("Use the selected Node distribution and its bundled npm")
    target = output / "node-toolchain"
    shutil.copytree(source, target, symlinks=True)
    # Official Unix Node archives use these three convenience links. The build
    # invokes the literal node and npm-cli.js paths, so none is an executable input.
    for name, destination in {
        "npm": "../lib/node_modules/npm/bin/npm-cli.js",
        "npx": "../lib/node_modules/npm/bin/npx-cli.js",
        "corepack": "../lib/node_modules/corepack/dist/corepack.js",
    }.items():
        alias = target / "bin" / name
        if alias.is_symlink():
            if str(alias.readlink()) != destination:
                raise ReleaseValidationError("Node command alias differs from its bundled target")
            alias.unlink()
    capture_tree(target, role="Captured Node toolchain", maximum_file_bytes=512 * 1024 * 1024)
    return target / "bin/node", target / "lib/node_modules/npm/bin/npm-cli.js"


def _prime_cache(repository: Path, node: Path, npm_cli: Path, output: Path) -> Path:
    """Fill a fresh public cache; offline build and license capture recheck its SRI."""
    package = (repository / "shell/web/package.json").read_bytes()
    lock = (repository / "shell/web/package-lock.json").read_bytes()
    # The existing lock reader rejects aliases, non-registry URLs and missing SRI.
    load_lock(lock, package)
    primer, home, cache = (output / name for name in ("cache-primer", "cache-home", "npm-cache"))
    for path in (primer, home, cache):
        path.mkdir(mode=0o700)
    (primer / "package.json").write_bytes(package)
    (primer / "package-lock.json").write_bytes(lock)
    temporary = home / "tmp"
    temporary.mkdir(mode=0o700)
    environment = closed_npm_environment(home=home, temporary=temporary)
    environment["NPM_CONFIG_OFFLINE"] = "false"
    environment["NPM_CONFIG_FETCH_RETRIES"] = "0"
    for name in ("USERCONFIG", "GLOBALCONFIG"):
        config = home / name.lower()
        config.write_bytes(b"")
        environment["NPM_CONFIG_" + name] = str(config)
    with (output / "cache-fill.log").open("xb") as log:
        result = run_process_with_logged_output(
            [
                str(node),
                str(npm_cli),
                "ci",
                "--cache",
                str(cache),
                "--ignore-scripts",
                "--no-audit",
                "--no-fund",
            ],
            cwd=primer,
            environment=environment,
            timeout_seconds=180,
            label="Public Shell dependency cache",
            log_descriptor=log.fileno(),
            maximum_stdout_bytes=1024 * 1024,
            maximum_stderr_bytes=1024 * 1024,
            heartbeat_seconds=30,
            heartbeat=lambda *_: print("PUBLIC_NPM_CACHE_DOWNLOAD_RUNNING", flush=True),
        )
    if result.returncode:
        raise ReleaseValidationError("Public Shell cache capture failed; inspect cache-fill.log")
    return cache


def prepare(
    *,
    repository: Path,
    core_commit: str,
    node: Path,
    npm_cli: Path,
    npm_cache: Path | None,
    output: Path,
) -> dict:
    verify_exact_pinned_worktree(repository, core_commit, "Shell build source")
    node = node.resolve(strict=True)
    npm_cli = npm_cli.resolve(strict=True)
    npm_cache = npm_cache.resolve(strict=True) if npm_cache is not None else None
    output.mkdir(mode=0o700)
    phase = "toolchain"
    try:
        node, npm_cli = _copy_node_toolchain(node, npm_cli, output)
        host = _capture_host_toolchain(
            node,
            npm_cli,
            node_bytes=node.read_bytes(),
            npm_bytes=npm_cli.read_bytes(),
            workspace=output,
            capture_target=True,
            allow_linux=True,
        )
        print("NATIVE_NODE_TOOLCHAIN_OBSERVED", flush=True)
        if npm_cache is None:
            phase = "public-dependency-cache"
            npm_cache = _prime_cache(repository, node, npm_cli, output)
            print("PUBLIC_NPM_CACHE_CAPTURED", flush=True)
        phase = "source"
        checkout = materialize_pinned_checkout(
            repository,
            expected_commit=core_commit,
            role="desktop_shell",
            workspace=output,
            environment=_closed_environment(output),
        )
        print("EXACT_SHELL_SOURCE_CAPTURED", flush=True)
        web = checkout / "shell/web"
        home = output / "npm-home"
        home.mkdir(mode=0o700)
        phase = "offline-dependencies"
        modules = install_locked_dependencies(
            node_executable=node,
            npm_cli=npm_cli,
            npm_cache=npm_cache,
            web_root=web,
            private_home=home,
            log_directory=output,
        )
        installed = _capture_installed_toolchain(web, modules)
        print("OFFLINE_LOCKED_DEPENDENCIES_VERIFIED", flush=True)
        phase = "typecheck-and-build"
        dist = run_locked_build(
            node_executable=node,
            web_root=web,
            private_home=home,
            source_date_epoch=SOURCE_DATE_EPOCH,
            log_directory=output,
        )
        print("TYPECHECK_AND_SHELL_BUILD_PASSED", flush=True)
        retained = output / "retained"
        retained.mkdir(mode=0o700)
        modules.rename(retained / "node_modules")
        dist.rename(retained / "dist")
        modules, dist = retained / "node_modules", retained / "dist"
        verify_exact_pinned_worktree(checkout, core_commit, "Shell source after build")
        phase = "legal-inputs"
        legal_root = output / "legal"
        legal = build_legal_bundle(
            LegalBundleSpec(
                output=legal_root,
                source_root=checkout,
                npm_cache=npm_cache,
                node_modules=modules,
                dist_root=dist,
                source_date_epoch=SOURCE_DATE_EPOCH,
                document_namespace="https://branespace.ai/spdx/web-shell/rnd/" + core_commit,
                build_target=host.build_target,
            )
        )
        receipt = _build_receipt_bytes(
            checkout=checkout,
            dist=dist,
            legal_root=legal_root,
            expected_legal_manifest_sha256=legal.manifest_sha256,
            host=host,
            installed=installed,
        )
        receipt_path = output / "disposable-build-receipt.json"
        receipt_path.write_bytes(receipt)
        verify_exact_pinned_worktree(repository, core_commit, "Shell build source after capture")
        report = {
            "qualified": False,
            "passed": True,
            "release_published": False,
            "source_commit": core_commit,
            "node": host.node,
            "npm": host.npm,
            "build_target": host.build_target,
            "npm_cache": str(npm_cache),
            "node_modules": str(modules),
            "dist": str(dist),
            "source": str(checkout),
            "legal": str(legal_root),
            "receipt_sha256": digest(receipt_path),
        }
        (output / "result.json").write_text(json.dumps(report, indent=2) + "\n")
        return report
    except BaseException as error:
        (output / "failure.json").write_text(
            json.dumps({"qualified": False, "phase": phase, "error_type": type(error).__name__})
            + "\n"
        )
        raise


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("repository", "node", "npm-cli", "output"):
        parser.add_argument("--" + name, type=Path, required=True)
    parser.add_argument("--core-commit", required=True)
    cache = parser.add_mutually_exclusive_group(required=True)
    cache.add_argument("--npm-cache", type=Path)
    cache.add_argument("--prime-cache", action="store_true")
    arguments = vars(parser.parse_args())
    arguments.pop("prime_cache")
    print(json.dumps(prepare(**arguments)))


if __name__ == "__main__":
    main()
