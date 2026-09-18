"""Installed-product System-surface acceptance phase."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass

from tools.web_shell.acceptance.web_shell_acceptance_contract import WebShellAcceptanceError
from tools.web_shell_acceptance_phases.browser import safari_phase
from tools.web_shell_acceptance_phases.contracts import (
    AcceptanceContext,
    phase_evidence,
)
from tools.web_shell_acceptance_phases.onboarding_system_cli import (
    advance_registry_revision,
    advance_settings_revision,
)
from tools.web_shell_acceptance_phases.onboarding_system_fixture import (
    ControlledRegistry,
)
from tools.web_shell_acceptance_phases.onboarding_system_ui import (
    LifecycleMetrics,
    ProductUi,
    configure_local_onboarding,
    open_system,
)
from tools.web_shell_acceptance_phases.runtime import (
    InstalledWebShellWorkspace,
    installed_web_shell_workspace,
)

_COMPUTER_PLUGIN_ID = "ai.branespace.provider.computer.local_macos"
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
        ControlledRegistry() as registry,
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
                    exercise_secret_redisplay=False,
                )
                initial = exercise_initial_system(
                    context,
                    workspace,
                    ui,
                    registry,
                )
            finally:
                sessions.append(ui.finish_session())
        first_cleanup = workspace.require_quiescent()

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
        registry_counts = registry.require_counts(discovery=2, catalog=1)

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
) -> InitialSystemObservation:
    """Exercise live projections and exact fail-closed command reconciliation."""

    open_system(ui)
    health_checks, health_requests, metrics = _exercise_health(ui)
    settings_requests = _exercise_settings_conflict(context, workspace, ui)
    _exercise_plugin_lifecycle(ui)
    ambiguous, conflict, catalogs = _exercise_registry(
        context,
        workspace,
        ui,
        registry,
    )
    _close_system(ui)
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
    ui.click("#system-tab-plugins")
    ui.wait_element("#system-panel-plugins:not([hidden])")
    ui.click_text_prefix("Installed", root="#system-panel-plugins")
    ui.set_value(
        '#system-panel-plugins:not([hidden]) input[type="search"]',
        _COMPUTER_PLUGIN_ID,
    )
    ui.wait_text(
        "#plugin-catalog-results .plugin-card__summary",
        "loaded in this Core process",
    )

    ui.click("#system-tab-profiles")
    ui.wait_element("#system-panel-profiles:not([hidden])")
    model_only = ui.wait_count_at_least(
        '.profile-family-chip[data-family="model-only"]',
        1,
    )
    embedding = _embedding_profile_count(ui)
    _create_sequential_profile(ui)
    sequential = ui.wait_count_at_least(
        '.profile-family-chip[data-family="sequential"]',
        1,
    )
    _close_system(ui)
    return RestartedSystemObservation(
        profile_family_count=sum((model_only > 0, sequential > 0, embedding > 0)),
        runtime_loaded_after_restart=True,
    )


def _exercise_health(ui: ProductUi) -> tuple[int, int, LifecycleMetrics]:
    state = ui.wait_attribute(
        ".system-health",
        "data-node-health-state",
        frozenset({"healthy", "degraded"}),
    )
    if state not in {"healthy", "degraded"}:
        raise WebShellAcceptanceError("System health state was unavailable")
    checks = ui.wait_count_at_least(".system-health__checks li", 1)
    metrics = ui.lifecycle_metrics()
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
    ui.click("#system-tab-settings")
    panel = "#system-panel-settings:not([hidden])"
    ui.wait_element(panel)
    ui.click('button[aria-label="Agentic Engine settings"]')
    plugin_id = ui.selected_settings_plugin_id()
    revision = ui.active_settings_revision()
    editor = f'{panel} textarea[aria-label^="Complete settings document"]'
    ui.set_value(editor, _SETTINGS_DRAFT)
    advance_settings_revision(
        context,
        workspace,
        plugin_id=plugin_id,
        expected_revision=revision,
    )
    path = f"/api/v1/plugin-settings/{plugin_id}"
    ui.configure_fetch_observer(
        method="PUT",
        path=path,
        ambiguous_after_response=False,
    )
    ui.click_text("Save current revision", root=panel)
    ui.wait_text(panel, "newer settings revision")
    requests = ui.request_count(method="PUT", path=path)
    _require_single_request(requests, "stale settings replacement")
    if ui.value(editor) != _SETTINGS_DRAFT:
        raise WebShellAcceptanceError("System settings conflict discarded the operator draft")
    return requests


def _exercise_plugin_lifecycle(ui: ProductUi) -> None:
    ui.click("#system-tab-plugins")
    panel = "#system-panel-plugins:not([hidden])"
    ui.wait_element(panel)
    ui.click_text_prefix("Available", root=panel)
    ui.set_value(f'{panel} input[type="search"]', _COMPUTER_PLUGIN_ID)
    ui.open_plugin(_COMPUTER_PLUGIN_ID)
    dialog = "dialog.plugin-detail-dialog"
    ui.wait_definition_field(dialog, "Source", "Yes")
    ui.wait_definition_field(dialog, "Installed", "No")

    ui.click_text("Install", root=dialog)
    ui.wait_definition_field(dialog, "Installed", "Yes")
    ui.click_text("Enable", root=dialog)
    ui.wait_definition_field(dialog, "Enabled", "Yes")
    ui.click_text("Activate", root=dialog)
    ui.click_text("Confirm activation", root=dialog)
    ui.wait_definition_field(dialog, "Activated", "Yes")
    ui.wait_definition_field(dialog, "Runtime", "Not loaded")
    ui.wait_text(panel, "Restart Core to reconcile the process-local runtime")
    ui.click('button[aria-label="Close plugin details"]')
    ui.wait_hidden(dialog)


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
    ui.click_text("Details", root=".registry-inventory")
    revision = ui.registry_revision()
    ui.click_text("Close", root=dialog)
    ui.wait_hidden(dialog)
    advance_registry_revision(
        context,
        workspace,
        source_id=source_id,
        expected_revision=revision,
    )

    ui.click_text("Edit", root=".registry-inventory")
    display_name = "Acceptance operator draft"
    ui.set_value('input[aria-label="Registry display name"]', display_name)
    ui.set_value('input[aria-label="Registry priority"]', "1")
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

    ui.click_text("Browse", root=".registry-inventory")
    ui.wait_text(dialog, "browsing does not acquire or install plugins")
    ui.wait_text(".registry-catalog", registry.catalog_plugin_id)
    ui.wait_text(
        ".registry-catalog article",
        "Acquisition unavailable in this release.",
    )
    if (
        ui.visible_button_fragment_count(dialog, "install") != 0
        or ui.visible_button_fragment_count(dialog, "acquire") != 0
    ):
        raise WebShellAcceptanceError("registry catalog exposed a remote acquisition action")
    catalogs = registry.require_counts(discovery=2, catalog=1).catalog
    ui.click_text("Close", root=dialog)
    ui.wait_hidden(dialog)
    return ambiguous_requests, conflict_requests, catalogs


def _embedding_profile_count(ui: ProductUi) -> int:
    ui.set_select('select[aria-label="Profile category"]', "embedding")
    return ui.wait_count_at_least(
        'table[aria-label="Saved embedding target profiles"] tbody tr',
        1,
    )


def _create_sequential_profile(ui: ProductUi) -> None:
    ui.set_select('select[aria-label="Profile category"]', "run")
    ui.click_text("Create profile", root="#system-panel-profiles")
    dialog = ".profile-subdialog"
    ui.click('input[name="run-profile-family"][value="sequential"]')
    ui.set_value('input[aria-label="Profile name"]', "Acceptance autonomous profile")
    ui.wait_value('select[aria-label="Autonomous inference model"]')
    ui.wait_value('select[aria-label="Computer resource"]')
    ui.click_text("Create profile", root=dialog)
    ui.wait_hidden(dialog)


def _close_system(ui: ProductUi) -> None:
    ui.click('button[aria-label="Close system settings"]')
    ui.wait_hidden("dialog.system-modal[open]")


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
