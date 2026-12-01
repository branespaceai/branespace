from __future__ import annotations

import json
import socket
import time
import unittest
import urllib.error
import urllib.request
from collections.abc import Callable
from contextlib import nullcontext
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from tools.web_shell.acceptance import onboarding_system_cli, onboarding_system_ui
from tools.web_shell.acceptance.onboarding_system_fixture import (
    ControlledRegistry,
    RegistryCounts,
)
from tools.web_shell.acceptance.onboarding_system_ui import (
    LifecycleMetrics,
    OnboardingSelection,
    ProductUi,
    close_system,
    open_onboarding,
    open_system,
)
from tools.web_shell.acceptance.web_shell_acceptance_contract import WebShellAcceptanceError
from tools.web_shell.runtime_harness.browser import require_scrubbed_url
from tools.web_shell_acceptance_phases import onboarding, system
from tools.web_shell_acceptance_phases.system import (
    InitialSystemObservation,
    RestartedSystemObservation,
    _require_single_request,
)
from tools.web_shell_browser_support.web_shell_browser import WebDriverElement


class ProductLaunchLocationTests(unittest.TestCase):
    def test_root_accepts_a_canonical_session_selection_after_scrubbing(self) -> None:
        browser = Mock()
        origin = "http://127.0.0.1:8766"
        browser.driver.current_url.return_value = (
            origin + "/?session=a31f7c20-ea00-4f82-a12b-fdfc6068034b"
        )
        browser.driver.execute_script.return_value = {
            "routeAdmitted": True,
            "hashEmpty": True,
            "resourceFragmentFree": True,
        }
        require_scrubbed_url(browser, origin=origin, path="/")

    def test_unrelated_or_noncanonical_routes_still_refuse(self) -> None:
        origin = "http://127.0.0.1:8766"
        session = "a31f7c20-ea00-4f82-a12b-fdfc6068034b"
        for path, current in (
            ("/", origin + "/?session=" + session + "#anchor"),
            ("/", origin + "/?session=" + session + "&extra=1"),
            ("/", origin + "/?session=" + session + "&session=" + session),
            ("/", origin + "/?%73ession=" + session),
            ("/", origin + "/?session=" + session.upper()),
            ("/", origin + "/?session=" + session.replace("-4f82", "-0f82")),
            ("/", origin + "/?session=" + session.replace("-a12b", "-012b")),
            ("/", origin + "/?branespace_handoff=fixture"),
            ("/", "http://127.0.0.1:8767/?session=" + session),
            ("/", origin + "/elsewhere?session=" + session),
            ("/developer", origin + "/developer?session=" + session),
        ):
            with self.subTest(path=path, current=current):
                browser = Mock()
                browser.driver.current_url.return_value = current
                with self.assertRaises(WebShellAcceptanceError):
                    require_scrubbed_url(browser, origin=origin, path=path)
                browser.driver.execute_script.assert_not_called()

    def test_document_and_resource_checks_remain_independent_of_webdriver_url(self) -> None:
        origin = "http://127.0.0.1:8766"
        for path in ("/", "/developer"):
            for dirty in (None, "routeAdmitted", "hashEmpty", "resourceFragmentFree"):
                with self.subTest(path=path, dirty=dirty):
                    browser = Mock()
                    browser.driver.current_url.return_value = origin + path
                    browser.driver.execute_script.return_value = {
                        field: field != dirty
                        for field in ("routeAdmitted", "hashEmpty", "resourceFragmentFree")
                    }
                    if dirty is None:
                        require_scrubbed_url(browser, origin=origin, path=path)
                    else:
                        with self.assertRaises(WebShellAcceptanceError):
                            require_scrubbed_url(browser, origin=origin, path=path)


