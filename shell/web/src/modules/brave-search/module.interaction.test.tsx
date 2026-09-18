import { afterEach, describe, expect, test, vi } from "vitest";

import type {
  Disposable,
  FrontendModuleContext,
  FrontendViewContext,
} from "../../composition/contracts";
import type { BraveSearchManagerViewOperations } from "../../contracts/connections/braveSearchManager";
import {
  BRAVE_SEARCH_FRONTEND_MODULE_ID,
  BRAVE_SEARCH_MANAGER_CONTRIBUTION_ID,
  braveSearchModuleDescriptor,
} from "./descriptor";
import { createBraveSearchModule } from "./module";

const disposers: Array<() => Promise<void>> = [];

describe("bundled Brave Search settings module", () => {
  afterEach(async () => {
    for (const dispose of disposers.splice(0).reverse()) await dispose();
    document.body.replaceChildren();
    vi.restoreAllMocks();
  });

  test("declares only the audited bundled System Modules contribution", () => {
    expect(braveSearchModuleDescriptor).toMatchObject({
      id: "ai.branespace.shell.brave_search",
      trust: "bundled-trusted",
      backendPluginDependencies: ["ai.branespace.search.brave"],
      views: [
        {
          id: "manager",
          title: "Brave Search settings",
          placement: "system.module",
        },
      ],
    });
  });

  test("serializes configuration behind the current status inspection", async () => {
    const inspection = deferred<{ configured: boolean }>();
    const configureApiKey = vi
      .fn<BraveSearchManagerViewOperations["configureApiKey"]>()
      .mockResolvedValue({
        outcome: "configured",
        configured: true,
        managedProfileReconciliation: "completed",
      });
    const mounted = await mountManager({
      inspectConfiguration: vi.fn().mockReturnValue(inspection.promise),
      configureApiKey,
    });
    await waitFor(() => apiKeyInput(mounted.host).disabled);

    expect(button(mounted.host, "Save API key").disabled).toBe(true);
    button(mounted.host, "Save API key").click();
    expect(configureApiKey).not.toHaveBeenCalled();

    inspection.resolve({ configured: false });
    await waitFor(() => !apiKeyInput(mounted.host).disabled);
    expect(button(mounted.host, "Save API key").disabled).toBe(false);
  });

  test("clears the rendered key before entering the async facade", async () => {
    const pending = deferred<{
      outcome: "configured";
      configured: true;
      managedProfileReconciliation: "completed";
    }>();
    const configureApiKey = vi
      .fn<BraveSearchManagerViewOperations["configureApiKey"]>()
      .mockReturnValue(pending.promise);
    const mounted = await mountManager({
      inspectConfiguration: vi.fn().mockResolvedValue({ configured: false }),
      configureApiKey,
    });
    await waitFor(() => mounted.host.textContent?.includes("not configured") === true);

    const input = apiKeyInput(mounted.host);
    input.value = "brave-secret-value";
    button(mounted.host, "Save API key").click();

    expect(input.value).toBe("");
    expect(configureApiKey).toHaveBeenCalledOnce();
    expect(configureApiKey.mock.calls[0]?.[0]).toEqual({
      apiKey: "brave-secret-value",
      signal: mounted.abortController.signal,
    });
    expect(mounted.host.textContent).not.toContain("brave-secret-value");

    pending.resolve({
      outcome: "configured",
      configured: true,
      managedProfileReconciliation: "completed",
    });
    await waitFor(() => mounted.host.textContent?.includes("API key configured") === true);
    expect(input.value).toBe("");
    expect(mounted.host.textContent).not.toContain("brave-secret-value");
  });

  test("clears before local validation and rejects padded keys", async () => {
    const configureApiKey = vi
      .fn<BraveSearchManagerViewOperations["configureApiKey"]>()
      .mockResolvedValue({
        outcome: "configured",
        configured: true,
        managedProfileReconciliation: "completed",
      });
    const mounted = await mountManager({
      inspectConfiguration: vi.fn().mockResolvedValue({ configured: false }),
      configureApiKey,
    });
    await waitFor(() => mounted.host.textContent?.includes("not configured") === true);

    const input = apiKeyInput(mounted.host);
    input.value = " padded-secret ";
    button(mounted.host, "Save API key").click();

    expect(input.value).toBe("");
    expect(configureApiKey).not.toHaveBeenCalled();
    expect(mounted.host.textContent).toContain("Remove surrounding whitespace");
    expect(mounted.host.textContent).not.toContain("padded-secret");
  });

  test("keeps credential success while surfacing required profile reconciliation", async () => {
    const configureApiKey = vi
      .fn<BraveSearchManagerViewOperations["configureApiKey"]>()
      .mockResolvedValue({
        outcome: "configured",
        configured: true,
        managedProfileReconciliation: "required",
      });
    const mounted = await mountManager({
      inspectConfiguration: vi.fn().mockResolvedValue({ configured: false }),
      configureApiKey,
    });
    await waitFor(
      () => mounted.host.textContent?.includes("API key not configured") === true,
    );

    const input = apiKeyInput(mounted.host);
    input.value = "brave-secret-value";
    button(mounted.host, "Save API key").click();

    await waitFor(
      () =>
        mounted.host.textContent?.includes(
          "API key configured; profile update required",
        ) === true,
    );
    expect(mounted.host.textContent).toContain("API key configured");
    expect(mounted.host.textContent).not.toContain("outcome is uncertain");
    expect(mounted.host.textContent).not.toContain("brave-secret-value");
    expect(configureApiKey).toHaveBeenCalledTimes(1);
  });

  test("clears stale configured state and does not retry an unknown outcome", async () => {
    const configureApiKey = vi
      .fn<BraveSearchManagerViewOperations["configureApiKey"]>()
      .mockResolvedValue({ outcome: "outcome_unknown" });
    const mounted = await mountManager({
      inspectConfiguration: vi.fn().mockResolvedValue({ configured: true }),
      configureApiKey,
    });
    await waitFor(() => mounted.host.textContent?.includes("API key configured") === true);

    const input = apiKeyInput(mounted.host);
    input.value = "brave-secret-value";
    button(mounted.host, "Replace API key").click();

    await waitFor(
      () => mounted.host.textContent?.includes("outcome is uncertain") === true,
    );
    expect(input.value).toBe("");
    expect(mounted.host.textContent).toContain("Status unavailable");
    expect(mounted.host.textContent).not.toContain("API key configured");
    expect(mounted.host.textContent).not.toContain("brave-secret-value");
    await new Promise((resolve) => window.setTimeout(resolve, 0));
    expect(configureApiKey).toHaveBeenCalledTimes(1);
  });

  test("preserves proven status when the credential update is definitely refused", async () => {
    const configureApiKey = vi
      .fn<BraveSearchManagerViewOperations["configureApiKey"]>()
      .mockResolvedValue({ outcome: "refused" });
    const mounted = await mountManager({
      inspectConfiguration: vi.fn().mockResolvedValue({ configured: false }),
      configureApiKey,
    });
    await waitFor(
      () => mounted.host.textContent?.includes("API key not configured") === true,
    );

    const input = apiKeyInput(mounted.host);
    input.value = "brave-secret-value";
    button(mounted.host, "Save API key").click();

    await waitFor(
      () => mounted.host.textContent?.includes("API key not saved") === true,
    );
    expect(input.value).toBe("");
    expect(mounted.host.textContent).toContain("API key not configured");
    expect(mounted.host.textContent).not.toContain("outcome is uncertain");
    expect(mounted.host.textContent).not.toContain("brave-secret-value");
    expect(configureApiKey).toHaveBeenCalledTimes(1);
  });

  test("clears a typed key on authority abort and disposal", async () => {
    const mounted = await mountManager({
      inspectConfiguration: vi.fn().mockResolvedValue({ configured: false }),
      configureApiKey: vi.fn(),
    });
    const input = apiKeyInput(mounted.host);
    input.value = "first-transient-value";

    mounted.abortController.abort();
    expect(input.value).toBe("");

    const second = await mountManager({
      inspectConfiguration: vi.fn().mockResolvedValue({ configured: false }),
      configureApiKey: vi.fn(),
    });
    const secondInput = apiKeyInput(second.host);
    secondInput.value = "second-transient-value";
    await second.dispose();
    expect(secondInput.value).toBe("");
  });

  test("rejects a binding with any authority beyond the two exact methods", () => {
    expect(() =>
      createBraveSearchModule({
        operations: {
          inspectConfiguration: vi.fn(),
          configureApiKey: vi.fn(),
          fetch: vi.fn(),
        } as unknown as BraveSearchManagerViewOperations,
      }),
    ).toThrow("not narrowly bound");
  });
});

