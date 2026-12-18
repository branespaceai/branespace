"""Retained same-user coordination around native package-file replacement.

These fixtures use real SQLite and OS custody. Portable release admission,
Linux's loaded-unit readback and macOS's disposable account-home lookup are
substituted. The root driver stands in for the owning installer; no APT, DNF,
Homebrew or live OS-managed service integration is claimed.
"""

import hashlib
import json
import os
import shutil
import subprocess
import sys
import time
import unittest
from contextlib import ExitStack
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

from . import test_candidate_preflight as native_candidate
from .test_package_completion import PackageCompletionFixture


def coordinated_owner(application_root, scenario):
    from branespace.app.runtime.custody import direct_update, registration_update, registrations
    from branespace.app.runtime.custody.application_guard import ApplicationUpdateIntent
    from branespace.app.runtime.desktop import application, bundles, runner, systemd
    from branespace.app.runtime.desktop.files import (
        DesktopServiceError,
        locked,
        read_json,
        write_bytes,
    )
    from branespace.app.runtime.desktop.selection import DesktopSelection, ServicePaths, load, save
    from branespace.app.runtime.storage import selection as storage_selection
    from branespace.app.runtime.storage.selection import initialize_selected_core
    from branespace.app.runtime.web_shell.control import WebShellControlError
    from branespace.app.runtime.web_shell.installed_endpoints import _acquire_installed_runtime_lock
    from branespace.app.runtime.web_shell.processes import WebShellLaunchError, WebShellLaunchSpec
    from branespace.bootstrap.home.installed_runtime import (
        InstalledRuntimeMetadata,
        load_installed_runtime_metadata,
        persist_installed_runtime_metadata,
    )
    from branespace.bootstrap.storage.maintenance import capture_settled_binding
    from branespace.bootstrap.storage.runtime import personal_storage_maintenance
    from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable

    assert os.getuid() == os.geteuid() == 65534
    root = Path("/nonexistent") / ("coordinated-instance-" + application_root.parent.name)
    root.mkdir(mode=0o700)
    account = root / "account"
    account.mkdir(mode=0o700)
    paths, before, metadata, states, bindings, records = [], [], [], [], [], []
    count = 2 if scenario in {"multiple", "admission"} else 1
    for index in range(count):
        home = root / ("home-" + str(index))
        if scenario == "admission" and index == 1:
            # Model the prior code artifact only. Real initialization writes its
            # canonical SQLite admission; later checks/admission use actual code.
            storage_selection.admitted_provider.cache_clear()
            try:
                with patch.object(storage_selection, "_artifact_digest", return_value="a" * 64):
                    initialize_selected_core(home)
            finally:
                storage_selection.admitted_provider.cache_clear()
        else:
            initialize_selected_core(home)
        paths.append(ServicePaths(home, account, "linux"))
        paths[-1].prepare()
        metadata.append(
            persist_installed_runtime_metadata(
                home,
                InstalledRuntimeMetadata.create(
                    shell_port=49152 + index
                ).mark_initial_pairing_issued(),
            )
        )
        before.append(
            DesktopSelection(
                WebShellLaunchSpec(
                    **{
                        key: application_root / "release" / name
                        for key, name in application.RELEASE_FILES.items()
                    },
                    expected_compatibility_record_sha256="sha256:" + "a" * 64,
                    plugin_source_roots=(application_root / "plugins",),
                    app_home=home,
                ),
                metadata[-1].installation_id,
                application_root / "runtime/bin/python3.14",
            )
        )
        save(paths[-1], before[-1])
        write_bytes(paths[-1].unit, systemd.definition(paths[-1], before[-1]))
        runner.record(paths[-1], "needs_attention", attempts=[1.0], reason="recovery_limit")
        states.append(paths[-1].state.read_bytes())
        bindings.append(capture_settled_binding(home))
        shared = registrations.SharedPackageRegistration.for_selection(paths[-1], before[-1])
        shared.prepare()
        shared.activate()
        records.append(shared._record("active").decode())
    print(json.dumps({"records": records}), flush=True)
    request = json.loads(sys.stdin.readline())
    value = request["intent"]
    value.pop("schema")
    value["application"] = Path(value["application"])
    intent = ApplicationUpdateIntent(**value)
    public = tuple(raw.encode() for raw in request["records"])
    candidate = application_root.parent / "candidate"
    spec = replace(
        before[0].spec,
        **{key: candidate / "release" / name for key, name in application.RELEASE_FILES.items()},
        expected_compatibility_record_sha256="sha256:" + "b" * 64,
        plugin_source_roots=(candidate / "plugins",),
    )

    def reject(operation, reason=None):
        try:
            operation()
        except (
            DesktopServiceError,
            WebShellControlError,
            WebShellLaunchError,
            CoreStorageUnavailable,
        ) as error:
            assert reason is None or str(error) == reason, str(error)
        else:
            raise AssertionError("Operation unexpectedly succeeded")

    with (
        ExitStack() as stack,
        patch.object(application, "app_spec", return_value=spec),
        patch.object(direct_update, "verify_web_shell_release"),
        patch.object(registration_update, "verify_web_shell_release"),
        patch.object(
            systemd.SystemdUserService,
            "_state",
            autospec=True,
            side_effect=lambda service: {
                "LoadState": "loaded",
                "FragmentPath": str(service.paths.unit),
                "DropInPaths": "",
                "NeedDaemonReload": "no",
            },
        ),
        patch.object(runner, "start_web_shell", side_effect=AssertionError("Unexpected startup")),
    ):
        if scenario == "unsafe-candidate":
            reject(lambda: bundles.shared_fingerprint(candidate), "invalid_app_bundle")
            reject(
                lambda: stack.enter_context(
                    direct_update.package_owner_update(paths[0], spec, intent, public)
                )
            )
            assert all(load(path) == selected for path, selected in zip(paths, before, strict=True))
            print("rejected", flush=True)
            return
        with direct_update.package_owner_update(paths[0], spec, intent, public) as participant:
            evidence = read_json(participant.attempt / "intent.json")
            assert evidence["application"] == intent.payload()
            assert len(evidence["registrations"]) == count
            assert bundles.shared_fingerprint(application_root) == intent.previous_sha256
            reject(lambda: bundles.fingerprint(application_root), "unsafe_service_path")
            for operation in (participant.stop, participant.publish, participant.finish):
                reject(operation, "update_incomplete")
            if scenario == "busy-runtime":
                with _acquire_installed_runtime_lock(paths[0].home):
                    reject(participant.prepare)
                assert participant.cancel() == "postponed"
                print("cancelled", flush=True)
                return
            assert participant.prepare() == "ready"
            reject(participant.prepare, "update_incomplete")
            for path in paths:
                reject(
                    lambda path=path: stack.enter_context(locked(path.directory / "runner.lock")),
                    "service_busy",
                )
                reject(
                    lambda path=path: stack.enter_context(
                        _acquire_installed_runtime_lock(path.home)
                    )
                )
                reject(
                    lambda path=path: stack.enter_context(
                        personal_storage_maintenance(path.home, require_existing=True)
                    )
                )
            if scenario == "cancel":
                assert participant.cancel() == "postponed"
                reject(participant.stop, "update_incomplete")
                print("cancelled", flush=True)
                return
            if scenario == "changed-candidate":
                print("prepared", flush=True)
                assert sys.stdin.readline() == "stop\n"
                reject(participant.stop, "replacement_changed")
                assert participant.cancel() == "postponed"
                print("cancelled", flush=True)
                return
            assert participant.stop() == "stopped"
            reject(participant.stop, "update_incomplete")
            reject(participant.cancel, "update_incomplete")
            reject(participant.publish, "update_incomplete")
            assert participant.backup() == "backed_up"
            reject(participant.backup, "update_incomplete")
            print("locked", flush=True)
            assert sys.stdin.readline() == "publish\n"
            assert participant.publish() == "selected"
            reject(participant.publish, "update_incomplete")
            assert all(registration_update.registration_update_pending(path) for path in paths)
            print("selected", flush=True)
            assert sys.stdin.readline() == "finish\n"
            if scenario == "pending":
                reject(participant.finish)
                assert participant.state == "selected"
                print("held", flush=True)
                return
            if scenario == "lost-publication":
                native_request = registrations.SharedPackageRegistration._request
                changes = []

                def lose_reply(client, *args, **kwargs):
                    result = native_request(client, *args, **kwargs)
                    if args[0] == "change":
                        changes.append(args)
                        raise DesktopServiceError("service_operation_unverified")
                    return result

                with patch.object(registrations.SharedPackageRegistration, "_request", lose_reply):
                    reject(participant.finish, "service_operation_unverified")
                    reject(participant.finish, "update_incomplete")
                assert len(changes) == 1
                assert participant.state == "completing"
                assert read_json(participant.attempt / "state.json")["phase"] == "completing"
                assert all(registration_update.registration_update_pending(path) for path in paths)
                print("held", flush=True)
                return
            assert participant.finish() == {
                "state": "updated",
                "update_id": intent.update_id,
                "instances": count,
                "restarted_instances": 0,
            }
            reject(participant.finish, "update_incomplete")
            assert read_json(participant.attempt / "state.json")["phase"] == "completed"
            for index, path in enumerate(paths):
                assert path.state.read_bytes() == states[index]
                assert load_installed_runtime_metadata(path.home) == metadata[index]
                current_binding = capture_settled_binding(path.home)
                if scenario == "admission" and index == 1:
                    from contextlib import closing

                    from branespace.data_layer.sqlite.database.manager import (
                        connect_readonly_database,
                        database_path,
                    )

                    assert current_binding.identity == bindings[index].identity
                    assert (
                        current_binding.selection_revision == bindings[index].selection_revision + 1
                    )
                    assert current_binding.artifact_digest != bindings[index].artifact_digest
                    with closing(connect_readonly_database(database_path(path.home))) as database:
                        assert (
                            database.execute(
                                "SELECT count(*) FROM events WHERE event_type='kernel.storage.provider_admitted.v1'"
                            ).fetchone()[0]
                            == 1
                        )
                else:
                    assert current_binding == bindings[index]
                assert not registration_update.registration_update_pending(path)
                assert load(path).spec.expected_compatibility_record_sha256 == "sha256:" + "b" * 64
            print("completed", flush=True)
        # The context releases every stopped runtime, runner and database gate.
        for path in paths:
            with (
                locked(path.directory / "runner.lock"),
                _acquire_installed_runtime_lock(path.home),
                personal_storage_maintenance(path.home, require_existing=True),
            ):
                pass


