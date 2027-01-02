import { expect, test, vi } from "vitest";
import { deferred, queryButton, waitFor, waitForElement } from "../interactionFixtures/browser.test.fixture";
import { runControlsFixture, toolAuthority, toolSequentialCatalog } from "../interactionFixtures/profiles.test.fixture";
import { emptySession, emptySessionFor } from "../interactionFixtures/sessions.test.fixture";
import { createWorkspaceFixture, moduleContext, testHostOperations, testSessionOperations, viewContext } from "../interactionFixtures/workspace.test.fixture";
import { AGENTIC_WORKSPACE_CONTRIBUTION_ID } from "../workspace/descriptor";
import { createAgenticModule } from "../workspace/module";

const { disposers, renderAgentic } = createWorkspaceFixture();

test.each([
  "grant", "revoke", "lost reply", "closed origin",
  "unconfirmed grant", "unconfirmed revoke", "late revoke",
])("rechecks a sibling Agent composer after %s", async outcome => {
  vi.stubGlobal("scrollTo", vi.fn());
  const first = emptySession();
  const second = emptySessionFor("3bbbbbbb-0000-4000-8000-000000000003");
  const states: Parameters<typeof toolAuthority>[2] = {
    leaf_model: "active", conversation_history: "active", memory_retention: "active",
    memory_embedding: "active", image_generation: "active", web_search: "active",
  };
  const granting = outcome === "grant" || outcome === "unconfirmed grant";
  const pendingReview = outcome.startsWith("unconfirmed") || outcome === "late revoke";
  let revoked = granting;
  let reviewing = false;
  const pending = deferred<void>();
  const operations = (session: typeof first) => testSessionOperations(session, {
    listSequentialCompositionPresets: async () => toolSequentialCatalog(),
    inspectModelOnlyRunAuthority: vi.fn(async ({ selection }) => {
      if (pendingReview && session === second && reviewing) {
        await pending.promise;
        if (outcome === "late revoke") revoked = true;
      }
      return toolAuthority("inspect", selection.executionProfile, revoked ? { ...states, memory_embedding: "revoked" } : states);
    }),
    grantModelOnlyRunAuthority: vi.fn(async ({ selection }) => {
      revoked = false;
      reviewing = pendingReview;
      if (pendingReview) throw new Error("Unconfirmed");
      return toolAuthority("grant", selection.executionProfile, states);
    }),
    revokeModelOnlyRunAuthority: vi.fn(async ({ selection, grantKind }) => {
      expect(grantKind).toBe("memory_embedding");
      if (outcome === "closed origin") await pending.promise;
      revoked = outcome !== "late revoke";
      reviewing = pendingReview;
      if (outcome === "lost reply" || pendingReview) throw new Error("Unconfirmed");
      return toolAuthority("revoke", selection.executionProfile, { ...states, memory_embedding: "revoked" });
    }),
  });
  const a = operations(first);
  const b = operations(second);
  const commands = testHostOperations([first.summary, second.summary], new Map([["a", a], ["b", b]]));
  const runtime = await createAgenticModule({
    commands, runtime: { listProviders: vi.fn() },
    runControls: runControlsFixture({ computerAllowance: 1, delegationLifetimeSeconds: 120, responseOperators: null }).source,
  }).activate(moduleContext());
  disposers.push(runtime);
  async function mount(viewId: string, session: typeof first) {
    const context = viewContext({ schemaVersion: 1, sessionId: session.summary.sessionId }, viewId);
    const controller = await runtime.createView(AGENTIC_WORKSPACE_CONTRIBUTION_ID, context);
    disposers.push(controller);
    const host = document.createElement("div");
    document.body.append(host);
    const mounted = await controller.mount(host, context);
    if (mounted) disposers.push(mounted);
    await controller.activate?.();
    await waitFor(() => host.querySelector<HTMLElement>(".agentic-profile-loading")?.hidden === true);
    const draft = host.querySelector<HTMLTextAreaElement>("textarea")!;
    draft.value = "Draft " + viewId;
    draft.dispatchEvent(new Event("input", { bubbles: true }));
    await waitFor(() => queryButton(host, "Send")?.disabled === granting);
    return { controller, host, draft };
  }
  const earlier = await mount("a", first);
  await earlier.controller.deactivate?.();
  const current = await mount("b", second);
  if (granting) {
    current.host.querySelector<HTMLButtonElement>(".agentic-authority-actions button:first-child")!.click();
  } else {
    current.host.querySelector<HTMLButtonElement>(".agentic-authority-management-action")!.click();
    (await waitForElement<HTMLButtonElement>(document.body, '[data-authority-grant-kind="memory_embedding"]')).click();
  }
  if (pendingReview) {
    await waitFor(() => current.host.textContent?.includes("Reconciling current state from Core"));
    expect(b.inspectModelOnlyRunAuthority).toHaveBeenCalledTimes(2);
    expect(a.inspectModelOnlyRunAuthority).toHaveBeenCalledOnce();
    await current.controller.deactivate?.();
    await earlier.controller.activate?.();
    try {
      await waitFor(() => vi.mocked(a.inspectModelOnlyRunAuthority).mock.calls.length === 2);
      await waitFor(() => queryButton(earlier.host, "Send")?.disabled === revoked);
    } finally {
      pending.resolve();
    }
    await waitFor(() => current.host.textContent?.includes("current state was reconciled"));
  } else if (outcome === "closed origin") {
    await current.controller.dispose();
    await earlier.controller.activate?.();
    pending.resolve();
  } else {
    if (!granting) await waitFor(() => current.host.textContent?.includes("Memory embedding is revoked"));
    await waitFor(() => queryButton(current.host, "Send")?.disabled === !granting);
    expect(a.inspectModelOnlyRunAuthority).toHaveBeenCalledOnce();
    await current.controller.deactivate?.();
    await earlier.controller.activate?.();
  }
  await waitFor(() => queryButton(earlier.host, "Send")?.disabled === !granting);
  if (!granting) await waitFor(() => earlier.host.textContent?.includes("Memory embedding is revoked"));
  await earlier.controller.deactivate?.();
  await earlier.controller.activate?.();
  expect(a.inspectModelOnlyRunAuthority).toHaveBeenCalledTimes(pendingReview ? 3 : 2);
  expect(a.listProviderAccountModels).toHaveBeenCalledOnce();
  expect(b.inspectModelOnlyRunAuthority).toHaveBeenCalledTimes(outcome === "lost reply" || pendingReview ? 2 : 1);
  expect(b.revokeModelOnlyRunAuthority).toHaveBeenCalledTimes(granting ? 0 : 1);
  expect(b.grantModelOnlyRunAuthority).toHaveBeenCalledTimes(granting ? 1 : 0);
  expect(a.revokeModelOnlyRunAuthority).not.toHaveBeenCalled();
  expect(a.grantModelOnlyRunAuthority).not.toHaveBeenCalled();
  expect(earlier.draft.value).toBe("Draft a");
  expect(current.draft.value).toBe("Draft b");
  expect(a.submitAgentSessionTurn).not.toHaveBeenCalled();
  expect(b.submitAgentSessionTurn).not.toHaveBeenCalled();
});

