"""Installed-product System-surface acceptance phase."""

from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import dataclass

from tools.web_shell.acceptance.onboarding_system_cli import (
    advance_registry_revision,
    advance_settings_revision,
)
from tools.web_shell.acceptance.onboarding_system_fixture import (
    ControlledRegistry,
)
from tools.web_shell.acceptance.onboarding_system_ui import (
    LifecycleMetrics,
    ProductUi,
    close_system,
    configure_local_onboarding,
    open_system,
)
from tools.web_shell.acceptance.phase_contracts import (
    AcceptanceContext,
    phase_evidence,
)
from tools.web_shell.acceptance.web_shell_acceptance_contract import WebShellAcceptanceError
from tools.web_shell.runtime_harness.browser import safari_phase
from tools.web_shell.runtime_harness.runtime import (
    InstalledWebShell,
    InstalledWebShellWorkspace,
    installed_web_shell_workspace,
)

_ENGINE_PLUGIN_ID = "ai.branespace.core.agentic_engine"
_LIFECYCLE_PLUGIN_ID = "ai.branespace.provider.public_text_link_filter"
_SETTINGS_DRAFT = '{"max_moves":3}'


@dataclass(frozen=True, slots=True)
class InitialSystemObservation:
    health_check_count: int
    lifecycle_metrics: LifecycleMetrics
    health_refresh_request_count: int
    settings_conflict_request_count: int
    registry_ambiguous_request_count: int
    registry_conflict_request_count: int
    registry_catalog_request_count: int


@dataclass(frozen=True, slots=True)
class RestartedSystemObservation:
    profile_family_count: int
    runtime_loaded_after_restart: bool


def run(context: AcceptanceContext) -> Mapping[str, object]:
    sessions: list[Mapping[str, object]] = []
    with (
        ControlledRegistry(detail_plugin_id=_LIFECYCLE_PLUGIN_ID) as registry,
        installed_web_shell_workspace(context) as workspace,
    ):
        with (
            workspace.launch(development_registry_url=registry.origin) as product,
            safari_phase(context) as browser,
        ):
            ui = ProductUi(browser)
            ui.open(product.launch)
            try:
                configure_local_onboarding(
                    ui,
                    registry,
                    lock=context.lock,
                    exercise_secret_redisplay=False,
                )
                initial = exercise_initial_system(
                    context,
                    workspace,
                    ui,
                    registry,
                    product=product,
                )
            finally:
                sessions.append(ui.finish_session())
        first_cleanup = workspace.require_quiescent()
        registry.require_counts(discovery=3, catalog=1, plugin_detail=0)

        with (
            workspace.launch(development_registry_url=registry.origin) as product,
            safari_phase(context) as browser,
        ):
            ui = ProductUi(browser)
            ui.open(product.launch)
            try:
                restarted = exercise_restarted_system(ui)
            finally:
                sessions.append(ui.finish_session())
        second_cleanup = workspace.require_quiescent()
        # Opening the installed plugin queries the saved source for its exact catalog detail.
        registry_counts = registry.require_counts(discovery=4, catalog=2, plugin_detail=1)

    return phase_evidence(
        "system",
        {
            "activated_plugin_count": initial.lifecycle_metrics.activated,
            "discovered_plugin_count": initial.lifecycle_metrics.discovered,
            "fresh_process_count": 2,
            "health_check_count": initial.health_check_count,
            "health_refresh_request_count": initial.health_refresh_request_count,
            "installed_plugin_count": initial.lifecycle_metrics.installed,
            "orphan_child_count": (
                first_cleanup.orphan_child_count + second_cleanup.orphan_child_count
            ),
            "orphan_listener_count": (
                first_cleanup.orphan_listener_count + second_cleanup.orphan_listener_count
            ),
            "profile_family_count": restarted.profile_family_count,
            "registry_ambiguous_request_count": (initial.registry_ambiguous_request_count),
            "registry_catalog_request_count": registry_counts.catalog,
            "registry_conflict_request_count": initial.registry_conflict_request_count,
            "registry_discovery_request_count": registry_counts.discovery,
            "remote_catalog_acquisition_absent": True,
            "runtime_loaded_after_restart": restarted.runtime_loaded_after_restart,
            "runtime_loaded_plugin_count": initial.lifecycle_metrics.runtime_loaded,
            "settings_conflict_request_count": initial.settings_conflict_request_count,
            "stale_and_ambiguous_mutations_not_retried": True,
        },
        webdriver_sessions=sorted(
            sessions,
            key=lambda session: str(session["session_id_sha256"]),
        ),
    )


