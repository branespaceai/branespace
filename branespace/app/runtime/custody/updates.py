"""Same-user instance coordination for installation-owner updates and removal.

The caller runs outside the replaced installation and supplies running homes
from its verified consumer inventory after candidate/storage preflight. This
composes existing native controls; it neither establishes that inventory nor
grants package replacement or storage authority.
A stopped group still requires native exclusive application custody. Missing
responses are reconciled by inspection, never by replaying a mutation.
"""

from __future__ import annotations

import math
import os
import threading
import time
from contextlib import ExitStack, suppress
from dataclasses import dataclass, replace
from pathlib import Path
from uuid import uuid4

from branespace.app.runtime.desktop.files import DesktopServiceError
from branespace.app.runtime.web_shell.control import (
    WebShellControlError,
    WebShellUpdateRequest,
    WebShellUpdateResult,
    request_installed_runtime_control,
)


@dataclass(frozen=True, slots=True)
class InstanceUpdateObservation:
    home: Path
    generation_id: str
    update_id: str
    selection_digest: str
    state: str


class InstanceUpdateGroup:
    """One bounded coordination attempt; observations are not durable receipts.

    Mutating methods have a single caller. `inspect` may reconcile an uncertain
    result later without stopping, restarting or replaying any instance action.
    """

    def __init__(self, homes: tuple[Path, ...], *, update_id: str, selection_digest: str):
        if type(homes) is not tuple or not 1 <= len(homes) <= 64:
            raise ValueError("An update requires a bounded running-instance inventory.")
        if any(not isinstance(home, Path) or not home.is_absolute() for home in homes):
            raise ValueError("Update homes must be absolute paths.")
        if os.name == "nt":
            from branespace.bootstrap.windows.custody import private_directory

            # Keep the admitted spelling used by native controls. Windows short
            # names can address the same directory; compare retained file IDs
            # after no-reparse inspection, not independently rewritten paths.
            with ExitStack() as custody:
                identities = tuple(
                    custody.enter_context(private_directory(home)).require().identity
                    for home in homes
                )
        else:
            identities = tuple(home.resolve(strict=True) for home in homes)
            if identities != homes:
                raise ValueError("Update homes must be canonical paths.")
        if len(set(identities)) != len(identities):
            raise ValueError("Update homes must identify distinct directories.")
        # Use the native protocol's exact identity validation, without dispatch.
        WebShellUpdateRequest(
            str(uuid4()), "prepare_update", str(uuid4()), update_id, selection_digest
        )
        self._owner = threading.current_thread()
        self._homes = homes
        self._update_id = update_id
        self._selection_digest = selection_digest
        self._bindings: dict[Path, WebShellUpdateRequest] = {}
        self._states: dict[Path, str] = {}
        self._prepare_sent: set[Path] = set()
        self._cancel_sent: set[Path] = set()
        self._stop_started = False
        self._started = False
        self._state = "uninspected"

    @property
    def state(self) -> str:
        return self._state

    @property
    def observations(self) -> tuple[InstanceUpdateObservation, ...]:
        return tuple(
            InstanceUpdateObservation(
                home,
                request.generation_id,
                request.update_id,
                request.selection_digest,
                self._states[home],
            )
            for home, request in self._bindings.items()
        )

    def _deadline(self, timeout_seconds: float) -> float:
        if threading.current_thread() is not self._owner:
            raise RuntimeError("Update coordination must remain on its owning thread.")
        if (
            type(timeout_seconds) not in {int, float}
            or not math.isfinite(timeout_seconds)
            or not 0 < timeout_seconds <= 30
        ):
            raise ValueError("Update observation requires a finite bounded timeout.")
        return time.monotonic() + timeout_seconds

    @staticmethod
    def _request(home: Path, request: WebShellUpdateRequest, deadline: float):
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return None
        try:
            result = request_installed_runtime_control(
                home, request, timeout_seconds=min(2.0, remaining)
            )
            if type(result) is not WebShellUpdateResult:
                return None
            result.require_response_to(request)
            return result
        except WebShellControlError:
            return None

    def _call(self, home: Path, operation: str, deadline: float):
        request = replace(self._bindings[home], request_id=str(uuid4()), operation=operation)
        result = self._request(home, request, deadline)
        self._states[home] = result.state if result is not None else "unavailable"

    def _refresh(self, deadline: float):
        for home in self._bindings:
            if home in self._prepare_sent:
                self._call(home, "inspect_update", deadline)
                if home in self._cancel_sent and self._states[home] == "unavailable":
                    # A lost preparation may never have been accepted. Only a
                    # current idle observation from the SAME generation proves
                    # there is no remaining hold; a timeout or new owner does not.
                    current = self._request(
                        home, WebShellUpdateRequest(str(uuid4()), "inspect_update"), deadline
                    )
                    if (
                        current is not None
                        and current.state == "idle"
                        and current.generation_id == self._bindings[home].generation_id
                    ):
                        self._states[home] = "idle"

    def _wait(self, expected: set[str], transitional: set[str], deadline: float):
        while self._prepare_sent:
            states = {self._states[home] for home in self._prepare_sent}
            if states <= expected:
                return True
            if not states <= expected | transitional or time.monotonic() >= deadline:
                return False
            time.sleep(min(0.05, max(0, deadline - time.monotonic())))
            self._refresh(deadline)
        return True

    def prepare(self, *, timeout_seconds: float = 15) -> str:
        deadline = self._deadline(timeout_seconds)
        if self._started:
            raise RuntimeError("Reconcile this update with inspection; do not repeat preparation.")
        self._started = True
        # Inspect all generations before acquiring any hold. A stale generation
        # cannot prepare/cancel an unrelated replacement supervisor.
        for home in self._homes:
            current = self._request(
                home, WebShellUpdateRequest(str(uuid4()), "inspect_update"), deadline
            )
            if current is None or current.state != "idle":
                self._state = "postponed"
                return self._state
            self._bindings[home] = WebShellUpdateRequest(
                str(uuid4()),
                "prepare_update",
                current.generation_id,
                self._update_id,
                self._selection_digest,
            )
            self._states[home] = "idle"
        for home in self._homes:
            if time.monotonic() >= deadline:
                break
            # Retain intent before sending, including a lost acknowledgement.
            self._prepare_sent.add(home)
            self._call(home, "prepare_update", deadline)
        if len(self._prepare_sent) == len(self._homes) and self._wait(
            {"ready"}, {"preparing", "unavailable"}, deadline
        ):
            self._state = "ready"
            return self._state
        return self.cancel(timeout_seconds=timeout_seconds)

    def cancel(self, *, timeout_seconds: float = 15) -> str:
        deadline = self._deadline(timeout_seconds)
        if self._stop_started:
            raise RuntimeError("Shutdown has begun; cancellation cannot reopen this update.")
        for home in self._bindings:
            if home not in self._prepare_sent or home in self._cancel_sent:
                continue
            if self._states[home] in {"cancelled", "postponed"}:
                continue
            if time.monotonic() >= deadline:
                break
            self._cancel_sent.add(home)
            self._call(home, "cancel_update", deadline)
        released = self._wait(
            {"idle", "cancelled", "postponed"}, {"cancelling", "unavailable"}, deadline
        )
        self._state = "postponed" if released else "unavailable"
        return self._state

    def stop(self, *, timeout_seconds: float = 15) -> str:
        deadline = self._deadline(timeout_seconds)
        if self._stop_started:
            return self.inspect(timeout_seconds=timeout_seconds)
        if self._state != "ready":
            raise RuntimeError("Every running instance must be prepared before shutdown.")
        self._refresh(deadline)
        if any(self._states[home] != "ready" for home in self._homes):
            return self.cancel(timeout_seconds=timeout_seconds)
        # From the first shutdown dispatch onwards, all private custody remains
        # held. A partially stopped group needs reconciliation, never rollback.
        self._stop_started = True
        self._state = "unavailable"
        for home in self._homes:
            if time.monotonic() >= deadline:
                break
            self._call(home, "stop_update", deadline)
        stopped = self._wait({"stopped"}, {"stopping", "unavailable"}, deadline)
        self._state = "stopped" if stopped else "unavailable"
        return self._state

    def inspect(self, *, timeout_seconds: float = 15) -> str:
        deadline = self._deadline(timeout_seconds)
        self._refresh(deadline)
        states = {self._states[home] for home in self._prepare_sent}
        if self._stop_started:
            self._state = "stopped" if states == {"stopped"} else "unavailable"
        elif self._cancel_sent or self._state == "postponed":
            self._state = (
                "postponed" if states <= {"idle", "cancelled", "postponed"} else "unavailable"
            )
        elif len(self._prepare_sent) == len(self._homes) and states == {"ready"}:
            self._state = "ready"
        else:
            self._state = "unavailable"
        return self._state


