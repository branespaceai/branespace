"""Closed recovery coordinates shared by Windows and POSIX update owners."""

import copy
import unittest
from dataclasses import replace
from pathlib import Path
from uuid import uuid4

from branespace.app.runtime.custody.registration_update import RegistrationUpdatePlan
from branespace.app.runtime.desktop.files import DesktopServiceError
from branespace.app.runtime.desktop.selection import DesktopSelection
from branespace.app.runtime.web_shell.processes import WebShellLaunchSpec
from branespace.bootstrap.storage.binding import CoreStorageBinding
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable


class RecoveryCoordinatesTests(unittest.TestCase):
    def setUp(self):
        root = Path.cwd() / "inert-recovery-coordinates"
        self.before = DesktopSelection(
            WebShellLaunchSpec(
                compatibility_record_path=root / "compatibility.json",
                expected_compatibility_record_sha256="sha256:" + "a" * 64,
                compatibility_lock_path=root / "lock.json",
                shell_archive_path=root / "shell.tar.gz",
                core_wheel_path=root / "core.whl",
                integration_contract_path=root / "contract.md",
                app_home=root / "home",
            ),
            str(uuid4()),
            root / "python.exe",
        )
        self.after = replace(
            self.before,
            spec=replace(
                self.before.spec, expected_compatibility_record_sha256="sha256:" + "b" * 64
            ),
        )
        self.binding = CoreStorageBinding(
            provider_id="storage.sqlite",
            profile="personal",
            contract_id="core.storage.v1",
            artifact_digest="c" * 64,
            initial_artifact_digest="c" * 64,
            destination="instance.sqlite3",
            store_id=str(uuid4()),
            history_id=str(uuid4()),
            initialization_id=str(uuid4()),
        )
        self.admitted = replace(self.binding, artifact_digest="d" * 64, selection_revision=2)
        self.plan = RegistrationUpdatePlan(
            str(uuid4()), self.before, self.after, self.binding, self.admitted, False
        )
        self.entry = self.plan.recovery_record(migration_digest="e" * 64)

    def recover(self, entry=..., **overrides):
        arguments = dict(
            selected=self.after,
            replacement=self.after,
            binding=self.admitted,
            update_id=self.plan.update_id,
        )
        arguments.update(overrides)
        return RegistrationUpdatePlan.from_recovery(
            self.entry if entry is ... else entry, **arguments
        )

    def test_reconstructs_both_sides_without_inventing_paths_or_storage_identity(self):
        for running in (False, True):
            for binding in (self.binding, self.admitted):
                plan = replace(self.plan, storage_after=binding, was_running=running)
                entry = plan.recovery_record(
                    migration_digest="e" * 64 if binding != self.binding else None
                )
                for selected in (plan.before, plan.after):
                    for current in (plan.storage_before, plan.storage_after):
                        with self.subTest(
                            running=running,
                            revision=current.selection_revision,
                            selected=selected == self.after,
                        ):
                            self.assertEqual(
                                self.recover(entry, selected=selected, binding=current), plan
                            )

    def test_same_release_reinstallation_keeps_exact_original_evidence(self):
        plan = replace(self.plan, after=self.before, storage_after=self.binding)
        self.assertEqual(
            self.recover(
                plan.recovery_record(),
                selected=self.before,
                replacement=self.before,
                binding=self.binding,
            ),
            plan,
        )

    def test_unrelated_current_release_or_binding_is_not_treated_as_either_side(self):
        unrelated = replace(
            self.after,
            spec=replace(
                self.after.spec, expected_compatibility_record_sha256="sha256:" + "f" * 64
            ),
        )
        for overrides in (
            {"selected": unrelated},
            {"binding": replace(self.admitted, selection_revision=3)},
            {"binding": replace(self.admitted, artifact_digest="f" * 64)},
        ):
            with self.subTest(overrides=tuple(overrides)), self.assertRaises(DesktopServiceError):
                self.recover(**overrides)

    def test_recovery_cannot_retarget_home_interpreter_or_installation(self):
        for changed in (
            replace(
                self.after,
                spec=replace(self.after.spec, app_home=self.after.spec.app_home / "other"),
            ),
            replace(self.after, interpreter=self.after.interpreter.with_name("other.exe")),
            replace(self.after, installation_id=str(uuid4())),
        ):
            with self.subTest(selected=changed), self.assertRaises(DesktopServiceError):
                self.recover(selected=changed, replacement=changed)

    def test_recovery_cannot_select_a_different_database_or_history(self):
        for change in (
            {"provider_id": "storage.oracle"},
            {"destination": "other.sqlite3"},
            {"store_id": str(uuid4())},
            {"history_id": str(uuid4())},
            {"initialization_id": str(uuid4())},
            {"destination_digest": "f" * 64},
        ):
            with self.subTest(change=tuple(change)), self.assertRaises(DesktopServiceError):
                self.recover(binding=replace(self.admitted, **change))

    def test_request_and_candidate_must_match_the_original_evidence(self):
        for overrides in (
            {"update_id": str(uuid4())},
            {"replacement": self.before},
            {
                "replacement": replace(
                    self.after,
                    spec=replace(
                        self.after.spec, expected_compatibility_record_sha256="sha256:" + "f" * 64
                    ),
                )
            },
        ):
            with self.subTest(overrides=tuple(overrides)), self.assertRaises(DesktopServiceError):
                self.recover(**overrides)

    def test_changed_valid_coordinates_do_not_reconstruct_a_different_plan(self):
        for key, value in (
            ("before_release", "sha256:" + "f" * 64),
            ("before_artifact", "f" * 64),
            ("after_artifact", "f" * 64),
            ("before_revision", 2),
        ):
            with (
                self.subTest(key=key),
                self.assertRaises((DesktopServiceError, CoreStorageUnavailable)),
            ):
                self.recover({**self.entry, key: value})
        for key, value in (
            ("update_id", str(uuid4())),
            ("after_sha256", "f" * 64),
            ("extra", "ignored"),
        ):
            entry = copy.deepcopy(self.entry)
            entry["evidence"][key] = value
            with self.subTest(evidence=key), self.assertRaises(DesktopServiceError):
                self.recover(entry)

    def test_malformed_or_extended_record_is_rejected_before_reconstruction(self):
        invalid = [None, [], {}, {**self.entry, "path": "/another/home"}]
        invalid.extend(
            {**self.entry, key: value}
            for key, value in (
                ("before_revision", True),
                ("before_revision", 0),
                ("before_revision", 2**63),
                ("before_artifact", []),
                ("after_artifact", "not-a-digest"),
                ("before_release", "a" * 64),
                ("migration_digest", False),
                ("migration_digest", "e" * 63),
                ("evidence", []),
            )
        )
        for value in (0, 1, "false", None):
            invalid.append(
                {**self.entry, "evidence": {**self.entry["evidence"], "was_running": value}}
            )
        for entry in invalid:
            with self.subTest(entry=entry), self.assertRaises(DesktopServiceError):
                self.recover(entry=entry)
