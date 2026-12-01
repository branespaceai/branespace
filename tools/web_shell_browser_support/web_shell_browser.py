"""Safari WebDriver lifecycle for concrete Web Shell qualification.

The public surface owns one exact Safari runtime, one bounded W3C session, and
one detached process group.  Artifact selection, Core/Shell launch, and release
policy remain outside this module.
"""

from __future__ import annotations

import os
import subprocess
import sys
import time
from collections.abc import Sequence
from contextlib import suppress
from pathlib import Path

if __package__ in {None, ""}:
    # Workers run with ``-I -S``.  Re-admit only this exact source repository so
    # they can import their audited support modules without ambient PYTHONPATH.
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from tools.web_shell_browser_support.protocol import (  # noqa: E402
    WebDriverClient,
    WebDriverElement,
    WebDriverKey,
    WebDriverProtocolError,
    WebDriverSession,
    WebDriverUnavailable,
    run_http_worker,
)
from tools.web_shell_browser_support.runtime import (  # noqa: E402
    MAX_CLEANUP_SECONDS,
    MAX_COMMAND_TIMEOUT_SECONDS,
    MAX_STARTUP_TIMEOUT_SECONDS,
    SAFARI_BUNDLE_PATH,
    SAFARIDRIVER_PATH,
    SafariRuntimeCoordinates,
    WebShellBrowserError,
    capture_safari_runtime_coordinates,
    closed_environment,
    create_private_workspace,
    process_has_exited,
    remove_private_workspace,
    start_detached_process,
    supervise_safaridriver,
    supervise_safaridriver_version,
    terminate_process_group,
    validated_port,
    validated_timeout,
)


