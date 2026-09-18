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
REVIEW_ON: Final = date(2026, 10, 31)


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
                "COPYRIGHT",
                "LICENSE",
                "LICENSING.md",
                "NOTICE",
                "README.md",
                "VISION.md",
                "architecture-exceptions.toml",
                "pyproject.toml",
                "test-tiers.toml",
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
            "Existing exact decision/register/legacy-map identities remain beside the governed "
            "normative companions directory. New filenames are not automatically admitted."
        ),
        allowed_files=frozenset(
            {
                "ADR-001-sqlite-migrations.md",
                "ADR-002-event-ledger-truth.md",
                "ADR-003-settings-are-not-secrets.md",
                "ADR-004-plugin-communication-is-kernel-mediated.md",
                "ADR-005-http-lives-under-surfaces.md",
                "ADR-006-web-shell-lives-under-shell-web.md",
                "ADR-007-plugin-source-catalog-is-inert.md",
                "ADR-008-durable-plugin-lifecycle-registry.md",
                "ADR-010-durable-permission-grant-registry.md",
                "ADR-012-plugin-activation-is-separate-from-runtime-loading.md",
                "ADR-013-plugin-activation-orchestrates-plugin-owned-migrations.md",
                "ADR-016-runtime-loading-produces-active-provider-descriptors.md",
                "ADR-023-command-admission-and-policy-boundary.md",
                "ADR-028-capability-provider-routing-boundary.md",
                "ADR-034-first-local-capability-provider-invocation.md",
                "ADR-040-local-http-command-authority-and-bounded-idempotency-registry.md",
                "ADR-042-local-shell-authority-token-handoff.md",
                "ADR-064-plugin-contract-vocabulary-boundary.md",
                "ADR-065-artifact-materiality-and-semantic-index-boundary.md",
                "ADR-071-model-inference-capability-and-provider-boundary.md",
                "ADR-074-connection-settings-and-secret-vault-boundary.md",
                "ADR-079-provider-model-scoped-invocation-authority-boundary.md",
                "ADR-081-official-model-provider-runtime-boundary.md",
                "ADR-088-conversation-message-content-reference-boundary.md",
                "ADR-095-conversation-stage-ownership-boundary.md",
                "ADR-097-plugin-multiplicity-and-binding-boundary.md",
                "ADR-103-conversation-message-authorship-and-turn-semantics-boundary.md",
                "ADR-105-capability-result-message-provenance-boundary.md",
                "ADR-115-composite-model-provider-safety-and-agent-runtime-separation-boundary.md",
                "ADR-116-distinct-bounded-agent-run-capability-and-durable-single-move-boundary.md",
                "ADR-117-versioned-capability-contract-package-and-declared-compatibility-reference-boundary.md",
                "ADR-118-activated-runtime-artifact-revision-and-provider-contract-sidecar-boundary.md",
                "ADR-120-plugin-owned-memory-materialization-and-projection-boundary.md",
                "ADR-121-plugin-owned-memory-observation-recall-private-corpus-and-vector-space-boundary.md",
                "ADR-122-plugin-owned-computer-execution-trusted-host-authority-and-resource-binding-boundary.md",
                "ADR-123-dynamic-sequential-agent-run-memory-computer-and-run-delegation-boundary.md",
                "ADR-124-authorized-information-construction-flow-boundary.md",
                "ADR-125-sequential-agent-response-construction-and-public-disclosure-boundary.md",
                "ADR-126-separately-pinned-web-shell-artifact-and-loopback-proxy-boundary.md",
                "ADR-127-agent-run-model-only-composition-preset-boundary.md",
                "ADR-128-model-embedding-target-preset-boundary.md",
                "ADR-129-durable-plugin-registry-source-authority-and-bounded-metadata-boundary.md",
                "ADR-130-first-party-plugin-repository-ownership-and-explicit-development-workspace.md",
                "ADR-131-provider-account-model-catalog-boundary.md",
                "ADR-132-local-artifact-import-and-agent-attachment-boundary.md",
                "ADR-133-bounded-onboarding-runtime-generation-expansion.md",
                "ADR-134-durable-agent-session-and-conversation-turn-boundary.md",
                "ADR-135-agent-run-sequential-composition-preset-boundary.md",
                "ADR-136-contextual-artifact-agent-run-and-model-inference-boundary.md",
                "ADR-137-core-owned-live-agent-activity-stream-boundary.md",
                "ADR-138-plugin-owned-durable-session-context-composition-boundary.md",
                "ADR-139-closed-provider-failure-signal-and-diagnostic-projection-boundary.md",
                "ADR-140-plugin-owned-cross-session-semantic-neighborhood-and-spatial-projection-boundary.md",
                "ADR-141-plugin-authorable-construction-contract-and-local-envelope-boundary.md",
                "ADR-142-public-release-publication-and-provenance-boundary.md",
                "ADR-143-irreversible-archived-conversation-deletion-boundary.md",
                "ADR-144-agent-authored-durable-artifact-output-boundary.md",
                "ADR-145-default-bounded-conversation-artifact-context-boundary.md",
                "ADR-146-standard-agentic-foundation-onboarding-boundary.md",
                "ADR-147-durable-conversation-agentic-tool-loop-boundary.md",
                "ADR-148-explicit-native-image-generation-and-web-search-boundary.md",
                "ADR-149-provider-private-memory-inspection-and-logical-forget-boundary.md",
                "ADR-150-plugin-authored-canonical-domain-record-brane-crud-boundary.md",
                "ADR-151-bounded-plugin-domain-record-semantic-and-spatial-projection-boundary.md",
                "ADR-152-inert-plugin-domain-record-presentation-boundary.md",
                "ADR-153-installed-plugin-sandboxed-view-application-boundary.md",
                "ADR-154-provider-neutral-remote-authoritative-domain-record-boundary.md",
                "ADR-155-query-scoped-whole-conversation-semantic-snapshot-and-cursor-pagination-boundary.md",
                "ADR-156-authority-affine-relevance-providers-and-federated-retrieval-boundary.md",
                "ADR-157-multimodal-semantic-material-and-embedding-authority-boundary.md",
                "ADR-158-plugin-local-canonical-domain-record-authority-boundary.md",
                "ADR-159-profile-bound-agent-tools-and-resilient-invocation-boundary.md",
                "ADR-160-oauth-connection-authorization-and-reauthorization-lifecycle-boundary.md",
                "ADR-161-durable-relevance-projection-maintenance-authority-boundary.md",
                "ADR-162-durable-browser-profile-shell-binding-and-stable-installed-origin-boundary.md",
                "ADR-163-restart-stable-computer-selection-for-durable-agent-profiles-boundary.md",
                "ADR-164-supervisor-owned-controlled-runtime-generation-rollover.md",
                "ADR-165-plugin-packaged-skills-and-run-bound-instruction-resources.md",
                "ADR-166-contextual-feedback-facts-and-provider-owned-interpretation.md",
                "ADR-167-kernel-owned-operational-failures-and-capability-mediated-recovery.md",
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
                "0.1.0rc1-web-shell-integration-v1.md",
                "0.1.0rc1-web-shell-integration-v2.md",
                "0.1.0rc1-web-shell-accessibility-review.md",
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