def exercise_initial_system(
    context: AcceptanceContext,
    workspace: InstalledWebShellWorkspace,
    ui: ProductUi,
    registry: ControlledRegistry,
    *,
    product: InstalledWebShell,
) -> InitialSystemObservation:
    """Exercise live projections and exact fail-closed command reconciliation."""

    open_system(ui)
    health_checks, health_requests, metrics = _exercise_health(ui)
    settings_requests = _exercise_settings_conflict(context, workspace, ui)
    _exercise_plugin_lifecycle(ui, product)
    ambiguous, conflict, catalogs = _exercise_registry(
        context,
        workspace,
        ui,
        registry,
    )
    close_system(ui)
    return InitialSystemObservation(
        health_check_count=health_checks,
        lifecycle_metrics=metrics,
        health_refresh_request_count=health_requests,
        settings_conflict_request_count=settings_requests,
        registry_ambiguous_request_count=ambiguous,
        registry_conflict_request_count=conflict,
        registry_catalog_request_count=catalogs,
    )


def exercise_restarted_system(ui: ProductUi) -> RestartedSystemObservation:
    """Prove process-local runtime truth and all three disjoint profile families."""

    open_system(ui)
    _require_restarted_plugin(ui)

    families = _exercise_profile_families(ui)
    close_system(ui)
    return RestartedSystemObservation(
        profile_family_count=families,
        runtime_loaded_after_restart=True,
    )


def _exercise_health(ui: ProductUi) -> tuple[int, int, LifecycleMetrics]:
    ui.wait_control(
        '#system-panel-overview .system-overview-stat[aria-label^="Running: "]',
        matches=lambda item: (
            (ui.driver.element_attribute(item, "aria-label") or "")
            .removeprefix("Running: ")
            .isdigit()
        ),
    )
    metrics = ui.lifecycle_metrics()
    ui.click("#system-tab-health")
    state = ui.wait_attribute(
        ".system-health",
        "data-node-health-state",
        frozenset({"healthy", "degraded"}),
    )
    if state not in {"healthy", "degraded"}:
        raise WebShellAcceptanceError("System health state was unavailable")
    checks = ui.wait_count_at_least('table[aria-label="Node health checks"] tbody tr', 1)
    ui.configure_fetch_observer(
        method="GET",
        path="/api/v1/status",
        ambiguous_after_response=False,
    )
    ui.click('button[aria-label="Refresh node health"]')
    ui.wait_attribute(
        ".system-health",
        "data-node-health-state",
        frozenset({"healthy", "degraded"}),
    )
    requests = ui.request_count(method="GET", path="/api/v1/status")
    _require_single_request(requests, "System health refresh")
    return checks, requests, metrics


def _exercise_settings_conflict(
    context: AcceptanceContext,
    workspace: InstalledWebShellWorkspace,
    ui: ProductUi,
) -> int:
    ui.click("#system-tab-plugins")
    ui.set_value('#system-panel-plugins:not([hidden]) input[type="search"]', _ENGINE_PLUGIN_ID)
    ui.open_plugin(_ENGINE_PLUGIN_ID)
    ui.click_text("Open settings", root=".plugin-detail-dialog[data-expanded]")
    panel = ".system-module-dialog[data-expanded]"
    ui.click_text("Settings document", root=panel)
    editor = f'{panel} textarea[aria-label="Complete settings document"]'
    ui.wait_control(editor)
    ui.set_value(editor, _SETTINGS_DRAFT)
    advance_settings_revision(
        context,
        workspace,
        plugin_id=_ENGINE_PLUGIN_ID,
        expected_revision=None,
    )
    path = f"/api/v1/plugin-settings/{_ENGINE_PLUGIN_ID}"
    ui.configure_fetch_observer(
        method="PUT",
        path=path,
        ambiguous_after_response=False,
    )
    ui.click_text("Save settings", root=panel)
    ui.wait_text(panel, "Core has a newer revision. Your draft was preserved.")
    requests = ui.request_count(method="PUT", path=path)
    _require_single_request(requests, "stale settings replacement")
    if ui.value(editor) != _SETTINGS_DRAFT:
        raise WebShellAcceptanceError("System settings conflict discarded the operator draft")
    ui.click(f'{panel} button[aria-label="Close module settings"]')
    ui.wait_hidden(panel)
    return requests


