from __future__ import annotations

import re
import unittest
from unittest.mock import patch

from tests.support.architecture.web_shell import (
    ADR_010_PROMPTABILITY_WEB_SHELL_FILES,
    ADR_040_INTERACTION_TEST,
    ADR_040_WEB_SHELL_RECOVERY_FILES,
    SHELL_WEB_ROOT,
    SHELL_WEB_SRC_ROOT,
    WEB_SHELL_PERMISSION_RECOVERY_ROUTE,
    shell_web_files_containing,
    shell_web_files_containing_case_insensitive,
    shell_web_files_containing_header_key,
    shell_web_is_test_source,
    shell_web_package_json,
    shell_web_permission_control_is_present,
    shell_web_required_source,
    shell_web_source_map,
)


class ArchitectureBoundaryTests(unittest.TestCase):
    def test_local_production_shell_serves_module_workers_under_its_csp(self) -> None:
        server_source = (SHELL_WEB_ROOT / "serving/server.mjs").read_text(encoding="utf-8")

        self.assertIn('".mjs": "text/javascript; charset=utf-8"', server_source)
        self.assertIn("worker-src 'self'", server_source)

    def test_node_shell_server_keeps_parent_script_authority_closed(self) -> None:
        server_source = (SHELL_WEB_ROOT / "serving/server.mjs").read_text(encoding="utf-8")

        self.assertIn(
            'const PLUGIN_VIEW_HOST = join(DIST_DIRECTORY, "plugin-view-host.html")',
            server_source,
        )
        self.assertIn("candidate === PLUGIN_VIEW_HOST_REAL", server_source)
        self.assertIn("PLUGIN_VIEW_CHILD_CSP", server_source)
        self.assertIn("script-src 'self'", server_source)
        self.assertIn("frame-src 'self'", server_source)
        parent_policy = server_source.split(
            "\"default-src 'none'; script-src 'self'",
            1,
        )[1].split('"', 1)[0]
        parent_script_policy = parent_policy.split(";", 1)[0]
        for forbidden in ("nonce-", "sha256-", "unsafe-eval", "blob:", "data:"):
            with self.subTest(forbidden=forbidden):
                self.assertNotIn(forbidden, parent_script_policy)

        child_policy_match = re.search(
            r'const PLUGIN_VIEW_CHILD_CSP = "([^"]+)"',
            server_source,
        )
        self.assertIsNotNone(child_policy_match)
        child_policy = child_policy_match.group(1) if child_policy_match else ""
        self.assertIn("unsafe-inline", child_policy)
        self.assertIn("unsafe-eval", child_policy)

    def test_spatial_module_is_lazy_presentation_only_and_authority_free(self) -> None:
        sources = shell_web_source_map()
        workspace_source = shell_web_required_source(
            sources,
            "host/workspace/composition/ShellCompositionWorkspace.tsx",
        )
        spatial_source = shell_web_required_source(
            sources,
            "modules/spatial/workspace/module.ts",
        )
        spatial_contract_source = shell_web_required_source(
            sources,
            "contracts/relevance/spatial.ts",
        )
        descriptor_source = shell_web_required_source(
            sources,
            "modules/spatial/workspace/descriptor.ts",
        )
        target_files = shell_web_files_containing(
            sources,
            "ai.branespace.agentic.spatial-surface.v3",
        )

        self.assertEqual(
            target_files,
            ("contracts/relevance/spatial.ts",),
        )
        self.assertRegex(
            workspace_source,
            r'await import\(\s*"\.\./\.\./\.\./modules/spatial/workspace/module"\s*\)',
        )
        self.assertNotIn(
            'from "../../../modules/spatial/workspace/module"',
            workspace_source,
        )
        self.assertIn("views: []", descriptor_source)
        self.assertIn("AGENTIC_SPATIAL_EXTENSION_TARGET", spatial_source)
        self.assertIn("presentation-only seam", spatial_contract_source)
        spatial_sources = "".join(
            source
            for path, source in sources.items()
            if path.startswith("modules/spatial/") and ".test." not in path
        )
        guarded_source = spatial_contract_source + spatial_sources
        self.assertEqual(
            shell_web_files_containing_header_key({"spatial": guarded_source}, "Authorization"), ()
        )
        forbidden_symbols = (
            "/api/",
            "fetch(",
            "Idempotency-Key",
            "AgenticHostOperations",
            "TrustedRouteClient",
            "innerHTML",
            "localStorage",
            "sessionStorage",
            "indexedDB",
            "document.cookie",
            "branespace_handoff",
            "WebShellPresenter",
        )
        self.assertEqual(
            [symbol for symbol in forbidden_symbols if symbol in guarded_source],
            [],
        )

    def test_spatial_guard_still_rejects_headers_and_transport_in_extracted_media(self) -> None:
        sources = shell_web_source_map()
        for owner in ("media", "records", "presentation", "workspace"):
            for source in ('fetch("/private");', "const headers = { Authorization: token };"):
                with (
                    self.subTest(owner=owner, source=source),
                    patch(
                        __name__ + ".shell_web_source_map",
                        return_value={
                            **sources,
                            f"modules/spatial/{owner}/forbidden.ts": source,
                        },
                    ),
                    self.assertRaises(AssertionError),
                ):
                    self.test_spatial_module_is_lazy_presentation_only_and_authority_free()

    def test_web_shell_does_not_expose_permission_prompt_or_recovery_controls(
        self,
    ) -> None:
        sources = shell_web_source_map()
        forbidden_exact_symbols = (
            "PermissionPrompt",
            "PermissionPrompts",
            "PermissionRecovery",
            "permissionPrompt",
            "permissionPrompts",
            "permissionRecovery",
            "promptPermission",
            "recoverPermission",
            "approvePermission",
            "/api/v1/permission-prompt",
            "/api/v1/permission-prompts",
            "/api/v1/permission-recovery",
            "/api/v1/permission-recovery/system-gate",
        )
        # OAuth help can explain provider approval. The control detector checks
        # approval labels and handlers wherever the Shell defines them.
        forbidden_text_symbols = (
            "prompt permission",
            "recover permission",
            "permission recovery",
            "recovery prompt",
            "approval prompt",
        )
        allowed_permission_grant_audit_diagnostics = (
            "permission grant audit response",
            "permission grant audit entry",
            "invalid permission grant audit entry",
        )
        allowed_promptability_diagnostics = (
            "effective grant",
            "grant diagnostic",
            "grant diagnostics",
        )

        def exact_prompt_symbol_is_present(source: str, symbol: str) -> bool:
            if symbol.startswith("/"):
                return (
                    re.search(
                        rf"{re.escape(symbol)}(?![A-Za-z0-9_-])",
                        source,
                    )
                    is not None
                )
            return (
                re.search(
                    rf"(?<![A-Za-z0-9_]){re.escape(symbol)}(?![A-Za-z0-9_])",
                    source,
                )
                is not None
            )

        def control_scan_source(source: str, relative_path: str) -> str:
            if relative_path == "host/permissions/FunctionToolGrantPanel.tsx":
                # ADR-159 admits revocation of a captured, exact Profile grant.
                # Only this selector-bound control is exempt from the legacy
                # generic permission-prompt/recovery presentation ban.
                for exact_control in (
                    "Revoke shared permission",
                    "Revoke ${roleLabel(row.requirement)} for all exact grant dependents",
                    "controller.revoke(row.requirement)",
                    "Permissions needing approval",
                ):
                    source = source.replace(exact_control, "")
            if relative_path == "contracts/governance/permissions/permissionGrantAudit.ts":
                for diagnostic in allowed_permission_grant_audit_diagnostics:
                    source = re.sub(
                        re.escape(diagnostic),
                        "",
                        source,
                        flags=re.IGNORECASE,
                    )
            if relative_path in ADR_010_PROMPTABILITY_WEB_SHELL_FILES:
                for diagnostic in allowed_promptability_diagnostics:
                    source = re.sub(
                        re.escape(diagnostic),
                        "",
                        source,
                        flags=re.IGNORECASE,
                    )
            if relative_path in ADR_040_WEB_SHELL_RECOVERY_FILES:
                for identifier in ("PermissionRecovery", "permissionRecovery"):
                    source = re.sub(
                        rf"(?<![A-Za-z0-9_]){re.escape(identifier)}(?![A-Za-z0-9_])",
                        "",
                        source,
                    )
            if relative_path == "host/permissions/SystemRelevancePermissionsPanel.tsx":
                # A danger style is not a generic permission-control label.
                # The exact route/maintenance actions retain their typed owner.
                source = source.replace("relevance-permission-action--danger", "")
            if relative_path == "host/pluginViews/PluginWorkspaceView.tsx":
                # ADR-149 deliberately presents a user-initiated retry of one
                # outcome-unknown logical forget. This is not permission-prompt
                # recovery; the separate invariant below fences its authority.
                for label in ("Retry / reconcile",):
                    source = re.sub(
                        re.escape(label),
                        "",
                        source,
                        flags=re.IGNORECASE,
                    )
            return source

        exact_offenders = tuple(
            f"{relative_path} references {symbol}"
            for relative_path, source in sorted(sources.items())
            for symbol in forbidden_exact_symbols
            if exact_prompt_symbol_is_present(source, symbol)
            if not (
                relative_path in ADR_040_WEB_SHELL_RECOVERY_FILES
                and symbol in {"PermissionRecovery", "permissionRecovery"}
            )
            if not (
                relative_path == "bridge/governance/permissions/permissionRecoveryClient.ts"
                and symbol
                in {
                    "/api/v1/permission-recovery",
                    "/api/v1/permission-recovery/system-gate",
                }
            )
        )
        control_offenders = tuple(
            f"{relative_path} references forbidden prompt/recovery control pattern"
            for relative_path, source in sorted(sources.items())
            if shell_web_permission_control_is_present(control_scan_source(source, relative_path))
        )
        diagnostic_promptability_offenders = tuple(
            f"{relative_path} references diagnostic {symbol}"
            for symbol in ("promptable", "promptability")
            for relative_path in shell_web_files_containing_case_insensitive(
                sources,
                symbol,
            )
            if relative_path not in ADR_010_PROMPTABILITY_WEB_SHELL_FILES
            if relative_path not in ADR_040_WEB_SHELL_RECOVERY_FILES
        )
        text_offenders = tuple(
            f"{relative_path} references {symbol}"
            for symbol in forbidden_text_symbols
            for relative_path in shell_web_files_containing_case_insensitive(
                sources,
                symbol,
            )
            if not (
                relative_path in ADR_040_WEB_SHELL_RECOVERY_FILES
                and symbol == "permission recovery"
            )
        )
        recovery_surface_offenders = tuple(
            f"{relative_path} references {symbol}"
            for relative_path, source in sorted(sources.items())
            for symbol in (
                "/api/v1/permission-recovery",
                "/api/v1/permission-recovery/system-gate",
                "/api/v1/permission-prompts",
                "recover-system-gate",
                "recover_system_permission_gate_prompt",
                "PermissionRecovery",
            )
            if symbol in source
            if not (
                relative_path == "bridge/governance/permissions/permissionRecoveryClient.ts"
                and symbol
                in {
                    "/api/v1/permission-recovery",
                    "/api/v1/permission-recovery/system-gate",
                }
            )
            if not (
                relative_path in ADR_040_WEB_SHELL_RECOVERY_FILES and symbol == "PermissionRecovery"
            )
        )

        self.assertEqual(
            exact_offenders
            + control_offenders
            + diagnostic_promptability_offenders
            + text_offenders
            + recovery_surface_offenders,
            (),
        )

    def test_oauth_consent_explanation_does_not_exempt_permission_controls(self) -> None:
        path = "host/system/connections/OAuthConnectionSetup.tsx"
        explanation = "To approve permissions on the service’s page, select a sign-in option."
        warning = '<UiAlert severity="warning" title="Previous sign-in was not accepted">'
        notice = f"{warning}{explanation}</UiAlert>"

        def check(source: str) -> None:
            with patch(__name__ + ".shell_web_source_map", return_value={path: source}):
                self.test_web_shell_does_not_expose_permission_prompt_or_recovery_controls()

        check("<UiAsyncButton onClick={signIn}>Start sign-in</UiAsyncButton>\n" + notice)
        for control in (
            "<UiAsyncButton onClick={apply}>Approve permissions</UiAsyncButton>",
            f"<UiAsyncButton onClick={{apply}}>{explanation}</UiAsyncButton>",
            '<button aria-label="Grant permission">Continue</button>',
            "<MenuItem onSelect={apply}>Grant permission</MenuItem>",
            'const action = { label: "Approve permissions", run: apply };',
            "grantPermission(request);",
        ):
            with (
                self.subTest(control=control),
                self.assertRaisesRegex(AssertionError, re.escape(path)),
            ):
                check(notice + "\n" + control)

    def test_plugin_managers_are_external_and_memory_action_custody_stays_in_host(self):
        sources = shell_web_source_map()
        self.assertFalse(
            any(path.startswith(("modules/memory/", "modules/brave-search/")) for path in sources)
        )
        production = {
            path: source
            for path, source in sources.items()
            if ".test." not in path and ".fixture." not in path
        }
        for path, source in production.items():
            with self.subTest(path=path):
                self.assertNotIn("ai.branespace.memory.local_vector", source)
        host = shell_web_required_source(sources, "host/pluginViews/pluginOperationHost.ts")
        self.assertIn("crypto.randomUUID()", host)
        self.assertIn("confirmPluginOperation", host)
        self.assertIn("state.pending", host)
        self.assertIn("expected_revision,memory_id,memory_scope_id", host)
        self.assertIn('"outcome_unknown"', host)

    def test_module_credentials_derive_from_declarations_without_provider_switches(self) -> None:
        sources = shell_web_source_map()
        production = {path: source for path, source in sources.items() if ".test." not in path}
        self.assertFalse(any("brave" in source.casefold() for path, source in production.items()))
        form = shell_web_required_source(sources, "host/system/modules/ModuleCredentialForm.tsx")
        host = shell_web_required_source(sources, "host/system/modules/DeclaredModuleHost.tsx")
        self.assertIn("connectionTypeId: props.connection.connectionTypeId", form)
        self.assertIn("requirementName: props.requirement.name", form)
        self.assertIn("fetchActivatedSettingsCatalog", host)
        dialog = shell_web_required_source(sources, "host/system/modules/ModuleSettingsDialog.tsx")
        self.assertIn("connections={connections()}", host)
        self.assertIn("connection.secretRequirements.filter(item => item.required)", dialog)
        self.assertIn("ModuleCredentialForm connection={item.connection}", dialog)
        self.assertIn("configureDefaultConnectionCredential", form)
        self.assertIn('type="password"', form)
        self.assertNotIn("replacePluginSettings", form)
        for path, source in production.items():
            if path.startswith("modules/"):
                with self.subTest(path=path):
                    for symbol in (
                        "TrustedRouteClient",
                        "fetch(",
                        "postJson",
                        "Idempotency-Key",
                        "/api/",
                    ):
                        self.assertFalse(
                            re.search(r"(?<![A-Za-z0-9_])" + re.escape(symbol), source),
                            f"{path}: {symbol}",
                        )

    def test_web_shell_permission_promptability_display_allows_only_read_surface(
        self,
    ) -> None:
        sources = shell_web_source_map()
        promptability_route_files = shell_web_files_containing(
            sources,
            "/api/v1/permission-promptability/system-gate",
        )
        promptability_reference_offenders = tuple(
            f"{relative_path} references {symbol}"
            for relative_path, source in sorted(sources.items())
            for symbol in ("promptability", "promptable")
            if symbol.casefold() in source.casefold()
            if relative_path not in ADR_010_PROMPTABILITY_WEB_SHELL_FILES
            if relative_path not in ADR_040_WEB_SHELL_RECOVERY_FILES
        )

        self.assertEqual(
            promptability_route_files,
            ("bridge/governance/permissions/permissionPromptabilityClient.ts",),
        )
        self.assertEqual(promptability_reference_offenders, ())

        shell_root_source = shell_web_required_source(sources, "host/app/ShellRoot.tsx")
        product_shell_source, developer_console_source = shell_root_source.split(
            "function DeveloperConsole", maxsplit=1
        )
        developer_console_source = developer_console_source.split(
            "export function shellApplicationForPath", maxsplit=1
        )[0]
        self.assertIn(
            'import { PermissionPromptabilityPanel } from "../permissions/PermissionPromptabilityPanel";',
            shell_root_source,
        )
        self.assertIn(
            "<PermissionPromptabilityPanel commands={props.commands} />",
            developer_console_source,
        )
        self.assertNotIn(
            "<PermissionPromptabilityPanel",
            product_shell_source,
        )
        shell_root_forbidden_exact_symbols = (
            "PermissionPrompt",
            "PermissionPrompts",
            "PermissionRecovery",
            "permissionPrompt",
            "permissionPrompts",
            "permissionRecovery",
            "promptPermission",
            "recoverPermission",
            "approvePermission",
        )
        self.assertEqual(
            shell_web_files_containing_header_key({"root": shell_root_source}, "Authorization"), ()
        )
        shell_root_forbidden_substrings = (
            "/api/v1/permission-promptability/system-gate",
            "fetchPermissionPromptability",
            "fetchJson",
            "fetch(",
            "Idempotency-Key",
            "postJson",
            "grantPermission",
            "revokePermission",
            "Grant permission",
            "Revoke permission",
            "Approve permission",
            "Recover permission",
            "Recovery prompt",
            "Retry",
            "Replay",
            "retry",
            "replay",
            "plugin_source_root",
            "plugin_source_roots",
            "source_root",
            "source_roots",
            "sourceRoot",
            "sourceRoots",
            "source-root",
            "source-roots",
            "localStorage",
            "sessionStorage",
            "indexedDB",
            "document.cookie",
            "window.location.hash",
            "branespace_handoff",
        )
        self.assertEqual(
            [
                symbol
                for symbol in shell_root_forbidden_exact_symbols
                if re.search(
                    rf"(?<![A-Za-z0-9_]){re.escape(symbol)}(?![A-Za-z0-9_])",
                    shell_root_source,
                )
            ],
            [],
        )
        self.assertEqual(
            [symbol for symbol in shell_root_forbidden_substrings if symbol in shell_root_source],
            [],
        )
        # ADR-162/164 reconnection notices are not permission-prompt controls.
        self.assertFalse(shell_web_permission_control_is_present(shell_root_source))

    def test_web_shell_permission_recovery_control_allows_only_fixed_surface(self) -> None:
        sources = shell_web_source_map()
        route_files = shell_web_files_containing(
            sources,
            WEB_SHELL_PERMISSION_RECOVERY_ROUTE,
        )
        self.assertEqual(
            route_files, ("bridge/governance/permissions/permissionRecoveryClient.ts",)
        )

        allowed_files = ADR_040_WEB_SHELL_RECOVERY_FILES
        recovery_symbols = (
            "PermissionRecoveryResponse",
            "parsePermissionRecoveryResponse",
            "recoverPermissionGate",
        )
        offenders = tuple(
            f"{relative_path} references {symbol}"
            for relative_path, source in sorted(sources.items())
            for symbol in recovery_symbols
            if symbol in source
            if relative_path not in allowed_files
        )
        self.assertEqual(offenders, ())

        shell_root_source = shell_web_required_source(sources, "host/app/ShellRoot.tsx")
        self.assertEqual(
            shell_web_files_containing_header_key({"root": shell_root_source}, "Authorization"), ()
        )
        shell_root_forbidden_symbols = (
            WEB_SHELL_PERMISSION_RECOVERY_ROUTE,
            "permissionRecovery",
            "PermissionRecovery",
            "recoverPermissionGate",
            "Idempotency-Key",
            "Content-Type",
            "body:",
            "prompt_id",
            "request_id",
            "retry",
            "replay",
        )
        self.assertEqual(
            [symbol for symbol in shell_root_forbidden_symbols if symbol in shell_root_source],
            [],
        )

        path = "host/permissions/SystemRelevancePermissionsPanel.tsx"
        for addition in (
            "\ngrantPermission(request);",
            '\n<button onClick={() => prompt("approve permission")}>Review</button>',
            '\nconst route = "/api/v1/permission-prompts";',
        ):
            with (
                self.subTest(addition=addition),
                patch(
                    __name__ + ".shell_web_source_map",
                    return_value={
                        **sources,
                        path: sources[path] + addition,
                    },
                ),
                self.assertRaises(AssertionError),
            ):
                self.test_web_shell_does_not_expose_permission_prompt_or_recovery_controls()

    def test_web_shell_runtime_and_interaction_dependencies_are_bounded(self) -> None:
        package_config = shell_web_package_json()
        scripts = package_config.get("scripts")
        dependencies = package_config.get("dependencies")
        dev_dependencies = package_config.get("devDependencies")
        self.assertIsInstance(scripts, dict)
        self.assertIsInstance(dependencies, dict)
        self.assertIsInstance(dev_dependencies, dict)
        assert isinstance(scripts, dict)
        assert isinstance(dependencies, dict)
        assert isinstance(dev_dependencies, dict)

        self.assertEqual(
            scripts.get("test:interaction"),
            "vitest run --environment jsdom",
        )
        self.assertEqual(
            dependencies,
            {
                "@kobalte/core": "0.13.14",
                "dompurify": "3.4.14",
                "highlight.js": "11.12.0",
                "katex": "0.18.4",
                "marked": "18.0.10",
                "mermaid": "11.17.0",
                "pdfjs-dist": "6.2.108",
                "solid-js": "1.9.13",
                "three": "0.185.1",
            },
        )
        self.assertEqual(dev_dependencies.get("@types/three"), "0.185.3")
        self.assertIn("vitest", dev_dependencies)
        self.assertIn("jsdom", dev_dependencies)

        forbidden_runtime_dependencies = {
            "vitest",
            "jsdom",
            "happy-dom",
            "playwright",
            "@playwright/test",
            "cypress",
            "puppeteer",
            "selenium-webdriver",
            "@testing-library/dom",
            "@testing-library/jest-dom",
            "@testing-library/solid",
            "@testing-library/user-event",
            "react",
            "react-dom",
        }
        self.assertEqual(sorted(forbidden_runtime_dependencies & set(dependencies)), [])

        forbidden_dev_dependencies = {
            "happy-dom",
            "playwright",
            "@playwright/test",
            "cypress",
            "puppeteer",
            "selenium-webdriver",
            "@testing-library/dom",
            "@testing-library/jest-dom",
            "@testing-library/solid",
            "@testing-library/user-event",
            "react",
            "react-dom",
        }
        self.assertEqual(sorted(forbidden_dev_dependencies & set(dev_dependencies)), [])

    def test_web_shell_permission_promptability_interaction_test_is_fixed_scope(
        self,
    ) -> None:
        sources = shell_web_source_map(include_tests=True)
        test_source_paths = {
            relative_path
            for relative_path in sources
            if shell_web_is_test_source(SHELL_WEB_SRC_ROOT / relative_path)
        }
        self.assertIn(ADR_040_INTERACTION_TEST, test_source_paths)
        test_source = shell_web_required_source(sources, ADR_040_INTERACTION_TEST)

        required_snippets = (
            'import { render } from "solid-js/web";',
            'from "vitest"',
            'import type { TrustedCommandOperations } from "../../bridge/governance/authority/trustedShellSession";',
            "<PermissionPromptabilityPanel",
            "commands={commands}",
            "commands={undefined}",
            '"not_promptable"',
            '"promptable"',
            "queryRecoveryAction",
            "recoverGate",
            "fetchPromptability",
            "toHaveBeenCalledTimes(1)",
            "toHaveBeenCalledWith()",
            "expect(fetchPromptability).toHaveBeenCalledTimes(2)",
        )
        self.assertEqual(
            [snippet for snippet in required_snippets if snippet not in test_source],
            [],
        )

        forbidden_symbols = (
            "/api/v1/",
            "Content-Type",
            "Idempotency-Key",
            "body:",
            "query:",
            "URLSearchParams",
            "prompt_id",
            "promptId",
            "request_id",
            "requestId",
            "provider_id",
            "providerId",
            "payload",
            "risk_class",
            "riskClass",
            "actor_id",
            "actorId",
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
            "Retry",
            "Replay",
            "grantPermission",
            "revokePermission",
        )
        self.assertEqual(
            shell_web_files_containing_header_key({"test": test_source}, "Authorization"), ()
        )
        self.assertEqual(
            [symbol for symbol in forbidden_symbols if symbol in test_source],
            [],
        )

    def test_web_shell_permission_promptability_panel_has_only_fixed_recovery_control(
        self,
    ) -> None:
        sources = shell_web_source_map()
        shell_root_source = shell_web_required_source(sources, "host/app/ShellRoot.tsx")
        panel_source = shell_web_required_source(
            sources,
            "host/permissions/PermissionPromptabilityPanel.tsx",
        )
        style_source = shell_web_required_source(sources, "styles/chrome/diagnostics.css")
        product_shell_source, developer_console_source = shell_root_source.split(
            "function DeveloperConsole", maxsplit=1
        )
        developer_console_source = developer_console_source.split(
            "export function shellApplicationForPath", maxsplit=1
        )[0]

        self.assertIn(
            'import { PermissionPromptabilityPanel } from "../permissions/PermissionPromptabilityPanel";',
            shell_root_source,
        )
        self.assertIn(
            "<PermissionPromptabilityPanel commands={props.commands} />",
            developer_console_source,
        )
        self.assertNotIn(
            "<PermissionPromptabilityPanel",
            product_shell_source,
        )
        self.assertIn("fetchPermissionPromptability", panel_source)
        self.assertIn("props.commands", panel_source)
        self.assertIn("Permission promptability", panel_source)
        self.assertIn("Refresh", panel_source)
        self.assertIn(
            'import type { TrustedCommandOperations } from "../../bridge/governance/authority/trustedShellSession";',
            panel_source,
        )
        self.assertIn(
            "import type { PermissionRecoveryResponse } from "
            '"../../contracts/governance/permissions/permissionRecovery";',
            panel_source,
        )
        recovery_available_match = re.search(
            r"const recoveryAvailable = createMemo\(\s*\(\) =>(?P<body>.*?)\n\s*\);",
            panel_source,
            flags=re.DOTALL,
        )
        self.assertIsNotNone(recovery_available_match)
        assert recovery_available_match is not None
        recovery_available_source = recovery_available_match.group("body")
        recovery_available_snippets = (
            "authorityAvailable()",
            "error() === undefined",
            'snapshot()?.promptability === "promptable"',
            "!loading()",
            "!recoveryLoading()",
        )
        self.assertEqual(
            [
                snippet
                for snippet in recovery_available_snippets
                if snippet not in recovery_available_source
            ],
            [],
        )
        self.assertIn("<Show when={recoveryAvailable()}>", panel_source)
        self.assertIn("disabled={!recoveryAvailable()}", panel_source)
        self.assertIn("void recoverPromptableGate();", panel_source)
        recover_gate_match = re.search(
            r"async function recoverPromptableGate\(\) \{(?P<body>.*?)\n\}",
            panel_source,
            flags=re.DOTALL,
        )
        self.assertIsNotNone(recover_gate_match)
        assert recover_gate_match is not None
        recover_gate_source = recover_gate_match.group("body")
        recover_gate_snippets = (
            "const commands = props.commands",
            "commands.recoverPermissionGate()",
            "await refreshPromptability();",
        )
        self.assertEqual(
            [snippet for snippet in recover_gate_snippets if snippet not in recover_gate_source],
            [],
        )
        self.assertIn("Enable system gate", panel_source)
        if "permission-promptability-panel" in panel_source:
            self.assertIn("permission-promptability-panel", style_source)

        combined_promptability_sources = "\n".join(
            (
                shell_root_source,
                panel_source,
                style_source,
            )
        )
        forbidden_symbols = (
            "<form",
            "<input",
            "<textarea",
            "<select",
            "contenteditable",
            "postJson",
            "Idempotency-Key",
            "Content-Type",
            "generateCapabilityInvocationIdempotencyKey",
            "invokeSystemProviderProbe",
            "permission-grants grant",
            "permission-grants revoke",
            "grantPermission",
            "revokePermission",
            "Approve",
            "Retry",
            "Replay",
            "/api/v1/permission-recovery/system-gate",
            "/api/v1/capability-invocations",
            "Provider selector",
            "payload editor",
            "Command history",
            "plugin_source_root",
            "source_root",
            "localStorage",
            "sessionStorage",
            "indexedDB",
            "document.cookie",
            "window.location.hash",
            "branespace_handoff",
        )
        self.assertEqual(
            [symbol for symbol in forbidden_symbols if symbol in combined_promptability_sources],
            [],
        )

        self.assertEqual(
            shell_web_files_containing_header_key(
                {"panel": panel_source, "root": shell_root_source},
                "Authorization",
            ),
            (),
        )
        self.assertNotIn("recoverPermissionGate", shell_root_source)
        self.assertNotIn("PermissionRecoveryResponse", shell_root_source)
