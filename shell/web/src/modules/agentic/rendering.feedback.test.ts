import { afterEach, describe, expect, test } from "vitest";

import type { AgentSessionView } from "../../contracts/agentic";
import { renderAgentSession, renderNotice } from "./rendering";
import { buildWorkspace } from "./view";

describe("agentic conversation feedback", () => {
  afterEach(() => document.body.replaceChildren());

  test("renders uncertainty as a compact accessible alert surface", () => {
    const section = document.createElement("section");
    section.className = "agentic-result-card";
    section.hidden = true;
    const target = document.createElement("div");
    target.append(document.createElement("p"));
    section.append(target);
    document.body.append(section);

    renderNotice(
      target,
      "The acceptance response was uncertain. Core will be reread.",
      "error",
    );

    const alert = target.querySelector<HTMLElement>(".agentic-notice");
    expect(section.hidden).toBe(false);
    expect(section.classList.contains("agentic-result-card--notice")).toBe(true);
    expect(alert?.getAttribute("role")).toBe("alert");
    expect(alert?.getAttribute("aria-live")).toBe("assertive");
    expect(alert?.querySelector(".agentic-notice__icon")?.textContent).toBe("!");
    expect(alert?.textContent).toContain("Core will be reread");
  });

  test("renders a durable failed turn as a non-live historical error note", () => {
    const elements = buildWorkspace("failed-turn");
    document.body.append(elements.root);
    const session: AgentSessionView = {
      summary: {
        sessionId: "11111111-1111-4111-8111-111111111111",
        title: "Failure evidence",
        createdAt: "2026-08-24T10:00:00.000Z",
        updatedAt: "2026-08-24T10:00:02.000Z",
        turnCount: 1,
        latestTurnId: "22222222-2222-4222-8222-222222222222",
        latestTurnState: "failed",
        activeTurnId: null,
        activeTurnState: null,
        archived: false,
        revision: 1,
      },
      turns: [
        {
          turnId: "22222222-2222-4222-8222-222222222222",
          sessionId: "11111111-1111-4111-8111-111111111111",
          state: "failed",
          revision: 3,
          selection: {
            presetId: "preset_11111111111111111111111111111111",
            presetRevision: "rev_11111111111111111111111111111111",
            presetDisplayName: "OpenAI inference",
            agentProviderId: "ai.branespace.core.agentic_engine.agent_run",
            agentProviderPluginId: "ai.branespace.core.agentic_engine",
            modelProviderId: "ai.branespace.provider.openai.default",
            modelProviderPluginId: "ai.branespace.provider.openai",
            modelId: "gpt-5.6",
          },
          submittedMessageId: "33333333-3333-4333-8333-333333333333",
          submittedTextBlocks: ["Who was John von Neumann?"],
          submittedContentError: null,
          attachments: [],
          attachmentEgressConfirmed: false,
          outputMessageId: null,
          outputTextBlocks: [],
          outputContentError: null,
          agentRunInvocationId: "44444444-4444-4444-8444-444444444444",
          jobId: "55555555-5555-4555-8555-555555555555",
          runId: "66666666-6666-4666-8666-666666666666",
          moveId: "77777777-7777-4777-8777-777777777777",
          reasonCode: "bound_model_failed",
          reason: "provider request req_secret_123 failed with HTTP 503",
          providerFailureCode: "timeout",
          acceptedEventSequence: 1,
          latestEventSequence: 3,
          createdAt: "2026-08-24T10:00:00.000Z",
          updatedAt: "2026-08-24T10:00:02.000Z",
          startedAt: "2026-08-24T10:00:01.000Z",
          terminalAt: "2026-08-24T10:00:02.000Z",
        },
      ],
      hasMore: false,
      nextCursor: null,
    };

    renderAgentSession(elements, session);

    const alert = elements.history.querySelector<HTMLElement>(
      ".agentic-session-message--assistant .agentic-notice--error",
    );
    expect(alert?.getAttribute("role")).toBe("note");
    expect(alert?.hasAttribute("aria-live")).toBe(false);
    expect(alert?.querySelector(".agentic-notice__icon")?.textContent).toBe("!");
    expect(alert?.textContent).toContain("request deadline");
    expect(alert?.textContent).not.toContain("req_secret_123");
    expect(alert?.textContent).not.toContain("503");
    expect(
      elements.history.querySelector(".agentic-session-turn-status--failed"),
    ).toBeNull();

    renderAgentSession(elements, {
      ...session,
      turns: [
        {
          ...session.turns[0]!,
          providerFailureCode: null,
        },
      ],
    });
    const generic = elements.history.querySelector<HTMLElement>(
      ".agentic-session-message--assistant .agentic-notice--error",
    );
    expect(generic?.textContent).toContain(
      "selected model provider failed while processing this request",
    );
    expect(generic?.textContent).not.toContain("req_secret_123");
    expect(generic?.textContent).not.toContain("503");
  });
});
