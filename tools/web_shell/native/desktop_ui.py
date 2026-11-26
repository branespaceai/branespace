"""Linux/Windows desktop presentation over the existing closed ``shell desktop`` CLI.

This file is copied into the application and runs with its isolated interpreter.
It never reads a database, browser credential or pairing URL. Tk is supplied by
the prepared Python runtime; no additional Python GUI dependency is installed.
"""

from __future__ import annotations

import argparse
import json
import os
import queue
import re
import stat
import subprocess
import sys
import tempfile
import threading
import time
from contextlib import suppress
from pathlib import Path

from branespace.app.runtime.desktop.inputs import read_json as read_application_json
from branespace.app.runtime.desktop.selection import runtime_path
from branespace.app.runtime.desktop.windows import desktop_context as windows_context
from branespace.app.runtime.desktop.windows import desktop_environment
from branespace.app.runtime.inspection.application_updates import (
    clean_check_observation as clean_update_reply,
)

STATES = frozenset(
    {
        "setup_required",
        "foreground",
        "prepared",
        "running",
        "starting",
        "stopped",
        "needs_attention",
        "app_update_required",
        "update_review_required",
        "opened",
        "pairing_opened",
        "verified",
        "package_update_repair_ready",
        "updated",
    }
)
_TEXT = read_application_json(Path(__file__).with_name("desktop_text.json"))
MESSAGES = _TEXT["messages"]
GENERIC_ERROR = _TEXT["generic_error"]
SESSION_ENV = frozenset(
    {
        "DISPLAY",
        "WAYLAND_DISPLAY",
        "XAUTHORITY",
        "XDG_RUNTIME_DIR",
        "DBUS_SESSION_BUS_ADDRESS",
        "XDG_CURRENT_DESKTOP",
        "XDG_SESSION_TYPE",
        "DESKTOP_SESSION",
        "XDG_CONFIG_HOME",
        "XDG_DATA_HOME",
        "LANG",
        "LANGUAGE",
        "LC_ALL",
        "LC_CTYPE",
    }
)
ACTIONS = frozenset(
    {
        "status",
        "check-updates",
        "open",
        "enable",
        "disable",
        "resume",
        "stop",
        "pair",
        "storage-review",
        "update-review",
        "package-repair-plan",
        "package-repair",
    }
)


def unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("Ambiguous desktop document")
        result[key] = value
    return result


def clean_reply(raw: bytes) -> dict:
    """Only the closed native UI protocol crosses into presentation."""
    failure = {"state": "needs_attention", "reason": "operation_unverified"}
    if len(raw) > 8192:
        return failure
    try:
        value = json.loads(raw, object_pairs_hook=unique_object)
    except ValueError, UnicodeError:
        return failure
    if type(value) is dict and value.get("state") == "update_check":
        return clean_update_reply(value)
    if (
        not isinstance(value, dict)
        or type(value.get("state")) is not str
        or value["state"] not in STATES
    ):
        return failure
    result = {"state": value["state"], "reason": "operation_failed"}
    reason = value.get("reason", "")
    if reason == "" or (isinstance(reason, str) and reason in MESSAGES):
        result["reason"] = reason
    for field in ("start_at_login", "background_registered"):
        if type(value.get(field)) is bool:
            result[field] = value[field]
    digest = value.get("expected_update")
    if isinstance(digest, str) and re.fullmatch(r"[0-9a-f]{64}", digest):
        result["expected_update"] = digest
    return result


def read_response(process, deadline):
    """A bounded nonblocking pipe works on Windows and POSIX (Python 3.14)."""
    raw = bytearray()
    descriptor = process.stdout.fileno()
    os.set_blocking(descriptor, False)
    while True:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise TimeoutError
        try:
            block = os.read(descriptor, 8193 - len(raw))
        except BlockingIOError:
            time.sleep(min(0.02, remaining))
            continue
        if not block:
            return bytes(raw)
        raw.extend(block)
        if len(raw) > 8192:
            raise ValueError("Oversized native response")


