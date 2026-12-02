"""Private continuation and explicit recovery of registered update participants.

Ready supervisors retire registration holds only after exact application, storage
and listener checks. Fresh repair custody verifies the original private intent and
backup before adapter-owned admission recovery; it never recreates lost handles.
"""

from __future__ import annotations

import base64
import hashlib
import json
import os
import select
import signal
import socket
import stat
import sys
import threading
import time
from contextlib import ExitStack, contextmanager, suppress
from pathlib import Path
from uuid import UUID, uuid4

from branespace.app.runtime.desktop import launchd, runner, systemd
from branespace.app.runtime.desktop.files import (
    DesktopServiceError,
    json_bytes,
    locked,
    read_bytes,
    write_bytes,
)
from branespace.app.runtime.desktop.selection import load, paths_for
from branespace.app.runtime.storage.selection import selected_core_binding
from branespace.app.runtime.web_shell.control import WebShellControlError
from branespace.bootstrap.storage.maintenance import capture_settled_binding
from branespace.bootstrap.storage.runtime import borrow_native_storage_maintenance

from .adoption import InheritedServiceCustody
from .application import application_child
from .registration_update import _FILENAME, _read, _sha256
from .registrations import SharedPackageRegistration
from .updates import _WindowsPackagePreparation

_ROLES = ("directory_fd", "runtime_fd", "storage_fd", "control_fd", "core_fd", "shell_fd")


def _object(items):
    value = {}
    for name, item in items:
        if name in value:
            raise DesktopServiceError("invalid_update_registration")
        value[name] = item
    return value


def _canonical(value):
    return json.dumps(
        value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False
    ).encode("utf-8")


def _decode(raw):
    import fcntl

    value = json.loads(raw, object_pairs_hook=_object)
    if (
        sys.platform not in {"darwin", "linux"}
        or os.getuid() == 0
        or os.getuid() != os.geteuid()
        or os.getgid() != os.getegid()
        or type(value) is not dict
        or _canonical(value) != raw
        or set(value)
        != set(_ROLES)
        | {
            "schema",
            "completion_fd",
            "home",
            "generation_id",
            "update_id",
            "selection_digest",
            "application_intent",
        }
        or value["schema"] != "branespace.native_service_resume.v1"
        or any(type(value[key]) is not int or value[key] < 3 for key in (*_ROLES, "completion_fd"))
        or len({value[key] for key in (*_ROLES, "completion_fd")}) != 7
        or any(str(UUID(value[key])) != value[key] for key in ("generation_id", "update_id"))
    ):
        raise DesktopServiceError("invalid_update_registration")
    intent = value["application_intent"]
    if (
        type(intent) is not dict
        or set(intent)
        != {
            "schema",
            "application",
            "owner",
            "update_id",
            "previous_sha256",
            "candidate_sha256",
            "registrations_sha256",
        }
        or intent["schema"] != "branespace.application_update_intent.v1"
        or intent["update_id"] != value["update_id"]
        or hashlib.sha256(_canonical(intent)).hexdigest() != value["selection_digest"]
    ):
        raise DesktopServiceError("invalid_update_registration")
    home = Path(value["home"])
    if not home.is_absolute() or home.resolve(strict=True) != home:
        raise DesktopServiceError("unsafe_service_path")
    handles = tuple(value[key] for key in _ROLES)
    completion = value["completion_fd"]
    if (
        not stat.S_ISFIFO(os.fstat(completion).st_mode)
        or fcntl.fcntl(completion, fcntl.F_GETFL) & os.O_ACCMODE != os.O_WRONLY
    ):
        raise DesktopServiceError("invalid_update_registration")
    leases = application_child({})["pass_fds"]
    application = Path(intent["application"])
    if len(leases) != 1 or leases[0] in (*handles, completion):
        raise DesktopServiceError("invalid_app_bundle")
    actual = (
        os.readlink(f"/proc/self/fd/{leases[0]}")
        if sys.platform == "linux"
        else os.fsdecode(fcntl.fcntl(leases[0], fcntl.F_GETPATH, bytes(1024)).split(b"\0", 1)[0])
    )
    relative = "bin/branespace" if sys.platform == "linux" else "Contents/MacOS/BranespaceCLI"
    if actual != str(application / relative):
        raise DesktopServiceError("invalid_app_bundle")
    for descriptor in (*handles, completion):
        os.set_inheritable(descriptor, False)
    return value, home, handles, completion