async function mountManager(operations: BraveSearchManagerViewOperations) {
  const abortController = new AbortController();
  const module = createBraveSearchModule({ operations });
  const runtime = await module.activate(moduleContext(abortController.signal));
  const context: FrontendViewContext = {
    view: {
      id: "view-1",
      moduleId: BRAVE_SEARCH_FRONTEND_MODULE_ID,
      contributionId: BRAVE_SEARCH_MANAGER_CONTRIBUTION_ID,
      hostId: "ai.branespace.shell.native",
      createdAt: 1,
      title: "Brave Search settings",
      state: {},
    },
    abortSignal: abortController.signal,
    extensions: { createOutlet: () => disposable() },
    setTitle: vi.fn(),
  };
  const controller = await runtime.createView(
    BRAVE_SEARCH_MANAGER_CONTRIBUTION_ID,
    context,
  );
  const host = document.createElement("div");
  document.body.append(host);
  const mounted = await controller.mount(host, context);
  let disposed = false;
  const dispose = async () => {
    if (disposed) return;
    disposed = true;
    abortController.abort();
    if (mounted !== undefined) await mounted.dispose();
    await controller.dispose();
    await runtime.dispose();
  };
  disposers.push(dispose);
  return { abortController, dispose, host };
}

function moduleContext(abortSignal: AbortSignal): FrontendModuleContext {
  return {
    moduleId: BRAVE_SEARCH_FRONTEND_MODULE_ID,
    abortSignal,
    extensions: { contribute: () => disposable() },
    presentations: {
      register: () => disposable(),
      decorate: () => disposable(),
    },
    uiCommands: { register: () => disposable() },
  };
}

function disposable(): Disposable {
  return { dispose() {} };
}

function apiKeyInput(root: Element): HTMLInputElement {
  const input = root.querySelector<HTMLInputElement>('input[type="password"]');
  if (input === null) throw new Error("Brave Search API key input is missing.");
  return input;
}

function button(root: Element, label: string): HTMLButtonElement {
  const match = Array.from(root.querySelectorAll("button")).find(
    (candidate) => candidate.textContent?.trim() === label,
  );
  if (!(match instanceof HTMLButtonElement)) {
    throw new Error(`Button ${label} was not found.`);
  }
  return match;
}

function deferred<T>() {
  let resolve!: (value: T) => void;
  const promise = new Promise<T>((accept) => {
    resolve = accept;
  });
  return { promise, resolve };
}

async function waitFor(predicate: () => boolean, timeoutMs = 1_000) {
  const deadline = performance.now() + timeoutMs;
  while (!predicate()) {
    if (performance.now() > deadline) {
      throw new Error("Timed out waiting for Brave Search settings state.");
    }
    await new Promise((resolve) => window.setTimeout(resolve, 2));
  }
}
