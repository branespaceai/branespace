"""Native Tk controls over a deterministic command double; no instance effects."""

import os
import sys
import tempfile
import time
import unittest
from contextlib import suppress
from pathlib import Path
from unittest.mock import Mock, patch

from tools.web_shell.native import desktop_ui as ui


class Child:
    returncode = None

    def __init__(self):
        self.terminated = False

    def poll(self):
        return self.returncode

    def terminate(self):
        self.terminated = True


@unittest.skipUnless(
    sys.platform == "linux" and os.environ.get("DISPLAY"), "Native Linux Tk display required"
)
class DesktopWindowTests(unittest.TestCase):
    def setUp(self):
        import tkinter

        self.root = tkinter.Tk(className="Branespace")
        self.root.withdraw()
        self.directory = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.home = self.directory / "uninitialized instance"
        self.commands = Mock(spec=ui.NativeCommands)
        self.commands.spawn.side_effect = lambda *a, **kw: Child()
        self.requests = []
        self.update_selections = []

        def request(window, action, kind, *, expected_update=None):
            self.requests.append((action, kind, window.epoch))
            self.update_selections.append(expected_update)

        self.enterContext(
            patch.object(
                ui.DesktopWindow,
                "_request",
                request,
            )
        )
        self.window = ui.DesktopWindow(
            self.root, self.commands, self.home, ui.Preferences(self.directory / "preferences")
        )
        self.window.dialogs = Mock()
        self.window.dialogs.askokcancel.return_value = True
        self.window.files = Mock()

    def tearDown(self):
        import tkinter

        with suppress(tkinter.TclError):  # A close test may already have destroyed its root.
            self.window.destroy()

    def tick(self):
        if self.window.timer is not None:
            self.root.after_cancel(self.window.timer)
            self.window.timer = None
        self.window.tick()

    def deliver(self, state, *, kind="status", epoch=None, **fields):
        self.window.results.put(
            (
                kind,
                self.window.epoch if epoch is None else epoch,
                {"state": state, "reason": "", **fields},
            )
        )
        self.tick()

    def test_prepared_fonts_honor_the_requested_heading_size_and_weight(self):
        from tkinter import font

        self.assertEqual(self.root.tk.call("tk::pkgconfig", "get", "fontsystem"), "xft")
        heading = font.Font(root=self.root, font=self.window.heading.cget("font"))
        body = font.nametofont("TkDefaultFont", root=self.root)
        self.assertEqual(heading.actual()["size"], 19)
        self.assertEqual(heading.actual()["weight"], "bold")
        self.assertGreater(heading.metrics("linespace"), body.metrics("linespace") * 1.5)

    def test_workspace_options_are_keyboard_reachable_and_open_for_attention(self):
        self.deliver("running", background_registered=True)
        view = self.window.view
        self.root.deiconify()
        self.root.update()
        self.assertFalse(view.options.winfo_ismapped())
        self.assertTrue(self.window.buttons["check"].winfo_ismapped())
        self.assertEqual(view.heading.winfo_rootx(), view.detail.winfo_rootx())
        self.assertEqual(view.heading.winfo_rootx(), view.buttons["open"].winfo_rootx())
        view.disclosure.focus_force()
        view.disclosure.event_generate("<KeyPress-space>")
        view.disclosure.event_generate("<KeyRelease-space>")
        self.root.update()
        self.assertTrue(view.options.winfo_ismapped())
        self.assertTrue(view.buttons["stop"].winfo_ismapped())
        view.disclosure.invoke()
        self.deliver("needs_attention", reason="storage_review_required")
        self.root.update()
        self.assertTrue(view.buttons["storage"].winfo_ismapped())
        self.assertTrue(view.buttons["storage"].instate(("!disabled",)))
        view.disclosure.invoke()
        self.window.render()
        self.assertFalse(view.expanded.get())
        self.commands.spawn.assert_not_called()

    def test_fresh_window_is_read_only_until_setup_is_chosen(self):
        self.assertEqual([request[0] for request in self.requests], ["status"])
        self.deliver("setup_required", start_at_login=False)
        self.commands.spawn.assert_not_called()
        self.assertFalse(self.home.exists())
        self.assertEqual(self.window.heading.cget("text"), "Welcome to Branespace")
        self.window.buttons["open"].invoke()
        self.commands.spawn.assert_called_once_with(
            "open", self.home, foreground=True, expected_update=None
        )
        self.assertEqual(self.window.state, "starting")
        self.assertTrue(self.window.view.opening)
        self.assertEqual(self.window.buttons["open"].cget("text"), "Opening…")
        self.window.open()
        self.commands.spawn.assert_called_once()
        self.deliver("stopped")
        self.assertTrue(self.window.view.opening)
        self.deliver("foreground")
        self.assertFalse(self.window.view.opening)
        self.assertEqual(self.window.buttons["open"].cget("text"), "Open Branespace")

    def test_running_open_feedback_ignores_old_status_and_clears_on_failure(self):
        self.window.first_observation = False
        self.deliver("running", start_at_login=True)
        before = self.window.epoch
        self.window.buttons["open"].invoke()
        self.assertTrue(self.window.view.opening)
        self.assertEqual(self.window.heading.cget("text"), "Opening Branespace…")
        self.window.open()
        self.deliver("running", epoch=before)
        self.assertTrue(self.window.view.opening)
        self.assertEqual([r[0] for r in self.requests].count("open"), 1)
        self.deliver("needs_attention", kind="open", reason="operation_unverified")
        self.assertFalse(self.window.view.opening)
        self.window.dialogs.showerror.assert_called_once()

    def test_update_check_is_explicit_and_does_not_change_running_controls(self):
        self.deliver("running", start_at_login=False, background_registered=True)
        self.assertNotIn("check-updates", [r[0] for r in self.requests])
        self.window.buttons["check"].invoke()
        self.assertEqual(self.requests[-1][0], "check-updates")
        self.assertTrue(self.window.buttons["check"].instate(["disabled"]))
        self.assertFalse(self.window.buttons["open"].instate(["disabled"]))
        self.window.dialogs.askokcancel.return_value = False
        self.deliver(
            "update_check",
            kind="check-updates",
            status="available",
            installed_version="1.0.0",
            installed_revision=1,
            available_version="1.1.0",
            available_revision=2,
            checked_at=1792540000,
            proposal_sha256="a" * 64,
        )
        self.assertEqual(self.window.state, "running")
        self.assertIn(
            "1.1.0 (build 2) is available", self.window.dialogs.askokcancel.call_args.args[1]
        )
        self.window.buttons["check"].invoke()
        self.deliver("needs_attention", kind="check-updates", reason="operation_unverified")
        self.assertIn("could not finish", self.window.dialogs.showinfo.call_args.args[1])
        self.assertEqual(self.window.state, "running")
        self.assertFalse(self.home.exists())
        self.assertNotIn("stop", [r[0] for r in self.requests])
        self.commands.spawn.assert_not_called()

    def test_linux_update_waits_for_handoff_before_closing(self):
        self.window.next_refresh = time.monotonic() + 60
        self.deliver("running", start_at_login=False, background_registered=True)
        self.window.buttons["check"].invoke()
        self.deliver(
            "update_check",
            kind="check-updates",
            status="available",
            installed_version="1.0.0",
            installed_revision=1,
            available_version="1.1.0",
            available_revision=2,
            checked_at=1792540000,
            proposal_sha256="a" * 64,
        )
        self.assertEqual(self.requests[-1][0:2], ("apply-update", "apply-update"))
        self.assertEqual(self.update_selections[-1], "a" * 64)
        self.assertTrue(self.window.busy)
        self.assertFalse(self.window.closing)
        self.deliver("update_launch", kind="apply-update", status="failed")
        self.assertFalse(self.window.closing)
        self.window.dialogs.showerror.assert_called_once()
        self.deliver("update_launch", kind="apply-update", status="launched")
        self.assertTrue(self.window.closing)
        self.assertNotIn("stop", [r[0] for r in self.requests])

    def test_closing_waits_for_the_update_check_without_showing_a_late_dialog(self):
        self.deliver("running", start_at_login=False, background_registered=True)
        self.window.buttons["check"].invoke()
        self.window.close()
        self.assertTrue(self.window.closing)
        self.deliver("update_check", kind="check-updates", status="not_configured")
        self.window.dialogs.showinfo.assert_not_called()
        self.assertNotIn("stop", [r[0] for r in self.requests])

    def test_confirmed_linux_update_waits_for_the_status_child_to_release_the_app(self):
        self.deliver("stopped")
        self.window.refresh()
        status_epoch = self.window.epoch
        self.assertTrue(self.window.polling)
        self.window.buttons["check"].invoke()
        self.deliver(
            "update_check",
            kind="check-updates",
            status="available",
            installed_version="1.0.0",
            installed_revision=1,
            available_version="1.1.0",
            available_revision=2,
            checked_at=1792540000,
            proposal_sha256="b" * 64,
        )
        self.assertTrue(self.window.busy)
        self.assertNotIn("apply-update", [r[0] for r in self.requests])
        self.window.buttons["check"].invoke()
        self.deliver("stopped", epoch=status_epoch)
        self.assertEqual([r[0] for r in self.requests].count("apply-update"), 1)
        self.assertEqual(self.update_selections[-1], "b" * 64)
        self.assertFalse(self.window.polling)
        self.assertFalse(self.window.closing)
        self.deliver("update_launch", kind="apply-update", status="launched")
        self.assertTrue(self.window.closing)

    def test_first_registered_observation_opens_workspace_once(self):
        self.deliver("running", start_at_login=True)
        self.assertEqual([r[0] for r in self.requests].count("open"), 1)
        self.deliver("opened", kind="open")
        self.deliver("running", start_at_login=True)
        self.assertEqual([r[0] for r in self.requests].count("open"), 1)
        self.commands.spawn.assert_not_called()

    def test_package_repair_requires_inspection_and_passes_the_exact_reviewed_update(self):
        self.deliver("needs_attention", reason="update_incomplete", background_registered=True)
        self.assertEqual(self.window.buttons["update"].cget("text"), "Repair interrupted update…")
        for key in ("open", "storage", "disable"):
            self.assertTrue(self.window.buttons[key].instate(["disabled"]))
        self.window.buttons["update"].invoke()
        self.assertEqual(self.requests[-1][0], "package-repair-plan")
        self.window.dialogs.askokcancel.assert_not_called()
        self.deliver(
            "package_update_repair_ready", kind="package-repair-plan", expected_update="a" * 64
        )
        self.assertEqual(self.requests[-1][0], "package-repair")
        self.assertEqual(self.update_selections[-1], "a" * 64)
        self.deliver("updated", kind="action")
        self.deliver("stopped", background_registered=True, start_at_login=True)
        self.commands.spawn.assert_not_called()
        self.assertNotIn("open", [request[0] for request in self.requests])

    def test_package_repair_refusal_cancellation_and_stale_reply_never_apply(self):
        self.deliver("needs_attention", reason="update_incomplete")
        self.window.update()
        self.deliver(
            "needs_attention", kind="package-repair-plan", reason="application_guard_unconfirmed"
        )
        self.window.dialogs.showerror.assert_called_once()
        self.window.update()
        self.window.dialogs.askokcancel.return_value = False
        self.deliver(
            "package_update_repair_ready", kind="package-repair-plan", expected_update="a" * 64
        )
        self.deliver(
            "package_update_repair_ready",
            kind="package-repair-plan",
            epoch=self.window.epoch - 1,
            expected_update="b" * 64,
        )
        self.assertNotIn("package-repair", [request[0] for request in self.requests])

    def test_enable_handoff_finishes_without_stopping_the_background_service(self):
        self.deliver("setup_required", start_at_login=False)
        self.window.open()
        child = self.window.foreground
        self.deliver("foreground", start_at_login=False)
        self.window.buttons["enable"].invoke()
        self.assertEqual(self.requests[-1][0], "enable")
        child.returncode = 0
        self.deliver("running", kind="action", start_at_login=True)
        self.deliver("running", start_at_login=True)
        self.assertIsNone(self.window.foreground)
        self.window.close()
        self.assertNotIn("stop", [r[0] for r in self.requests])
        self.assertFalse(child.terminated)

    def test_disable_requires_confirmation_and_observed_registration(self):
        self.deliver("prepared", start_at_login=False, background_registered=False)
        self.assertTrue(self.window.buttons["disable"].instate(["disabled"]))
        self.window.disable()
        self.window.dialogs.askokcancel.assert_not_called()
        self.deliver("stopped", start_at_login=False, background_registered=True)
        self.assertFalse(self.window.buttons["disable"].instate(["disabled"]))
        self.window.dialogs.askokcancel.return_value = False
        self.window.buttons["disable"].invoke()
        self.assertNotIn("disable", [r[0] for r in self.requests])
        self.window.dialogs.askokcancel.return_value = True
        self.window.buttons["disable"].invoke()
        self.assertEqual(self.requests[-1][0], "disable")
        self.assertTrue(self.window.busy)
        self.deliver("prepared", kind="disable", start_at_login=False, background_registered=False)
        self.deliver("prepared", start_at_login=False, background_registered=False)
        self.assertEqual(self.window.heading.cget("text"), "Background startup is off")
        self.assertTrue(self.window.buttons["disable"].instate(["disabled"]))
        self.assertFalse(self.window.buttons["enable"].instate(["disabled"]))
        self.commands.spawn.assert_not_called()
        self.window.buttons["open"].invoke()
        self.assertEqual(self.commands.spawn.call_args.args[0], "open")
        self.assertTrue(self.commands.spawn.call_args.kwargs["foreground"])

    def test_disable_failure_never_claims_off_or_retries(self):
        self.deliver("stopped", start_at_login=True, background_registered=True)
        self.deliver("opened", kind="open")
        self.window.buttons["disable"].invoke()
        self.deliver("needs_attention", kind="action", reason="service_stop_unverified")
        self.assertTrue(self.window.background_registered)
        self.assertNotEqual(self.window.heading.cget("text"), "Background startup is off")
        self.assertEqual([r[0] for r in self.requests].count("disable"), 1)
        self.window.dialogs.showerror.assert_called_once()

    def test_disable_waits_for_its_foreground_launcher_before_allowing_open(self):
        self.deliver("prepared", background_registered=False)
        self.window.open()
        child = self.window.foreground
        self.deliver("foreground", background_registered=True, start_at_login=True)
        self.window.disable()
        self.assertEqual(self.requests[-1][1], "disable")
        self.deliver("prepared", kind="disable", background_registered=False, start_at_login=False)
        self.assertTrue(self.window.busy)
        self.assertTrue(self.window.buttons["open"].instate(["disabled"]))
        self.assertFalse(child.terminated)
        child.returncode = 0
        self.tick()
        self.assertFalse(self.window.busy)
        self.assertIsNone(self.window.foreground)
        self.assertEqual(self.commands.spawn.call_count, 1)
        self.deliver("prepared", background_registered=False, start_at_login=False)
        self.window.buttons["open"].invoke()
        self.assertEqual(self.commands.spawn.call_count, 2)

    def test_disable_is_unavailable_during_review_or_changed_app(self):
        for state in ("starting", "reviewing_storage", "app_update_required"):
            with self.subTest(state=state):
                self.window.state = state
                self.window.background_registered = True
                self.window.render()
                self.assertTrue(self.window.buttons["disable"].instate(["disabled"]))
                self.window.disable()
        self.assertNotIn("disable", [r[0] for r in self.requests])

    def test_stale_status_after_action_or_instance_change_is_ignored(self):
        self.deliver("setup_required")
        before = self.window.epoch
        self.window.open()
        self.deliver("running", epoch=before, start_at_login=True)
        self.assertEqual(self.window.state, "starting")
        self.assertFalse(self.window.start_at_login)
        self.assertEqual([r[0] for r in self.requests].count("open"), 0)

    def test_unknown_stop_never_advances_to_storage_review(self):
        self.deliver("setup_required")
        self.window.open()
        self.deliver("foreground")
        self.window.storage()
        self.assertEqual(self.requests[-1][0], "stop")
        self.deliver("needs_attention", kind="action", reason="service_stop_unverified")
        self.assertIsNone(self.window.after_stop)
        self.assertEqual(self.commands.spawn.call_count, 1)
        self.window.dialogs.showerror.assert_called_once()
        self.window.foreground.returncode = 0
        self.tick()
        self.assertEqual(self.commands.spawn.call_count, 1)

    def test_storage_review_waits_for_confirmed_stop_and_child_exit(self):
        self.deliver("setup_required")
        self.window.open()
        child = self.window.foreground
        self.deliver("foreground")
        self.window.storage()
        self.deliver("stopped", kind="action")
        self.assertEqual(self.commands.spawn.call_count, 1)
        self.assertTrue(self.window.busy)
        child.returncode = 0
        self.tick()
        self.assertEqual(self.commands.spawn.call_count, 2)
        self.assertEqual(self.commands.spawn.call_args.args[0], "storage-review")

    def test_child_exit_before_stop_acknowledgement_does_not_start_review(self):
        self.deliver("setup_required")
        self.window.open()
        self.deliver("foreground")
        self.window.storage()
        self.window.foreground.returncode = 0
        self.tick()
        self.assertEqual(self.commands.spawn.call_count, 1)
        self.deliver("stopped", kind="action")
        self.assertEqual(self.commands.spawn.call_args.args[0], "storage-review")

    def test_close_setup_waits_for_its_child_and_does_not_kill_a_service(self):
        self.deliver("setup_required")
        self.window.open()
        child = self.window.foreground
        self.window.polling = False
        self.window.dialogs.askokcancel.return_value = False
        self.window.close()
        self.assertFalse(child.terminated)
        self.window.dialogs.askokcancel.return_value = True
        self.window.close()
        self.assertTrue(child.terminated)
        self.assertTrue(self.window.closing)
        self.assertTrue(self.root.winfo_exists())
        child.returncode = 0
        self.tick()
        self.assertNotIn("stop", [r[0] for r in self.requests])
        self.assertIsNone(self.window.timer)

    def test_close_waits_for_pending_status_without_reopening(self):
        self.window.close()
        self.assertTrue(self.window.closing)
        self.deliver("running", start_at_login=True)
        self.assertEqual([r[0] for r in self.requests], ["status"])
        self.assertIsNone(self.window.timer)

    def test_explicit_instance_choice_preserves_previous_selection_on_save_failure(self):
        self.deliver("setup_required")
        self.window.files.askdirectory.return_value = str(self.directory / "next instance")
        with patch.object(self.window.preferences, "save", side_effect=OSError):
            self.window.choose()
        self.assertEqual(self.window.home, self.home)
        self.window.choose()
        self.assertEqual(self.window.home, self.directory / "next instance")
        self.assertFalse(self.window.home.exists())
        self.assertEqual(self.window.preferences.load(self.home), self.window.home)

    def test_update_requires_current_selection_and_forwards_exact_digest(self):
        self.deliver("app_update_required", start_at_login=True)
        self.assertTrue(self.window.buttons["update"].instate(["disabled"]))
        self.deliver("app_update_required", start_at_login=True, expected_update="a" * 64)
        self.window.buttons["update"].invoke()
        self.commands.spawn.assert_called_once_with(
            "update-review", self.home, foreground=True, expected_update="a" * 64
        )

    def test_cold_enable_suppresses_duplicate_clicks_and_continues_after_guided_pairing(self):
        self.deliver("prepared", start_at_login=False, background_registered=False)
        self.window.buttons["enable"].invoke()
        self.assertTrue(self.window.enabling)
        self.assertTrue(self.window.view.opening)
        self.assertEqual(self.window.heading.cget("text"), "Enabling background startup…")
        self.assertEqual(self.window.buttons["enable"].cget("text"), "Enabling background startup…")
        self.window.enable()
        self.window.open()
        self.assertEqual([r[0] for r in self.requests].count("enable"), 1)
        self.commands.spawn.assert_not_called()

        self.deliver("needs_attention", kind="action", reason="browser_pairing_required")
        self.window.dialogs.askokcancel.assert_called_once()
        self.assertTrue(self.window.enabling)
        self.assertTrue(self.window.awaiting_pairing)
        self.commands.spawn.assert_called_once_with(
            "pair", self.home, foreground=True, expected_update=None
        )
        self.window.next_refresh = 0
        self.tick()
        self.assertIn("pairing-status", [r[0] for r in self.requests])
        self.deliver("pairing_pending", kind="pairing-status")
        self.assertTrue(self.window.awaiting_pairing)
        self.deliver("paired", kind="pairing-status")
        self.assertFalse(self.window.awaiting_pairing)
        self.assertTrue(self.window.enabling)
        self.assertEqual([r[0] for r in self.requests].count("enable"), 2)
        self.window.foreground.returncode = 0
        self.deliver("running", kind="action", start_at_login=True, background_registered=True)
        self.assertFalse(self.window.enabling)
        self.assertFalse(self.window.view.opening)
