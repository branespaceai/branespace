import hashlib
import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from branespace.app.runtime.custody import registrations
from branespace.app.runtime.desktop.files import DesktopServiceError


class WindowsOwnerInspectionTests(unittest.TestCase):
    def setUp(self):
        self.sid = "S-1-5-21-123-456-789-1001"
        self.label = "ai.branespace.desktop." + "a" * 24
        self.user, self.local = Path("/native/user"), Path("/native/local")
        self.fields = [
            "branespace.windows_package_consumer.v1",
            self.sid,
            self.label,
            "8c355386-9600-4330-98c0-8e6f66cff5cf",
            "a" * 64,
            "b" * 64,
            "active",
        ]
        self.body = ("\n".join(self.fields) + "\n").encode()
        self.header = b"branespace.package_owner_inspect.v1\n"
        self.enterContext(patch.object(registrations.sys, "platform", "win32"))
        self.enterContext(patch.object(registrations.windows, "user_sid", return_value=self.sid))
        self.enterContext(
            patch.object(registrations.windows, "user_paths", return_value=(self.user, self.local))
        )

    def test_native_account_paths_select_the_private_registration(self):
        selected = SimpleNamespace(spec=SimpleNamespace(app_home=Path("/private/instance")))
        with (
            patch.object(registrations, "read_json") as read,
            patch.object(registrations, "parse", return_value=selected),
        ):
            anchor, records = registrations._package_owner_records(self.body)
        read.assert_called_once_with(
            self.local / "branespace/desktop" / self.label / "selection.json"
        )
        self.assertEqual(
            (anchor.home, anchor.user_home, anchor.local_state_home, anchor.platform),
            (selected.spec.app_home, self.user, self.local, "win32"),
        )
        self.assertEqual(records, (self.body,))

    def test_foreign_schema_owner_path_and_unsettled_records_cannot_read_private_state(self):
        for index, value in (
            (0, "branespace.package_consumer.v1"),
            (1, self.sid + "1"),
            (2, "../selection"),
            (6, "preparing"),
        ):
            fields = self.fields.copy()
            fields[index] = value
            with self.subTest(index=index), patch.object(registrations, "read_json") as read:
                with self.assertRaises(DesktopServiceError):
                    registrations._package_owner_records(("\n".join(fields) + "\n").encode())
                read.assert_not_called()

    def test_invalid_windows_records_never_open_private_inventory(self):
        anchor = SimpleNamespace(platform="win32")
        invalid = []
        for index, value in (
            (0, "wrong"),
            (1, self.sid + "1"),
            (2, "../label"),
            (3, "bad-identity"),
            (4, "G" * 64),
            (6, "retiring"),
        ):
            fields = self.fields.copy()
            fields[index] = value
            invalid.append((("\n".join(fields) + "\n").encode(),))
        invalid.extend(((self.body, self.body), (self.body[:-1],)))
        changed = self.fields.copy()
        changed[4] = "c" * 64
        invalid.append((self.body, ("\n".join(changed) + "\n").encode()))
        with (
            patch(
                "branespace.app.runtime.desktop.inputs_windows.shared_directory", return_value=True
            ),
            patch.object(registrations, "registered_consumers") as private,
        ):
            for records in invalid:
                with (
                    self.subTest(records=records),
                    self.assertRaisesRegex(DesktopServiceError, "registration_changed"),
                    registrations.registered_package_consumers(
                        anchor, Path("/shared/app"), records
                    ),
                ):
                    self.fail("Invalid public records reached a private snapshot")
            private.assert_not_called()

    def test_well_formed_changed_selection_still_requires_exact_private_inventory(self):
        anchor = SimpleNamespace(platform="win32")
        application = Path("/shared/app")
        selected = SimpleNamespace(
            interpreter=application / "runtime/python.exe",
            spec=SimpleNamespace(compatibility_record_path=application / "release/record.json"),
        )
        scope = MagicMock()
        scope.__enter__.return_value.consumers = [
            SimpleNamespace(paths=object(), selection=selected)
        ]
        changed = self.fields.copy()
        changed[4] = "c" * 64
        with (
            patch(
                "branespace.app.runtime.desktop.inputs_windows.shared_directory", return_value=True
            ),
            patch.object(registrations, "registered_consumers", return_value=scope) as private,
            patch.object(
                registrations.windows,
                "_task_executable",
                return_value=application / "bin/BranespaceService.exe",
            ),
            patch.object(
                registrations, "_registration_facts", return_value=tuple(self.fields[:-1])
            ),
            self.assertRaisesRegex(DesktopServiceError, "registration_changed"),
            registrations.registered_package_consumers(
                anchor, application, (("\n".join(changed) + "\n").encode(),)
            ),
        ):
            self.fail("Changed selection passed exact private matching")
        private.assert_called_once_with(anchor, application)

    def test_response_is_only_digest_of_public_request_after_exact_current_inventory(self):
        anchor = object()
        scope = MagicMock()
        with (
            patch.object(
                registrations, "_package_owner_records", return_value=(anchor, (self.body,))
            ),
            patch.object(
                registrations, "registered_package_consumers", return_value=scope
            ) as match,
        ):
            result = registrations.inspect_package_owner(
                Path("/shared/application"), self.header + self.body
            )
        match.assert_called_once_with(anchor, Path("/shared/application"), (self.body,))
        scope.__enter__.return_value.require_current.assert_called_once_with()
        self.assertEqual(result, b"1\n" + hashlib.sha256(self.body).hexdigest().encode() + b"\n")

    def test_no_success_for_changed_currentness(self):
        scope = MagicMock()
        scope.__enter__.return_value.require_current.side_effect = DesktopServiceError(
            "registration_changed"
        )
        with (
            patch.object(
                registrations, "_package_owner_records", return_value=(object(), (self.body,))
            ),
            patch.object(registrations, "registered_package_consumers", return_value=scope),
            self.assertRaisesRegex(DesktopServiceError, "registration_changed"),
        ):
            registrations.inspect_package_owner(
                Path("/shared/application"), self.header + self.body
            )

    def test_preflight_binds_installed_path_candidate_and_owner_records(self):
        anchor = SimpleNamespace(home=Path("/private/instance"))
        candidate = Path("/shared/candidate")
        spec, scope = object(), MagicMock()
        scope.__enter__.return_value = (MagicMock(), ())
        body = b"/shared/installed\n" + self.body
        with (
            patch.object(
                registrations, "_package_owner_records", return_value=(anchor, (self.body,))
            ) as records,
            patch("branespace.app.runtime.desktop.application.app_spec", return_value=spec) as app,
            patch(
                "branespace.app.runtime.custody.direct_update.inspect_package_update",
                return_value=scope,
            ) as inspect,
        ):
            result = registrations.inspect_package_owner(
                candidate, b"branespace.package_owner_preflight.v1\n" + body, preflight=True
            )
        records.assert_called_once_with(self.body)
        app.assert_called_once_with(candidate, anchor.home)
        self.assertEqual(
            inspect.call_args.args, (anchor, Path("/shared/installed"), spec, (self.body,))
        )
        scope.__enter__.return_value[0].require_current.assert_called_once_with()
        self.assertEqual(result, b"1\n" + hashlib.sha256(body).hexdigest().encode() + b"\n")

    def test_preflight_has_no_success_when_private_storage_inspection_fails(self):
        with (
            patch.object(
                registrations,
                "_package_owner_records",
                return_value=(SimpleNamespace(home=Path("/private")), (self.body,)),
            ),
            patch("branespace.app.runtime.desktop.application.app_spec"),
            patch(
                "branespace.app.runtime.custody.direct_update.inspect_package_update",
                side_effect=DesktopServiceError("update_postponed"),
            ),
            self.assertRaisesRegex(DesktopServiceError, "update_postponed"),
        ):
            registrations.inspect_package_owner(
                Path("/candidate"),
                b"branespace.package_owner_preflight.v1\n/installed\n" + self.body,
                preflight=True,
            )

    def test_private_scratch_uses_native_account_paths_and_restores_process_state(self):
        prior_tempdir = tempfile.tempdir
        with (
            patch.dict(os.environ, {"TEMP": "/untrusted", "TMP": "/other"}),
            patch.object(registrations.windows, "private_directory") as prepare,
            patch.object(registrations.windows, "retained_directory") as retain,
            patch.object(Path, "rmdir") as remove,
        ):
            with (
                self.assertRaisesRegex(RuntimeError, "fixture"),
                registrations._owner_preflight_temporary(),
            ):
                path = prepare.call_args.args[0]
                self.assertEqual(path.parent, self.local / "branespace/temporary")
                self.assertTrue(path.name.startswith("package-preflight-"))
                self.assertEqual(os.environ["TEMP"], str(path))
                self.assertEqual(os.environ["TMP"], str(path))
                self.assertEqual(tempfile.tempdir, str(path))
                raise RuntimeError("fixture")
            self.assertEqual(os.environ["TEMP"], "/untrusted")
            self.assertEqual(os.environ["TMP"], "/other")
        self.assertEqual(tempfile.tempdir, prior_tempdir)
        prepare.assert_called_once_with(path, create=True)
        retain.assert_called_once_with(path)
        remove.assert_called_once_with()

    def test_oversized_wrong_header_and_non_bytes_never_parse_private_inventory(self):
        for raw in (
            self.header + b"x" * (512 * 1024 + 8192),
            b"unrecognized\n" + self.body,
            bytearray(self.header + self.body),
        ):
            with patch.object(registrations, "_package_owner_records") as parse:
                with self.assertRaises(DesktopServiceError):
                    registrations.inspect_package_owner(Path("/shared/application"), raw)
                parse.assert_not_called()


if __name__ == "__main__":
    unittest.main()