class _PackageOwnerRetirement:
    """One ordinary account; shared package files remain the native parent's job.

    All owners prepare before any retirement. The parent then releases its public
    inventory lease, letting each owner perform existing exact registration CAS.
    New consumers may postpone the final file-removal guard, never escape it.
    """

    def __init__(self, anchor, snapshot, operation, digest):
        from branespace.app.runtime.desktop.bundles import sync_directory
        from branespace.app.runtime.desktop.files import directory, json_bytes, write_bytes

        self.snapshot, self.operation, self.digest = snapshot, operation, digest
        self.owner = os.getpid(), threading.get_ident()
        self.custody = ExitStack()
        self.group, self.state = None, "inspected"
        self.active = True
        workspace = anchor.directory.parent.parent / "package-removals"
        directory(workspace, private=True, create=True)
        self.attempt = workspace / operation
        self.attempt.mkdir(mode=0o700)
        write_bytes(
            self.attempt / "intent.json",
            json_bytes(
                {
                    "schema": "branespace.package_owner_retirement.v1",
                    "operation": operation,
                    "request_sha256": digest,
                    "private_inventory_sha256": snapshot.sha256,
                    "registrations": [item.evidence() for item in snapshot.consumers],
                }
            ),
        )
        self._phase("inspected")
        sync_directory(workspace)

    def _phase(self, phase):
        from branespace.app.runtime.desktop.files import json_bytes, write_bytes

        self.state = phase
        write_bytes(
            self.attempt / "state.json",
            json_bytes(
                {
                    "schema": "branespace.package_owner_retirement_state.v1",
                    "phase": phase,
                }
            ),
            replace=True,
        )

    def _require(self, *states):
        if (
            not self.active
            or self.owner != (os.getpid(), threading.get_ident())
            or self.state not in states
        ):
            raise DesktopServiceError("removal_incomplete")
        self.snapshot.require_current()

    def prepare(self):
        from branespace.app.runtime.custody.registration_update import (
            require_no_registration_update,
        )
        from branespace.app.runtime.desktop import management, runner
        from branespace.app.runtime.desktop.files import locked
        from branespace.app.runtime.web_shell.installed_endpoints import (
            _acquire_installed_runtime_lock,
        )

        self._require("inspected")
        self._phase("preparing")
        running = []
        for consumer in self.snapshot.consumers:
            paths = consumer.paths
            require_no_registration_update(paths)
            agent = management.manager(paths)
            agent.require_definition(consumer.selection)
            if management._runner_active(paths):
                running.append(paths.home)
            else:
                if runner.read_state(paths)["state"] in {"starting", "running"}:
                    raise DesktopServiceError("service_stop_unverified")
                self.custody.enter_context(locked(paths.directory / "runner.lock"))
                self.custody.enter_context(_acquire_installed_runtime_lock(paths.home))
                agent.require_stopped(consumer.selection)
        if running:
            self.group = InstanceUpdateGroup(
                tuple(running), update_id=self.operation, selection_digest=self.digest
            )
            if self.group.prepare(timeout_seconds=15) != "ready":
                raise DesktopServiceError("removal_postponed")
        self.snapshot.require_current()
        self._phase("prepared")
        return "ready"

    def retire(self):
        from branespace.app.runtime.custody.direct_update import _receive
        from branespace.app.runtime.desktop import management
        from branespace.app.runtime.desktop.files import is_locked, locked

        self._require("prepared")
        self._phase("stopping")
        if self.group is not None:
            if self.group.stop(timeout_seconds=30) != "stopped":
                raise DesktopServiceError("removal_incomplete")
            for observation in self.group.observations:
                received = self.custody.enter_context(_receive(observation))
                # Settlement is already proven. Keep the received private locks
                # while the old native holder exits; no signal substitutes for it.
                received.take_over(observation)
            deadline = time.monotonic() + 30
            for consumer in self.snapshot.consumers:
                if consumer.paths.home not in {item.home for item in self.group.observations}:
                    continue
                while is_locked(consumer.paths.directory / "runner.lock"):
                    if time.monotonic() >= deadline:
                        raise DesktopServiceError("service_stop_unverified")
                    time.sleep(0.05)
                self.custody.enter_context(locked(consumer.paths.directory / "runner.lock"))
        # Verify every stopped native definition before removing the first one.
        for consumer in self.snapshot.consumers:
            management.manager(consumer.paths).require_stopped(consumer.selection)
        self._phase("retiring")
        for consumer in self.snapshot.consumers:
            self.snapshot.retire(consumer)
        self.snapshot.require_current()
        self._phase("completed")

    def close(self):
        if not self.active:
            return
        if self.owner != (os.getpid(), threading.get_ident()):
            raise DesktopServiceError("removal_incomplete")
        try:
            if self.state in {"inspected", "preparing", "prepared"}:
                if self.group is not None and self.group.cancel(timeout_seconds=15) != "postponed":
                    raise DesktopServiceError("removal_incomplete")
                self._phase("cancelled")
        finally:
            self.active = False
            self.custody.close()