class PackageOwnerUpdateTests(PackageCompletionFixture):
    owner_module = "tests.system.package_lifecycle.test_package_update"
    owner_function = "coordinated_owner"

    def setUp(self):
        super().setUp()
        self.addCleanup(
            shutil.rmtree, Path("/nonexistent") / ("coordinated-instance-" + self.root.name), True
        )

    def test_stopped_instance_is_coordinated_through_native_replacement_and_completion(self):
        self.run_completion()

    def test_two_instances_keep_private_custody_and_prior_attention(self):
        self.run_completion("multiple", owner="dnf")

    def test_selected_database_admission_is_part_of_the_same_retained_update(self):
        self.run_completion("admission")

    def test_incomplete_root_file_hold_keeps_every_private_update_selected(self):
        self.run_completion("pending")

    def test_uncertain_publication_keeps_durable_coordinates_without_mutation_retry(self):
        self.run_completion("lost-publication", expected="held")

    def cancellation(self, scenario):
        child, _intent, _owned, _foreign = self.begin_owner(scenario)
        if scenario == "changed-candidate":
            self.assertEqual(self.line(child), "prepared")
            (self.candidate / "version").write_text("changed")
            self.send(child, "stop")
        self.assertEqual(self.line(child), "cancelled")
        stdout, stderr = child.communicate(timeout=5)
        self.assertEqual((child.returncode, stdout, stderr), (0, b"", b""), stderr.decode())
        self.assertEqual((self.application / "version").read_text(), "old")
        self.assertFalse(self.pending.exists())

    def test_cancelling_preparation_never_replaces_or_starts_a_stopped_instance(self):
        self.cancellation("cancel")

    def test_busy_runtime_postpones_before_file_replacement(self):
        self.cancellation("busy-runtime")

    def test_changed_candidate_after_preparation_is_rejected_before_shutdown(self):
        self.cancellation("changed-candidate")

    def test_candidate_tree_must_remain_entirely_root_owned(self):
        child, _intent, _owned, _foreign = self.begin_owner(
            "unsafe-candidate",
            before_send=lambda: os.chown(self.candidate / "version", 65534, 65534),
        )
        self.assertEqual(self.line(child), "rejected")
        stdout, stderr = child.communicate(timeout=5)
        self.assertEqual((child.returncode, stdout, stderr), (0, b"", b""), stderr.decode())
        self.assertFalse(self.pending.exists())


