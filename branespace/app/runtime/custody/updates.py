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


class PackagePreparationCustody:
    """Private preparation shared by native package update participants.

    The caller retains its verified candidate, live registration snapshot and
    operational journal. On pre-stop exit, release Windows admission transfers,
    cancel the running group, then close the supplied ExitStack. This object
    acquires only ordinary-account custody; it never stops an instance,
    admits storage, replaces application files or claims native completion.
    """

    def __init__(self, snapshot, plans, *, update_id, selection_digest, custody):
        from .registration_update import RegistrationUpdatePlan

        if (
            type(custody) is not ExitStack
            or type(plans) is not tuple
            or not 1 <= len(plans) <= 64
            or len(plans) != len(snapshot.consumers)
            or any(
                type(plan) is not RegistrationUpdatePlan
                or plan.update_id != update_id
                or plan.before != consumer.selection
                or plan.before.spec.app_home != consumer.paths.home
                for consumer, plan in zip(snapshot.consumers, plans, strict=True)
            )
        ):
            raise DesktopServiceError("invalid_update_registration")
        WebShellUpdateRequest(
            str(uuid4()), "prepare_update", str(uuid4()), update_id, selection_digest
        )
        self.snapshot, self.plans, self.custody = snapshot, plans, custody
        self.update_id, self.selection_digest = update_id, selection_digest
        self.owner = os.getpid(), threading.get_ident()
        self.started = False
        self.runner_gates, self.runtimes, self.storage = {}, {}, {}
        self.transfers, self._transfer_gates = {}, None
        self.group = None

    def prepare(self):
        import sys

        from branespace.app.runtime.desktop import windows
        from branespace.app.runtime.desktop.files import locked
        from branespace.app.runtime.web_shell.installed_endpoints import (
            _acquire_installed_runtime_lock,
        )
        from branespace.bootstrap.storage.maintenance import capture_settled_binding
        from branespace.bootstrap.storage.runtime import personal_storage_maintenance

        if self.started or self.owner != (os.getpid(), threading.get_ident()):
            raise DesktopServiceError("update_incomplete")
        if sys.platform == "win32":
            windows.user_sid()  # Native ordinary identity, never an inherited account name.
        elif (
            sys.platform not in {"darwin", "linux"}
            or os.getuid() == 0
            or os.getuid() != os.geteuid()
            or os.getgid() != os.getegid()
        ):
            raise DesktopServiceError("desktop_user_required")
        self.snapshot.require_current()
        self.started = True  # A failed acquisition may retain custody; never replay it.
        for consumer, plan in zip(self.snapshot.consumers, self.plans, strict=True):
            if not plan.was_running:
                home = consumer.paths.home
                gate = self.custody.enter_context(ExitStack())
                self.runner_gates[home] = gate
                gate.enter_context(locked(consumer.paths.directory / "runner.lock"))
                self.runtimes[home] = self.custody.enter_context(
                    _acquire_installed_runtime_lock(home)
                )
                self.storage[home] = self.custody.enter_context(
                    personal_storage_maintenance(home, require_existing=True)
                )
        running = tuple(plan.before.spec.app_home for plan in self.plans if plan.was_running)
        if running:
            self.group = InstanceUpdateGroup(
                running, update_id=self.update_id, selection_digest=self.selection_digest
            )
            if self.group.prepare(timeout_seconds=15) != "ready":
                raise DesktopServiceError("update_postponed")
            if sys.platform == "win32":
                from branespace.bootstrap.storage.runtime import windows_storage_transfer

                self._transfer_gates = self.custody.enter_context(ExitStack())
                for home in running:
                    self.transfers[home] = self._transfer_gates.enter_context(
                        windows_storage_transfer(home)
                    )
        self.snapshot.require_current()
        for plan in self.plans:
            if capture_settled_binding(plan.before.spec.app_home) != plan.storage_before:
                raise DesktopServiceError("storage_selection_changed")
        return "ready"

    def release_windows_transfers(self):
        """Before pre-stop cancellation reopens Core intake, release admission."""
        if self.owner != (os.getpid(), threading.get_ident()):
            raise DesktopServiceError("update_incomplete")
        if self._transfer_gates is not None:
            self._transfer_gates.close()