class SafariWebDriver:
    """Own one safaridriver process group and its bounded WebDriver session."""

    def __init__(
        self,
        *,
        process: subprocess.Popen[bytes],
        workspace: Path,
        client: WebDriverClient,
        coordinates: SafariRuntimeCoordinates,
        cleanup_grace_seconds: float,
        coordinate_timeout_seconds: float,
    ) -> None:
        self._process = process
        self._workspace: Path | None = workspace
        self._client = client
        self.coordinates = coordinates
        self._cleanup_grace_seconds = cleanup_grace_seconds
        self._coordinate_timeout_seconds = coordinate_timeout_seconds
        self._closed = False

    @classmethod
    def launch(
        cls,
        *,
        port: int,
        startup_timeout_seconds: float = 20.0,
        command_timeout_seconds: float = 5.0,
        cleanup_grace_seconds: float = 3.0,
    ) -> SafariWebDriver:
        safe_port = validated_port(port)
        startup_timeout = validated_timeout(
            startup_timeout_seconds,
            maximum=MAX_STARTUP_TIMEOUT_SECONDS,
            label="safaridriver startup",
        )
        command_timeout = validated_timeout(
            command_timeout_seconds,
            maximum=MAX_COMMAND_TIMEOUT_SECONDS,
            label="WebDriver command",
        )
        cleanup_grace = validated_timeout(
            cleanup_grace_seconds,
            maximum=MAX_CLEANUP_SECONDS,
            label="safaridriver cleanup",
        )
        coordinates = capture_safari_runtime_coordinates(timeout_seconds=command_timeout)
        workspace = create_private_workspace("branespace-safaridriver-")
        process: subprocess.Popen[bytes] | None = None
        driver: SafariWebDriver | None = None
        try:
            process = start_detached_process(
                (
                    sys.executable,
                    "-I",
                    "-S",
                    "-B",
                    str(Path(__file__).resolve()),
                    "--supervise",
                    str(os.getpid()),
                    str(safe_port),
                    str(workspace),
                ),
                cwd=workspace,
                environment=closed_environment(workspace),
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout_seconds=command_timeout,
            )
            driver = cls(
                process=process,
                workspace=workspace,
                client=WebDriverClient(
                    port=safe_port,
                    expected_safari_version=coordinates.safari_version,
                    timeout_seconds=command_timeout,
                ),
                coordinates=coordinates,
                cleanup_grace_seconds=cleanup_grace,
                coordinate_timeout_seconds=command_timeout,
            )
            driver._wait_until_ready(timeout_seconds=startup_timeout)
            return driver
        except BaseException:
            if driver is not None:
                driver._close_preserving_active_exception()
            else:
                if process is not None:
                    with suppress(BaseException):
                        terminate_process_group(process, grace_seconds=cleanup_grace)
                with suppress(BaseException):
                    remove_private_workspace(workspace)
            raise

    @property
    def client(self) -> WebDriverClient:
        if self._closed:
            raise WebShellBrowserError("Safari WebDriver is closed")
        if process_has_exited(self._process):
            raise WebShellBrowserError("safaridriver exited during browser execution")
        return self._client

    def create_session(self) -> WebDriverSession:
        return self.client.create_session()

    def navigate(self, url: str) -> None:
        self.client.navigate(url)

    def current_url(self) -> str:
        return self.client.current_url()

    def set_window_size(self, *, width: int, height: int) -> None:
        self.client.set_window_size(width=width, height=height)

    def refresh(self) -> None:
        self.client.refresh()

    def find_css(self, selector: str) -> WebDriverElement:
        return self.client.find_css(selector)

    def find_css_all(self, selector: str) -> tuple[WebDriverElement, ...]:
        return self.client.find_css_all(selector)

    def click(self, element: WebDriverElement) -> None:
        self.client.click(element)

    def element_text(self, element: WebDriverElement) -> str:
        return self.client.element_text(element)

    def element_attribute(self, element: WebDriverElement, name: str) -> str | None:
        return self.client.element_attribute(element, name)

    def element_property(self, element: WebDriverElement, name: str) -> object:
        return self.client.element_property(element, name)

    def active_element(self) -> WebDriverElement:
        return self.client.active_element()

    def send_keys(self, element: WebDriverElement, text: str) -> None:
        self.client.send_keys(element, text)

    def press_key(
        self,
        key: WebDriverKey,
        *,
        modifiers: Sequence[WebDriverKey] = (),
    ) -> None:
        self.client.press_key(key, modifiers=modifiers)

    def execute_script(self, script: str, *, arguments: Sequence[object] = ()) -> object:
        return self.client.execute_script(script, arguments=arguments)

    def execute_async_script(
        self,
        script: str,
        *,
        arguments: Sequence[object] = (),
        timeout_seconds: float | None = None,
    ) -> object:
        return self.client.execute_async_script(
            script,
            arguments=arguments,
            timeout_seconds=timeout_seconds,
        )

    def alert_text(self) -> str:
        return self.client.alert_text()

    def accept_alert(self) -> None:
        self.client.accept_alert()

    def dismiss_alert(self) -> None:
        self.client.dismiss_alert()

    def set_alert_text(self, text: str) -> None:
        self.client.set_alert_text(text)

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        first_error: BaseException | None = None
        try:
            self._client.close_session()
        except BaseException as exc:
            first_error = exc
        try:
            terminate_process_group(
                self._process,
                grace_seconds=self._cleanup_grace_seconds,
            )
        except BaseException as exc:
            if first_error is None:
                first_error = exc
        try:
            final_coordinates = capture_safari_runtime_coordinates(
                timeout_seconds=self._coordinate_timeout_seconds
            )
            if final_coordinates != self.coordinates:
                raise WebShellBrowserError(
                    "Safari runtime coordinates changed during browser execution"
                )
        except BaseException as exc:
            if first_error is None:
                first_error = exc
        workspace = self._workspace
        self._workspace = None
        if workspace is not None:
            try:
                remove_private_workspace(workspace)
            except BaseException as exc:
                if first_error is None:
                    first_error = exc
        if first_error is not None:
            if not isinstance(first_error, Exception):
                raise first_error
            if isinstance(first_error, WebShellBrowserError):
                raise first_error
            raise WebShellBrowserError("Safari WebDriver cleanup failed") from None

    def __enter__(self) -> SafariWebDriver:
        if self._closed:
            raise WebShellBrowserError("Safari WebDriver is closed")
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        traceback: object,
    ) -> bool:
        del exc, traceback
        if exc_type is None:
            self.close()
        else:
            self._close_preserving_active_exception()
        return False

    def _close_preserving_active_exception(self) -> None:
        with suppress(BaseException):
            self.close()

    def _wait_until_ready(self, *, timeout_seconds: float) -> None:
        deadline = time.monotonic() + timeout_seconds
        while True:
            if process_has_exited(self._process):
                raise WebShellBrowserError("safaridriver exited before becoming ready")
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise WebShellBrowserError("safaridriver did not become ready before its deadline")
            try:
                if self._client.status(
                    timeout_seconds=min(self._client.command_timeout_seconds, remaining)
                ):
                    if process_has_exited(self._process):
                        raise WebShellBrowserError("safaridriver exited before becoming ready")
                    return
            except WebDriverUnavailable:
                if process_has_exited(self._process):
                    raise WebShellBrowserError(
                        "safaridriver exited before becoming ready"
                    ) from None
            time.sleep(min(0.05, max(0.0, deadline - time.monotonic())))


def _main(arguments: Sequence[str]) -> int:
    if len(arguments) == 4 and arguments[0] == "--supervise":
        return supervise_safaridriver(arguments[1], arguments[2], arguments[3])
    if len(arguments) == 3 and arguments[0] == "--version-worker":
        return supervise_safaridriver_version(arguments[1], arguments[2])
    if len(arguments) == 5 and arguments[0] == "--http-worker":
        return run_http_worker(arguments[1], arguments[2], arguments[3], arguments[4])
    return 2


__all__ = (
    "SAFARIDRIVER_PATH",
    "SAFARI_BUNDLE_PATH",
    "SafariRuntimeCoordinates",
    "SafariWebDriver",
    "WebDriverClient",
    "WebDriverElement",
    "WebDriverKey",
    "WebDriverProtocolError",
    "WebDriverSession",
    "WebShellBrowserError",
    "capture_safari_runtime_coordinates",
)


if __name__ == "__main__":
    try:
        exit_code = _main(tuple(sys.argv[1:]))
    except Exception:
        exit_code = 2
    raise SystemExit(exit_code)
