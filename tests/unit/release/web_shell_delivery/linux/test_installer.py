import subprocess
import unittest

from tools.web_shell.delivery.linux_installer import OS_RELEASE_AWK, render_installer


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

    def test_os_release_selects_only_literal_unambiguous_distribution_identifiers(self):
        for source, expected in (
            ('NAME="Ubuntu"\nID=ubuntu\nVERSION_ID="24.04"\n', "ubuntu/24.04"),
            ("VERSION_ID='26.04'\nID=ubuntu\n", "ubuntu/26.04"),
            ("ID=debian\nVERSION_ID=13\n", "debian/13"),
            ("ID_LIKE=debian\nVERSION_ID=13\n", None),
            ('ID=ubuntu\nVERSION_ID="24.04\n', None),
            ("ID=ubuntu\nID=debian\nVERSION_ID=13\n", None),
            ("ID=ubuntu\nVERSION_ID=../another\n", None),
            ("ID=ubuntu\nVERSION_ID=$(uname)\n", None),
        ):
            with self.subTest(source=source):
                proc = subprocess.run(
                    ["awk", OS_RELEASE_AWK],
                    input=source,
                    text=True,
                    capture_output=True,
                    timeout=5,
                )
                self.assertEqual(proc.returncode, 0 if expected else 1)
                self.assertEqual(proc.stdout.strip(), expected or "")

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

    def test_scoped_release_pins_only_the_selected_distro_feeds(self):
        targets = ("ubuntu/26.04", "ubuntu/24.04")
        script = self.render(channel="production", apt_distributions=targets)
        self.assertIn("readonly APT_DISTRIBUTIONS='ubuntu/24.04 ubuntu/26.04'", script)
        self.assertNotIn("APT_OS_RELEASE_PARSER", script)
        self.assertEqual(self.run_script("--help", script=script).returncode, 0)
        for value in (("ubuntu/99.04",), ("ubuntu/24.04", "ubuntu/24.04"), ("../private",)):
            with self.subTest(value=value), self.assertRaises(ValueError):
                self.render(channel="production", apt_distributions=value)
        with self.assertRaises(ValueError):
            self.render(channel="staging", apt_distributions=targets)

    def test_actual_shell_selects_only_published_native_or_portable_feeds(self):
        for pins, manager, distro, expected in (
            ({"dnf_distributions": ("centos/10",)}, "apt", "ubuntu/24.04", None),
            ({"apt_distributions": ("ubuntu/24.04",)}, "dnf", "fedora/44", None),
            ({"dnf_distributions": ("centos/10",)}, "dnf", "centos/10", "dnf/centos/10/arm64"),
            (
                {"dnf_distributions": ("centos/10", "rhel/10.3"), "architecture": "x86_64"},
                "dnf",
                "rhel/10.3",
                "dnf/rhel/10.3/x86_64",
            ),
            (
                {"dnf_distributions": ("rhel/10.3",), "architecture": "x86_64"},
                "dnf",
                "centos/10",
                None,
            ),
            (
                {"dnf_distributions": ("rhel/10.3",), "architecture": "x86_64"},
                "dnf",
                "rhel/10.2",
                None,
            ),
            (
                {"apt_distributions": ("ubuntu/24.04",)},
                "apt",
                "ubuntu/24.04",
                "apt/ubuntu/24.04/arm64",
            ),
            ({"apt_distributions": ("ubuntu/24.04",)}, "apt", "ubuntu/26.04", None),
            ({"generic_feeds": ("apt",)}, "apt", "debian/13", "apt/arm64"),
            ({"generic_feeds": ("apt",)}, "dnf", "fedora/44", None),
            ({"generic_feeds": ("dnf5",)}, "dnf", "fedora/44", "dnf/arm64"),
            ({"generic_feeds": ("dnf5",)}, "dnf", "rhel/10", None),
            (
                {"dnf_distributions": ("centos/10",), "generic_feeds": ("dnf5",)},
                "dnf",
                "fedora/44",
                "dnf/arm64",
            ),
        ):
            with self.subTest(pins=pins, manager=manager, distro=distro):
                installer = self.render(channel="production", **pins)
                lines = [
                    line
                    for line in installer.splitlines()
                    if line.strip().startswith(("readonly ", "fail()"))
                ]
                selector = installer[
                    installer.index("    select_feed() {") : installer.index(
                        "    if command -v apt-get"
                    )
                ]
                label = "apt" if manager == "apt" else "dnf5"
                selected = f'select_feed {manager} "${manager.upper()}_DISTRIBUTIONS" {label}'
                script = "\n".join([*lines, selector, f'distro="{distro}"', selected])
                result = self.run_script(script=script)
                if expected is None:
                    self.assertNotEqual(result.returncode, 0)
                    self.assertIn("no published", result.stderr)
                    self.assertIn(distro, result.stderr)
                else:
                    self.assertEqual(result.returncode, 0, result.stderr)
                    self.assertEqual(result.stdout.strip(), expected)

    def test_generic_feeds_preserve_unscoped_defaults_and_reject_ambiguous_selection(self):
        self.assertIn("readonly GENERIC_FEEDS='apt dnf5'", self.render())
        self.assertIn("readonly GENERIC_FEEDS='apt dnf5'", self.render(channel="production"))
        for pins in (
            {"generic_feeds": ()},
            {"generic_feeds": ("unknown",)},
            {"generic_feeds": ("dnf5", "dnf5")},
            {"apt_distributions": ("ubuntu/24.04",), "generic_feeds": ("apt",)},
        ):
            with self.subTest(pins=pins), self.assertRaises(ValueError):
                self.render(channel="production", **pins)
        with self.assertRaises(ValueError):
            self.render(generic_feeds=("dnf5",))

    def test_rejects_transport_and_configuration_injection(self):
        for scopes in (("rhel/10",), ("debian/13",), ("centos/10", "centos/10")):
            with self.subTest(scopes=scopes), self.assertRaises(ValueError):
                self.render(channel="production", dnf_distributions=scopes)
        with self.assertRaises(ValueError):
            self.render(channel="staging", dnf_distributions=("centos/10",))
        with self.assertRaises(ValueError):
            self.render(
                channel="production", dnf_distributions=("rhel/10.3",), architecture="arm64"
            )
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

    def test_enterprise_bootstrap_authenticates_and_uses_one_native_transaction_cache(self):
        script = self.render(channel="production", dnf_distributions=("centos/10",))
        self.assertIn("readonly DNF_DISTRIBUTIONS=centos/10", script)
        self.assertEqual(self.run_script("--help", script=script).returncode, 0)
        steps = [
            'rpm --dbpath "$work/rpm-keys" --import "$work/key.asc"',
            'repoquery --location --available "$name-$evr"',
            'rpmkeys --dbpath "$work/rpm-keys" --checksig "$candidate"',
            '"$dnf" -y --cacheonly "${cache_options[@]}" repository-packages',
        ]
        positions = [script.index(step) for step in steps]
        self.assertEqual(positions, sorted(positions))
        self.assertIn('install "$PACKAGE-$evr" "$helper-$evr"', script)