class ControlledRegistryTests(unittest.TestCase):
    def test_explicit_discovery_and_catalog_are_exact_and_counted(self) -> None:
        plugin = "ai.branespace.example"
        fixture = ControlledRegistry(detail_plugin_id=plugin)
        with fixture:
            self.assertEqual(fixture.counts().discovery, 0)
            discovery = _get_json(fixture.origin + "/.well-known/branespace-registry.json")
            catalog = _get_json(fixture.origin + "/api/registry/v1/plugins?page=1&pageSize=12")

            self.assertEqual(discovery["id"], fixture.registry_id)
            self.assertEqual(
                discovery["publicKeys"][0]["status"],
                "active",
            )
            self.assertEqual(catalog["items"][0]["id"], fixture.catalog_plugin_id)
            serialized = json.dumps(catalog, sort_keys=True)
            self.assertIn("https://github.com/branespaceai/branespace", serialized)
            self.assertNotIn("ivansivak", serialized)
            fixture.require_counts(discovery=1, catalog=1, plugin_detail=0)
            for count, query in enumerate(
                (
                    f"q={plugin}&page=2&pageSize=50",
                    f"q={plugin}&pageSize=12",
                    "q=other&pageSize=50",
                ),
                start=2,
            ):
                _get_json(fixture.origin + "/api/registry/v1/plugins?" + query)
                fixture.require_counts(discovery=1, catalog=count, plugin_detail=0)
            _get_json(fixture.origin + f"/api/registry/v1/plugins?q={plugin}&page=1&pageSize=50")
            fixture.require_counts(discovery=1, catalog=5, plugin_detail=1)

        self.assertFalse(fixture._thread.is_alive())

    def test_unexpected_request_is_retained_and_fails_the_closed_count(self) -> None:
        with ControlledRegistry() as fixture:
            for count, path in enumerate(
                (
                    "/not-admitted",
                    "/api/registry/v1/tuf/metadata/1.root.json",
                    "/api/registry/v1/tuf/targets/fixture.bspkg",
                ),
                start=1,
            ):
                with self.subTest(path=path):
                    with self.assertRaises(urllib.error.HTTPError) as caught:
                        _get_json(fixture.origin + path)
                    self.assertEqual(caught.exception.code, 404)
                    caught.exception.close()
                    self.assertEqual(fixture.counts().unexpected, count)
            with self.assertRaisesRegex(
                WebShellAcceptanceError,
                "request boundary changed",
            ):
                fixture.require_counts(discovery=0, catalog=0)

    def test_incomplete_request_is_bounded_and_retained_as_unexpected(self) -> None:
        with ControlledRegistry() as fixture:
            connection = _open_incomplete_request(fixture)
            with connection:
                self.assertTrue(_wait_until(lambda: fixture._server.active_handler_count() == 1))
                self.assertTrue(_connection_was_closed(connection))
                self.assertTrue(_wait_until(lambda: fixture.counts().unexpected == 1))
                self.assertEqual(fixture._server.active_handler_count(), 0)

    def test_close_drains_an_incomplete_request_and_its_non_daemon_handler(self) -> None:
        fixture = ControlledRegistry()
        self.addCleanup(fixture.close)
        fixture.__enter__()
        connection = _open_incomplete_request(fixture)
        with connection:
            self.assertTrue(_wait_until(lambda: fixture._server.active_handler_count() == 1))

            fixture.close()

            self.assertTrue(_connection_was_closed(connection))
            self.assertFalse(fixture._thread.is_alive())
            self.assertEqual(fixture._server.active_handler_count(), 0)
            self.assertEqual(fixture._server.tracked_handler_count(), 0)

    def test_listener_start_failure_closes_listener_and_sanitizes_error(self) -> None:
        fixture = ControlledRegistry()
        self.addCleanup(fixture.close)
        port = int(fixture.origin.rsplit(":", 1)[1])
        with (
            patch.object(
                fixture._thread,
                "start",
                side_effect=RuntimeError("private-start-failure-canary"),
            ),
            self.assertRaisesRegex(
                WebShellAcceptanceError,
                "controlled registry startup failed",
            ) as caught,
        ):
            fixture.__enter__()

        self.assertNotIn("private-start-failure-canary", str(caught.exception))
        self.assertFalse(fixture._thread.is_alive())
        self.assertEqual(fixture._server.socket.fileno(), -1)
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as replacement:
            replacement.bind(("127.0.0.1", port))

    def test_cleanup_failure_stays_sanitized_and_retryable(self) -> None:
        fixture = ControlledRegistry()
        self.addCleanup(fixture.close)
        with (
            patch.object(
                fixture._server,
                "server_close",
                side_effect=RuntimeError("private-cleanup-failure-canary"),
            ),
            self.assertRaisesRegex(
                WebShellAcceptanceError,
                "controlled registry cleanup failed",
            ) as caught,
        ):
            fixture.close()

        self.assertNotIn("private-cleanup-failure-canary", str(caught.exception))
        self.assertFalse(fixture._closed)
        fixture.close()
        self.assertTrue(fixture._closed)


