"""Deliver the installed CLI's explicit test-browser navigation over a private pipe."""

from __future__ import annotations

import os
import stat
import sys
import threading
import webbrowser
from pathlib import Path
from urllib.parse import urlsplit

from branespace.app.cli.main import main as installed_cli
from branespace.app.runtime.desktop.tls import configure_bundled_tls
from branespace.app.runtime.web_shell.control import (
    WebShellControlRequest,
    WebShellControlUnavailableError,
    request_installed_runtime_control,
)
from branespace.app.runtime.web_shell.protocol import _require_trusted_launch_url


class ReviewBrowser:
    def __init__(self, descriptor: int) -> None:
        if descriptor <= 2 or not stat.S_ISFIFO(os.fstat(descriptor).st_mode):
            raise ValueError("a private browser delivery pipe is required")
        os.set_inheritable(descriptor, False)
        self._descriptor = descriptor
        self._lock = threading.Lock()

    def open(self, url: str, new: int = 0, autoraise: bool = True) -> bool:
        del new, autoraise
        _require_trusted_launch_url(url, shell_origin=None)
        data = (url + "\n").encode("ascii")
        with self._lock:
            if self._descriptor < 0 or len(data) > 2048:
                return False
            try:
                return os.write(self._descriptor, data) == len(data)
            finally:
                os.close(self._descriptor)
                self._descriptor = -1

    def close(self) -> None:
        with self._lock:
            if self._descriptor >= 0:
                os.close(self._descriptor)
                self._descriptor = -1


def _status(home: Path):
    try:
        return request_installed_runtime_control(home, WebShellControlRequest.create("status"))
    except WebShellControlUnavailableError:
        return None


def _pair_review_browser(
    home: Path, origin: str, stop: threading.Event, browser: ReviewBrowser
) -> None:
    # Only read status while waiting. The fresh browser gets one explicit native
    # pairing request for the previously observed, stable origin after restart.
    try:
        while not stop.wait(0.1):
            status = _status(home)
            if status is None:
                continue
            if status.state == "ok" and status.shell_origin == origin:
                installed_cli(["shell", "pair", "--home", str(home), "--browser", "safari"])
            return
    finally:
        browser.close()


def main(arguments: list[str]) -> int:
    if not sys.flags.isolated or not sys.flags.dont_write_bytecode:
        return 2
    descriptor, previous_origin, *options = arguments
    if previous_origin != "-" and urlsplit(previous_origin).hostname != "127.0.0.1":
        return 2
    home = Path(options[options.index("--home") + 1])
    browser = ReviewBrowser(int(descriptor))
    stop = threading.Event()
    pairing = None
    try:
        if _status(home) is not None:
            return 1
        webbrowser.register("safari", None, browser, preferred=True)
        if webbrowser.get("safari") is not browser or webbrowser.get() is not browser:
            return 1
        configure_bundled_tls()
        if previous_origin != "-":
            pairing = threading.Thread(
                target=_pair_review_browser, args=(home, previous_origin, stop, browser)
            )
            pairing.start()
        return installed_cli(["shell", "launch", *options, "--browser", "safari"])
    finally:
        stop.set()
        browser.close()
        if pairing is not None:
            pairing.join()


if __name__ == "__main__":
    try:
        outcome = main(sys.argv[1:])
    except Exception:
        outcome = 1
    raise SystemExit(outcome)
