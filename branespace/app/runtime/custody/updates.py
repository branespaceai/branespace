"""Same-user instance coordination for installation-owner updates and removal.

The caller runs outside the replaced installation and supplies running homes
from its verified consumer inventory after candidate/storage preflight. This
composes existing native controls; it neither establishes that inventory nor
grants package replacement or storage authority.
A stopped group still requires native exclusive application custody. Missing
responses are reconciled by inspection, never by replaying a mutation.
"""

from __future__ import annotations

import os
import threading
import time
from contextlib import ExitStack, suppress
from pathlib import Path
from uuid import uuid4

from branespace.app.runtime.desktop.files import DesktopServiceError
from branespace.app.runtime.web_shell.control import (
    WebShellUpdateRequest,
)

from .application_guard import _record_windows_owner_failure, _windows_owner_io
from .handoff import InstanceUpdateGroup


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

        from .personal_backup import stage_update_backups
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
        self.installed, self.received, self.request = installed, {}, raw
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
                    "schema": "branespace.windows_package_preparation.v2",
                    "update_id": update_id,
                    "selection_sha256": selection_digest,
                    "private_registrations_sha256": snapshot.sha256,
                    "registrations": [
                        plan.recovery_record(
                            migration_digest=None
                            if scope is None
                            else scope.intent.migration_digest
                        )
                        for plan, scope in zip(plans, scopes, strict=True)
                    ],
                    "storage_intents": [
                        None if scope is None else json.loads(scope.intent.to_bytes())
                        for scope in scopes
                    ],
                }
            ),
        )
        stage_update_backups(self.attempt, plans, scopes)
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
        from branespace.app.runtime.desktop import management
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
                retirement_deadline = time.monotonic() + 30
                for observation in observations:
                    home = observation.home
                    transfer = preparation.transfers[home]
                    receipt = prepare_windows_update_retirement(observation, transfer)
                    self.received[home] = receipt  # Retain before dispatching the acknowledgement.
                    self.custody.callback(receipt.close)
                    receipt.retire(deadline=retirement_deadline)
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
                deadline = time.monotonic() + 5
                while True:
                    try:
                        management.require_participant(
                            consumer.paths, consumer.selection, retiring=True
                        )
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

    def hold(self):
        # Liveness grants no readiness. Backup/admission revalidate inventory;
        # do not repeat expensive task inspection for every keepalive frame.
        self._require("stopped", "backed_up")
        return "held"

    def backup(self):
        from .application import windows_update_reservation
        from .personal_backup import capture_update_backups

        self._require("stopped")
        preparation = self.preparation
        preparation.snapshot.require_current()
        with windows_update_reservation(
            self.installed, preparation.update_id, preparation.selection_digest
        ):
            self._phase("backing_up")
            capture_update_backups(
                self.attempt,
                preparation.snapshot.consumers,
                preparation.plans,
                self.scopes,
                preparation.storage,
            )
            preparation.snapshot.require_current()
        self._phase("backed_up")
        return "backed_up"

    def admit(self):
        """Admit the inspected storage only after the native parent publishes files."""
        from branespace.app.runtime.desktop.application import RELEASE_FILES
        from branespace.app.runtime.storage.selection import selected_core_binding
        from branespace.app.runtime.web_shell.release_custody import verify_web_shell_release
        from branespace.bootstrap.storage.maintenance import capture_settled_binding
        from branespace.bootstrap.storage.runtime import require_storage_maintenance

        from .application import windows_update_reservation
        from .personal_backup import update_backup_arguments
        from .storage import admit_selected_core_update

        self._require("backed_up")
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
                        home,
                        custody=preparation.storage[home],
                        expected=scope,
                        **update_backup_arguments(self.attempt, plan, scope=scope),
                    )
                if (
                    capture_settled_binding(home) != plan.storage_after
                    or selected_core_binding(home) != plan.storage_after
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

    def publish(self):
        """Advance public records; private journals continue to exclude startup."""
        from .registration_update import publish_windows_package_registration_update

        self._require("selected")
        self.preparation.snapshot.require_current()
        self._phase("publishing")
        for plan in self.preparation.plans:
            publish_windows_package_registration_update(
                self.preparation.snapshot,
                plan,
                custody=self.preparation.storage[plan.after.spec.app_home],
                request=self.request,
            )
        self._phase("published")
        return "published"

    def complete(self):
        """Finish stopped registrations and resume only previously running ones."""
        from .native_resume import (
            WINDOWS_PACKAGE_COMPLETION_SECONDS,
            restart_windows_registered_consumer,
        )
        from .registration_update import complete_windows_stopped_registration_update

        self._require("published")
        preparation = self.preparation
        preparation.snapshot.require_current()
        if any(
            plan.was_running and plan.after.spec.app_home not in self.received
            for plan in preparation.plans
        ):
            raise DesktopServiceError("update_incomplete")
        self._phase("completing")
        deadline = time.monotonic() + WINDOWS_PACKAGE_COMPLETION_SECONDS
        for plan in preparation.plans:
            home = plan.after.spec.app_home
            if plan.was_running:
                restart_windows_registered_consumer(
                    preparation, plan, self.received[home], self.request, deadline=deadline
                )
                continue
            complete_windows_stopped_registration_update(
                preparation.snapshot,
                plan,
                custody=preparation.storage[home],
                runtime_custody=preparation.runtimes[home],
                request=self.request,
            )
        self._phase("completed")
        return "completed"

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
            "backing_up",
            "backed_up",
            "admitting_storage",
            "storage_admitted",
            "registering",
            "selected",
            "publishing",
            "published",
            "completing",
            "completed",
        )
        try:
            if self.state in {"inspected", "preparing", "prepared"}:
                self.cancel()
        finally:
            self.active = False
            self.custody.close()