def _selected(paths, value):
    from branespace.app.runtime.desktop.management import manager
    from branespace.app.runtime.desktop.selection import update_only

    selection = load(paths)
    current = _read(paths)
    platform = systemd if paths.platform == "linux" else launchd
    relative = "bin/branespace" if paths.platform == "linux" else "Contents/MacOS/BranespaceCLI"
    if (
        current is None
        or current["phase"] != "selected"
        or not current["was_running"]
        or update_only(paths, selection)
        or current["update_id"] != value["update_id"]
        or current["installation_id"] != selection.installation_id
        or current["after_sha256"] != _sha256(json_bytes(selection.payload()))
        or current["storage_after_sha256"]
        != _sha256(capture_settled_binding(paths.home).to_bytes())
        or platform._native_launcher(selection)
        != Path(value["application_intent"]["application"]) / relative
    ):
        raise DesktopServiceError("update_registration_changed")
    selection.require_runtime()
    manager(paths).require_definition(selection)
    shared = SharedPackageRegistration.for_selection(paths, selection)
    package = value["application_intent"]["owner"] in {"homebrew", "apt", "dnf"}
    if (shared is not None) != package:
        raise DesktopServiceError("update_registration_changed")
    if shared is not None:
        shared.require_active()
    return selection, current


def _ready(paths, value, selection, evidence, completion):
    # This runs only after the supervisor's release, Core and Shell ready checks.
    # Lost acknowledgement is not permission to restart again: the completed
    # private record remains available for the owning updater's reconciliation.
    if _selected(paths, value) != (selection, evidence):
        raise DesktopServiceError("update_registration_changed")
    write_bytes(
        paths.directory / _FILENAME,
        json_bytes({**evidence, "phase": "completed"}),
        replace=True,
    )
    if _read(paths) != {**evidence, "phase": "completed"}:
        raise DesktopServiceError("update_registration_changed")
    # The controller may have exited. Once durable completion is confirmed,
    # losing its observation pipe must not stop the restored background service.
    with suppress(BrokenPipeError):
        os.write(completion, b"\x02")


def resume(raw: bytes) -> int:
    value, home, handles, completion = _decode(raw)
    custody = InheritedServiceCustody(home, handles)
    previous = signal.signal(signal.SIGTERM, runner._terminate)
    try:
        paths = paths_for(home)
        with locked(paths.directory / "runner.lock"):
            with borrow_native_storage_maintenance(
                home, directory=handles[0], descriptor=handles[2]
            ):
                selection, evidence = _selected(paths, value)
                if (
                    _sha256(selected_core_binding(home).to_bytes())
                    != evidence["storage_after_sha256"]
                ):
                    raise DesktopServiceError("storage_selection_changed")
            return runner._run_owned(
                paths,
                native_custody=custody,
                expected_selection=selection,
                on_running=lambda: _ready(paths, value, selection, evidence, completion),
            )
    finally:
        custody.close()
        os.close(completion)
        signal.signal(signal.SIGTERM, previous)


def main() -> int:
    try:
        if len(sys.argv) != 3:
            return 0
        descriptor, length = map(int, sys.argv[1:])
        if descriptor < 3 or not 0 < length <= 4096:
            return 0
        import fcntl

        if (
            not stat.S_ISFIFO(os.fstat(descriptor).st_mode)
            or fcntl.fcntl(descriptor, fcntl.F_GETFL) & os.O_ACCMODE != os.O_RDONLY
            or not select.select([descriptor], [], [], 2)[0]
        ):
            return 0
        raw = os.read(descriptor, length + 1)
        os.close(descriptor)
        if len(raw) != length:
            return 0
        return resume(raw)
    except Exception, KeyboardInterrupt:
        # Known failure exits quietly. Pending registration still prevents an
        # OS-manager retry from clearing the update or issuing initial pairing.
        return 0