class PackageTransactionFixture(native_candidate.PackageCandidateFixture):
    """Real owner SQLite stores and native transactions; macOS uses the sudo UID."""

    phase = native_candidate.PackageOwnerTransportTests.phase
    line = native_candidate.PackageOwnerTransportTests.line
    close = staticmethod(native_candidate.PackageOwnerTransportTests.close)

    @classmethod
    def setUpClass(cls):
        import pwd

        if sys.platform == "linux" and os.getuid() == 0:
            try:
                assert pwd.getpwuid(10001).pw_dir == "/brane-second-user"
            except KeyError, AssertionError:
                from unittest import SkipTest

                raise SkipTest("Use the explicit disposable two-account runner") from None
        super().setUpClass()
        root = Path(cls.build.name) if sys.platform == "darwin" else cls.binary.parents[2]
        cls.driver = root / "BranespacePackageGuard"
        shutil.copyfile(cls.binary, cls.driver)
        cls.driver.chmod(0o500)

    def setUp(self):
        super().setUp()
        if sys.platform == "linux":
            self.probe("prepare", uid=10001)
        (self.candidate / "version").write_text("candidate")
        self.original = {path.name: path.read_bytes() for path in self.registry.iterdir()}
        self.assertEqual(len(self.original), 1 if sys.platform == "darwin" else 2)

    def intent_for(self, *, mode="accept", owner=None, update_id=None):
        from branespace.app.runtime.custody.application_guard import ApplicationUpdateIntent
        from branespace.app.runtime.desktop import bundles

        owner = owner or ("homebrew" if sys.platform == "darwin" else "apt")
        (native_candidate._resources(self.candidate) / "fixture-mode").write_text(mode)
        records = sorted(
            self.original.values(), key=lambda raw: (int(raw.splitlines()[1]), raw.splitlines()[2])
        )
        self.intent = ApplicationUpdateIntent(
            self.application,
            owner,
            update_id or str(uuid4()),
            bundles.fingerprint(self.application),
            bundles.fingerprint(self.candidate),
            hashlib.sha256(b"branespace.package_consumers.v1\n" + b"".join(records)).hexdigest(),
        )
        return self.intent

    def begin(self, *, mode="accept", owner=None, update_id=None):
        self.intent_for(mode=mode, owner=owner, update_id=update_id)
        process = subprocess.Popen(
            [
                str(self.driver),
                "--branespace-package-transaction",
                str(self.application),
                str(self.candidate),
                self.intent.owner,
                self.intent.update_id,
                self.intent.previous_sha256,
                self.intent.candidate_sha256,
            ],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            env={"PATH": "/usr/bin:/bin", "BRANE_PRIVATE_SENTINEL": "fixture-only"},
            bufsize=0,
        )
        self.addCleanup(self.close, process)
        return process

    def end(self, process, *, successful=True):
        process.stdin.write(b"close\n")
        process.stdin.flush()
        stdout, stderr = process.communicate(timeout=10)
        self.assertEqual((process.returncode, stdout, stderr), (0 if successful else 75, b"", b""))

    @property
    def journal(self):
        return (
            self.application.parent
            / ("." + self.application.name + ".branespace-package-updates")
            / self.intent.update_id
        )

    def ready(self, *, mode="accept"):
        process = self.begin(mode=mode)
        self.assertEqual(self.line(process, timeout=130 if sys.platform == "darwin" else 15), "1 1")
        self.assertEqual(self.phase(process, "stop"), "0 1")
        self.assertEqual(self.phase(process, "prepare"), "1 2")
        return process

    def replace(self, process):
        self.assertEqual(self.phase(process, "stop"), "1 3")
        self.assertTrue(self.pending.exists())
        self.application.rename(self.root / "previous")
        shutil.copytree(self.candidate, self.application)


