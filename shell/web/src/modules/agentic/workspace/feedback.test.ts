import { afterEach, describe, expect, test } from "vitest";

import type {
  AgentSessionView,
  ModelOnlyCompositionPreset,
  ModelOnlyRunAuthority,
} from "../../../contracts/agents/agentic";
import { ApiClientError } from "../../../bridge/transport/apiClient";
import { authorityInspectionRequiresProfileRepair, renderAuthority, renderAuthorityError, renderAuthorityProfileRepairRequired } from "../profiles/presentation";
import { queryError, renderNotice } from "./feedback";
import { renderAgentSession } from "../sessions/presentation";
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
      "warning",
    );

    const alert = target.querySelector<HTMLElement>(".agentic-notice");
    expect(section.hidden).toBe(false);
    expect(section.classList.contains("agentic-result-card--notice")).toBe(true);
    expect(alert?.classList.contains("agentic-notice--warning")).toBe(true);
    expect(alert?.getAttribute("role")).toBe("status");
    expect(alert?.getAttribute("aria-live")).toBe("polite");
    expect(alert?.querySelector(".agentic-notice__icon")?.textContent).toBe("!");
    expect(alert?.textContent).toContain("Core will be reread");
  });

  test("renders the two bound Memory grants as independently revocable egress", () => {
    const elements = buildWorkspace("memory-authority");
    document.body.append(elements.root);
    renderAuthority(elements, modelPreset(), memoryToolAuthority());

    expect(elements.egress.textContent).toContain("bounded Memory processing");
    expect(
      Array.from(
        elements.authorityGrantList.querySelectorAll<HTMLButtonElement>(
          "button[data-authority-grant-kind]",
        ),
      ).map((button) => [button.dataset.authorityGrantKind, button.textContent]),
    ).toEqual([
      ["conversation_history", "Revoke Conversation context"],
      ["memory_retention", "Revoke Memory retention"],
      ["memory_embedding", "Revoke Memory embedding"],
      ["image_generation", "Revoke Image generation"],
      ["web_search", "Revoke Web search"],
    ]);
  });

  test("distinguishes a rejected exact profile from an authority projection outage", () => {
    const elements = buildWorkspace("authority-inspection-failure");
    document.body.append(elements.root);

    expect(
      authorityInspectionRequiresProfileRepair(
        new ApiClientError("rejected", "http", 422),
      ),
    ).toBe(true);
    expect(
      authorityInspectionRequiresProfileRepair(
        new ApiClientError("unavailable", "http", 503),
      ),
    ).toBe(false);

    renderAuthorityProfileRepairRequired(elements);

    const issue = elements.profileLoadNotice.element;
    expect(issue.textContent).toContain("Run profile needs repair");
    expect(issue.querySelector("a")?.textContent).toBe("Settings → Profiles");
    expect(elements.runDetails.hidden).toBe(true);
    expect(elements.authorize.hidden).toBe(true);
    expect(elements.revoke.hidden).toBe(true);

    renderAuthorityError(
      elements,
      "The Core projection is unavailable or invalid.",
    );

    expect(issue.querySelector(".agentic-profile-issue")).toBeNull();
    expect(elements.runDetailsSummary.textContent).toBe(
      "Authorization unavailable",
    );
    expect(elements.authorityGuidance.textContent).toContain(
      "Core could not inspect authorization",
    );
  });

  test("gives bounded recovery guidance when Core is unavailable", () => {
    const expected =
      "Branespace is unavailable or restarting. Once it is running, try again.";
    const unavailableErrors = [
      new ApiClientError("private network detail", "network"),
      new ApiClientError("private proxy detail", "http", 502),
      new ApiClientError("private service detail", "http", 503),
      new ApiClientError("private gateway detail", "http", 504),
    ];

    for (const error of unavailableErrors) {
      expect(queryError(error)).toBe(expected);
    }
    expect(queryError(new ApiClientError("other failure", "http", 500))).toBe(
      "This information could not be loaded. Try again.",
    );
  });

  test("recognizes browser cancellation without claiming that Core data is invalid", () => {
    for (const error of [
      new DOMException("private detail", "AbortError"),
      new DOMException("private detail", "TimeoutError"),
      new ApiClientError("private detail", "aborted"),
    ]) {
      expect(queryError(error)).toBe("The request took too long or was interrupted. Try again.");
    }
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
          outputArtifacts: [],
          outputArtifactsError: null,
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
          attachments: [
            {
              artifactId: "88888888-8888-4888-8888-888888888888",
              versionId: "99999999-9999-4999-8999-999999999999",
              contentObjectId: "a".repeat(64),
              contentSizeBytes: 84,
              displayName: "hello_world.c",
              mediaType: "text/x-c",
              position: 1,
            },
            {
              artifactId: "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa",
              versionId: "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb",
              contentObjectId: "b".repeat(64),
              contentSizeBytes: 97,
              displayName: "hello_world.cpp",
              mediaType: "text/x-c",
              position: 2,
            },
          ],
          providerFailureCode: "request_rejected",
        },
      ],
    });
    const attachmentRejection = elements.history.querySelector<HTMLElement>(
      ".agentic-session-message--assistant .agentic-notice--error",
    );
    expect(attachmentRejection?.textContent).toContain(
      "attached file types, sizes, or combination",
    );
    expect(attachmentRejection?.textContent).toContain("Attached types: C, CPP");
    expect(attachmentRejection?.textContent).toContain(
      "Remove incompatible attachments or choose another profile",
    );
    expect(attachmentRejection?.textContent).not.toContain("req_secret_123");
    expect(attachmentRejection?.textContent).not.toContain("503");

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

    renderAgentSession(elements, {
      ...session,
      turns: [
        {
          ...session.turns[0]!,
          reasonCode: "computer_operation_approval_expired",
          reason: "The sequential Agent Run did not complete this turn.",
          providerFailureCode: null,
          moveId: null,
        },
      ],
    });
    const expiredApproval = elements.history.querySelector<HTMLElement>(
      ".agentic-session-message--assistant .agentic-notice--warning",
    );
    expect(expiredApproval?.textContent).toContain(
      "approval expired before this computer action started",
    );
    expect(expiredApproval?.textContent).toContain("That action did not run");
    expect(elements.history.querySelector('[data-message-action="reuse-prompt"]')?.textContent).toBe("Use prompt again");
    expect(expiredApproval?.textContent).not.toContain(
      "The sequential Agent Run did not complete this turn",
    );

    for (const [reasonCode, message] of [
      ["worker_failed", "valid next action"],
      ["model_inference_failed", "The model request failed."],
    ] as const) {
      const failed = { ...session.turns[0]!, reasonCode, providerFailureCode: null, moveId: null };
      renderAgentSession(elements, { ...session, turns: [failed] });
      const notice = elements.history.querySelector(".agentic-session-message--assistant .agentic-notice--error");
      expect(notice?.textContent).toContain(message);
      expect(notice?.textContent).toContain("Review any available run steps");
      expect(notice?.textContent).not.toContain("req_secret_123");
    }

    const initialExpiry = {
      ...session.turns[0]!,
      reasonCode: "function_tool_initial_approval_expired",
      reason: "The function-tool Run could not start. Review its Profile and permissions.",
      providerFailureCode: null,
      agentRunInvocationId: null,
      jobId: null,
      runId: null,
      moveId: null,
    };
    renderAgentSession(elements, { ...session, turns: [initialExpiry] });
    const expiredInitial = elements.history.querySelector<HTMLElement>(
      ".agentic-session-message--assistant .agentic-notice--warning",
    );
    expect(expiredInitial?.textContent).toContain("approval expired before the request started");
    expect(elements.history.textContent).toContain("Approval expired");
    expect(expiredInitial?.textContent).not.toContain("Review its Profile and permissions");
    expect(expiredInitial?.getAttribute("role")).toBe("note");
    expect(expiredInitial?.querySelector("button")).toBeNull();

    renderAgentSession(elements, {
      ...session,
      turns: [{ ...initialExpiry, state: "outcome_unknown", reason: "The Run outcome could not be proven." }],
    });
    expect(elements.history.textContent).toContain("The Run outcome could not be proven.");
    expect(elements.history.textContent).not.toContain("Send your message again");
    expect(elements.history.querySelector('[data-message-action="review-profile"]')).toBeNull();
    expect(elements.history.querySelector('[data-message-action="reuse-prompt"]')).toBeNull();

    renderAgentSession(elements, {
      ...session,
      turns: [{ ...initialExpiry, reasonCode: "function_tool_context_storage_busy", reason: "private database path" }],
    });
    expect(elements.history.textContent).toContain("The Agent could not start because local storage was busy.");
    expect(elements.history.textContent).toContain("Your message was saved. Send it again when you’re ready.");
    expect(elements.history.textContent).not.toContain("private database path");
    expect(elements.history.textContent).not.toContain("Review the profile");
    expect(elements.history.querySelector('[data-message-action="review-profile"]')).toBeNull();
    expect(elements.history.querySelector(".agentic-notice--error button")).toBeNull();
    renderAgentSession(elements, {
      ...session,
      turns: [{ ...initialExpiry, state: "outcome_unknown", reasonCode: "function_tool_context_storage_busy", reason: "The Run outcome could not be proven." }],
    });
    expect(elements.history.textContent).toContain("The Run outcome could not be proven.");
    expect(elements.history.textContent).not.toContain("storage was busy");
    expect(elements.history.textContent).not.toContain("Send it again");

    renderAgentSession(elements, {
      ...session,
      turns: [{ ...initialExpiry, reasonCode: "function_tool_initial_unavailable" }],
    });
    expect(elements.history.textContent).toContain("Core couldn’t start the Agent, and the cause has not been established.");
    expect(elements.history.textContent).not.toContain("Review its Profile and permissions");
    expect(elements.history.textContent).not.toContain("approval expired");
    expect(elements.history.querySelector('[data-message-action="review-profile"]')?.textContent).toBe("Review profile");

    renderAgentSession(elements, {
      ...session,
      turns: [{ ...initialExpiry, reasonCode: "function_tool_context_permission_required" }],
    });
    expect(elements.history.textContent).toContain("needed model or conversation-context permission");
    expect(elements.history.textContent).not.toContain("cause has not been established");
    expect(elements.history.querySelector('[data-message-action="review-profile"]')?.textContent).toBe("Review permissions");
    renderAgentSession(elements, {
      ...session,
      turns: [{ ...initialExpiry, state: "outcome_unknown", reasonCode: "function_tool_context_permission_required", reason: "The Run outcome could not be proven." }],
    });
    expect(elements.history.textContent).not.toContain("needed model or conversation-context permission");
    expect(elements.history.querySelector('[data-message-action="review-profile"]')).toBeNull();

    renderAgentSession(elements, {
      ...session,
      turns: [
        {
          ...session.turns[0]!,
          reasonCode: "memory_active_generation_vector_space_mismatch",
          reason:
            "private generation pin and sha256:aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
          providerFailureCode: null,
          agentRunInvocationId: null,
          jobId: null,
          runId: null,
          moveId: null,
        },
      ],
    });
    const memoryMismatch = elements.history.querySelector<HTMLElement>(
      ".agentic-session-message--assistant .agentic-notice--error",
    );
    expect(memoryMismatch?.textContent).toContain(
      "Core did not invoke the model or tools",
    );
    expect(memoryMismatch?.textContent).toContain("conversations and learned memories are preserved");
    expect(memoryMismatch?.textContent).toContain(
      "System → Settings → Profiles",
    );
    expect(memoryMismatch?.textContent).not.toContain("Memory Off");
    expect(memoryMismatch?.textContent).toContain("Memory collections");
    expect(memoryMismatch?.textContent).not.toContain("private generation pin");
    expect(memoryMismatch?.textContent).not.toContain("sha256:");
  });
});