test.each(["tab", "window", "inactive composer", "background start", "unfocused return"])(
  "rechecks Agent authority on return after an external revoke (%s)",
  async mode => {
    const visible = vi.spyOn(document, "visibilityState", "get").mockReturnValue("visible");
    const focused = vi.spyOn(document, "hasFocus").mockReturnValue(mode !== "background start");
    const pending = deferred<void>();
    let revoked = false;
    try {
      const { host, controller, operations } = await renderAgentic({
        listSequentialCompositionPresets: async () => toolSequentialCatalog(),
        inspectModelOnlyRunAuthority: vi.fn(async ({ selection }) => {
          if (revoked) await pending.promise;
          return toolAuthority("inspect", selection.executionProfile, {
            leaf_model: "active", conversation_history: "active", memory_retention: "active",
            memory_embedding: revoked ? "revoked" : "active", image_generation: "active", web_search: "active",
          });
        }),
      });
      const draft = host.querySelector("textarea")!;
      draft.value = "Keep this draft";
      draft.dispatchEvent(new Event("input", { bubbles: true }));
      const send = queryButton(host, "Send")!;
      await waitFor(() => !send.disabled);
      if (mode === "window") draft.focus();
      if (mode === "inactive composer") await controller.deactivate?.();
      if (mode !== "background start") {
        focused.mockReturnValue(false);
        window.dispatchEvent(new Event("blur"));
      }
      const tab = mode !== "window" && mode !== "background start";
      if (tab) {
        visible.mockReturnValue("hidden");
        document.dispatchEvent(new Event("visibilitychange"));
      }
      expect(operations.inspectModelOnlyRunAuthority).toHaveBeenCalledOnce();
      if (mode === "unfocused return") {
        // A visible background window may still precede a later revocation.
        visible.mockReturnValue("visible");
        document.dispatchEvent(new Event("visibilitychange"));
        expect(operations.inspectModelOnlyRunAuthority).toHaveBeenCalledTimes(2);
        await waitFor(() => !send.disabled);
      }
      revoked = true;
      focused.mockReturnValue(true);
      if (tab && mode !== "unfocused return") {
        visible.mockReturnValue("visible");
        document.dispatchEvent(new Event("visibilitychange"));
      }
      window.dispatchEvent(new Event("focus"));
      if (mode === "inactive composer") {
        expect(operations.inspectModelOnlyRunAuthority).toHaveBeenCalledOnce();
        await controller.activate?.();
      }
      expect(send.disabled).toBe(true);
      expect(send.getAttribute("data-ui-tooltip")).toBe("Checking profile authorization…");
      const reads = mode === "unfocused return" ? 3 : 2;
      expect(operations.inspectModelOnlyRunAuthority).toHaveBeenCalledTimes(reads);
      expect(draft.disabled).toBe(false);
      if (mode === "window") {
        expect(document.activeElement).toBe(draft);
        draft.dispatchEvent(new KeyboardEvent("keydown", { key: "Enter", bubbles: true }));
        const paste = new Event("paste", { bubbles: true, cancelable: true });
        Object.defineProperty(paste, "clipboardData", { value: { files: [new File(["test"], "test.txt")] } });
        draft.dispatchEvent(paste);
        expect(paste.defaultPrevented).toBe(true);
        expect(operations.importLocalArtifact).not.toHaveBeenCalled();
      }
      pending.resolve();
      await waitFor(() => host.textContent?.includes("Memory embedding is revoked"));
      expect(operations.inspectModelOnlyRunAuthority).toHaveBeenCalledTimes(reads);
      expect(send.disabled).toBe(true);
      expect(send.getAttribute("data-ui-tooltip")).toBe("Authorize this exact profile before sending");
      expect(draft.value).toBe("Keep this draft");
      expect(operations.submitAgentSessionTurn).not.toHaveBeenCalled();
      expect(operations.grantModelOnlyRunAuthority).not.toHaveBeenCalled();
      expect(operations.revokeModelOnlyRunAuthority).not.toHaveBeenCalled();
    } finally {
      pending.resolve();
      visible.mockRestore();
      focused.mockRestore();
    }
  },
);

