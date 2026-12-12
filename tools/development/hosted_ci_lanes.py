"""Bootstrap and execute hosted GitHub Actions CI test lanes (`Step 2E-A.1`)."""

from __future__ import annotations

import argparse
import ctypes
import errno
import hashlib
import json
import os
import platform
import re
import subprocess
import sys
import tempfile
import textwrap
import time
import tomllib
import urllib.request
from pathlib import Path

from branespace import __version__
from tools.release_foundation.bundle_io import MAX_RELEASE_INPUT_BYTES
from tools.release_foundation.python_wheel import (
    QUALIFIED_PIP_VERSION,
    QUALIFIED_PIP_WHEEL_FILENAME,
    QUALIFIED_PIP_WHEEL_SHA256,
)
from tools.release_gate_runner.nonlive_tests import worker_environment
from tools.repository.repository_paths import REPOSITORY_ROOT
from tools.web_shell.linux.python_archive import extract_runtime
from tools.web_shell.linux.python_input import PYTHON_VERSION, input_for_architecture

EXPECTED_PORTABLE_LINUX_X86_64_PYTHON_SHA256 = (
    "1fd534136499c05c3031d9453d279b257e225072341c68a1d0c4b30b96dc5d17"
)
PLUGIN_ONLY_PACKAGES = frozenset({"numkong", "numpy", "usearch"})

GOLDEN_SMOKE_TARGETS = (
    "tests.integration.onboarding.test_end_to_end_first_turn_journeys.EndToEndFirstTurnOnboardingJourneysTests.test_cloud_only_anthropic_openai_reselection_completes_first_conversation_turn",
    "tests.integration.onboarding.test_end_to_end_first_turn_journeys.EndToEndFirstTurnOnboardingJourneysTests.test_single_server_chat_only_turn_upgrades_in_place_to_full_setup_and_second_turn",
    "tests.integration.extensions.authorization.catalog.test_oauth_mcp.OAuthMcpCatalogTests.test_catalog_refreshes_before_reserving_and_uses_the_new_access_token_once",
    "tests.integration.extensions.mcp_gateway.transport.test_bearer_custody.McpBearerCustodyGatewayTests.test_real_staged_catalog_pages_and_invoke_join_both_host_admissions_with_one_vault_read",
    "tests.integration.substrate.restore.sqlite.test_personal_browser_recovery.PersonalBrowserRecoveryTests.test_real_pairing_and_renewal_after_native_restore_and_normal_restart",
    "tests.integration.memory.recall.test_memory_recall_revalidation.MemoryRecallRevalidationTests.test_exact_memory_grant_revoked_at_final_reveal_denies_response",
    "tests.unit.app.development.test_development_supervisor_process.DevelopmentSupervisorProcessTests.test_actual_connection_plugin_rollover_drains_pending_browser_reads",
)

DARWIN_FAST_TARGETS = (
    "tests.unit.release.web_shell_delivery.posix.test_macos_delivery.MacOSInstallerTests",
    "tests.unit.release.web_shell_delivery.posix.test_macos_updates",
    "tests.unit.release.linux_runtime.test_desktop_protocol",
    "tests.unit.app.desktop.test_bundles",
    "tests.unit.app.desktop.test_management",
    "tests.unit.app.inspection.test_legacy_workspace",
    "tests.unit.connections.test_oauth_writer_owner",
    "tests.unit.release.web_shell_delivery.posix.test_native_application_guard",
    "tests.unit.release.web_shell_distribution.test_desktop_app",
    "tests.unit.substrate.storage.recovery.test_sqlserver_media.SQLServerSharedMediaTests.test_acl_grant_cannot_override_the_configured_private_group",
)


def _locks_root(repo_root: Path = REPOSITORY_ROOT) -> Path:
    if Path(__version__).name != __version__ or __version__ in {"", ".", ".."}:
        raise ValueError(f"invalid Core version coordinate: {__version__!r}")
    return repo_root / "docs" / "release" / "locks" / __version__