class NativeCommands:
    """Own only direct CLI children; lifecycle authority remains in Core."""

    def __init__(self, resources: Path, user_home: Path):
        self.resources = resources
        self.user_home = user_home
        self.windows = sys.platform == "win32"
        self.context = windows_context() if self.windows else None
        if self.context is not None and self.context[0] != user_home:
            raise ValueError("The desktop user changed")

    def spawn(self, action: str, home: Path, *, foreground=False, expected_update=None):
        if action not in ACTIONS:
            raise ValueError("Unknown desktop action")
        entry = (
            [str(self.resources / "runtime/python.exe"), "-I", "-B", "-m", "branespace"]
            if self.windows
            else [str(self.resources / "bin/branespace")]
        )
        command = [
            *entry,
            "shell",
            "desktop",
            action,
            "--resources",
            str(self.resources),
            "--home",
            str(home),
        ]
        if expected_update is not None:
            if action not in {"update-review", "package-repair"} or not re.fullmatch(
                r"[0-9a-f]{64}", expected_update
            ):
                raise ValueError("Invalid update selection")
            command.extend(["--expected-update", expected_update])
        environment = {name: os.environ[name] for name in SESSION_ENV if name in os.environ}
        environment.update(HOME=str(self.user_home), PATH="/usr/bin:/bin:/usr/sbin:/sbin")
        options = {}
        if self.windows:
            environment = desktop_environment(self.context)
            # python.exe remains the selected Core interpreter. pythonw.exe
            # hosts only this window; CLI children have no console of their own.
            options["creationflags"] = subprocess.CREATE_NO_WINDOW
        return subprocess.Popen(
            command,
            cwd=str(self.user_home) if self.windows else "/",
            env=environment,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL if foreground else subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            **options,
        )

    def request(self, action: str, home: Path, *, timeout=120, expected_update=None) -> dict:
        """Bound output and waiting; an uncertain operation is never retried."""
        process = None
        try:
            if action == "apply-update":
                from branespace.app.runtime.desktop.application import launch_application_update

                return launch_application_update(self.resources, expected_proposal=expected_update)
            process = self.spawn(action, home, expected_update=expected_update)
            deadline = time.monotonic() + timeout
            raw = read_response(process, deadline)
            process.wait(timeout=max(0.01, deadline - time.monotonic()))
            reply = clean_reply(bytes(raw))
            if reply["state"] == "update_check" and action != "check-updates":
                raise ValueError("Unexpected update observation")
            if process.returncode != 0 and not (
                reply["state"] == "needs_attention"
                or (reply["state"] == "update_check" and reply["status"] == "failed")
            ):
                raise ValueError("Unconfirmed native result")
            return reply
        except OSError, ValueError, TimeoutError, subprocess.TimeoutExpired:
            if process is not None and process.poll() is None:
                with suppress(ProcessLookupError):
                    process.terminate()  # Only this direct operation; never an OS service PID.
                try:
                    process.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    # Keep the process observed/reaped without force-killing uncertain work.
                    threading.Thread(target=process.wait, daemon=True).start()
            return {"state": "needs_attention", "reason": "operation_unverified"}
        finally:
            if process is not None and process.stdout is not None:
                process.stdout.close()


def instance_path(value: str) -> Path:
    if not value or len(value) > 4096 or any(ord(c) < 32 for c in value):
        raise ValueError("Invalid instance folder")
    path = Path(value)
    if not path.is_absolute() or path == path.parent:
        raise ValueError("Choose an absolute instance folder")
    return path.resolve()