class PackageTransactionTests(PackageTransactionFixture):
    def test_hold_observes_custody_during_partial_unpack_without_mutating_journals(self):
        process = self.ready()
        self.assertEqual(self.phase(process, "hold"), "0 2")
        self.assertEqual(self.phase(process, "stop"), "1 3")
        request = (self.journal / "request").read_bytes()
        state = (self.journal / "state").read_bytes()
        (self.application / "version").write_text("partially unpacked")
        for _ in range(2):
            self.assertEqual(self.phase(process, "hold"), "1 3")
            self.assertEqual((self.journal / "request").read_bytes(), request)
            self.assertEqual((self.journal / "state").read_bytes(), state)
        for uid in (10001, 65534):
            self.probe("verify:" + self.intent.update_id + ":stopped", uid=uid)
        self.application.rename(self.root / "previous")
        shutil.copytree(self.candidate, self.application)
        self.assertEqual(self.phase(process, "publish"), "1 4")
        self.assertEqual(self.phase(process, "hold"), "0 4")
        self.assertEqual(self.phase(process, "finish"), "1 5")
        self.end(process)

    def test_failed_hold_observation_cannot_later_complete_the_transaction(self):
        process = self.ready()
        self.assertEqual(self.phase(process, "stop"), "1 3")
        original = (self.candidate / "version").read_text()
        (self.candidate / "version").write_text("changed")
        self.assertEqual(self.phase(process, "hold"), "0 -1")
        (self.candidate / "version").write_text(original)
        self.assertEqual(self.phase(process, "hold"), "0 -1")
        self.assertEqual(self.phase(process, "publish"), "0 -1")
        self.end(process, successful=False)
        self.assertTrue(self.pending.exists())
        self.assertEqual((self.journal / "state").read_text(), "held\n")

    def test_one_transaction_completes_two_ordinary_accounts(self):
        process = self.ready()
        request = (self.journal / "request").read_bytes()
        self.assertTrue(request.startswith(b"branespace.package_transaction.v1\n"))
        for record in self.original.values():
            self.assertIn(record, request)
        self.assertNotIn(b"/nonexistent", request)
        self.assertNotIn(b"/brane-second-user", request)
        self.assertEqual(self.journal.stat().st_mode & 0o777, 0o700)
        self.assertEqual((self.journal / "request").stat().st_mode & 0o777, 0o600)
        self.replace(process)
        self.assertEqual(self.phase(process, "publish"), "1 4")
        self.assertEqual(self.phase(process, "finish"), "1 5")
        self.assertEqual(self.phase(process, "finish"), "0 5")
        self.end(process)
        self.assertEqual((self.journal / "state").read_text(), "completed\n")
        self.assertFalse(self.pending.exists())
        for uid in (10001, 65534):
            self.probe("verify:" + self.intent.update_id + ":completed", uid=uid)

    def test_one_unavailable_account_postpones_everyone_before_replacement(self):
        self.probe("starting", uid=65534)
        process = self.begin()
        self.assertEqual(self.line(process), "0 -1")
        stdout, stderr = process.communicate(timeout=5)
        self.assertEqual((process.returncode, stdout, stderr), (75, b"", b""))
        self.probe("verify:" + self.intent.update_id + ":cancelled", uid=10001)
        self.assertEqual((self.journal / "state").read_text(), "inspecting\n")
        self.assertEqual(
            {path.name: path.read_bytes() for path in self.registry.iterdir()}, self.original
        )
        self.assertFalse(self.pending.exists())

    def test_cancellation_closes_every_prepared_participant(self):
        process = self.ready()
        self.assertEqual(self.phase(process, "cancel"), "1 6")
        self.end(process)
        for uid in (10001, 65534):
            self.probe("verify:" + self.intent.update_id + ":cancelled", uid=uid)
        self.assertEqual((self.journal / "state").read_text(), "cancelled\n")
        self.assertFalse(self.pending.exists())
        original = (self.journal / "request").read_bytes()
        process = self.begin(update_id=self.intent.update_id)
        self.assertEqual(self.line(process), "0 -1")
        stdout, stderr = process.communicate(timeout=5)
        self.assertEqual((process.returncode, stdout, stderr), (75, b"", b""))
        self.assertEqual((self.journal / "request").read_bytes(), original)
        self.assertEqual((self.journal / "state").read_text(), "cancelled\n")

    def test_incomplete_private_publication_preserves_the_root_file_hold(self):
        process = self.ready(mode="second-publish-error")
        self.replace(process)
        self.assertEqual(self.phase(process, "publish"), "0 -1")
        self.assertEqual(self.phase(process, "publish"), "0 -1")
        self.assertEqual(self.phase(process, "finish"), "0 -1")
        self.end(process, successful=False)
        self.assertTrue(self.pending.exists())
        self.assertEqual((self.journal / "state").read_text(), "admitting\n")
        self.probe("verify:" + self.intent.update_id + ":selected", uid=10001)
        self.probe("verify:" + self.intent.update_id + ":stopped", uid=65534)

    def test_incomplete_private_completion_retains_the_original_public_inventory(self):
        process = self.ready(mode="second-finish-error")
        self.replace(process)
        self.assertEqual(self.phase(process, "publish"), "1 4")
        self.assertEqual(self.phase(process, "finish"), "0 -1")
        self.assertEqual(self.phase(process, "finish"), "0 -1")
        self.end(process, successful=False)
        self.assertFalse(self.pending.exists())
        self.assertEqual((self.journal / "state").read_text(), "completing\n")
        for record in self.original.values():
            self.assertIn(record, (self.journal / "request").read_bytes())
        self.probe("verify:" + self.intent.update_id + ":completed", uid=10001)
        self.probe("verify:" + self.intent.update_id + ":selected", uid=65534)

    def test_package_with_no_registered_accounts_updates_without_loading_python(self):
        original_registry = self.registry
        original_records = self.original
        old = self.application
        self.application = self.root / "unused-application"
        self.candidate = self.root / "unused-candidate"
        shutil.copytree(old, self.application)
        marker = self.root / "python-was-loaded"
        wrapper = self.application / "runtime/bin/python3.14"
        wrapper.write_text(f"#!/bin/sh\nprintf 'unexpected' > '{marker}'\nexit 1\n")
        shutil.copytree(self.application, self.candidate)
        (self.candidate / "version").write_text("candidate")
        self.assertEqual(
            self.native("initialize", uid=0, command=self.application / "bin/branespace"), b"1\n"
        )
        self.original = {}
        self.pending = self.root / ".unused-application.branespace-update-pending"
        process = self.ready()
        self.replace(process)
        self.assertEqual(self.phase(process, "publish"), "1 4")
        self.assertEqual(self.phase(process, "finish"), "1 5")
        self.end(process)
        self.assertFalse(marker.exists())
        self.assertFalse(self.pending.exists())
        self.assertEqual((self.journal / "state").read_text(), "completed\n")
        self.assertEqual(
            {path.name: path.read_bytes() for path in original_registry.iterdir()}, original_records
        )

    def test_later_preparation_failure_cancels_the_already_prepared_account(self):
        process = self.begin(mode="second-prepare-error")
        self.assertEqual(self.line(process), "1 1")
        self.assertEqual(self.phase(process, "prepare"), "0 -1")
        self.assertEqual(self.phase(process, "stop"), "0 -1")
        self.end(process, successful=False)
        for uid in (10001, 65534):
            self.probe("verify:" + self.intent.update_id + ":cancelled", uid=uid)
        self.assertFalse(self.pending.exists())
        self.assertEqual((self.journal / "state").read_text(), "preparing\n")

    def test_transaction_entry_requires_a_private_root_helper(self):
        arguments = [
            "--branespace-package-transaction",
            str(self.application),
            str(self.candidate),
            "apt",
            str(uuid4()),
            "a" * 64,
            "b" * 64,
        ]
        ordinary = self.user_home(65534) / "BranespacePackageGuard"
        shutil.copyfile(self.driver, ordinary)
        ordinary.chmod(0o500)
        os.chown(ordinary, 65534, 65534)
        for command, uid in ((self.application / "bin/branespace", 0), (ordinary, 65534)):
            result = subprocess.run(
                [str(command), *arguments],
                input=b"",
                capture_output=True,
                preexec_fn=self.as_user(uid),
                timeout=5,
            )
            self.assertEqual((result.returncode, result.stdout, result.stderr), (75, b"", b""))
        self.assertFalse((self.root / ".branespace-rd.branespace-package-updates").exists())
        self.assertFalse(self.pending.exists())


