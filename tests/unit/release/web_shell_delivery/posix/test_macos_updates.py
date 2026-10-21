"""Native update selection and acquisition, using disposable inputs only."""

import copy
import hashlib
import json
import os
import plistlib
import subprocess
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from branespace.app.runtime.inspection import application_updates as updates
from tests.unit.app.inspection import test_application_updates as update_fixtures
from tests.unit.app.inspection.test_application_updates import (
    HOST,
    configured,
    encoded,
    index,
    release,
)
from tests.unit.release.web_shell_delivery.posix.fixtures import NativeApplicationGuardFixture
from tools.web_shell.distribution import desktop_app


class DistributionPreparationTests(unittest.TestCase):
    def setUp(self):
        self.resources, self.configuration, self.distribution = configured(self)
        self.coordinates = SimpleNamespace(
            architecture="arm64",
            version="1.0.0",
            bundle_build=1,
            compatibility_sha256=self.configuration["compatibility_sha256"],
        )
        self.options = {
            key: self.configuration[key]
            for key in ("origin", "channel", "track", "installation_owner")
        }
        (self.resources / "distribution.json").unlink()

    def test_optional_distribution_never_invents_a_default_network_destination(self):
        desktop_app.write_distribution(self.resources, self.coordinates, None)
        self.assertFalse((self.resources / "distribution.json").exists())

    def test_explicit_configuration_is_bound_to_the_actual_release_and_not_overwritten(self):
        desktop_app.write_distribution(self.resources, self.coordinates, self.options)
        actual = updates.read_distribution(self.resources)
        self.assertEqual(actual.version, self.coordinates.version)
        self.assertEqual(actual.compatibility_sha256, self.coordinates.compatibility_sha256)
        self.assertEqual(actual.origin, self.options["origin"])
        self.assertEqual((self.resources / "distribution.json").stat().st_mode & 0o777, 0o600)
        with self.assertRaises(FileExistsError):
            desktop_app.write_distribution(self.resources, self.coordinates, self.options)

    def test_incomplete_configuration_and_inconsistent_release_fail_preparation(self):
        with self.assertRaises(desktop_app.AppBuildError):
            desktop_app.write_distribution(
                self.resources, self.coordinates, {"origin": "https://example.test"}
            )
        self.assertFalse((self.resources / "distribution.json").exists())
        self.coordinates.version = "99.0.0"
        with self.assertRaises(desktop_app.AppBuildError):
            desktop_app.write_distribution(self.resources, self.coordinates, self.options)


PROBE = r"""
import Foundation
@main struct Probe {
    static func main() throws {
        if CommandLine.arguments[1] == "stream" {
            let input = try FileHandle(forReadingFrom: URL(fileURLWithPath: CommandLine.arguments[2]))
            let output = try FileHandle(forWritingTo: URL(fileURLWithPath: CommandLine.arguments[3]))
            do {
                try DesktopUpdateCandidate.captureResponse(input, to: output,
                    expectedBytes: Int(CommandLine.arguments[4])!)
                print("accepted")
            } catch { print("rejected") }
            return
        }
        if CommandLine.arguments[1] == "capture" {
            let strings = CommandLine.arguments.dropFirst(2).map { strdup($0)! }
            defer { strings.forEach { free($0) } }
            let result = strings.map { UnsafePointer<CChar>($0) as UnsafePointer<CChar>? }.withUnsafeBufferPointer {
                branespace_macos_acquire_update_image(Int32($0.count), $0.baseAddress)
            }
            print(result)
            return
        }
        let data = FileHandle.standardInput.readDataToEndOfFile()
        let input = try JSONSerialization.jsonObject(with: data) as! [String: Any]
        var output: [String: Any] = ["accepted": false]
        do {
            let candidate = try DesktopUpdateCandidate(selection: input["selection"] as! [String: Any],
                proposal: input["proposal"] as! String,
                resources: URL(fileURLWithPath: input["resources"] as! String), info: input["info"] as! [String: Any])
            output = ["accepted": true, "arguments": candidate.handoffArguments, "curl": candidate.curlArguments,
                      "distribution": candidate.expectedDistribution]
            if let application = input["application"] as? String {
                output["candidate_matches"] = try candidate.acceptsApplication(URL(fileURLWithPath: application))
            }
            if let arguments = input["handoff"] as? [String],
               let distribution = input["distribution"] as? [String: Any] {
                output["handoff_matches"] = DesktopUpdateCandidate.acceptsHandoff(arguments,
                    distribution: distribution, info: input["info"] as! [String: Any])
            }
        } catch { }
        let encoded = try JSONSerialization.data(withJSONObject: output, options: [.sortedKeys])
        print(String(data: encoded, encoding: .utf8)!)
    }
}
"""


