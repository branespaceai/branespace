from __future__ import annotations

import re
import unittest
from dataclasses import dataclass

from tests.support.architecture.web_shell import (
    WEB_SHELL_PERMISSION_RECOVERY_ROUTE,
    shell_web_files_containing,
    shell_web_files_containing_case_insensitive,
    shell_web_files_containing_header_key,
    shell_web_function_option_names,
    shell_web_required_source,
    shell_web_source_map,
)

_SHELL_ROOT = "host/app/ShellRoot.tsx"
_DIAGNOSTICS = "styles/chrome/diagnostics.css"
_READ_PANEL = "host/permissions/PermissionReadPanel.tsx"


@dataclass(frozen=True)
class _ReadDisplay:
    route: str
    client: str
    contract: str
    panel: str
    component: str
    fetch: str
    heading: str


_DECISION = _ReadDisplay(
    route="/api/v1/permission-decisions/inspect",
    client="bridge/governance/permissions/permissionDecisionClient.ts",
    contract="contracts/governance/permissions/permissionDecision.ts",
    panel="host/permissions/PermissionDecisionPanel.tsx",
    component="PermissionDecisionPanel",
    fetch="fetchPermissionDecision",
    heading="Permission decision",
)
_AUDIT = _ReadDisplay(
    route="/api/v1/permission-grants/audit",
    client="bridge/governance/permissions/permissionGrantAuditClient.ts",
    contract="contracts/governance/permissions/permissionGrantAudit.ts",
    panel="host/permissions/PermissionGrantAuditPanel.tsx",
    component="PermissionGrantAuditPanel",
    fetch="fetchPermissionGrantAudit",
    heading="Permission audit",
)

_BROWSER_STORAGE = ("localStorage", "sessionStorage", "indexedDB", "document.cookie")
_BROWSER_STATE = (*_BROWSER_STORAGE, "window.location.hash", "branespace_handoff")
_SOURCE_ROOTS = ("plugin_source_root", "plugin_source_roots", "source_root", "source_roots")
_PROBE_OPERATIONS = (
    "generateCapabilityInvocationIdempotencyKey",
    "invokeSystemProviderProbe",
    "preflightSystemProviderProbe",
)
_AUTHORITY = (
    "Authorization",
    "Idempotency-Key",
    "getCommandAuthorityToken",
    "bootstrapShellAuthorityFromLocation",
    *_PROBE_OPERATIONS,
)
_PERMISSION_CHANGES = (
    "permission-grants grant",
    "permission-grants revoke",
    "grantPermission",
    "revokePermission",
    "Grant permission",
    "Revoke permission",
)
_COMMAND_CONTROLS = ("Provider selector", "payload editor", "Command history", "Replay")
_DISPLAY_CONTROLS = (
    *_PERMISSION_CHANGES,
    "Approve permission",
    "Prompt approval",
    *_COMMAND_CONTROLS,
    *_SOURCE_ROOTS,
)