_WINDOWS_RESUME_SCHEMA = "branespace.windows_service_resume.v1"
WINDOWS_PACKAGE_COMPLETION_SECONDS = 100


def _windows_selected(paths, *, request=None):
    """Read exact update authority; ordinary login alone cannot resume a hold."""
    from branespace.app.runtime.desktop.selection import update_only
    from branespace.app.runtime.desktop.windows import WindowsUserTask

    from .application import windows_update_completion
    from .application_guard import windows_package_request

    selection, evidence = load(paths), _read(paths)
    if (
        paths.platform != "win32"
        or update_only(paths, selection)
        or evidence is None
        or evidence["phase"] != "selected"
        or not evidence["was_running"]
        or evidence["installation_id"] != selection.installation_id
        or evidence["after_sha256"] != _sha256(json_bytes(selection.payload()))
        or evidence["storage_after_sha256"]
        != _sha256(capture_settled_binding(paths.home, wait=True).to_bytes())
    ):
        raise DesktopServiceError("update_registration_changed")
    attempt = paths.directory.parent.parent / "package-updates" / evidence["update_id"]
    raw = read_bytes(attempt / "request")
    if request is not None and raw != request:
        raise DesktopServiceError("update_registration_changed")
    _, application, records, compatibility, digest = windows_package_request(
        raw, evidence["update_id"]
    )
    shared = SharedPackageRegistration.for_selection(paths, selection)
    if (
        shared is None
        or shared._command != application / "bin/Branespace.exe"
        or selection.spec.expected_compatibility_record_sha256 != "sha256:" + compatibility
    ):
        raise DesktopServiceError("update_registration_changed")
    before = shared._record("active").splitlines()
    before[4] = evidence["before_sha256"].encode("ascii")
    if b"\n".join(before) + b"\n" not in records:
        raise DesktopServiceError("update_registration_changed")
    with windows_update_completion(application, evidence["update_id"], digest):
        shared.require_active()
        WindowsUserTask(paths).require_definition(selection)
    return selection, evidence, application, digest


def _resume_message(channel, request, phase, *, deadline):
    from branespace.app.runtime.web_shell.control import receive_control_payload

    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise DesktopServiceError("update_incomplete")
    if phase == "running":
        # This final read observes an already-dispatched startup. It shares the
        # existing whole restart deadline; a handshake's 30-second I/O window
        # must not disconnect a healthy startup that is still within that budget.
        # WindowsControlChannel carries one absolute deadline across all chunks.
        channel.deadline = deadline
    else:
        channel.settimeout(min(30, remaining))
    value = receive_control_payload(channel)
    if value != request | {"phase": phase}:
        raise DesktopServiceError("update_incomplete")