@unittest.skipUnless(sys.platform == "darwin", "actual native macOS updater")
class MacNativeUpdateTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        NativeApplicationGuardFixture.setUpClass.__func__(cls)
        root = Path(cls.build.name)
        source = Path(desktop_app.__file__).parent.parent
        probe = root / "UpdateProbe.swift"
        probe.write_text(PROBE)
        cls.probe = root / "native-update-probe"
        result = subprocess.run(
            [
                "/usr/bin/xcrun",
                "swiftc",
                "-swift-version",
                "5",
                "-parse-as-library",
                "-lc++",
                "-module-cache-path",
                str(root / "module-cache"),
                "-import-objc-header",
                str(source / "native/application_lease.h"),
                *map(str, sorted(root.glob("*.o"))),
                str(source / "delivery/MacOSUpdate.swift"),
                str(probe),
                "-o",
                str(cls.probe),
            ],
            capture_output=True,
            timeout=60,
        )
        if result.returncode:
            raise RuntimeError(result.stderr.decode())

    def setUp(self):
        self.resources, self.config, self.distribution = configured(self)
        self.offered = release()
        with (
            patch.object(updates.runtime_support, "current_host", return_value=HOST),
            patch.object(updates, "fetch_index", return_value=index(self.offered)),
        ):
            observation = updates.check(self.resources)
            selected = updates.select_update(
                self.resources, expected_proposal=observation["proposal_sha256"]
            )
        self.payload = {
            "selection": selected,
            "proposal": observation["proposal_sha256"],
            "resources": str(self.resources),
            "info": {"BranespaceDeveloperTeamID": "TESTTEAM01"},
        }

    def observe(self, payload=None):
        result = subprocess.run(
            [str(self.probe), "select"],
            input=encoded(payload or self.payload),
            capture_output=True,
            timeout=5,
            env={"PATH": "/usr/bin:/bin"},
        )
        self.assertEqual(result.returncode, 0, result.stderr.decode())
        return json.loads(result.stdout)

    def test_actual_core_selection_composes_with_native_trust_and_restricted_download(self):
        result = self.observe()
        self.assertTrue(result["accepted"])
        self.assertEqual(result["arguments"][7], "TESTTEAM01")
        self.assertEqual(result["distribution"]["version"], self.offered["version"])
        self.assertEqual(result["distribution"]["revision"], self.offered["revision"])
        args = result["curl"]
        self.assertEqual(args[0], "--disable")
        for key, value in {
            "--proto": "=https",
            "--max-time": "300",
            "--retry": "0",
            "--noproxy": "*",
            "--max-filesize": "1000",
            "--output": "-",
        }.items():
            self.assertEqual(args[args.index(key) + 1], value)
        self.assertFalse(set(args) & {"--location", "-L", "--insecure", "-k", "--netrc"})
        self.assertEqual(args[-1], self.config["origin"] + self.offered["delivery"]["path"])

    def test_changed_observation_configuration_and_missing_owner_signer_prevent_acquisition(self):
        for field, value in [
            ("proposal_sha256", "0" * 64),
            ("configuration_sha256", "0" * 64),
            ("status", "available"),
            ("state", "update_check"),
        ]:
            payload = copy.deepcopy(self.payload)
            payload["selection"][field] = value
            with self.subTest(field=field):
                self.assertFalse(self.observe(payload)["accepted"])
        for info in ({}, {"BranespaceDeveloperTeamID": "INVALID!"}):
            payload = copy.deepcopy(self.payload)
            payload["info"] = info
            self.assertFalse(self.observe(payload)["accepted"])
        (self.resources / "distribution.json").write_bytes(
            encoded(self.config | {"channel": "production"})
        )
        self.assertFalse(self.observe()["accepted"])

    def test_remote_origin_manager_paths_and_malformed_sizes_do_not_reach_downloader(self):
        changes = [
            (("distribution", "origin"), "https://elsewhere.example"),
            (("distribution", "installation_owner"), "homebrew"),
            (("candidate", "installation_owner"), "homebrew"),
            (("candidate", "delivery", "path"), "/downloads/../outside"),
            (("candidate", "delivery", "path"), "/downloads/with?query"),
            (("candidate", "delivery", "bytes"), True),
            (("candidate", "delivery", "bytes"), 0),
            (("candidate", "delivery", "bytes"), 2147483649),
            (("candidate", "revision"), True),
            (("candidate", "revision"), 1.5),
            (("candidate", "compatibility_sha256"), "a" * 64),
        ]
        for keys, value in changes:
            payload = copy.deepcopy(self.payload)
            target = payload["selection"]
            for key in keys[:-1]:
                target = target[key]
            target[keys[-1]] = value
            with self.subTest(keys=keys, value=value):
                self.assertFalse(self.observe(payload)["accepted"])

    def test_authenticated_candidate_must_retain_distribution_and_handoff_coordinates(self):
        accepted = self.observe()
        target = self.resources.parent / "Candidate.app"
        content = target / "Contents"
        (content / "Resources").mkdir(parents=True)
        distribution = accepted["distribution"]
        info = {
            "BranespaceDeveloperTeamID": "TESTTEAM01",
            "BranespaceReleaseVersion": self.offered["version"],
            "CFBundleVersion": str(self.offered["revision"]),
            "BranespaceArchitecture": "arm64",
            "BranespaceCompatibilitySHA256": self.offered["compatibility_sha256"],
        }
        (content / "Info.plist").write_bytes(plistlib.dumps(info))
        path = content / "Resources/distribution.json"
        path.write_bytes(encoded(distribution))
        payload = self.payload | {
            "application": str(target),
            "info": info,
            "distribution": distribution,
            "handoff": accepted["arguments"],
        }
        self.assertTrue(self.observe(payload)["candidate_matches"])
        self.assertTrue(self.observe(payload)["handoff_matches"])
        for key, value in [
            ("channel", "production"),
            ("track", "preview"),
            ("installation_owner", "homebrew"),
            ("version", "9.9.9"),
            ("revision", 9),
            ("compatibility_sha256", "sha256:" + "f" * 64),
        ]:
            path.write_bytes(encoded(distribution | {key: value}))
            with self.subTest(key=key):
                self.assertFalse(self.observe(payload)["candidate_matches"])
        path.write_bytes(encoded(distribution))
        for position in range(9):
            changed = accepted["arguments"].copy()
            changed[position] += "x"
            with self.subTest(position=position):
                self.assertFalse(self.observe(payload | {"handoff": changed})["handoff_matches"])

    def test_native_download_stream_is_bounded_and_requires_exact_bytes_and_http_success(self):
        root = self.resources.parent
        data = b"bounded bytes " * 20000
        incoming, outgoing = root / "response", root / "captured"
        for label, body in (
            ("complete", data + b"200"),
            ("truncated", data[:-1] + b"200"),
            ("oversize", data + b"extra200"),
            ("redirect", data + b"302"),
            ("failed", data + b"500"),
        ):
            incoming.write_bytes(body)
            outgoing.write_bytes(b"")
            result = subprocess.run(
                [str(self.probe), "stream", str(incoming), str(outgoing), str(len(data))],
                capture_output=True,
                timeout=5,
            )
            with self.subTest(label=label):
                self.assertEqual(result.returncode, 0, result.stderr.decode())
                self.assertEqual(
                    result.stdout.strip(), b"accepted" if label == "complete" else b"rejected"
                )
                self.assertLessEqual(outgoing.stat().st_size, len(data))
                if label == "complete":
                    self.assertEqual(outgoing.read_bytes(), data)

    def test_actual_system_downloader_keeps_https_and_does_not_follow_redirects(self):
        fixture = update_fixtures.UpdateHttpsTests("runTest")
        self.addCleanup(fixture.doCleanups)
        fixture.setUp()
        self.config["origin"] = fixture.origin
        (self.resources / "distribution.json").write_bytes(encoded(self.config))
        with (
            patch.object(updates.runtime_support, "current_host", return_value=HOST),
            patch.object(updates, "fetch_index", return_value=index(self.offered)),
        ):
            proposal = updates.check(self.resources)["proposal_sha256"]
            self.payload.update(
                proposal=proposal,
                selection=updates.select_update(self.resources, expected_proposal=proposal),
            )
        args = self.observe()["curl"]
        fixture.body = b"x" * self.offered["delivery"]["bytes"]
        # First use the production system trust unchanged. The disposable CA is
        # not installed in the OS and must fail before any HTTP request arrives.
        failed = subprocess.run(
            ["/usr/bin/curl", *args],
            capture_output=True,
            timeout=8,
            env={"PATH": "/usr/bin:/bin", "LC_ALL": "C"},
        )
        self.assertNotEqual(failed.returncode, 0)
        self.assertEqual(fixture.requests, [])
        incoming, outgoing = (
            self.resources.parent / "tls-response",
            self.resources.parent / "tls-body",
        )
        for status in (200, 302):
            fixture.status = status
            fixture.requests.clear()
            # Trust only this test server in this subprocess; production neither
            # accepts a caller CA nor changes the machine's trust store.
            result = subprocess.run(
                ["/usr/bin/curl", *args, "--cacert", str(fixture.ca)],
                capture_output=True,
                timeout=8,
                env={"PATH": "/usr/bin:/bin", "LC_ALL": "C"},
            )
            self.assertEqual(result.returncode, 0, result.stderr.decode())
            self.assertEqual(len(fixture.requests), 1)
            self.assertEqual(fixture.requests[0][0], self.offered["delivery"]["path"])
            self.assertFalse(
                {"authorization", "cookie"} & {key.lower() for key in fixture.requests[0][1]}
            )
            incoming.write_bytes(result.stdout)
            outgoing.write_bytes(b"")
            captured = subprocess.run(
                [str(self.probe), "stream", str(incoming), str(outgoing), str(len(fixture.body))],
                capture_output=True,
                timeout=5,
            )
            self.assertEqual(captured.stdout.strip(), b"accepted" if status == 200 else b"rejected")
            if status == 200:
                self.assertEqual(outgoing.read_bytes(), fixture.body)

    def test_native_capture_rejects_unsigned_image_and_retains_inert_bytes(self):
        root = self.resources.parent
        image = root / "untrusted.dmg"
        image.write_bytes(b"Not a signed disk image; never execute this input.")
        workspace = root / "private-capture"
        workspace.mkdir(mode=0o700)
        arguments = [
            str(image),
            str(workspace),
            "TESTTEAM01",
            "1.1.0",
            "1",
            "arm64",
            "14.0",
            "30.0",
            "a" * 64,
            hashlib.sha256(image.read_bytes()).hexdigest(),
            str(image.stat().st_size),
        ]
        result = subprocess.run(
            [str(self.probe), "capture", *arguments], capture_output=True, timeout=15
        )
        self.assertEqual(result.stdout.strip(), b"0", result.stderr.decode())
        self.assertEqual((workspace / "release.dmg").read_bytes(), image.read_bytes())
        self.assertFalse((workspace / "application").exists())
        self.assertEqual((workspace / "release.dmg").stat().st_uid, os.getuid())


if __name__ == "__main__":
    unittest.main()