def _windows_preparation_session(source, destination, candidate, update_id, *, repair=False):
    """Closed framed protocol behind the native installer/account peer checks.

    The native entry owns deadlines and EOF. It never kills this mutating child;
    disconnect closes stdin. Pre-stop preparation cancels cooperatively; after
    stop dispatch, the journal and native hold require explicit reconciliation.
    Private handles close only as that participant exits, never as proof of
    completion. Native file completion precedes public publication; restart remains separate.
    """
    import hashlib

    from branespace.app.runtime.desktop import application, windows

    from .application_guard import windows_package_request
    from .direct_update import inspect_package_update
    from .personal_backup import backup_liveness

    frame, reply = _windows_owner_io(source, destination)

    digest = b"0" * 64
    participant = None
    try:
        windows.user_sid()
        raw = frame(64 * 1024)
        digest = hashlib.sha256(raw).hexdigest().encode("ascii")
        anchor, installed, records, compatibility, selection = windows_package_request(
            raw, update_id
        )
        spec = application.app_spec(candidate, anchor.home)
        if spec.expected_compatibility_record_sha256 != "sha256:" + compatibility:
            raise DesktopServiceError("update_selection_changed")
        with ExitStack() as inspection:
            if repair:
                from branespace.app.runtime.inspection.windows_update import (
                    _pending_package_snapshot,
                )

                from .native_resume import WindowsPackageRepair

                pending = inspection.enter_context(_pending_package_snapshot(raw, update_id, spec))
                participant = WindowsPackageRepair(pending)
            else:
                snapshot, inspected = inspection.enter_context(
                    inspect_package_update(anchor, installed, spec, records, update_id=update_id)
                )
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
                    elif command == b"hold":
                        reply(participant.hold(), digest)
                    elif command == b"backup":
                        with backup_liveness(lambda: reply("backing_up", digest)):
                            state = participant.backup()
                        reply(state, digest)
                    elif command == b"admit":
                        reply(participant.admit(), digest)
                    elif command == b"select":
                        reply(participant.select(), digest)
                    elif command == b"publish":
                        reply(participant.publish(), digest)
                    elif command == b"complete":
                        terminal = participant.complete()
                        break
                    elif command == b"cancel":
                        participant.cancel()
                        terminal = "cancelled"
                        break
                    else:
                        raise DesktopServiceError("invalid_application_update")
            finally:
                participant.close()
        # Exact terminal success follows both private custody and snapshot exit.
        reply(terminal, digest)
        return 0
    except Exception as error:
        if participant is not None:
            _record_windows_owner_failure(participant.attempt, participant.state, error)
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
            or sys.argv[1]
            not in {"--package-owner-prepare", "--package-owner-retire", "--package-owner-repair"}
        ):
            return 1
        retiring = sys.argv[1] == "--package-owner-retire"
        repairing = sys.argv[1] == "--package-owner-repair"
        with _owner_preflight_temporary(
            purpose="package-removal" if retiring else "package-update"
        ):
            operation = _windows_retirement_session if retiring else _windows_preparation_session
            options = {"repair": True} if repairing else {}
            return operation(
                sys.stdin.buffer, sys.stdout.buffer, Path(sys.argv[2]), sys.argv[3], **options
            )
    except Exception:
        return 1