class ProductUiParsingTests(unittest.TestCase):
    def test_settings_sections_and_wizard_use_their_own_open_menu_and_dialog(self) -> None:
        driver = Mock()
        ui = ProductUi(SimpleNamespace(driver=driver))  # type: ignore[arg-type]
        trigger, submenu, plugins, wizard, heading, close = (
            WebDriverElement(name, 1)
            for name in ("system", "settings", "plugins", "wizard", "title", "close")
        )
        initial = ".system-menu__content[role='menu'][aria-label='System options'][data-expanded]"
        submenu_root = ".system-menu__content[role='menu'][aria-label='Settings'][data-expanded]"
        settings_dialog = ".system-modal[role='dialog'][data-expanded]"
        controls = {
            "button[aria-label='Open System menu']": (trigger,),
            f"{initial} [role='menuitem']": (submenu,),
            f"{submenu_root} [role='menuitem']": (plugins, wizard),
            f"{settings_dialog} .br-dialog-window__title": (heading,),
            f"{settings_dialog} button[aria-label='Close system settings']": (close,),
        }
        driver.find_css_all.side_effect = controls.__getitem__
        driver.element_text.side_effect = {
            submenu: "Settings",
            plugins: "Plugins Manager",
            wizard: "Onboarding Wizard",
            heading: "Branespace Settings",
        }.__getitem__
        driver.element_attribute.return_value = None
        driver.element_property.return_value = None
        with patch.object(ui, "wait_element") as opened, patch.object(ui, "wait_hidden") as closed:
            open_system(ui, menu_item="Plugins Manager")
            opened.assert_called_once_with(f"{settings_dialog} .system-surface")
            close_system(ui)
            closed.assert_called_once_with(settings_dialog)
            open_onboarding(ui)
            opened.assert_called_with(".onboarding[role='dialog'][data-expanded]")
        self.assertEqual(
            [call.args[0] for call in driver.click.call_args_list],
            [trigger, submenu, plugins, close, trigger, submenu, wizard],
        )
        controls[f"{submenu_root} [role='menuitem']"] = (wizard, wizard)
        with self.assertRaisesRegex(WebShellAcceptanceError, "ambiguous"):
            open_onboarding(ui)
        self.assertEqual(driver.click.call_args_list[-1].args, (submenu,))

    def test_onboarding_rejects_an_extra_provider_before_fetch_or_save(self) -> None:
        ui = Mock(spec=ProductUi)
        ui.count.return_value = 2
        with (
            patch.object(onboarding_system_ui, "_set_provider"),
            self.assertRaisesRegex(WebShellAcceptanceError, "additional selected provider"),
        ):
            onboarding_system_ui._local_model(ui, "inference", "chat")
        ui.click.assert_not_called()
        ui.click_text.assert_not_called()

    def test_onboarding_preserves_or_selects_the_exact_enabled_role_option(self) -> None:
        group = (
            f'{onboarding_system_ui._WIZARD} [role="group"][aria-label="Ollama inference options"]'
        )
        fetch = f'{group} button[aria-label="Fetch inference models from Ollama"]'
        trigger = f'{group} button[aria-label="Show inference models"]'
        other, target = WebDriverElement("other", 1), WebDriverElement("target", 1)
        attributes = {(other, "data-key"): "another-model", (target, "data-key"): "locked-model"}
        for selected in ("true", "false"):
            with self.subTest(selected=selected):
                driver = Mock()
                ui = ProductUi(SimpleNamespace(driver=driver))
                driver.find_css_all.return_value = (other, target)
                attributes[target, "aria-selected"] = selected
                driver.element_attribute.side_effect = lambda item, name: attributes.get(
                    (item, name)
                )
                driver.element_property.return_value = False
                with (
                    patch.object(onboarding_system_ui, "_set_provider"),
                    patch.object(ui, "count", return_value=1),
                    patch.object(ui, "wait_element"),
                    patch.object(ui, "wait_attribute"),
                    patch.object(ui, "wait_value", return_value="locked-model"),
                    patch.object(ui, "click") as click,
                ):
                    onboarding_system_ui._local_model(ui, "inference", "locked-model")
                selector = driver.find_css_all.call_args.args[0]
                self.assertIn(
                    '[role="option"]:not([aria-disabled="true"]):not([data-disabled])', selector
                )
                if selected == "true":
                    self.assertEqual(
                        [item.args[0] for item in click.call_args_list], [fetch, trigger, trigger]
                    )
                    driver.click.assert_not_called()
                else:
                    self.assertEqual(
                        [item.args[0] for item in click.call_args_list], [fetch, trigger]
                    )
                    driver.click.assert_called_once_with(target)

    def test_onboarding_rejects_an_unavailable_locked_option_and_wrong_display_value(self) -> None:
        target = WebDriverElement("target", 1)
        driver = Mock()
        ui = ProductUi(SimpleNamespace(driver=driver))
        driver.element_property.return_value = False
        states = {"data-key": "other-model", "aria-disabled": "false", "aria-selected": "true"}
        driver.element_attribute.side_effect = lambda _item, name: states.get(name)
        driver.find_css_all.return_value = (target,)
        with (
            patch.object(onboarding_system_ui, "UI_WAIT_SECONDS", 0),
            patch.object(onboarding_system_ui, "_set_provider"),
            patch.object(ui, "count", return_value=1),
            patch.object(ui, "wait_element"),
            patch.object(ui, "wait_attribute"),
            patch.object(ui, "click"),
            patch.object(ui, "wait_value", return_value="different-model"),
        ):
            for key, disabled, reason in (
                ("other-model", "false", "control timed out"),
                ("locked-model", "true", "control timed out"),
                ("locked-model", "false", "different model"),
            ):
                with self.subTest(key=key, disabled=disabled):
                    states.update({"data-key": key, "aria-disabled": disabled})
                    with self.assertRaisesRegex(WebShellAcceptanceError, reason):
                        onboarding_system_ui._local_model(ui, "embedding", "locked-model")
                    driver.click.assert_not_called()

    def test_onboarding_rejects_missing_swapped_or_external_review_rows(self) -> None:
        valid = (
            "Default inference model",
            "Ollama",
            "(chat)",
            "Local path",
            "Default embedding model",
            "Ollama",
            "(embed)",
            "Local path",
        )
        ui = Mock(spec=ProductUi)
        ui.count.return_value = 2
        ui.text.side_effect = valid
        onboarding_system_ui._review_defaults(ui, "chat", "embed")
        for index, wrong in ((0, "Default embedding model"), (6, "(chat)"), (7, "Cloud egress")):
            with self.subTest(index=index):
                cells = list(valid)
                cells[index] = wrong
                ui.text.side_effect = cells
                with self.assertRaisesRegex(WebShellAcceptanceError, "different role or model"):
                    onboarding_system_ui._review_defaults(ui, "chat", "embed")
        ui.count.return_value = 1
        with self.assertRaisesRegex(WebShellAcceptanceError, "review both defaults"):
            onboarding_system_ui._review_defaults(ui, "chat", "embed")
        ui.click.assert_not_called()
        ui.click_text.assert_not_called()

    def test_lifecycle_metrics_accept_exact_distinct_closed_projection(self) -> None:
        driver = _MetricsDriver(
            (
                "Discovered: 12",
                "Installed: 5",
                "Activated: 4",
                "Running: 3",
                "Settings schemas: 2",
                "Capability profiles: 6",
            )
        )

        observed = ProductUi(SimpleNamespace(driver=driver)).lifecycle_metrics()

        self.assertEqual(observed.discovered, 12)
        self.assertEqual(observed.runtime_loaded, 3)

    def test_optional_runtime_is_installed_then_loaded_in_a_fresh_system_view(self) -> None:
        ui = Mock(spec=ProductUi)
        product = Mock()
        product.expected_runtime_rollover.side_effect = nullcontext
        first, restarted = ".live-plugin", ".restarted-plugin"
        with patch.object(
            system, "_open_lifecycle_plugin", side_effect=(first, restarted)
        ) as opened:
            system._exercise_plugin_lifecycle(ui, product)
            system._require_restarted_plugin(ui)
        self.assertEqual(
            [item.args[1] for item in opened.call_args_list], ["available", "installed"]
        )
        self.assertEqual(
            [item.args for item in ui.wait_definition_field.call_args_list],
            [
                (first, "Source", "Yes"),
                (first, "Installed", "No"),
                (first, "Runtime", "Not loaded"),
                (first, "Installed", "Yes"),
                (first, "Enabled", "Yes"),
                (first, "Activation", "Activated"),
                (restarted, "Activation", "Activated"),
                (restarted, "Runtime", "Loaded"),
            ],
        )
        self.assertEqual(
            [(item.args[0], item.kwargs["root"]) for item in ui.click_text.call_args_list],
            [(label, first) for label in ("Install", "Enable", "Activate", "Confirm activation")],
        )
        self.assertEqual(product.expected_runtime_rollover.call_count, 2)
        self.assertEqual(
            [item.args[0] for item in ui.require_managed_plugin_change.call_args_list],
            [
                f"/api/v1/plugins/{system._LIFECYCLE_PLUGIN_ID}/{operation}"
                for operation in ("enable", "activate")
            ],
        )
        for configured in ui.configure_fetch_observer.call_args_list:
            self.assertEqual(configured.kwargs["managed_plugin_id"], system._LIFECYCLE_PLUGIN_ID)
            self.assertEqual(configured.kwargs["method"], "POST")
            self.assertFalse(configured.kwargs["ambiguous_after_response"])
        self.assertEqual(
            [entry.args[0] for entry in ui.click_when_unobscured.call_args_list],
            [
                f'{dialog} button[aria-label="Close plugin details"]'
                for dialog in (first, restarted)
            ],
        )
        driver = Mock()
        controls = ProductUi(SimpleNamespace(driver=driver))
        button = WebDriverElement(_identifier="close", _generation=1)
        with patch.object(controls, "_enabled_element", return_value=button):
            driver.execute_script.side_effect = (False, True)
            with patch.object(onboarding_system_ui.time, "sleep"):
                controls.click_when_unobscured("button")
            driver.click.assert_called_once_with(button)
            driver.click.reset_mock()
            driver.execute_script.side_effect = None
            driver.execute_script.return_value = False
            with (
                patch.object(onboarding_system_ui.time, "monotonic", side_effect=(0, 1000)),
                self.assertRaisesRegex(
                    WebShellAcceptanceError, "unobscured installed product control timed out"
                ),
            ):
                controls.click_when_unobscured("button")
            driver.click.assert_not_called()

    def test_lifecycle_metrics_reject_duplicate_or_zero_stage(self) -> None:
        for values in (
            (
                "Discovered: 12",
                "Installed: 5",
                "Activated: 4",
                "Running: 3",
                "Discovered: 2",
            ),
            (
                "Discovered: 12",
                "Installed: 5",
                "Activated: 4",
                "Running: 0",
            ),
        ):
            with (
                self.subTest(values=values),
                self.assertRaisesRegex(
                    WebShellAcceptanceError,
                    "metrics were incomplete",
                ),
            ):
                ProductUi(SimpleNamespace(driver=_MetricsDriver(values))).lifecycle_metrics()

    def test_request_observation_rejects_non_count_and_non_single_attempts(self) -> None:
        driver = Mock()
        driver.execute_script.return_value = True
        ui = ProductUi(SimpleNamespace(driver=driver))
        with self.assertRaisesRegex(WebShellAcceptanceError, "count was invalid"):
            ui.request_count(method="PUT", path="/api/v1/plugin-settings/example")
        plugin = "ai.branespace.example"
        disable = f"/api/v1/plugins/{plugin}/disable"
        ui.configure_fetch_observer(
            method="POST", path=disable, ambiguous_after_response=False, managed_plugin_id=plugin
        )
        self.assertEqual(
            driver.execute_script.call_args.kwargs["arguments"], ("POST", disable, False, plugin)
        )
        for method, path, ambiguous in (
            ("GET", disable, False),
            ("POST", disable.replace(plugin, "ai.branespace.other"), False),
            ("POST", disable, True),
            ("POST", disable.replace("/disable", "/uninstall"), False),
        ):
            with (
                self.subTest(method=method, path=path, ambiguous=ambiguous),
                self.assertRaisesRegex(WebShellAcceptanceError, "observer was invalid"),
            ):
                ui.configure_fetch_observer(
                    method=method,
                    path=path,
                    ambiguous_after_response=ambiguous,
                    managed_plugin_id=plugin,
                )
        managed_path = "/api/v1/plugins/ai.branespace.example/activate"
        driver.execute_script.reset_mock()
        driver.execute_script.side_effect = (False, None, True)
        with patch.object(onboarding_system_ui.time, "sleep"):
            ui.require_managed_plugin_change(managed_path)
        self.assertEqual(driver.execute_script.call_count, 3)
        driver.execute_script.side_effect = None
        driver.execute_script.return_value = False
        with (
            patch.object(onboarding_system_ui.time, "monotonic", side_effect=(0, 1000)),
            self.assertRaisesRegex(
                WebShellAcceptanceError, "managed plugin lifecycle response timed out"
            ),
        ):
            ui.require_managed_plugin_change(managed_path)
        for count in (0, 2):
            with (
                self.subTest(count=count),
                self.assertRaisesRegex(
                    WebShellAcceptanceError,
                    "not exactly-once",
                ),
            ):
                _require_single_request(count, "adversarial mutation")

    def test_secret_probe_never_accepts_a_short_or_present_marker(self) -> None:
        driver = Mock()
        ui = ProductUi(SimpleNamespace(driver=driver))
        with self.assertRaisesRegex(WebShellAcceptanceError, "marker was invalid"):
            ui.require_secret_absent("short")
        driver.execute_script.return_value = False
        with self.assertRaisesRegex(WebShellAcceptanceError, "remained"):
            ui.require_secret_absent("sensitive-marker-long-enough")


