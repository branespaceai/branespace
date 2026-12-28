from __future__ import annotations

import re
import unittest
from collections.abc import Mapping

from tests.support.architecture.web_shell import SHELL_WEB_SRC_ROOT

_PERMISSIONS = SHELL_WEB_SRC_ROOT / "contracts/governance/permissions"
_VALIDATORS = {
    "string": "requireString",
    "string | null": "requireNullableString",
    "number": "requireNumber",
    "boolean": "requireBoolean",
    "boolean | null": "requireNullableBoolean",
    "string[]": "requireArray",
    "PermissionGrantAuditEntry[]": "requireArray",
    "InvalidPermissionGrantAuditEntry[]": "requireArray",
}


def _function_source(contract_source: str, function_name: str, next_function_name: str) -> str:
    export_marker = f"export function {function_name}("
    function_marker = f"function {function_name}("
    if export_marker in contract_source:
        start = contract_source.index(export_marker)
    else:
        start = contract_source.index(function_marker)
    end = contract_source.index(f"\n}}\n\nfunction {next_function_name}", start) + 3
    return contract_source[start:end]


class ArchitectureBoundaryTests(unittest.TestCase):
    def interface_fields(self, source: str, name: str) -> dict[str, str]:
        interface = re.search(
            rf"export interface {name} \{{(?P<body>.*?)\n\}}", source, flags=re.DOTALL
        )
        self.assertIsNotNone(interface)
        assert interface is not None
        return {
            match.group("name"): match.group("type").strip()
            for match in re.finditer(
                r"^\s*(?P<name>[A-Za-z][A-Za-z0-9]*)\s*:\s*(?P<type>[^;]+);",
                interface.group("body"),
                flags=re.MULTILINE,
            )
        }

    def assert_read_contract_symbols(self, contract_source: str) -> None:
        forbidden_symbols = (
            "raw_payload",
            "payload_json",
            "headers",
            "Authorization",
            "Idempotency-Key",
            "request_envelope",
            "response_envelope",
            "handler",
            "module",
            "source_root",
            "plugin_source_root",
            "Traceback",
        )
        offenders = [symbol for symbol in forbidden_symbols if symbol in contract_source]

        self.assertEqual(offenders, [])

    def assert_contract(
        self,
        source: str,
        interface: str,
        parser: str,
        fields: Mapping[str, tuple[str, str]],
    ) -> None:
        self.assertEqual(
            self.interface_fields(source, interface),
            {name: field_type for name, (field_type, _) in fields.items()},
        )
        # Preserve each parser's exact argument spelling and line breaks.
        for field_name, (field_type, argument) in fields.items():
            with self.subTest(field_name=field_name):
                self.assertIn(f"{field_name}: {_VALIDATORS[field_type]}({argument},", parser)

    def test_web_shell_permission_audit_contract_is_bounded(self) -> None:
        contract_source = (_PERMISSIONS / "permissionGrantAudit.ts").read_text(encoding="utf-8")

        self.assertIn("export function parsePermissionGrantAuditResponse(", contract_source)
        response_parser_source = _function_source(
            contract_source,
            "parsePermissionGrantAuditResponse",
            "parsePermissionGrantAuditEntry",
        )
        entry_parser_source = _function_source(
            contract_source,
            "parsePermissionGrantAuditEntry",
            "parseInvalidPermissionGrantAuditEntry",
        )
        invalid_entry_parser_source = _function_source(
            contract_source,
            "parseInvalidPermissionGrantAuditEntry",
            "requireRecord",
        )
        self.assert_contract(
            contract_source,
            "PermissionGrantAuditResponse",
            response_parser_source,
            {
                "appHome": ("string", "record.app_home"),
                "databaseError": ("string | null", "record.database_error"),
                "afterSequence": ("number", "record.after_sequence"),
                "limit": ("number", "record.limit"),
                "callerPluginId": ("string | null", "\n      record.caller_plugin_id"),
                "capabilityName": ("string | null", "\n      record.capability_name"),
                "returnedCount": ("number", "record.returned_count"),
                "invalidEntryCount": ("number", "\n      record.invalid_entry_count"),
                "entries": ("PermissionGrantAuditEntry[]", "record.entries"),
                "invalidEntries": ("InvalidPermissionGrantAuditEntry[]", "record.invalid_entries"),
            },
        )
        self.assert_contract(
            contract_source,
            "PermissionGrantAuditEntry",
            entry_parser_source,
            {
                "sequence": ("number", "record.sequence"),
                "eventId": ("string", "record.event_id"),
                "actorId": ("string | null", "record.actor_id"),
                "source": ("string", "record.source"),
                "createdAt": ("string", "record.created_at"),
                "action": ("string", "record.action"),
                "callerPluginId": ("string", "\n      record.caller_plugin_id"),
                "capabilityName": ("string", "\n      record.capability_name"),
                "riskClass": ("string", "record.risk_class"),
            },
        )
        self.assert_contract(
            contract_source,
            "InvalidPermissionGrantAuditEntry",
            invalid_entry_parser_source,
            {
                "sequence": ("number", "record.sequence"),
                "eventId": ("string", "record.event_id"),
                "createdAt": ("string", "record.created_at"),
                "eventType": ("string", "record.event_type"),
                "error": ("string", "record.error"),
            },
        )
        self.assertNotIn("value === null || value === undefined", contract_source)
        self.assertRegex(
            contract_source,
            r"if\s*\(\s*value\s*===\s*null\s*\)\s*\{\s*return null;\s*\}",
        )
        self.assert_read_contract_symbols(contract_source)

    def test_web_shell_permission_recovery_contract_is_bounded(self) -> None:
        contract_source = (_PERMISSIONS / "permissionRecovery.ts").read_text(encoding="utf-8")

        self.assertIn("export function parsePermissionRecoveryResponse(", contract_source)
        export_marker = "export function parsePermissionRecoveryResponse("
        function_marker = "function parsePermissionRecoveryResponse("
        if export_marker in contract_source:
            parser_start = contract_source.index(export_marker)
        else:
            parser_start = contract_source.index(function_marker)
        parser_end_match = re.search(
            r"\n\}\n\n(?:export\s+)?function ",
            contract_source[parser_start:],
        )
        self.assertIsNotNone(parser_end_match)
        assert parser_end_match is not None
        parser_source = contract_source[parser_start : parser_start + parser_end_match.start() + 3]
        self.assert_contract(
            contract_source,
            "PermissionRecoveryResponse",
            parser_source,
            {
                "recoveryState": ("string", "record.recovery_state"),
                "recoveryReason": ("string", "record.recovery_reason"),
                "callerPluginId": ("string", "\n      record.caller_plugin_id"),
                "capabilityName": ("string", "\n      record.capability_name"),
                "selectedProviderId": ("string | null", "\n      record.selected_provider_id"),
                "selectedRiskClass": ("string | null", "\n      record.selected_risk_class"),
                "promptability": ("string", "record.promptability"),
                "promptabilityReason": ("string", "\n      record.promptability_reason"),
                "effectiveGrantStateBefore": (
                    "string",
                    "\n      record.effective_grant_state_before",
                ),
                "grantStatus": ("string | null", "record.grant_status"),
                "grantedBy": ("string | null", "record.granted_by"),
                "grantedAt": ("string | null", "record.granted_at"),
                "alreadyGranted": ("boolean", "record.already_granted"),
                "reactivated": ("boolean", "record.reactivated"),
            },
        )
        forbidden_symbols = (
            "appHome",
            "app_home",
            "commandName",
            "command_name",
            "commandOrigin",
            "command_origin",
            "headers",
            "Authorization",
            "Content-Type",
            "Idempotency-Key",
            "promptId",
            "prompt_id",
            "requestId",
            "request_id",
            "sourceRoot",
            "source_root",
            "pluginSourceRoot",
            "plugin_source_root",
            "raw",
            "Traceback",
            "traceback",
            "secret",
            "token",
        )
        self.assertEqual(
            [symbol for symbol in forbidden_symbols if symbol in contract_source],
            [],
        )
        payload_guard_source = contract_source.replace(
            "parsePermissionRecoveryResponse(\n  payload: unknown,\n)",
            "parsePermissionRecoveryResponse(\n  __allowed_parser_parameter__: unknown,\n)",
            1,
        ).replace(
            "requireRecord(payload, ",
            "requireRecord(__allowed_parser_parameter__, ",
            1,
        )
        payload_symbols = re.findall(
            r"\b[A-Za-z0-9_]*[Pp]ayload[A-Za-z0-9_]*\b",
            payload_guard_source,
        )
        self.assertEqual(payload_symbols, [])

    def test_web_shell_permission_promptability_contract_is_bounded(self) -> None:
        contract_source = (_PERMISSIONS / "permissionPromptability.ts").read_text(encoding="utf-8")

        self.assertIn(
            "export function parsePermissionPromptabilityResponse(",
            contract_source,
        )
        response_parser_source = _function_source(
            contract_source,
            "parsePermissionPromptabilityResponse",
            "requireRecord",
        )
        self.assert_contract(
            contract_source,
            "PermissionPromptabilityResponse",
            response_parser_source,
            {
                "appHome": ("string | null", "record.app_home"),
                "sourceSurface": ("string", "record.source_surface"),
                "diagnosticSource": ("string", "record.diagnostic_source"),
                "callerPluginId": ("string", "\n      record.caller_plugin_id"),
                "capabilityName": ("string", "\n      record.capability_name"),
                "requestedProviderId": ("string | null", "\n      record.requested_provider_id"),
                "selectedProviderId": ("string | null", "\n      record.selected_provider_id"),
                "selectedProviderPluginId": (
                    "string | null",
                    "\n      record.selected_provider_plugin_id",
                ),
                "selectedCapabilityName": (
                    "string | null",
                    "\n      record.selected_capability_name",
                ),
                "selectedRiskClass": ("string | null", "\n      record.selected_risk_class"),
                "preflightState": ("string", "record.preflight_state"),
                "preflightReason": ("string", "record.preflight_reason"),
                "admissionState": ("string | null", "record.admission_state"),
                "admissionReason": ("string | null", "record.admission_reason"),
                "permissionAllowed": ("boolean | null", "\n      record.permission_allowed"),
                "permissionReason": ("string | null", "record.permission_reason"),
                "callerActive": ("boolean", "record.caller_active"),
                "callerDeclaresCapability": (
                    "boolean",
                    "\n      record.caller_declares_capability",
                ),
                "handlerReady": ("boolean | null", "record.handler_ready"),
                "effectiveGrantState": ("string", "\n      record.effective_grant_state"),
                "promptability": ("string", "record.promptability"),
                "promptabilityReason": ("string", "record.promptability_reason"),
                "missingSubjectFacts": ("string[]", "\n      record.missing_subject_facts"),
                "databaseError": ("string | null", "record.database_error"),
                "grantReadError": ("string | null", "record.grant_read_error"),
                "runtimeLifecycleError": (
                    "string | null",
                    "\n      record.runtime_lifecycle_error",
                ),
                "runtimeActivationError": (
                    "string | null",
                    "\n      record.runtime_activation_error",
                ),
                "runtimeFailedImportCount": (
                    "number",
                    "\n      record.runtime_failed_import_count",
                ),
                "runtimeFailedEntrypointCount": (
                    "number",
                    "\n      record.runtime_failed_entrypoint_count",
                ),
                "runtimeFailedProviderValidationCount": (
                    "number",
                    "\n      record.runtime_failed_provider_validation_count",
                ),
                "sourceErrorCount": ("number", "record.source_error_count"),
                "sourceConflictCount": ("number", "record.source_conflict_count"),
            },
        )
        self.assertIn(
            ').map((fact) => requireString(fact, "missing_subject_facts"))',
            response_parser_source,
        )
        self.assertNotIn("value === null || value === undefined", contract_source)
        self.assertNotIn("value == null", contract_source)
        self.assertNotIn("value === undefined", contract_source)
        self.assertNotIn('typeof value === "undefined"', contract_source)
        self.assertNotIn("typeof value === 'undefined'", contract_source)
        self.assertRegex(
            contract_source,
            r"if\s*\(\s*value\s*===\s*null\s*\)\s*\{\s*return null;\s*\}",
        )
        forbidden_symbols = (
            "raw_payload",
            "payload_json",
            "headers",
            "Authorization",
            "Idempotency-Key",
            "request_envelope",
            "response_envelope",
            "handler_name",
            "module_name",
            "source_root",
            "plugin_source_root",
            "Traceback",
            "traceback",
            "secret",
            "token",
        )
        offenders = [symbol for symbol in forbidden_symbols if symbol in contract_source]

        self.assertEqual(offenders, [])

    def test_web_shell_permission_decision_contract_is_bounded(self) -> None:
        contract_source = (_PERMISSIONS / "permissionDecision.ts").read_text(encoding="utf-8")

        self.assertIn("export function parsePermissionDecisionResponse(", contract_source)
        response_parser_source = _function_source(
            contract_source,
            "parsePermissionDecisionResponse",
            "requireRecord",
        )
        self.assert_contract(
            contract_source,
            "PermissionDecisionResponse",
            response_parser_source,
            {
                "appHome": ("string", "record.app_home"),
                "databaseError": ("string | null", "record.database_error"),
                "runtimeLifecycleError": (
                    "string | null",
                    "\n      record.runtime_lifecycle_error",
                ),
                "runtimeActivationError": (
                    "string | null",
                    "\n      record.runtime_activation_error",
                ),
                "runtimeFailedImportCount": (
                    "number",
                    "\n      record.runtime_failed_import_count",
                ),
                "runtimeFailedEntrypointCount": (
                    "number",
                    "\n      record.runtime_failed_entrypoint_count",
                ),
                "runtimeFailedProviderValidationCount": (
                    "number",
                    "\n      record.runtime_failed_provider_validation_count",
                ),
                "sourceErrorCount": ("number", "record.source_error_count"),
                "sourceConflictCount": ("number", "record.source_conflict_count"),
                "callerPluginId": ("string", "\n      record.caller_plugin_id"),
                "capabilityName": ("string", "\n      record.capability_name"),
                "decisionAvailable": ("boolean", "record.decision_available"),
                "allowed": ("boolean | null", "record.allowed"),
                "reason": ("string | null", "record.reason"),
                "providerStatus": ("string", "record.provider_status"),
                "providerCount": ("number", "record.provider_count"),
                "providerId": ("string | null", "record.provider_id"),
                "providerPluginId": ("string | null", "record.provider_plugin_id"),
                "riskClass": ("string | null", "record.risk_class"),
                "callerActive": ("boolean", "record.caller_active"),
                "callerDeclaresCapability": (
                    "boolean",
                    "\n      record.caller_declares_capability",
                ),
            },
        )
        self.assertNotIn("value === null || value === undefined", contract_source)
        self.assertNotIn("value == null", contract_source)
        self.assertNotIn("value === undefined", contract_source)
        self.assertNotIn('typeof value === "undefined"', contract_source)
        self.assertNotIn("typeof value === 'undefined'", contract_source)
        self.assertRegex(
            contract_source,
            r"if\s*\(\s*value\s*===\s*null\s*\)\s*\{\s*return null;\s*\}",
        )
        self.assert_read_contract_symbols(contract_source)
