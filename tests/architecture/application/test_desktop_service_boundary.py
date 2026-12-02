import ast
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]


class DesktopServiceBoundaryTests(unittest.TestCase):
    def test_update_discovery_cannot_supply_installation_or_signing_authority(self):
        adr = " ".join(
            (
                ROOT
                / "docs/adr/decisions/surfaces"
                / "ADR-162-durable-browser-profile-shell-binding-and-stable-installed-origin-boundary.md"
            )
            .read_text()
            .split()
        )
        for clause in (
            "Owner-approved update discovery amendment, 2026-10-21",
            "configured by the installation owner",
            "A downloaded index cannot nominate commands",
            "Checking neither downloads candidate code nor stops Core",
            "Changed manager selection requires a fresh proposal",
            "protected installed application binds the native distribution and release",
            "can discover only portable offers",
            "Ordinary browser requests gain no installation authority",
            "neither cryptographic freshness nor rollback prevention",
            "Scheduled checks and unattended installation remain separate decisions",
        ):
            self.assertIn(clause, adr)
        self.assertIn(
            "2026-10-21 update discovery amendment", (ROOT / "docs/adr/README.md").read_text()
        )
        self.assertIn(
            "accepted application update discovery boundary",
            (ROOT / ".github/SECURITY.md").read_text(),
        )

    def test_linux_repository_trust_keeps_native_and_instance_authorities_separate(self):
        adr = " ".join(
            (
                ROOT
                / "docs/adr/decisions/surfaces"
                / "ADR-162-durable-browser-profile-shell-binding-and-stable-installed-origin-boundary.md"
            )
            .read_text()
            .split()
        )
        for clause in (
            "Owner-approved Linux acquisition amendment, 2026-10-19",
            "Staging and production use distinct keys, feeds and pinned fingerprints",
            "A feed cannot nominate a replacement root",
            "repository-scoped Signed-By",
            "both signed repository metadata and RPM package signatures",
            "A required refresh failure stops acquisition",
            "Repository eligibility is scoped to Branespace package names",
            "acquisition grants no instance creation, database choice",
            "normal-update custody still apply",
            "the exact version, release and architecture of `branespace-dnf4-transaction`",
            "Both packages require the existing Branespace production signing key",
            "current RPM database generation",
            "outstanding holds for explicit repair without replay",
            "A later optional `dnf remove branespace-dnf4-transaction` requires fresh proof",
        ):
            self.assertIn(clause, adr)
        self.assertIn(
            "2026-10-19 Linux acquisition amendment", (ROOT / "docs/adr/README.md").read_text()
        )
        self.assertIn("2026-11-30 DNF4 amendment", (ROOT / "docs/adr/README.md").read_text())
        self.assertIn(
            "Failed refresh stops acquisition without stale-cache success",
            " ".join((ROOT / ".github/SECURITY.md").read_text().split()),
        )

    def test_windows_distribution_preserves_publisher_and_private_instance_boundaries(self):
        adr = " ".join(
            (
                ROOT
                / "docs/adr/decisions/surfaces"
                / "ADR-162-durable-browser-profile-shell-binding-and-stable-installed-origin-boundary.md"
            )
            .read_text()
            .split()
        )
        for clause in (
            "Owner-approved Windows distribution amendment, 2026-10-20",
            "Windows Authenticode verification and an owner-configured allowed signing identity",
            "An authenticated manifest binds the complete payload bytes",
            "disposable test keys cannot authorize production",
            "never a downloaded feed decision",
            "owned by Administrators or SYSTEM",
            "Reject writable-by-ordinary-user ancestors or contents",
            "Instance data, credentials, selections, locks, service records and recovery state",
            "outside Chocolatey's replaceable recipe directory",
            "forceful termination is not idle readiness",
            "not release qualification, certificate purchases or public publication",
        ):
            self.assertIn(clause, adr)
        self.assertIn(
            "2026-10-20 Windows distribution amendment", (ROOT / "docs/adr/README.md").read_text()
        )
        self.assertIn(
            "accepted Windows distribution boundary", (ROOT / ".github/SECURITY.md").read_text()
        )

    def test_windows_native_control_admission_retains_existing_authority(self):
        adr = " ".join(
            (
                ROOT
                / "docs/adr/decisions/surfaces"
                / "ADR-162-durable-browser-profile-shell-binding-and-stable-installed-origin-boundary.md"
            )
            .read_text()
            .split()
        )
        for clause in (
            "Owner-approved Windows amendment, 2026-10-15",
            "protected explicit current-user DACL",
            "remote-client rejection and first-server-instance exclusion",
            "Both endpoints verify their connected peer",
            "clients confer no impersonation authority",
            "uncertain mutations are never automatically retried",
            "ADR-164's settlement, generation and recovery rules",
            "the browser proof and closed control protocol are unchanged",
        ):
            self.assertIn(clause, adr)
        self.assertNotIn("Windows equivalent deferred", adr)
        self.assertIn(
            "ADR-162's 2026-10-15 amendment admits protected Windows",
            (
                ROOT / "docs/adr/companions/2026-09-05-local-shell-browser-binding-v2-contract.md"
            ).read_text(),
        )
        self.assertIn("Windows native-control amendment", (ROOT / "docs/adr/README.md").read_text())
        self.assertIn(
            "Windows native-control boundary requires local-only named pipes",
            (ROOT / ".github/SECURITY.md").read_text(),
        )

    def test_shared_application_reads_preserve_private_service_and_replacement_custody(self):
        adr = " ".join(
            (
                ROOT
                / "docs/adr/decisions/surfaces"
                / "ADR-162-durable-browser-profile-shell-binding-and-stable-installed-origin-boundary.md"
            )
            .read_text()
            .split()
        )
        for clause in (
            "Owner-approved ownership amendment, 2026-10-15",
            "current-user or root ownership",
            "private current-user custody",
            "root ownership is not download authentication",
            "continues to refuse shared/package application paths",
        ):
            self.assertIn(clause, adr)
        self.assertIn(
            "shared application inputs amendment", (ROOT / "docs/adr/README.md").read_text()
        )
        self.assertIn(
            "Private instance/service readers keep current-user custody",
            (ROOT / ".github/SECURITY.md").read_text(),
        )
        desktop = ROOT / "branespace/app/runtime/desktop"
        consumers = set()
        for path in desktop.glob("*.py"):
            for node in ast.walk(ast.parse(path.read_text())):
                if (
                    isinstance(node, ast.ImportFrom)
                    and node.level == 1
                    and (
                        node.module == "inputs"
                        or (
                            node.module is None
                            and any(alias.name == "inputs" for alias in node.names)
                        )
                    )
                ):
                    consumers.add(path.name)
                    if path.name == "replacement.py":
                        self.assertIsNone(node.module)
                        self.assertEqual(
                            [a.asname for a in node.names if a.name == "inputs"], [None]
                        )
        self.assertEqual(
            consumers,
            {
                "application.py",
                "bundles.py",
                "catalog.py",
                "launchd.py",
                "replacement.py",
                "systemd.py",
            },
        )
        # A legacy workspace review may read only the candidate's public signing metadata.
        replacement = ast.parse((desktop / "replacement.py").read_text())
        references = [
            n for n in ast.walk(replacement) if isinstance(n, ast.Name) and n.id == "inputs"
        ]
        self.assertEqual(len(references), 1)
        verifier = next(
            node
            for node in replacement.body
            if isinstance(node, ast.FunctionDef) and node.name == "_verify_legacy_applications"
        )
        self.assertEqual(
            [
                ast.unparse(node)
                for node in ast.walk(verifier)
                if isinstance(node, ast.Call)
                and isinstance(node.func, ast.Attribute)
                and node.func.value is references[0]
            ],
            ["inputs.read_bytes(worker / 'Contents/Info.plist')"],
        )
        bundle_tree = ast.parse((desktop / "bundles.py").read_text())
        # The package participant needs only a root-owned read. Keep shared
        # admission out of personal fingerprint/copy/exchange implementations.
        shared_readers = {
            function.name
            for function in bundle_tree.body
            if isinstance(function, ast.FunctionDef)
            and any(
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Name)
                and node.func.id == "application_directory"
                for node in ast.walk(function)
            )
        }
        self.assertEqual(shared_readers, {"shared_fingerprint"})

    def test_versioned_runtime_support_preserves_legacy_authority_and_ownership(self):
        adr = (
            ROOT
            / "docs/adr/ADR-126-separately-pinned-web-shell-artifact-and-loopback-proxy-boundary.md"
        ).read_text()
        for clause in (
            "2026-10-15",
            "existing v1 records keep exact-host semantics",
            "No user",
            "Qualification must substantiate",
            "glibc does not",
            "Build-host Node coordinates",
            "ADR-175",
        ):
            self.assertIn(clause, adr)
        source = (ROOT / "branespace/app/runtime/web_shell/runtime_support.py").read_text()
        imports = [
            node.module for node in ast.walk(ast.parse(source)) if isinstance(node, ast.ImportFrom)
        ]
        self.assertFalse(
            any(
                value and (value.startswith("tools") or value.startswith("shell"))
                for value in imports
            )
        )
        shell_source = (ROOT / "shell/runtime/_web_shell_artifact.py").read_text()
        self.assertIn("profile_sha256", shell_source)
        self.assertNotIn("import branespace", shell_source)
        self.assertIn(
            "authenticated OS/ABI support bounds", (ROOT / "docs/adr/README.md").read_text()
        )

    def test_login_startup_has_no_browser_pairing_or_storage_setup_consumer(self):
        path = ROOT / "branespace/app/runtime/desktop/runner.py"
        source = path.read_text()
        tree = ast.parse(source)
        imports = [node.module for node in ast.walk(tree) if isinstance(node, ast.ImportFrom)]
        self.assertNotIn("webbrowser", imports)
        self.assertNotIn("branespace.app.server.application.storage_setup", imports)
        self.assertIn("trusted_launch_sink=_deny_launch", source)
        self.assertNotIn("setup_launch_sink=", source)
        self.assertIn("selection.require_runtime()", source)

    def test_accepted_login_amendment_retains_authority_and_canonical_boundaries(self):
        adr = (
            ROOT
            / "docs/adr/decisions/surfaces"
            / "ADR-162-durable-browser-profile-shell-binding-and-stable-installed-origin-boundary.md"
        )
        source = " ".join(adr.read_text().split())
        for clause in (
            "2026-10-14",
            "OS-user login",
            "exact release",
            "bounded outer",
            "Automatic startup",
            "pairing",
            "initializes storage",
            "operational",
        ):
            self.assertIn(clause, source)
        register = (ROOT / "docs/adr/README.md").read_text()
        self.assertIn("owner-approved 2026-10-14 in-place amendment", register)

    def test_app_update_reregistration_retains_independent_storage_and_startup_authority(self):
        adr = (
            ROOT
            / "docs/adr/decisions/surfaces"
            / "ADR-162-durable-browser-profile-shell-binding-and-stable-installed-origin-boundary.md"
        )
        text = " ".join(adr.read_text().split())
        for clause in (
            "binds the inspected old and replacement selections",
            "Ordinary Open/Start cannot clear this update hold",
            "selected-storage admission",
            "Re-registration grants no download trust",
            "Standalone re-registration remains a distinct explicit native operation",
        ):
            self.assertIn(clause, text)
        self.assertIn("re-registration clarification", (ROOT / "docs/adr/README.md").read_text())

    def test_normal_updates_retain_work_storage_and_package_ownership(self):
        decisions = ROOT / "docs/adr/decisions"
        runtime = " ".join(
            (
                decisions
                / "surfaces"
                / "ADR-162-durable-browser-profile-shell-binding-and-stable-installed-origin-boundary.md"
            )
            .read_text()
            .split()
        )
        storage = " ".join(
            (decisions / "substrate" / "ADR-175-startup-selected-core-storage-adapters.md")
            .read_text()
            .split()
        )
        for clause in (
            "Owner-approved normal update amendment, 2026-10-16",
            "Amended by ADR-175 on 2026-10-16",
            "forceful shutdown is not readiness",
            "Busy, unreachable or unknown active consumers postpone before mutation",
            "before loading replaceable code",
            "pending record surviving hook gaps and reboot",
            "Only verified completion or explicit repair clears that hold",
            "neither execute user-supplied commands nor load candidate Python as root",
            "restart only previously running instances",
            "Turning it off retains update participation and removes the login job",
            "Enrollment alone grants no storage maintenance or service startup",
            "No second approval or manual Resume is required for compatible success",
            "Private instance data remains until a separate explicit deletion action",
        ):
            self.assertIn(clause, runtime)
        for clause in (
            "ADR-162 normal updates may delegate exact compatible admission",
            "for the same provider/destination/namespace/store",
            "Before file replacement, bind old/verified candidate artifacts, "
            "forward scope, compatibility and recovery prerequisites",
            "Maintenance exclusion and canonical receipts remain",
            "success needs no extra confirmation or Resume",
            "destructive/incompatible/unknown migration, missing maintenance authority "
            "or unavailable storage require guided recovery",
            "No downgrade, restoration or uncertain replay is delegated",
            "Managed maintenance retains ADR-174's independent operator, drain and transaction barrier",
        ):
            self.assertIn(clause, storage)
        self.assertIn(
            "owner-approved normal update amendment", (ROOT / "docs/adr/README.md").read_text()
        )
        self.assertIn("approved normal update boundary", (ROOT / ".github/SECURITY.md").read_text())

    def test_prepared_tls_defaults_are_explicit_at_every_python_child_boundary(self):
        for relative in (
            "desktop/tls.py",
            "agent_worker/session.py",
            "computer/process.py",
            "managed/issuer_transport.py",
            "web_shell/processes.py",
        ):
            with self.subTest(relative=relative):
                self.assertIn(
                    "bundled_tls_environment(",
                    (ROOT / "branespace/app/runtime" / relative).read_text(),
                )
        source = (ROOT / "branespace/__main__.py").read_text()
        self.assertLess(source.index("configure_bundled_tls()"), source.index("import main"))
        continuation = (ROOT / "branespace/app/runtime/custody/native_resume.py").read_text()
        self.assertLess(
            continuation.index("configure_bundled_tls()"),
            continuation.index("raise SystemExit(main())"),
        )
        self.assertIn("pinned public TLS roots", (ROOT / "docs/adr/README.md").read_text())

    def test_local_file_replacement_has_separate_explicit_authority_and_no_storage_owner(self):
        adr = (
            ROOT
            / "docs/adr/decisions/surfaces"
            / "ADR-162-durable-browser-profile-shell-binding-and-stable-installed-origin-boundary.md"
        ).read_text()
        for clause in (
            "distinct explicit native operation",
            "registered personal instance",
            "unknown active consumers",
            "uncertain exchange is never blindly repeated",
            "retained binaries are not database rollback",
        ):
            self.assertIn(clause, adr)
        source = (ROOT / "branespace/app/runtime/desktop/replacement.py").read_text()
        self.assertNotIn("select_core_storage", source)
        self.assertNotIn("launch_web_shell", source)
        self.assertNotIn("write_bytes(paths.selection", source)

    def test_application_acquisition_cannot_borrow_plugin_or_installation_authority(self):
        adr = " ".join(
            (
                ROOT
                / "docs/adr/decisions/surfaces"
                / "ADR-162-durable-browser-profile-shell-binding-and-stable-installed-origin-boundary.md"
            )
            .read_text()
            .split()
        )
        for clause in (
            "Owner-approved download amendment",
            "Before any candidate code executes",
            "owner-pinned team and application identity",
            "initial trust inputs",
            "distinct from the website and ADR-176's plugin publisher",
            "Acquisition does not grant installation ownership",
            "The browser companion is unchanged",
        ):
            self.assertIn(clause, adr)
        plugin_adr = (
            ROOT
            / "docs/adr/decisions/extensions"
            / "ADR-176-authenticated-registry-publication-and-local-package-acquisition.md"
        ).read_text()
        self.assertIn("Registry roots and signers cannot authorize app updates", plugin_adr)
        self.assertIn(
            "application acquisition amendment", (ROOT / "docs/adr/README.md").read_text()
        )
        self.assertIn("No verification", (ROOT / ".github/SECURITY.md").read_text())