class InstalledCliActorTests(unittest.TestCase):
    def test_cli_failure_is_generic_and_uses_only_closed_environment(self) -> None:
        workspace = Mock(
            root=Path("/private/acceptance"),
            home=Path("/private/acceptance/home"),
            catalog_root=Path("/private/acceptance/catalog"),
        )
        context = SimpleNamespace(installed_python=Path("/installed/python"))

        with (
            patch.object(
                onboarding_system_cli,
                "run_captured_process_result",
                return_value=SimpleNamespace(
                    returncode=1,
                    stdout=b"private-settings-canary",
                    stderr=b"private-settings-canary",
                ),
            ) as run,
            self.assertRaises(WebShellAcceptanceError) as caught,
        ):
            onboarding_system_cli.advance_settings_revision(
                context,
                workspace,
                plugin_id="ai.branespace.core.agentic_engine",
                expected_revision=None,
            )

        self.assertNotIn("private-settings-canary", str(caught.exception))
        command = run.call_args.args[0]
        self.assertEqual(command[:5], ("/installed/python", "-I", "-B", "-m", "branespace"))
        environment = run.call_args.kwargs["environment"]
        self.assertLessEqual(
            set(environment),
            {"HOME", "PATH", "TMPDIR", "PYTHONDONTWRITEBYTECODE", "LANG", "LC_ALL", "LC_CTYPE"},
        )
        workspace.require_current.assert_called_once_with()