class Preferences:
    """Private window preference; not instance selection or database authority."""

    def __init__(self, directory: Path):
        self.directory = directory
        self.path = directory / "desktop-window.json"

    def _check(self, path: Path, *, directory=False):
        info = path.lstat()
        kind = stat.S_ISDIR if directory else stat.S_ISREG
        if not kind(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
            raise ValueError("Unsafe desktop preference")
        if not directory and (info.st_nlink != 1 or info.st_size > 8192):
            raise ValueError("Unsafe desktop preference")

    def load(self, default: Path) -> Path:
        if sys.platform == "win32":
            from branespace.app.runtime.desktop.files import DesktopServiceError, read_bytes

            try:
                raw = read_bytes(self.path)
            except FileNotFoundError:
                return default
            except DesktopServiceError as error:
                raise ValueError("Unsafe desktop preference") from error
            return self._decode(raw)
        if self.directory.parent.resolve(strict=True) != self.directory.parent:
            raise ValueError("Redirected desktop preference")
        if not self.directory.exists() and not self.directory.is_symlink():
            return default
        self._check(self.directory, directory=True)
        if not self.path.exists() and not self.path.is_symlink():
            return default
        self._check(self.path)
        return self._decode(self.path.read_bytes())

    @staticmethod
    def _decode(raw: bytes) -> Path:
        if len(raw) > 8192:
            raise ValueError("Oversized desktop preference")
        value = json.loads(raw, object_pairs_hook=unique_object)
        if type(value) is not dict or set(value) != {"home"} or type(value["home"]) is not str:
            raise ValueError("Invalid desktop preference")
        home = instance_path(value["home"])
        if str(home) != value["home"]:
            raise ValueError("Redirected saved instance")
        return home

    def save(self, home: Path) -> None:
        if sys.platform == "win32":
            from branespace.app.runtime.desktop.files import (
                DesktopServiceError,
                directory,
                write_bytes,
            )

            raw = (json.dumps({"home": str(instance_path(str(home)))}) + "\n").encode()
            if len(raw) > 8192:
                raise ValueError("Oversized desktop preference")
            try:
                directory(self.directory, private=True, create=True)
                write_bytes(self.path, raw, replace=True)
            except DesktopServiceError as error:
                raise ValueError("Unsafe desktop preference") from error
            return
        if self.directory.parent.resolve(strict=True) != self.directory.parent:
            raise ValueError("Redirected desktop preference")
        self.directory.mkdir(mode=0o700, exist_ok=True)
        self._check(self.directory, directory=True)
        if self.path.exists() or self.path.is_symlink():
            self._check(self.path)
        handle, temporary = tempfile.mkstemp(prefix=".desktop-window-", dir=self.directory)
        try:
            with os.fdopen(handle, "w") as stream:
                json.dump({"home": str(instance_path(str(home)))}, stream)
                stream.write("\n")
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temporary, self.path)
        finally:
            Path(temporary).unlink(missing_ok=True)


