"""Public installed CLI and Settings controls for a direct, streaming conversation."""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from uuid import uuid4

from branespace.kernel.domain.agents.presets.composition_presets import validate_preset_revision
from tools.web_shell.acceptance.agentic_ui import AgenticUi
from tools.web_shell.acceptance.onboarding_system_ui import ProductUi, close_system, open_system
from tools.web_shell.acceptance.web_shell_acceptance_contract import WebShellAcceptanceError
from tools.web_shell.runtime_harness.runtime import InstalledWebShellWorkspace
from tools.web_shell.runtime_harness.runtime_setup import (
    PreparedOllamaAgenticProfile,
    _run_cli,
    closed_environment,
)

_ACCESS = "[aria-label='Basic Inference permissions']"
_TABLE = f"{_ACCESS} [aria-label='Basic destination access']"


@dataclass(frozen=True, slots=True, repr=False)
class BasicSessionCommands:
    python: Path
    workspace: InstalledWebShellWorkspace
    profile: PreparedOllamaAgenticProfile
    display_name: str
    revision: str

    @classmethod
    def review(
        cls,
        python: Path | None,
        workspace: InstalledWebShellWorkspace,
        profile: PreparedOllamaAgenticProfile,
    ) -> BasicSessionCommands:
        """Read the exact managed Basic preset created by stock onboarding."""
        if python is None:
            raise WebShellAcceptanceError("installed CLI custody was unavailable")
        output = _run_cli(
            python,
            ("agent-runs", "presets", "show", profile.preset_id, "--home", str(workspace.home)),
            private_root=workspace.root,
            environment=closed_environment(workspace.root, development_registry_url=None),
        )
        fields = {}
        for line in output.decode().splitlines():
            label, sep, value = line.partition(": ")
            if not sep or label in fields:
                raise WebShellAcceptanceError("installed Basic profile metadata was ambiguous")
            fields[label] = json.loads(value)
        expected = {
            "family": "agent.run.composition_preset.model_only.v1",
            "preset_id": profile.preset_id,
            "model_id": profile.model_id,
            "agent_provider_id": profile.agent_provider_id,
            "agent_provider_plugin_id": profile.agent_provider_plugin_id,
            "model_provider_id": profile.model_provider_id,
            "model_provider_plugin_id": profile.model_provider_plugin_id,
        }
        display_name = fields.get("display_name")
        if (
            any(fields.get(key) != value for key, value in expected.items())
            or type(display_name) is not str
            or not display_name.strip()
        ):
            raise WebShellAcceptanceError("installed Basic profile did not match the locked model")
        return cls(
            python,
            workspace,
            profile,
            display_name,
            validate_preset_revision(fields.get("revision")),
        )

    def submit(self, session_id: str, goal: str) -> None:
        """The local CLI admits one visible Browser session turn to Core's running worker."""
        output = _run_cli(
            self.python,
            (
                "agent-sessions",
                "submit",
                session_id,
                "--home",
                str(self.workspace.home),
                "--plugin-source-root",
                str(self.workspace.catalog_root),
                "--preset-id",
                self.profile.preset_id,
                "--preset-revision",
                self.revision,
                "--model-id",
                self.profile.model_id,
                "--goal-text",
                goal,
                "--idempotency-key",
                str(uuid4()),
            ),
            private_arguments=True,
            private_root=self.workspace.root,
            environment=closed_environment(self.workspace.root, development_registry_url=None),
        )
        lines = output.decode().splitlines()
        expected = (
            "duplicate: no",
            "execution: queued for the Core-owned session worker",
            f"session_id: {json.dumps(session_id)}",
            f"preset_id: {json.dumps(self.profile.preset_id)}",
            f"preset_revision: {json.dumps(self.revision)}",
            f"model_id: {json.dumps(self.profile.model_id)}",
        )
        if any(lines.count(line) != 1 for line in expected):
            raise WebShellAcceptanceError("model-only conversation admission was not confirmed")


def authorize_basic_text(agentic: AgenticUi, commands: BasicSessionCommands) -> None:
    ui = ProductUi(agentic.browser)
    open_system(ui, menu_item="Profiles")
    ui.driver.click(
        ui.wait_control(
            "button[aria-label^='View details for ']",
            matches=lambda item: (
                ui.driver.element_attribute(item, "aria-label")
                == f"View details for {commands.display_name}"
            ),
        )
    )
    ui.wait_text(_TABLE, "Needs permission")

    def rows() -> dict:
        value = ui.driver.execute_script(
            "return Object.fromEntries([...document.querySelectorAll(arguments[0]+' tr')]"
            ".map(row=>[row.querySelector('th')?.textContent,row.querySelector('td')?.textContent]));",
            arguments=(_TABLE,),
        )
        if not isinstance(value, dict):
            raise WebShellAcceptanceError("Basic profile permission review was unavailable")
        return value

    grants = (
        "Model access",
        "Conversation context",
        "Retain and compact context",
        "Generate context summaries",
    )
    before = rows()
    if (
        before.get("Model") != commands.profile.model_id
        or before.get("Model provider") != commands.profile.model_provider_id
        or any(before.get(grant) not in {"Allowed", "Needs permission"} for grant in grants)
    ):
        raise WebShellAcceptanceError("Basic profile permission review did not match its selection")
    ui.click_text("Allow model and conversation access", root=".profile-subdialog__actions")
    ui.wait_text(_ACCESS, "Model and conversation access is allowed for Text.")
    after = rows()
    if any(after.get(grant) != "Allowed" for grant in grants):
        raise WebShellAcceptanceError("Basic profile permission grant was not confirmed")
    ui.driver.click(ui.wait_control("button[aria-label='Close profile details']"))
    close_system(ui)
