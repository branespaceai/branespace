from __future__ import annotations

import base64
import os
import signal
import stat
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, call, patch

from branespace.app.runtime.web_shell.control import installed_runtime_control_path
from tools.plugin_source_release.model import ROLE_CONTRACTS, CapturedFile
from tools.web_shell.acceptance.web_shell_acceptance_contract import WebShellAcceptanceError
from tools.web_shell.runtime_harness import runtime

_COMMIT = "1" * 40


class _FakeProduct:
    def __init__(
        self,
        workspace: runtime.InstalledWebShellWorkspace,
        command_marker: str,
        presenter_marker: str | None = None,
    ) -> None:
        self._workspace = workspace
        presenter = presenter_marker or command_marker.lower()
        self.launch = runtime.TrustedLaunch.parse(
            "http://127.0.0.1:8766/#"
            f"branespace_handoff={_token(command_marker)}&"
            f"branespace_presenter_handoff={_token(presenter)}"
        )
        self.closed = False

    def close(self) -> None:
        if not self.closed:
            self.closed = True
            self._workspace._release(self)  # type: ignore[arg-type]

    def __enter__(self) -> _FakeProduct:
        return self

    def __exit__(self, *_ignored: object) -> bool:
        self.close()
        return False


class InstalledWebShellWorkspaceTests(unittest.TestCase):
    def test_repository_inventory_rejects_omitted_foreign_and_core_root(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw).resolve()
            context = _context(root)
            capture = Mock()
            with patch.object(runtime, "capture_repositories", capture):
                for repositories in (
                    {
                        key: value
                        for key, value in context.spec.repositories.items()
                        if key != "memory"
                    },
                    {**context.spec.repositories, "foreign": root / "foreign"},
                    {**context.spec.repositories, "memory": runtime._CORE_REPOSITORY_ROOT},
                ):
                    context.spec.repositories = repositories
                    with (
                        self.subTest(roles=tuple(repositories)),
                        self.assertRaises(WebShellAcceptanceError),
                    ):
                        runtime._capture_runtime_catalog(context)
            capture.assert_not_called()

    def test_capture_uses_fixed_release_role_order_and_only_derived_catalog_files(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            context = _context(Path(raw).resolve())
            captures = tuple(
                SimpleNamespace(
                    contract=contract,
                    catalog_tree_sha256=f"sha256:{index:064x}",
                    catalog_files=(
                        CapturedFile(
                            relative=f"{contract.catalog_directory}/plugin.json",
                            mode=0o644,
                            contents=f'{{"id":"{contract.plugin_id}"}}'.encode(),
                        ),
                    ),
                )
                for index, contract in enumerate(ROLE_CONTRACTS, start=1)
            )
            with patch.object(runtime, "capture_repositories", return_value=captures) as capture:
                snapshot = runtime._capture_runtime_catalog(context)

            supplied = capture.call_args.args[0]
            self.assertEqual(
                tuple(item.role for item in supplied), tuple(c.role for c in ROLE_CONTRACTS)
            )
            self.assertEqual(snapshot.plugin_ids, tuple(c.plugin_id for c in ROLE_CONTRACTS))
            self.assertEqual(len(snapshot.files), len(ROLE_CONTRACTS))
            self.assertTrue(all(file.relative.endswith("/plugin.json") for file in snapshot.files))

    def test_stable_capture_rejects_mismatched_lock_sections_and_pins(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            context = _context(Path(raw).resolve())
            context.spec.runtime_pin = _COMMIT
            context.source_pins["core"] = {"repository_id": "branespace", "commit": _COMMIT}
            context.lock = {
                "source_pins": dict(context.source_pins),
                "release": {"version": "0.1.0"},
                "catalogs": {},
                "plugins": {},
                "provider_sidecars": {},
            }
            repos = {
                role: runtime.git_capture.ExactRepository(
                    role, coord["repository_id"], Path(raw), _COMMIT
                )
                for role, coord in context.source_pins.items()
            }
            with (
                patch.object(runtime.git_capture, "exact_clean_repositories", return_value=repos),
                patch.object(
                    runtime.git_capture,
                    "capture_catalogs",
                    return_value=runtime.git_capture.CatalogCapture({}, {}, {}),
                ) as capture,
                patch.object(runtime.git_capture, "_capture_plugin") as supplemental,
            ):
                for section in ("catalogs", "plugins", "provider_sidecars", "source_pins"):
                    with (
                        self.subTest(section=section),
                        patch.dict(context.lock, {section: {"shifted": True}}),
                        self.assertRaises(WebShellAcceptanceError),
                    ):
                        runtime._capture_runtime_catalog(context)
                self.assertEqual(capture.call_count, 3)
                supplemental.assert_not_called()

    def test_stable_capture_refuses_changed_staged_bytes(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            context = _context(Path(raw).resolve())
            context.spec.runtime_pin = _COMMIT
            context.source_pins["core"] = {"repository_id": "branespace", "commit": _COMMIT}
            context.lock = {
                "source_pins": dict(context.source_pins),
                "release": {"version": "0.1.0"},
                "catalogs": {},
                "plugins": {},
                "provider_sidecars": {},
            }
            repos = {
                role: runtime.git_capture.ExactRepository(
                    role, coord["repository_id"], Path(raw), _COMMIT
                )
                for role, coord in context.source_pins.items()
            }

            def shifted(_repos, *, workspace, retained_files):
                file = workspace / "core" / "core.models" / "plugin.json"
                file.parent.mkdir(mode=0o700, parents=True)
                file.parent.parent.chmod(0o700)
                file.write_bytes(b"changed")
                file.chmod(0o600)
                retained_files[file] = runtime.git_capture.PinnedFile(b"from git", False)
                return runtime.git_capture.CatalogCapture({}, {}, {})

            with (
                patch.object(runtime.git_capture, "exact_clean_repositories", return_value=repos),
                patch.object(runtime.git_capture, "capture_catalogs", side_effect=shifted),
                patch.object(runtime.git_capture, "_capture_plugin"),
                self.assertRaises(WebShellAcceptanceError) as failure,
            ):
                runtime._capture_runtime_catalog(context)
            self.assertIn("staged catalog differs from Git", str(failure.exception.__cause__))

    def test_relaunch_revalidates_catalog_and_requires_fresh_handoffs(self) -> None:
        snapshot = _snapshot()
        markers = iter(("A", "C"))

        def start(
            workspace: runtime.InstalledWebShellWorkspace,
            **_kwargs: object,
        ) -> _FakeProduct:
            return _FakeProduct(workspace, next(markers))

        with (
            patch.object(runtime, "_capture_runtime_catalog", return_value=snapshot) as capture,
            patch.object(runtime, "_start_installed_web_shell", side_effect=start),
            runtime.installed_web_shell_workspace(SimpleNamespace()) as workspace,
        ):
            first_home = workspace.home
            with workspace.launch() as first:
                self.assertFalse(first.closed)
            self.assertEqual(workspace.require_quiescent().orphan_child_count, 0)
            with workspace.launch() as second:
                self.assertEqual(workspace.home, first_home)
                self.assertNotEqual(first.launch.fragment(), second.launch.fragment())
            self.assertGreaterEqual(capture.call_count, 5)

    def test_relaunch_rejects_partial_and_nonadjacent_handoff_reuse(self) -> None:
        products = iter((("A", "B"), ("C", "B"), ("D", "E"), ("A", "F")))

        def start(
            workspace: runtime.InstalledWebShellWorkspace,
            **_kwargs: object,
        ) -> _FakeProduct:
            return _FakeProduct(workspace, *next(products))

        with (
            patch.object(runtime, "_capture_runtime_catalog", return_value=_snapshot()),
            patch.object(runtime, "_start_installed_web_shell", side_effect=start),
            runtime.installed_web_shell_workspace(SimpleNamespace()) as workspace,
        ):
            with workspace.launch():
                pass
            with self.assertRaisesRegex(WebShellAcceptanceError, "reused authority"):
                workspace.launch()
            with workspace.launch():
                pass
            with self.assertRaisesRegex(WebShellAcceptanceError, "reused authority"):
                workspace.launch()

    def test_changed_catalog_blocks_relaunch_and_failure_removes_private_home(self) -> None:
        first = _snapshot()
        changed = runtime._RuntimeCatalogSnapshot(
            coordinates=first.coordinates,
            plugin_ids=first.plugin_ids,
            tree_digests=(*first.tree_digests[:-1], "sha256:" + "f" * 64),
            files=first.files,
        )
        with patch.object(
            runtime,
            "_capture_runtime_catalog",
            side_effect=(first, first, changed),
        ):
            workspace = runtime.InstalledWebShellWorkspace.create(SimpleNamespace())
            root = workspace.root
            with self.assertRaisesRegex(WebShellAcceptanceError, "catalog changed"):
                workspace.launch()
            workspace.close()
        self.assertFalse(root.exists())

    def test_launch_failure_removes_private_workspace_and_repr_is_path_free(self) -> None:
        if os.name == "posix":
            with tempfile.TemporaryDirectory() as raw:
                too_long = Path(raw).resolve() / ("temporary" * 12)
                too_long.mkdir(mode=0o700)
                with patch.object(tempfile, "tempdir", str(too_long)):
                    directory = runtime.installed_workspace_directory()
                try:
                    root = Path(directory.name)
                    self.assertEqual(root.parent, Path("/tmp").resolve())
                    self.assertEqual(stat.S_IMODE(root.stat().st_mode), 0o700)
                    self.assertEqual(root.stat().st_uid, os.getuid())
                    self.assertTrue(installed_runtime_control_path(root / "home").is_absolute())
                    self.assertEqual(list(too_long.iterdir()), [])
                finally:
                    directory.cleanup()
        retained: dict[str, Path] = {}
        with (
            patch.object(runtime, "_capture_runtime_catalog", return_value=_snapshot()),
            patch.object(
                runtime,
                "_start_installed_web_shell",
                side_effect=WebShellAcceptanceError("sanitized launch failure"),
            ),
            self.assertRaisesRegex(WebShellAcceptanceError, "sanitized launch failure"),
            runtime.installed_web_shell_workspace(SimpleNamespace()) as workspace,
        ):
            retained["root"] = workspace.root
            self.assertNotIn(str(workspace.root), repr(workspace))
            self.assertNotIn(str(workspace.home), repr(workspace))
            workspace.launch()
        self.assertFalse(retained["root"].exists())

    def test_registry_override_is_exact_loopback_and_representations_are_redacted(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw).resolve()
            environment = runtime._closed_environment(
                root,
                development_registry_url="http://127.0.0.1:5179",
            )
            self.assertEqual(environment["BRANESPACE_DEVELOPMENT_MODE"], "1")
            with self.assertRaises(WebShellAcceptanceError):
                runtime._closed_environment(
                    root,
                    development_registry_url="https://example.com",
                )
        launch = runtime.TrustedLaunch.parse(
            "http://127.0.0.1:8766/#"
            f"branespace_handoff={_token('A')}&"
            f"branespace_presenter_handoff={_token('B')}"
        )
        self.assertEqual(repr(launch), "TrustedLaunch(url=<redacted>)")
        self.assertNotIn(_token("A"), repr(launch))

    def test_launch_rejects_noncanonical_base64url_handoff(self) -> None:
        with self.assertRaisesRegex(WebShellAcceptanceError, "launch was invalid"):
            runtime.TrustedLaunch.parse(
                "http://127.0.0.1:8766/#"
                f"branespace_handoff={'A' * 42}B&"
                f"branespace_presenter_handoff={_token('B')}"
            )

    def test_ordinary_close_revalidates_and_settles_every_supervised_child(self) -> None:
        process = SimpleNamespace(pid=99, returncode=None)
        workspace = Mock()
        children = runtime.SupervisedProcessSet(99, 101, 102)
        product = runtime.InstalledWebShell(
            process=process,
            launch=_launch(),
            _workspace=workspace,
            _supervised=children,
        )
        with (
            patch.object(runtime, "require_supervised_processes_current") as current,
            patch.object(runtime, "_stop_process", return_value=_leader()) as stop,
            patch.object(runtime, "settle_supervised_processes") as settle,
            patch.object(runtime, "_require_listener_closed") as listener,
            patch.object(runtime, "_finish_process", side_effect=_finish) as finish,
        ):
            product.close()
        current.assert_called_once_with(children)
        stop.assert_called_once_with(process)
        settle.assert_called_once_with(children)
        listener.assert_called_once_with(product.launch)
        finish.assert_called_once_with(process, leader=_leader())
        workspace._record_settlement.assert_called_once_with(children)
        workspace._release.assert_called_once_with(product)

    def test_launcher_is_not_reaped_until_child_and_listener_checks_finish(self) -> None:
        process = SimpleNamespace(pid=99, returncode=None)
        workspace = Mock()
        children = runtime.SupervisedProcessSet(99, 101, 102)
        product = runtime.InstalledWebShell(
            process=process,
            launch=_launch(),
            _workspace=workspace,
            _supervised=children,
        )
        leader = _leader()
        events: list[str] = []

        def retained_check(name: str) -> None:
            self.assertIsNone(process.returncode)
            events.append(name)

        def finish(*_args: object, **_kwargs: object) -> int:
            retained_check("finish")
            process.returncode = 0
            return 0

        with (
            patch.object(runtime, "require_supervised_processes_current"),
            patch.object(
                runtime,
                "_stop_process",
                side_effect=lambda *_args: (events.append("stop"), leader)[1],
            ),
            patch.object(
                runtime,
                "settle_supervised_processes",
                side_effect=lambda *_args: retained_check("children"),
            ),
            patch.object(
                runtime,
                "_require_listener_closed",
                side_effect=lambda *_args: retained_check("listener"),
            ),
            patch.object(runtime, "_finish_process", side_effect=finish),
        ):
            product.close()
        self.assertEqual(events, ["stop", "children", "listener", "finish"])
        self.assertEqual(process.returncode, 0)

    def test_surviving_child_makes_ordinary_close_fail_without_clean_evidence(self) -> None:
        process = SimpleNamespace(pid=99, returncode=None)
        workspace = Mock()
        children = runtime.SupervisedProcessSet(99, 101, 102)
        product = runtime.InstalledWebShell(
            process=process,
            launch=_launch(),
            _workspace=workspace,
            _supervised=children,
        )
        with (
            patch.object(runtime, "require_supervised_processes_current"),
            patch.object(runtime, "_stop_process", return_value=_leader()),
            patch.object(
                runtime,
                "settle_supervised_processes",
                side_effect=WebShellAcceptanceError("child survived"),
            ),
            patch.object(runtime, "_require_listener_closed"),
            patch.object(runtime, "_finish_process", side_effect=_finish),
            self.assertRaisesRegex(WebShellAcceptanceError, "cleanup failed"),
        ):
            product.close()
        workspace._record_settlement.assert_called_once_with(children)
        workspace._release.assert_called_once_with(product)

    def test_record_failure_releases_and_workspace_rechecks_exact_custody(self) -> None:
        snapshot = _snapshot()
        with patch.object(runtime, "_capture_runtime_catalog", return_value=snapshot):
            workspace = runtime.InstalledWebShellWorkspace.create(SimpleNamespace())
        root = workspace.root
        children = runtime.SupervisedProcessSet(99, 101, 102)
        product = runtime.InstalledWebShell(
            process=SimpleNamespace(pid=99, returncode=None),
            launch=_launch(),
            _workspace=workspace,
            _supervised=children,
        )
        workspace._active = product
        with (
            patch.object(runtime, "require_supervised_processes_current"),
            patch.object(runtime, "_stop_process", return_value=_leader()),
            patch.object(runtime, "settle_supervised_processes") as settle,
            patch.object(runtime, "_require_listener_closed"),
            patch.object(runtime, "_finish_process", side_effect=_finish),
            patch.object(
                runtime,
                "require_supervised_processes_closed",
                side_effect=(WebShellAcceptanceError("transient custody check"), None),
            ) as closed,
        ):
            with self.assertRaisesRegex(WebShellAcceptanceError, "cleanup failed"):
                product.close()
            self.assertIsNone(workspace._active)
            self.assertEqual(workspace._settled_processes, [children])
            workspace.close()
        self.assertEqual(closed.call_count, 2)
        self.assertEqual(settle.call_count, 2)
        self.assertFalse(root.exists())

    def test_persistent_survivor_retains_workspace_custody_for_retry(self) -> None:
        with patch.object(runtime, "_capture_runtime_catalog", return_value=_snapshot()):
            workspace = runtime.InstalledWebShellWorkspace.create(SimpleNamespace())
        root = workspace.root
        children = runtime.SupervisedProcessSet(99, 101, 102)
        workspace._settled_processes.append(children)
        with (
            patch.object(
                runtime,
                "settle_supervised_processes",
                side_effect=WebShellAcceptanceError("survivor"),
            ),
            patch.object(
                runtime,
                "require_supervised_processes_closed",
                side_effect=WebShellAcceptanceError("survivor"),
            ),
            self.assertRaisesRegex(WebShellAcceptanceError, "workspace cleanup failed"),
        ):
            workspace.close()
        self.assertFalse(workspace._closed)
        self.assertEqual(workspace._settled_processes, [children])
        self.assertTrue(root.exists())
        with (
            patch.object(runtime, "settle_supervised_processes"),
            patch.object(runtime, "require_supervised_processes_closed"),
        ):
            workspace.close()
        self.assertTrue(workspace._closed)
        self.assertFalse(root.exists())

    def test_failed_start_launcher_handle_is_retained_until_retry_reaps_it(self) -> None:
        with patch.object(runtime, "_capture_runtime_catalog", return_value=_snapshot()):
            workspace = runtime.InstalledWebShellWorkspace.create(SimpleNamespace())
        root = workspace.root
        process = SimpleNamespace(pid=99, returncode=None, stdout=Mock())
        workspace._retained_launchers.append(process)
        with (
            patch.object(
                runtime,
                "_stop_process",
                side_effect=WebShellAcceptanceError("transient launcher cleanup"),
            ),
            self.assertRaisesRegex(WebShellAcceptanceError, "workspace cleanup failed"),
        ):
            workspace.close()
        self.assertEqual(workspace._retained_launchers, [process])
        self.assertTrue(root.exists())
        with (
            patch.object(runtime, "_stop_process", return_value=_leader()),
            patch.object(runtime, "_finish_process", side_effect=_finish),
        ):
            workspace.close()
        self.assertTrue(workspace._closed)
        self.assertEqual(workspace._retained_launchers, [])
        self.assertFalse(root.exists())

    def test_managed_rollover_requires_observed_action_and_retained_replacement(self) -> None:
        process = SimpleNamespace(pid=99, returncode=None)
        workspace = Mock()
        old = runtime.SupervisedProcessSet(99, 101, 102)
        new = runtime.SupervisedProcessSet(99, 201, 202)
        product = runtime.InstalledWebShell(process, _launch(), workspace, old)
        with (
            patch.object(runtime._launcher, "observe_process", return_value=None),
            patch.object(runtime, "require_supervised_processes_current") as current,
            patch.object(runtime, "wait_for_restarted_children", return_value=new) as wait,
        ):
            with (
                self.assertRaisesRegex(WebShellAcceptanceError, "missing response"),
                product.expected_runtime_rollover(),
            ):
                raise WebShellAcceptanceError("missing response")
            self.assertEqual(product._supervised, old)
            wait.assert_not_called()
            workspace._record_settlement.assert_not_called()
            wait.side_effect = WebShellAcceptanceError("old group survived")
            with (
                self.assertRaisesRegex(WebShellAcceptanceError, "old group survived"),
                product.expected_runtime_rollover(),
            ):
                pass
            self.assertEqual(product._supervised, old)
            workspace._record_settlement.assert_not_called()
            wait.side_effect = None
            with product.expected_runtime_rollover():
                pass
        self.assertEqual(current.call_args_list, [call(old)] * 3)
        self.assertEqual(wait.call_args.args, (process, old))
        self.assertEqual(wait.call_args.kwargs["origin"], product.launch.origin)
        workspace._record_settlement.assert_called_once_with(old)
        self.assertEqual(product._supervised, new)
        next_pair = runtime.SupervisedProcessSet(99, 301, 302)
        workspace._record_settlement.side_effect = WebShellAcceptanceError("old group reappeared")
        with (
            patch.object(runtime._launcher, "observe_process", return_value=None),
            patch.object(runtime, "require_supervised_processes_current"),
            patch.object(runtime, "wait_for_restarted_children", return_value=next_pair),
            self.assertRaisesRegex(WebShellAcceptanceError, "old group reappeared"),
            product.expected_runtime_rollover(),
        ):
            pass
        workspace._record_settlement.assert_called_with(new)
        self.assertEqual(product._supervised, next_pair)

    def test_force_core_loss_settles_and_releases_exact_product_custody(self) -> None:
        process = SimpleNamespace(pid=99, returncode=None)
        workspace = Mock()
        product = runtime.InstalledWebShell(
            process=process,
            launch=_launch(),
            _workspace=workspace,
            _supervised=runtime.SupervisedProcessSet(99, 101, 102),
        )
        children = runtime.SupervisedProcessSet(99, 101, 102)
        replacement = runtime.SupervisedProcessSet(99, 201, 202)
        with (
            patch.object(runtime, "force_core_process_loss") as force,
            patch.object(runtime, "wait_for_restarted_children", return_value=replacement) as wait,
            patch.object(runtime, "_stop_process", return_value=_leader(0)) as stop,
            patch.object(runtime, "settle_supervised_processes") as settle,
            patch.object(runtime, "_require_listener_closed") as listener_closed,
            patch.object(runtime, "_finish_process", side_effect=_finish) as finish,
        ):
            outcome = product.force_core_loss()
        force.assert_called_once_with(process, children)
        wait.assert_called_once()
        self.assertEqual(wait.call_args.args, (process, children))
        self.assertEqual(wait.call_args.kwargs["origin"], product.launch.origin)
        stop.assert_called_once_with(process)
        self.assertEqual(
            workspace._record_settlement.call_args_list, [call(children), call(replacement)]
        )
        settle.assert_called_once_with(replacement)
        listener_closed.assert_called_once_with(product.launch)
        finish.assert_called_once_with(process, leader=_leader(0))
        workspace._release.assert_called_once_with(product)
        self.assertEqual(outcome.orphan_child_count, 0)
        self.assertEqual(outcome.orphan_listener_count, 0)
        product.close()
        workspace._release.assert_called_once_with(product)

    def test_force_core_loss_failure_cleans_up_without_retry_or_identity_disclosure(self) -> None:
        process = SimpleNamespace(pid=99, returncode=None)
        workspace = Mock()
        product = runtime.InstalledWebShell(
            process=process,
            launch=_launch(),
            _workspace=workspace,
            _supervised=runtime.SupervisedProcessSet(99, 101, 102),
        )
        children = runtime.SupervisedProcessSet(99, 101, 102)
        with (
            patch.object(
                runtime,
                "force_core_process_loss",
                side_effect=runtime.CoreLossOutcomeUnknown("Core loss outcome is unknown"),
            ) as force,
            patch.object(runtime, "settle_supervised_processes") as settle,
            patch.object(runtime, "_stop_process", return_value=_leader(1)) as stop,
            patch.object(runtime, "_require_listener_closed"),
            patch.object(runtime, "_finish_process", side_effect=_finish),
            self.assertRaisesRegex(WebShellAcceptanceError, "outcome is unknown") as raised,
        ):
            product.force_core_loss()
        force.assert_called_once_with(process, children)
        stop.assert_called_once_with(process)
        settle.assert_called_once_with(children)
        workspace._release.assert_called_once_with(product)
        self.assertNotIn("101", str(raised.exception))

    def test_force_core_loss_record_failure_still_releases_custody(self) -> None:
        process = SimpleNamespace(pid=99, returncode=None)
        workspace = Mock()
        workspace._record_settlement.side_effect = WebShellAcceptanceError("record failed")
        children = runtime.SupervisedProcessSet(99, 101, 102)
        product = runtime.InstalledWebShell(
            process=process,
            launch=_launch(),
            _workspace=workspace,
            _supervised=children,
        )
        replacement = runtime.SupervisedProcessSet(99, 201, 202)
        with (
            patch.object(runtime, "force_core_process_loss"),
            patch.object(runtime, "wait_for_restarted_children", return_value=replacement),
            patch.object(runtime, "_stop_process", return_value=_leader(0)),
            patch.object(runtime, "settle_supervised_processes"),
            patch.object(runtime, "_require_listener_closed"),
            patch.object(runtime, "_finish_process", side_effect=_finish),
            self.assertRaisesRegex(WebShellAcceptanceError, "Core-loss probe failed"),
        ):
            product.force_core_loss()
        self.assertEqual(
            workspace._record_settlement.call_args_list, [call(children), call(replacement)]
        )
        workspace._release.assert_called_once_with(product)

    def test_shell_and_parent_loss_share_retained_settlement(self) -> None:
        children = runtime.SupervisedProcessSet(99, 101, 102)
        for method, effect_name, returncode in (
            ("force_shell_loss", "force_shell_process_loss", 0),
            ("force_parent_loss", "force_parent_process_loss", -signal.SIGKILL),
        ):
            with self.subTest(method=method):
                process = SimpleNamespace(pid=99, returncode=None)
                workspace = Mock()
                product = runtime.InstalledWebShell(
                    process=process,
                    launch=_launch(),
                    _workspace=workspace,
                    _supervised=children,
                )
                with (
                    patch.object(runtime, effect_name) as effect,
                    patch.object(runtime, "_wait_for_process", return_value=_leader(returncode)),
                    patch.object(
                        runtime,
                        "wait_for_restarted_children",
                        return_value=runtime.SupervisedProcessSet(99, 201, 202),
                    ),
                    patch.object(runtime, "_stop_process", return_value=_leader(0)),
                    patch.object(runtime, "settle_supervised_processes"),
                    patch.object(runtime, "_require_listener_closed"),
                    patch.object(runtime, "_finish_process", side_effect=_finish),
                ):
                    observed = getattr(product, method)()
                effect.assert_called_once_with(process, children)
                self.assertEqual(observed.orphan_child_count, 0)
                workspace._release.assert_called_once_with(product)

    def test_parent_signal_unknown_never_resends_and_can_settle_by_observation(self) -> None:
        process = SimpleNamespace(pid=99, returncode=None)
        workspace = Mock()
        product = runtime.InstalledWebShell(
            process=process,
            launch=_launch(),
            _workspace=workspace,
            _supervised=runtime.SupervisedProcessSet(99, 101, 102),
        )
        with (
            patch.object(
                runtime,
                "force_parent_process_loss",
                side_effect=runtime.ParentLossOutcomeUnknown("outcome is unknown"),
            ),
            patch.object(runtime, "_stop_process") as stop,
            self.assertRaisesRegex(runtime.ParentLossOutcomeUnknown, "outcome is unknown"),
        ):
            product.force_parent_loss()
        stop.assert_not_called()
        workspace._release.assert_not_called()

        with (
            patch.object(runtime, "require_supervised_processes_current"),
            patch.object(runtime._launcher, "observe_process", return_value=None),
            patch.object(runtime, "_stop_process") as stop,
            self.assertRaisesRegex(runtime.ParentLossOutcomeUnknown, "outcome is unknown"),
        ):
            product.close()
        stop.assert_not_called()
        workspace._release.assert_not_called()

        with (
            patch.object(runtime, "require_supervised_processes_current"),
            patch.object(
                runtime._launcher,
                "observe_process",
                return_value=_leader(-signal.SIGKILL),
            ),
            patch.object(runtime, "settle_supervised_processes"),
            patch.object(runtime, "_require_listener_closed"),
            patch.object(runtime, "_finish_process", side_effect=_finish),
        ):
            product.close()
        workspace._release.assert_called_once_with(product)

    def test_parent_unknown_with_other_terminal_status_reaps_but_stays_unknown(self) -> None:
        process = SimpleNamespace(pid=99, returncode=None)
        workspace = Mock()
        product = runtime.InstalledWebShell(
            process=process,
            launch=_launch(),
            _workspace=workspace,
            _supervised=runtime.SupervisedProcessSet(99, 101, 102),
            _parent_loss_outcome_unknown=True,
        )
        with (
            patch.object(
                runtime,
                "require_supervised_processes_current",
                side_effect=WebShellAcceptanceError("children already changed"),
            ) as current,
            patch.object(runtime._launcher, "observe_process", return_value=_leader(7)),
            patch.object(runtime, "settle_supervised_processes"),
            patch.object(runtime, "_require_listener_closed"),
            patch.object(runtime, "_finish_process", side_effect=_finish) as finish,
            patch.object(runtime, "_stop_process") as stop,
            self.assertRaisesRegex(runtime.ParentLossOutcomeUnknown, "outcome is unknown"),
        ):
            product.close()
        current.assert_not_called()
        stop.assert_not_called()
        finish.assert_called_once_with(process, leader=_leader(7))
        self.assertEqual(process.returncode, 7)
        workspace._release.assert_called_once_with(product)

    def test_failed_start_without_child_inventory_retains_launcher_without_signal(self) -> None:
        process = SimpleNamespace(pid=99, returncode=None, stdout=Mock())
        context = SimpleNamespace(
            installed_python=Path("/installed/python"),
            spec=SimpleNamespace(
                shell_archive=Path("/input/shell.tar.gz"),
                shell_compatibility=Path("/input/compatibility.json"),
                expected_shell_compatibility_sha256="sha256:" + "1" * 64,
                compatibility_lock=Path("/input/core-lock.json"),
                core_wheel=Path("/input/core.whl"),
                integration_contract=Path("/input/integration.md"),
            ),
        )
        workspace = SimpleNamespace(
            _context=context,
            root=Path("/private/root"),
            catalog_root=Path("/private/catalog"),
            _last_origin=None,
            _prepared_profile=None,
            home=Path("/private/home"),
            _retain_unresolved_launcher=Mock(),
        )
        with (
            patch.object(runtime, "initialize_installed_home") as initialize,
            patch.object(runtime.subprocess, "Popen", return_value=process),
            patch.object(runtime, "_closed_environment", return_value={}),
            patch.object(runtime, "_read_launch_line", return_value=_launch().url()),
            patch.object(
                runtime,
                "capture_supervised_processes",
                side_effect=WebShellAcceptanceError("child inventory unavailable"),
            ) as capture,
            patch.object(runtime, "_stop_process") as stop,
            self.assertRaisesRegex(WebShellAcceptanceError, "child inventory unavailable"),
        ):
            runtime._start_installed_web_shell(
                workspace,  # type: ignore[arg-type]
                development_registry_url=None,
            )
        initialize.assert_called_once_with(
            context.installed_python, workspace.home, private_root=workspace.root, environment={}
        )
        self.assertEqual(capture.call_count, 2)
        stop.assert_not_called()
        workspace._retain_unresolved_launcher.assert_called_once_with(process)

    def test_workspace_retries_unresolved_inventory_before_stop_or_root_disposal(self) -> None:
        with patch.object(runtime, "_capture_runtime_catalog", return_value=_snapshot()):
            workspace = runtime.InstalledWebShellWorkspace.create(SimpleNamespace())
        root = workspace.root
        process = SimpleNamespace(pid=99, returncode=None, stdout=Mock())
        children = runtime.SupervisedProcessSet(99, 101, 102)
        workspace._unresolved_launchers.append(process)
        with (
            patch.object(
                runtime,
                "capture_supervised_processes",
                side_effect=WebShellAcceptanceError("inventory unavailable"),
            ),
            patch.object(runtime, "_stop_process") as stop,
            self.assertRaisesRegex(WebShellAcceptanceError, "workspace cleanup failed"),
        ):
            workspace.close()
        stop.assert_not_called()
        self.assertEqual(workspace._unresolved_launchers, [process])
        self.assertTrue(root.exists())

        with (
            patch.object(runtime, "capture_supervised_processes", return_value=children),
            patch.object(runtime, "_stop_process", return_value=_leader()),
            patch.object(runtime, "settle_supervised_processes"),
            patch.object(runtime, "require_supervised_processes_closed"),
            patch.object(runtime, "_finish_process", side_effect=_finish),
        ):
            workspace.close()
        self.assertEqual(workspace._unresolved_launchers, [])
        self.assertFalse(root.exists())

    def test_start_failure_after_child_capture_settles_and_retains_exact_set(self) -> None:
        process = SimpleNamespace(pid=99, returncode=None, stdout=Mock())
        children = runtime.SupervisedProcessSet(99, 101, 102)
        context = SimpleNamespace(
            installed_python=Path("/installed/python"),
            spec=SimpleNamespace(
                shell_archive=Path("/input/shell.tar.gz"),
                shell_compatibility=Path("/input/compatibility.json"),
                expected_shell_compatibility_sha256="sha256:" + "1" * 64,
                compatibility_lock=Path("/input/core-lock.json"),
                core_wheel=Path("/input/core.whl"),
                integration_contract=Path("/input/integration.md"),
            ),
        )
        workspace = SimpleNamespace(
            _context=context,
            root=Path("/private/root"),
            catalog_root=Path("/private/catalog"),
            _last_origin=None,
            _prepared_profile=Mock(),
            home=Path("/private/home"),
            _record_settlement=Mock(),
            _retain_launcher=Mock(),
        )
        with (
            patch.object(runtime, "initialize_installed_home") as initialize,
            patch.object(runtime.subprocess, "Popen", return_value=process),
            patch.object(runtime, "_closed_environment", return_value={}),
            patch.object(
                runtime,
                "_read_launch_line",
                side_effect=WebShellAcceptanceError("launch timed out"),
            ),
            patch.object(runtime, "capture_supervised_processes", return_value=children),
            patch.object(runtime, "_stop_process", return_value=_leader()) as stop,
            patch.object(runtime, "settle_supervised_processes") as settle,
            patch.object(runtime, "_finish_process", side_effect=_finish) as finish,
            self.assertRaisesRegex(WebShellAcceptanceError, "launch timed out"),
        ):
            runtime._start_installed_web_shell(
                workspace,  # type: ignore[arg-type]
                development_registry_url=None,
            )
        initialize.assert_not_called()
        stop.assert_called_once_with(process)
        settle.assert_called_once_with(children)
        finish.assert_called_once_with(process, leader=_leader())
        workspace._record_settlement.assert_called_once_with(children)
        workspace._retain_launcher.assert_not_called()


def _context(root: Path) -> SimpleNamespace:
    repositories = {}
    source_pins = {}
    for contract in ROLE_CONTRACTS:
        context_role = runtime._CONTEXT_ROLE_BY_RELEASE_ROLE[contract.role]
        repository = root / context_role
        repository.mkdir()
        repositories[context_role] = repository
        source_pins[contract.role] = {
            "repository_id": contract.repository_id,
            "commit": _COMMIT,
        }
    return SimpleNamespace(
        spec=SimpleNamespace(repositories=repositories),
        source_pins=source_pins,
        lock={},
    )


def _snapshot() -> runtime._RuntimeCatalogSnapshot:
    files = tuple(
        CapturedFile(
            relative=f"{contract.catalog_directory}/plugin.json",
            mode=0o644,
            contents=b"{}",
        )
        for contract in ROLE_CONTRACTS
    )
    return runtime._RuntimeCatalogSnapshot(
        coordinates=tuple(
            (contract.role, Path("/private/repository"), contract.repository_id, _COMMIT, ".")
            for contract in ROLE_CONTRACTS
        ),
        plugin_ids=tuple(contract.plugin_id for contract in ROLE_CONTRACTS),
        tree_digests=tuple(f"sha256:{index:064x}" for index in range(1, 8)),
        files=files,
    )


def _token(marker: str) -> str:
    return base64.urlsafe_b64encode(marker.encode("ascii") * 32).decode().rstrip("=")


def _launch() -> runtime.TrustedLaunch:
    return runtime.TrustedLaunch.parse(
        "http://127.0.0.1:8766/#"
        f"branespace_handoff={_token('A')}&"
        f"branespace_presenter_handoff={_token('B')}"
    )


def _leader(returncode: int = 0) -> SimpleNamespace:
    return SimpleNamespace(returncode=returncode)


def _finish(process: SimpleNamespace, *, leader: SimpleNamespace) -> int:
    process.returncode = leader.returncode
    return leader.returncode


if __name__ == "__main__":
    unittest.main()