def resume_windows_service(paths):
    """Continue only a live verified update, inside the existing Scheduler task."""
    from branespace.app.runtime.web_shell.control import (
        receive_control_payload,
        send_control_payload,
    )
    from branespace.app.runtime.web_shell.installed_endpoints import _acquire_installed_runtime_lock
    from branespace.app.runtime.web_shell.windows_control import connect_windows_control
    from branespace.bootstrap.home.installed_runtime import load_installed_runtime_metadata
    from branespace.bootstrap.storage.runtime import windows_storage_transfer

    from .adoption import WindowsServiceCustody
    from .application import windows_update_completion
    from .handoff import WindowsListenerCustody

    selection, evidence, application, digest = _windows_selected(paths)
    metadata = load_installed_runtime_metadata(paths.home)
    if metadata is None or not metadata.initial_pairing_issued:
        raise DesktopServiceError("update_registration_changed")
    request = {
        "schema": _WINDOWS_RESUME_SCHEMA,
        "request_id": str(uuid4()),
        "update_id": evidence["update_id"],
        "installation_id": selection.installation_id,
        "selection_sha256": evidence["after_sha256"],
    }
    deadline = time.monotonic() + 90
    with (
        connect_windows_control(paths.home, 30, purpose="update-resume") as channel,
        ExitStack() as scope,
        ExitStack() as pending,
    ):
        send_control_payload(channel, request)
        value = receive_control_payload(channel)
        if (
            type(value) is not dict
            or set(value) != set(request) | {"phase", "core", "shell"}
            or any(value[name] != item for name, item in request.items())
            or value["phase"] != "listeners"
        ):
            raise DesktopServiceError("update_incomplete")
        listeners = []
        for name in ("core", "shell"):
            encoded = value[name]
            if type(encoded) is not str or not 0 < len(encoded) <= 2732:
                raise DesktopServiceError("update_incomplete")
            raw = base64.b64decode(encoded, validate=True)
            if not 0 < len(raw) <= 2048:
                raise DesktopServiceError("update_incomplete")
            listener = socket.fromshare(raw)
            pending.callback(listener.close)
            listener.set_inheritable(False)
            listeners.append(listener)
        received = WindowsListenerCustody(paths.home, listeners, metadata)
        received.require(paths.home)
        send_control_payload(channel, request | {"phase": "received"})
        _resume_message(channel, request, "reserve", deadline=deadline)
        storage_gate = ExitStack()
        pending.callback(storage_gate.close)
        transfer = storage_gate.enter_context(windows_storage_transfer(paths.home))
        send_control_payload(channel, request | {"phase": "reserved"})
        _resume_message(channel, request, "released", deadline=deadline)
        # Admission stays exclusive until both per-instance locks are held.
        runtime = _acquire_installed_runtime_lock(paths.home)
        pending.callback(runtime.close)
        scope.enter_context(locked(paths.directory / "runner.lock"))
        transfer.resume_runtime()
        if (
            _windows_selected(paths) != (selection, evidence, application, digest)
            or _sha256(selected_core_binding(paths.home).to_bytes())
            != evidence["storage_after_sha256"]
        ):
            raise DesktopServiceError("update_registration_changed")
        custody = WindowsServiceCustody(paths.home, received, storage_gate, transfer, runtime)
        scope.callback(custody.close)
        pending.pop_all()  # The one-use continuation now owns these resources.
        send_control_payload(channel, request | {"phase": "held"})

        def ready():
            if _windows_selected(paths) != (selection, evidence, application, digest):
                raise DesktopServiceError("update_registration_changed")
            runtime.require_windows(paths.home)
            transfer.require_runtime(paths.home)
            with windows_update_completion(application, evidence["update_id"], digest):
                completed = {**evidence, "phase": "completed"}
                write_bytes(paths.directory / _FILENAME, json_bytes(completed), replace=True)
                if _read(paths) != completed:
                    raise DesktopServiceError("update_registration_changed")
            # Durable success survives loss of its observer. Never stop/replay
            # the newly ready service just because the installer disconnected.
            _acknowledge_windows_ready(channel, request, deadline=deadline)

        return runner._run_owned(
            paths, native_custody=custody, expected_selection=selection, on_running=ready
        )


def _acknowledge_windows_ready(channel, request, *, deadline):
    from branespace.app.runtime.web_shell.control import send_control_payload

    # Startup and final verification may outlive the previous I/O window.
    # Refresh only the send window within the original whole-operation budget;
    # an expired operation or lost observer cannot undo committed readiness.
    with suppress(OSError, WebShellControlError):
        remaining = deadline - time.monotonic()
        if remaining > 0:
            channel.settimeout(min(30, remaining))
            send_control_payload(channel, request | {"phase": "running"})
    channel.close()


def restart_windows_registered_consumer(preparation, plan, receipt, request, *, deadline):
    """Restart using the actual retired supervisor's retained listener copies."""
    if receipt.state != "retired":
        raise DesktopServiceError("update_registration_changed")
    return _continue_windows_registered_consumer(
        preparation, plan, receipt.listeners, request, deadline=deadline
    )


