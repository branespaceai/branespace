"""Fresh non-editable installation and real loopback server smoke."""

from __future__ import annotations

import json
import signal
import socket
import subprocess
import sys
import tempfile
import time
import venv
from collections.abc import Mapping
from pathlib import Path
from urllib import error as urllib_error
from urllib import request as urllib_request

from tools.release_dependency_install import (
    qualified_base_executable,
    qualified_server_smoke_environment,
)
from tools.release_foundation.trusted_tools import sanitized_release_environment
from tools.release_support.archives import (
    release_source_payloads_from_git,
    validate_checksums,
    validate_sdist,
    validate_wheel,
)
from tools.release_support.build import (
    _qualified_output_directory,
    build_regression_artifacts,
    run_command,
)
from tools.release_support.environment import (
    QualifiedDevEnvironment,
    qualified_dev_environment,
)
from tools.release_support.identity import (
    CORE_VERSION,
    EXPECTED_BLANK_STATUS_CHECKS,
    MAX_LOOPBACK_RESPONSE_BYTES,
    SERVER_CLEAN_SHUTDOWN_MARKERS,
    SERVER_LOCK,
    SERVER_START_TIMEOUT_SECONDS,
    SERVER_STOP_TIMEOUT_SECONDS,
    BuildProfile,
    ReleaseArtifacts,
    ReleaseValidationError,
)
from tools.release_support.inputs import validate_regression_inputs, validate_release_inputs


def smoke_fresh_install(
    artifacts: ReleaseArtifacts,
    *,
    runtime_pin: str,
    build_profile: BuildProfile = BuildProfile.ORIGINAL,
    dependency_wheelhouse: Path,
) -> None:
    """Install the wheel and locked server stack into a fresh non-editable venv."""
    validate_release_inputs(runtime_pin=runtime_pin, build_profile=build_profile)
    if _qualified_output_directory(artifacts.directory) != artifacts.directory.resolve():
        raise ReleaseValidationError("qualified artifact directory is not canonical")
    if not dependency_wheelhouse.is_absolute():
        raise ReleaseValidationError("dependency wheelhouse must be absolute")
    source_payloads = release_source_payloads_from_git(runtime_pin)
    _validate_smoke_artifacts(artifacts, source_payloads=source_payloads)
    with qualified_dev_environment(dependency_wheelhouse) as qualified:
        qualified.require_current()
        with tempfile.TemporaryDirectory(prefix="branespace-qualified-release-smoke-") as temporary:
            smoke_root = Path(temporary).resolve()
            environment = smoke_root / "venv"
            _create_without_pip_environment(
                environment,
                cwd=smoke_root,
                qualified=qualified,
            )
            expected_python = environment / "bin/python"
            with qualified_server_smoke_environment(
                runtime_pin=runtime_pin,
                build_profile=build_profile,
                dependency_wheelhouse=dependency_wheelhouse,
                artifact_directory=artifacts.directory,
                python=expected_python,
            ) as python:
                if python != expected_python:
                    raise ReleaseValidationError("offline installer returned a foreign Python")
                qualified.require_current()
                _exercise_qualified_install(
                    python=python,
                    root=smoke_root,
                    environment=qualified.environment,
                )
                qualified.require_current()
        _validate_smoke_artifacts(artifacts, source_payloads=source_payloads)
    validate_release_inputs(runtime_pin=runtime_pin, build_profile=build_profile)


def _create_without_pip_environment(
    environment: Path,
    *,
    cwd: Path,
    qualified: QualifiedDevEnvironment,
) -> None:
    if environment.exists() or environment.is_symlink():
        raise ReleaseValidationError("fresh smoke environment already exists")
    qualified.require_current()
    base_python = qualified_base_executable()
    run_command(
        (
            str(base_python),
            "-I",
            "-S",
            "-B",
            "-c",
            (
                "import os,runpy,sys;"
                "os.umask(0o077);"
                "sys.argv=['venv','--without-pip',sys.argv[1]];"
                "runpy.run_module('venv',run_name='__main__')"
            ),
            str(environment),
        ),
        cwd=cwd,
        environment=qualified.environment,
    )
    qualified.require_current()
    if qualified_base_executable() != base_python:
        raise ReleaseValidationError("qualified base Python changed during venv creation")


