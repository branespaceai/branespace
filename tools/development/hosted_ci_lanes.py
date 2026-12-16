"""Bootstrap and execute hosted GitHub Actions CI test lanes (`Step 2E-A.1`)."""

from __future__ import annotations

import argparse
import hashlib
import io
import json
import os
import platform
import re
import secrets
import stat
import subprocess
import sys
import tempfile
import textwrap
import time
import tomllib
import unittest
import urllib.request
from collections import Counter
from collections.abc import Sequence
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
    "tests.integration.onboarding.test_end_to_end_first_turn_journeys.EndToEndFirstTurnOnboardingJourneysTests.test_pinned_model_manifests_match_onboarding_policy",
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
    "tests.integration.extensions.runtime_core.test_plugin_runtime_artifacts",
    "tests.integration.extensions.runtime_core.test_plugin_darwin_artifact_publication",
)

REQUIRED_DARWIN_FAST_SELECTORS = frozenset(
    {
        "tests.unit.release.web_shell_distribution.test_desktop_app",
        "tests.integration.extensions.runtime_core.test_plugin_runtime_artifacts",
        "tests.integration.extensions.runtime_core.test_plugin_darwin_artifact_publication",
    }
)
REQUIRED_DARWIN_CUSTODY_ID = (
    "tests.unit.release.web_shell_distribution.test_desktop_app."
    "DesktopCommandLauncherTests."
    "test_actual_agent_worker_receives_native_custody_through_clean_environment"
)
ZERO_SKIP_DARWIN_MODULE_MINIMUMS = (
    ("tests.integration.extensions.runtime_core.test_plugin_runtime_artifacts.", 27),
    ("tests.integration.extensions.runtime_core.test_plugin_darwin_artifact_publication.", 5),
)
ALLOWLISTED_DARWIN_FAST_SKIPS = frozenset(
    {
        "tests.unit.app.desktop.test_bundles.LocalBundleTests.test_linux_copy_and_exchange_preserve_both_exact_trees",
        "tests.unit.connections.test_oauth_writer_owner.OAuthWriterOwnerTests.test_nonprivate_windows_lock_is_not_adopted",
        "tests.unit.connections.test_oauth_writer_owner.OAuthWriterOwnerTests.test_windows_owner_rejects_contents_outside_the_locked_byte",
    }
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


# CI can select newer Plugins while a released Core version keeps its original locks.
DEVELOPMENT_PLUGINS_OVERRIDES: dict[str, str] = {
    "0.1.0": "0502a1de633314427c406d9cfddd42a860a0664f",
}


def resolve_ci_plugins_selection(repo_root: Path = REPOSITORY_ROOT) -> tuple[str, Path]:
    locks = _locks_root(repo_root)
    catalog = json.loads((locks / "official-plugin-archives.json").read_bytes())
    if not isinstance(catalog, dict) or catalog.get("coreVersion") != __version__:
        raise ValueError("official-plugin-archives.json coreVersion mismatch")
    if catalog.get("pluginRepository") != "https://github.com/branespaceai/branespace_plugins":
        raise ValueError("unexpected pluginRepository in official-plugin-archives.json")
    locked_sha = catalog.get("pluginCommit")
    if type(locked_sha) is not str or not re.fullmatch(r"[0-9a-f]{40}", locked_sha):
        raise ValueError("invalid pluginCommit in official-plugin-archives.json")
    dev_lock = locks / "pylock.dev-macos-arm64-py314.toml"
    if not dev_lock.is_file():
        raise FileNotFoundError(f"missing development lock: {dev_lock}")
    override_sha = DEVELOPMENT_PLUGINS_OVERRIDES.get(__version__)
    if override_sha is None:
        return locked_sha, dev_lock
    if (
        type(override_sha) is not str
        or not re.fullmatch(r"[0-9a-f]{40}", override_sha)
        or override_sha == locked_sha
    ):
        raise ValueError("invalid development Plugins override coordinate")
    return override_sha, dev_lock


def prepare_candidate_selection(repo_root: Path = REPOSITORY_ROOT) -> tuple[str, Path]:
    expected_python = (repo_root / ".python-version").read_text(encoding="utf-8").strip()
    if (
        platform.python_implementation() != "CPython"
        or sys.platform != "darwin"
        or platform.machine() != "arm64"
        or platform.python_version() != expected_python
    ):
        raise RuntimeError(
            f"unexpected candidate host: {platform.python_implementation()} "
            f"{sys.platform} {platform.machine()} {platform.python_version()}"
        )
    return resolve_ci_plugins_selection(repo_root)


def prepare_golden_selection(*, requirements_output: Path, pip_output: Path) -> str:
    if sys.platform != "linux" or sys.version_info[:3] != (3, 14, 5):
        raise RuntimeError(f"unexpected golden bootstrap host: {sys.platform} {sys.version}")
    plugins_sha, dev_lock = resolve_ci_plugins_selection()
    lock = tomllib.loads(dev_lock.read_text("utf-8"))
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


def _short_temp_parent(os_name: str | None = None) -> str | None:
    active_os = os.name if os_name is None else os_name
    return "/tmp" if active_os == "posix" and Path("/tmp").is_dir() else None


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

        assert len(TARGETS) == len(set(TARGETS)) == 8, TARGETS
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
    with tempfile.TemporaryDirectory(prefix="brane-golden-smoke-", dir=_short_temp_parent()) as tmp:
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
        count = len(GOLDEN_SMOKE_TARGETS)
        detail = (
            f"{count}/{count} companion-backed targets passed, 0 skips"
            if completed.returncode == 0
            else f"{count} companion-backed target selectors (zero-skip gate failed)"
        )
        with Path(summary_path).open("a", encoding="utf-8") as summary:
            summary.write(
                f"- **core-golden-smoke {status_word}** (`{elapsed:.1f}s`, exit `{completed.returncode}`): "
                f"{detail}, Plugins `{plugins_sha[:12]}`, "
                f"Python `{sys.version.split()[0]}`.\n"
            )
    return completed.returncode


class _DarwinFastResult(unittest.TextTestResult):
    def __init__(self, *args: object, **kwargs: object) -> None:
        super().__init__(*args, **kwargs)  # type: ignore[arg-type]
        self.started_ids: list[str] = []
        self.succeeded_ids: list[str] = []
        self.skipped_ids: list[str] = []

    def startTest(self, test: unittest.TestCase) -> None:
        super().startTest(test)
        self.started_ids.append(test.id())

    def addSuccess(self, test: unittest.TestCase) -> None:
        super().addSuccess(test)
        self.succeeded_ids.append(test.id())

    def addSkip(self, test: unittest.TestCase, reason: str) -> None:
        super().addSkip(test, reason)
        self.skipped_ids.append(test.id())


def _flatten_suite_ids(suite: unittest.TestSuite) -> list[str]:
    discovered: list[str] = []
    for item in suite:
        if item is None:
            continue
        if isinstance(item, unittest.TestSuite):
            discovered.extend(_flatten_suite_ids(item))
        else:
            discovered.append(item.id())
    return discovered


def _darwin_fast_record_valid(record: dict[str, object], targets: Sequence[str]) -> bool:
    if not REQUIRED_DARWIN_FAST_SELECTORS.issubset(targets) or record.get("targets") != list(
        targets
    ):
        return False
    lists: list[list[str]] = []
    for key in ("discovered", "started", "succeeded", "skipped"):
        val = record.get(key)
        if not isinstance(val, list) or not all(isinstance(item, str) for item in val):
            return False
        lists.append(val)
    discovered, started, succeeded, skipped = lists
    ok_set, skip_set = set(succeeded), set(skipped)
    if (
        not discovered
        or len(discovered) != len(set(discovered))
        or record.get("ok") is not True
        or type(record.get("tests_run")) is not int
        or record.get("tests_run") != len(discovered)
        or Counter(started) != Counter(discovered)
        or len(succeeded) + len(skipped) != len(discovered)
        or len(ok_set) != len(succeeded)
        or len(skip_set) != len(skipped)
        or not ok_set.isdisjoint(skip_set)
        or (ok_set | skip_set) != set(discovered)
        or REQUIRED_DARWIN_CUSTODY_ID not in ok_set
        or not skip_set.issubset(ALLOWLISTED_DARWIN_FAST_SKIPS)
    ):
        return False
    return all(
        not any(i.startswith(pfx) for i in skip_set)
        and sum(i.startswith(pfx) for i in ok_set) >= minimum
        for pfx, minimum in ZERO_SKIP_DARWIN_MODULE_MINIMUMS
    )


def execute_darwin_fast_targets(
    targets: Sequence[str] = DARWIN_FAST_TARGETS,
    *,
    stream: io.TextIOBase | None = None,
    receipt_path: Path | None = None,
    receipt_nonce: str | None = None,
) -> int:
    if not REQUIRED_DARWIN_FAST_SELECTORS.issubset(targets) or (
        receipt_path is not None and (not isinstance(receipt_nonce, str) or not receipt_nonce)
    ):
        return 1
    combined, discovered_ids = unittest.TestSuite(), []
    for selector in targets:
        loader = unittest.TestLoader()
        suite = loader.loadTestsFromName(selector)
        if loader.errors or not (selector_ids := _flatten_suite_ids(suite)):
            return 1
        discovered_ids.extend(selector_ids)
        combined.addTest(suite)
    if len(discovered_ids) != len(set(discovered_ids)):
        return 1
    runner = unittest.TextTestRunner(
        stream=stream or sys.stderr, verbosity=2, resultclass=_DarwinFastResult
    )
    result = runner.run(combined)
    assert isinstance(result, _DarwinFastResult)
    print(
        f"DARWIN_FAST_SUMMARY testsRun={result.testsRun} failures={len(result.failures)} "
        f"errors={len(result.errors)} skipped={len(result.skipped_ids)}",
        flush=True,
    )
    ok = result.wasSuccessful() and not result.expectedFailures and not result.unexpectedSuccesses
    record: dict[str, object] = {
        "nonce": receipt_nonce,
        "targets": list(targets),
        "ok": ok,
        "tests_run": result.testsRun,
        "discovered": discovered_ids,
        "started": result.started_ids,
        "succeeded": result.succeeded_ids,
        "skipped": result.skipped_ids,
    }
    if not _darwin_fast_record_valid(record, targets):
        return 1
    if receipt_path is not None:
        flags = (
            os.O_WRONLY
            | os.O_CREAT
            | os.O_EXCL
            | getattr(os, "O_CLOEXEC", 0)
            | getattr(os, "O_NOFOLLOW", 0)
        )
        with os.fdopen(os.open(receipt_path, flags, 0o600), "wb") as handle:
            handle.write(json.dumps(record).encode("utf-8"))
    return 0


def _verify_darwin_fast_receipt(
    receipt_path: Path, *, expected_nonce: str, expected_targets: Sequence[str]
) -> tuple[bool, int]:
    try:
        st = receipt_path.lstat()
        if not stat.S_ISREG(st.st_mode) or st.st_nlink != 1 or st.st_size > 1_048_576:
            return False, 0
        payload = json.loads(receipt_path.read_bytes())
    except OSError, UnicodeDecodeError, ValueError:
        return False, 0
    if not isinstance(payload, dict) or payload.get("nonce") != expected_nonce:
        return False, 0
    ok = _darwin_fast_record_valid(payload, expected_targets)
    return ok, int(payload["tests_run"]) if ok else 0  # type: ignore[arg-type]


def _normalize_child_failure_code(returncode: int | None, *, interrupted: bool) -> int:
    if interrupted:
        return 130
    if returncode is None or returncode == 0:
        return 1
    return 128 + min(-returncode, 127) if returncode < 0 else min(returncode, 255)


def run_darwin_fast(targets: Sequence[str] = DARWIN_FAST_TARGETS) -> int:
    inner = (
        "import json, sys; from pathlib import Path; "
        "from tools.development.hosted_ci_lanes import execute_darwin_fast_targets; "
        "raise SystemExit(execute_darwin_fast_targets("
        "tuple(json.loads(sys.argv[1])), receipt_path=Path(sys.argv[2]), receipt_nonce=sys.argv[3]))"
    )
    start, nonce = time.monotonic(), secrets.token_hex(16)
    verified, interrupted, tests_run, returncode = False, False, 0, None
    try:
        with tempfile.TemporaryDirectory(
            prefix="brane-darwin-fast-", dir=_short_temp_parent()
        ) as tmp:
            workspace = Path(tmp).resolve()
            receipt_dir = workspace / "receipt"
            receipt_dir.mkdir(mode=0o700)
            receipt_path = receipt_dir / "completion.json"
            cmd = [
                sys.executable,
                "-B",
                "-c",
                inner,
                json.dumps(list(targets)),
                str(receipt_path),
                nonce,
            ]
            proc = subprocess.Popen(
                cmd,
                env=worker_environment(workspace / "home"),
                cwd=REPOSITORY_ROOT,
                stdin=subprocess.DEVNULL,
            )
            try:
                returncode = proc.wait()
            except BaseException:
                interrupted = True
                if proc.poll() is None:
                    proc.terminate()
                    try:
                        proc.wait(timeout=5.0)
                    except subprocess.TimeoutExpired:
                        proc.kill()
                        proc.wait(timeout=5.0)
                returncode = proc.returncode
                if not isinstance(sys.exc_info()[1], KeyboardInterrupt):
                    raise
            if not interrupted and returncode == 0:
                verified, tests_run = _verify_darwin_fast_receipt(
                    receipt_path, expected_nonce=nonce, expected_targets=targets
                )
    finally:
        elapsed = time.monotonic() - start
        exit_code = (
            0
            if (verified and not interrupted)
            else _normalize_child_failure_code(returncode, interrupted=interrupted)
        )
        if summary_path := os.environ.get("GITHUB_STEP_SUMMARY", "").strip():
            status_word = "passed" if exit_code == 0 else "failed"
            reason = (
                "interrupted before completion"
                if interrupted
                else "missing or invalid completion receipt"
            )
            detail = (
                f"`{tests_run}` tests verified across `{len(targets)}` Darwin target selectors"
                if exit_code == 0
                else f"`{len(targets)}` Darwin target selectors ({reason})"
            )
            with Path(summary_path).open("a", encoding="utf-8") as summary:
                summary.write(
                    f"- **core-darwin-fast {status_word}** (`{elapsed:.1f}s`, exit `{exit_code}`): {detail}.\n"
                )
    return exit_code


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

    sub.add_parser("prepare-candidate-selection")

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
    if args.command == "prepare-candidate-selection":
        plugins_sha, dev_lock = prepare_candidate_selection()
        print(f"plugins_sha={plugins_sha}")
        print(f"dev_lock={dev_lock.relative_to(REPOSITORY_ROOT).as_posix()}")
        return 0
    if args.command == "run-darwin-fast":
        return run_darwin_fast()
    raise AssertionError(f"unhandled subcommand: {args.command}")


if __name__ == "__main__":
    raise SystemExit(main())
