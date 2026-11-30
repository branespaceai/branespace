"""Exact metadata layouts approved for the remaining mixed-directory review.

Owner approval: "Approve the five exact conventions", 2026-09-18.
These records affect mixing only; every entry still has width/source checks.
New names and descendants receive no allowance.
"""

from dataclasses import dataclass
from datetime import date
from typing import Final

APPROVED_BY: Final = "repository owner (explicit approval in the development task)"
APPROVED_ON: Final = date(2026, 9, 18)
# Renewed by Ivan Sivak on 15 November 2026: remediation deferred until the prompt performance work is finished.
REVIEW_ON: Final = date(2026, 12, 15)


@dataclass(frozen=True, slots=True)
class DirectoryConvention:
    reason: str
    allowed_files: frozenset[str]


DIRECTORY_CONVENTIONS: Final = {
    ".": DirectoryConvention(
        reason="Repository-root discovery, packaging, licensing and declared repository policy inputs.",
        allowed_files=frozenset(
            {
                ".gitignore",
                ".python-version",
                "AGENTS.md",
                "LICENSE",
                "LICENSING.md",
                "README.md",
                "pyproject.toml",
            }
        ),
    ),
    ".github": DirectoryConvention(
        reason=(
            "GitHub security-policy discovery and exact release-bundle security-policy member "
            "beside the required workflow directory."
        ),
        allowed_files=frozenset(
            {
                "SECURITY.md",
            }
        ),
    ),
    "docs/adr": DirectoryConvention(
        reason=(
            "Pinned release-contract ADR links and exact register/legacy-map identities remain beside "
            "grouped decisions and normative companions. New filenames are not automatically admitted."
        ),
        allowed_files=frozenset(
            {
                "ADR-042-local-shell-authority-token-handoff.md",
                "ADR-126-separately-pinned-web-shell-artifact-and-loopback-proxy-boundary.md",
                "ADR-134-durable-agent-session-and-conversation-turn-boundary.md",
                "ADR-136-contextual-artifact-agent-run-and-model-inference-boundary.md",
                "ADR-137-core-owned-live-agent-activity-stream-boundary.md",
                "ADR-138-plugin-owned-durable-session-context-composition-boundary.md",
                "ADR-140-plugin-owned-cross-session-semantic-neighborhood-and-spatial-projection-boundary.md",
                "ADR-141-plugin-authorable-construction-contract-and-local-envelope-boundary.md",
                "LEGACY-MAP.md",
                "README.md",
            }
        ),
    ),
    "docs/release": DirectoryConvention(
        reason=(
            "Release index and exact contract-context documents whose relative links must remain "
            "valid without changing pinned integration-contract bytes; ordinary runbooks, "
            "qualification records and templates are relocated."
        ),
        allowed_files=frozenset(
            {
                "README.md",
                "0.1.0-web-shell-integration-v2.md",
                "0.1.0-web-shell-accessibility-review.md",
                "0.1.0rc1-web-shell-integration-v1.md",
                "0.1.0rc1-web-shell-integration-v2.md",
                "0.1.0rc1-web-shell-accessibility-review.md",
            }
        ),
    ),
    "docs/release/locks": DirectoryConvention(
        reason="Historical locks keep their paths. Stable locks have version-specific directories.",
        allowed_files=frozenset(
            {
                "compatibility-lock.json",
                "pylock.dev-macos-arm64-py314.toml",
                "pylock.server-macos-arm64-py314.toml",
            }
        ),
    ),
    "docs/release/schemas": DirectoryConvention(
        reason="Historical schemas retain their published paths. Stable schemas have version-specific directories.",
        allowed_files=frozenset(
            {
                "acceptance-audit-v1.schema.json",
                "acceptance-four-role-evidence-v1.schema.json",
                "compatibility-lock-v1.schema.json",
                "desktop-release-inputs-v1.schema.json",
                "release-tag-receipt-v1.schema.json",
                "source-pins-v1.schema.json",
                "web-shell-acceptance-result-v1.schema.json",
                "web-shell-accessibility-owner-review-v1.schema.json",
                "web-shell-artifact-manifest-v1.schema.json",
                "web-shell-artifact-manifest-v2.schema.json",
                "web-shell-compatibility-v1.schema.json",
                "web-shell-compatibility-v2.schema.json",
                "web-shell-rollback-selection-v1.schema.json",
            }
        ),
    ),
    "tests/fixtures/plugin_catalog/provider.ollama": DirectoryConvention(
        reason="The verified upstream package owns this manifest beside its declared runtime packages.",
        allowed_files=frozenset(
            {
                "plugin.json",
            }
        ),
    ),
    "tests/fixtures/plugin_catalog/provider.openai": DirectoryConvention(
        reason="The verified upstream package owns this manifest and its exact top-level runtime modules.",
        allowed_files=frozenset(
            {
                "branespace_openai_http_transport.py",
                "openai_function_tools.py",
                "openai_responses_tools.py",
                "openai_structured_outputs.py",
                "openai_token_usage.py",
                "plugin.json",
            }
        ),
    ),
    "shell/web": DirectoryConvention(
        reason=(
            "npm/Vite/TypeScript workspace metadata and HTML entrypoint plus exact source "
            "provenance/readme, after runtime/helper sources are relocated."
        ),
        allowed_files=frozenset(
            {
                "PROTOTYPE_PROVENANCE.md",
                "README.md",
                "index.html",
                "package-lock.json",
                "package.json",
                "tsconfig.json",
                "vite.config.ts",
            }
        ),
    ),
}


def reviewed_convention_files(path: str, today: date) -> frozenset[str]:
    """Admit only exact reviewed filenames within their recorded review period."""
    convention = DIRECTORY_CONVENTIONS.get(path)
    if convention is None or not APPROVED_ON <= today <= REVIEW_ON:
        return frozenset()
    return convention.allowed_files


def reviewed_mixed_layout(path, files, directories, today):
    """Ivan Sivak's bounded 2026-10-26 Homebrew exception, not a metadata convention.

    Matching source modules and the single child are exact. Width and source-line
    checks still apply independently; unrelated names acquire no exception.
    """
    # Renewed by Ivan Sivak on 15 November 2026: remediation deferred until the prompt performance work is finished.
    return (
        path == "branespace/app/runtime/custody"
        and date(2026, 10, 26) <= today <= date(2026, 12, 15)
        and set(directories) == {"homebrew"}
        and set(files) - {"__init__.py"}
        <= {
            "adoption.py",
            "application.py",
            "application_guard.py",
            "direct_repair.py",
            "direct_update.py",
            "handoff.py",
            "native_resume.py",
            "personal_backup.py",
            "receiver.py",
            "record_activation.py",
            "registration_update.py",
            "registrations.py",
            "storage.py",
            "updates.py",
        }
    )