class _PackageOwnerRetirement:
    """One ordinary account; shared package files remain the native parent's job.

    All owners prepare before any retirement. The parent releases its public
    inventory lease before each owner's exact CAS. Windows reserved retirement
    additionally retains its native startup hold through private cleanup; the
    POSIX path checks the final inventory again before application-file removal.
    """

    def __init__(self, anchor, snapshot, operation, digest):
        from branespace.app.runtime.desktop.files import directory, json_bytes, write_bytes

        self.snapshot, self.operation, self.digest = snapshot, operation, digest
        self.owner = os.getpid(), threading.get_ident()
        self.custody = ExitStack()
        self.group, self.state = None, "inspected"
        self.running = ()
        self.transfers, self.received, self.storage = {}, {}, {}
        self._transfer_gates = None
        self.active = True
        workspace = anchor.directory.parent.parent / "package-removals"
        directory(workspace, private=True, create=True)
        self.attempt = workspace / operation
        if os.name == "nt":
            from branespace.bootstrap.windows.custody import create_private_directory

            create_private_directory(self.attempt)
        else:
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
        if os.name != "nt":
            from branespace.app.runtime.desktop.bundles import sync_directory

            sync_directory(workspace)
        # Windows creation/publication flushes its retained directory handles.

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
        from branespace.app.runtime.desktop.selection import update_only
        from branespace.app.runtime.web_shell.installed_endpoints import (
            _acquire_installed_runtime_lock,
        )

        self._require("inspected")
        self._phase("preparing")
        running = []
        for consumer in self.snapshot.consumers:
            paths = consumer.paths
            require_no_registration_update(paths)
            management.require_participant(paths, consumer.selection)
            if management._runner_active(paths):
                if update_only(paths, consumer.selection):
                    raise DesktopServiceError("foreground_runtime_active")
                running.append(paths.home)
            else:
                if runner.read_state(paths)["state"] in {"starting", "running"}:
                    raise DesktopServiceError("service_stop_unverified")
                self.custody.enter_context(locked(paths.directory / "runner.lock"))
                self.custody.enter_context(_acquire_installed_runtime_lock(paths.home))
                management.require_participant(paths, consumer.selection, retiring=True)
        self.running = tuple(running)
        if running:
            self.group = InstanceUpdateGroup(
                self.running, update_id=self.operation, selection_digest=self.digest
            )
            if self.group.prepare(timeout_seconds=15) != "ready":
                raise DesktopServiceError("removal_postponed")
            if os.name == "nt":
                from branespace.bootstrap.storage.runtime import windows_storage_transfer

                self._transfer_gates = self.custody.enter_context(ExitStack())
                for home in running:
                    self.transfers[home] = self._transfer_gates.enter_context(
                        windows_storage_transfer(home)
                    )
        self.snapshot.require_current()
        self._phase("prepared")
        return "ready"

    def retire(self, *, retirement_prefix=None):
        from branespace.app.runtime.desktop import management
        from branespace.app.runtime.desktop.files import is_locked, locked

        self._require("prepared")
        if (
            os.name == "nt"
            and self.group is not None
            and (retirement_prefix is None or set(self.transfers) != set(self.running))
        ):
            raise DesktopServiceError("removal_incomplete")
        if retirement_prefix is not None:
            from .application import windows_update_reservation
            from .application_guard import windows_retirement_prefix

            application = self.snapshot._application
            operation, digest = windows_retirement_prefix(retirement_prefix, application)
            if os.name != "nt" or (operation, digest) != (self.operation, self.digest):
                raise DesktopServiceError("removal_incomplete")
            # Bind stopped and running retirement to the same native intent.
            # The hold remains live through private task/registration cleanup.
            self.custody.enter_context(windows_update_reservation(application, operation, digest))
        self._phase("stopping")
        if self.group is not None:
            if self.group.stop(timeout_seconds=30) != "stopped":
                raise DesktopServiceError("removal_incomplete")
            observations = self.group.observations
            if (
                len(observations) != len(self.running)
                or {item.home for item in observations} != set(self.running)
                or any(
                    (item.update_id, item.selection_digest, item.state)
                    != (self.operation, self.digest, "stopped")
                    for item in observations
                )
            ):
                raise DesktopServiceError("removal_incomplete")
            if os.name == "nt":
                self._receive_windows(observations)
            else:
                from .direct_update import _receive

                for observation in observations:
                    received = self.custody.enter_context(_receive(observation))
                    received.take_over(observation)
                deadline = time.monotonic() + 30
                for consumer in self.snapshot.consumers:
                    if consumer.paths.home not in self.running:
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
            deadline = time.monotonic() + 5
            while True:
                try:
                    management.require_participant(consumer.paths, consumer.selection, settle=True)
                    break
                except DesktopServiceError as error:
                    if (
                        os.name != "nt"
                        or consumer.paths.home not in self.running
                        or str(error) != "service_stop_unverified"
                        or time.monotonic() >= deadline
                    ):
                        raise
                    # The verified supervisor has exited; Task Scheduler can
                    # briefly retain running state for its finishing wrapper.
                    time.sleep(0.1)
        self._phase("retiring")
        for consumer in self.snapshot.consumers:
            if retirement_prefix is None:
                self.snapshot.retire(consumer)
            else:
                self.snapshot.retire(consumer, retirement_prefix=retirement_prefix)
        self.snapshot.require_current()
        self._phase("completed")

    def _receive_windows(self, observations):
        from branespace.app.runtime.desktop.files import locked
        from branespace.app.runtime.web_shell.installed_endpoints import (
            _acquire_installed_runtime_lock,
        )

        from .handoff import prepare_windows_update_retirement

        consumers = {item.paths.home: item for item in self.snapshot.consumers}
        deadline = time.monotonic() + 30
        for observation in observations:
            home = observation.home
            receipt = prepare_windows_update_retirement(observation, self.transfers[home])
            self.received[home] = receipt
            self.custody.callback(receipt.close)  # Retain before acknowledgement dispatch.
            receipt.retire(deadline=deadline)  # Observe the retained native peer process.
            self.storage[home] = self.transfers[home].claim()
            self.custody.enter_context(locked(consumers[home].paths.directory / "runner.lock"))
            self.custody.enter_context(_acquire_installed_runtime_lock(home))

    def close(self):
        if not self.active:
            return
        if self.owner != (os.getpid(), threading.get_ident()):
            raise DesktopServiceError("removal_incomplete")
        try:
            if self.state in {"inspected", "preparing", "prepared"}:
                if self._transfer_gates is not None:
                    self._transfer_gates.close()  # Reopen storage admission before Core intake.
                if self.group is not None and self.group.cancel(timeout_seconds=15) != "postponed":
                    raise DesktopServiceError("removal_incomplete")
                self._phase("cancelled")
        finally:
            self.active = False
            self.custody.close()