class PhaseOrchestrationTests(unittest.TestCase):
    def test_onboarding_uses_two_blank_homes_and_sorts_fresh_sessions(self) -> None:
        registries = (
            _RegistryContext(RegistryCounts(discovery=1, catalog=0, unexpected=0)),
            _RegistryContext(RegistryCounts(discovery=0, catalog=0, unexpected=0)),
        )
        workspaces = (_WorkspaceContext(), _WorkspaceContext())
        browsers = (_BrowserContext("b"), _BrowserContext("a"))
        with (
            patch.object(onboarding, "ControlledRegistry", side_effect=registries),
            patch.object(
                onboarding,
                "installed_web_shell_workspace",
                side_effect=(nullcontext(item) for item in workspaces),
            ),
            patch.object(
                onboarding,
                "safari_phase",
                side_effect=(nullcontext(item) for item in browsers),
            ),
            patch.object(onboarding, "ProductUi", side_effect=_FakeUi),
            patch.object(onboarding, "exercise_registry_probe"),
            patch.object(
                onboarding,
                "configure_local_onboarding",
                return_value=OnboardingSelection(True, True, True),
            ),
        ):
            evidence = onboarding.run(SimpleNamespace(lock={}))

        self.assertEqual(evidence["phase_id"], "onboarding")
        self.assertIn(
            {
                "observation_id": "onboarding.unsupported_embedding_provider_blocked",
                "kind": "boolean",
                "value": True,
            },
            evidence["observations"],
        )
        self.assertEqual(
            [item["session_id_sha256"] for item in evidence["webdriver_sessions"]],
            [_digest("a"), _digest("b")],
        )
        for workspace in workspaces:
            workspace.require_quiescent.assert_called_once_with()

    def test_system_relaunches_one_home_and_emits_closed_counts(self) -> None:
        registry = _RegistryContext(
            RegistryCounts(discovery=4, catalog=2, unexpected=0, plugin_detail=1)
        )
        workspace = _WorkspaceContext()
        browsers = (_BrowserContext("d"), _BrowserContext("c"))
        initial = InitialSystemObservation(
            health_check_count=4,
            lifecycle_metrics=LifecycleMetrics(12, 6, 5, 4),
            health_refresh_request_count=1,
            settings_conflict_request_count=1,
            registry_ambiguous_request_count=1,
            registry_conflict_request_count=1,
            registry_catalog_request_count=1,
        )
        restarted = RestartedSystemObservation(
            profile_family_count=3,
            runtime_loaded_after_restart=True,
        )
        with (
            patch.object(system, "ControlledRegistry", return_value=registry),
            patch.object(
                system,
                "installed_web_shell_workspace",
                return_value=nullcontext(workspace),
            ),
            patch.object(
                system,
                "safari_phase",
                side_effect=(nullcontext(item) for item in browsers),
            ),
            patch.object(system, "ProductUi", side_effect=_FakeUi),
            patch.object(system, "configure_local_onboarding"),
            patch.object(system, "exercise_initial_system", return_value=initial),
            patch.object(system, "exercise_restarted_system", return_value=restarted),
        ):
            evidence = system.run(SimpleNamespace(lock={}))

        self.assertEqual(evidence["phase_id"], "system")
        observations = {item["observation_id"]: item["value"] for item in evidence["observations"]}
        self.assertEqual(observations["system.profile_family_count"], 3)
        self.assertEqual(
            [entry.kwargs for entry in registry.require_counts.call_args_list],
            [
                {"discovery": 3, "catalog": 1, "plugin_detail": 0},
                {"discovery": 4, "catalog": 2, "plugin_detail": 1},
            ],
        )
        self.assertEqual(observations["system.registry_discovery_request_count"], 4)
        self.assertEqual(observations["system.registry_catalog_request_count"], 2)
        self.assertIs(observations["system.remote_catalog_acquisition_absent"], True)
        self.assertEqual(observations["system.orphan_child_count"], 0)
        self.assertEqual(workspace.launch.call_count, 2)
        self.assertEqual(workspace.require_quiescent.call_count, 2)

        with self.subTest("missing onboarded destination"):
            ui = Mock()
            ui.driver.execute_script.return_value = ["", "()"]
            with self.assertRaisesRegex(WebShellAcceptanceError, "destination was unavailable"):
                system._exercise_profile_families(ui)
            ui.click_text.assert_not_called()
        with self.subTest("existing acceptance profile"):
            ui = Mock()
            ui.count.return_value = 1
            with self.assertRaisesRegex(WebShellAcceptanceError, "already exists"):
                system._create_sequential_profile(ui, provider="Provider", model="model")
            ui.click_text.assert_called_once_with("Run profiles", root="#system-panel-profiles")


