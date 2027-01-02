import { createSignal } from "solid-js";
import { render } from "solid-js/web";
import { afterEach, describe, expect, test, vi } from "vitest";
import {
  ACTIVE_GRANT_REVIEW,
  GRANT_PROFILE,
  GRANT_REVIEW,
} from "../../../test-support/functionToolGrants";
import { PRESET_ID, REVISION, UUID } from "../../../test-support/functionTools";
import {
  FunctionToolGrantMutationError,
  FunctionToolCatalogReadinessError,
  FunctionToolProfileToolsChangedError,
  type FunctionToolGrantOperations,
  type FunctionToolGrantReview,
} from "../../contracts/functionTools/functionToolGrants";
import { FunctionToolGrantPanel } from "./FunctionToolGrantPanel";
import type { RunRequestControls, RunRequestControlsSnapshot, RunRequestControlsSource } from "../../contracts/agents/runRequestControls";

const disposers: (() => void)[] = [];
afterEach(() => {
  disposers.splice(0).forEach((dispose) => dispose());
  document.body.replaceChildren();
  vi.useRealTimers();
  vi.restoreAllMocks();
});
function fixture(options: { reviewAfterSave?: boolean; reviewFailure?: Error } = {}) {
  const operations = {
    refreshFunctionToolCatalogs: vi.fn<FunctionToolGrantOperations["refreshFunctionToolCatalogs"]>().mockResolvedValue(undefined),
    listRememberedToolConsents: vi.fn().mockResolvedValue({ approvals: [], nextCursor: null }),
    revokeRememberedToolConsent: vi.fn(),
    inspectFunctionToolGrants: vi
      .fn<FunctionToolGrantOperations["inspectFunctionToolGrants"]>()
      .mockResolvedValue(GRANT_REVIEW),
    authorizeFunctionToolGrants: vi
      .fn<FunctionToolGrantOperations["authorizeFunctionToolGrants"]>()
      .mockResolvedValue({
        presetId: PRESET_ID,
        presetRevision: REVISION,
        operation: "authorize_all",
        duplicate: false,
      }),
    revokeFunctionToolGrant: vi
      .fn<FunctionToolGrantOperations["revokeFunctionToolGrant"]>()
      .mockResolvedValue({
        presetId: PRESET_ID,
        presetRevision: REVISION,
        operation: "revoke",
        duplicate: false,
      }),
  };
  if (options.reviewFailure) operations.inspectFunctionToolGrants.mockRejectedValue(options.reviewFailure);
  const [current, setOperations] = createSignal<
    FunctionToolGrantOperations | undefined
  >(operations);
  const [profile, setProfile] = createSignal(GRANT_PROFILE);
  let snapshot: RunRequestControlsSnapshot | undefined = {
    revision: 1, policyRevision: 1, selectionRevision: null, controls: { computerAllowance: 16, delegationLifetimeSeconds: 1800, responseOperators: null },
  };
  const listeners = new Set<() => void>();
  const runControls: RunRequestControlsSource = {
    getSnapshot: () => snapshot,
    refresh: vi.fn(async () => { if (!snapshot) throw new Error("Fixture settings unavailable"); return snapshot; }),
    subscribe: (listener) => { listeners.add(listener); return { dispose: () => { listeners.delete(listener); } }; },
  };
  const setRunControls = (defaults: RunRequestControls | undefined) => {
    const revision = (snapshot?.revision ?? 0) + 1;
    snapshot = defaults ? { revision, policyRevision: revision, selectionRevision: null, controls: defaults } : undefined;
    listeners.forEach((listener) => listener());
  };
  const openSettings = vi.fn();
  const reviewTools = vi.fn();
  const openConnectionTools = vi.fn();
  const busy = vi.fn();
  const host = document.createElement("div");
  document.body.append(host);
  disposers.push(
    render(
      () => (
        <FunctionToolGrantPanel
          profile={profile()}
          operations={current()}
          onBusyChange={busy}
          runControls={runControls}
          onOpenRunControls={openSettings}
          onReviewTools={reviewTools}
          onOpenConnectionTools={openConnectionTools}
          reviewAfterSave={options.reviewAfterSave}
        />
      ),
      host,
    ),
  );
  return { host, operations, setOperations, setProfile, busy, runControls, setRunControls, openSettings, reviewTools, openConnectionTools };
}
function button(host: HTMLElement, name: string) {
  const result = [...host.querySelectorAll<HTMLButtonElement>("button")].find(
    (item) =>
      (item.getAttribute("aria-label") ?? item.textContent?.trim()) === name,
  );
  if (!result) throw new Error(`Button missing: ${name}`);
  return result;
}
const reviewButton = (host: HTMLElement) => host.querySelector<HTMLButtonElement>(".function-tool-grants__review")!;
const authorizeButton = (host: HTMLElement) => host.querySelector<HTMLButtonElement>(".function-tool-grants__allow")!;
const flush = async () => {
  for (let step = 0; step < 12; step += 1) await Promise.resolve();
};

function memoryReview(version: "v4" | "v5", egress: "none" | "external_provider"): FunctionToolGrantReview {
  const base = ACTIVE_GRANT_REVIEW.requirements[0]!;
  return { ...ACTIVE_GRANT_REVIEW, requirements: [
    ...ACTIVE_GRANT_REVIEW.requirements.map(item => item.role === "conversation_context" ? {
      ...item, grantStatus: "missing" as const, grantRevision: null,
      grant: { ...item.grant, authorityScopeSchemaId: `agent.run.conversation_context_egress_authority_scope.${version}` },
    } : item),
    ...(["memory_retention", "memory_embedding"] as const).map((role, index) => ({
      ...base, role, requirementId: UUID(String(index + 8)), effectClass: role,
      destination: index ? "fixture.memory.embedding:embedding-model" : "fixture.memory.retention:retention-model",
      dataEgressClass: egress,
      grant: { ...base.grant, callerPluginId: "fixture.memory", capabilityName: index ? "model.embed" : "model.infer",
        authorityScopeSchemaId: index ? "model.embed.authority_scope.v1" : "model.infer.authority_scope.v1",
        riskClass: "high" as const },
    })),
  ] };
}

