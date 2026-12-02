"""Forget only a completed uninstall's startup handoff, never its instance data."""

from contextlib import ExitStack

from branespace.app.runtime.desktop import management
from branespace.app.runtime.desktop.files import (
    DesktopServiceError,
    locked,
    registration_locked,
)
from branespace.app.runtime.web_shell.installed_endpoints import _acquire_installed_runtime_lock
from branespace.bootstrap.storage.maintenance import capture_settled_binding
from branespace.bootstrap.storage.runtime import personal_storage_maintenance


class DetachedProof:
    def __init__(self, request):
        self.checkpoint = request.checkpoint()
        self.custody = ExitStack()

    def prepare(self):
        checkpoint = self.checkpoint
        self.custody.enter_context(registration_locked(checkpoint.anchor.directory.parent))
        for saved in checkpoint.consumers():
            paths = saved.paths
            self.custody.enter_context(locked(paths.directory / "operator.lock"))
            self.custody.enter_context(locked(paths.directory / "runner.lock"))
            self.custody.enter_context(_acquire_installed_runtime_lock(paths.home))
            self.custody.enter_context(
                personal_storage_maintenance(paths.home, require_existing=True)
            )
            if (
                capture_settled_binding(paths.home) != saved.storage
                or management.manager(paths).registered()
            ):
                raise DesktopServiceError("homebrew_repair_required")
            for path in (paths.selection, paths.plist, paths.update_only):
                try:
                    path.lstat()
                except FileNotFoundError:
                    continue
                raise DesktopServiceError("registration_changed")
        return "ready"

    def retire(self):
        raise NotImplementedError

    def close(self):
        self.custody.close()


class Discard(DetachedProof):
    def prepare(self):
        result = super().prepare()
        state = self.checkpoint.state()
        if state["candidate_sha256"] is not None or state["phase"] not in {"detached", "cancelled"}:
            raise DesktopServiceError("homebrew_repair_required")
        if state["phase"] == "detached":
            self.checkpoint.require_fences()
        return result

    def retire(self):
        if self.checkpoint.state()["phase"] == "detached":
            self.checkpoint.require_fences()
            self.checkpoint.advance("detached", "cancelled")
        self.checkpoint.release_fences()


class VerifyDetached(DetachedProof):
    """Read back complete retirement after a lost acknowledgement; never stop work."""

    def prepare(self):
        result = super().prepare()
        state = self.checkpoint.state()
        if state["candidate_sha256"] is not None or state["phase"] not in {"detaching", "detached"}:
            raise DesktopServiceError("homebrew_repair_required")
        return result

    def retire(self):
        self.checkpoint.fence()
        if self.checkpoint.state()["phase"] == "detaching":
            self.checkpoint.advance("detaching", "detached")