class _MetricsDriver:
    def __init__(self, values: tuple[str, ...]) -> None:
        self._elements = tuple(
            WebDriverElement(_identifier=f"metric-{index}", _generation=1)
            for index in range(len(values))
        )
        self._values = dict(zip(self._elements, values, strict=True))

    def find_css_all(self, selector: str) -> tuple[WebDriverElement, ...]:
        if selector != "#system-panel-overview .system-overview-stat":
            raise AssertionError("unexpected selector")
        return self._elements

    def element_attribute(self, element: WebDriverElement, name: str) -> str:
        if name != "aria-label":
            raise AssertionError("unexpected attribute")
        return self._values[element]


class _RegistryContext:
    origin = "http://127.0.0.1:8766"

    def __init__(self, counts: RegistryCounts) -> None:
        self._counts = counts
        self.require_counts = Mock(return_value=counts)

    def __enter__(self) -> _RegistryContext:
        return self

    def __exit__(self, *_ignored: object) -> bool:
        return False


class _WorkspaceContext:
    def __init__(self) -> None:
        self.launch = Mock(side_effect=lambda **_ignored: nullcontext(_Product()))
        self.require_quiescent = Mock(
            return_value=SimpleNamespace(orphan_child_count=0, orphan_listener_count=0)
        )