@unittest.skipUnless(sys.platform == "darwin", "opt-in disposable macOS package coordinator")
class MacPackageTransactionTests(PackageTransactionFixture):
    macos_inventory = True

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls._manager_image = None

    def stage_vendor_candidate(self):
        update = str(uuid4())
        self.candidates = self.root / "candidates"
        self.candidates.mkdir(mode=0o755)
        staging = self.candidates / update
        staging.mkdir(mode=0o755)
        self.candidate = self.candidate.rename(staging / "application")
        self.replacement = staging / "replacement.app"
        return self.intent_for(update_id=update)

    def vendor_command(self, *, repair=False, success=True, apply=False):
        arguments = (
            ["--branespace-macos-package-repair", str(self.application), str(self.candidates)]
            if repair
            else [
                "--branespace-macos-package-update",
                str(self.application),
                str(self.candidate),
                self.intent.update_id,
                self.intent.previous_sha256,
                self.intent.candidate_sha256,
            ]
        )
        if apply:
            self.assertFalse(repair)
            arguments = [
                "--branespace-macos-package-apply",
                str(self.application),
                str(self.candidate),
                self.intent.candidate_sha256,
            ]
        started = time.monotonic()
        result = subprocess.run(
            [str(self.driver), *arguments],
            input=b"",
            capture_output=True,
            env={"PATH": "/usr/bin:/bin"},
            timeout=60,
        )
        elapsed = time.monotonic() - started
        expected = 0 if success else 75
        detail = result.stderr.decode(errors="replace")
        if result.returncode != expected:
            detail = f"{detail} [{self._failure_diagnostic(elapsed)}]"
        self.assertEqual(result.returncode, expected, detail)
        self.assertEqual(result.stdout, b"updated\n" if success else b"")
        if success:
            self.assertEqual(result.stderr, b"")

    def _failure_diagnostic(self, elapsed: float) -> str:
        from branespace.app.runtime.desktop.selection import ServicePaths

        phases = {
            "admitting", "admitting_storage", "backed_up", "backing_up", "cancelled", "cancelling",
            "completed", "completing", "held", "inspected", "inspecting", "postponed", "prepared",
            "preparing", "registering", "repairing", "restarting", "restoring", "selected",
            "stopped", "stopping",
        }  # fmt: skip

        def phase(path, *, owner=False):
            try:
                raw = path.read_text()
                value = json.loads(raw).get("phase") if owner else raw.strip()
                return value if value in phases else "unexpected"
            except OSError:
                return "missing"
            except ValueError, TypeError, AttributeError:
                return "unexpected"

        update = self.intent.update_id
        root = ServicePaths(self.home, self.user, "darwin").directory.parent.parent
        state = root / "package-updates" / update / "state.json"
        receipt_name = f".{self.application.name}.branespace-update-completed-{update}"
        receipt = self.application.parent / receipt_name
        return (
            f"phase={phase(self.journal / 'state')}, owner={phase(state, owner=True)}, "
            f"pending={self.pending.exists()}, receipt={receipt.exists()}, elapsed={elapsed:.3f}s"
        )

    def test_native_vendor_replacement_completes_and_retains_both_release_trees(self):
        from branespace.app.runtime.desktop import bundles

        intent = self.stage_vendor_candidate()
        upload = self.home / "fixture-upload"
        upload.write_bytes(b"private physical file")
        os.chown(upload, self.owner_uid, self.user.stat().st_gid)
        self.vendor_command()
        self.assertEqual(
            tuple(
                bundles.fingerprint(path)
                for path in (self.application, self.replacement, self.candidate)
            ),
            (intent.candidate_sha256, intent.previous_sha256, intent.candidate_sha256),
        )
        self.assertEqual(upload.read_bytes(), b"private physical file")
        self.assertEqual(upload.stat().st_uid, self.owner_uid)
        self.assertEqual((self.journal / "state").read_text(), "completed\n")
        self.assertFalse(self.pending.exists())
        self.probe("verify:" + intent.update_id + ":completed")
        self.vendor_command(repair=True, success=False)  # No replay of a completed exchange.

    def test_apply_captures_installed_bytes_and_uses_normal_owner_coordination(self):
        from branespace.app.runtime.desktop import bundles

        intent = self.stage_vendor_candidate()
        self.vendor_command(apply=True)
        self.assertEqual(bundles.fingerprint(self.application), intent.candidate_sha256)
        self.assertEqual(bundles.fingerprint(self.replacement), intent.previous_sha256)
        self.assertEqual((self.journal / "state").read_text(), "completed\n")
        self.assertFalse(self.pending.exists())
        self.probe("verify:" + intent.update_id + ":completed")

    def test_native_vendor_replacement_postpones_unsettled_owner_before_exchange(self):
        from branespace.app.runtime.desktop import bundles

        intent = self.stage_vendor_candidate()
        self.probe("starting")
        self.vendor_command(success=False)
        self.assertEqual(bundles.fingerprint(self.application), intent.previous_sha256)
        self.assertEqual(bundles.fingerprint(self.replacement), intent.candidate_sha256)
        self.assertFalse(self.pending.exists())
        self.assertEqual(
            {path.name: path.read_bytes() for path in self.registry.iterdir()}, self.original
        )

    def manager_client(self):
        from .fixtures import compile_manager_client

        # Keep only successful bytes for this class. Each case owns its executable.
        cls = type(self)
        if cls._manager_image is None:
            executable = compile_manager_client(self.root, guard_objects=Path(self.build.name))
            cls.addClassCleanup(setattr, cls, "_manager_image", None)
            cls._manager_image = executable.read_bytes()
        else:
            executable = self.root / "manager-client"
            executable.write_bytes(cls._manager_image)
        executable.chmod(0o500)
        return executable

    def start_manager(self, executable, intent):
        process = subprocess.Popen(
            [
                str(executable),
                "prepare",
                str(self.application),
                str(self.candidate),
                "homebrew",
                intent.update_id,
                intent.candidate_sha256,
            ],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            env={"PATH": "/usr/bin:/bin"},
            bufsize=0,
        )
        self.addCleanup(self.close, process)
        self.assertEqual(self.line(process, timeout=60), "held")
        return process

    def interrupted_vendor_update(self, *, exchanged):
        intent = self.stage_vendor_candidate()
        process = self.start_manager(self.manager_client(), intent)
        # Model interruption on either side of the OS file exchange; the
        # production fresh-update test above performs the actual exchange.
        if exchanged:
            self.application.rename(self.replacement)
            shutil.copytree(self.candidate, self.application)
        else:
            shutil.copytree(self.candidate, self.replacement)
        process.stdin.close()
        process.stdin = None
        stdout, stderr = process.communicate(timeout=30)
        self.assertEqual((process.returncode, stdout, stderr), (75, b"", b""))
        self.assertTrue(self.pending.exists())
        return intent

    def test_native_vendor_repair_observes_an_already_exchanged_application(self):
        from branespace.app.runtime.desktop import bundles

        intent = self.interrupted_vendor_update(exchanged=True)
        self.vendor_command(repair=True)
        self.assertEqual(bundles.fingerprint(self.application), intent.candidate_sha256)
        self.assertEqual(bundles.fingerprint(self.replacement), intent.previous_sha256)
        self.assertFalse(self.pending.exists())
        self.probe("verify:" + intent.update_id + ":completed")

    def test_native_vendor_repair_exchanges_the_verified_unswapped_pair(self):
        from branespace.app.runtime.desktop import bundles

        intent = self.interrupted_vendor_update(exchanged=False)
        self.assertEqual(bundles.fingerprint(self.application), intent.previous_sha256)
        self.vendor_command(repair=True)
        self.assertEqual(bundles.fingerprint(self.application), intent.candidate_sha256)
        self.assertEqual(bundles.fingerprint(self.replacement), intent.previous_sha256)
        self.assertFalse(self.pending.exists())
        self.probe("verify:" + intent.update_id + ":completed")

    def test_native_vendor_repair_refuses_an_unproven_pair_and_preserves_the_hold(self):
        from branespace.app.runtime.desktop import bundles

        intent = self.interrupted_vendor_update(exchanged=False)
        pending = self.pending.read_bytes()
        (self.replacement / "changed").write_bytes(b"not the retained candidate")
        self.vendor_command(repair=True, success=False)
        self.assertEqual(bundles.fingerprint(self.application), intent.previous_sha256)
        self.assertEqual(self.pending.read_bytes(), pending)

    def test_native_installer_client_retains_connection_across_replacement(self):
        executable = self.manager_client()
        intent = self.intent_for()
        process = self.start_manager(executable, intent)
        self.assertTrue(self.pending.exists())
        self.assertEqual((self.journal / "state").read_text(), "held\n")
        self.assertEqual(self.phase(process, "hold"), "held")
        # This fixture substitutes only the manager-owned file transaction.
        # It uses the real native client, root coordinator and UID participant.
        self.application.rename(self.root / "previous")
        shutil.copytree(self.candidate, self.application)
        self.assertEqual(self.phase(process, "complete"), "completed")
        stdout, stderr = process.communicate(timeout=10)
        self.assertEqual((process.returncode, stdout, stderr), (0, b"", b""))
        self.assertEqual((self.journal / "state").read_text(), "completed\n")
        self.assertFalse(self.pending.exists())
        self.probe("verify:" + intent.update_id + ":completed")

    def finish(self, process):
        request = (self.journal / "request").read_bytes()
        self.assertNotIn(os.fsencode(self.user), request)
        self.assertEqual(self.phase(process, "publish"), "1 4")
        started = time.monotonic()
        result = self.phase(process, "finish")
        detail = self._failure_diagnostic(time.monotonic() - started) if result != "1 5" else None
        self.assertEqual(result, "1 5", detail)
        self.assertEqual(self.phase(process, "finish"), "0 5")
        self.end(process)
        self.assertEqual((self.journal / "request").read_bytes(), request)
        self.assertEqual((self.journal / "state").read_text(), "completed\n")
        self.assertFalse(self.pending.exists())
        self.probe("verify:" + self.intent.update_id + ":completed")

    def test_installer_coordinates_private_storage_and_root_completion(self):
        process = self.ready()
        request = (self.journal / "request").read_bytes()
        self.assertTrue(request.startswith(b"branespace.package_transaction.v1\n"))
        for record in self.original.values():
            self.assertIn(record, request)
        self.assertEqual(self.journal.stat().st_mode & 0o777, 0o700)
        self.assertEqual((self.journal / "request").stat().st_mode & 0o777, 0o600)
        self.replace(process)
        self.finish(process)

    def test_cancel_releases_preparation_without_changing_application(self):
        process = self.ready()
        self.assertEqual(self.phase(process, "cancel"), "1 6")
        self.end(process)
        self.probe("verify:" + self.intent.update_id + ":cancelled")
        self.assertEqual((self.journal / "state").read_text(), "cancelled\n")
        self.assertFalse(self.pending.exists())
        self.assertEqual(
            {path.name: path.read_bytes() for path in self.registry.iterdir()}, self.original
        )

    def test_missing_foreign_owner_prevents_replacement_and_cancels_inspection(self):
        import pwd

        with self.assertRaises(KeyError):
            pwd.getpwuid(99999)
        self.assertEqual(self.change(None, "preparing", uid=99999), b"1\n")
        self.assertEqual(self.change("preparing", "active", uid=99999), b"1\n")
        self.original = {path.name: path.read_bytes() for path in self.registry.iterdir()}
        process = self.begin()
        self.assertEqual(self.line(process, timeout=130), "0 -1")
        stdout, stderr = process.communicate(timeout=10)
        self.assertEqual((process.returncode, stdout, stderr), (75, b"", b""))
        self.probe("verify:" + self.intent.update_id + ":cancelled")
        self.assertFalse(self.pending.exists())
        self.assertEqual(
            {path.name: path.read_bytes() for path in self.registry.iterdir()}, self.original
        )

    def test_explicit_repair_rejoins_the_exact_interrupted_update(self):
        from .test_transaction_repair import HeldPackageRepairTests

        process = self.ready()
        self.replace(process)
        self.end(process, successful=False)
        self.assertTrue(self.pending.exists())
        self.probe("verify:" + self.intent.update_id + ":backed_up")
        resumed = HeldPackageRepairTests.resume(self)
        self.assertEqual(self.line(resumed, timeout=130), "1 3")
        self.finish(resumed)