def _continue_windows_registered_consumer(preparation, plan, retained, request, *, deadline):
    """Transfer live private custody once; only receiver readiness completes it."""
    from branespace.app.runtime.desktop.windows import WindowsUserTask
    from branespace.app.runtime.web_shell.control import (
        receive_control_payload,
        send_control_payload,
    )
    from branespace.app.runtime.web_shell.windows_control import WindowsControlListener
    from branespace.bootstrap.storage.runtime import require_storage_maintenance

    from .registration_update import _windows_registration_completion

    home = plan.after.spec.app_home
    consumer = next(
        item for item in preparation.snapshot._current_consumers if item.paths.home == home
    )
    if not plan.was_running or consumer.selection != plan.after:
        raise DesktopServiceError("update_registration_changed")
    transfer = preparation.transfers[home]
    require_storage_maintenance(preparation.storage[home], home)
    preparation.runtimes[home].require_windows(home)
    listeners = retained.require(home)
    selection, evidence, _, _ = _windows_selected(consumer.paths, request=request)
    if selection != plan.after or evidence != {**plan.evidence(), "phase": "selected"}:
        raise DesktopServiceError("update_registration_changed")
    agent = WindowsUserTask(consumer.paths)
    agent.require_retirement_ready(selection)
    with (
        _windows_registration_completion(preparation.snapshot, plan, request) as require_completed,
        ExitStack() as scope,
    ):
        listener = WindowsControlListener(home, purpose="update-resume")
        scope.callback(listener.close)
        if time.monotonic() >= deadline:
            raise DesktopServiceError("update_incomplete")
        agent.start()  # Single dispatch; an uncertain result never repeats it.
        while True:
            if time.monotonic() >= deadline:
                raise DesktopServiceError("update_incomplete")
            try:
                channel, _ = listener.accept()
                break
            except TimeoutError:
                continue
        with channel:
            channel.settimeout(min(30, max(0.001, deadline - time.monotonic())))
            message = receive_control_payload(channel)
            if (
                type(message) is not dict
                or set(message)
                != {"schema", "request_id", "update_id", "installation_id", "selection_sha256"}
                or message["schema"] != _WINDOWS_RESUME_SCHEMA
                or str(UUID(message["request_id"])) != message["request_id"]
                or message["update_id"] != plan.update_id
                or message["installation_id"] != selection.installation_id
                or message["selection_sha256"] != evidence["after_sha256"]
            ):
                raise DesktopServiceError("update_incomplete")
            exported = channel.share_listeners(listeners)
            send_control_payload(
                channel,
                message
                | {
                    "phase": "listeners",
                    "core": base64.b64encode(exported[0]).decode("ascii"),
                    "shell": base64.b64encode(exported[1]).decode("ascii"),
                },
            )
            _resume_message(channel, message, "received", deadline=deadline)
            require_completed()
            transfer.offer_runtime()
            send_control_payload(channel, message | {"phase": "reserve"})
            _resume_message(channel, message, "reserved", deadline=deadline)
            transfer.yield_runtime()
            preparation.runtimes[home].close()
            preparation.runner_gates[home].close()
            send_control_payload(channel, message | {"phase": "released"})
            _resume_message(channel, message, "held", deadline=deadline)
            _resume_message(channel, message, "running", deadline=deadline)
            require_completed()
            preparation.snapshot.require_current()
            if _read(consumer.paths) != {**plan.evidence(), "phase": "completed"}:
                raise DesktopServiceError("update_incomplete")
        return "completed"