def _exercise_qualified_install(
    *,
    python: Path,
    root: Path,
    environment: Mapping[str, str],
) -> None:
    branespace = python.parent / "branespace"
    run_command(
        (str(python), "-B", "-m", "pip", "check"),
        cwd=root,
        environment=environment,
    )
    version_output = run_command(
        (str(branespace), "--version"),
        cwd=root,
        environment=environment,
    ).strip()
    if version_output != f"branespace {CORE_VERSION}":
        raise ReleaseValidationError(f"unexpected CLI version output: {version_output!r}")
    import_output = run_command(
        (
            str(python),
            "-B",
            "-c",
            "import importlib.metadata, pathlib, branespace; "
            "print(importlib.metadata.version('branespace')); "
            "print(pathlib.Path(branespace.__file__).resolve())",
        ),
        cwd=root,
        environment=environment,
    ).splitlines()
    if len(import_output) != 2 or import_output[0] != CORE_VERSION:
        raise ReleaseValidationError(f"unexpected installed metadata: {import_output}")
    if python.parent.parent.resolve() not in Path(import_output[1]).parents:
        raise ReleaseValidationError("fresh smoke imported Branespace outside its venv")
    home = root / "node-home"
    run_command(
        (str(branespace), "init", "--home", str(home)),
        cwd=root,
        environment=environment,
    )
    run_command(
        (str(branespace), "doctor", "--home", str(home)),
        cwd=root,
        environment=environment,
    )
    run_command(
        (str(branespace), "serve", "--help"),
        cwd=root,
        environment=environment,
    )
    _smoke_installed_server(
        branespace=branespace,
        home=home,
        cwd=root,
        environment=environment,
    )


def _validate_smoke_artifacts(
    artifacts: ReleaseArtifacts,
    *,
    source_payloads: Mapping[str, bytes],
) -> None:
    validate_wheel(artifacts.wheel, source_payloads=source_payloads)
    validate_sdist(artifacts.sdist, source_payloads=source_payloads)
    validate_checksums(artifacts)


def smoke_regression_install(
    artifacts: ReleaseArtifacts,
    *,
    source_payloads: Mapping[str, bytes] | None = None,
) -> None:
    validate_wheel(artifacts.wheel, source_payloads=source_payloads)
    validate_sdist(artifacts.sdist, source_payloads=source_payloads)
    validate_checksums(artifacts)
    with tempfile.TemporaryDirectory(prefix="branespace-release-smoke-") as temporary:
        smoke_root = Path(temporary)
        environment = smoke_root / "venv"
        venv.EnvBuilder(with_pip=True, clear=False).create(environment)
        python = environment / "bin/python"
        branespace = environment / "bin/branespace"
        clean_environment = sanitized_release_environment()
        run_command(
            (
                str(python),
                "-B",
                "-m",
                "pip",
                "install",
                "--disable-pip-version-check",
                "--no-deps",
                str(artifacts.wheel),
            ),
            cwd=smoke_root,
            environment=clean_environment,
        )
        # Exercise the dependency-free Core installation before adding the
        # optional HTTP server stack.
        run_command(
            (str(python), "-B", "-m", "pip", "check"),
            cwd=smoke_root,
            environment=clean_environment,
        )
        version_output = run_command(
            (str(branespace), "--version"),
            cwd=smoke_root,
            environment=clean_environment,
        ).strip()
        if version_output != f"branespace {CORE_VERSION}":
            raise ReleaseValidationError(f"unexpected CLI version output: {version_output!r}")
        import_output = run_command(
            (
                str(python),
                "-B",
                "-c",
                "import importlib.metadata, pathlib, branespace; "
                "print(importlib.metadata.version('branespace')); "
                "print(pathlib.Path(branespace.__file__).resolve())",
            ),
            cwd=smoke_root,
            environment=clean_environment,
        ).splitlines()
        if len(import_output) != 2 or import_output[0] != CORE_VERSION:
            raise ReleaseValidationError(f"unexpected installed metadata: {import_output}")
        if environment.resolve() not in Path(import_output[1]).parents:
            raise ReleaseValidationError("fresh smoke imported Branespace outside its venv")
        home = smoke_root / "node-home"
        run_command(
            (str(branespace), "init", "--home", str(home)),
            cwd=smoke_root,
            environment=clean_environment,
        )
        run_command(
            (str(branespace), "doctor", "--home", str(home)),
            cwd=smoke_root,
            environment=clean_environment,
        )
        run_command(
            (
                str(python),
                "-B",
                "-m",
                "pip",
                "install",
                "--disable-pip-version-check",
                "--no-cache-dir",
                "--no-deps",
                "--only-binary=:all:",
                "-r",
                str(SERVER_LOCK),
            ),
            cwd=smoke_root,
            environment=clean_environment,
        )
        run_command(
            (str(python), "-B", "-m", "pip", "check"),
            cwd=smoke_root,
            environment=clean_environment,
        )
        run_command(
            (str(branespace), "serve", "--help"),
            cwd=smoke_root,
            environment=clean_environment,
        )
        _smoke_installed_server(
            branespace=branespace,
            home=home,
            cwd=smoke_root,
            environment=clean_environment,
        )