def write_qualified_pip_requirement(output: Path) -> None:
    output.write_text(
        f"pip=={QUALIFIED_PIP_VERSION} --hash=sha256:{QUALIFIED_PIP_WHEEL_SHA256}\n",
        encoding="utf-8",
    )


def prepare_fast_requirements(*, output: Path, pip_output: Path) -> None:
    if sys.platform != "linux" or sys.version_info[:3] != (3, 14, 5):
        raise RuntimeError(f"unexpected fast bootstrap host: {sys.platform} {sys.version}")
    lock = tomllib.loads((_locks_root() / "pylock.dev-macos-arm64-py314.toml").read_text("utf-8"))
    output.write_text(
        "".join(
            f"{pkg['name']}=={pkg['version']}\n"
            for pkg in lock["packages"]
            if pkg["name"].lower() not in PLUGIN_ONLY_PACKAGES
        ),
        encoding="utf-8",
    )
    write_qualified_pip_requirement(pip_output)


def prepare_golden_selection(*, requirements_output: Path, pip_output: Path) -> str:
    if sys.platform != "linux" or sys.version_info[:3] != (3, 14, 5):
        raise RuntimeError(f"unexpected golden bootstrap host: {sys.platform} {sys.version}")
    locks = _locks_root()
    catalog = json.loads((locks / "official-plugin-archives.json").read_bytes())
    if catalog.get("coreVersion") != __version__:
        raise ValueError("official-plugin-archives.json coreVersion mismatch")
    if catalog.get("pluginRepository") != "https://github.com/branespaceai/branespace_plugins":
        raise ValueError("unexpected pluginRepository in official-plugin-archives.json")
    plugins_sha = str(catalog.get("pluginCommit", ""))
    if not re.fullmatch(r"[0-9a-f]{40}", plugins_sha):
        raise ValueError("invalid pluginCommit in official-plugin-archives.json")
    lock = tomllib.loads((locks / "pylock.dev-macos-arm64-py314.toml").read_text("utf-8"))
    requirements_output.write_text(
        "".join(f"{pkg['name']}=={pkg['version']}\n" for pkg in lock["packages"]),
        encoding="utf-8",
    )
    write_qualified_pip_requirement(pip_output)
    return plugins_sha


