"""Retained same-user coordination around native package-file replacement.

These fixtures use real SQLite and OS custody. Only portable release admission
and systemd's loaded-unit readback are substituted. The root driver stands in
for the owning installer; no APT/DNF or live OS-managed service is claimed.
"""

import json
import os
import shutil
import sys
from contextlib import ExitStack
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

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
