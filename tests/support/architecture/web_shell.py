from __future__ import annotations

import json
import re
from collections.abc import Mapping
from pathlib import Path

from tests.support.architecture.paths import PROJECT_ROOT

SHELL_WEB_ROOT = PROJECT_ROOT / "shell" / "web"

SHELL_WEB_SRC_ROOT = SHELL_WEB_ROOT / "src"

SHELL_WEB_PACKAGE_JSON = SHELL_WEB_ROOT / "package.json"

ADR_010_PROMPTABILITY_WEB_SHELL_FILES = frozenset(
    {
        "bridge/governance/permissions/permissionPromptabilityClient.ts",
        "bridge/governance/authority/trustedShellSession.ts",
        "contracts/governance/permissions/permissionPromptability.ts",
        "host/permissions/PermissionPromptabilityPanel.tsx",
        "host/app/ShellRoot.tsx",
        "styles/chrome/diagnostics.css",
    }
)

WEB_SHELL_PERMISSION_RECOVERY_ROUTE = "/api/v1/permission-recovery/system-gate"

ADR_040_WEB_SHELL_RECOVERY_FILES = frozenset(
    {
        "bridge/governance/permissions/permissionRecoveryClient.ts",
        "bridge/governance/authority/trustedShellSession.ts",
        "contracts/governance/permissions/permissionRecovery.ts",
        "host/permissions/PermissionPromptabilityPanel.tsx",
        "styles/chrome/diagnostics.css",
    }
)

ADR_040_INTERACTION_TEST = "host/permissions/PermissionPromptabilityPanel.interaction.test.tsx"


def shell_web_source_map(*, include_tests: bool = False) -> dict[str, str]:
    return {
        str(path.relative_to(SHELL_WEB_SRC_ROOT)): path.read_text(encoding="utf-8")
        for path in sorted(SHELL_WEB_SRC_ROOT.rglob("*"))
        if path.suffix in {".ts", ".tsx", ".js", ".jsx", ".css", ".scss"}
        if include_tests or not shell_web_is_test_source(path)
    }


def shell_web_is_test_source(path: Path) -> bool:
    return ".test." in path.name or ".spec." in path.name


def source_without_governed_model_projection_symbols(relative_path: str, source: str) -> str:
    """Keep ADR-127/159 metadata validation distinct from a direct model surface."""
    capability_projections = {
        "bridge/agents/agentRunProjections.ts",
        "bridge/agents/agenticProfileProjections.ts",
    }
    grant_projection = "bridge/functionTools/authority/functionToolGrantResponses.ts"
    messages = "modules/agentic/sessions/messages.ts"
    if relative_path not in capability_projections and relative_path not in (
        grant_projection,
        messages,
    ):
        return source

    # Preserve literals (including transport paths) and comments before code tokens.
    # ADR-127 permits the exact capability discriminator; ADR-159 permits the
    # closed effect-class comparison in its grant-response validator only.
    pattern = re.compile(
        r"""(?P<literal>"(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*'|`(?:\\.|[^`\\])*`"""
        r"|//[^\n]*|/\*[\s\S]*?\*/)"
        r"|(?P<capability>(?<![\w$])MODEL_INFER_CAPABILITY(?![\w$]))"
        r"""|(?P<effect>(?<![\w$.])item\.effectClass\s*!==\s*(?P<quote>["'])model_inference(?P=quote))"""
        r'|(?P<failure>(?<![\w$.])turn\.reasonCode\s*===\s*"model_inference_failed")'
    )

    def replace(match: re.Match[str]) -> str:
        if match.group("capability") and relative_path in capability_projections:
            return "GENERIC_CAPABILITY"
        if match.group("effect") and relative_path == grant_projection:
            return match.group().replace("model_inference", "registered_effect")
        if match.group("failure") and relative_path == messages:
            # The transcript reads a terminal reason supplied by Core.
            return match.group().replace("model_inference_failed", "terminal_failure")
        return match.group()

    return pattern.sub(replace, source)


def shell_web_required_source(sources: Mapping[str, str], relative_path: str) -> str:
    try:
        return sources[relative_path]
    except KeyError:
        raise FileNotFoundError(SHELL_WEB_SRC_ROOT / relative_path) from None


def source_without_managed_recipient_scope(relative_path: str, source: str) -> str:
    """ADR-134/174 recipient disclosure is not a model-authority mutation surface."""
    projections = {
        "bridge/onboarding/managedQueueCodec.ts",
        "contracts/onboarding/managedQueue.ts",
        "host/workspace/managed/ManagedAttachmentComposer.tsx",
        "host/workspace/managed/managedFixtures.tsx",
    }
    if relative_path not in projections:
        return source

    # Admit the exact closed recipient schema, field declarations and reads. Preserve
    # transport strings, comments, template literals and similarly named symbols.
    # In particular, a URL containing model_authority_scope is still a candidate.
    pattern = re.compile(
        r'(?P<schema>\brecord\(\s*value\s*,\s*\[\s*"conversation_id"\s*,'
        r'\s*"preset_id"\s*,\s*"preset_revision"\s*,\s*"model_authority_scope"\s*,'
        r'\s*"recipient_digest"\s*\]\s*\))'
        r"""|(?P<literal>"(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*'|`(?:\\.|[^`\\])*`"""
        r"|//[^\n]*|/\*[\s\S]*?\*/)"
        r"|(?P<field>(?<=\.)model_authority_scope(?![\w$]|\s*\()"
        r"|(?<![\w$])model_authority_scope(?=\s*[?:]))"
    )

    def replace(match: re.Match[str]) -> str:
        if match.group("schema") and relative_path == "bridge/onboarding/managedQueueCodec.ts":
            return match.group().replace('"model_authority_scope"', '"recipient_scope"')
        if match.group("field"):
            return "recipient_scope"
        return match.group()

    return pattern.sub(replace, source)