test.each(["grant", "revoke", "failed inspection", "late inspection", "confirmed grant", "inactive grant"])(
  "keeps the latest authority and the command outcome after refocus during %s",
  async mode => {
    const command = deferred<void>();
    const earlier = deferred<void>();
    const latest = deferred<void>();
    const states: Parameters<typeof toolAuthority>[2] = {
      leaf_model: "active", conversation_history: "active", memory_retention: "active",
      memory_embedding: "active", image_generation: "active", web_search: "active",
    };
    const revoked = { ...states, memory_embedding: "revoked" as const };
    const granting = mode !== "revoke";
    let reads = 0;
    const { host, operations, controller } = await renderAgentic({
      listSequentialCompositionPresets: async () => toolSequentialCatalog(),
      inspectModelOnlyRunAuthority: vi.fn(async ({ selection }) => {
        if (++reads === 1) return toolAuthority("inspect", selection.executionProfile, granting ? revoked : states);
        if (mode === "late inspection" && reads === 2) {
          await earlier.promise;
          return toolAuthority("inspect", selection.executionProfile, states);
        }
        await latest.promise;
        if (mode === "failed inspection") throw new Error("private read failure");
        // Another window has just reversed the pending mutation.
        return toolAuthority("inspect", selection.executionProfile, granting ? revoked : states);
      }),
      grantModelOnlyRunAuthority: vi.fn(async ({ selection }) => {
        await command.promise;
        return toolAuthority("grant", selection.executionProfile, states);
      }),
      revokeModelOnlyRunAuthority: vi.fn(async ({ selection }) => {
        await command.promise;
        return toolAuthority("revoke", selection.executionProfile, revoked);
      }),
    });
    const draft = host.querySelector("textarea")!;
    draft.value = "Keep this draft";
    draft.dispatchEvent(new Event("input", { bubbles: true }));
    const send = queryButton(host, "Send")!;
    await waitFor(() => host.querySelector<HTMLElement>(".agentic-profile-loading")?.hidden === true);
    const authorize = host.querySelector<HTMLButtonElement>(".agentic-authority-actions button:first-child")!;
    if (granting) {
      authorize.click();
    } else {
      host.querySelector<HTMLButtonElement>(".agentic-authority-management-action")!.click();
      (await waitForElement<HTMLButtonElement>(document.body, '[data-authority-grant-kind="memory_embedding"]')).click();
    }
    const mutate = granting ? operations.grantModelOnlyRunAuthority : operations.revokeModelOnlyRunAuthority;
    expect(mutate).toHaveBeenCalledOnce();
    if (mode === "late inspection") {
      command.reject(new Error("private command failure"));
      await waitFor(() => reads === 2);
    }
    if (mode === "inactive grant") await controller.deactivate?.();
    window.dispatchEvent(new Event("blur"));
    window.dispatchEvent(new Event("focus"));
    if (mode === "late inspection") earlier.resolve();
    else if (mode === "confirmed grant") command.resolve();
    else command.reject(new Error("private command failure"));
    if (mode === "inactive grant") {
      await waitFor(() => !draft.disabled);
      expect(reads).toBe(1);
      expect(send.disabled).toBe(true);
      await controller.activate?.();
    }
    const expected = mode === "late inspection" ? 3 : 2;
    await waitFor(() => reads === expected);
    expect(send.disabled).toBe(true);
    send.click();
    latest.resolve();
    await waitFor(() => host.querySelector<HTMLElement>(".agentic-profile-loading")?.hidden === true && !draft.disabled);
    expect(send.disabled).toBe(granting);
    expect(draft.value).toBe("Keep this draft");
    if (mode === "failed inspection") {
      expect(send.getAttribute("data-ui-tooltip")).toBe("Check this profile’s authorization before sending");
      authorize.click();
    }
    expect(reads).toBe(expected);
    expect(mutate).toHaveBeenCalledOnce();
    expect(operations.submitAgentSessionTurn).not.toHaveBeenCalled();
    const status = host.querySelector(".agentic-authority-status")!.textContent;
    expect(status).not.toContain("private");
    if (mode === "failed inspection") expect(status).toContain("The command outcome remains unknown. The command was not retried.");
    else if (mode === "confirmed grant") expect(status).not.toContain("uncertain");
    else expect(status).toContain("The current state was reconciled after an uncertain response.");
  },
);
