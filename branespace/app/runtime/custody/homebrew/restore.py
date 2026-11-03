"""Return to the retained old release only after every old database is proved ready.

This is explicit native recovery authority, never an old cask postflight. The
first replacement binding remains recorded; restoration neither rolls back a
database nor relaxes that binding for another automatic installer attempt.
"""

from branespace.app.runtime.custody.direct_update import _candidate_for_target, _replacement
from branespace.app.runtime.custody.registration_update import RegistrationUpdatePlan
from branespace.app.runtime.desktop import application
from branespace.app.runtime.desktop.files import (
    DesktopServiceError,
    json_bytes,
    read_json,
    registration_locked,
    write_bytes,
)
from branespace.app.runtime.storage.selection import selected_core_binding
from branespace.bootstrap.storage.maintenance import capture_settled_binding

from .attach import Attach


class PriorPlans:
    def __init__(self, checkpoint, consumers):
        self.checkpoint = checkpoint
        self.plans = tuple(
            RegistrationUpdatePlan(
                checkpoint.operation,
                item.selection,
                item.selection,
                item.storage,
                item.storage,
                item.was_running,
            )
            for item in consumers
        )

    def backup(self):
        self.require_admitted()  # No migration or new backup is requested.

    def admit(self):
        self.require_admitted()
        if self.checkpoint.state()["phase"] == "restoring":
            self.checkpoint.advance("restoring", "admitted")

    def require_admitted(self):
        for plan in self.plans:
            home = plan.before.spec.app_home
            if (
                capture_settled_binding(home) != plan.storage_before
                or selected_core_binding(home) != plan.storage_before
            ):
                raise DesktopServiceError("storage_selection_changed")


class RestoreOld(Attach):
    def prepare(self):
        checkpoint = self.checkpoint
        self.custody.enter_context(registration_locked(checkpoint.anchor.directory.parent))
        if self.request.candidate != self.request.previous:
            raise DesktopServiceError("replacement_changed")
        state = checkpoint.state()
        if state["phase"] == "detached":
            checkpoint.bind(self.request.previous)
            state = checkpoint.state()
        phase = state["phase"]
        record = {
            "schema": "branespace.homebrew_prior_release.v1",
            "operation": checkpoint.operation,
            "candidate_sha256": state["candidate_sha256"],
            "previous_sha256": self.request.previous,
        }
        marker = checkpoint.path / "restore-previous.json"
        try:
            retained = read_json(marker)
        except FileNotFoundError:
            if phase not in {"preparing", "prepared"}:
                raise DesktopServiceError("homebrew_repair_required") from None
        else:
            if retained != record or phase not in {
                "preparing",
                "prepared",
                "restoring",
                "admitted",
                "selected",
                "restarting",
                "completed",
            }:
                raise DesktopServiceError("homebrew_repair_required")
        if phase not in {"restarting", "completed"}:
            checkpoint.require_fences()
        spec = application.app_spec(self.worker / "Contents/Resources", checkpoint.anchor.home)
        _candidate_for_target(checkpoint.anchor, spec, self.request.target)
        if any(
            _replacement(item.selection, spec, self.request.target) != item.selection
            for item in self.consumers
        ):
            raise DesktopServiceError("replacement_changed")
        self.retain_runtimes(phase)
        self.plans = PriorPlans(checkpoint, self.consumers)
        # This read-only canonical admission check is made with OLD code, under
        # runtime exclusion. New-schema or uncertain admission fails here.
        self.plans.require_admitted()
        if phase in {"preparing", "prepared"}:
            write_bytes(marker, json_bytes(record))
            checkpoint.advance(phase, "restoring")
        self.candidate_binding = checkpoint.state()["candidate_sha256"]
        return "ready"