def shell_web_package_json() -> Mapping[str, object]:
    return json.loads(SHELL_WEB_PACKAGE_JSON.read_text(encoding="utf-8"))


def shell_web_files_containing(sources: Mapping[str, str], symbol: str) -> tuple[str, ...]:
    return tuple(
        relative_path for relative_path, source in sorted(sources.items()) if symbol in source
    )


def shell_web_files_containing_case_insensitive(
    sources: Mapping[str, str], symbol: str
) -> tuple[str, ...]:
    normalized_symbol = symbol.casefold()
    return tuple(
        relative_path
        for relative_path, source in sorted(sources.items())
        if normalized_symbol in source.casefold()
    )


def shell_web_files_containing_header_key(
    sources: Mapping[str, str],
    header_name: str,
) -> tuple[str, ...]:
    # Header construction/access patterns, not an arbitrary DTO enum literal.
    # Retained literal keys remain conservative candidates for dynamic headers.
    quoted_name = rf"[\"']{re.escape(header_name)}[\"']"
    header_pattern = re.compile(
        rf"(?P<conditional_value>\?\s*{quoted_name}\s*:)|(?:"
        rf"{quoted_name}\s*:"
        rf"|\b{re.escape(header_name)}\s*:"
        rf"|\[\s*{quoted_name}\s*\]"
        rf"|\.\s*(?:set|append|get|has|delete)\s*\(\s*{quoted_name}"
        rf"|new\s+Headers\s*\([^)]*{quoted_name}"
        rf"|\bheaders\s*:\s*\[\s*\[\s*{quoted_name}"
        rf"|\b(?:const|let|var)\s+[A-Za-z_$][\w$]*(?:\s*:[^=;]+)?\s*=\s*{quoted_name}"
        rf")",
        flags=re.IGNORECASE,
    )
    return tuple(
        relative_path
        for relative_path, source in sorted(sources.items())
        if any(not match.group("conditional_value") for match in header_pattern.finditer(source))
    )


def shell_web_function_option_names(source: str, function_name: str) -> frozenset[str]:
    match = re.search(
        rf"\bfunction\s+{re.escape(function_name)}\s*\(\s*options\s*:\s*\{{"
        r"(?P<options>.*?)\}\s*\)",
        source,
        flags=re.DOTALL,
    )
    if match is None:
        raise AssertionError(f"{function_name} must expose a typed options object")

    return frozenset(
        option_match.group("name")
        for option_match in re.finditer(
            r"\b(?P<name>[A-Za-z][A-Za-z0-9_]*)\??\s*:",
            match.group("options"),
        )
    )


def shell_web_permission_control_is_present(source: str) -> bool:
    """Detect permission controls without treating every retry as permission recovery."""
    actions = r"\b(?:grant|revoke|approval|approve|recovery|recover|retry|replay)\b"
    permission = r"\bpermission(?:s)?\b"
    patterns = (
        r"(?<![A-Za-z0-9_.$])(?:window\s*\.\s*)?prompt\s*\([^)]*"
        r"\b(?:permission|grant|revoke|approval|approve|recover|recovery)\b",
        r"\b(?:grant|revoke|approve|recover|retry|replay)Permission\b",
        r"\bpermission(?:Grant|Grants|Recovery|Recoveries|Approval|Approvals|Retry|Replay)\b",
        r"\bpermission-(?:grants?|recovery|approvals?)\s+"
        r"(?:grant|revoke|approve|recover|retry|replay)\b",
        # Bare action labels also occur in JSX children, props and menu definitions.
        r"""[>"'`]\s*(?:approve|grant)\s+permissions?\s*(?=[<"'`])""",
    )
    if any(re.search(pattern, source, re.IGNORECASE | re.DOTALL) for pattern in patterns):
        return True
    # UI action words are meaningful here only within the same permission control.
    controls = (
        r"<(?:button|input|select|textarea)\b[^>]*>",
        r"<(?P<button>button|UiAsyncButton)\b[^>]*>"
        r"(?:(?!</?(?P=button)\b).)*?</(?P=button)\s*>",
        r"\b(?:aria-label|title)\s*=\s*(?:\{\s*)?[\"'][^\"']*[\"']",
        r"\bonClick\s*=\s*\{[^}]*\}",
    )
    return any(
        re.search(actions, match.group(), re.IGNORECASE)
        and re.search(permission, match.group(), re.IGNORECASE)
        for pattern in controls
        for match in re.finditer(pattern, source, re.IGNORECASE | re.DOTALL)
    )