class ArchitectureBoundaryTests(unittest.TestCase):
    def test_web_shell_permission_decision_display_allows_only_read_surface(
        self,
    ) -> None:
        self.assert_read_display(
            _DECISION,
            identifier_fragment="PermissionDecision",
            contract_phrases=("permission decision response",),
            forbidden_fields=("provider_id=", "provider_id:", "requested_provider_id"),
        )

    def test_web_shell_permission_audit_display_allows_only_read_surface(
        self,
    ) -> None:
        self.assert_read_display(
            _AUDIT,
            identifier_fragment="PermissionGrant",
            contract_phrases=("permission grant audit", "grant audit", "revoke audit"),
        )

    def assert_read_display(
        self,
        display: _ReadDisplay,
        *,
        identifier_fragment: str,
        contract_phrases: tuple[str, ...],
        forbidden_fields: tuple[str, ...] = (),
    ) -> None:
        sources = shell_web_source_map()
        guarded = (display.client, display.contract, display.panel, _DIAGNOSTICS)
        route_files = shell_web_files_containing(sources, display.route)
        allowed = {display.heading: (*guarded, _SHELL_ROOT)}
        for phrase in contract_phrases:
            allowed[phrase] = (display.contract,)
        route_offenders = tuple(path for path in route_files if path != display.client)
        phrase_offenders = tuple(
            f"{path} references {phrase}"
            for phrase, files in allowed.items()
            for path in shell_web_files_containing_case_insensitive(sources, phrase)
            if path not in files
        )
        self.assertEqual(route_files, (display.client,))
        self.assertEqual(route_offenders, ())
        self.assertEqual(phrase_offenders, ())

        root = shell_web_required_source(sources, _SHELL_ROOT)
        product, console = root.split("function DeveloperConsole", maxsplit=1)
        console = console.split("export function shellApplicationForPath", maxsplit=1)[0]
        self.assertIn(
            f'import {{ {display.component} }} from "../permissions/{display.component}";',
            root,
        )
        self.assertIn(f"<{display.component} />", console)
        self.assertNotIn(f"<{display.component}", product)
        identifiers = frozenset(
            identifier
            for identifier in re.findall(r"\b[A-Za-z_][A-Za-z0-9_]*\b", root)
            if identifier_fragment in identifier
        )
        self.assertEqual(identifiers, frozenset({display.component}))

        display_source = "".join(sources[path] for path in guarded if path in sources)
        display_source += shell_web_required_source(sources, _READ_PANEL)
        forbidden = (
            "@router.post",
            "@router.put",
            "@router.patch",
            "@router.delete",
            "postJson",
            *_AUTHORITY,
            *_DISPLAY_CONTROLS,
            *forbidden_fields,
            *_BROWSER_STATE,
        )
        self.assertEqual([symbol for symbol in forbidden if symbol in display_source], [])

        self.assertEqual(
            shell_web_files_containing_header_key({_SHELL_ROOT: root}, "Authorization"), ()
        )
        root_forbidden = (
            display.route,
            display.fetch,
            "postJson",
            "Idempotency-Key",
            "getCommandAuthorityToken",
            *_PROBE_OPERATIONS,
            *_DISPLAY_CONTROLS,
            *_BROWSER_STATE,
        )
        self.assertEqual([symbol for symbol in root_forbidden if symbol in root], [])

    def test_web_shell_permission_audit_client_is_read_only(self) -> None:
        self.assert_read_client(
            _AUDIT,
            required=("parsePermissionGrantAuditResponse", 'new URLSearchParams({ limit: "50" })'),
            forbidden_fields=("caller_plugin_id", "capability_name", "after_sequence"),
        )

    def test_web_shell_permission_decision_client_is_read_only(self) -> None:
        self.assert_read_client(
            _DECISION,
            required=(
                "parsePermissionDecisionResponse",
                "caller_plugin_id: PERMISSION_GATE_CALLER_PLUGIN_ID",
                "capability_name: PERMISSION_GATE_CAPABILITY_NAME",
                "system.permission_gate_probe.observe",
                "const PERMISSION_GATE_CALLER_PLUGIN_ID = [",
                '"ai.branespace.system"',
                '"permission_gate_probe_caller"',
                '].join(".")',
            ),
            forbidden_fields=(
                "provider_id",
                '"permission_gate_probe"',
                "'permission_gate_probe'",
                "`permission_gate_probe`",
            ),
        )

    def assert_read_client(
        self,
        display: _ReadDisplay,
        *,
        required: tuple[str, ...],
        forbidden_fields: tuple[str, ...],
    ) -> None:
        sources = shell_web_source_map()
        self.assertEqual(shell_web_files_containing(sources, display.route), (display.client,))
        client = shell_web_required_source(sources, display.client)
        self.assertEqual(
            shell_web_function_option_names(client, display.fetch),
            frozenset({"apiBase", "signal"}),
        )
        self.assertIn("fetchJson<unknown>(", client)
        self.assertIn(f"`{display.route}?${{query.toString()}}`", client)
        for snippet in required:
            self.assertIn(snippet, client)
        self.assertNotIn("postJson", client)
        forbidden = (
            "Authorization",
            "Idempotency-Key",
            "getCommandAuthorityToken",
            "generateCapabilityInvocationIdempotencyKey",
            "branespace_handoff",
            *_SOURCE_ROOTS,
            *forbidden_fields,
            "body:",
            "method:",
            *_BROWSER_STORAGE,
        )
        self.assertEqual([symbol for symbol in forbidden if symbol in client], [])

    def test_web_shell_permission_promptability_client_is_authorized_read_only(
        self,
    ) -> None:
        sources = shell_web_source_map()
        promptability_route_files = shell_web_files_containing(
            sources,
            "/api/v1/permission-promptability/system-gate",
        )

        self.assertEqual(
            promptability_route_files,
            ("bridge/governance/permissions/permissionPromptabilityClient.ts",),
        )

        client_source = shell_web_required_source(
            sources,
            "bridge/governance/permissions/permissionPromptabilityClient.ts",
        )
        self.assertIn("createPermissionPromptabilityOperations", client_source)
        self.assertIn("async fetchPermissionPromptability(", client_source)
        self.assertIn("client.get(", client_source)
        self.assertIn(
            '"/api/v1/permission-promptability/system-gate"',
            client_source,
        )
        self.assertNotIn("Authorization", client_source)
        self.assertIn("parsePermissionPromptabilityResponse", client_source)
        forbidden_symbols = (
            "postJson",
            "Idempotency-Key",
            "new URLSearchParams",
            "body:",
            "method:",
            "caller_plugin_id",
            "capability_name",
            "provider_id",
            "payload",
            "risk_class",
            "actor_id",
            "source_root",
            "plugin_source_root",
            *_BROWSER_STATE,
        )
        offenders = [symbol for symbol in forbidden_symbols if symbol in client_source]

        self.assertEqual(offenders, [])

    def test_web_shell_permission_recovery_client_is_fixed_bodyless_post(self) -> None:
        sources = shell_web_source_map()
        client_source = shell_web_required_source(
            sources,
            "bridge/governance/permissions/permissionRecoveryClient.ts",
        )
        self.assertIn("createPermissionRecoveryOperations", client_source)
        self.assertIn("async recoverPermissionGate(", client_source)
        self.assertIn(
            f'const SYSTEM_GATE_RECOVERY_PATH = "{WEB_SHELL_PERMISSION_RECOVERY_ROUTE}";',
            client_source,
        )
        self.assertIn(
            "client.postWithoutBody(SYSTEM_GATE_RECOVERY_PATH, {",
            client_source,
        )
        self.assertIn(WEB_SHELL_PERMISSION_RECOVERY_ROUTE, client_source)
        self.assertNotIn("Authorization", client_source)
        self.assertIn("parsePermissionRecoveryResponse", client_source)
        self.assertNotIn("postJson", client_source)
        self.assertIsNone(
            re.search(
                r"(?:^|[,{])\s*(?:body|[\"']body[\"'])\s*:",
                client_source,
                flags=re.MULTILINE,
            )
        )
        self.assertIsNone(
            re.search(
                rf"{re.escape(WEB_SHELL_PERMISSION_RECOVERY_ROUTE)}\?",
                client_source,
            )
        )
        self.assertNotIn("`${SYSTEM_GATE_RECOVERY_PATH}?", client_source)
        forbidden_symbols = (
            "Content-Type",
            "Idempotency-Key",
            "body:",
            "JSON.stringify",
            "URLSearchParams",
            "new URLSearchParams",
            "caller_plugin_id",
            "callerPluginId",
            "capability_name",
            "capabilityName",
            "provider_id",
            "providerId",
            "payload",
            "risk_class",
            "riskClass",
            "actor_id",
            "actorId",
            "prompt_id",
            "promptId",
            "request_id",
            "requestId",
            "source_root",
            "sourceRoot",
            "plugin_source_root",
            "pluginSourceRoot",
            *_BROWSER_STATE,
            "/api/v1/capability-invocations",
            "retry",
            "replay",
        )
        self.assertEqual(
            [symbol for symbol in forbidden_symbols if symbol in client_source],
            [],
        )

    def test_web_shell_permission_audit_panel_is_read_only(self) -> None:
        self.assert_read_panel(_AUDIT, styles=("permission-audit-panel", "permission-audit-entry"))

    def test_web_shell_permission_decision_panel_is_read_only(self) -> None:
        self.assert_read_panel(
            _DECISION,
            styles=("permission-decision-panel", "permission-decision-result"),
            forbidden_controls=(
                "<form",
                "<input",
                "<textarea",
                "<select",
                "contenteditable",
                "contentEditable",
            ),
        )

    def assert_read_panel(
        self,
        display: _ReadDisplay,
        *,
        styles: tuple[str, ...],
        forbidden_controls: tuple[str, ...] = (),
    ) -> None:
        sources = shell_web_source_map()
        root = shell_web_required_source(sources, _SHELL_ROOT)
        panel = shell_web_required_source(sources, display.panel)
        shared = shell_web_required_source(sources, _READ_PANEL)
        css = shell_web_required_source(sources, _DIAGNOSTICS)
        panel_sources = (
            shell_web_required_source(sources, display.client)
            + shell_web_required_source(sources, display.contract)
            + panel
            + shared
        )
        self.assertIn(display.component, root)
        self.assertIn('import { PermissionReadPanel } from "./PermissionReadPanel";', panel)
        self.assertIn("<PermissionReadPanel", panel)
        self.assertIn(f"read={{{display.fetch}}}", panel)
        self.assertIn(display.heading, panel)
        self.assertIn("Refresh", shared)
        for style in styles:
            self.assertIn(style, css)

        forbidden = (
            *forbidden_controls,
            *_AUTHORITY,
            "postJson",
            *_PERMISSION_CHANGES,
            "Approve",
            "Prompt",
            *_COMMAND_CONTROLS,
            *_SOURCE_ROOTS,
            *_BROWSER_STATE,
        )
        self.assertEqual([symbol for symbol in forbidden if symbol in panel_sources], [])