@unittest.skipUnless(sys.platform == "darwin", "opt-in disposable macOS package retirement")
class MacPackageRetirementTests(native_candidate.PackageCandidateFixture):
    macos_inventory = True

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.driver = Path(cls.build.name) / "BranespacePackageGuard"
        shutil.copyfile(cls.binary, cls.driver)
        cls.driver.chmod(0o500)

    def setUp(self):
        super().setUp()
        self.probe("retirement-capture")
        self.original = {path.name: path.read_bytes() for path in self.registry.iterdir()}

    def retire(self, *, success=True):
        result = subprocess.run(
            [str(self.driver), "--branespace-package-retire", str(self.application), str(uuid4())],
            input=b"",
            capture_output=True,
            env={"PATH": "/usr/bin:/bin", "BRANE_PRIVATE_SENTINEL": "fixture-only"},
            timeout=30,
        )
        self.assertEqual(
            (result.returncode, result.stdout, result.stderr), (0 if success else 75, b"", b"")
        )
        self.assertTrue(self.command.is_file())  # Registration retirement never deletes the app.
        self.assertFalse(self.pending.exists())

    def test_retires_startup_records_and_preserves_selected_database_and_files(self):
        self.retire()
        self.assertEqual(list(self.registry.iterdir()), [])
        self.probe("retirement-verify")

    def test_unsettled_owner_preserves_registration_and_data(self):
        self.probe("starting")
        self.retire(success=False)
        self.assertEqual(
            {path.name: path.read_bytes() for path in self.registry.iterdir()}, self.original
        )
        self.probe("retirement-check-data")
        self.probe("stopped")
        self.retire()
        self.probe("retirement-verify")

    def test_unknown_launchd_stop_cannot_remove_registration_or_data(self):
        self.probe("retirement-reject-disable")
        self.retire(success=False)
        self.assertEqual(
            {path.name: path.read_bytes() for path in self.registry.iterdir()}, self.original
        )
        self.probe("retirement-check-data")
        self.probe("retirement-allow-disable")
        self.retire()
        self.probe("retirement-verify")

    def test_lost_private_completion_is_not_reported_as_success(self):
        self.probe("retirement-drop-completion")
        self.retire(success=False)
        self.assertEqual(list(self.registry.iterdir()), [])
        self.probe("retirement-verify")
        self.retire()  # A new explicit invocation observes the empty inventory.