class DesktopWindow:
    def __init__(self, root, commands: NativeCommands, home: Path, preferences: Preferences):
        from tkinter import filedialog, messagebox, ttk

        self.root, self.commands, self.home, self.preferences = root, commands, home, preferences
        self.dialogs, self.files = messagebox, filedialog
        self.results = queue.Queue()
        self.busy = self.polling = self.closing = self.checking_updates = False
        self.first_observation = True
        self.foreground = None
        self.stopping_foreground = False
        self.after_stop = None
        self.reviewing = False
        self.start_at_login = False
        self.background_registered = False
        self.expected_update = None
        self.epoch = 0
        self.state, self.reason = "loading", ""
        root.title("Branespace")
        root.minsize(600, 360)
        root.protocol("WM_DELETE_WINDOW", self.close)
        frame = ttk.Frame(root, padding=24)
        frame.grid(sticky="nsew")
        root.columnconfigure(0, weight=1)
        root.rowconfigure(0, weight=1)
        frame.columnconfigure(0, weight=1)
        self.heading = ttk.Label(frame, font=("sans-serif", 22, "bold"))
        self.heading.grid(row=0, sticky="w", pady=(0, 16))
        self.detail = ttk.Label(frame, wraplength=560, justify="left")
        self.detail.grid(row=1, sticky="ew", pady=(0, 20))
        self.buttons = {}
        for row, entries in enumerate(
            (
                (
                    ("open", "Set up Branespace", self.open),
                    ("enable", "Enable background startup", self.enable),
                ),
                (
                    ("pair", "Pair this browser…", self.pair),
                    ("stop", "Stop Branespace…", self.stop),
                ),
                (
                    ("disable", "Disable background startup…", self.disable),
                    ("check", "Check for updates…", self.check_updates),
                ),
                (
                    ("choose", "Choose instance…", self.choose),
                    ("storage", "Review storage…", self.storage),
                    ("update", "Review app update…", self.update),
                ),
            ),
            start=2,
        ):
            actions = ttk.Frame(frame)
            actions.grid(row=row, sticky="w", pady=(0, 12))
            for column, (key, title, action) in enumerate(entries):
                button = ttk.Button(actions, text=title, command=action)
                button.grid(row=0, column=column, padx=(0, 8))
                self.buttons[key] = button
        self.location = ttk.Label(frame, wraplength=560, justify="left")
        self.location.grid(row=6, sticky="ew", pady=(8, 10))
        self.buttons["refresh"] = ttk.Button(frame, text="Refresh status", command=self.refresh)
        self.buttons["refresh"].grid(row=7, sticky="w")
        self.render()
        self.refresh()
        self.timer = root.after(100, self.tick)

    def render(self):
        pending = self.busy or self.closing
        initializing = self.state in {"loading", "starting", "setting_up", "reviewing_storage"}
        ready = self.state in {"foreground", "prepared"}
        interrupted = self.reason in {
            "update_incomplete",
            "invalid_update_registration",
            "homebrew_repair_required",
        }
        allowed = {
            "open": not initializing
            and not interrupted
            and self.state not in {"app_update_required", "update_review_required"}
            and self.reason
            not in {"package_registration_incomplete", "package_registration_retiring"},
            "enable": ready,
            "disable": self.background_registered
            and not initializing
            and not interrupted
            and self.state != "app_update_required",
            "pair": self.state in {"running", "foreground"},
            "stop": self.state in {"running", "foreground", "starting"}
            or self.foreground is not None,
            "choose": self.foreground is None,
            "storage": not initializing and not interrupted and self.state != "app_update_required",
            "update": self.package_repair_available()
            or (self.state == "app_update_required" and self.expected_update is not None),
            "refresh": True,
            "check": not self.checking_updates,
        }
        for key, button in self.buttons.items():
            button.state(["!disabled" if allowed[key] and not pending else "disabled"])
        self.buttons["check"].configure(
            text="Checking…" if self.checking_updates else "Check for updates…"
        )
        self.buttons["open"].configure(
            text="Set up Branespace" if self.state == "setup_required" else "Open Branespace"
        )
        self.buttons["enable"].configure(
            text="Finish enabling background startup"
            if self.reason == "package_registration_incomplete"
            else "Resume background startup"
            if self.start_at_login
            else "Enable background startup"
        )
        self.buttons["disable"].configure(
            text="Finish disabling background startup…"
            if self.reason == "package_registration_retiring"
            else "Disable background startup…"
        )
        self.buttons["update"].configure(
            text="Repair interrupted update…"
            if self.package_repair_available()
            else "Review app update…"
        )
        for key, visible in (
            ("enable", ready),
            ("disable", self.background_registered and self.state != "app_update_required"),
            ("update", self.state == "app_update_required" or self.package_repair_available()),
            ("storage", self.state != "app_update_required"),
        ):
            self.buttons[key].grid() if visible else self.buttons[key].grid_remove()
        heading, detail = {
            "setup_required": (
                "Welcome to Branespace",
                (
                    "Set up your instance in the browser and choose its database. Then return here "
                    "to enable background startup."
                ),
            ),
            "foreground": (
                "Finish setting up",
                (
                    "Complete browser pairing, then enable or resume background startup. Branespace"
                    " will restart once and reconnect your workspace."
                ),
            ),
            "prepared": (
                "Background startup is off",
                "Open your workspace to use Branespace. You can enable background startup again here.",
            ),
            "running": (
                "Branespace is running",
                (
                    "Your workspace is ready. You can close this window; Branespace will keep "
                    "running and start when you sign in."
                ),
            ),
            "setting_up": (
                "Complete setup in your browser",
                (
                    "Choose your database and finish pairing. Keep this window open until you "
                    "enable background startup."
                ),
            ),
            "reviewing_storage": (
                "Review storage in your browser",
                (
                    "Review the saved database and confirm any required update there. Then open "
                    "your workspace and return here to resume background startup."
                ),
            ),
            "app_update_required": (
                "Finish updating Branespace",
                (
                    "Review this app update before resuming background startup. Your existing "
                    "workspace and browser pairing will be retained."
                ),
            ),
            "update_review_required": (
                "Finish reviewing this update",
                (
                    "Background startup is paused. Choose Review storage, open your workspace, then"
                    " return here to resume background startup."
                ),
            ),
            "stopped": (
                "Branespace is stopped",
                "Open your workspace to start it again. Its background registration is retained.",
            ),
            "loading": (
                "Checking Branespace",
                "Checking the selected instance and its background service.",
            ),
            "starting": (
                "Starting Branespace",
                "Please wait. Complete database setup in your browser if it opens.",
            ),
        }.get(self.state, ("Branespace needs attention", MESSAGES.get(self.reason, GENERIC_ERROR)))
        if self.reason == "package_registration_incomplete":
            heading, detail = "Finish enabling background startup", MESSAGES[self.reason]
        if pending:
            heading, detail = (
                "Getting Branespace ready",
                "Waiting for the current operation to finish. Please keep this window open.",
            )
        self.heading.configure(text=heading)
        self.detail.configure(text=detail)
        self.location.configure(text="Instance: " + str(self.home))

    def check_updates(self):
        if not self.busy and not self.closing and not self.checking_updates:
            self.checking_updates = True
            self.render()
            self._request("check-updates", "check-updates")

    def offer_application_update(self, reply, message):
        if self.busy or self.closing:
            return
        if self.foreground is not None and self.foreground.poll() is None:
            self.dialogs.showinfo(
                "Branespace updates",
                message + "\nStop the workspace opened by this window, or enable background "
                "startup, before updating.",
                parent=self.root,
            )
            return
        if self.confirm(
            "Update Branespace?",
            message + "\nYour system will ask for administrator approval. This window then closes "
            "and the installer shows progress. Active work postpones the update; idle workspaces "
            "restart automatically.",
        ):
            self.busy = True
            self.epoch += 1
            self.render()
            self._request("apply-update", "apply-update", expected_update=reply["proposal_sha256"])

    def refresh(self):
        if self.polling or self.busy or self.closing:
            return
        self.polling = True
        self._request("status", "status")

    def _request(self, action, kind, *, expected_update=None):
        home, epoch = self.home, self.epoch

        def work():
            reply = self.commands.request(action, home, expected_update=expected_update)
            self.results.put((kind, epoch, reply))

        threading.Thread(target=work, daemon=True).start()

    def tick(self):
        self.timer = None
        while not self.results.empty():
            kind, epoch, reply = self.results.get_nowait()
            if kind == "check-updates":
                self.checking_updates = False
                if self.closing:
                    continue
                reply = clean_update_reply(reply) if reply.get("state") == "update_check" else {}
                message = _TEXT["update_checks"][reply.get("status", "failed")].format(**reply)
                if "checked_at" in reply:
                    message += "\nChecked: " + time.strftime(
                        "%c", time.localtime(reply["checked_at"])
                    )
                if sys.platform in {"win32", "linux"} and reply.get("status") == "available":
                    self.offer_application_update(reply, message)
                else:
                    self.dialogs.showinfo("Branespace updates", message, parent=self.root)
                continue
            if kind == "status":
                self.polling = False
            if epoch != self.epoch:
                continue
            if kind == "apply-update":
                self.busy = False
                if reply.get("state") == "update_launch" and reply.get("status") == "launched":
                    self.closing = True
                elif reply.get("status") != "cancelled":
                    self.dialogs.showerror(
                        "Update could not be started",
                        "Check for updates again. If an installer window opened, inspect its result "
                        "before starting another attempt.",
                        parent=self.root,
                    )
                continue
            if kind == "package-repair-plan":
                self.busy = False
                self.finish_package_review(reply)
                continue
            if kind == "close":
                self.busy = False
                if reply["state"] != "stopped":
                    self.closing = False
                    self.dialogs.showerror(
                        "Shutdown could not be confirmed",
                        MESSAGES["operation_unverified"],
                        parent=self.root,
                    )
                    self.refresh()
                continue
            if kind in {"action", "disable", "foreground-stop"}:
                self.busy = False
                if kind == "foreground-stop" and reply["state"] != "stopped":
                    reply = {"state": "needs_attention", "reason": "operation_unverified"}
                if reply["state"] == "needs_attention":
                    self.after_stop = None
                    self.dialogs.showerror(
                        "Branespace needs attention",
                        MESSAGES.get(reply.get("reason"), GENERIC_ERROR),
                        parent=self.root,
                    )
                elif (
                    kind in {"disable", "foreground-stop"}
                    and self.foreground is not None
                    and self.foreground.poll() is None
                ):
                    self.stopping_foreground = self.busy = True
                elif self.after_stop is not None:
                    if reply["state"] != "stopped":
                        self.after_stop = None
                        self.dialogs.showerror(
                            "Shutdown could not be confirmed",
                            MESSAGES["operation_unverified"],
                            parent=self.root,
                        )
                    elif self.foreground is not None and self.foreground.poll() is None:
                        self.stopping_foreground = self.busy = True
                    else:
                        self.foreground = None
                        self._continue_review()
                self.refresh()
                continue
            if self.busy:
                continue
            self.state, self.reason = reply["state"], reply.get("reason", "")
            self.start_at_login = reply.get("start_at_login", False)
            self.background_registered = reply.get("background_registered", False)
            self.expected_update = reply.get("expected_update")
            if self.foreground is not None and self.foreground.poll() is None:
                if self.reviewing and self.state not in {"foreground", "running"}:
                    self.state = "reviewing_storage"
                elif self.state in {"setup_required", "prepared"}:
                    self.state = "setting_up"
            reopen = (
                self.first_observation
                and self.start_at_login
                and self.state in {"running", "stopped"}
            )
            self.first_observation = False
            if reopen:
                self.open()
        if self.foreground is not None and self.foreground.poll() is not None:
            failed = self.foreground.returncode != 0
            self.foreground = None
            self.reviewing = False
            if self.stopping_foreground:
                self.stopping_foreground = self.busy = False
            elif failed and not self.closing:
                self.dialogs.showerror("Branespace could not open", GENERIC_ERROR, parent=self.root)
            self._continue_review()
            self.refresh()
        if (
            self.closing
            and self.foreground is None
            and not self.polling
            and not self.busy
            and not self.checking_updates
        ):
            self.destroy()
            return
        self.render()
        self.timer = self.root.after(100, self.tick)
        if not hasattr(self, "next_refresh") or time.monotonic() >= self.next_refresh:
            self.next_refresh = time.monotonic() + 2
            self.refresh()

    def perform(self, action):
        if self.busy or self.closing:
            return
        self.epoch += 1
        self.busy = True
        self.render()
        kind = action if action in {"disable", "package-repair-plan"} else "action"
        if action == "stop" and sys.platform == "win32" and self.foreground is not None:
            kind = "foreground-stop"
        self._request(action, kind)

    def launch(self, action, expected_update=None):
        if (
            self.busy
            or self.closing
            or (self.foreground is not None and self.foreground.poll() is None)
        ):
            return
        try:
            self.epoch += 1
            self.foreground = self.commands.spawn(
                action, self.home, foreground=True, expected_update=expected_update
            )
            self.reviewing = action in {"storage-review", "update-review"}
            self.state = "starting"
            self.render()
        except OSError, ValueError:
            self.state, self.reason = "needs_attention", "app_runtime_unavailable"
            self.render()

    def open(self):
        if self.state in {
            "loading",
            "starting",
            "setting_up",
            "reviewing_storage",
            "app_update_required",
            "update_review_required",
        }:
            return
        if self.start_at_login or self.foreground is not None:
            self.perform("open")
        else:
            self.launch("open")

    def enable(self):
        self.perform("resume" if self.start_at_login else "enable")

    def disable(self):
        if (
            self.busy
            or self.closing
            or not self.background_registered
            or self.state
            in {"loading", "starting", "setting_up", "reviewing_storage", "app_update_required"}
        ):
            return
        if self.confirm(
            "Disable background startup?",
            (
                "Branespace will stop this workspace and stop starting at sign-in. Your instance "
                "data and browser pairing are kept. You can open Branespace manually and enable "
                "background startup again."
            ),
        ):
            self.perform("disable")

    def confirm(self, title, text):
        return self.dialogs.askokcancel(title, text, parent=self.root)

    def pair(self):
        if self.confirm(
            "Pair this browser?",
            "This grants the default browser profile access to the selected local instance.",
        ):
            self.perform("pair")

    def storage(self):
        if self.confirm(
            "Review this instance’s storage?",
            (
                "Branespace will stop this instance and open its saved database for review. "
                "Database updates require separate confirmation in the browser. Return here to "
                "resume background startup."
            ),
        ):
            self.review("storage-review")

    def update(self):
        if self.package_repair_available():
            self.perform("package-repair-plan")
            return
        if self.expected_update and self.confirm(
            "Review this app update?",
            (
                "Branespace will stop this instance and register this app for it. Its saved "
                "database will open for review; updates require separate confirmation. "
                "Background startup remains paused until you resume it."
            ),
        ):
            self.review("update-review", self.expected_update)

    def package_repair_available(self):
        return (
            sys.platform in {"linux", "win32"}
            and self.state == "needs_attention"
            and self.reason == "update_incomplete"
        )

    def finish_package_review(self, reply):
        digest = reply.get("expected_update")
        if reply["state"] == "package_update_repair_ready" and digest:
            if self.confirm(
                "Finish this interrupted update?",
                "The package files and database update are complete. Finish updating this account’s "
                "instances and resume only those that were running before the update.",
            ):
                self.epoch += 1
                self.busy = True
                self._request("package-repair", "action", expected_update=digest)
        elif reply["state"] != "updated":
            self.dialogs.showerror(
                "This update needs further recovery",
                MESSAGES.get(reply.get("reason"), GENERIC_ERROR),
                parent=self.root,
            )
        self.refresh()

    def review(self, action, expected_update=None):
        if self.busy or self.closing:
            return
        if self.foreground is not None and self.foreground.poll() is None:
            # A successful explicit stop must settle this window's first-run
            # launcher before starting another. Unknown stop results never advance.
            self.after_stop = (action, expected_update)
            self.perform("stop")
        else:
            self.launch(action, expected_update)

    def _continue_review(self):
        if self.after_stop is not None and not self.busy and not self.closing:
            action, digest = self.after_stop
            self.after_stop = None
            self.launch(action, digest)

    def stop(self):
        if not self.confirm(
            "Stop Branespace?",
            (
                "Your workspace will be unavailable until you open it again. Current work will "
                "settle before shutdown."
            ),
        ):
            return
        if (
            sys.platform != "win32"
            and self.foreground is not None
            and self.state
            in {
                "starting",
                "setting_up",
                "reviewing_storage",
            }
        ):
            self.epoch += 1
            self.stopping_foreground = self.busy = True
            self.foreground.terminate()
            self.render()
        else:
            self.perform("stop")

    def choose(self):
        if self.busy or self.foreground is not None:
            return
        chosen = self.files.askdirectory(
            title="Choose a Branespace instance folder", mustexist=False, parent=self.root
        )
        if not chosen:
            return
        try:
            home = instance_path(chosen)
            self.preferences.save(home)
        except OSError, ValueError:
            self.dialogs.showerror(
                "Instance choice was not saved",
                (
                    "Choose a writable folder and check your desktop preference file. The previous "
                    "selection was retained."
                ),
                parent=self.root,
            )
            return
        self.home, self.state = home, "loading"
        self.epoch += 1
        self.first_observation = False
        self.render()
        self.refresh()

    def close(self):
        if self.busy or self.closing:
            return
        if self.foreground is not None and self.foreground.poll() is None:
            if not self.confirm(
                "Stop setup and close?",
                (
                    "Background startup has not taken over this window’s workspace. Closing stops "
                    "that setup or storage review. Your data is retained."
                ),
            ):
                return
            self.closing = True
            self.epoch += 1
            if sys.platform == "win32":
                # TerminateProcess is not POSIX SIGTERM. Keep the window until
                # the existing native shutdown acknowledges and our child exits.
                self.busy = True
                self._request("stop", "close")
            else:
                self.foreground.terminate()
            self.render()
        elif self.polling or self.checking_updates:
            self.closing = True  # Reap the in-flight read before closing the window.
            self.render()
        else:
            self.destroy()  # A registered background service remains running.

    def destroy(self):
        if self.timer is not None:
            self.root.after_cancel(self.timer)
            self.timer = None
        self.root.destroy()