class WindowsPackageRecoveryCustody:
    """Fresh idle-instance custody for explicit repair after native completion.

    Records select the exact recovery; they cannot recreate process handles.
    Acquire real locks and new exclusive listeners at the saved origin instead.
    No application replacement, database admission or previous effect is repeated.
    """

    def __init__(self, pending, stack):
        self.pending, self.stack, self.snapshot = pending, stack, pending.snapshot
        self.runner_gates, self.runtimes, self.storage = {}, {}, {}
        self.transfers, self.listeners = {}, {}
        self.plans = pending.plans

    def acquire(self):
        from branespace.app.runtime.desktop.selection import update_only
        from branespace.app.runtime.web_shell.installed_endpoints import (
            _acquire_installed_runtime_lock,
        )
        from branespace.bootstrap.storage.runtime import (
            personal_storage_maintenance,
            windows_storage_transfer,
        )

        for consumer, plan, needed in zip(
            self.snapshot.consumers, self.pending.plans, self.pending.unfinished, strict=True
        ):
            if not needed:
                continue
            if plan.was_running and update_only(consumer.paths, consumer.selection):
                raise DesktopServiceError("update_registration_changed")
            home = consumer.paths.home
            gate = self.stack.enter_context(ExitStack())
            self.runner_gates[home] = gate
            gate.enter_context(locked(consumer.paths.directory / "runner.lock"))
            self.runtimes[home] = self.stack.enter_context(_acquire_installed_runtime_lock(home))
            self.runtimes[home].require_windows(home)
            if plan.was_running:
                transfer = self.stack.enter_context(windows_storage_transfer(home))
                self.transfers[home], self.storage[home] = transfer, transfer.claim()
            else:
                self.storage[home] = self.stack.enter_context(
                    personal_storage_maintenance(home, require_existing=True)
                )
            self.require_selection(consumer, plan)
            if plan.was_running:
                self.listeners[home] = self._reserve_origin(plan)

    def require_selection(self, consumer, plan):
        from branespace.app.runtime.desktop.management import require_participant

        require_participant(consumer.paths, plan.after, retiring=True)
        if capture_settled_binding(consumer.paths.home, wait=True) != plan.storage_after:
            raise DesktopServiceError("storage_selection_changed")

    def _reserve_origin(self, plan):
        from branespace.app.runtime.web_shell.installed_endpoints import _reserve_loopback_listener
        from branespace.bootstrap.home.installed_runtime import load_installed_runtime_metadata

        from .handoff import WindowsListenerCustody

        home = plan.after.spec.app_home
        metadata = load_installed_runtime_metadata(home)
        if (
            metadata is None
            or not metadata.initial_pairing_issued
            or metadata.installation_id != plan.after.installation_id
        ):
            raise DesktopServiceError("update_registration_changed")
        # Reserve the fixed Shell port first. A conflict is an error, never a
        # new origin. The private Core port has no persisted browser identity.
        shell = self.stack.enter_context(_reserve_loopback_listener(metadata.shell_port))
        core = self.stack.enter_context(_reserve_loopback_listener())
        for listener in (core, shell):
            listener.listen(4)
        retained = self.stack.enter_context(WindowsListenerCustody(home, (core, shell), metadata))
        return retained

    def complete(self, plan, *, deadline):
        from .registration_update import complete_windows_stopped_registration_update

        home = plan.after.spec.app_home
        if plan.was_running:
            consumer = next(item for item in self.snapshot.consumers if item.paths.home == home)
            # This explicit repair owns the idle task and all private locks.
            # Ordinary login never clears a failed-start or exhausted-budget latch.
            runner.record(consumer.paths, "stopped", attempts=[])
            return _continue_windows_registered_consumer(
                self, plan, self.listeners[home], self.pending.request, deadline=deadline
            )
        return complete_windows_stopped_registration_update(
            self.snapshot,
            plan,
            custody=self.storage[home],
            runtime_custody=self.runtimes[home],
            request=self.pending.request,
        )


class _WindowsPendingRecoveryCustody(WindowsPackageRecoveryCustody):
    """Fresh locks at either recorded binding; never infer stopped state from files."""

    def require_selection(self, consumer, plan):
        from branespace.app.runtime.desktop.management import require_participant
        from branespace.bootstrap.storage.maintenance import capture_maintenance_state

        current = next(
            item for item in self.snapshot._current_consumers if item.paths == consumer.paths
        )
        require_participant(consumer.paths, current.selection, retiring=True)
        index = self.plans.index(plan)
        if capture_maintenance_state(consumer.paths.home) != (
            self.pending.bindings[index],
            self.pending.publications[index],
        ):
            raise DesktopServiceError("storage_selection_changed")