function modelPreset(): ModelOnlyCompositionPreset {
  return {
    presetId: `preset_${"a".repeat(32)}`,
    displayName: "OpenAI inference — gpt-5.6",
    agentProviderId: "ai.branespace.core.agentic_engine.agent_run",
    agentProviderPluginId: "ai.branespace.core.agentic_engine",
    modelProviderId: "ai.branespace.provider.openai.inference",
    modelProviderPluginId: "ai.branespace.provider.openai",
    modelId: "gpt-5.6",
    revision: `rev_${"b".repeat(32)}`,
    availability: "available",
    availabilityReason: null,
  };
}

function memoryToolAuthority(): ModelOnlyRunAuthority {
  const grant = (
    kind:
      | "leaf_model"
      | "conversation_history"
      | "memory_retention"
      | "memory_embedding"
      | "image_generation"
      | "web_search",
    callerPluginId: string,
    capabilityName:
      | "model.infer"
      | "model.embed"
      | "image.generate"
      | "web.search",
    authorityScopeSchemaId:
      | "model.infer.authority_scope.v1"
      | "model.embed.authority_scope.v1"
      | "agent.run.conversation_context_egress_authority_scope.v2"
      | "image.generate.authority_scope.v1"
      | "web.search.authority_scope.v1",
  ) => ({
    kind,
    state: "active" as const,
    authorityScopeSchemaId,
    authorityScopeDigest: `sha256:${kind.charCodeAt(0).toString(16).repeat(64).slice(0, 64)}`,
    callerPluginId,
    capabilityName,
    riskClass: "high" as const,
    providerId: `ai.branespace.provider.${kind}`,
    providerPluginId: "ai.branespace.provider.openai",
    modelId: "gpt-5.6",
    providerClass: "cloud_api",
    dataEgressClass: "external_provider",
    connectionTypeId: "ai.branespace.provider.openai.connection.account",
  });
  const agentPlugin = "ai.branespace.core.agentic_engine";
  const memoryPlugin = "ai.branespace.memory";
  return {
    operation: "inspect",
    state: "active",
    reason: "all grants active",
    agentProviderId: "ai.branespace.core.agentic_engine.agent_run",
    agentProviderPluginId: agentPlugin,
    modelProviderId: "ai.branespace.provider.openai.inference",
    modelProviderPluginId: "ai.branespace.provider.openai",
    modelId: "gpt-5.6",
    providerClass: "cloud_api",
    dataEgressClass: "external_provider",
    connectionTypeId: "ai.branespace.provider.openai.connection.account",
    callerPluginId: agentPlugin,
    capabilityName: "model.infer",
    riskClass: "high",
    executionProfile: "agent.run.sequential.conversation_tools_trusted_host.v2",
    bindingDigest: `sha256:${"1".repeat(64)}`,
    requiredGrants: [
      grant("leaf_model", agentPlugin, "model.infer", "model.infer.authority_scope.v1"),
      grant(
        "conversation_history",
        agentPlugin,
        "model.infer",
        "agent.run.conversation_context_egress_authority_scope.v2",
      ),
      grant(
        "memory_retention",
        memoryPlugin,
        "model.infer",
        "model.infer.authority_scope.v1",
      ),
      grant(
        "memory_embedding",
        memoryPlugin,
        "model.embed",
        "model.embed.authority_scope.v1",
      ),
      grant(
        "image_generation",
        agentPlugin,
        "image.generate",
        "image.generate.authority_scope.v1",
      ),
      grant(
        "web_search",
        agentPlugin,
        "web.search",
        "web.search.authority_scope.v1",
      ),
    ],
    conjunctionActive: true,
    alreadyGranted: false,
    reactivated: false,
    grantFound: false,
    alreadyRevoked: false,
  };
}