def _owner_retirement_session(stream, application):
    import hashlib
    import re
    from uuid import UUID

    from branespace.app.runtime.desktop import bundles

    from .direct_update import _owner_frame, _owner_reply
    from .registrations import _package_owner_records, registered_package_consumers

    raw = _owner_frame(stream, 64 * 512 + 256)
    digest = hashlib.sha256(raw).hexdigest().encode("ascii")
    try:
        header, operation, image_digest, records_body = raw.split(b"\n", 3)
        operation = operation.decode("ascii")
        if (
            header != b"branespace.package_owner_retirement.v1"
            or str(UUID(operation)) != operation
            or re.fullmatch(rb"[0-9a-f]{64}", image_digest) is None
            or bundles.shared_fingerprint(application).encode("ascii") != image_digest
        ):
            raise DesktopServiceError("removal_incomplete")
        anchor, records = _package_owner_records(records_body)
        with registered_package_consumers(anchor, application, records) as snapshot:
            participant = _PackageOwnerRetirement(
                anchor, snapshot, operation, digest.decode("ascii")
            )
            try:
                _owner_reply(stream, "inspected", digest)
                command = _owner_frame(stream, 96)
                if command != b"prepare\n" + digest + b"\n":
                    raise DesktopServiceError("removal_incomplete")
                _owner_reply(stream, participant.prepare(), digest)
                command = _owner_frame(stream, 96)
                if command != b"retire\n" + digest + b"\n":
                    raise DesktopServiceError("removal_incomplete")
                participant.retire()
            finally:
                participant.close()
        _owner_reply(stream, "completed", digest)
        return 0
    except Exception:
        with suppress(OSError):
            _owner_reply(stream, "unavailable", digest)
        return 1


def _package_owner_retirement_main():
    import socket
    import stat
    import struct
    import sys

    try:
        if (
            sys.platform != "linux"
            or len(sys.argv) != 3
            or sys.argv[1] != "--package-owner-retirement"
            or os.getuid() == 0
            or os.getuid() != os.geteuid()
            or os.getgid() != os.getegid()
        ):
            return 1
        before, after = os.fstat(0), os.fstat(1)
        if not stat.S_ISSOCK(before.st_mode) or (before.st_dev, before.st_ino) != (
            after.st_dev,
            after.st_ino,
        ):
            return 1
        with socket.socket(fileno=os.dup(0)) as stream:
            pid, uid, _ = struct.unpack(
                "3i", stream.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12)
            )
            if (
                stream.family != socket.AF_UNIX
                or stream.type != socket.SOCK_STREAM
                or uid != 0
                or pid <= 1
                or pid != os.getppid()
            ):
                return 1
            return _owner_retirement_session(stream, Path(sys.argv[2]))
    except Exception:
        return 1


if __name__ == "__main__":
    # Keep the native receiver's exact observation class identity when run by -m.
    from branespace.app.runtime.custody.updates import _package_owner_retirement_main

    raise SystemExit(_package_owner_retirement_main())