def main() -> int:
    parser = argparse.ArgumentParser(description="Open the Branespace desktop controls.")
    parser.add_argument("--resources", type=Path, required=True)
    parser.add_argument("--home", type=Path)
    args = parser.parse_args()
    interpreter = {"linux": "runtime/bin/python3.14", "win32": "runtime/pythonw.exe"}.get(
        sys.platform
    )
    if (
        interpreter is None
        or not args.resources.is_absolute()
        or runtime_path(sys.executable) != args.resources / interpreter
        or runtime_path(__file__) != args.resources / "desktop/desktop_ui.py"
    ):
        parser.error("Use the complete application's bundled desktop launcher.")
    if sys.platform == "win32":
        # Before Tk or worker threads: only OS-selected paths reach the desktop
        # and its explicitly elevated updater. No inherited startup hooks/secrets.
        environment = desktop_environment(windows_context())
        os.environ.clear()
        os.environ.update(environment)
    import tkinter
    from tkinter import filedialog, messagebox

    root = tkinter.Tk(className="Branespace")
    try:
        user_home = windows_context()[0] if sys.platform == "win32" else Path.home()
        commands = NativeCommands(args.resources, user_home)
    except OSError, ValueError, RuntimeError:
        messagebox.showerror(
            "Desktop controls unavailable",
            "Open the complete Branespace app from your own non-administrator desktop session.",
            parent=root,
        )
        root.destroy()
        return 1
    preferences = Preferences(user_home / ".branespace-desktop")
    try:
        home = (
            instance_path(str(args.home))
            if args.home
            else preferences.load(user_home / ".branespace")
        )
    except OSError, ValueError:
        messagebox.showwarning(
            "Choose an instance explicitly",
            (
                "The saved desktop preference could not be read. Choose an instance folder for "
                "this window. No new instance was selected automatically."
            ),
            parent=root,
        )
        chosen = filedialog.askdirectory(
            title="Choose a Branespace instance folder", mustexist=False, parent=root
        )
        if not chosen:
            root.destroy()
            return 1
        home = instance_path(chosen)
    DesktopWindow(root, commands, home, preferences)
    root.mainloop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