def _exercise_plugin_lifecycle(ui: ProductUi, product: InstalledWebShell) -> None:
    dialog = _open_lifecycle_plugin(ui, "available")
    ui.wait_definition_field(dialog, "Source", "Yes")
    ui.wait_definition_field(dialog, "Installed", "No")
    ui.wait_definition_field(dialog, "Runtime", "Not loaded")

    ui.click_text("Install", root=dialog)
    ui.wait_definition_field(dialog, "Installed", "Yes")
    _perform_managed_plugin_change(ui, product, dialog, operation="enable", button="Enable")
    ui.wait_definition_field(dialog, "Enabled", "Yes")
    ui.click_text("Activate", root=dialog)
    _perform_managed_plugin_change(
        ui, product, dialog, operation="activate", button="Confirm activation"
    )
    ui.wait_definition_field(dialog, "Activation", "Activated")
    _return_from_plugin_details(ui, dialog)


def _perform_managed_plugin_change(
    ui: ProductUi, product: InstalledWebShell, dialog: str, *, operation: str, button: str
) -> None:
    path = f"/api/v1/plugins/{_LIFECYCLE_PLUGIN_ID}/{operation}"
    ui.configure_fetch_observer(
        method="POST",
        path=path,
        ambiguous_after_response=False,
        managed_plugin_id=_LIFECYCLE_PLUGIN_ID,
    )
    with product.expected_runtime_rollover():
        ui.click_text(button, root=dialog)
        ui.require_managed_plugin_change(path)


def _require_restarted_plugin(ui: ProductUi) -> None:
    dialog = _open_lifecycle_plugin(ui, "installed")
    ui.wait_definition_field(dialog, "Activation", "Activated")
    ui.wait_definition_field(dialog, "Runtime", "Loaded")
    _return_from_plugin_details(ui, dialog)


def _return_from_plugin_details(ui: ProductUi, dialog: str) -> None:
    ui.click_when_unobscured(f'{dialog} button[aria-label="Close plugin details"]')
    ui.wait_hidden(dialog)
    if ui.count(".system-modal[data-expanded]") == 0:
        open_system(ui)


def _open_lifecycle_plugin(ui: ProductUi, view: str) -> str:
    ui.click("#system-tab-plugins")
    panel = "#system-panel-plugins:not([hidden])"
    ui.wait_element(panel)
    ui.click(f'{panel} .br-segmented__item:has(input[value="{view}"]) .br-segmented__label')
    ui.set_value(f'{panel} input[type="search"]', _LIFECYCLE_PLUGIN_ID)
    ui.open_plugin(_LIFECYCLE_PLUGIN_ID)
    dialog = ".plugin-detail-dialog[data-expanded]"
    ui.click_text("Technical details", root=dialog)
    ui.wait_definition_field(dialog, "Plugin ID", _LIFECYCLE_PLUGIN_ID)
    return dialog