def _smoke_installed_server(
    *,
    branespace: Path,
    home: Path,
    cwd: Path,
    environment: Mapping[str, str],
) -> None:
    port = _reserve_loopback_port()
    command = (
        str(branespace),
        "serve",
        "--home",
        str(home),
        "--host",
        "127.0.0.1",
        "--port",
        str(port),
    )
    server_environment = dict(environment)
    server_environment["PYTHONUNBUFFERED"] = "1"
    try:
        process = subprocess.Popen(
            command,
            cwd=cwd,
            env=server_environment,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
        )
    except OSError as exc:
        raise ReleaseValidationError(f"cannot start the installed HTTP server: {exc}") from exc

    try:
        status = _poll_loopback_json(
            process=process,
            url=f"http://127.0.0.1:{port}/api/v1/status",
            label="status",
        )
        _validate_installed_server_status(status)
        openapi = _poll_loopback_json(
            process=process,
            url=f"http://127.0.0.1:{port}/openapi.json",
            label="OpenAPI",
        )
        _validate_installed_server_openapi(openapi)
    finally:
        active_exception = sys.exception()
        try:
            _terminate_installed_server(process)
        except ReleaseValidationError as exc:
            if active_exception is None:
                raise
            active_exception.add_note(f"installed server cleanup also failed: {exc}")


def _reserve_loopback_port() -> int:
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as listener:
            listener.bind(("127.0.0.1", 0))
            return int(listener.getsockname()[1])
    except OSError as exc:
        raise ReleaseValidationError(f"cannot reserve a loopback port: {exc}") from exc


def _poll_loopback_json(
    *,
    process: subprocess.Popen[str],
    url: str,
    label: str,
) -> object:
    deadline = time.monotonic() + SERVER_START_TIMEOUT_SECONDS
    last_error = "the endpoint did not respond"
    opener = urllib_request.build_opener(urllib_request.ProxyHandler({}))
    while time.monotonic() < deadline:
        if process.poll() is not None:
            output = _collect_process_output(process)
            raise ReleaseValidationError(
                f"installed HTTP server exited before {label} was ready"
                f"{_render_server_output(output)}"
            )
        request = urllib_request.Request(
            url,
            headers={"Accept": "application/json"},
            method="GET",
        )
        try:
            with opener.open(request, timeout=0.5) as response:
                if response.status != 200:
                    raise ReleaseValidationError(
                        f"{label} endpoint returned HTTP {response.status}"
                    )
                content_type = response.headers.get_content_type()
                if content_type != "application/json":
                    raise ReleaseValidationError(
                        f"{label} endpoint returned {content_type!r}, not application/json"
                    )
                contents = response.read(MAX_LOOPBACK_RESPONSE_BYTES + 1)
            if len(contents) > MAX_LOOPBACK_RESPONSE_BYTES:
                raise ReleaseValidationError(f"{label} response exceeds the safe size limit")
            return json.loads(contents.decode("utf-8"))
        except (
            OSError,
            UnicodeError,
            json.JSONDecodeError,
            urllib_error.URLError,
            ReleaseValidationError,
        ) as exc:
            last_error = str(exc) or exc.__class__.__name__
            time.sleep(0.05)
    raise ReleaseValidationError(
        f"installed HTTP server {label} did not become ready within "
        f"{SERVER_START_TIMEOUT_SECONDS:g} seconds: {last_error}"
    )


