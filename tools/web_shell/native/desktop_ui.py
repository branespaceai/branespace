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
from branespace.app.runtime.desktop.windows import desktop_environment, update_owner
from branespace.app.runtime.inspection.application_updates import (
    clean_check_observation as clean_update_reply,
)
from branespace.surfaces.desktop.protocol import (
    ACTIONS,
    SESSION_ENV,
    clean_desktop_reply,
    linux_browser_data_dirs,
    read_response,
    unique_object,
)

_TEXT = read_application_json(Path(__file__).with_name("desktop_text.json"))
MESSAGES = _TEXT["messages"]
GENERIC_ERROR = _TEXT["generic_error"]


def clean_reply(raw: bytes) -> dict:
    return clean_desktop_reply(raw, messages=MESSAGES, clean_update_reply=clean_update_reply)


class NativeCommands:
    """Own only direct CLI children; lifecycle authority remains in Core."""

    def __init__(self, resources: Path, user_home: Path):
        self.resources, self.user_home = resources, user_home
        self.windows = sys.platform == "win32"
        self.context = windows_context() if self.windows else None
        if self.context is not None and self.context[0] != user_home:
            raise ValueError("The desktop user changed")

    def spawn(
        self,
        action: str,
        home: Path,
        *,
        foreground=False,
        expected_update=None,
        confirm_origin_rebind=False,
    ):
        if action not in ACTIONS:
            raise ValueError("Unknown desktop action")
        if confirm_origin_rebind != (action == "origin-rebind"):
            raise ValueError("Invalid origin rebind confirmation")
        entry = (
            [str(self.resources / "runtime/python.exe"), "-I", "-B", "-m", "branespace"]
            if self.windows
            else [str(self.resources / "bin/branespace")]
        )
        command = [*entry, "shell", "desktop", action]
        command.extend(["--resources", str(self.resources), "--home", str(home)])
        if expected_update is not None:
            if action not in {"update-review", "package-repair"} or not re.fullmatch(
                r"[0-9a-f]{64}", expected_update
            ):
                raise ValueError("Invalid update selection")
            command.extend(["--expected-update", expected_update])
        if confirm_origin_rebind:
            command.append("--confirm-origin-rebind")
        environment = {name: os.environ[name] for name in SESSION_ENV if name in os.environ}
        environment.update(HOME=str(self.user_home), PATH="/usr/bin:/bin:/usr/sbin:/sbin")
        if sys.platform == "linux" and action in {
            "open",
            "pair",
            "storage-review",
            "update-review",
            "origin-rebind",
        }:
            data_dirs = linux_browser_data_dirs(os.environ.get("XDG_DATA_DIRS", ""))
            if data_dirs:
                environment["XDG_DATA_DIRS"] = data_dirs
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

    def request(
        self, action: str, home: Path, *, timeout: float | None = None, expected_update=None
    ) -> dict:
        """Bound output and waiting; an uncertain operation is never retried."""
        if timeout is None:
            timeout = 180 if action in {"enable", "resume"} else 120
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
            if process is not None:
                # Denied cleanup must not strand the window waiting for a status reply.
                with suppress(OSError):
                    if process.poll() is None:
                        process.terminate()  # Only this direct child, never a service PID.
                try:
                    process.wait(timeout=5)
                except OSError, subprocess.TimeoutExpired:
                    # Keep the process observed/reaped without force-killing uncertain work.
                    threading.Thread(target=process.wait, daemon=True).start()
            return {"state": "needs_attention", "reason": "operation_unverified"}
        finally:
            if process is not None and process.stdout is not None:
                with suppress(OSError):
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
    _INITIALIZING = {"loading", "starting", "setting_up", "reviewing_storage"}
    enabling = awaiting_pairing = polling_pairing = rebinding_origin = False
    stopping_foreground = report_failure = setup_launch = False
    after_stop = None
    update_info = ""
    installer_unconfirmed = False

    def __init__(
        self, root, commands: NativeCommands, home: Path, preferences: Preferences, icon=None
    ):
        from tkinter import filedialog, messagebox

        from branespace.surfaces.desktop.launcher import LauncherView

        self.root, self.commands, self.home, self.preferences = root, commands, home, preferences
        self.dialogs, self.files = messagebox, filedialog
        self.results = queue.Queue()
        self.busy = self.polling = self.closing = self.checking_updates = False
        self.opening = self.reviewing = False
        self.first_observation = True
        self.foreground = self.pending_update = self.expected_update = None
        self.start_at_login = self.background_registered = False
        self.epoch = 0
        self.state, self.reason = "loading", ""
        root.title("Branespace")
        root.protocol("WM_DELETE_WINDOW", self.close)
        self.view = LauncherView(
            root,
            {
                "open": self.open,
                "enable": self.enable,
                "disable": self.disable,
                "pair": self.pair,
                "stop": self.stop,
                "choose": self.choose,
                "storage": self.storage,
                "update": self.update,
                "check": self.check_updates,
                "refresh": self.refresh,
            },
            icon,
        )
        self.heading, self.detail, self.location = (
            self.view.heading,
            self.view.detail,
            self.view.location,
        )
        self.buttons = self.view.buttons
        self.render()
        self.refresh()
        self.timer = root.after(100, self.tick)

    def render(self):
        pending = self.busy or self.closing
        initializing = self.state in self._INITIALIZING
        ready = self.state in {"foreground", "prepared"}
        blocked = self.reason in {
            "setup_host",
            "setup_release",
            "update_incomplete",
            "invalid_update_registration",
            "homebrew_repair_required",
        }
        can_manage = not (
            self.enabling or initializing or blocked or self.state == "app_update_required"
        )
        allowed = {
            "open": can_manage
            and not self.opening
            and self.state != "update_review_required"
            and self.reason
            not in {"package_registration_incomplete", "package_registration_retiring"},
            "enable": ready and not self.enabling,
            "disable": self.background_registered and can_manage,
            "pair": self.state in {"running", "foreground", "prepared"}
            or (self.awaiting_pairing and self.foreground is not None and self.state != "starting"),
            "stop": self.state in {"running", "foreground", "starting"}
            or self.foreground is not None,
            "choose": self.foreground is None and not self.enabling,
            "storage": can_manage,
            "update": not self.enabling
            and (
                self.package_repair_available()
                or self.origin_rebind_available()
                or (self.state == "app_update_required" and self.expected_update is not None)
            ),
            "refresh": True,
            "check": not (self.checking_updates or self.installer_unconfirmed),
        }
        for key, button in self.buttons.items():
            button.state(["!disabled" if allowed[key] and not pending else "disabled"])
        self.buttons["check"].configure(
            text="Checking…" if self.checking_updates else "Check for updates…"
        )
        self.buttons["open"].configure(
            text="Opening…"
            if self.opening
            else "Set up Branespace"
            if self.state == "setup_required"
            else "Open Branespace"
        )
        self.view.show_open_progress(self.opening or self.enabling)
        self.buttons["enable"].configure(
            text="Enabling background startup…"
            if self.enabling
            else "Finish enabling background startup"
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
            else "Use a new local port…"
            if self.origin_rebind_available()
            else "Review app update…"
        )
        for key, visible in (
            ("enable", ready or self.enabling),
            ("disable", self.background_registered and self.state != "app_update_required"),
            (
                "update",
                self.state == "app_update_required"
                or self.package_repair_available()
                or self.origin_rebind_available(),
            ),
            ("storage", self.state != "app_update_required"),
        ):
            self.buttons[key].grid() if visible else self.buttons[key].grid_remove()
        heading, detail = _TEXT["states"].get(
            self.state, ("Branespace needs attention", MESSAGES.get(self.reason, GENERIC_ERROR))
        )
        if (
            self.state == "needs_attention"
            and self.background_registered
            and self.reason
            in {
                "startup_failed",
                "service_needs_attention",
                "shell_origin_in_use",
                "origin_rebind_incomplete",
                "interrupted_start",
                "recovery_limit",
                "runtime_recovery_failed",
            }
        ):
            heading, detail = "Background startup needs attention", MESSAGES[self.reason]
        elif self.reason == "package_registration_incomplete":
            heading, detail = "Finish enabling background startup", MESSAGES[self.reason]
        elif self.setup_launch and self.report_failure and self.state == "setup_required":
            heading, detail = _TEXT["setup_failed"]
            detail = MESSAGES.get(self.reason, detail)
        if self.opening:
            heading, detail = _TEXT["opening"]
        elif self.enabling:
            heading = "Enabling background startup…"
            detail = (
                "Finish pairing in your browser. Branespace will finish enabling background startup automatically."
                if self.awaiting_pairing
                else "Registering and starting your background service. Please keep this window open."
            )
        elif pending:
            heading, detail = (
                "Getting Branespace ready",
                "Waiting for the current operation to finish. Please keep this window open.",
            )
        self.heading.configure(text=heading)
        self.detail.configure(text=detail)
        self.location.configure(text=str(self.home))
        self.view.reveal_attention(
            self.state in {"needs_attention", "update_review_required"}
            or self.reason in {"package_registration_incomplete", "package_registration_retiring"}
        )

    def check_updates(self):
        if not (self.busy or self.closing or self.checking_updates or self.installer_unconfirmed):
            self.checking_updates = True
            self.render()
            self._request("check-updates", "check-updates")

    def offer_application_update(self, reply, message):
        if self.busy or self.closing or self.installer_unconfirmed:
            return
        prompts = _TEXT["update_handoff"]
        # A Windows installer must wait for the foreground process to settle.
        if self.foreground is not None and (
            sys.platform == "win32" or self.foreground.poll() is None
        ):
            self.dialogs.showinfo("Branespace updates", message + prompts["stop"], parent=self.root)
            return
        if self.confirm("Update Branespace?", message + prompts["confirm"]):
            self.busy = True
            self.epoch += 1
            self.render()
            self.update_info = "\n\n" + message if sys.platform == "win32" else ""
            proposal = reply["proposal_sha256"]
            if sys.platform == "linux" and self.polling:
                # The status child must release its package lease before the installer starts.
                self.pending_update = proposal
            else:
                self._request("apply-update", "apply-update", expected_update=proposal)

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

    def show_failure(self, reason, title="Branespace needs attention", *, check_browser=False):
        if check_browser and reason not in MESSAGES:
            self.dialogs.showerror(*_TEXT["request_unconfirmed"], parent=self.root)
        else:
            self.dialogs.showerror(title, MESSAGES.get(reason, GENERIC_ERROR), parent=self.root)

    def tick(self):
        self.timer = None
        while not self.results.empty():
            kind, epoch, reply = self.results.get_nowait()
            if kind == "check-updates":
                self.checking_updates = False
                if self.closing:
                    continue
                reply = clean_update_reply(reply) if reply.get("state") == "update_check" else {}
                key = reply.get("reason", reply.get("status", "failed"))
                message = _TEXT["update_checks"][key].format(**reply)
                if "checked_at" in reply:
                    message += "\nChecked: " + time.strftime(
                        "%c", time.localtime(reply["checked_at"])
                    )
                if sys.platform in {"win32", "linux"} and reply.get("status") == "available":
                    if sys.platform == "win32":
                        owner = update_owner(self.commands.resources, reply)
                        message += _TEXT["update_owner"][owner]
                    self.offer_application_update(reply, message)
                else:
                    self.dialogs.showinfo("Branespace updates", message, parent=self.root)
                continue
            if kind == "status":
                self.polling = False
                if self.busy and self.pending_update is not None:
                    proposal, self.pending_update = self.pending_update, None
                    self._request("apply-update", "apply-update", expected_update=proposal)
                    continue
            if kind == "pairing-status":
                self.polling_pairing = False
            if epoch != self.epoch:
                if kind == "status":
                    self.refresh()
                continue
            if kind == "pairing-status":
                if self.awaiting_pairing and not self.busy and not self.closing:
                    if reply["state"] == "paired":
                        self.awaiting_pairing = False
                        self.enabling = True
                        self.perform("resume" if self.start_at_login else "enable")
                    elif reply["state"] == "needs_attention":
                        self.enabling = self.awaiting_pairing = False
                        self.render()
                        self.show_failure(reply.get("reason"))
                        self.refresh()
                continue
            if kind == "pair":
                self.busy = False
                if reply["state"] == "needs_attention":
                    self.enabling = self.awaiting_pairing = False
                    self.render()
                    self.show_failure(reply.get("reason"))
                self.refresh()
                continue
            if kind == "apply-update":
                self.busy = False
                status = reply.get("status") if reply.get("state") == "update_launch" else "failed"
                if status == "cancelled":
                    continue
                if status != "launched":
                    if sys.platform != "win32" or status not in ("blocked", "unconfirmed"):
                        status = "failed"
                    self.installer_unconfirmed = status != "failed"
                    self.render()
                    title, detail = _TEXT["update_handoff"][status]
                    detail += self.update_info
                    if status != "unconfirmed":
                        self.dialogs.showerror(title, detail, parent=self.root)
                        continue
                    if not self.dialogs.askyesno(title, detail, parent=self.root, default="no"):
                        continue
                self.closing = True
                self.destroy()
                return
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
            if kind in {"action", "open", "disable", "foreground-stop"}:
                self.busy = False
                if kind == "open":
                    self.opening = False
                    self.render()
                elif kind == "action" and self.enabling:
                    if (
                        reply["state"] == "needs_attention"
                        and reply.get("reason") == "browser_pairing_required"
                    ):
                        self._continue_enable_after_pairing()
                        continue
                    self.enabling = self.awaiting_pairing = False
                    self.render()
                if kind == "foreground-stop" and reply["state"] != "stopped":
                    reply = {"state": "needs_attention", "reason": "operation_unverified"}
                if reply["state"] == "needs_attention":
                    self.after_stop = None
                    self.show_failure(reply.get("reason"), check_browser=kind == "open")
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
                if self.rebinding_origin and self.state == "foreground":
                    self.rebinding_origin = False
                    self.enabling = self.awaiting_pairing = self.start_at_login
                elif self.rebinding_origin and self.state != "running":
                    self.state = "starting"
                elif self.reviewing and self.state not in {"foreground", "running"}:
                    self.state = "reviewing_storage"
                elif self.state == "setup_required":
                    self.state = "setting_up"
                elif self.state == "prepared" or (self.opening and self.state == "stopped"):
                    self.state = "starting"
            if self.state != "starting":
                self.opening = False
            if self.setup_launch and self.state in {"foreground", "running"}:
                self.setup_launch = self.report_failure = False
            keep_setup = self.setup_launch and self.state == "setup_required"
            if self.report_failure and not keep_setup and self.reason != "operation_unverified":
                self.report_failure = False
                inline = {"needs_attention", "app_update_required", "update_review_required"}
                if self.state not in inline:
                    self.render()
                    if self.state == "prepared" and not self.reason:
                        self.dialogs.showerror(*_TEXT["workspace_stopped"], parent=self.root)
                    elif self.state in {"foreground", "running", "starting"}:
                        self.show_failure(self.reason, check_browser=True)
                    else:
                        self.show_failure(self.reason, "Branespace could not open")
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
            self.reviewing = self.rebinding_origin = self.opening = False
            if self.awaiting_pairing or (failed and not self.busy):
                self.enabling = self.awaiting_pairing = False
                self.render()
            if self.stopping_foreground:
                self.stopping_foreground = self.busy = False
            elif failed and not self.closing:
                self.report_failure = True
            # A command may still owe us its acknowledgement even after the
            # child exits. Its request already retired earlier status polls.
            if not self.busy:
                self.epoch += 1
            self._continue_review()
            self.refresh()
        idle = not (self.polling or self.polling_pairing or self.busy or self.checking_updates)
        if self.closing and self.foreground is None and idle:
            self.destroy()
            return
        self.render()
        self.timer = self.root.after(100, self.tick)
        if not hasattr(self, "next_refresh") or time.monotonic() >= self.next_refresh:
            self.next_refresh = time.monotonic() + 2
            self.refresh()
            if (
                self.awaiting_pairing
                and not self.polling_pairing
                and not self.busy
                and not self.closing
            ):
                self.polling_pairing = True
                self._request("pairing-status", "pairing-status")

    def perform(self, action):
        if self.busy or self.closing:
            return
        self.epoch += 1
        self.busy = True
        self.render()
        kind = action if action in {"open", "disable", "pair", "package-repair-plan"} else "action"
        if action == "stop" and sys.platform == "win32" and self.foreground is not None:
            kind = "foreground-stop"
        self._request(action, kind)

    def launch(self, action, expected_update=None, *, confirm_origin_rebind=False):
        if (
            self.busy
            or self.closing
            or (self.foreground is not None and self.foreground.poll() is None)
        ):
            return
        try:
            self.epoch += 1
            self.report_failure = False
            self.setup_launch = action == "open" and self.state == "setup_required"
            self.foreground = self.commands.spawn(
                action,
                self.home,
                foreground=True,
                expected_update=expected_update,
                confirm_origin_rebind=confirm_origin_rebind,
            )
            self.reviewing = action in {"storage-review", "update-review"}
            self.state = "starting"
            self.render()
        except OSError, ValueError:
            self.opening = self.enabling = self.awaiting_pairing = self.rebinding_origin = False
            self.state, self.reason = "needs_attention", "app_runtime_unavailable"
            self.render()

    def open(self):
        if (
            self.opening
            or self.busy
            or self.closing
            or self.state in self._INITIALIZING
            or self.state in {"app_update_required", "update_review_required"}
        ):
            return
        self.opening = True
        self.render()
        self.root.update_idletasks()
        # A child can exit between ticks. A fresh session must outlive the Open request timeout.
        if self.start_at_login or (self.foreground is not None and self.foreground.poll() is None):
            self.perform("open")
        else:
            self.launch("open")

    def enable(self):
        if (
            self.enabling
            or self.busy
            or self.closing
            or self.state not in {"foreground", "prepared"}
        ):
            return
        self.enabling = True
        self.render()
        if hasattr(self, "root"):
            self.root.update_idletasks()
        self.perform("resume" if self.start_at_login else "enable")

    def _continue_enable_after_pairing(self):
        if not self.confirm(*_TEXT["dialogs"]["pair_for_enable"]):
            self.enabling = self.awaiting_pairing = False
            self.render()
            self.refresh()
            return
        self.awaiting_pairing = True
        self.render()
        if self.state in {"running", "foreground"} or (
            self.foreground is not None and self.foreground.poll() is None
        ):
            self.perform("pair")
        else:
            self.launch("pair")

    def disable(self):
        if (
            self.busy
            or self.enabling
            or self.closing
            or not self.background_registered
            or self.state
            in {"loading", "starting", "setting_up", "reviewing_storage", "app_update_required"}
        ):
            return
        if self.confirm(*_TEXT["dialogs"]["disable"]):
            self.perform("disable")

    def confirm(self, title, text):
        return self.dialogs.askokcancel(title, text, parent=self.root)

    def pair(self):
        if self.confirm(*_TEXT["dialogs"]["pair"]):
            if self.state == "prepared" and self.foreground is None:
                self.launch("pair")
            else:
                self.perform("pair")

    def storage(self):
        if self.confirm(*_TEXT["dialogs"]["storage"]):
            self.review("storage-review")

    def update(self):
        if self.package_repair_available():
            self.perform("package-repair-plan")
            return
        if self.origin_rebind_available():
            if self.confirm(*_TEXT["dialogs"]["origin_rebind"]):
                self.rebinding_origin = True
                self.launch("origin-rebind", confirm_origin_rebind=True)
            return
        if self.expected_update and self.confirm(*_TEXT["dialogs"]["update_review"]):
            self.review("update-review", self.expected_update)

    def origin_rebind_available(self):
        return (
            self.state == "needs_attention"
            and self.reason in {"shell_origin_in_use", "origin_rebind_incomplete"}
            and self.foreground is None
        )

    def package_repair_available(self):
        return (
            sys.platform in {"linux", "win32"}
            and self.state == "needs_attention"
            and self.reason == "update_incomplete"
        )

    def finish_package_review(self, reply):
        digest = reply.get("expected_update")
        if reply["state"] == "package_update_repair_ready" and digest:
            if self.confirm(*_TEXT["dialogs"]["package_repair"]):
                self.epoch += 1
                self.busy = True
                self._request("package-repair", "action", expected_update=digest)
        elif reply["state"] != "updated":
            self.show_failure(reply.get("reason"), "This update needs further recovery")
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
        if not self.confirm(*_TEXT["dialogs"]["stop"]):
            return
        self.enabling = self.awaiting_pairing = False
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
        if self.busy or self.enabling or self.foreground is not None:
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
            self.dialogs.showerror(*_TEXT["dialogs"]["save_failed"], parent=self.root)
            return
        self.home, self.state, self.report_failure = home, "loading", False
        self.epoch += 1
        self.first_observation = False
        self.render()
        self.refresh()

    def close(self):
        if self.busy or self.closing:
            return
        if self.foreground is not None and self.foreground.poll() is None:
            if not self.confirm(*_TEXT["dialogs"]["close_setup"]):
                return
            self.enabling = self.awaiting_pairing = False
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
        elif self.polling or self.polling_pairing or self.checking_updates:
            self.enabling = self.awaiting_pairing = False
            self.closing = True  # Reap the in-flight read before closing the window.
            self.render()
        else:
            self.enabling = self.awaiting_pairing = False
            self.destroy()  # A registered background service remains running.

    def destroy(self):
        if self.timer is not None:
            self.root.after_cancel(self.timer)
            self.timer = None
        self.view.show_open_progress(False)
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
    from branespace.app.runtime.desktop.files import DesktopServiceError
    from branespace.app.runtime.desktop.inputs import read_bytes

    try:
        icon = tkinter.PhotoImage(
            master=root, data=read_bytes(args.resources / "desktop/branespace.png")
        )
    except DesktopServiceError, OSError, tkinter.TclError:
        icon = None
    DesktopWindow(root, commands, home, preferences, icon=icon)
    root.mainloop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
