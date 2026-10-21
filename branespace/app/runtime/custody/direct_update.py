"""Same-user update composition in the verified candidate application.

The candidate runs outside the installed application throughout this operation.
Acquisition/signature verification precedes entry; this module grants no download
trust or package-manager authority. It coordinates every saved consumer of the
fixed personal application and keeps private custody through replacement,
selected-storage admission, registration and readiness. Unknown effects are not
retried or reversed. The shared-package context retains only its ordinary user's
custody; its native installation owner alone replaces and completes package files.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import socket
import stat
import struct
import sys
import threading
import time
from contextlib import ExitStack, contextmanager, suppress
from dataclasses import dataclass, replace
from pathlib import Path
from uuid import uuid4

from branespace.app.runtime.desktop import (
    application,
    bundles,
    launchd,
    management,
    runner,
    systemd,
    windows,
)
from branespace.app.runtime.desktop.files import (
    DesktopServiceError,
    directory,
    json_bytes,
    locked,
    write_bytes,
)
from branespace.app.runtime.desktop.selection import ServicePaths
from branespace.app.runtime.storage.selection import _binding_descriptor, select_core_storage
from branespace.app.runtime.web_shell.control import WebShellControlError
from branespace.app.runtime.web_shell.installed_endpoints import _acquire_installed_runtime_lock
from branespace.app.runtime.web_shell.processes import WebShellLaunchSpec
from branespace.app.runtime.web_shell.release_custody import verify_web_shell_release
from branespace.bootstrap.storage.maintenance import capture_settled_binding
from branespace.bootstrap.storage.runtime import (
    borrow_native_storage_maintenance,
    personal_storage_maintenance,
    personal_storage_runtime,
)

from .application_guard import ApplicationUpdateIntent, NativeApplicationGuard, _canonical
from .receiver import inspect_native_update_custody, receive_native_update_custody
from .registration_update import (
    RegistrationUpdatePlan,
    complete_stopped_registration_update,
    publish_package_registration_update,
    publish_registration_update,
    require_no_registration_update,
)
from .registrations import (
    _package_owner_records,
    registered_consumers,
    registered_package_consumers,
    retain_package_records,
)
from .storage import (
    SelectedStorageUpdateScope,
    admit_selected_core_update,
    inspect_selected_core_update,
)
from .updates import InstanceUpdateGroup


class DirectUpdateIncomplete(DesktopServiceError):
    """Closed operational coordinates; never raw provider exceptions or data."""

    def __init__(self, update_id, phase):
        super().__init__("update_incomplete")
        self.update_id, self.phase = update_id, phase


@dataclass(frozen=True, slots=True)
class _Inspection:
    intent: ApplicationUpdateIntent
    plans: tuple[RegistrationUpdatePlan, ...]
    scopes: tuple[SelectedStorageUpdateScope | None, ...]
    worker: Path

    @property
    def digest(self):
        # Review does not reserve an update identifier or mutate an instance.
        # A fresh apply must match every meaningful observation, including
        # prior running state and each adapter's inspected migration scope.
        intent = self.intent.payload()
        intent.pop("update_id")
        consumers = []
        for plan, scope in zip(self.plans, self.scopes, strict=True):
            value = plan.evidence()
            value.pop("update_id")
            value["migration_digest"] = None if scope is None else scope.intent.migration_digest
            consumers.append(value)
        return hashlib.sha256(
            json_bytes({"application": intent, "consumers": consumers})
        ).hexdigest()


def _target(anchor):
    if (
        type(anchor) is not ServicePaths
        or anchor.platform not in {"darwin", "linux"}
        or sys.platform != anchor.platform
        or os.getuid() == 0
        or os.getuid() != os.geteuid()
        or os.getgid() != os.getegid()
    ):
        raise DesktopServiceError("desktop_user_required")
    return anchor.user_home / (
        ".local/share/branespace/application"
        if anchor.platform == "linux"
        else "Applications/Branespace.app"
    )


def _resources(application):
    return application if sys.platform in {"linux", "win32"} else application / "Contents/Resources"


def _command(application):
    return application / (
        "bin/branespace" if sys.platform == "linux" else "Contents/MacOS/BranespaceCLI"
    )


def _running(paths):
    active, origin = management._runner_active(paths), management._origin(paths)
    if not active and origin is not None:
        raise DesktopServiceError("foreground_runtime_active")
    state = runner.read_state(paths)
    if (active and (origin is None or state["state"] != "running")) or (
        not active and state["state"] not in ("stopped", "needs_attention")
    ):
        raise DesktopServiceError("update_postponed")
    if state["reason"] == runner.UPDATE_REVIEW_PENDING:
        raise DesktopServiceError("update_review_required")
    return active


def _replacement(selected, spec, target):
    return replace(
        selected,
        spec=replace(
            spec,
            **{
                key: _resources(target) / "release" / name
                for key, name in application.RELEASE_FILES.items()
            },
            app_home=selected.spec.app_home,
            plugin_source_roots=(_resources(target) / "plugins",),
        ),
    )


def _candidate(anchor, spec):
    return _candidate_for_target(anchor, spec, _target(anchor))


def _candidate_for_target(anchor, spec, target):
    if type(spec) is not WebShellLaunchSpec:
        raise DesktopServiceError("invalid_app_bundle")
    resources = spec.compatibility_record_path.parent.parent
    worker = resources if anchor.platform in {"linux", "win32"} else resources.parent.parent
    if (
        resources != _resources(worker)
        or worker == target
        or worker.is_relative_to(target)
        or target.is_relative_to(worker)
        or application.app_spec(resources, anchor.home) != spec
    ):
        raise DesktopServiceError("invalid_app_bundle")
    # app_spec checks this process's actual portable runtime. Release checks
    # bind that runtime/Core to the candidate before any service is interrupted.
    verify_web_shell_release(
        **{key: getattr(spec, key) for key in application.RELEASE_FILES},
        expected_compatibility_record_sha256=spec.expected_compatibility_record_sha256,
    )
    return worker


def _inspect_consumer_plans(spec, snapshot, *, target, update_id, replace_unchanged=False):
    """Same-user preflight shared by direct and native package update owners.

    The caller has already admitted the candidate's exact release/runtime. These
    private plans grant no file replacement, storage admission or stop authority.
    """
    if not 1 <= len(snapshot.consumers) <= 64:
        raise DesktopServiceError("service_registration_required")
    for consumer in snapshot.consumers:
        require_no_registration_update(consumer.paths)
    if not replace_unchanged and all(
        _replacement(consumer.selection, spec, target) == consumer.selection
        for consumer in snapshot.consumers
    ):
        snapshot.require_current()
        return None
    plans, scopes = [], []
    for consumer in snapshot.consumers:
        paths, selected = consumer.paths, consumer.selection
        require_no_registration_update(paths)
        if paths.platform == "win32":
            launcher = windows._task_executable(selected.interpreter)
            expected = target / "bin/BranespaceService.exe"
        else:
            platform = systemd if paths.platform == "linux" else launchd
            launcher, expected = platform._native_launcher(selected), _command(target)
        if launcher != expected:
            raise DesktopServiceError("registration_changed")
        management.manager(paths).require_definition(selected)
        running = _running(paths)
        after = _replacement(selected, spec, target)
        with personal_storage_runtime(paths.home, require_existing=True):
            before_storage = capture_settled_binding(paths.home)
            digest = _binding_descriptor(before_storage, paths.home, fresh=True).artifact_digest
            scope = None
            after_storage = before_storage
            if digest != before_storage.artifact_digest:
                after_storage = replace(
                    before_storage,
                    artifact_digest=digest,
                    selection_revision=before_storage.selection_revision + 1,
                )
                scope = inspect_selected_core_update(
                    paths.home, before=before_storage, after=after_storage
                )
                scope.storage.require_compatible_forward()
                if scope.storage.database_backup_required:
                    raise DesktopServiceError("update_storage_recovery_required")
            elif select_core_storage(paths.home).binding != before_storage:
                raise DesktopServiceError("storage_selection_changed")
        plans.append(
            RegistrationUpdatePlan(
                update_id, selected, after, before_storage, after_storage, running
            )
        )
        scopes.append(scope)
    snapshot.require_current()
    return tuple(plans), tuple(scopes)


def _inspect(anchor, spec, snapshot):
    target, worker = _target(anchor), _candidate(anchor, spec)
    update_id = str(uuid4())
    inspected = _inspect_consumer_plans(spec, snapshot, target=target, update_id=update_id)
    if inspected is None:
        if bundles.fingerprint(target) != bundles.fingerprint(worker):
            raise DesktopServiceError("replacement_changed")
        snapshot.require_current()
        return None
    plans, scopes = inspected
    return _Inspection(
        ApplicationUpdateIntent(
            target,
            "direct",
            update_id,
            bundles.fingerprint(target),
            bundles.fingerprint(worker),
            snapshot.sha256,
        ),
        plans,
        scopes,
        worker,
    )


@contextmanager
def inspect_package_update(
    anchor: ServicePaths,
    installed: Path,
    candidate_spec: WebShellLaunchSpec,
    records: tuple[bytes, ...],
    *,
    update_id: str,
):
    """Inspect a native owner's candidate under its registered ordinary account.

    The native owner authenticates/stages the candidate, holds both application
    leases and the shared inventory, then starts this candidate outside replaced
    files as the exact ordinary OS account. Private observations stay in this
    context; leaving it is not a transferable preparation or readiness receipt.
    This function never calls the direct updater's staging/replacement workflow.
    """
    if (
        type(anchor) is not ServicePaths
        or sys.platform not in {"linux", "darwin", "win32"}
        or anchor.platform != sys.platform
    ):
        raise DesktopServiceError("desktop_user_required")
    if sys.platform == "win32":
        windows.user_sid()  # Reject elevation/impersonation before any private database access.
    elif os.getuid() == 0 or os.getuid() != os.geteuid() or os.getgid() != os.getegid():
        raise DesktopServiceError("desktop_user_required")
    with registered_package_consumers(anchor, installed, records) as snapshot:
        worker = _candidate_for_target(anchor, candidate_spec, installed)
        if anchor.platform == "win32":
            from branespace.app.runtime.desktop.inputs_windows import shared_directory

            if not shared_directory(worker):
                raise DesktopServiceError("invalid_app_bundle")
        elif worker.lstat().st_uid != 0:
            raise DesktopServiceError("invalid_app_bundle")
        inspected = _inspect_consumer_plans(
            candidate_spec, snapshot, target=installed, update_id=update_id, replace_unchanged=True
        )
        snapshot.require_current()
        yield snapshot, inspected


class _PackageOwnerUpdate:
    """One live ordinary-account participant in a native package transaction.

    The native parent retains the authenticated candidate and shared inventory,
    coordinates every UID, then owns file replacement and its completion receipt.
    This object never performs either privileged operation. A private operational
    journal survives loss of the participant, without pretending to reconstruct
    live runtime/storage handles or automatically replay an uncertain action.
    """

    def __init__(self, anchor, snapshot, inspected, records):
        self.snapshot, self.inspected, self.records = snapshot, inspected, records
        self._owner = os.getpid(), threading.get_ident()
        self._active, self.state = True, "inspected"
        self._custody = ExitStack()
        self._storage, self._runtimes, self._received, self._runner_gates = {}, {}, {}, {}
        self._observations = {}
        self._group = None
        workspace = anchor.directory.parent.parent / "package-updates"
        directory(workspace, private=True, create=True)
        self.attempt = workspace / inspected.intent.update_id
        self.attempt.mkdir(mode=0o700)  # A retry needs exact reconciliation, never a fresh attempt.
        self.helper = self.attempt / "BranespacePackageGuard"
        shutil.copyfile(_command(inspected.worker), self.helper)
        self.helper.chmod(0o500)
        with self.helper.open("rb") as stream:
            os.fsync(stream.fileno())
        self._unchanged()
        retain_package_records(self.attempt / "public-inventory", records)
        write_bytes(
            self.attempt / "intent.json",
            json_bytes(
                {
                    "schema": "branespace.package_owner_update.v1",
                    "application": inspected.intent.payload(),
                    "private_registrations_sha256": snapshot.sha256,
                    "registrations": _registration_evidence(inspected),
                }
            ),
        )
        self._phase("inspected")
        bundles.sync_directory(workspace)

    def _require(self, *states):
        if (
            not self._active
            or self._owner != (os.getpid(), threading.get_ident())
            or self.state not in states
        ):
            raise DesktopServiceError("update_incomplete")
        self.snapshot.require_current()

    def _phase(self, state):
        self.state = state
        write_bytes(
            self.attempt / "state.json",
            json_bytes({"schema": "branespace.package_owner_update_state.v1", "phase": state}),
            replace=True,
        )

    def _unchanged(self, *, replaced=False):
        self.snapshot.require_package_intent(self.inspected.intent, self.records)
        intent = self.inspected.intent
        if bundles.shared_fingerprint(
            self.inspected.worker
        ) != intent.candidate_sha256 or bundles.shared_fingerprint(intent.application) != (
            intent.candidate_sha256 if replaced else intent.previous_sha256
        ):
            raise DesktopServiceError("replacement_changed")
        if not replaced:
            for plan in self.inspected.plans:
                if capture_settled_binding(plan.before.spec.app_home) != plan.storage_before:
                    raise DesktopServiceError("storage_selection_changed")

    def prepare(self):
        self._require("inspected")
        self._unchanged()
        self._phase("preparing")
        for consumer, plan in zip(self.snapshot.consumers, self.inspected.plans, strict=True):
            if not plan.was_running:
                home = consumer.paths.home
                gate = self._custody.enter_context(ExitStack())
                self._runner_gates[home] = gate
                gate.enter_context(locked(consumer.paths.directory / "runner.lock"))
                self._runtimes[home] = self._custody.enter_context(
                    _acquire_installed_runtime_lock(home)
                )
                self._storage[home] = self._custody.enter_context(
                    personal_storage_maintenance(home, require_existing=True)
                )
        running = tuple(
            plan.before.spec.app_home for plan in self.inspected.plans if plan.was_running
        )
        if running:
            self._group = InstanceUpdateGroup(
                running,
                update_id=self.inspected.intent.update_id,
                selection_digest=self.inspected.intent.selection_digest,
            )
            if self._group.prepare(timeout_seconds=15) != "ready":
                raise DesktopServiceError("update_postponed")
        self._unchanged()
        self._phase("prepared")
        return "ready"

    def stop(self):
        self._require("prepared")
        self._unchanged()
        self._phase("stopping")
        if self._group is not None:
            stopped = self._group.stop(timeout_seconds=30)
            if stopped == "postponed":
                self._phase("postponed")
                raise DesktopServiceError("update_postponed")
            if stopped != "stopped":
                raise DesktopServiceError("update_incomplete")
            for observation in self._group.observations:
                home = observation.home
                self._observations[home] = observation
                custody = self._custody.enter_context(_receive(observation))
                self._received[home] = custody
                directory_fd, _, storage_fd, _, _, _ = custody.descriptors
                self._storage[home] = self._custody.enter_context(
                    borrow_native_storage_maintenance(
                        home, directory=directory_fd, descriptor=storage_fd
                    )
                )
        self._unchanged()
        self._phase("stopped")
        return "stopped"

    def hold(self):
        """Observe retained custody while the installer may be replacing its files."""
        self._require("stopped")
        self.snapshot.require_package_intent(self.inspected.intent, self.records)
        if (
            bundles.shared_fingerprint(self.inspected.worker)
            != self.inspected.intent.candidate_sha256
        ):
            raise DesktopServiceError("replacement_changed")
        return "stopped"

    def publish(self):
        """Called after the native parent verifies replacement under its hold."""
        self._require("stopped")
        self._unchanged(replaced=True)
        self._phase("admitting_storage")
        for plan, scope in zip(self.inspected.plans, self.inspected.scopes, strict=True):
            if scope is not None:
                admit_selected_core_update(
                    plan.after.spec.app_home,
                    custody=self._storage[plan.after.spec.app_home],
                    expected=scope,
                )
        self._phase("registering")
        for plan in self.inspected.plans:
            publish_registration_update(
                self.snapshot, plan, custody=self._storage[plan.after.spec.app_home]
            )
        self._unchanged(replaced=True)
        self._phase("selected")
        return "selected"

    def finish(self):
        """Require native completion before public publication and normal restart."""
        self._require("selected")
        self._unchanged(replaced=True)
        with NativeApplicationGuard(self.helper, self.inspected.intent, mode="resume") as guard:
            guard.require_completed()
            self._phase("completing")
            for plan in self.inspected.plans:
                publish_package_registration_update(
                    self.snapshot,
                    plan,
                    custody=self._storage[plan.after.spec.app_home],
                    application_guard=guard,
                    package_records=self.records,
                )
            self._phase("restarting")
            for plan in self.inspected.plans:
                if not plan.was_running:
                    home = plan.after.spec.app_home
                    self._runner_gates[home].close()
                    complete_stopped_registration_update(
                        self.snapshot,
                        plan,
                        custody=self._storage[home],
                        runtime_custody=self._runtimes[home],
                        application_guard=guard,
                        package_records=self.records,
                    )
            _restart(self._received, self._observations, self.inspected.intent)
            self.snapshot.require_current()
            self._phase("completed")
        return {
            "state": "updated",
            "update_id": self.inspected.intent.update_id,
            "instances": len(self.inspected.plans),
            "restarted_instances": len(self._received),
        }

    def cancel(self):
        self._require("inspected", "preparing", "prepared", "postponed")
        self._phase("cancelling")
        if self._group is not None and self._group.cancel(timeout_seconds=15) != "postponed":
            raise DesktopServiceError("update_incomplete")
        self._phase("cancelled")
        return "postponed"

    def close(self):
        if not self._active:
            return
        if self._owner != (os.getpid(), threading.get_ident()):
            raise DesktopServiceError("update_incomplete")
        try:
            if self.state in {"inspected", "preparing", "prepared", "postponed"}:
                self.cancel()
        finally:
            self._active = False
            self._custody.close()


@contextmanager
def package_owner_update(anchor, candidate_spec, intent, records):
    """Retain one UID's exact preparation through its native parent's transaction.

    The parent supplies the original full public inventory and keeps its native
    lease until file completion. It must retain the staged candidate outside the
    installed tree until every participant finishes. This is not a root entry,
    release authenticator, package-manager hook or durable retry implementation.
    """
    if (
        type(intent) is not ApplicationUpdateIntent
        or not intent.package_owned
        or type(records) is not tuple
        or not 1 <= len(records) <= 4096
        or any(type(raw) is not bytes or not 0 < len(raw) < 512 for raw in records)
    ):
        raise DesktopServiceError("invalid_update_registration")
    uid = str(os.getuid()).encode("ascii")
    owned = tuple(raw for raw in records if raw.split(b"\n", 2)[1:2] == [uid])
    with inspect_package_update(
        anchor, intent.application, candidate_spec, owned, update_id=intent.update_id
    ) as (snapshot, plans):
        snapshot.require_package_intent(intent, records)
        if plans is None:
            raise DesktopServiceError("update_selection_changed")
        resources = candidate_spec.compatibility_record_path.parent.parent
        worker = resources if anchor.platform == "linux" else resources.parent.parent
        inspected = _Inspection(intent, *plans, worker)
        participant = _PackageOwnerUpdate(anchor, snapshot, inspected, records)
        try:
            yield participant
        finally:
            participant.close()


def _owner_frame(stream, limit):
    deadline = time.monotonic() + 120

    def receive(size):
        value = bytearray()
        while len(value) < size:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise DesktopServiceError("update_incomplete")
            stream.settimeout(remaining)
            chunk = stream.recv(size - len(value))
            if not chunk:
                raise DesktopServiceError("update_incomplete")
            value.extend(chunk)
        return bytes(value)

    size = int.from_bytes(receive(4), "big")
    if not 0 < size <= limit:
        raise DesktopServiceError("invalid_application_update")
    return receive(size)


def _owner_reply(stream, state, digest):
    value = state.encode("ascii") + b"\n" + digest + b"\n"
    stream.settimeout(120)
    stream.sendall(len(value).to_bytes(4, "big") + value)


def _owner_request(raw, *, repair=False):
    header, separator, body = raw.partition(b"\n")
    expected = (
        b"branespace.package_owner_repair.v1" if repair else b"branespace.package_owner_update.v1"
    )
    if not separator or header != expected:
        raise DesktopServiceError("invalid_application_update")
    encoded, separator, body = body.partition(b"\n")
    if not separator or len(encoded) > 4096:
        raise DesktopServiceError("invalid_application_update")
    value = json.loads(encoded)
    if type(value) is not dict or value.pop("schema") != "branespace.application_update_intent.v1":
        raise DesktopServiceError("invalid_application_update")
    value["application"] = Path(value["application"])
    intent = ApplicationUpdateIntent(**value)
    if not intent.package_owned or _canonical(intent.payload()) != encoded:
        raise DesktopServiceError("invalid_application_update")
    lines = body.split(b"\n")
    if lines[-1] or (len(lines) - 1) % 7 or not 1 <= (len(lines) - 1) // 7 <= 4096:
        raise DesktopServiceError("invalid_update_registration")
    records = tuple(
        b"\n".join(lines[index : index + 7]) + b"\n" for index in range(0, len(lines) - 1, 7)
    )
    uid = str(os.getuid()).encode("ascii")
    own = b"".join(record for record in records if record.split(b"\n", 2)[1:2] == [uid])
    anchor, _ = _package_owner_records(own)
    return anchor, intent, records


def _owner_update_session(stream, candidate, *, repair=False):
    """Only a verified root parent supplies public coordinates and closed phases."""
    raw = _owner_frame(stream, 4096 * 512 + 4096 + 128)
    digest = hashlib.sha256(raw).hexdigest().encode("ascii")
    try:
        anchor, intent, records = _owner_request(raw, repair=repair)
        factory = package_owner_update
        if repair:
            from .direct_repair import package_owner_repair

            factory = package_owner_repair
        with factory(
            anchor, application.app_spec(_resources(candidate), anchor.home), intent, records
        ) as participant:
            _owner_reply(stream, "stopped" if repair else "inspected", digest)
            while True:
                command, separator, binding = _owner_frame(stream, 96).partition(b"\n")
                if not separator or binding != digest + b"\n":
                    raise DesktopServiceError("invalid_application_update")
                if command == b"prepare":
                    state = participant.prepare()
                elif command == b"stop":
                    state = participant.stop()
                elif command == b"hold":
                    state = participant.hold()
                elif command == b"publish":
                    state = participant.publish()
                elif command == b"finish":
                    participant.finish()
                    state = "completed"
                    break
                elif command == b"cancel":
                    participant.cancel()
                    state = "cancelled"
                    break
                else:
                    raise DesktopServiceError("invalid_application_update")
                _owner_reply(stream, state, digest)
        # Terminal success means the private context actually released custody.
        _owner_reply(stream, state, digest)
        return 0
    except Exception:
        # Neither exception text nor private coordinates cross into root's log.
        with suppress(OSError):
            _owner_reply(stream, "unavailable", digest)
        return 1


@contextmanager
def _package_owner_stream():
    if (
        sys.platform not in {"darwin", "linux"}
        or os.getuid() == 0
        or os.getuid() != os.geteuid()
        or os.getgid() != os.getegid()
    ):
        raise DesktopServiceError("desktop_user_required")
    before, after = os.fstat(0), os.fstat(1)
    if not stat.S_ISSOCK(before.st_mode) or (before.st_dev, before.st_ino) != (
        after.st_dev,
        after.st_ino,
    ):
        raise DesktopServiceError("invalid_application_update")
    with socket.socket(fileno=os.dup(0)) as stream:
        if stream.family != socket.AF_UNIX or stream.type != socket.SOCK_STREAM:
            raise DesktopServiceError("invalid_application_update")
        if sys.platform == "linux":
            pid, uid, _ = struct.unpack(
                "3i", stream.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12)
            )
        else:
            # Darwin's xucred v0 is 76 bytes. Python exposes LOCAL_PEERCRED,
            # but not the SDK's SOL_LOCAL (0) and LOCAL_PEERPID (2) constants.
            credentials = stream.getsockopt(0, socket.LOCAL_PEERCRED, 76)
            if len(credentials) != 76 or struct.unpack_from("=I", credentials)[0] != 0:
                raise DesktopServiceError("invalid_application_update")
            uid = struct.unpack_from("=I", credentials, 4)[0]
            (pid,) = struct.unpack("=i", stream.getsockopt(0, 2, 4))
        if uid != 0 or pid <= 1 or pid != os.getppid():
            raise DesktopServiceError("invalid_application_update")
        yield stream


def _package_owner_update_main():
    try:
        if len(sys.argv) != 3 or sys.argv[1] not in {
            "--package-owner-update",
            "--package-owner-repair",
        }:
            return 1
        with _package_owner_stream() as stream:
            return _owner_update_session(
                stream, Path(sys.argv[2]), repair=sys.argv[1] == "--package-owner-repair"
            )
    except Exception:
        return 1


def inspect_update(anchor: ServicePaths, candidate_spec: WebShellLaunchSpec) -> dict:
    """Inspect the already authenticated, explicit local candidate without stopping."""
    from .direct_repair import inspect_pending

    with registered_consumers(anchor, _target(anchor)) as snapshot:
        pending = inspect_pending(anchor, candidate_spec, snapshot)
        if pending is not None:
            return pending.observation()
        inspected = _inspect(anchor, candidate_spec, snapshot)
        if inspected is None:
            return {"state": "already_installed"}
        return {
            "state": "update_ready",
            "expected_update": inspected.digest,
            "instances": len(inspected.plans),
            "running_instances": sum(plan.was_running for plan in inspected.plans),
        }


def _stage(anchor, inspected):
    workspace = inspected.intent.application.parent / ".branespace-app-updates"
    directory(workspace, private=True, create=True)
    attempt = workspace / ("normal-" + inspected.intent.update_id)
    attempt.mkdir(mode=0o700)  # Never reopen or silently replay an earlier attempt.
    staged = attempt / "Retained.app"
    bundles.copy(inspected.worker, staged, user_home=anchor.user_home)
    if bundles.fingerprint(staged, flush=True) != inspected.intent.candidate_sha256:
        raise DesktopServiceError("replacement_changed")
    helper = attempt / "BranespacePackageGuard"
    shutil.copyfile(_command(inspected.worker), helper)
    helper.chmod(0o500)
    with helper.open("rb") as stream:
        os.fsync(stream.fileno())
    if bundles.fingerprint(inspected.worker) != inspected.intent.candidate_sha256:
        raise DesktopServiceError("replacement_changed")
    write_bytes(
        attempt / "intent.json",
        json_bytes(
            {
                "schema": "branespace.direct_application_update.v2",
                "application": inspected.intent.payload(),
                "expected_update": inspected.digest,
                "registrations": _registration_evidence(inspected),
            }
        ),
    )
    return attempt, staged, helper


def _registration_evidence(inspected):
    return [
        {
            "evidence": plan.evidence(),
            "before_release": plan.before.spec.expected_compatibility_record_sha256,
            "before_artifact": plan.storage_before.artifact_digest,
            "after_artifact": plan.storage_after.artifact_digest,
            "before_revision": plan.storage_before.selection_revision,
            "migration_digest": None if scope is None else scope.intent.migration_digest,
        }
        for plan, scope in zip(inspected.plans, inspected.scopes, strict=True)
    ]


def _phase(attempt, phase):
    write_bytes(
        attempt / "state.json",
        json_bytes({"schema": "branespace.direct_application_update_state.v1", "phase": phase}),
        replace=True,
    )


def _observe_native_custody(observation):
    # An ordinary stopped observation may precede the old Python -> native exec.
    # Inspect until that exact holder responds. This never requests descriptors.
    deadline = time.monotonic() + 30
    while True:
        try:
            return inspect_native_update_custody(observation)
        except WebShellControlError:
            pass
        if time.monotonic() >= deadline:
            raise DesktopServiceError("update_incomplete")
        time.sleep(0.05)


def _receive(observation):
    if _observe_native_custody(observation) != "retained":
        raise DesktopServiceError("update_incomplete")
    # Mutation is outside the read-only observation loop, including lost replies.
    return receive_native_update_custody(observation)


def _restart(received, observations, intent):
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


def apply_update(
    anchor: ServicePaths, candidate_spec: WebShellLaunchSpec, *, expected_update: str
) -> dict:
    """One exact direct update; exceptions after settlement retain inspectable holds."""
    from .direct_repair import finish_pending, inspect_pending

    if type(expected_update) is not str or not re.fullmatch(r"[0-9a-f]{64}", expected_update):
        raise DesktopServiceError("update_selection_changed")
    with registered_consumers(anchor, _target(anchor)) as snapshot:
        pending = inspect_pending(anchor, candidate_spec, snapshot)
        if pending is not None:
            if pending.digest != expected_update:
                raise DesktopServiceError("update_selection_changed")
            return finish_pending(snapshot, pending)
        inspected = _inspect(anchor, candidate_spec, snapshot)
        if inspected is None or inspected.digest != expected_update:
            raise DesktopServiceError("update_selection_changed")
        attempt, staged, helper = _stage(anchor, inspected)
        phase, group, stopping = "staged", None, False
        try:
            _phase(attempt, phase)
            with ExitStack() as stack:
                storage, runtimes, received, runner_gates = {}, {}, {}, {}
                for consumer, plan in zip(snapshot.consumers, inspected.plans, strict=True):
                    if not plan.was_running:
                        home = consumer.paths.home
                        runner_gates[home] = stack.enter_context(ExitStack())
                        runner_gates[home].enter_context(
                            locked(consumer.paths.directory / "runner.lock")
                        )
                        runtimes[home] = stack.enter_context(_acquire_installed_runtime_lock(home))
                        storage[home] = stack.enter_context(
                            personal_storage_maintenance(home, require_existing=True)
                        )
                running = tuple(
                    plan.before.spec.app_home for plan in inspected.plans if plan.was_running
                )
                if running:
                    group = InstanceUpdateGroup(
                        running,
                        update_id=inspected.intent.update_id,
                        selection_digest=inspected.intent.selection_digest,
                    )
                    if group.prepare(timeout_seconds=15) != "ready":
                        raise DesktopServiceError("update_postponed")
                snapshot.require_current()
                if (
                    bundles.fingerprint(inspected.intent.application)
                    != inspected.intent.previous_sha256
                    or bundles.fingerprint(staged) != inspected.intent.candidate_sha256
                ):
                    raise DesktopServiceError("replacement_changed")
                for plan in inspected.plans:
                    if capture_settled_binding(plan.before.spec.app_home) != plan.storage_before:
                        raise DesktopServiceError("storage_selection_changed")
                if group is not None:
                    phase, stopping = "stopping", True
                    _phase(attempt, phase)
                    stopped = group.stop(timeout_seconds=30)
                    if stopped == "postponed":
                        stopping = False
                        raise DesktopServiceError("update_postponed")
                    if stopped != "stopped":
                        raise DesktopServiceError("update_incomplete")
                    for observation in group.observations:
                        home = observation.home
                        received[home] = stack.enter_context(_receive(observation))
                        directory_fd, _, storage_fd, _, _, _ = received[home].descriptors
                        storage[home] = stack.enter_context(
                            borrow_native_storage_maintenance(
                                home, directory=directory_fd, descriptor=storage_fd
                            )
                        )
                with NativeApplicationGuard(helper, inspected.intent) as guard:
                    phase, stopping = "replacing", True
                    _phase(attempt, phase)
                    snapshot.require_current()
                    bundles.swap(inspected.intent.application, staged)
                    guard.verify_candidate()
                    phase = "admitting_storage"
                    _phase(attempt, phase)
                    for plan, scope in zip(inspected.plans, inspected.scopes, strict=True):
                        if scope is not None:
                            admit_selected_core_update(
                                plan.after.spec.app_home,
                                custody=storage[plan.after.spec.app_home],
                                expected=scope,
                            )
                    phase = "registering"
                    _phase(attempt, phase)
                    for plan in inspected.plans:
                        publish_registration_update(
                            snapshot, plan, custody=storage[plan.after.spec.app_home]
                        )
                    guard.complete()
                    phase = "restarting"
                    _phase(attempt, phase)
                    # The selected private journal now fences ordinary login.
                    # Release this runner gate before the completion function
                    # takes it; runtime/storage exclusion remains continuous.
                    for consumer, plan in zip(snapshot.consumers, inspected.plans, strict=True):
                        if not plan.was_running:
                            runner_gates[consumer.paths.home].close()
                            complete_stopped_registration_update(
                                snapshot,
                                plan,
                                custody=storage[consumer.paths.home],
                                runtime_custody=runtimes[consumer.paths.home],
                                application_guard=guard,
                            )
                    _restart(
                        received,
                        {} if group is None else {item.home: item for item in group.observations},
                        inspected.intent,
                    )
                    snapshot.require_current()
                    _phase(attempt, "completed")
            return {
                "state": "updated",
                "update_id": inspected.intent.update_id,
                "instances": len(inspected.plans),
                "restarted_instances": len(received),
            }
        except BaseException as error:
            if not stopping and group is not None:
                try:
                    if group.cancel(timeout_seconds=15) != "postponed":
                        raise DirectUpdateIncomplete(inspected.intent.update_id, phase) from error
                except WebShellControlError:
                    raise DirectUpdateIncomplete(inspected.intent.update_id, phase) from error
            if stopping:
                raise DirectUpdateIncomplete(inspected.intent.update_id, phase) from error
            raise


if __name__ == "__main__":
    raise SystemExit(_package_owner_update_main())