def _sha256_file(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def ensure_portable_linux_python_archive(
    *,
    cache_dir: Path,
    architecture: str = "x86_64",
) -> Path:
    target = input_for_architecture(architecture)
    cache_dir.mkdir(parents=True, exist_ok=True)
    cached = (
        cache_dir / f"cpython-{PYTHON_VERSION}-{architecture}-{target.source_sha256[:12]}.tar.zst"
    )
    if cached.is_file() and not cached.is_symlink() and cached.lstat().st_nlink == 1:
        if _sha256_file(cached) == target.source_sha256:
            cached.chmod(0o600)
            return cached
        cached.unlink()
    elif cached.exists() or cached.is_symlink():
        cached.unlink()
    tmp_archive = cache_dir / f".download-{os.getpid()}-{time.monotonic_ns()}.tar.zst"
    digest = hashlib.sha256()
    try:
        with (
            urllib.request.urlopen(target.source_url, timeout=60) as source,
            tmp_archive.open("xb") as out,
        ):
            total = 0
            while chunk := source.read(1024 * 1024):
                total += len(chunk)
                if total > MAX_RELEASE_INPUT_BYTES:
                    raise ValueError(
                        "portable Linux CPython archive exceeds MAX_RELEASE_INPUT_BYTES"
                    )
                digest.update(chunk)
                out.write(chunk)
        if digest.hexdigest() != target.source_sha256:
            raise ValueError("portable Linux CPython archive SHA-256 mismatch")
        tmp_archive.chmod(0o600)
        os.replace(tmp_archive, cached)
    finally:
        if tmp_archive.exists():
            tmp_archive.unlink()
    return cached


def prepare_portable_workspace_parent(workspace_parent: Path) -> Path:
    expanded = workspace_parent.expanduser()
    if expanded.name in {"", ".", ".."}:
        raise ValueError(f"unsafe workspace_parent name: {workspace_parent}")
    if os.path.lexists(expanded):
        raise FileExistsError(f"workspace_parent must not already exist: {workspace_parent}")
    parent = expanded.parent
    if parent.is_symlink():
        raise ValueError(f"workspace_parent parent must not be a symlink: {parent}")
    canonical_base = parent.resolve(strict=True)
    target_parent = canonical_base / expanded.name
    if os.path.lexists(target_parent):
        raise FileExistsError(f"workspace_parent already exists: {target_parent}")
    target_parent.mkdir(mode=0o700, exist_ok=False)
    target_parent.chmod(0o700)
    return target_parent


def bootstrap_portable_linux_python(*, workspace_parent: Path, cache_dir: Path) -> Path:
    if sys.platform != "linux" or platform.machine() != "x86_64":
        raise RuntimeError("portable Linux x86_64 CPython requires Linux x86_64 host")
    resolved_parent = prepare_portable_workspace_parent(workspace_parent)
    archive = ensure_portable_linux_python_archive(cache_dir=cache_dir, architecture="x86_64")
    runtime_dir = resolved_parent / "runtime"
    extract_runtime(archive, runtime_dir, architecture="x86_64")
    binary = runtime_dir / "bin" / "python3.14"
    observed = _sha256_file(binary)
    if observed != EXPECTED_PORTABLE_LINUX_X86_64_PYTHON_SHA256:
        raise RuntimeError(
            f"extracted portable python3.14 digest mismatch: {observed} != "
            f"{EXPECTED_PORTABLE_LINUX_X86_64_PYTHON_SHA256}"
        )
    return binary


def verify_installed_core_isolation(
    python_executable: str,
    *,
    cwd: Path,
    env: dict[str, str],
    require_plugin_wheels: bool,
) -> None:
    probe = textwrap.dedent(
        f"""
        import branespace
        import pyodbc
        import sys
        from pathlib import Path

        prefix = Path(sys.prefix).resolve()
        brane_path = Path(branespace.__file__).resolve()
        assert brane_path.is_relative_to(prefix), (brane_path, prefix)
        assert Path(pyodbc.__file__).resolve().is_relative_to(prefix)
        if {require_plugin_wheels!r}:
            import numpy
            import usearch
            assert Path(numpy.__file__).resolve().is_relative_to(prefix)
            assert Path(usearch.__file__).resolve().is_relative_to(prefix)
        """
    )
    completed = subprocess.run(
        [python_executable, "-I", "-B", "-c", probe],
        cwd=cwd,
        env=env,
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        check=False,
    )
    if completed.returncode != 0:
        detail = (completed.stderr or completed.stdout or "").strip()[-400:]
        raise RuntimeError(
            f"isolated installed-package check failed (exit {completed.returncode}): {detail}"
        )


def run_golden_smoke(*, plugins_sha: str, require_linux_portable: bool) -> int:
    inner = textwrap.dedent(
        f"""
        import hashlib
        import importlib
        import os
        import sys
        import unittest
        from pathlib import Path

        import branespace

        TARGETS = {GOLDEN_SMOKE_TARGETS!r}
        REQUIRE_LINUX_PORTABLE = {require_linux_portable!r}
        EXPECTED_EXE_SHA256 = {EXPECTED_PORTABLE_LINUX_X86_64_PYTHON_SHA256!r}

        checkout_root = Path.cwd().resolve()
        assert Path(branespace.__file__).resolve() == checkout_root / "branespace" / "__init__.py", (
            branespace.__file__,
            checkout_root,
        )

        if REQUIRE_LINUX_PORTABLE:
            assert sys.platform == "linux", sys.platform
            assert sys.version_info[:3] == (3, 14, 8), sys.version
            with open("/proc/self/exe", "rb") as stream:
                exe_sha = hashlib.file_digest(stream, "sha256").hexdigest()
            assert exe_sha == EXPECTED_EXE_SHA256, exe_sha
            import numpy, pyodbc, usearch
            prefix = Path(sys.prefix).resolve()
            for wheel_mod in (numpy, pyodbc, usearch):
                assert Path(wheel_mod.__file__).resolve().is_relative_to(prefix), wheel_mod.__file__
            plugin_dir = (
                Path.cwd().parent
                / "branespace_plugins"
                / "agentic_computer_resource_local"
                / "plugins"
                / "provider.computer.local_linux"
            ).resolve()
            assert plugin_dir.is_dir(), plugin_dir
            sys.path.insert(0, str(plugin_dir))
            try:
                rt = importlib.import_module("branespace_computer_local_linux.runtime")
                ln = importlib.import_module("branespace_computer_local_linux.launch")
                rs = importlib.import_module("branespace_computer_local_linux.resources")
                rt._require_supported_host()
                assert ln._qualified_popen_launch_implementation() is True
                assert rs.resolve_local_linux_current_user_resource().platform_family == "linux"
            finally:
                sys.path.remove(str(plugin_dir))
                for mod_name in list(sys.modules):
                    if mod_name == "branespace_computer_local_linux" or mod_name.startswith(
                        "branespace_computer_local_linux."
                    ):
                        del sys.modules[mod_name]

        assert len(TARGETS) == 7 and len(set(TARGETS)) == 7, TARGETS
        suite = unittest.defaultTestLoader.loadTestsFromNames(TARGETS)
        assert not unittest.defaultTestLoader.errors, unittest.defaultTestLoader.errors

        def _iter_ids(group):
            for item in group:
                if isinstance(item, unittest.TestSuite):
                    yield from _iter_ids(item)
                else:
                    yield item.id()

        discovered_ids = tuple(_iter_ids(suite))
        assert discovered_ids == TARGETS, (discovered_ids, TARGETS)
        result = unittest.TextTestRunner(verbosity=2).run(suite)
        if (
            not result.wasSuccessful()
            or result.testsRun != len(TARGETS)
            or result.skipped
            or result.expectedFailures
            or result.unexpectedSuccesses
        ):
            raise SystemExit(1)
        """
    )
    start = time.monotonic()
    with tempfile.TemporaryDirectory(prefix="brane-golden-smoke-", dir="/tmp") as tmp:
        env = worker_environment(Path(tmp).resolve() / "home")
        if require_linux_portable:
            verify_installed_core_isolation(
                sys.executable,
                cwd=REPOSITORY_ROOT,
                env=env,
                require_plugin_wheels=True,
            )
        completed = subprocess.run(
            [sys.executable, "-B", "-c", inner],
            env=env,
            cwd=REPOSITORY_ROOT,
            stdin=subprocess.DEVNULL,
            check=False,
        )
    elapsed = time.monotonic() - start
    if summary_path := os.environ.get("GITHUB_STEP_SUMMARY", "").strip():
        status_word = "passed" if completed.returncode == 0 else "failed"
        detail = (
            "7/7 companion-backed targets passed, 0 skips"
            if completed.returncode == 0
            else "7 companion-backed target selectors (zero-skip gate failed)"
        )
        with Path(summary_path).open("a", encoding="utf-8") as summary:
            summary.write(
                f"- **core-golden-smoke {status_word}** (`{elapsed:.1f}s`, exit `{completed.returncode}`): "
                f"{detail}, Plugins `{plugins_sha[:12]}`, "
                f"Python `{sys.version.split()[0]}`.\n"
            )
    return completed.returncode


def diagnose_darwin_rename() -> dict[str, object]:
    """Compare same-parent RENAME_EXCL directory renames for 0o700 vs 0o500 on macOS."""
    report: dict[str, object] = {
        "platform": sys.platform,
        "release": platform.release(),
        "version": platform.mac_ver()[0],
        "machine": platform.machine(),
    }
    if sys.platform != "darwin":
        return report

    libc = ctypes.CDLL(None, use_errno=True)
    fn = getattr(libc, "renameatx_np", None)
    assert fn is not None
    fn.argtypes = [ctypes.c_int, ctypes.c_char_p, ctypes.c_int, ctypes.c_char_p, ctypes.c_uint]
    fn.restype = ctypes.c_int

    roots = [Path("/private/tmp")]
    if runner_tmp := os.environ.get("RUNNER_TEMP", "").strip():
        rt_path = Path(runner_tmp).resolve()
        if rt_path not in roots and rt_path.is_dir():
            roots.append(rt_path)

    probes: list[dict[str, object]] = []
    for base in roots:
        with tempfile.TemporaryDirectory(prefix="brane-darwin-rename-", dir=str(base)) as tmp:
            parent = Path(tmp).resolve()
            parent.chmod(0o700)
            parent_fd = os.open(parent, os.O_RDONLY | getattr(os, "O_DIRECTORY", 0))
            try:
                for mode in (0o700, 0o500):
                    src_name = f"src_{mode:o}"
                    dst_name = f"dst_{mode:o}"
                    src_path = parent / src_name
                    src_path.mkdir(mode=0o700)
                    (src_path / "entry.py").write_bytes(b"x = 1\n")
                    (src_path / "entry.py").chmod(0o400)
                    src_path.chmod(mode)
                    ctypes.set_errno(0)
                    rc = fn(
                        parent_fd,
                        os.fsencode(src_name),
                        parent_fd,
                        os.fsencode(dst_name),
                        0x00000004,
                    )
                    err = ctypes.get_errno() if rc != 0 else 0
                    if src_path.exists():
                        src_path.chmod(0o700)
                    if (parent / dst_name).exists():
                        (parent / dst_name).chmod(0o700)
                    probes.append(
                        {
                            "root": str(base),
                            "dir_mode": oct(mode),
                            "rc": rc,
                            "errno": err,
                            "errname": errno.errorcode.get(err, "OK") if err else "OK",
                        }
                    )
            finally:
                os.close(parent_fd)
    report["renameatx_np_probes"] = probes

    from branespace.app.runtime.plugins.artifacts import stage_plugin_runtime_artifacts
    from branespace.bootstrap.home.paths import ensure_home

    with tempfile.TemporaryDirectory(prefix="brane-darwin-stage-", dir="/private/tmp") as tmp:
        root = Path(tmp).resolve()
        home = ensure_home(root / "home")
        src = root / "plugin_src"
        src.mkdir(mode=0o700)
        (src / "mod.py").write_text("VALUE = 1\n", encoding="utf-8")
        try:
            staged = stage_plugin_runtime_artifacts(
                app_home=home,
                plugin_id="ai.branespace.diagnostic.probe",
                source_root=src,
                artifact_paths=("mod.py",),
            )
            report["stage_plugin_runtime_artifacts"] = {
                "outcome": "ok",
                "revision": staged.runtime_artifact_revision,
            }
        except Exception as exc:
            cause = exc.__cause__
            report["stage_plugin_runtime_artifacts"] = {
                "outcome": "error",
                "exception": type(exc).__name__,
                "cause_errno": getattr(cause, "errno", None),
                "cause_errname": errno.errorcode.get(getattr(cause, "errno", 0), None),
            }

    print("DARWIN_RENAME_DIAGNOSTIC=" + json.dumps(report, sort_keys=True), flush=True)
    if summary_path := os.environ.get("GITHUB_STEP_SUMMARY", "").strip():
        with Path(summary_path).open("a", encoding="utf-8") as summary:
            summary.write(
                f"- **macOS `{report['version']}` (`Darwin {report['release']}`) rename diagnostic**: "
                f"`{json.dumps(report['renameatx_np_probes'])}` · "
                f"`stage={json.dumps(report['stage_plugin_runtime_artifacts'])}`\n"
            )
    return report


def run_darwin_fast() -> int:
    inner = textwrap.dedent(
        f"""
        import unittest

        TARGETS = {DARWIN_FAST_TARGETS!r}
        suite = unittest.defaultTestLoader.loadTestsFromNames(TARGETS)
        assert not unittest.defaultTestLoader.errors, unittest.defaultTestLoader.errors
        result = unittest.TextTestRunner(verbosity=2).run(suite)
        print(
            f"DARWIN_FAST_SUMMARY testsRun={{result.testsRun}} "
            f"failures={{len(result.failures)}} errors={{len(result.errors)}} "
            f"skipped={{len(result.skipped)}}",
            flush=True,
        )
        if not result.wasSuccessful() or result.testsRun == 0:
            raise SystemExit(1)
        """
    )
    start = time.monotonic()
    with tempfile.TemporaryDirectory(prefix="brane-darwin-fast-", dir="/tmp") as tmp:
        env = worker_environment(Path(tmp).resolve() / "home")
        completed = subprocess.run(
            [sys.executable, "-B", "-c", inner],
            env=env,
            cwd=REPOSITORY_ROOT,
            stdin=subprocess.DEVNULL,
            check=False,
        )
    elapsed = time.monotonic() - start
    if summary_path := os.environ.get("GITHUB_STEP_SUMMARY", "").strip():
        status_word = "passed" if completed.returncode == 0 else "failed"
        with Path(summary_path).open("a", encoding="utf-8") as summary:
            summary.write(
                f"- **core-darwin-fast {status_word}** (`{elapsed:.1f}s`, exit `{completed.returncode}`): "
                f"`{len(DARWIN_FAST_TARGETS)}` Darwin target selectors.\n"
            )
    return completed.returncode


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)

    fast_p = sub.add_parser("prepare-fast-requirements")
    fast_p.add_argument("--output", type=Path, required=True)
    fast_p.add_argument("--pip-output", type=Path, required=True)

    gold_prep = sub.add_parser("prepare-golden-selection")
    gold_prep.add_argument("--requirements-output", type=Path, required=True)
    gold_prep.add_argument("--pip-output", type=Path, required=True)

    boot_p = sub.add_parser("bootstrap-portable-linux-python")
    boot_p.add_argument("--workspace-parent", type=Path, required=True)
    boot_p.add_argument("--cache-dir", type=Path, required=True)

    run_gold = sub.add_parser("run-golden-smoke")
    run_gold.add_argument("--plugins-sha", required=True)
    run_gold.add_argument("--require-linux-portable", action="store_true")

    darwin_prep = sub.add_parser("prepare-darwin-lock")
    darwin_prep.add_argument("--pip-output", type=Path, required=True)

    sub.add_parser("diagnose-darwin-rename")
    sub.add_parser("run-darwin-fast")

    args = parser.parse_args(argv)
    if args.command == "prepare-fast-requirements":
        prepare_fast_requirements(output=args.output, pip_output=args.pip_output)
        return 0
    if args.command == "prepare-golden-selection":
        plugins_sha = prepare_golden_selection(
            requirements_output=args.requirements_output, pip_output=args.pip_output
        )
        print(f"plugins_sha={plugins_sha}")
        return 0
    if args.command == "bootstrap-portable-linux-python":
        binary = bootstrap_portable_linux_python(
            workspace_parent=args.workspace_parent, cache_dir=args.cache_dir
        )
        print(f"portable_python={binary}")
        print(f"pip_wheel_filename={QUALIFIED_PIP_WHEEL_FILENAME}")
        return 0
    if args.command == "run-golden-smoke":
        return run_golden_smoke(
            plugins_sha=args.plugins_sha,
            require_linux_portable=args.require_linux_portable,
        )
    if args.command == "prepare-darwin-lock":
        if (
            sys.platform != "darwin"
            or platform.machine() != "arm64"
            or sys.version_info[:3] != (3, 14, 5)
        ):
            raise RuntimeError(f"unexpected Darwin host: {sys.platform} {platform.machine()}")
        write_qualified_pip_requirement(args.pip_output)
        print(f"dev_lock={_locks_root() / 'pylock.dev-macos-arm64-py314.toml'}")
        return 0
    if args.command == "diagnose-darwin-rename":
        diagnose_darwin_rename()
        return 0
    if args.command == "run-darwin-fast":
        return run_darwin_fast()
    raise AssertionError(f"unhandled subcommand: {args.command}")


if __name__ == "__main__":
    raise SystemExit(main())