class _WindowsPackagePreparation:
    """Private update custody and storage admission; the installer owns app files."""

    def __init__(self, anchor, snapshot, inspected, raw, update_id, selection_digest, installed):
        import json

        from branespace.app.runtime.desktop.files import directory, json_bytes, write_bytes
        from branespace.bootstrap.windows.custody import create_private_directory

        from .storage import SelectedStorageUpdateScope

        plans, scopes = inspected
        if (
            type(scopes) is not tuple
            or len(scopes) != len(plans)
            or any(
                (scope is None and plan.storage_before != plan.storage_after)
                or (
                    scope is not None
                    and (
                        type(scope) is not SelectedStorageUpdateScope
                        or scope.intent.before != plan.storage_before
                        or scope.intent.after != plan.storage_after
                    )
                )
                for plan, scope in zip(plans, scopes, strict=True)
            )
        ):
            raise DesktopServiceError("storage_selection_changed")
        self.scopes = scopes
        self.owner = os.getpid(), threading.get_ident()
        self.custody = ExitStack()
        self.active, self.state = True, "inspected"
        self.installed, self.received = installed, {}
        self.preparation = PackagePreparationCustody(
            snapshot,
            plans,
            update_id=update_id,
            selection_digest=selection_digest,
            custody=self.custody,
        )
        workspace = anchor.directory.parent.parent / "package-updates"
        directory(workspace, private=True, create=True)
        self.attempt = workspace / update_id
        create_private_directory(self.attempt)  # Exact interrupted IDs are never replayed.
        write_bytes(self.attempt / "request", raw)
        write_bytes(
            self.attempt / "intent.json",
            json_bytes(
                {
                    "schema": "branespace.windows_package_preparation.v1",
                    "update_id": update_id,
                    "selection_sha256": selection_digest,
                    "private_registrations_sha256": snapshot.sha256,
                    "registrations": [plan.evidence() for plan in plans],
                    "storage_intents": [
                        None if scope is None else json.loads(scope.intent.to_bytes())
                        for scope in scopes
                    ],
                }
            ),
        )
        self._phase("inspected")

    def _require(self, *states):
        if (
            not self.active
            or self.owner != (os.getpid(), threading.get_ident())
            or self.state not in states
        ):
            raise DesktopServiceError("update_incomplete")

    def _phase(self, phase):
        from branespace.app.runtime.desktop.files import json_bytes, write_bytes

        self.state = phase
        write_bytes(
            self.attempt / "state.json",
            json_bytes(
                {
                    "schema": "branespace.package_owner_update_state.v1",
                    "phase": phase,
                }
            ),
            replace=True,
        )

    def prepare(self):
        self._require("inspected")
        self._phase("preparing")
        self.preparation.prepare()
        self._phase("prepared")
        return "ready"

    def stop(self):
        from branespace.app.runtime.desktop import windows
        from branespace.app.runtime.desktop.files import locked
        from branespace.app.runtime.web_shell.installed_endpoints import (
            _acquire_installed_runtime_lock,
        )
        from branespace.bootstrap.storage.maintenance import capture_settled_binding

        from .application import windows_update_reservation
        from .handoff import prepare_windows_update_retirement

        self._require("prepared")
        preparation = self.preparation
        preparation.snapshot.require_current()
        running = {plan.before.spec.app_home for plan in preparation.plans if plan.was_running}
        if set(preparation.transfers) != running:
            raise DesktopServiceError("update_incomplete")
        # The native owner publishes this only after every account prepares.
        # Hold its exact record through settlement and private lock acquisition.
        with windows_update_reservation(
            self.installed, preparation.update_id, preparation.selection_digest
        ):
            self._phase("stopping")
            group = preparation.group
            if group is not None:
                result = group.stop(timeout_seconds=30)
                if result != "stopped":
                    raise DesktopServiceError(
                        "update_postponed" if result == "postponed" else "update_incomplete"
                    )
                observations = group.observations
                if (
                    len(observations) != len(running)
                    or {item.home for item in observations} != running
                ):
                    raise DesktopServiceError("update_incomplete")
                for observation in observations:
                    home = observation.home
                    transfer = preparation.transfers[home]
                    receipt = prepare_windows_update_retirement(observation, transfer)
                    self.received[home] = receipt  # Retain before dispatching the acknowledgement.
                    self.custody.callback(receipt.close)
                    receipt.retire()
                    preparation.storage[home] = transfer.claim()
                    consumer = next(
                        item for item in preparation.snapshot.consumers if item.paths.home == home
                    )
                    gate = self.custody.enter_context(ExitStack())
                    preparation.runner_gates[home] = gate
                    gate.enter_context(locked(consumer.paths.directory / "runner.lock"))
                    preparation.runtimes[home] = self.custody.enter_context(
                        _acquire_installed_runtime_lock(home)
                    )
            elif running:
                raise DesktopServiceError("update_incomplete")
            for consumer, plan in zip(
                preparation.snapshot.consumers, preparation.plans, strict=True
            ):
                # Never cancel a Scheduler task to manufacture stopped readiness.
                agent = windows.WindowsUserTask(consumer.paths)
                deadline = time.monotonic() + 5
                while True:
                    try:
                        agent.require_retirement_ready(consumer.selection)
                    except DesktopServiceError as error:
                        if str(error) != "service_stop_unverified" or time.monotonic() >= deadline:
                            raise
                        time.sleep(0.1)
                    else:
                        break
                if capture_settled_binding(consumer.paths.home) != plan.storage_before:
                    raise DesktopServiceError("storage_selection_changed")
            preparation.snapshot.require_current()
        self._phase("stopped")
        return "stopped"

    def admit(self):
        """Admit the inspected storage only after the native parent publishes files."""
        from branespace.app.runtime.desktop.application import RELEASE_FILES
        from branespace.app.runtime.storage.selection import select_core_storage
        from branespace.app.runtime.web_shell.release_custody import verify_web_shell_release
        from branespace.bootstrap.storage.maintenance import capture_settled_binding
        from branespace.bootstrap.storage.runtime import require_storage_maintenance

        from .application import windows_update_reservation
        from .storage import admit_selected_core_update

        self._require("stopped")
        preparation = self.preparation
        preparation.snapshot.require_current()
        with windows_update_reservation(
            self.installed, preparation.update_id, preparation.selection_digest
        ):
            # All plans were derived from this one verified candidate. Capture
            # its release at the installed paths before any database admission.
            spec = preparation.plans[0].after.spec
            verify_web_shell_release(
                **{key: getattr(spec, key) for key in RELEASE_FILES},
                expected_compatibility_record_sha256=spec.expected_compatibility_record_sha256,
            )
            for plan in preparation.plans:
                home = plan.before.spec.app_home
                require_storage_maintenance(preparation.storage[home], home)
                if capture_settled_binding(home) != plan.storage_before:
                    raise DesktopServiceError("storage_selection_changed")
            # An uncertain effect cannot reopen admission, cancel the update,
            # or grant startup. Retain the exact private intents for repair.
            self._phase("admitting_storage")
            for plan, scope in zip(preparation.plans, self.scopes, strict=True):
                home = plan.after.spec.app_home
                if scope is not None:
                    admit_selected_core_update(
                        home, custody=preparation.storage[home], expected=scope
                    )
                if (
                    capture_settled_binding(home) != plan.storage_after
                    or select_core_storage(home).binding != plan.storage_after
                ):
                    raise DesktopServiceError("storage_selection_changed")
            preparation.snapshot.require_current()
        self._phase("storage_admitted")
        return "admitted"

    def select(self):
        """Publish private selections; the native/public startup holds remain."""
        from .application import windows_update_reservation
        from .registration_update import publish_registration_update

        self._require("storage_admitted")
        preparation = self.preparation
        with windows_update_reservation(
            self.installed, preparation.update_id, preparation.selection_digest
        ):
            preparation.snapshot.require_current()
            self._phase("registering")
            for plan in preparation.plans:
                publish_registration_update(
                    preparation.snapshot,
                    plan,
                    custody=preparation.storage[plan.after.spec.app_home],
                )
            preparation.snapshot.require_current()
        self._phase("selected")
        return "selected"

    def cancel(self):
        self._require("inspected", "preparing", "prepared")
        self._phase("cancelling")
        self.preparation.release_windows_transfers()
        group = self.preparation.group
        if group is not None and group.cancel(timeout_seconds=15) != "postponed":
            raise DesktopServiceError("update_incomplete")
        self.custody.close()
        self._phase("cancelled")

    def close(self):
        if not self.active:
            return
        self._require(
            "inspected",
            "preparing",
            "prepared",
            "cancelling",
            "cancelled",
            "stopping",
            "stopped",
            "admitting_storage",
            "storage_admitted",
            "registering",
            "selected",
        )
        try:
            if self.state in {"inspected", "preparing", "prepared"}:
                self.cancel()
        finally:
            self.active = False
            self.custody.close()


