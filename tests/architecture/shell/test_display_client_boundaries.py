from __future__ import annotations

import re
import unittest

from tests.support.architecture.web_shell import (
    WEB_SHELL_PERMISSION_RECOVERY_ROUTE,
    shell_web_files_containing,
    shell_web_files_containing_case_insensitive,
    shell_web_files_containing_header_key,
    shell_web_function_option_names,
    shell_web_required_source,
    shell_web_source_map,
)


class ArchitectureBoundaryTests(unittest.TestCase):
    def test_web_shell_permission_decision_display_allows_only_read_surface(
        self,
    ) -> None:
        sources = shell_web_source_map()
        decision_allowed_files = (
            "bridge/governance/permissions/permissionDecisionClient.ts",
            "contracts/governance/permissions/permissionDecision.ts",
            "host/permissions/PermissionDecisionPanel.tsx",
            "host/app/ShellRoot.tsx",
            "styles/chrome/diagnostics.css",
        )
        decision_guarded_files = (
            "bridge/governance/permissions/permissionDecisionClient.ts",
            "contracts/governance/permissions/permissionDecision.ts",
            "host/permissions/PermissionDecisionPanel.tsx",
            "styles/chrome/diagnostics.css",
        )
        decision_route_files = shell_web_files_containing(
            sources,
            "/api/v1/permission-decisions/inspect",
        )
        decision_phrase_allowed_files = {
            "Permission decision": frozenset(decision_allowed_files),
            "permission decision response": frozenset(
                {"contracts/governance/permissions/permissionDecision.ts"}
            ),
        }
        route_offenders = tuple(
            relative_path
            for relative_path in decision_route_files
            if relative_path != "bridge/governance/permissions/permissionDecisionClient.ts"
        )
        phrase_offenders = tuple(
            f"{relative_path} references {phrase}"
            for phrase, allowed_files in decision_phrase_allowed_files.items()
            for relative_path in shell_web_files_containing_case_insensitive(
                sources,
                phrase,
            )
            if relative_path not in allowed_files
        )

        self.assertEqual(
            decision_route_files, ("bridge/governance/permissions/permissionDecisionClient.ts",)
        )
        self.assertEqual(route_offenders, ())
        self.assertEqual(phrase_offenders, ())

        shell_root_source = shell_web_required_source(sources, "host/app/ShellRoot.tsx")
        product_shell_source, developer_console_source = shell_root_source.split(
            "function DeveloperConsole", maxsplit=1
        )
        developer_console_source = developer_console_source.split(
            "export function shellApplicationForPath", maxsplit=1
        )[0]
        self.assertIn(
            'import { PermissionDecisionPanel } from "../permissions/PermissionDecisionPanel";',
            shell_root_source,
        )
        self.assertIn("<PermissionDecisionPanel />", developer_console_source)
        self.assertNotIn("<PermissionDecisionPanel", product_shell_source)
        decision_identifiers = frozenset(
            identifier
            for identifier in re.findall(r"\b[A-Za-z_][A-Za-z0-9_]*\b", shell_root_source)
            if "PermissionDecision" in identifier
        )
        self.assertEqual(
            decision_identifiers,
            frozenset({"PermissionDecisionPanel"}),
        )

        decision_sources = "".join(
            sources[relative_path]
            for relative_path in decision_guarded_files
            if relative_path in sources
        )
        forbidden_symbols = (
            "@router.post",
            "@router.put",
            "@router.patch",
            "@router.delete",
            "postJson",
            "Authorization",
            "Idempotency-Key",
            "getCommandAuthorityToken",
            "bootstrapShellAuthorityFromLocation",
            "generateCapabilityInvocationIdempotencyKey",
            "invokeSystemProviderProbe",
            "preflightSystemProviderProbe",
            "permission-grants grant",
            "permission-grants revoke",
            "grantPermission",
            "revokePermission",
            "Grant permission",
            "Revoke permission",
            "Approve permission",
            "Prompt approval",
            "Provider selector",
            "payload editor",
            "Command history",
            "Replay",
            "plugin_source_root",
            "plugin_source_roots",
            "source_root",
            "source_roots",
            "provider_id=",
            "provider_id:",
            "requested_provider_id",
            "localStorage",
            "sessionStorage",
            "indexedDB",
            "document.cookie",
            "window.location.hash",
            "branespace_handoff",
        )
        offenders = [symbol for symbol in forbidden_symbols if symbol in decision_sources]

        self.assertEqual(offenders, [])

        self.assertEqual(
            shell_web_files_containing_header_key(
                {"host/app/ShellRoot.tsx": shell_root_source}, "Authorization"
            ),
            (),
        )
        shell_root_forbidden_symbols = (
            "/api/v1/permission-decisions/inspect",
            "fetchPermissionDecision",
            "postJson",
            "Idempotency-Key",
            "getCommandAuthorityToken",
            "generateCapabilityInvocationIdempotencyKey",
            "invokeSystemProviderProbe",
            "preflightSystemProviderProbe",
            "permission-grants grant",
            "permission-grants revoke",
            "grantPermission",
            "revokePermission",
            "Grant permission",
            "Revoke permission",
            "Approve permission",
            "Prompt approval",
            "Provider selector",
            "payload editor",
            "Command history",
            "Replay",
            "plugin_source_root",
            "plugin_source_roots",
            "source_root",
            "source_roots",
            "localStorage",
            "sessionStorage",
            "indexedDB",
            "document.cookie",
            "window.location.hash",
            "branespace_handoff",
        )
        self.assertEqual(
            [symbol for symbol in shell_root_forbidden_symbols if symbol in shell_root_source],
            [],
        )

    def test_web_shell_permission_audit_display_allows_only_read_surface(
        self,
    ) -> None:
        sources = shell_web_source_map()
        audit_allowed_files = (
            "bridge/governance/permissions/permissionGrantAuditClient.ts",
            "contracts/governance/permissions/permissionGrantAudit.ts",
            "host/permissions/PermissionGrantAuditPanel.tsx",
            "host/app/ShellRoot.tsx",
            "styles/chrome/diagnostics.css",
        )
        audit_guarded_files = (
            "bridge/governance/permissions/permissionGrantAuditClient.ts",
            "contracts/governance/permissions/permissionGrantAudit.ts",
            "host/permissions/PermissionGrantAuditPanel.tsx",
            "styles/chrome/diagnostics.css",
        )
        audit_route_files = shell_web_files_containing(
            sources,
            "/api/v1/permission-grants/audit",
        )
        audit_phrase_allowed_files = {
            "Permission audit": frozenset(audit_allowed_files),
            "permission grant audit": frozenset(
                {"contracts/governance/permissions/permissionGrantAudit.ts"}
            ),
            "grant audit": frozenset({"contracts/governance/permissions/permissionGrantAudit.ts"}),
            "revoke audit": frozenset({"contracts/governance/permissions/permissionGrantAudit.ts"}),
        }
        route_offenders = tuple(
            relative_path
            for relative_path in audit_route_files
            if relative_path != "bridge/governance/permissions/permissionGrantAuditClient.ts"
        )
        phrase_offenders = tuple(
            f"{relative_path} references {phrase}"
            for phrase, allowed_files in audit_phrase_allowed_files.items()
            for relative_path in shell_web_files_containing_case_insensitive(
                sources,
                phrase,
            )
            if relative_path not in allowed_files
        )

        self.assertEqual(
            audit_route_files, ("bridge/governance/permissions/permissionGrantAuditClient.ts",)
        )
        self.assertEqual(route_offenders, ())
        self.assertEqual(phrase_offenders, ())
        shell_root_source = shell_web_required_source(sources, "host/app/ShellRoot.tsx")
        product_shell_source, developer_console_source = shell_root_source.split(
            "function DeveloperConsole", maxsplit=1
        )
        developer_console_source = developer_console_source.split(
            "export function shellApplicationForPath", maxsplit=1
        )[0]
        self.assertIn(
            'import { PermissionGrantAuditPanel } from "../permissions/PermissionGrantAuditPanel";',
            shell_root_source,
        )
        self.assertIn(
            "<PermissionGrantAuditPanel />",
            developer_console_source,
        )
        self.assertNotIn("<PermissionGrantAuditPanel", product_shell_source)
        permission_audit_identifiers = frozenset(
            identifier
            for identifier in re.findall(r"\b[A-Za-z_][A-Za-z0-9_]*\b", shell_root_source)
            if "PermissionGrant" in identifier
        )
        self.assertEqual(
            permission_audit_identifiers,
            frozenset({"PermissionGrantAuditPanel"}),
        )

        audit_sources = "".join(
            sources[relative_path]
            for relative_path in audit_guarded_files
            if relative_path in sources
        )
        forbidden_symbols = (
            "@router.post",
            "@router.put",
            "@router.patch",
            "@router.delete",
            "postJson",
            "Authorization",
            "Idempotency-Key",
            "getCommandAuthorityToken",
            "bootstrapShellAuthorityFromLocation",
            "generateCapabilityInvocationIdempotencyKey",
            "invokeSystemProviderProbe",
            "preflightSystemProviderProbe",
            "permission-grants grant",
            "permission-grants revoke",
            "grantPermission",
            "revokePermission",
            "Grant permission",
            "Revoke permission",
            "Approve permission",
            "Prompt approval",
            "Provider selector",
            "payload editor",
            "Command history",
            "Replay",
            "plugin_source_root",
            "plugin_source_roots",
            "source_root",
            "source_roots",
            "localStorage",
            "sessionStorage",
            "indexedDB",
            "document.cookie",
            "window.location.hash",
            "branespace_handoff",
        )
        offenders = [symbol for symbol in forbidden_symbols if symbol in audit_sources]

        self.assertEqual(offenders, [])
        self.assertEqual(
            shell_web_files_containing_header_key(
                {"host/app/ShellRoot.tsx": shell_root_source}, "Authorization"
            ),
            (),
        )
        shell_root_forbidden_symbols = (
            "/api/v1/permission-grants/audit",
            "fetchPermissionGrantAudit",
            "postJson",
            "Idempotency-Key",
            "getCommandAuthorityToken",
            "generateCapabilityInvocationIdempotencyKey",
            "invokeSystemProviderProbe",
            "preflightSystemProviderProbe",
            "permission-grants grant",
            "permission-grants revoke",
            "grantPermission",
            "revokePermission",
            "Grant permission",
            "Revoke permission",
            "Approve permission",
            "Prompt approval",
            "Provider selector",
            "payload editor",
            "Command history",
            "Replay",
            "plugin_source_root",
            "plugin_source_roots",
            "source_root",
            "source_roots",
            "localStorage",
            "sessionStorage",
            "indexedDB",
            "document.cookie",
            "window.location.hash",
            "branespace_handoff",
        )
        self.assertEqual(
            [symbol for symbol in shell_root_forbidden_symbols if symbol in shell_root_source],
            [],
        )

    def test_web_shell_permission_audit_client_is_read_only(self) -> None:
        sources = shell_web_source_map()
        audit_route_files = shell_web_files_containing(
            sources,
            "/api/v1/permission-grants/audit",
        )

        self.assertEqual(
            audit_route_files, ("bridge/governance/permissions/permissionGrantAuditClient.ts",)
        )

        client_source = shell_web_required_source(
            sources,
            "bridge/governance/permissions/permissionGrantAuditClient.ts",
        )
        self.assertEqual(
            shell_web_function_option_names(client_source, "fetchPermissionGrantAudit"),
            frozenset({"apiBase", "signal"}),
        )
        self.assertIn("fetchJson<unknown>(", client_source)
        self.assertIn(
            "`/api/v1/permission-grants/audit?${query.toString()}`",
            client_source,
        )
        self.assertIn("parsePermissionGrantAuditResponse", client_source)
        self.assertIn('new URLSearchParams({ limit: "50" })', client_source)
        self.assertNotIn("postJson", client_source)
        forbidden_symbols = (
            "Authorization",
            "Idempotency-Key",
            "getCommandAuthorityToken",
            "generateCapabilityInvocationIdempotencyKey",
            "branespace_handoff",
            "plugin_source_root",
            "plugin_source_roots",
            "source_root",
            "source_roots",
            "caller_plugin_id",
            "capability_name",
            "after_sequence",
            "body:",
            "method:",
            "localStorage",
            "sessionStorage",
            "indexedDB",
            "document.cookie",
        )
        offenders = [symbol for symbol in forbidden_symbols if symbol in client_source]

        self.assertEqual(offenders, [])

    def test_web_shell_permission_decision_client_is_read_only(self) -> None:
        sources = shell_web_source_map()
        decision_route_files = shell_web_files_containing(
            sources,
            "/api/v1/permission-decisions/inspect",
        )

        self.assertEqual(
            decision_route_files, ("bridge/governance/permissions/permissionDecisionClient.ts",)
        )

        client_source = shell_web_required_source(
            sources,
            "bridge/governance/permissions/permissionDecisionClient.ts",
        )
        self.assertEqual(
            shell_web_function_option_names(client_source, "fetchPermissionDecision"),
            frozenset({"apiBase", "signal"}),
        )
        self.assertIn("fetchJson<unknown>(", client_source)
        self.assertIn(
            "`/api/v1/permission-decisions/inspect?${query.toString()}`",
            client_source,
        )
        self.assertIn("parsePermissionDecisionResponse", client_source)
        self.assertIn(
            "caller_plugin_id: PERMISSION_GATE_CALLER_PLUGIN_ID",
            client_source,
        )
        self.assertIn(
            "capability_name: PERMISSION_GATE_CAPABILITY_NAME",
            client_source,
        )
        self.assertIn("system.permission_gate_probe.observe", client_source)
        self.assertIn("const PERMISSION_GATE_CALLER_PLUGIN_ID = [", client_source)
        self.assertIn('"ai.branespace.system"', client_source)
        self.assertIn('"permission_gate_probe_caller"', client_source)
        self.assertIn('].join(".")', client_source)
        self.assertNotIn("postJson", client_source)
        forbidden_symbols = (
            "Authorization",
            "Idempotency-Key",
            "getCommandAuthorityToken",
            "generateCapabilityInvocationIdempotencyKey",
            "branespace_handoff",
            "plugin_source_root",
            "plugin_source_roots",
            "source_root",
            "source_roots",
            "provider_id",
            '"permission_gate_probe"',
            "'permission_gate_probe'",
            "`permission_gate_probe`",
            "body:",
            "method:",
            "localStorage",
            "sessionStorage",
            "indexedDB",
            "document.cookie",
        )
        offenders = [symbol for symbol in forbidden_symbols if symbol in client_source]

        self.assertEqual(offenders, [])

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
            "localStorage",
            "sessionStorage",
            "indexedDB",
            "document.cookie",
            "window.location.hash",
            "branespace_handoff",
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
            "localStorage",
            "sessionStorage",
            "indexedDB",
            "document.cookie",
            "window.location.hash",
            "branespace_handoff",
            "/api/v1/capability-invocations",
            "retry",
            "replay",
        )
        self.assertEqual(
            [symbol for symbol in forbidden_symbols if symbol in client_source],
            [],
        )

    def test_web_shell_permission_audit_panel_is_read_only(self) -> None:
        sources = shell_web_source_map()
        shell_root_source = shell_web_required_source(sources, "host/app/ShellRoot.tsx")
        panel_source = shell_web_required_source(
            sources,
            "host/permissions/PermissionGrantAuditPanel.tsx",
        )
        style_source = shell_web_required_source(sources, "styles/chrome/diagnostics.css")
        audit_sources = (
            shell_web_required_source(
                sources, "bridge/governance/permissions/permissionGrantAuditClient.ts"
            )
            + shell_web_required_source(
                sources, "contracts/governance/permissions/permissionGrantAudit.ts"
            )
            + panel_source
        )

        self.assertIn("PermissionGrantAuditPanel", shell_root_source)
        self.assertIn("fetchPermissionGrantAudit", panel_source)
        self.assertIn("Permission audit", panel_source)
        self.assertIn("Refresh", panel_source)
        self.assertIn("permission-audit-panel", style_source)
        self.assertIn("permission-audit-entry", style_source)

        forbidden_symbols = (
            "Authorization",
            "Idempotency-Key",
            "getCommandAuthorityToken",
            "bootstrapShellAuthorityFromLocation",
            "generateCapabilityInvocationIdempotencyKey",
            "invokeSystemProviderProbe",
            "preflightSystemProviderProbe",
            "postJson",
            "permission-grants grant",
            "permission-grants revoke",
            "grantPermission",
            "revokePermission",
            "Grant permission",
            "Revoke permission",
            "Approve",
            "Prompt",
            "Provider selector",
            "payload editor",
            "Command history",
            "Replay",
            "plugin_source_root",
            "plugin_source_roots",
            "source_root",
            "source_roots",
            "localStorage",
            "sessionStorage",
            "indexedDB",
            "document.cookie",
            "window.location.hash",
            "branespace_handoff",
        )
        offenders = [symbol for symbol in forbidden_symbols if symbol in audit_sources]

        self.assertEqual(offenders, [])

    def test_web_shell_permission_decision_panel_is_read_only(self) -> None:
        sources = shell_web_source_map()
        shell_root_source = shell_web_required_source(sources, "host/app/ShellRoot.tsx")
        panel_source = shell_web_required_source(
            sources,
            "host/permissions/PermissionDecisionPanel.tsx",
        )
        style_source = shell_web_required_source(sources, "styles/chrome/diagnostics.css")
        decision_sources = (
            shell_web_required_source(
                sources, "bridge/governance/permissions/permissionDecisionClient.ts"
            )
            + shell_web_required_source(
                sources, "contracts/governance/permissions/permissionDecision.ts"
            )
            + panel_source
        )

        self.assertIn("PermissionDecisionPanel", shell_root_source)
        self.assertIn("fetchPermissionDecision", panel_source)
        self.assertIn("Permission decision", panel_source)
        self.assertIn("Refresh", panel_source)
        self.assertIn("permission-decision-panel", style_source)
        self.assertIn("permission-decision-result", style_source)

        forbidden_symbols = (
            "<form",
            "<input",
            "<textarea",
            "<select",
            "contenteditable",
            "contentEditable",
            "Authorization",
            "Idempotency-Key",
            "getCommandAuthorityToken",
            "bootstrapShellAuthorityFromLocation",
            "generateCapabilityInvocationIdempotencyKey",
            "invokeSystemProviderProbe",
            "preflightSystemProviderProbe",
            "postJson",
            "permission-grants grant",
            "permission-grants revoke",
            "grantPermission",
            "revokePermission",
            "Grant permission",
            "Revoke permission",
            "Approve",
            "Prompt",
            "Provider selector",
            "payload editor",
            "Command history",
            "Replay",
            "plugin_source_root",
            "plugin_source_roots",
            "source_root",
            "source_roots",
            "localStorage",
            "sessionStorage",
            "indexedDB",
            "document.cookie",
            "window.location.hash",
            "branespace_handoff",
        )
        offenders = [symbol for symbol in forbidden_symbols if symbol in decision_sources]

        self.assertEqual(offenders, [])
