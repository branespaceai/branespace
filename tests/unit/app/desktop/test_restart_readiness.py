"""Readiness and ownership during supervised child replacement."""

from pathlib import Path
from threading import Event, Lock
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch

from branespace.app.runtime.desktop import application, management
from branespace.app.runtime.desktop.selection import ServicePaths
from branespace.app.runtime.web_shell.control import WebShellControlRequest
from branespace.app.runtime.web_shell.supervisor import WebShellSession


class ReplacementTests(TestCase):
    def setUp(self):
        session = self.session = WebShellSession.__new__(WebShellSession)
        session._lock = Lock()
        session._closed = False
        session._children = []
        session._shell_origin = "http://127.0.0.1:49152"
        session._shutdown_requested = Event()
        session._update_shutdown = None
        self.paths = ServicePaths(Path.cwd() / "empty", Path.cwd())

    def request(self, operation):
        return self.session._handle_control(WebShellControlRequest.create(operation))

    def test_owner_remains_live_during_replacement_but_open_requires_ready_children(
        self,
    ):
        core, shell = Mock(role="Core"), Mock(role="Shell")
        shell.process.poll.return_value = None
        for label, children, code, available in (
            ("dead_core", [core, shell], 43, False),
            ("replacement", [], None, False),
            ("ready", [core, shell], None, True),
            ("preparation_proxy", [shell], None, True),
        ):
            with self.subTest(label=label):
                self.session._children = children
                core.process.poll.return_value = code
                self.assertEqual(self.request("status").state, "ok")
                result = self.request("open")
                self.assertEqual(result.state, "ok" if available else "error")
                self.assertEqual(result.error_code, None if available else "core_unavailable")
                self.assertFalse(self.session._shutdown_requested.is_set())
        self.session._children = []
        self.assertEqual(self.request("shutdown").state, "ok")
        self.assertTrue(self.session._shutdown_requested.is_set())

    def test_shutdown_accepted_during_restart_is_distinct_from_failed_replacement(self):
        def replace(**_):
            self.session._children = []
            if stop:
                self.assertEqual(self.request("shutdown").state, "ok")
            return False

        for stop in (False, True):
            with self.subTest(stop=stop):
                child = Mock(role="Core")
                child.process.poll.return_value = 43
                self.session._children = [child]
                with patch.object(
                    WebShellSession,
                    "_restart_children_until_ready",
                    side_effect=replace,
                ) as replace_child:
                    self.assertEqual(self.session.wait(), 0 if stop else 1)
                replace_child.assert_called_once()

    def test_desktop_does_not_launch_a_second_owner_or_navigate_while_restarting(self):
        def control(home, request):
            self.assertEqual(home, self.paths.home)
            return self.session._handle_control(request)

        opener = Mock()
        spec = SimpleNamespace(app_home=self.paths.home)
        with (
            patch.object(application, "request_installed_runtime_control", control),
            patch.object(management, "request_installed_runtime_control", control),
            patch.object(application, "require_same_selection", return_value=False),
            patch.object(application, "registration_update_pending", return_value=False),
            patch.object(application, "require_no_registration_update"),
            patch.object(application.runner, "read_state", return_value={"reason": ""}),
            patch(
                "branespace.app.runtime.custody.homebrew.checkpoint.handoff_pending",
                return_value=False,
            ),
            patch.object(management, "remember") as remember,
            patch.object(management, "start") as start,
        ):
            self.assertEqual(application.running_origin(self.paths), self.session._shell_origin)
            self.assertEqual(application.observation(self.paths, spec)["state"], "starting")
            with self.assertRaisesRegex(application.DesktopServiceError, "service_busy"):
                application.open_running(self.paths, spec, open_url=opener)
            opener.assert_not_called()
            remember.assert_not_called()
            start.assert_not_called()

    def test_registered_runner_keeps_ownership_without_announcing_readiness(self):
        def control(_, request):
            return self.session._handle_control(request)

        operator = Mock()
        operator.registered.return_value = operator.enabled.return_value = True
        with (
            patch.object(management, "request_installed_runtime_control", control),
            patch.object(management, "load"),
            patch.object(management, "manager", return_value=operator),
            patch.object(management.SharedPackageRegistration, "for_selection", return_value=None),
            patch.object(management, "update_only", return_value=False),
            patch.object(management, "registration_update_pending", return_value=False),
            patch.object(management, "_runner_active", return_value=True),
            patch.object(
                management,
                "read_state",
                return_value={"state": "running", "reason": ""},
            ),
        ):
            self.assertEqual(management._origin(self.paths), self.session._shell_origin)
            self.assertEqual(management.status(self.paths)["state"], "starting")
            child = Mock(role="Shell")
            child.process.poll.return_value = None
            self.session._children = [child]
            self.assertEqual(management.status(self.paths)["state"], "running")
            self.assertEqual(management._wait_ready(self.paths), self.session._shell_origin)