def _exercise_registry(
    context: AcceptanceContext,
    workspace: InstalledWebShellWorkspace,
    ui: ProductUi,
    registry: ControlledRegistry,
) -> tuple[int, int, int]:
    ui.click("#system-tab-registries")
    panel = "#system-panel-registries:not([hidden])"
    ui.wait_element(panel)
    registry.require_counts(discovery=0, catalog=0)
    ui.click_text("Add registry", root=panel)
    dialog = ".registry-subdialog"
    ui.click('input[name="registry-kind-system-dialog"][value="custom"]')
    ui.set_value(f'{dialog} input[type="url"]', registry.origin)
    ui.click(f'{dialog} input[type="checkbox"]')
    ui.click_text("Check registry", root=dialog)
    ui.wait_text(".registry-proof", registry.registry_id)
    ui.require_identity_digest(".registry-proof")
    registry.require_counts(discovery=1, catalog=0)

    add_path = "/api/v1/plugin-registries"
    ui.configure_fetch_observer(
        method="POST",
        path=add_path,
        ambiguous_after_response=True,
    )
    ui.click_text("Confirm and add", root=dialog)
    ui.wait_text(dialog, "outcome may be unknown")
    ui.wait_text(dialog, "command was not retried")
    ambiguous_requests = ui.request_count(method="POST", path=add_path)
    _require_single_request(ambiguous_requests, "ambiguous registry addition")
    registry.require_counts(discovery=2, catalog=0)
    ui.click_text("Cancel", root=dialog)
    ui.wait_hidden(dialog)

    ui.wait_count_at_least(".registry-inventory tbody tr", 1)
    source_id = ui.registry_source_id()
    row = f'.registry-inventory tr[data-registry-source-id="{source_id}"]'
    ui.click(f'{row} button[aria-label^="Registry details:"]')
    ui.wait_text(dialog, registry.registry_id)
    revision = ui.registry_revision()
    acquisition_reason = ui.registry_field("Acquisition")
    ui.click_text("Close", root=dialog)
    ui.wait_hidden(dialog)
    advance_registry_revision(
        context,
        workspace,
        source_id=source_id,
        expected_revision=revision,
    )

    ui.click(f'{row} button[aria-label^="Edit registry:"]')
    display_name = "Acceptance operator draft"
    ui.set_value('input[aria-label="Registry display name"]', display_name)
    ui.set_value(f"{dialog} input.br-number__input", "1")
    replace_path = f"/api/v1/plugin-registries/{source_id}"
    ui.configure_fetch_observer(
        method="PUT",
        path=replace_path,
        ambiguous_after_response=False,
    )
    ui.click_text("Save changes", root=dialog)
    ui.wait_text(dialog, "newer registry-source revision")
    ui.wait_text(dialog, "command was not retried")
    conflict_requests = ui.request_count(method="PUT", path=replace_path)
    _require_single_request(conflict_requests, "stale registry replacement")
    if ui.value('input[aria-label="Registry display name"]') != display_name:
        raise WebShellAcceptanceError("System registry conflict discarded the operator draft")
    ui.click_text("Cancel", root=dialog)
    ui.wait_hidden(dialog)

    registry.require_counts(discovery=2, catalog=0)
    install_path = f"{replace_path}/acquisition/install"
    ui.configure_fetch_observer(method="POST", path=install_path, ambiguous_after_response=False)
    ui.click(f'{row} button[aria-label^="Browse catalog:"]')
    ui.wait_text(dialog, "Confirm this registry’s signing root before installing its plugins.")
    ui.wait_control(f"{dialog} button", text="Check package signing root")
    card = f'{dialog} .registry-catalog button[data-plugin-id="{registry.catalog_plugin_id}"]'
    ui.click(card)
    details = ".plugin-detail-dialog[role='dialog']"
    ui.wait_text(details, registry.catalog_plugin_id)
    ui.wait_text(f"{details} .plugin-detail-dialog__footer", acquisition_reason)
    if (
        ui.visible_button_fragment_count(details, "install") != 1
        or ui.text(f"{details} .plugin-detail-dialog__footer button:disabled").strip() != "Install"
    ):
        raise WebShellAcceptanceError("untrusted registry release did not withhold installation")
    ui.click(f'{details} button[aria-label="Close plugin details"]')
    ui.wait_hidden(details)
    ui.click_text("Close", root=dialog)
    ui.wait_hidden(dialog)
    if ui.request_count(method="POST", path=install_path) != 0:
        raise WebShellAcceptanceError("registry metadata browsing attempted package installation")
    # Core rechecks the source identity on browse before fetching the catalog.
    # Signing-root or package requests would be unexpected at this metadata-only source.
    catalogs = registry.require_counts(discovery=3, catalog=1).catalog
    return ambiguous_requests, conflict_requests, catalogs


_RUN_TABLE = '#system-panel-profiles table[aria-label="Run profiles"]'
_PROFILE_NAME = "Acceptance autonomous profile"


def _exercise_profile_families(ui: ProductUi) -> int:
    ui.click("#system-tab-profiles")
    ui.wait_element("#system-panel-profiles:not([hidden])")
    basic = ui.wait_control(
        f"{_RUN_TABLE} tbody th .profile-inventory__secondary", text="Basic Inference"
    )
    route = ui.driver.execute_script(
        "const cell=arguments[0].closest('tr').querySelector('.profile-provider-model');"
        "return [cell?.firstChild?.textContent?.trim(),cell?.querySelector('code')?.textContent];",
        arguments=(basic,),
    )
    if (
        type(route) is not list
        or len(route) != 2
        or not all(type(item) is str and item for item in route)
        or not route[1].startswith("(")
        or not route[1].endswith(")")
        or len(route[1]) <= 2
    ):
        raise WebShellAcceptanceError("onboarded Basic Inference destination was unavailable")
    embedding = _embedding_profile_count(ui)
    created = _create_sequential_profile(ui, provider=route[0], model=route[1][1:-1])
    return sum((basic is not None, embedding > 0, created == 1))


