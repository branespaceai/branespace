"""Private Playwright stdio client restricted to the existing attachment scenario."""

from __future__ import annotations

import hashlib
import io
import json
import os
import plistlib
import re
import select
import subprocess
import tarfile
import time
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from tools.web_shell.acceptance.agentic_ui import _DURABLE_ASSISTANT_TEXT, _INSERT_DRAFT_TEXT
from tools.web_shell.acceptance.onboarding_system_ui import _VISIBLE_ELEMENT_SCRIPT
from tools.web_shell.acceptance.web_shell_acceptance_contract import WebShellAcceptanceError
from tools.web_shell.runtime_harness.browser import (
    _CLEAR_STORAGE_SCRIPT,
    _PREFLIGHT_SCRIPT,
    _STORAGE_SCRIPT,
    _URL_CUSTODY_SCRIPT,
)
from tools.web_shell.runtime_harness.runtime_launcher import TrustedLaunch
from tools.web_shell_browser_support.web_shell_browser import (
    WebDriverElement,
    WebDriverProtocolError,
)

# The exact published playwright-core 1.66.0-alpha-2026-11-18 npm tarball used by the real row.
PLAYWRIGHT_SHA256 = "sha256:b2225299c14479f069a523adf141ea2bb890dc974c28fbce13d35134d61a86c0"
CHROME_APP = Path("/Applications/Google Chrome.app/Contents")
_SYNC = {_DURABLE_ASSISTANT_TEXT, _INSERT_DRAFT_TEXT, _VISIBLE_ELEMENT_SCRIPT, _URL_CUSTODY_SCRIPT}
_ASYNC = {_CLEAR_STORAGE_SCRIPT, _PREFLIGHT_SCRIPT, _STORAGE_SCRIPT}


def _require(ok: bool, label: str) -> None:
    if not ok:
        raise WebShellAcceptanceError(f"Chrome history {label} failed")


def _digest(path: Path) -> str:
    with path.open("rb") as stream:
        return "sha256:" + hashlib.file_digest(stream, "sha256").hexdigest()


def browser_coordinates() -> tuple[Path, dict[str, str]]:
    info = plistlib.loads((CHROME_APP / "Info.plist").read_bytes())
    version = info["CFBundleShortVersionString"]
    _require(
        info["CFBundleIdentifier"] == "com.google.Chrome"
        and re.fullmatch(r"[0-9]+(?:\.[0-9]+){3}", version) is not None,
        "browser identity",
    )
    executable = CHROME_APP / "MacOS/Google Chrome"
    framework = (
        CHROME_APP
        / "Frameworks/Google Chrome Framework.framework/Versions"
        / version
        / "Google Chrome Framework"
    )
    _require(
        framework.resolve(strict=True) == framework
        and executable.resolve(strict=True) == executable,
        "browser path",
    )
    return executable, {
        "product": "Google Chrome",
        "version": version,
        "browser_executable_sha256": _digest(executable),
        "browser_framework_sha256": _digest(framework),
    }


def _unpack_control(archive: Path, work: Path) -> Path:
    _require(archive.resolve(strict=True) == archive, "control archive path")
    with archive.open("rb") as stream:
        data = stream.read(4 * 1024 * 1024 + 1)
    _require(
        "sha256:" + hashlib.sha256(data).hexdigest() == PLAYWRIGHT_SHA256, "control archive digest"
    )
    with tarfile.open(fileobj=io.BytesIO(data), mode="r:gz") as tar:
        tar.extractall(work, filter="data")
    return work / "package/index.js"