class WindowsPackageRepair(_WindowsPackagePreparation):
    """One explicit native recovery, with the original private intent preserved.

    Only an authenticated installer participant may use this object. Inspection
    supplies coordinates, not live custody. An unmoved native checkpoint may
    admit explicit backup recovery under fresh private custody. No stop request
    or uncertain database admission is replayed by choosing this path.
    """

    def __init__(self, pending):
        from branespace.bootstrap.storage.maintenance import CoreStorageMaintenance

        self.pending, self.attempt = pending, pending.attempt
        self.owner = os.getpid(), threading.get_ident()
        self.active, self.state = True, "inspected"
        self.custody = ExitStack()
        self.installed, self.request = pending.installed, pending.request
        self.preparation = _WindowsPendingRecoveryCustody(pending, self.custody)
        self.preparation.update_id = pending.plans[0].update_id
        self.preparation.selection_digest = pending.selection_digest
        self.scopes = pending.scopes
        self._persisted_phase = pending.retained[2]["phase"]
        self.intents = tuple(
            None if value is None else CoreStorageMaintenance.from_bytes(json_bytes(value))
            for value in pending.retained[1]["storage_intents"]
        )

    def _require(self, *states):
        from branespace.app.runtime.desktop.files import read_json

        super()._require(*states)
        if (
            read_bytes(self.attempt / "request") != self.request
            or read_json(self.attempt / "intent.json") != self.pending.retained[1]
            or read_json(self.attempt / "state.json")
            != {
                "schema": "branespace.package_owner_update_state.v1",
                "phase": self._persisted_phase,
            }
        ):
            raise DesktopServiceError("update_selection_changed")

    def _phase(self, phase):
        super()._phase(phase)
        self._persisted_phase = phase

    @contextmanager
    def _pending_record(self):
        from .application import windows_update_prepublication, windows_update_recovery_reservation

        arguments = self.installed, self.preparation.update_id, self.pending.selection_digest
        with ExitStack() as proof:
            proof.enter_context(windows_update_recovery_reservation(*arguments))
            if self.pending.prepublication:
                proof.enter_context(windows_update_prepublication(*arguments))
            yield

    def _unchanged(self):
        self.pending.snapshot.require_current()
        for consumer, plan in zip(self.pending.snapshot.consumers, self.pending.plans, strict=True):
            self.preparation.require_selection(consumer, plan)

    def prepare(self):
        from .storage import inspect_selected_core_update_under_maintenance

        self._require("inspected")
        self.state = "preparing"  # One attempt; failed custody is never retried here.
        with self._pending_record():
            self.preparation.acquire()
            self._unchanged()
            for plan, scope in zip(self.pending.plans, self.scopes, strict=True):
                if (
                    scope is not None
                    and inspect_selected_core_update_under_maintenance(
                        plan.before.spec.app_home,
                        before=plan.storage_before,
                        after=plan.storage_after,
                        custody=self.preparation.storage[plan.before.spec.app_home],
                    )
                    != scope
                ):
                    raise DesktopServiceError("storage_selection_changed")
            self._phase("repairing")
        self.state = "prepared"
        return "ready"

    def stop(self):
        self._require("prepared")
        # Inspection and fresh OS locks prove all instances already idle. Never
        # send another stop request or recreate an old process handle from records.
        with self._pending_record():
            self._unchanged()
        self.state = "stopped"
        return "stopped"

    def backup(self):
        from .personal_backup import (
            inspect_update_backup,
            recover_update_backups,
            update_backup_arguments,
        )
        from .storage import verify_selected_core_update_backup

        self._require("stopped")
        with self._pending_record():
            self._unchanged()
            for plan, scope, intent, original in zip(
                self.pending.plans, self.scopes, self.intents, self.pending.backups, strict=True
            ):
                current = inspect_update_backup(self.attempt, plan, scope=scope, publication=intent)
                if current != original:
                    raise DesktopServiceError("update_storage_recovery_required")
                if current["backup_required"] and not self.pending.prepublication:
                    arguments = update_backup_arguments(self.attempt, plan, publication=intent)
                    manifest = verify_selected_core_update_backup(
                        plan.before.spec.app_home,
                        custody=self.preparation.storage[plan.before.spec.app_home],
                        expected=intent,
                        directory=arguments["backup_directory"],
                        manifest_digest=arguments["backup_manifest_digest"],
                    )
                    if manifest.fingerprint.migration_digest != current["source_migration_digest"]:
                        raise DesktopServiceError("update_storage_recovery_required")
            if self.pending.prepublication:
                recover_update_backups(
                    self.attempt,
                    self.pending.snapshot.consumers,
                    self.pending.plans,
                    self.scopes,
                    self.preparation.storage,
                )
            self._unchanged()
        self._phase("backed_up")
        return "backed_up"

    def admit(self):
        from branespace.app.runtime.desktop.application import RELEASE_FILES
        from branespace.app.runtime.web_shell.release_custody import verify_web_shell_release

        from .application import windows_update_reservation
        from .personal_backup import update_backup_arguments
        from .storage import admit_selected_core_update, resume_selected_core_update

        self._require("backed_up")
        preparation = self.preparation
        with windows_update_reservation(
            self.installed, preparation.update_id, self.pending.selection_digest
        ):
            self._unchanged()
            spec = self.pending.plans[0].after.spec
            verify_web_shell_release(
                **{key: getattr(spec, key) for key in RELEASE_FILES},
                expected_compatibility_record_sha256=spec.expected_compatibility_record_sha256,
            )
            self._phase("admitting_storage")
            for plan, scope, binding, publication, intent in zip(
                self.pending.plans,
                self.scopes,
                self.pending.bindings,
                self.pending.publications,
                self.intents,
                strict=True,
            ):
                home = plan.after.spec.app_home
                if binding != plan.storage_after:
                    arguments = update_backup_arguments(self.attempt, plan, publication=intent)
                    if publication is not None:
                        # The selected adapter must prove untouched prior state
                        # or committed completion before continuing an admission.
                        resume_selected_core_update(
                            home,
                            custody=preparation.storage[home],
                            expected=publication,
                            **arguments,
                        )
                    elif scope is not None:
                        admit_selected_core_update(
                            home, custody=preparation.storage[home], expected=scope, **arguments
                        )
                    else:
                        raise DesktopServiceError("storage_selection_changed")
                if (
                    capture_settled_binding(home) != plan.storage_after
                    or selected_core_binding(home) != plan.storage_after
                ):
                    raise DesktopServiceError("storage_selection_changed")
            preparation.snapshot.require_current()
        self._phase("storage_admitted")
        return "admitted"

    def complete(self):
        self._require("published")
        self.pending.snapshot.require_current()
        self._phase("completing")
        deadline = time.monotonic() + WINDOWS_PACKAGE_COMPLETION_SECONDS
        for plan in self.pending.plans:
            self.preparation.complete(plan, deadline=deadline)
        self._phase("completed")
        return "completed"

    def cancel(self):
        # A repair starts with an earlier durable hold. Closing this participant
        # can release its new handles, never cancel the original update.
        raise DesktopServiceError("update_incomplete")

    def close(self):
        if self.active:
            self.active = False
            self.custody.close()


def restart_posix_registered_consumers(received, observations, intent):
    for home, custody in received.items():
        # Observe the independent completion pipe even after a lost socket
        # acknowledgement; never resend this one-shot command.
        with suppress(WebShellControlError):
            custody.resume_service(observations[home], intent.payload())
    deadline = time.monotonic() + 65
    pending = dict(received)
    while pending:
        for home, custody in tuple(pending.items()):
            state = custody.inspect_takeover(timeout_seconds=0.05)
            if state == "service_running":
                del pending[home]
            elif state != "pending":
                raise DesktopServiceError("update_restart_unconfirmed")
        if pending and time.monotonic() >= deadline:
            raise DesktopServiceError("update_restart_unconfirmed")


if __name__ == "__main__":
    from branespace.app.runtime.desktop.tls import configure_bundled_tls

    configure_bundled_tls()
    raise SystemExit(main())
