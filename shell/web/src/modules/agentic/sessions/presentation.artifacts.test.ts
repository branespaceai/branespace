import { afterEach, describe, expect, test } from "vitest";

import type {
  AgentSessionAttachment,
  AgentSessionOutputArtifact,
  AgentSessionTurn,
  AgentSessionView,
} from "../../../contracts/agents/agentic";
import { renderAgentSession } from "./presentation";
import { buildWorkspace } from "../workspace/view";

const SESSION_ID = "10000000-0000-4000-8000-000000000001";

describe("agentic conversation artifact presentation", () => {
  afterEach(() => document.body.replaceChildren());

  test("suppresses repeated exact versions from later turns while retaining newer versions", () => {
    const inputVersion = attachment(
      "brane_10000000000000000000000000000001",
      "brane_20000000000000000000000000000001",
      "workspace.png",
      "image/png",
    );
    const generatedVersion = outputArtifact(
      "brane_30000000000000000000000000000001",
      "brane_40000000000000000000000000000001",
      "summary.pdf",
      "application/pdf",
      0,
    );
    const revisedInputVersion = attachment(
      inputVersion.artifactId,
      "brane_20000000000000000000000000000002",
      "workspace.png",
      "image/png",
    );
    const turns = [
      completedTurn(0, [inputVersion], [generatedVersion]),
      completedTurn(
        1,
        [inputVersion, generatedVersion, revisedInputVersion],
        [{ ...generatedVersion, turnId: turnId(1) }],
      ),
    ];
    const elements = buildWorkspace("artifact-first-appearance");
    document.body.append(elements.root);

    renderAgentSession(
      elements,
      sessionView(turns),
      new Map(),
      new Set([
        inputVersion.versionId,
        generatedVersion.versionId,
        revisedInputVersion.versionId,
      ]),
      new Set(),
      new Set([
        inputVersion.versionId,
        generatedVersion.versionId,
        revisedInputVersion.versionId,
      ]),
    );

    const userMessages = elements.history.querySelectorAll(
      ".agentic-session-message--user",
    );
    const assistantMessages = elements.history.querySelectorAll(
      ".agentic-session-message--assistant",
    );
    expect(
      userMessages[0]?.querySelectorAll(".agentic-turn-attachment"),
    ).toHaveLength(1);
    expect(
      userMessages[1]?.querySelectorAll(".agentic-turn-attachment"),
    ).toHaveLength(1);
    expect(
      assistantMessages[0]?.querySelectorAll(".agentic-output-artifact"),
    ).toHaveLength(1);
    expect(
      assistantMessages[1]?.querySelector(".agentic-output-artifacts"),
    ).toBeNull();
    expect(
      Array.from(
        elements.history.querySelectorAll<HTMLElement>(
          "[data-artifact-context-action]",
        ),
        (control) => control.dataset.artifactVersionId,
      ),
    ).toEqual([
      inputVersion.versionId,
      generatedVersion.versionId,
      revisedInputVersion.versionId,
    ]);
  });

  test("preserves input and output roles in the first turn, then suppresses both on later turns", () => {
    const input = attachment(
      "brane_70000000000000000000000000000001",
      "brane_80000000000000000000000000000001",
      "shared.pdf",
      "application/pdf",
    );
    const output = outputArtifact(
      input.artifactId,
      input.versionId,
      input.displayName,
      input.mediaType,
      0,
    );
    const elements = buildWorkspace("artifact-first-turn-roles");
    document.body.append(elements.root);

    renderAgentSession(
      elements,
      sessionView([
        completedTurn(0, [input], [output]),
        completedTurn(
          1,
          [input],
          [{ ...output, turnId: turnId(1) }],
        ),
      ]),
    );

    const userMessages = elements.history.querySelectorAll(
      ".agentic-session-message--user",
    );
    const assistantMessages = elements.history.querySelectorAll(
      ".agentic-session-message--assistant",
    );
    expect(
      userMessages[0]?.querySelectorAll(".agentic-turn-attachment"),
    ).toHaveLength(1);
    expect(
      assistantMessages[0]?.querySelectorAll(".agentic-output-artifact"),
    ).toHaveLength(1);
    expect(
      assistantMessages[0]?.querySelector(
        '[data-output-artifact-action="download"]',
      ),
    ).not.toBeNull();
    expect(
      userMessages[0]?.querySelector(
        '[data-artifact-preview-action="open"][data-artifact-preview-kind="pdf"]',
      ),
    ).not.toBeNull();
    expect(
      assistantMessages[0]?.querySelector(
        '[data-output-artifact-action="preview"]',
      ),
    ).not.toBeNull();
    expect(
      assistantMessages[0]?.querySelector(
        '[data-artifact-preview-action="open"][data-artifact-preview-kind="pdf"]',
      ),
    ).not.toBeNull();
    const inputCard = userMessages[0]?.querySelector<HTMLElement>(
      ".agentic-turn-attachment",
    );
    const outputCard = assistantMessages[0]?.querySelector<HTMLElement>(
      ".agentic-output-artifact",
    );
    expect(inputCard?.hasAttribute("data-ui-tooltip")).toBe(false);
    expect(outputCard?.hasAttribute("data-ui-tooltip")).toBe(false);
    expect(inputCard?.textContent).toContain("shared.pdf");
    expect(outputCard?.textContent).toContain("shared.pdf");
    for (const action of [
      inputCard?.querySelector<HTMLButtonElement>(
        '[data-artifact-preview-action="open"]',
      ),
      outputCard?.querySelector<HTMLButtonElement>(
        '[data-output-artifact-action="preview"]',
      ),
      outputCard?.querySelector<HTMLButtonElement>(
        '[data-output-artifact-action="download"]',
      ),
    ]) {
      expect(action?.hasAttribute("data-ui-tooltip")).toBe(true);
      expect(action?.getAttribute("aria-label")).toBeTruthy();
    }
    expect(
      userMessages[1]?.querySelector(".agentic-turn-attachments"),
    ).toBeNull();
    expect(
      assistantMessages[1]?.querySelector(".agentic-output-artifacts"),
    ).toBeNull();
  });

  test("keeps the context control on the one visible card when a later completed turn makes it eligible", () => {
    const version = attachment(
      "brane_50000000000000000000000000000001",
      "brane_60000000000000000000000000000001",
      "retry.txt",
      "text/plain",
    );
    const failedTurn: AgentSessionTurn = {
      ...completedTurn(0, [version], []),
      state: "failed",
      outputMessageId: null,
      outputTextBlocks: [],
      reasonCode: "bound_model_failed",
      reason: "The first attempt failed.",
    };
    const completedRetry = completedTurn(1, [version], []);
    const elements = buildWorkspace("artifact-control-first-appearance");
    document.body.append(elements.root);

    renderAgentSession(
      elements,
      sessionView([failedTurn, completedRetry]),
      new Map(),
      new Set([version.versionId]),
      new Set(),
      new Set([version.versionId]),
    );

    expect(
      elements.history.querySelectorAll(".agentic-turn-attachment"),
    ).toHaveLength(1);
    expect(
      elements.history.querySelector(
        `.agentic-session-message--user [data-artifact-version-id="${version.versionId}"][data-artifact-context-action="exclude"]`,
      ),
    ).not.toBeNull();

    renderAgentSession(
      elements,
      sessionView([failedTurn, completedRetry]),
      new Map(),
      new Set(),
      new Set([version.versionId]),
      new Set([version.versionId]),
    );

    expect(
      elements.history.querySelectorAll(".agentic-turn-attachment"),
    ).toHaveLength(1);
    expect(
      elements.history.querySelector(
        `[data-artifact-version-id="${version.versionId}"][data-artifact-context-action="include"]`,
      ),
    ).not.toBeNull();
  });
});

