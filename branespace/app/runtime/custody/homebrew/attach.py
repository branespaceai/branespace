"""Ordinary-account restoration after native file replacement, with explicit repair."""

from contextlib import ExitStack

from branespace.app.runtime.custody.direct_update import _candidate_for_target
from branespace.app.runtime.custody.registrations import SharedPackageRegistration
from branespace.app.runtime.desktop import application, bundles, launchd, management, runner
from branespace.app.runtime.desktop.files import (
    DesktopServiceError,
    locked,
    read_bytes,
    registration_locked,
    write_bytes,
)
from branespace.app.runtime.desktop.selection import (
    load,
    require_no_login_definition,
    save,
    update_only,
    workspace_definition,
)
from branespace.app.runtime.web_shell.installed_endpoints import _acquire_installed_runtime_lock
from branespace.bootstrap.storage.runtime import (
    personal_storage_maintenance,
    personal_storage_runtime,
)

from .storage import StoragePlans


def _publish_definition(saved, selected):
    paths = saved.paths
    if saved.update_only:
        require_no_login_definition(paths, selected)
        write_bytes(paths.update_only, workspace_definition(paths, selected))
        return
    if update_only(paths, selected):
        raise DesktopServiceError("registration_changed")
    try:
        raw = read_bytes(paths.plist)
    except FileNotFoundError:
        management.manager(paths).publish(selected)
    else:
        if raw != launchd.definition(paths, selected):
            raise DesktopServiceError("registration_changed")


def _require_restored_definition(saved, selected):
    if update_only(saved.paths, selected) != saved.update_only:
        raise DesktopServiceError("registration_changed")
    management.require_participant(saved.paths, selected)


class Attach:
    def __init__(self, request, worker):
        self.request, self.worker = request, worker
        self.checkpoint = request.checkpoint()
        self.consumers = self.checkpoint.consumers()
        self.custody, self.runtime = ExitStack(), ExitStack()
        self.custody.enter_context(self.runtime)
        self.plans = None
        self.candidate_binding = None

    def prepare(self):
        checkpoint = self.checkpoint
        self.custody.enter_context(registration_locked(checkpoint.anchor.directory.parent))
        phase = checkpoint.state()["phase"]
        if phase == "detached":
            checkpoint.bind(self.request.candidate)
            phase = "preparing"
        elif (
            self.request.mode != "repair"
            or checkpoint.state()["candidate_sha256"] != self.request.candidate
            or phase
            not in {
                "preparing",
                "prepared",
                "admitting",
                "admitted",
                "selected",
                "restarting",
                "completed",
            }
        ):
            raise DesktopServiceError("homebrew_repair_required")
        if phase not in {"restarting", "completed"}:
            checkpoint.require_fences()
        spec = application.app_spec(self.worker / "Contents/Resources", checkpoint.anchor.home)
        _candidate_for_target(checkpoint.anchor, spec, self.request.target)
        storage = self.retain_runtimes(phase)
        self.plans = StoragePlans(
            checkpoint,
            self.consumers,
            spec,
            self.request.target,
            storage,
            repair=self.request.mode == "repair",
        )
        self.candidate_binding = checkpoint.state()["candidate_sha256"]
        return "ready"

    def retain_runtimes(self, phase):
        storage = {}
        for saved in self.consumers:
            paths = saved.paths
            self.custody.enter_context(locked(paths.directory / "operator.lock"))
            active = management._runner_active(paths)
            if active:
                if phase not in {"restarting", "completed"} or not saved.was_running:
                    raise DesktopServiceError("service_stop_unverified")
                self.runtime.enter_context(
                    personal_storage_runtime(paths.home, require_existing=True)
                )
            else:
                self.runtime.enter_context(locked(paths.directory / "runner.lock"))
                self.runtime.enter_context(_acquire_installed_runtime_lock(paths.home))
                storage[paths.home] = self.runtime.enter_context(
                    personal_storage_maintenance(paths.home, require_existing=True)
                )
                if management.manager(paths).registered() and (
                    saved.update_only or phase not in {"restarting", "completed"}
                ):
                    raise DesktopServiceError("service_stop_unverified")
            if saved.update_only:
                require_no_login_definition(paths, saved.selection)
            if phase in {"preparing", "prepared", "admitting"}:
                for path in (paths.selection, paths.plist, paths.update_only):
                    try:
                        path.lstat()
                    except FileNotFoundError:
                        pass
                    else:
                        raise DesktopServiceError("registration_changed")
        return storage

    def stopped(self):
        if self.plans is None:
            raise DesktopServiceError("homebrew_repair_required")
        return "stopped"

    def backup(self):
        self.plans.backup()
        return "backed_up"

    def _installed(self):
        if (
            self.checkpoint.consumers() != self.consumers
            or self.checkpoint.state()["candidate_sha256"] != self.candidate_binding
        ):
            raise DesktopServiceError("registration_changed")
        if self.checkpoint.state()["phase"] not in {"restarting", "completed"}:
            self.checkpoint.require_fences()
        if bundles.shared_fingerprint(self.request.target) != self.request.candidate:
            raise DesktopServiceError("replacement_changed")

    def publish(self):
        self._installed()
        self.plans.admit()
        phase = self.checkpoint.state()["phase"]
        for saved, plan in zip(self.consumers, self.plans.plans, strict=True):
            paths, selected = saved.paths, plan.after
            if phase == "admitted":
                # A lost acknowledgement may leave an exact file. Neither a
                # foreign selection nor a different native definition is replaced.
                try:
                    previous = load(paths)
                except FileNotFoundError:
                    save(paths, selected)
                else:
                    if previous != selected:
                        raise DesktopServiceError("registration_changed")
                _publish_definition(saved, selected)
                runner.record(paths, "stopped", attempts=[])
            if load(paths) != selected:
                raise DesktopServiceError("registration_changed")
            _require_restored_definition(saved, selected)
        if phase == "admitted":
            self.checkpoint.advance("admitted", "selected")
        return "selected"

    def finish(self):
        self._installed()
        marker = self.request.target.parent / (
            "." + self.request.target.name + ".branespace-update-pending"
        )
        try:
            marker.lstat()
        except FileNotFoundError:
            pass
        else:
            raise DesktopServiceError("application_guard_unconfirmed")
        self.plans.require_admitted()
        for saved, plan in zip(self.consumers, self.plans.plans, strict=True):
            if load(saved.paths) != plan.after:
                raise DesktopServiceError("registration_changed")
            _require_restored_definition(saved, plan.after)
            shared = SharedPackageRegistration.for_selection(saved.paths, plan.after)
            if shared is None:
                raise DesktopServiceError("package_registration_unavailable")
            if self.checkpoint.state()["phase"] == "selected":
                shared.prepare()
                shared.activate()
            shared.require_active()
        if self.checkpoint.state()["phase"] == "selected":
            self.checkpoint.advance("selected", "restarting")
        self.runtime.close()
        self.checkpoint.release_fences()
        for saved in self.consumers:
            if saved.was_running:
                if not management._runner_active(saved.paths):
                    runner.record(saved.paths, "stopped", attempts=[])
                    management.manager(saved.paths).start()
                management._wait_ready(saved.paths)
        if self.checkpoint.state()["phase"] == "restarting":
            self.checkpoint.advance("restarting", "completed")
        return "completed"

    def close(self):
        self.custody.close()
