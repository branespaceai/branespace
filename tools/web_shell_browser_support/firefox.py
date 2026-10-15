"""Explicit native Linux Firefox observations and bounded WebDriver custody.

Browser and driver executables are operator-selected, root-owned inputs. This
module measures them; it does not download software or qualify a release.
"""

from __future__ import annotations

import configparser
import hashlib
import os
import platform
import re
import subprocess
import sys
import time
from contextlib import suppress
from dataclasses import asdict, dataclass
from pathlib import Path

if __package__ in {None, ""}:
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from tools.release_foundation.process import run_captured_process_bytes  # noqa: E402
from tools.web_shell_browser_support import runtime  # noqa: E402
from tools.web_shell_browser_support.protocol import (  # noqa: E402
    FirefoxSelection,
    WebDriverClient,
    WebDriverUnavailable,
)

WebShellBrowserError = runtime.WebShellBrowserError


@dataclass(frozen=True, slots=True)
class FirefoxRuntimeCoordinates:
    browser: runtime._ExecutableSnapshot
    driver: runtime._ExecutableSnapshot
    version: str
    build: str
    architecture: str
    application_ini_sha256: str
    browser_version_output_sha256: str
    driver_version: str
    driver_version_output_sha256: str

    def manifest_identity(self) -> dict[str, str]:
        return {
            "name": "firefox",
            "version": self.version,
            "build": self.build,
            "platform": "linux",
            "architecture": self.architecture,
            "firefox_binary_sha256": self.browser.sha256,
            "firefox_application_ini_sha256": self.application_ini_sha256,
            "firefox_version_output_sha256": self.browser_version_output_sha256,
            "geckodriver_version": self.driver_version,
            "geckodriver_binary_sha256": self.driver.sha256,
            "geckodriver_version_output_sha256": self.driver_version_output_sha256,
        }

    def as_dict(self) -> dict:
        return {
            "identity": self.manifest_identity(),
            "browser_executable": asdict(self.browser),
            "driver_executable": asdict(self.driver),
        }


def _digest(raw: bytes) -> str:
    return "sha256:" + hashlib.sha256(raw).hexdigest()


def _native_executable(path: Path, architecture: str, *, label: str):
    try:
        canonical = (
            isinstance(path, Path) and path.is_absolute() and path.resolve(strict=True) == path
        )
    except OSError:
        canonical = False
    if not canonical:
        raise WebShellBrowserError(f"{label} must be an explicit canonical path")
    snapshot = runtime._snapshot_executable(path, label=label)
    with path.open("rb") as stream:
        header = stream.read(20)
    if (
        header[:7] != b"\x7fELF\x02\x01\x01"
        or int.from_bytes(header[18:20], "little") != {"arm64": 183, "x86_64": 62}[architecture]
    ):
        raise WebShellBrowserError(f"{label} is not a native Linux executable")
    return snapshot


def capture_firefox_runtime_coordinates(
    browser_binary: Path, driver_binary: Path, *, timeout_seconds: float = 5.0
) -> FirefoxRuntimeCoordinates:
    if sys.platform != "linux" or platform.machine() not in ("aarch64", "x86_64"):
        raise WebShellBrowserError("Firefox observation requires native aarch64 or x86_64 Linux")
    architecture = "arm64" if platform.machine() == "aarch64" else "x86_64"
    timeout = runtime.validated_timeout(
        timeout_seconds, maximum=runtime.MAX_COMMAND_TIMEOUT_SECONDS, label="Firefox observation"
    )
    browser = _native_executable(browser_binary, architecture, label="Firefox executable")
    driver = _native_executable(driver_binary, architecture, label="geckodriver executable")
    metadata_path = browser_binary.parent / "application.ini"
    metadata_bytes = runtime._read_bounded_regular_file(
        metadata_path, maximum_bytes=64 * 1024, label="Firefox application metadata"
    )
    metadata = configparser.ConfigParser(interpolation=None)
    try:
        metadata.read_string(metadata_bytes.decode("utf-8"))
        version, build = metadata["App"]["Version"], metadata["App"]["BuildID"]
        if metadata["App"]["Name"] != "Firefox" or metadata["App"]["Vendor"] != "Mozilla":
            raise ValueError
        FirefoxSelection(browser_binary, version, build)
    except (ValueError, UnicodeError, KeyError, configparser.Error) as error:
        raise WebShellBrowserError("Firefox application metadata is invalid") from error
    workspace = runtime.create_private_workspace("branespace-firefox-coordinate-")
    try:
        outputs = [
            run_captured_process_bytes(
                (str(path), "--version"),
                cwd=workspace,
                environment=runtime.closed_environment(workspace),
                timeout_seconds=timeout,
                maximum_bytes=4096,
                label=label,
                child_umask=0o077,
            )
            for path, label in (
                (browser_binary, "Firefox version"),
                (driver_binary, "geckodriver version"),
            )
        ]
    finally:
        runtime.remove_private_workspace(workspace)
    if not re.fullmatch(
        rb"Mozilla Firefox " + re.escape(version.encode()) + rb"(?:esr)?\s*", outputs[0]
    ):
        raise WebShellBrowserError("Firefox executable version differs from its metadata")
    driver_version = re.match(rb"geckodriver ([0-9]+\.[0-9]+\.[0-9]+) \(", outputs[1])
    if driver_version is None:
        raise WebShellBrowserError("geckodriver version output is invalid")
    if (
        browser != _native_executable(browser_binary, architecture, label="Firefox executable")
        or driver != _native_executable(driver_binary, architecture, label="geckodriver executable")
        or metadata_bytes
        != runtime._read_bounded_regular_file(
            metadata_path, maximum_bytes=64 * 1024, label="Firefox application metadata"
        )
    ):
        raise WebShellBrowserError("Firefox coordinates changed during capture")
    return FirefoxRuntimeCoordinates(
        browser,
        driver,
        version,
        build,
        architecture,
        _digest(metadata_bytes),
        _digest(outputs[0]),
        driver_version[1].decode("ascii"),
        _digest(outputs[1]),
    )