class ChromeHistoryDriver:
    def __init__(self, process, launch: TrustedLaunch):
        self._process = process
        self._launch = launch
        self._generation = id(self)

    def exchange(self, request, *, timeout: float = 15):
        p = self._process
        p.stdin.write(json.dumps(request, separators=(",", ":")).encode() + b"\n")
        p.stdin.flush()
        _require(bool(select.select([p.stdout], [], [], timeout)[0]), "control deadline")
        line = p.stdout.readline(131073)
        _require(0 < len(line) <= 131072 and line.endswith(b"\n"), "response size")
        reply = json.loads(line)
        if type(reply) is dict and reply.get("ok") is False:
            stage = reply.get("stage")
            if stage in (
                "initialization",
                "launch",
                "context",
                "target",
                "command_line",
                "profile_path",
                "browser_flags",
                "context_identity",
                "process_identity",
                "control",
            ):
                raise WebShellAcceptanceError(f"Chrome history {stage} was unavailable")
        _require(
            type(reply) is dict and reply.get("ok") is True and set(reply) == {"ok", "out"},
            "control response",
        )
        return reply["out"]

    def _element(self, ordinal):
        _require(type(ordinal) is int and ordinal > 0, "element identity")
        return WebDriverElement(str(ordinal), self._generation)

    def _id(self, element: WebDriverElement) -> int:
        _require(
            isinstance(element, WebDriverElement) and element._generation == self._generation,
            "element custody",
        )
        return int(element._identifier)

    def find_css(self, selector):
        result = self.exchange(["find_css", selector])
        if result is None:
            raise WebDriverProtocolError(operation="element query", error_code="no such element")
        return self._element(result)

    def find_css_all(self, selector):
        return tuple(self._element(i) for i in self.exchange(["find_css_all", selector]))

    def element_text(self, element):
        return self.exchange(["element_text", self._id(element)])

    def element_property(self, element, name):
        return self.exchange(["element_property", self._id(element), name])

    def element_attribute(self, element, name):
        return self.exchange(["element_attribute", self._id(element), name])

    def click(self, element):
        self.exchange(["click", self._id(element)])

    def send_keys(self, element, path):
        self.exchange(["send_keys", self._id(element), path])

    def navigate(self, url):
        _require(
            url in (self._launch.origin + "/missing.js?acceptance-preflight=1", self._launch.url()),
            "selected navigation",
        )
        self.exchange(["navigate", url])

    def current_url(self):
        return self.exchange(["current_url"])

    def refresh(self):
        self.exchange(["refresh"])

    def execute_script(self, script, *, arguments=()):
        _require(script in _SYNC, "selected observation")
        encoded = [
            {"element": self._id(item)} if isinstance(item, WebDriverElement) else item
            for item in arguments
        ]
        result = self.exchange(["execute_script", script, encoded])
        if type(result) is dict and set(result) == {"element"}:
            return self._element(result["element"])
        return result

    def execute_async_script(self, script, *, arguments=(), timeout_seconds=8):
        _require(script in _ASYNC, "selected origin observation")
        return self.exchange(["execute_async_script", script, arguments], timeout=timeout_seconds)


@contextmanager
def chrome_history_browser(
    *, node: Path, archive: Path, work: Path, launch: TrustedLaunch, files: tuple[Path, Path, Path]
) -> Iterator[tuple]:
    work.mkdir(mode=0o700)
    control = _unpack_control(archive, work)
    executable, coordinates = browser_coordinates()
    for path, role, extension in zip(
        files, ("current", "unsupported", "drift"), ("png", "txt", "png"), strict=True
    ):
        _require(
            path.resolve(strict=True) == path
            and path.is_file()
            and path.parent == work.parent / "attachment-fixtures"
            and re.fullmatch(rf"{role}-[0-9a-f]{{32}}\.{extension}", path.name) is not None,
            "attachment path",
        )
    env = {
        "HOME": str(work),
        "TMPDIR": str(work),
        "XDG_CONFIG_HOME": str(work),
        "XDG_CACHE_HOME": str(work),
        "PATH": "/usr/bin:/bin",
        "PLAYWRIGHT_SKIP_BROWSER_DOWNLOAD": "1",
    }
    p = subprocess.Popen(
        [node, Path(__file__).with_suffix(".cjs")],
        cwd=work,
        env=env,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        start_new_session=True,
    )
    driver = ChromeHistoryDriver(p, launch)
    pid = None
    try:
        hello = driver.exchange(
            {
                "control": str(control),
                "executable": str(executable),
                "origin": launch.origin,
                "files": [str(path) for path in files],
            },
            timeout=30,
        )
        pid = hello.pop("owned_browser_pid")
        _require(
            type(pid) is int
            and pid > 1
            and pid != os.getpid()
            and hello["version"] == coordinates["version"]
            and hello["fresh_context"] is True
            and hello["reduced_motion"] is False,
            "running browser",
        )
        yield driver, {**hello, **coordinates, "playwright_sha256": PLAYWRIGHT_SHA256}
    finally:
        # EOF shuts the owned Playwright browser even when a command failed before acknowledgment.
        p.stdin.close()
        try:
            p.wait(timeout=12)
        except subprocess.TimeoutExpired:
            p.terminate()
            p.wait(timeout=10)
        finally:
            p.stdout.close()
        if pid is not None:
            deadline = time.monotonic() + 5
            while time.monotonic() < deadline:
                try:
                    os.kill(pid, 0)
                except ProcessLookupError:
                    break
                time.sleep(0.05)
            else:
                raise WebShellAcceptanceError("Chrome history browser did not exit")
        _require(
            (pid is None or p.returncode == 0)
            and browser_coordinates() == (executable, coordinates),
            "browser closure",
        )