def _windows_preparation_request(raw, update_id):
    import hashlib
    import re
    from uuid import UUID

    from .registrations import _package_owner_records

    if type(raw) is not bytes or not 0 < len(raw) <= 64 * 1024:
        raise DesktopServiceError("invalid_application_update")
    fields = raw.split(b"\n", 6)
    if (
        len(fields) != 7
        or fields[0] != b"branespace.windows_package_preparation.v1"
        or type(update_id) is not str
        or str(UUID(update_id)) != update_id
        or fields[1] != update_id.encode("ascii")
        or any(re.fullmatch(rb"[0-9a-f]{64}", field) is None for field in fields[2:5])
        or not fields[5]
        or any(byte < 32 or byte == 127 for byte in fields[5])
    ):
        raise DesktopServiceError("invalid_application_update")
    installed = Path(fields[5].decode("utf-8"))
    if not installed.is_absolute() or installed == installed.parent or ".." in installed.parts:
        raise DesktopServiceError("invalid_app_bundle")
    anchor, records = _package_owner_records(fields[6])
    # The common prefix binds the full native inventory and authenticated
    # candidate archive; each account's reply additionally binds its own records.
    selection_digest = hashlib.sha256(b"\n".join(fields[:6]) + b"\n").hexdigest()
    return anchor, installed, records, fields[4].decode("ascii"), selection_digest