def _windows_retirement_session(source, destination, application, operation):
    """Same-user removal behind the native peer, frame and phase checks."""
    import hashlib

    from branespace.app.runtime.desktop import windows

    from .application_guard import windows_retirement_request
    from .registrations import registered_package_consumers

    frame, reply = _windows_owner_io(source, destination)
    digest = b"0" * 64
    try:
        windows.user_sid()
        raw = frame(64 * 1024)
        digest = hashlib.sha256(raw).hexdigest().encode("ascii")
        anchor, records, prefix, selection = windows_retirement_request(raw, operation, application)
        with registered_package_consumers(anchor, application, records) as snapshot:
            participant = _PackageOwnerRetirement(anchor, snapshot, operation, selection)
            try:
                reply("inspected", digest)
                while True:
                    command, separator, binding = frame(96).partition(b"\n")
                    if not separator or binding != digest + b"\n":
                        raise DesktopServiceError("invalid_application_retirement")
                    if command == b"prepare":
                        reply(participant.prepare(), digest)
                    elif command == b"retire":
                        participant.retire(retirement_prefix=prefix)
                        terminal = "completed"
                        break
                    elif command == b"cancel" and participant.state in {"inspected", "prepared"}:
                        participant.close()
                        terminal = "cancelled"
                        break
                    else:
                        raise DesktopServiceError("invalid_application_retirement")
            finally:
                participant.close()
        reply(terminal, digest)  # Only after private resources and inventory settle.
        return 0
    except Exception:
        with suppress(OSError, DesktopServiceError):
            reply("unavailable", digest)
        return 1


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
        if len(sys.argv) > 1
        and sys.argv[1]
        in {"--package-owner-prepare", "--package-owner-retire", "--package-owner-repair"}
        else _package_owner_retirement_main()
    )