def _validate_installed_server_status(payload: object) -> None:
    if not isinstance(payload, dict) or set(payload) != {"healthy", "checks"}:
        raise ReleaseValidationError("installed HTTP status response has an invalid shape")
    if payload["healthy"] is not True:
        raise ReleaseValidationError("installed HTTP server reported an unhealthy kernel")
    checks = payload["checks"]
    if not isinstance(checks, list):
        raise ReleaseValidationError("installed HTTP status checks must be an array")
    found: dict[str, str] = {}
    for check in checks:
        if not isinstance(check, dict) or set(check) != {"name", "state", "detail"}:
            raise ReleaseValidationError("installed HTTP status contains an invalid check")
        name = check["name"]
        state = check["state"]
        detail = check["detail"]
        if not isinstance(name, str) or name in found:
            raise ReleaseValidationError("installed HTTP status contains a duplicate check")
        if state != "pass" or not isinstance(detail, str):
            raise ReleaseValidationError(f"installed HTTP status check {name!r} did not pass")
        found[name] = detail
    if found != EXPECTED_BLANK_STATUS_CHECKS:
        missing = tuple(sorted(set(EXPECTED_BLANK_STATUS_CHECKS) - set(found)))
        unexpected = tuple(sorted(set(found) - set(EXPECTED_BLANK_STATUS_CHECKS)))
        mismatched = tuple(
            sorted(
                name
                for name in set(found) & set(EXPECTED_BLANK_STATUS_CHECKS)
                if found[name] != EXPECTED_BLANK_STATUS_CHECKS[name]
            )
        )
        raise ReleaseValidationError(
            "installed HTTP status differs from the blank-node release contract: "
            f"missing={missing}, unexpected={unexpected}, mismatched={mismatched}"
        )


def _validate_installed_server_openapi(payload: object) -> None:
    if not isinstance(payload, dict):
        raise ReleaseValidationError("installed HTTP OpenAPI response has an invalid shape")
    info = payload.get("info")
    if not isinstance(info, dict) or info.get("version") != CORE_VERSION:
        raise ReleaseValidationError(
            f"installed HTTP OpenAPI version does not match {CORE_VERSION}"
        )


def _terminate_installed_server(process: subprocess.Popen[str]) -> None:
    if process.poll() is not None:
        output = _collect_process_output(process)
        raise ReleaseValidationError(
            "installed HTTP server exited before the smoke requested shutdown"
            f"{_render_server_output(output)}"
        )
    process.terminate()
    try:
        output, _ = process.communicate(timeout=SERVER_STOP_TIMEOUT_SECONDS)
    except subprocess.TimeoutExpired as exc:
        process.kill()
        output, _ = process.communicate()
        raise ReleaseValidationError(
            "installed HTTP server did not terminate cleanly and was killed"
            f"{_render_server_output(output)}"
        ) from exc
    if process.returncode not in {0, -signal.SIGTERM}:
        raise ReleaseValidationError(
            f"installed HTTP server exited with {process.returncode} during shutdown"
            f"{_render_server_output(output)}"
        )
    missing_markers = tuple(
        marker for marker in SERVER_CLEAN_SHUTDOWN_MARKERS if marker not in output
    )
    if missing_markers:
        raise ReleaseValidationError(
            "installed HTTP server did not report a complete graceful shutdown: "
            f"missing={missing_markers}{_render_server_output(output)}"
        )


def _collect_process_output(process: subprocess.Popen[str]) -> str:
    output, _ = process.communicate()
    return output


def _render_server_output(output: str) -> str:
    if not output:
        return ""
    bounded = output if len(output) <= 4_000 else f"...{output[-4_000:]}"
    return f"; output:\n{bounded.rstrip()}"


def run_regression_artifact_smoke() -> None:
    """Build and smoke target-compatible artifacts without publishing them."""
    validate_regression_inputs()
    with tempfile.TemporaryDirectory(prefix="branespace-unqualified-regression-") as temporary:
        artifacts = build_regression_artifacts(Path(temporary) / "artifacts")
        smoke_regression_install(artifacts)


def artifacts_from_directory(directory: Path) -> ReleaseArtifacts:
    directory = directory.resolve()
    artifacts = ReleaseArtifacts(
        directory=directory,
        wheel=directory / f"branespace-{CORE_VERSION}-py3-none-any.whl",
        sdist=directory / f"branespace-{CORE_VERSION}.tar.gz",
        checksums=directory / "SHA256SUMS",
    )
    if not directory.is_dir():
        raise ReleaseValidationError(f"artifact directory is unavailable: {directory}")
    return artifacts