class _Product:
    launch = object()


class _BrowserContext:
    def __init__(self, marker: str) -> None:
        self.marker = marker


class _FakeUi:
    def __init__(self, browser: _BrowserContext) -> None:
        self.browser = browser
        self.open = Mock()

    def finish_session(self) -> dict[str, object]:
        return {
            "session_id_sha256": _digest(self.browser.marker),
            "fresh_w3c_session": True,
            "origin_storage_preflight_empty": True,
            "origin_cache_storage_preflight_empty": True,
            "origin_storage_postcondition_empty": True,
            "origin_cache_storage_postcondition_empty": True,
            "reduced_motion": False,
        }


def _get_json(url: str) -> dict[str, object]:
    with urllib.request.urlopen(url, timeout=2.0) as response:  # noqa: S310
        value = json.loads(response.read())
    if type(value) is not dict:
        raise AssertionError("fixture response was not an object")
    return value


def _open_incomplete_request(fixture: ControlledRegistry) -> socket.socket:
    port = int(fixture.origin.rsplit(":", 1)[1])
    connection = socket.create_connection(("127.0.0.1", port), timeout=2.0)
    connection.settimeout(2.0)
    connection.sendall(
        b"GET /.well-known/branespace-registry.json HTTP/1.1\r\n"
        b"Host: acceptance.invalid\r\n"
        b"X-Incomplete:"
    )
    return connection


def _connection_was_closed(connection: socket.socket) -> bool:
    try:
        return connection.recv(1) == b""
    except ConnectionResetError:
        return True


def _wait_until(
    predicate: Callable[[], object],
    *,
    timeout_seconds: float = 2.0,
) -> bool:
    deadline = time.monotonic() + timeout_seconds
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(0.01)
    return bool(predicate())


def _digest(marker: str) -> str:
    return "sha256:" + marker * 64


if __name__ == "__main__":
    unittest.main()