function attachment(
  artifactId: string,
  versionId: string,
  displayName: string,
  mediaType: string,
): AgentSessionAttachment {
  return {
    position: 1,
    artifactId,
    versionId,
    contentObjectId: versionId.at(-1)!.repeat(64),
    displayName,
    mediaType,
    contentSizeBytes: 512,
  };
}

function outputArtifact(
  artifactId: string,
  versionId: string,
  displayName: string,
  mediaType: string,
  index: number,
): AgentSessionOutputArtifact {
  return {
    ...attachment(artifactId, versionId, displayName, mediaType),
    sessionId: SESSION_ID,
    turnId: turnId(index),
  };
}

function completedTurn(
  index: number,
  attachments: readonly AgentSessionAttachment[],
  outputArtifacts: readonly AgentSessionOutputArtifact[],
): AgentSessionTurn {
  const createdAt = new Date(Date.UTC(2026, 7, 28, 10, index)).toISOString();
  return {
    turnId: turnId(index),
    sessionId: SESSION_ID,
    state: "completed",
    revision: 3,
    selection: {
      presetId: `preset_${"a".repeat(32)}`,
      presetRevision: `rev_${"b".repeat(32)}`,
      presetDisplayName: "Contextual test profile",
      agentProviderId: "ai.branespace.core.agentic_engine.agent_run",
      agentProviderPluginId: "ai.branespace.core.agentic_engine",
      modelProviderId: "ai.branespace.provider.test.default",
      modelProviderPluginId: "ai.branespace.provider.test",
      modelId: "test-model",
    },
    submittedMessageId: durableId("2", index),
    submittedTextBlocks: [`Question ${index}`],
    submittedContentError: null,
    attachments,
    attachmentEgressConfirmed: attachments.length > 0,
    outputMessageId: durableId("3", index),
    outputTextBlocks: [`Answer ${index}`],
    outputContentError: null,
    outputArtifacts,
    outputArtifactsError: null,
    agentRunInvocationId: durableId("4", index),
    jobId: durableId("5", index),
    runId: durableId("6", index),
    moveId: durableId("7", index),
    reasonCode: "completed",
    reason: "Agent run completed.",
    providerFailureCode: null,
    acceptedEventSequence: index * 3 + 1,
    latestEventSequence: index * 3 + 3,
    createdAt,
    updatedAt: createdAt,
    startedAt: createdAt,
    terminalAt: createdAt,
  };
}

function sessionView(turns: readonly AgentSessionTurn[]): AgentSessionView {
  const latest = turns.at(-1)!;
  return {
    summary: {
      sessionId: SESSION_ID,
      title: "Artifact context",
      createdAt: turns[0]!.createdAt,
      updatedAt: latest.updatedAt,
      turnCount: turns.length,
      latestTurnId: latest.turnId,
      latestTurnState: latest.state,
      activeTurnId: null,
      activeTurnState: null,
      archived: false,
      revision: turns.length,
    },
    turns,
    hasMore: false,
    nextCursor: null,
  };
}

function turnId(index: number): string {
  return durableId("1", index);
}

function durableId(namespace: string, index: number): string {
  return `${namespace.repeat(8)}-0000-4000-8000-${index
    .toString(16)
    .padStart(12, "0")}`;
}
