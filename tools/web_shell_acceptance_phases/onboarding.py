"""Blank-home installed-product onboarding acceptance phase."""

from __future__ import annotations

from collections.abc import Mapping

from tools.web_shell.acceptance.onboarding_system_fixture import (
    ControlledRegistry,
)
from tools.web_shell.acceptance.onboarding_system_ui import (
    ProductUi,
    configure_local_onboarding,
    exercise_registry_probe,
)
from tools.web_shell.acceptance.phase_contracts import (
    AcceptanceContext,
    phase_evidence,
)
from tools.web_shell.runtime_harness.browser import safari_phase
from tools.web_shell.runtime_harness.runtime import installed_web_shell_workspace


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
                exercise_registry_probe(ui, registry)
            finally:
                sessions.append(ui.finish_session())
        probe_cleanup = workspace.require_quiescent()
        probe_counts = registry.require_counts(discovery=1, catalog=0)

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
                selection = configure_local_onboarding(
                    ui,
                    registry,
                    lock=context.lock,
                    exercise_secret_redisplay=True,
                )
            finally:
                sessions.append(ui.finish_session())
        local_cleanup = workspace.require_quiescent()
        local_counts = registry.require_counts(discovery=0, catalog=0)

    return phase_evidence(
        "onboarding",
        {
            "blank_home_count": 2,
            "unsupported_embedding_provider_blocked": selection.unsupported_embedding_provider_blocked,
            "embedding_default_independent": selection.embedding_model_present,
            "inference_default_independent": selection.inference_model_present,
            "local_source_registry_request_count": (local_counts.discovery + local_counts.catalog),
            "orphan_child_count": (
                probe_cleanup.orphan_child_count + local_cleanup.orphan_child_count
            ),
            "orphan_listener_count": (
                probe_cleanup.orphan_listener_count + local_cleanup.orphan_listener_count
            ),
            "registry_probe_catalog_request_count": probe_counts.catalog,
            "registry_probe_discovery_request_count": probe_counts.discovery,
            "runtime_generation_usable_without_restart": True,
            "secret_redisplay_absent": True,
        },
        webdriver_sessions=sorted(
            sessions,
            key=lambda session: str(session["session_id_sha256"]),
        ),
    )


__all__ = ("run",)