def _windows_preparation_session(source, destination, candidate, update_id):
    """Closed framed protocol behind the native installer/account peer checks.

    The native entry owns deadlines and EOF. It never kills this mutating child;
    disconnect closes stdin. Pre-stop preparation cancels cooperatively; after
    stop dispatch, the journal and native hold require explicit reconciliation.
    Private handles close only as that participant exits, never as proof of
    completion. File replacement, public registration and restart remain unavailable here.
    """
    import hashlib

    from branespace.app.runtime.desktop import application, windows

    from .direct_update import inspect_package_update

    def frame(limit):
        def receive(size):
            value = bytearray()
            while len(value) < size:
                chunk = source.read(size - len(value))
                if not chunk:
                    raise DesktopServiceError("update_incomplete")
                value.extend(chunk)
            return bytes(value)

        length = int.from_bytes(receive(4), "big")
        if not 0 < length <= limit:
            raise DesktopServiceError("invalid_application_update")
        return receive(length)

    def reply(state, digest):
        body = state.encode("ascii") + b"\n" + digest + b"\n"
        destination.write(len(body).to_bytes(4, "big") + body)
        destination.flush()

    digest = b"0" * 64
    try:
        windows.user_sid()
        raw = frame(64 * 1024)
        digest = hashlib.sha256(raw).hexdigest().encode("ascii")
        anchor, installed, records, compatibility, selection = _windows_preparation_request(
            raw, update_id
        )
        spec = application.app_spec(candidate, anchor.home)
        if spec.expected_compatibility_record_sha256 != "sha256:" + compatibility:
            raise DesktopServiceError("update_selection_changed")
        with inspect_package_update(anchor, installed, spec, records, update_id=update_id) as (
            snapshot,
            inspected,
        ):
            participant = _WindowsPackagePreparation(
                anchor, snapshot, inspected, raw, update_id, selection, installed
            )
            try:
                reply("inspected", digest)
                while True:
                    command, separator, binding = frame(96).partition(b"\n")
                    if not separator or binding != digest + b"\n":
                        raise DesktopServiceError("invalid_application_update")
                    if command == b"prepare":
                        reply(participant.prepare(), digest)
                    elif command == b"stop":
                        reply(participant.stop(), digest)
                    elif command == b"admit":
                        reply(participant.admit(), digest)
                    elif command == b"select":
                        reply(participant.select(), digest)
                    elif command == b"cancel":
                        participant.cancel()
                        break
                    else:
                        raise DesktopServiceError("invalid_application_update")
            finally:
                participant.close()
        # Exact terminal success follows both private custody and snapshot exit.
        reply("cancelled", digest)
        return 0
    except Exception:
        with suppress(OSError, DesktopServiceError):
            reply("unavailable", digest)
        return 1


def _windows_package_preparation_main():
    import sys

    from .registrations import _owner_preflight_temporary

    try:
        if (
            sys.platform != "win32"
            or len(sys.argv) != 4
            or sys.argv[1] != "--package-owner-prepare"
        ):
            return 1
        with _owner_preflight_temporary(purpose="package-update"):
            return _windows_preparation_session(
                sys.stdin.buffer, sys.stdout.buffer, Path(sys.argv[2]), sys.argv[3]
            )
    except Exception:
        return 1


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
                agent.require_retirement_ready(consumer.selection)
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
        # Work and runtime custody are settled before native service cleanup.
        # launchd may still retain a dormant job that must be unloaded; systemd
        # verifies stopped state and leaves disable/reload to registration removal.
        # Settle every native manager before removing the first registration.
        for consumer in self.snapshot.consumers:
            management.manager(consumer.paths).settle_retirement(consumer.selection)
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
    import sys

    from .direct_update import _package_owner_stream

    try:
        if (
            sys.platform not in {"linux", "darwin"}
            or len(sys.argv) != 3
            or sys.argv[1] != "--package-owner-retirement"
        ):
            return 1
        with _package_owner_stream() as stream:
            return _owner_retirement_session(stream, Path(sys.argv[2]))
    except Exception:
        return 1


if __name__ == "__main__":
    # Keep the native receiver's exact observation class identity when run by -m.
    import sys

    from branespace.app.runtime.custody.updates import (
        _package_owner_retirement_main,
        _windows_package_preparation_main,
    )

    raise SystemExit(
        _windows_package_preparation_main()
        if len(sys.argv) > 1 and sys.argv[1] == "--package-owner-prepare"
        else _package_owner_retirement_main()
    )
