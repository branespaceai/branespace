"""Private instance completion after a real native shared-package replacement.

Root changes only inert package fixtures. UID 65534 owns real SQLite, runtime and
registration custody. Release authentication is explicitly substituted; no OS
service is started, and this is not an integrated APT/DNF update rehearsal.
"""

import hashlib
import json
import os
import select
import shutil
import subprocess
import sys
from contextlib import ExitStack
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

from branespace.app.runtime.custody.application_guard import ApplicationUpdateIntent
from branespace.app.runtime.desktop import bundles

from .fixtures import NativePackageFixture
from .test_package_guard import canonical


def owner_fixture(application, scenario):
    from branespace.app.runtime.custody import native_resume, registration_update, registrations
    from branespace.app.runtime.custody.application_guard import NativeApplicationGuard
    from branespace.app.runtime.desktop import runner, systemd
    from branespace.app.runtime.desktop.files import DesktopServiceError, write_bytes
    from branespace.app.runtime.desktop.selection import DesktopSelection, ServicePaths, save
    from branespace.app.runtime.storage.selection import initialize_selected_core
    from branespace.app.runtime.web_shell.installed_endpoints import _acquire_installed_runtime_lock
    from branespace.app.runtime.web_shell.processes import WebShellLaunchSpec
    from branespace.bootstrap.home.installed_runtime import (
        InstalledRuntimeMetadata,
        load_installed_runtime_metadata,
        persist_installed_runtime_metadata,
    )
    from branespace.bootstrap.storage.maintenance import capture_settled_binding
    from branespace.bootstrap.storage.runtime import personal_storage_maintenance

    assert os.getuid() == os.geteuid() == 65534
    home = Path("/nonexistent") / ("package-instance-" + application.parent.name)
    initialize_selected_core(home)
    account = home / "account"
    account.mkdir(mode=0o700)
    paths = ServicePaths(home, account, "linux")
    paths.prepare()
    metadata = persist_installed_runtime_metadata(
        home,
        InstalledRuntimeMetadata.create(shell_port=49152).mark_initial_pairing_issued(),
    )
    selected = DesktopSelection(
        WebShellLaunchSpec(
            compatibility_record_path=application / "release/record.json",
            compatibility_lock_path=application / "release/lock.json",
            shell_archive_path=application / "release/shell.tar.gz",
            core_wheel_path=application / "release/core.whl",
            integration_contract_path=application / "release/contract.md",
            expected_compatibility_record_sha256="sha256:" + "a" * 64,
            app_home=home,
        ),
        metadata.installation_id,
        application / "runtime/bin/python3.14",
    )
    save(paths, selected)
    write_bytes(paths.unit, systemd.definition(paths, selected))
    runner.record(paths, "needs_attention", attempts=[1.0], reason="recovery_limit")
    state_before = paths.state.read_bytes()
    binding = capture_settled_binding(home)
    shared = registrations.SharedPackageRegistration.for_selection(paths, selected)
    shared.prepare()
    shared.activate()
    original = shared._record("active")
    print(json.dumps({"record": original.decode("ascii")}), flush=True)
    request = json.loads(sys.stdin.readline())
    value = request["intent"]
    value.pop("schema")
    value["application"] = Path(value["application"])
    intent = ApplicationUpdateIntent(**value)
    records = tuple(raw.encode("ascii") for raw in request["records"])
    plan = registration_update.RegistrationUpdatePlan(
        intent.update_id,
        selected,
        replace(
            selected,
            spec=replace(selected.spec, expected_compatibility_record_sha256="sha256:" + "b" * 64),
        ),
        binding,
        binding,
        scenario == "running",
    )
    after = registrations.SharedPackageRegistration.for_selection(paths, plan.after)
    private = home / "package-update"
    private.mkdir(mode=0o700)
    helper = private / "BranespacePackageGuard"
    shutil.copyfile(application / "bin/branespace", helper)
    helper.chmod(0o500)

    def reject(operation, reason=None):
        try:
            operation()
        except DesktopServiceError as error:
            assert reason is None or str(error) == reason, str(error)
        else:
            raise AssertionError("Unverified completion unexpectedly succeeded")
        assert registration_update._read(paths)["phase"] == "selected"

    with (
        ExitStack() as stack,
        registrations.registered_package_consumers(paths, application, (original,)) as snapshot,
        _acquire_installed_runtime_lock(home) as runtime,
        personal_storage_maintenance(home, require_existing=True) as storage,
        patch.object(registration_update, "verify_web_shell_release"),
        patch.object(runner, "start_web_shell", side_effect=AssertionError("Unexpected startup")),
    ):
        snapshot.require_package_intent(intent, records)
        print("locked", flush=True)
        assert sys.stdin.readline() == "publish\n"
        registration_update.publish_registration_update(snapshot, plan, custody=storage)
        reject(shared.require_active, "update_incomplete")
        snapshot.require_package_intent(intent, records)
        print("selected", flush=True)
        assert sys.stdin.readline() == "finish\n"

        if scenario == "pending":
            reject(lambda: NativeApplicationGuard(helper, intent, mode="resume").__enter__())
            print("held", flush=True)
            return

        guard = stack.enter_context(NativeApplicationGuard(helper, intent, mode="resume"))

        def complete(*, public=records):
            return registration_update.complete_stopped_registration_update(
                snapshot,
                plan,
                custody=storage,
                runtime_custody=runtime,
                application_guard=guard,
                package_records=public,
            )

        if scenario == "records":
            foreign = next(raw for raw in records if raw != original)
            fields = original.split(b"\n")
            altered = fields.copy()
            altered[4] = b"f" * 64
            duplicate = (original, original, foreign)
            for public in (
                (foreign,),
                (original,),
                duplicate,
                (b"\n".join(altered), foreign),
                (original.replace(b"65534\n", b"065534\n", 1), foreign),
                (original, foreign.replace(b"active\n", b"retiring\n")),
                (original, foreign.replace(b"10001\n", b"4294967295\n", 1)),
                (original, foreign + b"extra\n"),
                list(records),
            ):
                reject(lambda public=public: complete(public=public))
                assert shared._observe() == "active"
            # A matching digest still cannot substitute or omit our own private
            # registrations, or accept duplicate native record identities.
            for public in ((foreign,), duplicate, (b"\n".join(altered), foreign)):
                ordered = sorted(
                    public, key=lambda raw: (int(raw.splitlines()[1]), raw.splitlines()[2])
                )
                digest = hashlib.sha256(
                    b"branespace.package_consumers.v1\n" + b"".join(ordered)
                ).hexdigest()
                reject(
                    lambda digest=digest, public=public: snapshot.require_package_intent(
                        replace(intent, registrations_sha256=digest), public
                    )
                )
        elif scenario == "foreign-publication":
            wrong = registrations.SharedPackageRegistration.for_selection(
                paths,
                replace(
                    plan.after,
                    spec=replace(
                        plan.after.spec, expected_compatibility_record_sha256="sha256:" + "c" * 64
                    ),
                ),
            )
            shared.publish_replacement(wrong)
            reject(complete, "registration_changed")
            wrong.require_active()
            print("held", flush=True)
            return
        elif scenario == "partial":
            partial = (
                application.parent
                / ("." + application.name + ".branespace-consumers")
                / (str(os.getuid()) + "-" + paths.label + ".next")
            )
            # Fault injection into this UID's public record; the production
            # private-file writer correctly refuses the shared sticky directory.
            with os.fdopen(
                os.open(partial, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb"
            ) as stream:
                stream.write(after._record("active")[:80])
            reject(complete, "package_registration_incomplete")
            assert partial.read_bytes() == after._record("active")[:80]
            print("held", flush=True)
            return
        elif scenario == "wrong-storage":
            changed = replace(plan.storage_after, history_id=str(uuid4()))
            with patch.object(registration_update, "capture_settled_binding", return_value=changed):
                reject(complete, "update_registration_changed")
            shared.require_active()
        elif scenario == "running":
            value = {"update_id": intent.update_id, "application_intent": intent.payload()}
            with (
                patch.object(DesktopSelection, "require_runtime"),
                patch.object(systemd.SystemdUserService, "require_definition"),
            ):
                reject(lambda: native_resume._selected(paths, value), "registration_changed")
                registration_update.publish_package_registration_update(
                    snapshot,
                    plan,
                    custody=storage,
                    application_guard=guard,
                    package_records=records,
                )
                assert native_resume._selected(paths, value)[0] == plan.after
            reject(complete, "invalid_update_registration")
            after.require_active()
            print("published", flush=True)
            return
        elif scenario == "busy":
            reject(complete, "service_busy")
            print("held", flush=True)
            assert sys.stdin.readline() == "retry\n"

        changes = 0
        request_native = registrations.SharedPackageRegistration._request

        def observed(client, *arguments, **options):
            nonlocal changes
            result = request_native(client, *arguments, **options)
            if arguments[0] == "change":
                changes += 1
                if scenario == "lost-reply":
                    raise DesktopServiceError("service_operation_unverified")
            return result

        with patch.object(registrations.SharedPackageRegistration, "_request", observed):
            if scenario == "lost-reply":
                reject(complete, "service_operation_unverified")
                after.require_active()
            assert complete() == complete() == "completed"
        assert changes == 1
        assert paths.state.read_bytes() == state_before
        assert load_installed_runtime_metadata(home) == metadata
        assert capture_settled_binding(home) == binding
        assert not registration_update.registration_update_pending(paths)
        print("completed", flush=True)


class PackageCompletionFixture(NativePackageFixture):
    owner_module = "tests.system.package_lifecycle.test_package_completion"
    owner_function = "owner_fixture"

    def setUp(self):
        super().setUp()
        (self.application / "version").write_text("old")
        self.candidate = self.root / "candidate"
        shutil.copytree(self.application, self.candidate)
        (self.candidate / "version").write_text("new")
        private = self.root / "root-helper"
        private.mkdir(mode=0o700)
        self.helper = private / "BranespacePackageGuard"
        shutil.copyfile(self.command, self.helper)
        self.helper.chmod(0o500)
        self.home = Path("/nonexistent") / ("package-instance-" + self.root.name)
        self.addCleanup(shutil.rmtree, self.home, True)

    @staticmethod
    def close(process):
        if process.poll() is None:
            process.kill()
        process.communicate(timeout=5)

    def line(self, process):
        self.assertTrue(select.select([process.stdout], [], [], 15)[0], "Fixture deadline")
        raw = process.stdout.readline()
        if not raw:
            self.fail(process.stderr.read().decode())
        return raw.decode().strip()

    def send(self, process, value):
        process.stdin.write(value.encode() + b"\n")
        process.stdin.flush()

    def begin_owner(self, scenario="success", *, owner="apt", before_send=None):
        child = subprocess.Popen(
            [
                sys.executable,
                "-I",
                "-B",
                "-c",
                'import sys;from pathlib import Path;sys.path.insert(0,"/core");'
                f"from {self.owner_module} import {self.owner_function};"
                f"{self.owner_function}(Path(sys.argv[1]),sys.argv[2])",
                str(self.application),
                scenario,
            ],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            env={"PATH": "/usr/bin:/bin"},
            preexec_fn=self.as_user(65534),
        )
        self.addCleanup(self.close, child)
        initial = json.loads(self.line(child))
        owned = tuple(raw.encode() for raw in initial.get("records", [initial.get("record")]))
        self.assertEqual(self.change(None, "preparing"), b"1\n")
        self.assertEqual(self.change("preparing", "active"), b"1\n")
        foreign = self.raw("active")
        records = tuple(
            sorted(
                (foreign, *owned), key=lambda raw: (int(raw.splitlines()[1]), raw.splitlines()[2])
            )
        )
        intent = ApplicationUpdateIntent(
            self.application,
            owner,
            str(uuid4()),
            bundles.fingerprint(self.application),
            bundles.fingerprint(self.candidate),
            hashlib.sha256(b"branespace.package_consumers.v1\n" + b"".join(records)).hexdigest(),
        )
        if before_send is not None:
            before_send()
        self.send(
            child,
            json.dumps(
                {"intent": intent.payload(), "records": [raw.decode() for raw in reversed(records)]}
            ),
        )
        return child, intent, owned, foreign

    def run_completion(self, scenario="success", *, owner="apt", expected=None):
        import fcntl

        child, intent, owned, foreign = self.begin_owner(scenario, owner=owner)
        self.assertEqual(self.line(child), "locked")
        frame = canonical(
            intent.payload()
            | {"schema": "branespace.application_guard_request.v1", "mode": "begin"}
        )
        guard = subprocess.Popen(
            [str(self.helper), "--branespace-application-guard", str(len(frame))],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            env={"PATH": "/usr/bin:/bin"},
        )
        self.addCleanup(self.close, guard)
        guard.stdin.write(frame)
        guard.stdin.flush()
        self.assertEqual(json.loads(self.line(guard))["state"], "held")
        self.application.rename(self.root / "previous")
        shutil.copytree(self.candidate, self.application)
        self.send(child, "publish")
        self.assertEqual(self.line(child), "selected")
        # Root's fixture observes only the protected public inventory.
        for own in owned:
            own_path = self.registry / ("65534-" + own.splitlines()[2].decode())
            self.assertEqual(own_path.read_bytes(), own)
        if scenario != "pending":
            for operation, state in (
                ("verify_candidate", "candidate_bytes_verified"),
                ("complete_update", "completed"),
            ):
                frame = canonical(
                    {
                        "schema": "branespace.application_guard_command.v1",
                        "operation": operation,
                        "update_id": intent.update_id,
                    }
                )
                guard.stdin.write(len(frame).to_bytes(4, "big") + frame)
                guard.stdin.flush()
                self.assertEqual(json.loads(self.line(guard))["state"], state)
            self.assertEqual(guard.wait(timeout=5), 0)
        with ExitStack() as stack:
            if scenario == "busy":
                descriptor = os.open(self.registry, os.O_RDONLY | os.O_DIRECTORY)
                stack.callback(os.close, descriptor)
                fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
            self.send(child, "finish")
            if scenario == "busy":
                self.assertEqual(self.line(child), "held")
                fcntl.flock(descriptor, fcntl.LOCK_UN)
                self.send(child, "retry")
            outcome = self.line(child)
        expected = expected or (
            "held"
            if scenario in {"pending", "foreign-publication", "partial"}
            else "published"
            if scenario == "running"
            else "completed"
        )
        self.assertEqual(outcome, expected)
        stdout, stderr = child.communicate(timeout=5)
        self.assertEqual((child.returncode, stdout, stderr), (0, b"", b""), stderr.decode())
        self.assertEqual((self.registry / ("10001-" + self.registration)).read_bytes(), foreign)


class PackageInstanceCompletionTests(PackageCompletionFixture):
    def test_stopped_owner_completes_real_storage_and_registration_after_apt_replacement(self):
        self.run_completion()

    def test_same_instance_completion_accepts_dnf_file_owner(self):
        self.run_completion(owner="dnf")

    def test_entire_native_inventory_and_exact_private_subset_are_required(self):
        self.run_completion("records")

    def test_lost_publication_reply_is_observed_without_repeating_mutation(self):
        self.run_completion("lost-reply")

    def test_other_private_storage_identity_cannot_publish_public_registration(self):
        self.run_completion("wrong-storage")

    def test_another_release_in_public_registration_cannot_be_overwritten(self):
        self.run_completion("foreign-publication")

    def test_partial_publication_is_retained_for_explicit_repair(self):
        self.run_completion("partial")

    def test_root_pending_hold_cannot_complete_private_update(self):
        self.run_completion("pending")

    def test_root_inventory_lease_must_end_before_same_user_publication(self):
        self.run_completion("busy")

    def test_running_native_resume_requires_advanced_public_registration(self):
        self.run_completion("running")
