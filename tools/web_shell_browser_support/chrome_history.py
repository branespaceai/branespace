"""Run the stable seven-turn history scenario on the separately qualified macOS Chrome host."""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path

from branespace.app.runtime.web_shell.installed_core import capture_release_file
from tools.release_support.inputs import validate_qualified_host
from tools.web_shell.acceptance.agentic_ui import AgenticUi
from tools.web_shell.acceptance.onboarding_system_ui import ProductUi
from tools.web_shell.acceptance.phase_contracts import AcceptanceContext, phase_evidence
from tools.web_shell.acceptance.web_shell_acceptance import _require_locked_host
from tools.web_shell.acceptance.web_shell_acceptance_contract import WebShellAcceptanceError
from tools.web_shell.runtime_harness.browser import BrowserPhase
from tools.web_shell.runtime_harness.runtime import installed_web_shell_workspace
from tools.web_shell_acceptance_phases.history_and_attachments import (
    _DRIFT_IMAGE_BYTES,
    _corrupt_disposable_object,
    _create_attachment_fixtures,
    _exercise_history_and_attachments,
)
from tools.web_shell_browser_support.chrome_history_cold import verify
from tools.web_shell_browser_support.chrome_history_driver import chrome_history_browser


class _ChromePhase(BrowserPhase):
    def evidence(self) -> Mapping[str, object]:
        if not self._preflight_empty or not self._postcondition_empty:
            raise WebShellAcceptanceError("Chrome history origin custody is incomplete")
        return {
            "origin_storage_preflight_empty": True,
            "origin_cache_storage_preflight_empty": True,
            "origin_storage_postcondition_empty": True,
            "origin_cache_storage_postcondition_empty": True,
        }


def run_chrome_history(
    context: AcceptanceContext, *, playwright_archive: Path
) -> dict[str, object]:
    validate_qualified_host()
    _require_locked_host(context.lock)
    pin = context.spec.runtime_pin
    if (
        context.source_pins["core"]["commit"] != pin
        or context.lock["release"]["version"] != "0.1.0"
    ):
        raise WebShellAcceptanceError("Chrome history release selection is invalid")
    selected_paths = {
        "core_wheel": context.spec.core_wheel,
        "shell_archive": context.spec.shell_archive,
        "compatibility_lock": context.spec.compatibility_lock,
        "node_executable": context.spec.node_executable,
    }

    def check_inputs() -> None:
        for role, path in selected_paths.items():
            if capture_release_file(path, role=role) != context.captures[role]:
                raise WebShellAcceptanceError("Chrome history release inputs changed")

    check_inputs()
    with installed_web_shell_workspace(context) as workspace:
        workspace.prepare_ollama_agentic_profile()
        fixtures = _create_attachment_fixtures(workspace.root)
        with (
            workspace.launch() as product,
            chrome_history_browser(
                node=context.spec.node_executable,
                archive=playwright_archive,
                work=workspace.root / "chrome",
                launch=product.launch,
                files=(fixtures.image, fixtures.unsupported, fixtures.drift_image),
            ) as (driver, identity),
        ):
            browser = _ChromePhase(
                driver, identity["browser_context_id_sha256"], identity["reduced_motion"]
            )
            ui = ProductUi(browser)
            ui.open(product.launch)
            observations = _exercise_history_and_attachments(
                AgenticUi(browser),
                image=fixtures.image,
                unsupported=fixtures.unsupported,
                drift_image=fixtures.drift_image,
                corrupt_drift_object=lambda: _corrupt_disposable_object(
                    workspace.home,
                    object_id=fixtures.drift_object_id,
                    expected_size=len(_DRIFT_IMAGE_BYTES),
                ),
            )
            selection_count = driver.exchange(["file_input_selection_count"])
            if type(selection_count) is not int or selection_count != 3:
                raise WebShellAcceptanceError("Chrome history file selection count differs")
            storage = ui.finish_session()
        cleanup = workspace.require_quiescent()
        cold = verify(workspace.home, fixtures.image.parent)

    check_inputs()
    return phase_evidence(
        "history_and_attachments",
        {
            **observations,
            **cold,
            "file_input_selection_count": selection_count,
            "fresh_product_process_count": 1,
            "orphan_child_count": cleanup.orphan_child_count,
            "orphan_listener_count": cleanup.orphan_listener_count,
        },
        chrome_session={
            **identity,
            **storage,
            "browser_control_method": "playwright_chromium_cdp",
            "execution_host": "separate_macos_host",
            "core_source_commit": pin,
            "core_wheel_sha256": context.captures["core_wheel"].sha256,
            "shell_archive_sha256": context.captures["shell_archive"].sha256,
            "compatibility_lock_sha256": context.captures["compatibility_lock"].sha256,
        },
    )
