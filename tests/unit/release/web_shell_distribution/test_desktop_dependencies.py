import contextlib
import copy
import importlib.util
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

from tests.unit.release.foundation.test_python_environment import (
    _core_wheel_bytes,
    _demo_wheel_bytes,
    _locked_wheel,
)
from tools.release_foundation.errors import ReleaseValidationError
from tools.web_shell.distribution import desktop_dependencies as dependencies


class DesktopDependencyPreparationTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()

    def plan(self):
        def wheel(name, version, requires=(), extras=()):
            return {
                "filename": f"{name}-{version}-py3-none-any.whl",
                "version": version,
                "python": ">=3.14",
                "requires": list(requires),
                "extras": list(extras),
            }

        return {
            "wheels": {
                "branespace": wheel(
                    "branespace", "0.1.0rc1", ['serverdep>=1; extra == "server"'], ["server"]
                ),
                "pip": wheel("pip", "26.1.1"),
                "serverdep": wheel("serverdep", "1.1"),
                "adapter": wheel("adapter", "2.0", ['native==3.0; extra == "speed"'], ["speed"]),
                "native": wheel("native", "3.0"),
            },
            "requirements": ["branespace[server]==0.1.0rc1", "pip==26.1.1", "adapter[speed]==2.0"],
        }

    def validate(self, plan):
        path = self.root / "plan.json"
        path.write_text(json.dumps(plan))
        # Unit-test the target-side closure algorithm with the test runner's
        # trusted pip parser. Real preparation separately uses hash-pinned pip.
        pip_root = Path(importlib.util.find_spec("pip").origin).parent.parent
        output = io.StringIO()
        with (
            patch.object(sys, "argv", ["validate", str(pip_root), str(path)]),
            patch.object(sys, "path", list(sys.path)),
            contextlib.redirect_stdout(output),
        ):
            exec(compile(dependencies._VALIDATE, "<dependency closure>", "exec"), {})
        return json.loads(output.getvalue())

    def test_closure_includes_server_extra_plugin_extra_and_transitive_requirements(self):
        self.assertEqual(self.validate(self.plan()), {"packages": 5, "requirements": 3})

    def test_missing_incompatible_or_extra_packages_are_rejected(self):
        for case in ("missing", "incompatible", "extra"):
            plan = self.plan()
            if case == "missing":
                del plan["wheels"]["native"]
            elif case == "incompatible":
                plan["requirements"][2] = "adapter[speed]>=99"
            else:
                plan["wheels"]["unrequested"] = copy.deepcopy(plan["wheels"]["native"])
                plan["wheels"]["unrequested"]["filename"] = "unrequested-3.0-py3-none-any.whl"
            with self.subTest(case=case), self.assertRaises(ValueError):
                self.validate(plan)

    def test_unknown_extra_wrong_python_and_wrong_native_tag_are_rejected(self):
        for case in ("extra", "python", "tag"):
            plan = self.plan()
            if case == "extra":
                plan["requirements"][2] = "adapter[typo]==2.0"
            elif case == "python":
                plan["wheels"]["adapter"]["python"] = ">=99"
            else:
                plan["wheels"]["adapter"]["filename"] = "adapter-2.0-cp399-cp399-win32.whl"
            with self.subTest(case=case), self.assertRaises(ValueError):
                self.validate(plan)

    def test_direct_urls_are_refused_even_in_inactive_optional_dependencies(self):
        for location in ("root", "metadata"):
            plan = self.plan()
            requirement = "remote @ https://example.invalid/archive.whl"
            if location == "root":
                plan["requirements"].append(requirement)
            else:
                plan["wheels"]["adapter"]["requires"].append(requirement + ' ; extra == "unused"')
            with self.subTest(location=location), self.assertRaisesRegex(ValueError, "direct-URL"):
                self.validate(plan)

    def test_inactive_platform_dependency_does_not_require_a_foreign_wheel(self):
        plan = self.plan()
        plan["wheels"]["adapter"]["requires"].append('foreign; python_version >= "99"')
        self.assertEqual(self.validate(plan)["packages"], 5)

    def test_pip_bootstrap_disables_global_site_and_user_configuration(self):
        config = self.root / "pip.conf"
        config.write_text("[global]\nfind-links = https://example.invalid/unwanted\n")
        pip_root = Path(importlib.util.find_spec("pip").origin).parent.parent
        # Substitute a system config path inside this disposable child only.
        # Merely using pip --isolated would still load that global configuration.
        setup = (
            "import sys;sys.path.insert(0,sys.argv[1]);"
            "import pip._internal.configuration as c;"
            f"c.get_configuration_files=lambda:{{c.kinds.GLOBAL:[{str(config)!r}],"
            "c.kinds.USER:[],c.kinds.SITE:[]};"
        )
        result = subprocess.run(
            [
                sys.executable,
                "-I",
                "-S",
                "-B",
                "-c",
                setup + dependencies._INSTALL,
                str(pip_root),
                "--isolated",
                "config",
                "list",
            ],
            cwd=self.root,
            env={"HOME": str(self.root), "PATH": os.defpath},
            capture_output=True,
            timeout=15,
            check=False,
        )
        self.assertEqual(result.returncode, 0, result.stderr.decode())
        self.assertNotIn(b"unwanted", result.stdout)

    def test_metadata_and_static_plugin_requirements_form_the_plan_without_imports(self):
        wheels = {
            "branespace": _locked_wheel("branespace", "0.1.0rc1", _core_wheel_bytes()),
            "pip": _locked_wheel("demo", "1.0", _demo_wheel_bytes()),
        }
        inventory = {"plugins": {"fixture": {"python_project": {"requirements": ["numpy==2.5.2"]}}}}
        plan = dependencies.dependency_plan(wheels, inventory)
        self.assertIn("numpy==2.5.2", plan["requirements"])
        self.assertIn(
            "branespace[identity,mysql,oracle,postgres,registry,server,sqlserver]==0.1.0rc1",
            plan["requirements"],
        )
        self.assertIn("certifi==2026.7.22", plan["requirements"])

    def test_desktop_root_requires_each_identity_and_storage_dependency_without_dev_tools(self):
        inputs = {
            "branespace": _locked_wheel("branespace", "0.1.0rc1", _core_wheel_bytes()),
            "pip": _locked_wheel("demo", "1.0", _demo_wheel_bytes()),
        }
        roots = dependencies.dependency_plan(inputs, {"plugins": {}})["requirements"]
        plan = self.plan()
        plan["requirements"][0] = next(root for root in roots if root.startswith("branespace["))
        core = plan["wheels"]["branespace"]
        core["extras"].append("dev")
        core["requires"].append('unbundleddevtool==1; extra == "dev"')
        for extra in ("identity", "mysql", "oracle", "postgres", "registry", "sqlserver"):
            core["extras"].append(extra)
            name = extra + "dep"
            core["requires"].append(f'{name}==3.0; extra == "{extra}"')
            wheel = copy.deepcopy(plan["wheels"]["native"])
            wheel["filename"] = f"{name}-3.0-py3-none-any.whl"
            plan["wheels"][name] = wheel
        self.assertEqual(self.validate(plan)["packages"], 11)
        for extra in ("identity", "mysql", "oracle", "postgres", "registry", "sqlserver"):
            missing = copy.deepcopy(plan)
            del missing["wheels"][extra + "dep"]
            with self.subTest(extra=extra), self.assertRaisesRegex(ValueError, extra + "dep"):
                self.validate(missing)

    def test_unpinned_ca_source_is_rejected_before_publishing_trust(self):
        with self.assertRaisesRegex(ReleaseValidationError, "pinned public CA"):
            dependencies.prepare_tls_bundle(self.root, wheels={})
        self.assertFalse((self.root / dependencies.CA_BUNDLE).exists())

    def test_windows_ca_preparation_copies_only_the_exact_installed_wheel_roots(self):
        roots = b"public CA fixture\n"
        stream = io.BytesIO()
        with zipfile.ZipFile(stream, "w") as archive:
            archive.writestr("certifi/cacert.pem", roots)
        wheel = _locked_wheel("certifi", dependencies.CERTIFI_VERSION, stream.getvalue())
        for exact in (False, True):
            runtime = self.root / str(exact)
            installed = runtime / "Lib/site-packages/certifi/cacert.pem"
            installed.parent.mkdir(parents=True)
            installed.write_bytes(roots if exact else b"different roots")
            with (
                self.subTest(exact=exact),
                patch.object(dependencies, "CERTIFI_SHA256", wheel.sha256),
            ):
                if not exact:
                    with self.assertRaisesRegex(ReleaseValidationError, "differs"):
                        dependencies.prepare_tls_bundle(
                            runtime, wheels={"certifi": wheel}, windows=True
                        )
                    self.assertFalse((runtime / dependencies.CA_BUNDLE).exists())
                    continue
                result = dependencies.prepare_tls_bundle(
                    runtime, wheels={"certifi": wheel}, windows=True
                )
                self.assertEqual((runtime / result["file"]).read_bytes(), roots)
                self.assertEqual(list((runtime / result["directory"]).iterdir()), [])
                self.assertEqual(installed.read_bytes(), roots)

    def test_standalone_wheel_script_is_not_silently_discarded(self):
        wheels = {
            "branespace": _locked_wheel("branespace", "0.1.0rc1", _core_wheel_bytes()),
            "pip": _locked_wheel(
                "demo", "1.0", _demo_wheel_bytes(script_payloads={"tool": b"#!/bin/sh\nexit 0\n"})
            ),
        }
        with self.assertRaisesRegex(ReleaseValidationError, "standalone script"):
            dependencies.dependency_plan(wheels, {"plugins": {}})

    def test_console_wrapper_cleanup_removes_absolute_build_paths_from_records(self):
        scripts = self.root / "bin"
        scripts.mkdir()
        (scripts / "python3.14").write_bytes(b"interpreter")
        (scripts / "tool").write_text("#!/private/build/python\n")
        site = self.root / "lib/python3.14/site-packages"
        info = site / "demo.dist-info"
        info.mkdir(parents=True)
        record = info / "RECORD"
        record.write_text("../../../bin/tool,sha256=x,10\ndemo.dist-info/RECORD,,\n")
        dependencies.remove_console_wrappers(self.root)
        self.assertEqual([p.name for p in scripts.iterdir()], ["python3.14"])
        self.assertEqual(record.read_text(), "demo.dist-info/RECORD,,\n")

    def test_console_wrapper_cleanup_refuses_an_unexpected_external_payload(self):
        (self.root / "bin").mkdir()
        site = self.root / "lib/python3.14/site-packages/demo.dist-info"
        site.mkdir(parents=True)
        (site / "RECORD").write_text("../../../outside,sha256=x,1\ndemo.dist-info/RECORD,,\n")
        with self.assertRaisesRegex(ReleaseValidationError, "external payload"):
            dependencies.remove_console_wrappers(self.root)

    def test_windows_console_cleanup_removes_pip_executables_and_their_records(self):
        (self.root / "python.exe").write_bytes(b"interpreter")
        scripts = self.root / "Scripts"
        scripts.mkdir()
        (scripts / "branespace.exe").write_bytes(b"launcher with absolute build path")
        info = self.root / "Lib/site-packages/branespace.dist-info"
        info.mkdir(parents=True)
        record = info / "RECORD"
        record.write_text(
            "../../Scripts/branespace.exe,sha256=x,10\nbranespace.dist-info/RECORD,,\n"
        )
        dependencies.remove_console_wrappers(self.root, windows=True)
        self.assertEqual(list(scripts.iterdir()), [])
        self.assertEqual((self.root / "python.exe").read_bytes(), b"interpreter")
        self.assertEqual(record.read_text(), "branespace.dist-info/RECORD,,\n")

    def test_windows_console_cleanup_refuses_an_unexpected_external_payload(self):
        (self.root / "Scripts").mkdir()
        info = self.root / "Lib/site-packages/demo.dist-info"
        info.mkdir(parents=True)
        (info / "RECORD").write_text("../../outside,sha256=x,1\ndemo.dist-info/RECORD,,\n")
        with self.assertRaisesRegex(ReleaseValidationError, "external payload"):
            dependencies.remove_console_wrappers(self.root, windows=True)

    def test_console_cleanup_removes_linux_relative_aliases_without_removing_interpreter(self):
        scripts = self.root / "bin"
        scripts.mkdir()
        (scripts / "python3.14").write_bytes(b"interpreter")
        (scripts / "python").symlink_to("python3.14")
        (scripts / "pydoc3.14").write_bytes(b"wrapper")
        (scripts / "pydoc3").symlink_to("pydoc3.14")
        info = self.root / "lib/python3.14/site-packages/demo.dist-info"
        info.mkdir(parents=True)
        record = info / "RECORD"
        record.write_text("../../../bin/pydoc3,,\ndemo.dist-info/RECORD,,\n")
        dependencies.remove_console_wrappers(self.root)
        self.assertEqual([p.name for p in scripts.iterdir()], ["python3.14"])
        self.assertEqual((scripts / "python3.14").read_bytes(), b"interpreter")
        self.assertEqual(record.read_text(), "demo.dist-info/RECORD,,\n")

    def test_console_cleanup_refuses_an_alias_outside_the_runtime_scripts(self):
        scripts = self.root / "bin"
        scripts.mkdir()
        outside = self.root / "keep"
        outside.write_bytes(b"unchanged")
        (scripts / "tool").symlink_to("../keep")
        with self.assertRaisesRegex(ReleaseValidationError, "alias escapes"):
            dependencies.remove_console_wrappers(self.root)
        self.assertEqual(outside.read_bytes(), b"unchanged")
