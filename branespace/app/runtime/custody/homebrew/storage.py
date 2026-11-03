"""Homebrew plan persistence; all database behavior remains with storage custody."""

from dataclasses import replace

from branespace.app.runtime.custody.direct_update import _replacement
from branespace.app.runtime.custody.personal_backup import (
    capture_update_backups,
    recover_update_backups,
    stage_update_backups,
    update_backup_arguments,
    verify_update_backups,
)
from branespace.app.runtime.custody.registration_update import RegistrationUpdatePlan
from branespace.app.runtime.custody.storage import (
    admit_selected_core_update,
    inspect_selected_core_update_under_maintenance,
    resume_selected_core_update,
)
from branespace.app.runtime.desktop.files import (
    DesktopServiceError,
    json_bytes,
    read_json,
    write_bytes,
)
from branespace.app.runtime.storage.selection import _binding_descriptor, selected_core_binding
from branespace.bootstrap.storage.maintenance import (
    CoreStorageMaintenance,
    capture_maintenance_state,
)


class StoragePlans:
    def __init__(self, checkpoint, consumers, spec, target, storage, *, repair):
        self.checkpoint, self.consumers, self.storage = checkpoint, consumers, storage
        self.repair = repair
        self.plans, self.scopes, self.intents = [], [], []
        phase = checkpoint.state()["phase"]
        for saved in consumers:
            home = saved.paths.home
            binding, pending = capture_maintenance_state(home)
            after = _replacement(saved.selection, spec, target)
            path = checkpoint.path / (saved.paths.label + "-plan.json")
            try:
                entry = read_json(path)
            except FileNotFoundError:
                if (
                    phase != "preparing"
                    or binding != saved.storage
                    or (pending is not None and pending.after != binding)
                ):
                    raise DesktopServiceError("homebrew_repair_required") from None
                artifact = _binding_descriptor(binding, home, fresh=True).artifact_digest
                admitted = (
                    binding
                    if artifact == binding.artifact_digest
                    else replace(
                        binding,
                        artifact_digest=artifact,
                        selection_revision=binding.selection_revision + 1,
                    )
                )
                plan = RegistrationUpdatePlan(
                    checkpoint.operation,
                    saved.selection,
                    after,
                    binding,
                    admitted,
                    saved.was_running,
                )
                scope = self._scope(plan)
                entry = plan.recovery_record(
                    migration_digest=None if scope is None else scope.intent.migration_digest
                )
                write_bytes(path, json_bytes(entry))
            plan = RegistrationUpdatePlan.from_recovery(
                entry,
                selected=saved.selection,
                replacement=after,
                binding=binding,
                update_id=checkpoint.operation,
            )
            if plan.storage_before != saved.storage or plan.was_running != saved.was_running:
                raise DesktopServiceError("registration_changed")
            intent = (
                None
                if plan.storage_before == plan.storage_after
                else CoreStorageMaintenance(
                    plan.storage_before, plan.storage_after, entry["migration_digest"]
                )
            )
            if pending is not None and pending.after != binding and pending != intent:
                raise DesktopServiceError("storage_selection_changed")
            scope = None
            if phase in {"preparing", "prepared"}:
                if binding != plan.storage_before:
                    raise DesktopServiceError("storage_selection_changed")
                scope = self._scope(plan)
                if (None if scope is None else scope.intent) != intent:
                    raise DesktopServiceError("storage_selection_changed")
            backup = checkpoint.path / ("backup-" + plan.before.installation_id + ".json")
            if not backup.exists():
                if phase != "preparing":
                    raise DesktopServiceError("update_storage_recovery_required")
                stage_update_backups(checkpoint.path, (plan,), (scope,))
            self.plans.append(plan)
            self.scopes.append(scope)
            self.intents.append(intent)

    def _scope(self, plan):
        home = plan.before.spec.app_home
        if plan.storage_before == plan.storage_after:
            if selected_core_binding(home) != plan.storage_after:
                raise DesktopServiceError("storage_selection_changed")
            return None
        result = inspect_selected_core_update_under_maintenance(
            home, before=plan.storage_before, after=plan.storage_after, custody=self.storage[home]
        )
        result.storage.require_compatible_forward()
        return result

    def backup(self):
        phase = self.checkpoint.state()["phase"]
        if phase == "preparing":
            operation = recover_update_backups if self.repair else capture_update_backups
            operation(self.checkpoint.path, self.consumers, self.plans, self.scopes, self.storage)
            self.checkpoint.advance("preparing", "prepared")
        elif phase == "prepared":
            verify_update_backups(self.checkpoint.path, self.plans, self.scopes, self.storage)

    def admit(self):
        phase = self.checkpoint.state()["phase"]
        if phase not in {"prepared", "admitting"}:
            self.require_admitted()
            return
        if phase == "prepared":
            self.checkpoint.advance("prepared", "admitting")
        elif not self.repair:
            raise DesktopServiceError("homebrew_repair_required")
        for plan, intent in zip(self.plans, self.intents, strict=True):
            home = plan.before.spec.app_home
            binding, pending = capture_maintenance_state(home)
            if binding == plan.storage_after:
                if selected_core_binding(home) != binding:
                    raise DesktopServiceError("storage_selection_changed")
                continue
            if binding != plan.storage_before or intent is None:
                raise DesktopServiceError("storage_selection_changed")
            if pending == intent:
                if not self.repair:
                    raise DesktopServiceError("homebrew_repair_required")
                resume_selected_core_update(
                    home,
                    custody=self.storage[home],
                    expected=intent,
                    **update_backup_arguments(self.checkpoint.path, plan, publication=intent),
                )
            else:
                # No admission intent exists. Reinspect the exact old schema; a
                # half-applied migration cannot be mistaken for unstarted work.
                scope = self._scope(plan)
                if scope.intent != intent:
                    raise DesktopServiceError("storage_selection_changed")
                admit_selected_core_update(
                    home,
                    custody=self.storage[home],
                    expected=scope,
                    **update_backup_arguments(self.checkpoint.path, plan, scope=scope),
                )
        self.require_admitted()
        self.checkpoint.advance("admitting", "admitted")

    def require_admitted(self):
        for plan in self.plans:
            if selected_core_binding(plan.after.spec.app_home) != plan.storage_after:
                raise DesktopServiceError("storage_selection_changed")