describe("Profile permission review", () => {
  test("continues a confirmed save with one exact permission review and still requires explicit Allow", async () => {
    const { host, operations } = fixture({ reviewAfterSave: true });
    await flush();
    expect(host.textContent).toContain("Profile changes saved.");
    expect(host.textContent).toContain("Your draft has not been sent.");
    expect(operations.inspectFunctionToolGrants).toHaveBeenCalledOnce();
    expect(operations.inspectFunctionToolGrants).toHaveBeenCalledWith(expect.objectContaining({
      presetId: GRANT_PROFILE.presetId, expectedRevision: GRANT_PROFILE.revision,
    }));
    expect(operations.authorizeFunctionToolGrants).not.toHaveBeenCalled();
    expect(authorizeButton(host).textContent).toBe("Allow 4 permissions");
    authorizeButton(host).click(); await flush();
    expect(operations.authorizeFunctionToolGrants).toHaveBeenCalledOnce();
  });

  test("ordinary opening does not start catalog or permission review", async () => {
    const { operations } = fixture();
    await flush();
    expect(operations.refreshFunctionToolCatalogs).not.toHaveBeenCalled();
    expect(operations.inspectFunctionToolGrants).not.toHaveBeenCalled();
    expect(operations.authorizeFunctionToolGrants).not.toHaveBeenCalled();
  });

  test("a failed post-save permission check preserves saved status and waits for explicit retry", async () => {
    const { host, operations } = fixture({ reviewAfterSave: true, reviewFailure: new Error("Unavailable") });
    await flush();
    expect(host.textContent).toContain("Profile changes saved.");
    expect(host.textContent).toContain("Permissions could not be reviewed.");
    expect(host.textContent).not.toContain("Access allowed");
    expect(operations.inspectFunctionToolGrants).toHaveBeenCalledOnce();
    expect(operations.authorizeFunctionToolGrants).not.toHaveBeenCalled();
    operations.inspectFunctionToolGrants.mockResolvedValue(GRANT_REVIEW);
    reviewButton(host).click(); await flush();
    expect(operations.inspectFunctionToolGrants).toHaveBeenCalledTimes(2);
    expect(authorizeButton(host).textContent).toBe("Allow 4 permissions");
  });

  test("post-save review does not repeat after an authority service replacement", async () => {
    const { host, operations, setOperations } = fixture({ reviewAfterSave: true });
    await flush();
    setOperations(undefined); await flush();
    setOperations(operations); await flush();
    expect(operations.inspectFunctionToolGrants).toHaveBeenCalledOnce();
    expect(host.textContent).not.toContain("Access allowed");
    expect(operations.authorizeFunctionToolGrants).not.toHaveBeenCalled();
  });

  test.each(["none", "external_provider"] as const)("v5 explicitly discloses future Memory flows with %s sharing before the single new permission", async egress => {
    const { host, operations, setProfile } = fixture();
    setProfile({ ...GRANT_PROFILE, memoryMode: "bound", memoryPluginId: "fixture.memory",
      memoryRecallProviderId: "fixture.memory.recall", memoryObserveProviderId: "fixture.memory.observe", memoryScopeId: "scope.future" });
    operations.inspectFunctionToolGrants.mockResolvedValue(memoryReview("v5", egress));
    await flush(); reviewButton(host).click(); await flush();
    const pending = host.querySelector('[aria-label="Permissions needing approval"]')!;
    expect(pending.children).toHaveLength(1);
    expect(pending.textContent).toContain("Recall from Memory scope scope.future");
    expect(pending.textContent).toContain("including memories retained after this review");
    expect(pending.textContent).toContain("Fixture local model");
    expect(pending.textContent).toContain("fixture.memory.retention:retention-model");
    expect(pending.textContent).toContain("fixture.memory.embedding:embedding-model");
    expect(pending.textContent).toContain("future recall queries");
    expect(pending.textContent).toContain("even if this Memory scope has no retained memories yet");
    const disclosure = pending.querySelector(".function-tool-grants__memory-disclosure")!;
    expect(disclosure.closest(".br-collapsible")).toBeNull();
    expect(disclosure.textContent).toContain("Each Memory flow requires a matching Profile context permission");
    expect(disclosure.textContent).toContain("Configured retention model:");
    expect(disclosure.textContent).toContain("Configured embedding model:");
    expect(disclosure.textContent).toContain("These configured model permissions alone do not authorize that future flow");
    expect(disclosure.textContent).not.toContain("Future query embedding is included");
    expect(disclosure.textContent).toContain(`Data sharing: ${egress.replaceAll("_", " ")}`);
    if (egress === "none") expect(disclosure.textContent).not.toContain("external");
    expect(button(host, "Allowed permissions (5)").getAttribute("aria-expanded")).toBe("false");
    expect(authorizeButton(host).textContent).toBe("Allow permission");
    expect(operations.authorizeFunctionToolGrants).not.toHaveBeenCalled();
    authorizeButton(host).click(); await flush();
    expect(operations.authorizeFunctionToolGrants).toHaveBeenCalledOnce();
  });

  test("historical v4 Memory review does not claim consent to future v5 recall", async () => {
    const { host, operations, setProfile } = fixture();
    setProfile({ ...GRANT_PROFILE, memoryMode: "bound", memoryPluginId: "fixture.memory",
      memoryRecallProviderId: "fixture.memory.recall", memoryObserveProviderId: "fixture.memory.observe", memoryScopeId: "scope.future" });
    operations.inspectFunctionToolGrants.mockResolvedValue(memoryReview("v4", "external_provider"));
    await flush(); reviewButton(host).click(); await flush();
    expect(authorizeButton(host).textContent).toBe("Allow permission");
    expect(host.querySelector(".function-tool-grants__memory-disclosure")).toBeNull();
    expect(operations.authorizeFunctionToolGrants).not.toHaveBeenCalled();
  });

  test("existing v4 access requires a new explicit choice when v5 Memory consent appears", async () => {
    const { host, operations, setProfile } = fixture();
    setProfile({ ...GRANT_PROFILE, memoryMode: "bound", memoryPluginId: "fixture.memory",
      memoryRecallProviderId: "fixture.memory.recall", memoryObserveProviderId: "fixture.memory.observe", memoryScopeId: "scope.future" });
    const old = memoryReview("v4", "external_provider");
    operations.inspectFunctionToolGrants.mockResolvedValue({ ...old, requirements: old.requirements.map(item => ({
      ...item, grantStatus: "active", grantRevision: 3,
    })) });
    await flush(); reviewButton(host).click(); await flush();
    expect(host.textContent).toContain("All 6 permissions are allowed");
    expect(authorizeButton(host)).toBeNull();
    operations.inspectFunctionToolGrants.mockResolvedValue(memoryReview("v5", "external_provider"));
    reviewButton(host).click(); await flush();
    expect(authorizeButton(host).textContent).toBe("Allow permission");
    expect(host.querySelector('[aria-label="Permissions needing approval"]')!.textContent).toContain("future recall queries");
    expect(operations.authorizeFunctionToolGrants).not.toHaveBeenCalled();
    authorizeButton(host).click(); await flush();
    expect(operations.authorizeFunctionToolGrants).toHaveBeenCalledOnce();
  });

  test("a known tool change clears old grants and offers explicit profile tool review", async () => {
    const { host, operations, reviewTools, setProfile } = fixture();
    reviewButton(host).click();
    await flush();
    expect(authorizeButton(host)).not.toBeNull();
    operations.inspectFunctionToolGrants.mockRejectedValueOnce(new FunctionToolProfileToolsChangedError());
    reviewButton(host).click();
    await flush();
    expect(host.textContent).toContain("Tools or their model provider changed. Review and save this profile’s tools before continuing.");
    expect(authorizeButton(host)).toBeNull();
    expect(reviewTools).not.toHaveBeenCalled();
    expect(button(host, "Review profile tools").closest(".function-tool-grants__actions")).not.toBeNull();
    expect(button(host, "Review profile tools").dataset.variant).toBe("primary");
    expect(reviewButton(host).dataset.variant).toBe("quiet");
    button(host, "Review profile tools").click();
    expect(reviewTools).toHaveBeenCalledOnce();
    expect(operations.authorizeFunctionToolGrants).not.toHaveBeenCalled();
    expect(operations.revokeFunctionToolGrant).not.toHaveBeenCalled();
    setProfile({ ...GRANT_PROFILE, revision: `rev_${"e".repeat(32)}` });
    expect(host.textContent).not.toContain("Tools or their model provider changed.");
    expect(host.textContent).not.toContain("Review profile tools");
  });

  test("unknown or lookalike failures do not claim that tool definitions changed", async () => {
    const { host, operations, reviewTools } = fixture();
    operations.inspectFunctionToolGrants.mockRejectedValueOnce(new Error("Tools or their model provider changed. Review and save this profile’s tools before continuing."));
    reviewButton(host).click();
    await flush();
    expect(host.textContent).toContain("Permissions could not be reviewed");
    expect(host.textContent).not.toContain("Review profile tools");
    expect(reviewTools).not.toHaveBeenCalled();
    expect(operations.authorizeFunctionToolGrants).not.toHaveBeenCalled();
  });

  test("a transient retry failure does not hide an already known tools recovery action", async () => {
    const { host, operations } = fixture();
    operations.inspectFunctionToolGrants.mockRejectedValueOnce(new FunctionToolProfileToolsChangedError());
    reviewButton(host).click();
    await flush();
    operations.inspectFunctionToolGrants.mockRejectedValueOnce(new Error("offline"));
    reviewButton(host).click();
    await flush();
    expect(button(host, "Review profile tools").disabled).toBe(false);
    expect(authorizeButton(host)).toBeNull();
    reviewButton(host).click();
    await flush();
    expect(host.textContent).not.toContain("Review profile tools");
    expect(authorizeButton(host)).not.toBeNull();
  });

  test("a tool change during Allow preflight never dispatches authorization", async () => {
    const { host, operations } = fixture();
    reviewButton(host).click();
    await flush();
    operations.inspectFunctionToolGrants.mockRejectedValueOnce(new FunctionToolProfileToolsChangedError());
    authorizeButton(host).click();
    await flush();
    expect(host.textContent).toContain("Tools or their model provider changed.");
    expect(button(host, "Review profile tools").disabled).toBe(false);
    expect(operations.authorizeFunctionToolGrants).not.toHaveBeenCalled();
    expect(authorizeButton(host)).toBeNull();
  });

  test("puts the one missing permission first and keeps eleven allowed permissions and remembered approvals collapsed", async () => {
    const { host, operations, setProfile, openSettings } = fixture();
    const profile = { ...GRANT_PROFILE, functionToolBindings: Array.from({ length: 5 }, (_, index) => ({
      ...GRANT_PROFILE.functionToolBindings[0]!, bindingId: UUID(String(index + 1)), ordinal: index + 1, publicName: `Tool ${index + 1}`,
    })) };
    setProfile(profile);
    operations.inspectFunctionToolGrants.mockResolvedValue({ ...ACTIVE_GRANT_REVIEW, requirements: [
      ACTIVE_GRANT_REVIEW.requirements[0]!, GRANT_REVIEW.requirements[1]!,
      ...profile.functionToolBindings.flatMap((tool, index) => ACTIVE_GRANT_REVIEW.requirements.slice(2).map((item, offset) => ({
        ...item, toolBindingId: tool.bindingId, requirementId: UUID((index * 2 + offset + 3).toString(16)),
      }))),
    ] });
    expect(host.querySelectorAll("input[type=number]")).toHaveLength(0);
    expect(host.textContent).toContain("Computer authority limits: 16 computer actions · delegation expires after 30 minutes.");
    button(host, "Run controls").click();
    expect(openSettings).toHaveBeenCalledOnce();
    expect(operations.inspectFunctionToolGrants).not.toHaveBeenCalled();
    reviewButton(host).click();
    await flush();
    const pending = host.querySelector('[aria-label="Permissions needing approval"]')!;
    expect(pending.children).toHaveLength(1);
    expect(pending.textContent).toContain("Share conversation context");
    expect(pending.textContent).toContain("Send prior requests (including failed or cancelled turns), completed replies, and selected artifacts to the saved model.");
    expect(pending.textContent).not.toContain("context with the selected model and tools");
    const allowed = button(host, "Allowed permissions (11)").closest(".br-collapsible")!;
    expect(allowed).toBeDefined();
    expect(button(host, "Allowed permissions (11)").getAttribute("aria-expanded")).toBe("false");
    expect(pending.compareDocumentPosition(allowed) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    expect(button(host, "Remembered approvals").getAttribute("aria-expanded")).toBe("false");
    const detailTriggers = [...host.querySelectorAll<HTMLButtonElement>(".function-tool-grants__requirements button[aria-expanded]")];
    expect(detailTriggers).toHaveLength(12);
    expect(detailTriggers.every((item) => item.getAttribute("aria-expanded") === "false")).toBe(true);
    expect(authorizeButton(host).textContent).toBe("Allow permission");
    expect(authorizeButton(host).disabled).toBe(false);
    expect(reviewButton(host).textContent).toBe("Refresh status");
    expect(host.textContent).not.toContain("captured");
    expect(operations.authorizeFunctionToolGrants).not.toHaveBeenCalled();
    button(host, "Allowed permissions (11)").click();
    expect(button(host, "Allowed permissions (11)").getAttribute("aria-expanded")).toBe("true");
    expect(allowed.querySelectorAll('button[aria-label^="Revoke "]')).toHaveLength(11);
  });

  test("an unavailable saved snapshot can be reloaded without editing duplicate limit inputs", async () => {
    const { host, operations, runControls, setRunControls } = fixture();
    setRunControls(undefined);
    expect(host.textContent).toContain("Saved Run controls are unavailable");
    expect(host.querySelectorAll("input[type=number]")).toHaveLength(0);
    expect(reviewButton(host).disabled).toBe(false);
    vi.mocked(runControls.refresh).mockImplementationOnce(async () => {
      setRunControls({ computerAllowance: 6, delegationLifetimeSeconds: 120, responseOperators: null });
      return runControls.getSnapshot()!;
    });
    operations.inspectFunctionToolGrants.mockResolvedValue({ ...GRANT_REVIEW, computerAllowance: 6, delegationLifetimeSeconds: 120 });
    reviewButton(host).click();
    await flush();
    expect(host.textContent).toContain("Computer authority limits: 6 computer actions · delegation expires after 2 minutes.");
    expect(host.textContent).not.toContain("Saved Run controls are unavailable");
    expect(authorizeButton(host).textContent).toBe("Allow 4 permissions");
    expect(operations.authorizeFunctionToolGrants).not.toHaveBeenCalled();
  });

  test("explicit review refreshes tools first and gives the resulting permission review its own lifetime", async () => {
    vi.useFakeTimers();
    const { host, operations } = fixture();
    let finish!: () => void;
    operations.refreshFunctionToolCatalogs.mockReturnValueOnce(new Promise<void>((resolve) => { finish = resolve; }));
    expect(operations.refreshFunctionToolCatalogs).not.toHaveBeenCalled();
    reviewButton(host).click();
    expect(host.textContent).toContain("Checking settings…");
    await flush();
    expect(host.textContent).toContain("Checking tools…");
    expect(operations.inspectFunctionToolGrants).not.toHaveBeenCalled();
    await vi.advanceTimersByTimeAsync(65_000);
    finish();
    await flush();
    expect(operations.inspectFunctionToolGrants).toHaveBeenCalledOnce();
    expect(authorizeButton(host).disabled).toBe(false);
    await vi.advanceTimersByTimeAsync(55_000);
    expect(authorizeButton(host).disabled).toBe(false);
    await vi.advanceTimersByTimeAsync(5_000);
    expect(authorizeButton(host).disabled).toBe(false);
    expect(host.textContent).toContain("Permissions will be checked again when you allow them");
    expect(operations.refreshFunctionToolCatalogs).toHaveBeenCalledOnce();
    expect(operations.authorizeFunctionToolGrants).not.toHaveBeenCalled();
  });

  test.each([
    ["authorization_required", "Catalog access is required"],
    ["client_selection_required", "Open its Tools setup and confirm the connection method"],
    ["oauth_reauthorization_required", "Open its Tools setup and sign in again"],
    ["catalog_caller_unavailable", "Core Remote Tool Catalog Caller plugin. Open System → Settings → Plugins"],
  ] as const)("catalog refresh failure %s shows its bounded recovery and never grants or begins permission inspection", async (state, message) => {
    const { host, operations } = fixture();
    operations.refreshFunctionToolCatalogs.mockRejectedValueOnce(new FunctionToolCatalogReadinessError(state));
    reviewButton(host).click();
    await flush();
    expect(host.textContent).toContain(message);
    expect(operations.inspectFunctionToolGrants).not.toHaveBeenCalled();
    expect(operations.authorizeFunctionToolGrants).not.toHaveBeenCalled();
    expect(reviewButton(host).disabled).toBe(false);
  });

  test("changing limits cancels catalog preparation without starting a replacement discovery", async () => {
    const { host, operations, setRunControls } = fixture();
    let finish!: () => void;
    operations.refreshFunctionToolCatalogs.mockReturnValueOnce(new Promise<void>((resolve) => { finish = resolve; }));
    reviewButton(host).click();
    await flush();
    setRunControls({ computerAllowance: 4, delegationLifetimeSeconds: 1800, responseOperators: null });
    expect(operations.refreshFunctionToolCatalogs.mock.calls[0]![0].signal?.aborted).toBe(true);
    finish();
    await flush();
    expect(operations.inspectFunctionToolGrants).not.toHaveBeenCalled();
    expect(operations.refreshFunctionToolCatalogs).toHaveBeenCalledOnce();
  });
  test("waits for a slow shared review without the old eight-second abort", async () => {
    vi.useFakeTimers();
    const { host, operations } = fixture();
    let finish!: (review: FunctionToolGrantReview) => void;
    operations.inspectFunctionToolGrants.mockReturnValueOnce(new Promise((resolve) => { finish = resolve; }));
    reviewButton(host).click();
    await vi.advanceTimersByTimeAsync(25_000);
    expect(operations.inspectFunctionToolGrants.mock.calls[0]![0].signal?.aborted).toBe(false);
    expect(host.textContent).toContain("Checking permissions…");
    expect(host.textContent).not.toContain("Permissions could not be reviewed");
    finish(GRANT_REVIEW);
    await flush();
    expect(authorizeButton(host).disabled).toBe(false);
    expect(operations.authorizeFunctionToolGrants).not.toHaveBeenCalled();
  });

  test.each(["profile permissions", "remembered approval"])("keeps the dialog busy until both permission changes settle when %s finishes first", async (first) => {
    const { host, operations, busy } = fixture();
    const consent = {
      consentId: UUID("7"), profileId: PRESET_ID, conversationId: null,
      revision: 1, state: "active" as const, scope: "profile" as const,
      toolName: "Remembered lookup", sourceId: UUID("8"),
    };
    operations.listRememberedToolConsents.mockResolvedValue({ approvals: [consent], nextCursor: null });
    let finishPermissions!: () => void;
    let finishConsent!: () => void;
    operations.authorizeFunctionToolGrants.mockReturnValueOnce(new Promise((resolve) => {
      finishPermissions = () => resolve({ presetId: PRESET_ID, presetRevision: REVISION, operation: "authorize_all", duplicate: false });
    }));
    operations.revokeRememberedToolConsent.mockReturnValueOnce(new Promise((resolve) => {
      finishConsent = () => resolve({ ...consent, revision: 2, state: "revoked" });
    }));
    button(host, "Refresh remembered approvals").click();
    reviewButton(host).click();
    await flush();
    button(host, "Revoke Remembered lookup").click();
    authorizeButton(host).click();
    await flush();
    expect(operations.authorizeFunctionToolGrants).toHaveBeenCalledOnce();
    expect(operations.revokeRememberedToolConsent).toHaveBeenCalledOnce();
    expect(authorizeButton(host).textContent).toBe("Allowing permissions…");
    expect(busy).toHaveBeenLastCalledWith(true);
    const finishFirst = first === "profile permissions" ? finishPermissions : finishConsent;
    const finishLast = first === "profile permissions" ? finishConsent : finishPermissions;
    finishFirst();
    await flush();
    expect(busy).toHaveBeenLastCalledWith(true);
    expect(host.querySelector('[aria-label="Profile permissions"]')?.getAttribute("aria-busy")).toBe("true");
    finishLast();
    await flush();
    expect(busy).toHaveBeenLastCalledWith(false);
    expect(host.querySelector('[aria-label="Profile permissions"]')?.getAttribute("aria-busy")).toBe("false");
  });

  test("discloses the exact authenticated destination before authorizing its permissions", async () => {
    const { host, operations } = fixture();
    operations.inspectFunctionToolGrants.mockResolvedValue({
      ...GRANT_REVIEW,
      requirements: GRANT_REVIEW.requirements.map((item) => ({
        ...item,
        authenticationClass:
          item.toolBindingId === null ? null : "static_bearer",
      })),
    });
    reviewButton(host).click();
    await flush();
    expect(host.textContent).toContain("https://mcp.example/tools");
    expect(host.textContent).toContain(
      "receive your sign-in credential",
    );
    expect(host.textContent).toContain(
      "do not guarantee credential confidentiality",
    );
    expect(host.textContent).toContain("may contain prompt injection");
    expect(host.textContent).toContain("this Profile's selected model");
    const disclosure = host.querySelector(".function-tool-grants__disclosure")!;
    expect(disclosure.closest(".br-collapsible__content")).toBeNull();
    expect(host.querySelectorAll(".function-tool-grants__disclosure")).toHaveLength(1);
    expect(disclosure.textContent).toContain("Trust them to keep it private; response checks cannot guarantee this");
    expect(disclosure.textContent).toContain("Tool descriptions may appear here and, with results, go to the selected model");
    const destinations = [...host.querySelectorAll('[aria-label="Permissions needing approval"] > li')];
    expect(destinations.filter((item) => item.textContent?.includes("Uses the connection’s sign-in credential")).map((item) => item.querySelector(".function-tool-grants__destination")!.textContent))
      .toEqual(["Destination: https://mcp.example/tools", "Destination: https://mcp.example/tools"]);
    const tool = GRANT_REVIEW.requirements[3]!;
    const details = button(host, `Details for ${GRANT_PROFILE.functionToolBindings[0]!.publicName} · Tool invocation at ${tool.destination}`);
    const row = details.closest("li")!;
    expect(row.querySelector(".function-tool-grants__destination")!.closest(".br-collapsible__content")).toBeNull();
    expect(row.querySelector(".br-badge")!.textContent).toBe("critical risk");
    details.click();
    expect(details.getAttribute("aria-expanded")).toBe("true");
    const facts = row.querySelector('table[aria-label="Permission details"]')!;
    expect(facts.closest("[data-closed]")).toBeNull();
    expect([...facts.querySelectorAll("td")].map(cell => cell.textContent)).toEqual([
      "external provider", "unclassified external", tool.grant.callerPluginId, tool.grant.capabilityName, tool.grant.authorityScopeSchemaId, tool.grant.authorityScopeDigest,
    ]);
    expect(row.parentElement!.querySelectorAll('button[aria-expanded="true"]')).toHaveLength(1);
    expect(operations.revokeFunctionToolGrant).not.toHaveBeenCalled();
    expect(operations.authorizeFunctionToolGrants).not.toHaveBeenCalled();
    authorizeButton(host).click();
    await flush();
    expect(operations.authorizeFunctionToolGrants).toHaveBeenCalledTimes(1);
  });

  test("reviews explicitly and submits a fresh snapshot only after its unchanged permission target is checked", async () => {
    const { host, operations, busy } = fixture();
    expect(operations.inspectFunctionToolGrants).not.toHaveBeenCalled();
    reviewButton(host).click();
    await flush();
    expect(operations.inspectFunctionToolGrants).toHaveBeenCalledWith(
      expect.objectContaining({
        presetId: PRESET_ID,
        expectedRevision: REVISION,
        computerAllowance: 16,
        delegationLifetimeSeconds: 1800,
      }),
    );
    expect(host.textContent).toContain("Share conversation context");
    expect(host.textContent).toContain("context permission survives ordinary");
    expect(host.textContent).toContain("computer actions require their own permissions");
    expect(host.textContent).toContain("https://mcp.example/tools");

    expect(host.textContent).toContain("critical risk");
    expect(host.textContent).toContain(
      "Tool calls still use your explicit operation or remembered approval choices.",
    );
    const refreshed = { ...GRANT_REVIEW, grantRequirementsSnapshotId: UUID("f") };
    let finishReview!: (review: FunctionToolGrantReview) => void;
    operations.inspectFunctionToolGrants.mockReturnValueOnce(new Promise((resolve) => { finishReview = resolve; }));
    authorizeButton(host).click();
    expect(busy).toHaveBeenLastCalledWith(true);
    expect(authorizeButton(host).disabled).toBe(true);
    await flush();
    expect(operations.refreshFunctionToolCatalogs).toHaveBeenCalledTimes(2);
    expect(operations.inspectFunctionToolGrants).toHaveBeenCalledTimes(2);
    expect(operations.authorizeFunctionToolGrants).not.toHaveBeenCalled();
    expect(authorizeButton(host).textContent).toBe("Checking permissions…");
    finishReview(refreshed);
    await flush();
    expect(operations.authorizeFunctionToolGrants).toHaveBeenCalledOnce();
    const sent = operations.authorizeFunctionToolGrants.mock.calls[0]![0];
    expect(Object.keys(sent).sort()).toEqual([
      "expectedPresetRevision",
      "idempotencyKey",
      "presetId",
      "signal",
      "snapshotId",
    ]);
    expect(sent).toMatchObject({
      presetId: PRESET_ID,
      expectedPresetRevision: REVISION,
      snapshotId: refreshed.grantRequirementsSnapshotId,
    });
    expect(host.textContent).toContain("Permissions allowed");
    expect(host.textContent).not.toContain("Review what this profile needs");
    expect(authorizeButton(host)).toBeNull();
    expect(busy).toHaveBeenLastCalledWith(false);
    expect(operations.inspectFunctionToolGrants).toHaveBeenCalledTimes(2);
    expect(operations.revokeFunctionToolGrant).not.toHaveBeenCalled();
  });

  test("keeps historical permissions pending until each is explicitly revoked and reviewed", async () => {
    const { host, operations } = fixture();
    const restored = (revoked: number): FunctionToolGrantReview => ({
      ...GRANT_REVIEW,
      requirements: GRANT_REVIEW.requirements.map((item, index) => index < 2 ? {
        ...item, grantStatus: index < revoked ? "revoked" : "historical",
        grantRevision: 41 + index + Number(index < revoked),
      } : item),
    });
    for (const [index, label] of ["Use the selected model", "Share conversation context"].entries()) {
      operations.inspectFunctionToolGrants.mockResolvedValueOnce(restored(index));
      reviewButton(host).click();
      await flush();
      expect(host.textContent).toContain("4 permissions need your approval");
      expect(host.textContent).toContain("This permission no longer grants access.");
      expect(authorizeButton(host)).toBeNull();
      button(host, `Revoke ${label} for all exact grant dependents`).click();
      await flush();
      expect(operations.revokeFunctionToolGrant).toHaveBeenLastCalledWith(expect.objectContaining({
        requirementId: GRANT_REVIEW.requirements[index]!.requirementId, expectedGrantRevision: 41 + index,
      }));
    }
    operations.inspectFunctionToolGrants.mockResolvedValueOnce(restored(2));
    reviewButton(host).click();
    await flush();
    expect(operations.revokeFunctionToolGrant).toHaveBeenCalledTimes(2);
    expect(operations.authorizeFunctionToolGrants).not.toHaveBeenCalled();
    expect(authorizeButton(host).disabled).toBe(false);
  });

  test("a fresh historical requirement replaces the Allow action before dispatch", async () => {
    const { host, operations } = fixture();
    reviewButton(host).click();
    await flush();
    operations.inspectFunctionToolGrants.mockResolvedValueOnce({
      ...GRANT_REVIEW,
      requirements: GRANT_REVIEW.requirements.map((item, index) => index ? item : {
        ...item, grantStatus: "historical", grantRevision: 41,
      }),
    });
    authorizeButton(host).click();
    await flush();
    expect(authorizeButton(host)).toBeNull();
    expect(host.textContent).not.toContain("choose Allow again");
    expect(host.textContent).toContain("This permission no longer grants access.");
    expect(operations.authorizeFunctionToolGrants).not.toHaveBeenCalled();
  });

  test("explains an expired historical review before revocation", async () => {
    vi.useFakeTimers();
    const { host, operations } = fixture();
    operations.inspectFunctionToolGrants.mockResolvedValue({
      ...GRANT_REVIEW,
      requirements: GRANT_REVIEW.requirements.map((item, index) => ({
        ...item, grantStatus: "historical", grantRevision: 41 + index,
      })),
    });
    reviewButton(host).click();
    await flush();
    await vi.advanceTimersByTimeAsync(61_000);
    const revoke = () => button(host, "Revoke Use the selected model for all exact grant dependents");
    expect(revoke().disabled).toBe(true);
    expect(host.textContent).toContain("This review expired");
    expect(authorizeButton(host)).toBeNull();
    reviewButton(host).click();
    await flush();
    expect(revoke().disabled).toBe(false);
    expect(operations.revokeFunctionToolGrant).not.toHaveBeenCalled();
    expect(operations.authorizeFunctionToolGrants).not.toHaveBeenCalled();
  });

  test("revokes the selected shared grant with its observed revision", async () => {
    const { host, operations } = fixture();
    operations.inspectFunctionToolGrants.mockResolvedValue(ACTIVE_GRANT_REVIEW);
    reviewButton(host).click();
    await flush();
    expect(authorizeButton(host)).toBeNull();
    const allowed = host.querySelector(".function-tool-grants__secondary > button") as HTMLButtonElement;
    expect(allowed.getAttribute("aria-expanded")).toBe("false");
    allowed.click();
    button(
      host,
      "Revoke Remote lookup · Tool invocation for all exact grant dependents",
    ).click();
    await flush();
    expect(operations.revokeFunctionToolGrant).toHaveBeenCalledWith(
      expect.objectContaining({
        presetId: PRESET_ID,
        expectedPresetRevision: REVISION,
        requirementId: UUID("4"),
        expectedGrantRevision: 3,
      }),
    );
    expect(host.textContent).toContain(
      "Permission revoked for every consumer of this exact grant",
    );
    expect(operations.authorizeFunctionToolGrants).not.toHaveBeenCalled();
  });

  test("refreshes an expired review when Allow is clicked even if a suspended page missed its timer", async () => {
    vi.useFakeTimers();
    const { host, operations } = fixture();
    reviewButton(host).click();
    await flush();
    vi.setSystemTime(Date.now() + 61_000);
    expect(authorizeButton(host).disabled).toBe(false);
    authorizeButton(host).click();
    expect(operations.authorizeFunctionToolGrants).not.toHaveBeenCalled();
    await flush();
    expect(operations.inspectFunctionToolGrants).toHaveBeenCalledTimes(2);
    expect(operations.authorizeFunctionToolGrants).toHaveBeenCalledOnce();
    expect(host.textContent).toContain("Permissions allowed");
  });

  test("changed permissions stay displayed with an enabled Allow button for a renewed explicit choice", async () => {
    vi.useFakeTimers();
    const { host, operations } = fixture();
    reviewButton(host).click();
    await flush();
    await vi.advanceTimersByTimeAsync(61_000);
    operations.inspectFunctionToolGrants.mockResolvedValue({ ...GRANT_REVIEW,
      requirements: GRANT_REVIEW.requirements.map((item) => item.role === "conversation_context"
        ? { ...item, grant: { ...item.grant, authorityScopeDigest: `sha256:${"f".repeat(64)}` } } : item),
    });
    authorizeButton(host).click();
    await flush();
    expect(operations.authorizeFunctionToolGrants).not.toHaveBeenCalled();
    expect(host.textContent).toContain("The permissions or saved Run controls changed");
    expect(authorizeButton(host).textContent).toBe("Allow 4 permissions");
    expect(authorizeButton(host).disabled).toBe(false);
    authorizeButton(host).click();
    await flush();
    expect(operations.authorizeFunctionToolGrants).toHaveBeenCalledOnce();
  });

  test("invalidates a pending read on policy or Profile changes and ignores late completion", async () => {
    const { host, operations, setProfile, setRunControls } = fixture();
    let finish!: (value: FunctionToolGrantReview) => void;
    operations.inspectFunctionToolGrants.mockReturnValueOnce(
      new Promise((resolve) => {
        finish = resolve;
      }),
    );
    reviewButton(host).click();
    await flush();
    const signal =
      operations.inspectFunctionToolGrants.mock.calls[0]![0].signal;
    setRunControls({ computerAllowance: 4, delegationLifetimeSeconds: 1800, responseOperators: null });
    expect(signal?.aborted).toBe(true);
    finish(GRANT_REVIEW);
    await flush();
    expect(authorizeButton(host)).toBeNull();
    operations.inspectFunctionToolGrants.mockResolvedValue({
      ...GRANT_REVIEW,
      computerAllowance: 4,
    });
    reviewButton(host).click();
    await flush();
    expect(authorizeButton(host).disabled).toBe(false);
    setProfile({ ...GRANT_PROFILE, revision: `rev_${"f".repeat(32)}` });
    expect(authorizeButton(host)).toBeNull();
    expect(operations.authorizeFunctionToolGrants).not.toHaveBeenCalled();
  });

  test("keeps a lost command uncertain until an explicit current read, without retrying", async () => {
    const { host, operations } = fixture();
    operations.authorizeFunctionToolGrants.mockRejectedValueOnce(
      new FunctionToolGrantMutationError("outcome_unknown"),
    );
    reviewButton(host).click();
    await flush();
    authorizeButton(host).click();
    await flush();
    expect(host.textContent).toContain(
      "The permission change could not be confirmed",
    );
    expect(authorizeButton(host)).toBeNull();
    expect(operations.authorizeFunctionToolGrants).toHaveBeenCalledOnce();
    expect(operations.inspectFunctionToolGrants).toHaveBeenCalledTimes(2);
    operations.inspectFunctionToolGrants.mockResolvedValueOnce(
      ACTIVE_GRANT_REVIEW,
    );
    reviewButton(host).click();
    await flush();
    expect(host.textContent).not.toContain(
      "The permission change could not be confirmed",
    );
    expect(authorizeButton(host)).toBeNull();
    expect(operations.authorizeFunctionToolGrants).toHaveBeenCalledOnce();
    expect(operations.inspectFunctionToolGrants).toHaveBeenCalledTimes(3);
  });

  test("preserves uncertainty if authority disappears during a command", async () => {
    const { host, operations, setOperations, busy } = fixture();
    let finish!: () => void;
    operations.authorizeFunctionToolGrants.mockImplementationOnce(
      () =>
        new Promise((resolve) => {
          finish = () =>
            resolve({
              presetId: PRESET_ID,
              presetRevision: REVISION,
              operation: "authorize_all",
              duplicate: false,
            });
        }),
    );
    reviewButton(host).click();
    await flush();
    authorizeButton(host).click();
    await flush();
    const signal =
      operations.authorizeFunctionToolGrants.mock.calls[0]![0].signal;
    setOperations(undefined);
    expect(signal?.aborted).toBe(true);
    expect(busy).toHaveBeenLastCalledWith(false);
    finish();
    await flush();
    expect(host.textContent).toContain(
      "The permission change could not be confirmed",
    );
    expect(host.textContent).not.toContain("Permissions allowed");
    expect(reviewButton(host).disabled).toBe(true);
  });

  test("reloads saved limits and refuses invalid values or a mismatched tool review", async () => {
    const { host, operations, setRunControls } = fixture();
    expect(host.querySelectorAll("input[type=number]")).toHaveLength(0);
    setRunControls({ computerAllowance: 1.5, delegationLifetimeSeconds: 1800, responseOperators: null });
    expect(reviewButton(host).disabled).toBe(false);
    reviewButton(host).click();
    await flush();
    expect(host.textContent).toContain("Saved Run controls are unavailable");
    expect(operations.inspectFunctionToolGrants).not.toHaveBeenCalled();
    expect(operations.refreshFunctionToolCatalogs).not.toHaveBeenCalled();
    setRunControls({ computerAllowance: 16, delegationLifetimeSeconds: Number.MAX_SAFE_INTEGER + 1, responseOperators: null });
    reviewButton(host).click();
    await flush();
    expect(operations.inspectFunctionToolGrants).not.toHaveBeenCalled();
    setRunControls({ computerAllowance: 16, delegationLifetimeSeconds: 1800, responseOperators: null });
    operations.inspectFunctionToolGrants.mockResolvedValueOnce({
      ...GRANT_REVIEW, requirements: GRANT_REVIEW.requirements.slice(0, 2),
    });
    reviewButton(host).click();
    await flush();
    expect(host.textContent).toContain("Permissions could not be reviewed");
    expect(authorizeButton(host)).toBeNull();
  });
});


test.each(["authorization_required", "catalog_caller_unavailable"] as const)("catalog setup recovery %s retains only the current error target", async (state) => {
  const { host, operations, setProfile, openConnectionTools } = fixture();
  const target = { sourceId: "exact-source", connectionId: "exact-connection" };
  operations.refreshFunctionToolCatalogs.mockRejectedValueOnce(new FunctionToolCatalogReadinessError(state, undefined, target));
  reviewButton(host).click();
  await flush();
  if (state === "catalog_caller_unavailable") {
    expect(host.textContent).not.toContain("Open connection setup");
  } else {
    button(host, "Open connection setup").click();
    expect(openConnectionTools).toHaveBeenCalledExactlyOnceWith(target);
    expect(operations.refreshFunctionToolCatalogs).toHaveBeenCalledOnce();
    setProfile({ ...GRANT_PROFILE, revision: "rev_" + "b".repeat(32) });
    expect(host.textContent).not.toContain("Open connection setup");
  }
  expect(operations.inspectFunctionToolGrants).not.toHaveBeenCalled();
  expect(operations.authorizeFunctionToolGrants).not.toHaveBeenCalled();
});