def _embedding_profile_count(ui: ProductUi) -> int:
    ui.click_text("Embedding profiles", root="#system-panel-profiles")
    return ui.wait_count_at_least(
        'table[aria-label="Saved embedding target profiles"] tbody tr',
        1,
    )


def _choose_only_profile_option(ui: ProductUi, trigger: str) -> None:
    button = ui.wait_control(trigger)
    ui.driver.click(button)
    listbox = ui.driver.element_attribute(button, "aria-controls")
    if not listbox:
        raise WebShellAcceptanceError("profile picker did not identify its options")
    ui.driver.click(ui.wait_control(f"[role=listbox][id={json.dumps(listbox)}] [role=option]"))


def _create_sequential_profile(ui: ProductUi, *, provider: str, model: str) -> int:
    ui.click_text("Run profiles", root="#system-panel-profiles")
    before = ui.wait_count_at_least(f"{_RUN_TABLE} tbody tr", 1)
    saved = f'{_RUN_TABLE} tr:has(button[aria-label="View details for {_PROFILE_NAME}"])'
    if ui.count(saved):
        raise WebShellAcceptanceError("acceptance profile already exists")
    ui.click_text("Create profile", root="#system-panel-profiles")
    dialog = ".profile-subdialog[data-expanded]"
    ui.click(f'{dialog} .profile-type-card:has(input[value="sequential"]) label')
    ui.driver.send_keys(
        ui.wait_control(f'{dialog} input[aria-label="Profile name"]'), _PROFILE_NAME
    )
    ui.click_text("Next", root=dialog)
    options = f"{dialog} [role=listbox] [role=option]"
    ui.click(f'{dialog} button[aria-label="Inference provider"]')
    ui.driver.click(ui.wait_control(options, text=provider))
    ui.click_text("Fetch models", root=dialog)
    ui.click(f'{dialog} button[aria-label="Show inference model choices"]')
    ui.driver.click(
        ui.wait_control(
            options, matches=lambda item: ui.driver.element_attribute(item, "data-value") == model
        )
    )
    _choose_only_profile_option(ui, f'{dialog} button[aria-label="Context compaction"]')
    ui.click_text("Next", root=dialog)
    ui.wait_text(f"{dialog} .profile-wizard__intro h3", "Memory")
    ui.click_text("Next", root=dialog)
    computer_picker = (
        f'{dialog} button[aria-label="Computer resource"][data-value]:not([data-value=""])'
    )
    _choose_only_profile_option(ui, computer_picker)
    computer = ui.text(computer_picker).strip()
    if not computer:
        raise WebShellAcceptanceError("selected Computer was unavailable")
    ui.click_text("Next", root=dialog)
    ui.wait_text(f"{dialog} .profile-wizard__intro h3", "Tools & connections")
    ui.click_text("Next", root=dialog)
    review = f'{dialog} table[aria-label="Review profile"]'
    for selected in (_PROFILE_NAME, model, computer):
        ui.wait_text(review, selected)
    default = f'{dialog} input[aria-label="Use as the default"]'
    if ui.driver.element_property(ui.wait_element(default), "checked") is True:
        ui.click(f'{dialog} .br-checkbox:has(input[aria-label="Use as the default"]) label')
        ui.wait_element(f"{default}:not(:checked)")
    ui.click_text("Finish", root=dialog)
    ui.wait_hidden(dialog)
    ui.wait_control(f"{saved} th .profile-inventory__secondary", text="Agent")
    created = ui.count(saved)
    if ui.count(f"{_RUN_TABLE} tbody tr") != before + 1 or created != 1:
        raise WebShellAcceptanceError(
            "creating one Agent profile changed the inventory unexpectedly"
        )
    return created


def _require_single_request(count: int, label: str) -> None:
    if count != 1:
        raise WebShellAcceptanceError(f"{label} was not exactly-once")


__all__ = (
    "InitialSystemObservation",
    "RestartedSystemObservation",
    "exercise_initial_system",
    "exercise_restarted_system",
    "run",
)
