import subprocess
import unittest

from tools.web_shell.delivery.linux_installer import render_installer


class LinuxInstallerPreparationTests(unittest.TestCase):
    def render(self, **overrides):
        return render_installer(
            **{
                "channel": "staging",
                "base_url": "https://releases.example.test/linux",
                "fingerprint": "A" * 40,
                "architecture": "arm64",
                "release_version": "0.1.0rc1",
                "deb_version": "0.1.0~rc1-1",
                "rpm_version": "0.1.0",
                "rpm_release": "0.1.rc1",
                **overrides,
            }
        )

    def run_script(self, *arguments, script=None):
        return subprocess.run(
            ["/bin/bash", "-s", "--", *arguments],
            input=script or self.render(),
            text=True,
            capture_output=True,
            timeout=5,
        )

    def test_complete_script_parses_and_help_identifies_exact_selection(self):
        script = self.render()
        parsed = subprocess.run(["/bin/bash", "-n"], input=script, text=True, capture_output=True)
        self.assertEqual(parsed.returncode, 0, parsed.stderr)
        result = self.run_script("--help")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("0.1.0rc1 (staging, arm64)", result.stdout)
        self.assertNotIn("# RELEASE_PINS", script)

    def test_omitted_wrong_or_extra_version_arguments_stop_before_system_access(self):
        for args in (
            (),
            ("--version", "latest"),
            ("--version", "0.1.0rc1", "extra"),
            ("--help", "extra"),
        ):
            with self.subTest(args=args):
                result = self.run_script(*args)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("Specify --version 0.1.0rc1", result.stderr)

    def test_incomplete_piped_download_cannot_execute_a_partial_installer(self):
        script = self.render().split("    work=$(mktemp", 1)[0]
        result = self.run_script("--version", "0.1.0rc1", script=script)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("syntax error", result.stderr)
        self.assertNotIn("installation stopped", result.stderr)

    def test_rejects_unpinned_or_ambiguous_trust_inputs(self):
        invalid = (
            {"channel": "latest"},
            {"fingerprint": "A" * 16},
            {"fingerprint": "a" * 40},
            {"fingerprint": "A" * 40 + "\n"},
            {"architecture": "i386"},
            {"package": "bash"},
            {"package": "branespace-rd", "channel": "production"},
        )
        for value in invalid:
            with self.subTest(value=value), self.assertRaises(ValueError):
                self.render(**value)

    def test_rejects_transport_and_configuration_injection(self):
        for url in (
            "http://example.test/linux",
            "https://user:password@example.test/linux",
            "https://example.test:8443/linux",
            "https://example.test/linux?channel=latest",
            "https://example.test/linux#pin",
            "https://example.test/../linux",
            "https://example.test/%0aenabled=0",
            "https://example.test/linux\nother",
            "https://example.test/$basearch",
            "https://example.test/linux/",
        ):
            with self.subTest(url=url), self.assertRaises(ValueError):
                self.render(base_url=url)
        for field in ("release_version", "deb_version", "rpm_version", "rpm_release"):
            for value in ("", "latest", "0.1;touch /tmp/unwanted", "0.1\n", "--nogpgcheck"):
                with self.subTest(field=field, value=value), self.assertRaises(ValueError):
                    self.render(**{field: value})