class FirefoxWebDriver:
    """One temporary headless Linux browser profile, using the common W3C client."""

    def __init__(self, process, workspace, client, coordinates, timeout):
        self._process, self._workspace, self._client = process, workspace, client
        self.coordinates = coordinates
        self._timeout = timeout
        self._closed = False

    @classmethod
    def launch(
        cls,
        *,
        port: int,
        browser_binary: Path,
        driver_binary: Path,
        startup_timeout_seconds: float = 30,
        command_timeout_seconds: float = 15,
    ) -> FirefoxWebDriver:
        port = runtime.validated_port(port)
        startup_timeout = runtime.validated_timeout(
            startup_timeout_seconds,
            maximum=runtime.MAX_STARTUP_TIMEOUT_SECONDS,
            label="Firefox startup",
        )
        timeout = runtime.validated_timeout(
            command_timeout_seconds,
            maximum=runtime.MAX_COMMAND_TIMEOUT_SECONDS,
            label="Firefox command",
        )
        coordinates = capture_firefox_runtime_coordinates(
            browser_binary, driver_binary, timeout_seconds=timeout
        )
        workspace = runtime.create_private_workspace("branespace-firefox-")
        process = None
        driver = None
        try:
            process = runtime.start_detached_process(
                (
                    sys.executable,
                    "-I",
                    "-S",
                    "-B",
                    str(Path(__file__).resolve()),
                    "--supervise",
                    str(os.getpid()),
                    str(port),
                    str(workspace),
                    str(browser_binary),
                    str(driver_binary),
                ),
                cwd=workspace,
                environment=runtime.closed_environment(workspace),
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout_seconds=timeout,
            )
            client = WebDriverClient(
                port=port,
                firefox=FirefoxSelection(browser_binary, coordinates.version, coordinates.build),
                timeout_seconds=timeout,
            )
            driver = cls(process, workspace, client, coordinates, timeout)
            deadline = time.monotonic() + startup_timeout
            while True:
                if runtime.process_has_exited(process):
                    raise WebShellBrowserError("geckodriver exited before becoming ready")
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise WebShellBrowserError("geckodriver startup deadline exceeded")
                try:
                    if client.status(timeout_seconds=min(timeout, remaining)):
                        return driver
                except WebDriverUnavailable:
                    pass
                time.sleep(min(0.05, max(0, deadline - time.monotonic())))
        except BaseException:
            if driver is not None:
                with suppress(BaseException):
                    driver.close()
            else:
                if process is not None:
                    with suppress(BaseException):
                        runtime.terminate_process_group(process, grace_seconds=3)
                with suppress(BaseException):
                    runtime.remove_private_workspace(workspace)
            raise

    @property
    def client(self) -> WebDriverClient:
        if self._closed or runtime.process_has_exited(self._process):
            raise WebShellBrowserError("Firefox driver is unavailable")
        return self._client

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        first_error = None
        for operation in (
            self._client.close_session,
            lambda: runtime.terminate_process_group(self._process, grace_seconds=3),
            self._check_final_coordinates,
            lambda: runtime.remove_private_workspace(self._workspace),
        ):
            try:
                operation()
            except BaseException as error:
                if first_error is None:
                    first_error = error
        if first_error is not None:
            raise first_error

    def _check_final_coordinates(self) -> None:
        observed = capture_firefox_runtime_coordinates(
            Path(self.coordinates.browser.fixed_path),
            Path(self.coordinates.driver.fixed_path),
            timeout_seconds=self._timeout,
        )
        if observed != self.coordinates:
            raise WebShellBrowserError("Firefox coordinates changed during browser execution")

    def __enter__(self):
        return self

    def __exit__(self, kind, error, traceback):
        if kind is None:
            self.close()
        else:
            with suppress(BaseException):
                self.close()
        return False


def _main(arguments: list[str]) -> int:
    if len(arguments) != 6 or arguments[0] != "--supervise":
        return 2
    parent, port, workspace, browser, driver = arguments[1:]
    coordinates = capture_firefox_runtime_coordinates(Path(browser), Path(driver))
    return runtime.supervise_driver_process(
        parent_pid=int(parent),
        workspace=Path(workspace),
        arguments=(
            coordinates.driver.fixed_path,
            "--host",
            "127.0.0.1",
            "--port",
            str(runtime.validated_port(int(port))),
            "--binary",
            coordinates.browser.fixed_path,
            "--log",
            "fatal",
        ),
    )


if __name__ == "__main__":
    try:
        code = _main(sys.argv[1:])
    except Exception:
        code = 2
    raise SystemExit(code)
