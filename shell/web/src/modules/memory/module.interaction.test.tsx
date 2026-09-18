import { afterEach, describe, expect, test, vi } from "vitest";

import { ApiClientError } from "../../bridge/transport/apiClient";
import type {
  Disposable,
  FrontendModuleContext,
  FrontendViewContext,
} from "../../composition/contracts";
import type {
  MemoryManagerPage,
  MemoryManagerViewOperations,
} from "../../contracts/memory/memoryManager";
import { MEMORY_MANAGER_CONTRIBUTION_ID } from "./descriptor";
import { createMemoryModule } from "./module";

const disposers: Array<() => Promise<void>> = [];

describe("bundled Memory manager module", () => {
  afterEach(async () => {
    for (const dispose of disposers.splice(0).reverse()) await dispose();
    document.body.replaceChildren();
    vi.restoreAllMocks();
  });

  test("searches and paginates the exact bounded Memory projection", async () => {
    const queryMemoryItems = vi
      .fn<MemoryManagerViewOperations["queryMemoryItems"]>()
      .mockResolvedValueOnce(page([memory("memory-1", "Alpha")], "next-page"))
      .mockResolvedValueOnce(page([memory("memory-2", "Beta")]))
      .mockResolvedValueOnce(page([memory("memory-3", "Gamma")], "search-next"));
    const host = await mountManager({
      queryMemoryItems,
      listUnresolvedForgetRequests: () => [],
      requestForgetMemoryItem: vi.fn(),
    });

    await waitFor(() => host.textContent?.includes("Alpha") === true);
    button(host, "Next").click();
    await waitFor(() => host.textContent?.includes("Beta") === true);
    expect(queryMemoryItems.mock.calls[1]?.[0]).toMatchObject({
      limit: 50,
      cursor: "next-page",
    });

    const search = host.querySelector<HTMLInputElement>("input[type=search]");
    if (search === null) throw new Error("Memory search input is missing.");
    search.value = " Gamma ";
    search.dispatchEvent(new InputEvent("input", { bubbles: true }));
    button(host, "Search").click();
    await waitFor(() => host.textContent?.includes("Gamma") === true);
    expect(queryMemoryItems.mock.calls[2]?.[0]).toMatchObject({
      limit: 50,
      search: " Gamma ",
    });
    expect(queryMemoryItems.mock.calls[2]?.[0]).not.toHaveProperty("cursor");
  });

  test("can only request a forget through its narrow host-mediated facade", async () => {
    const queryMemoryItems = vi
      .fn<MemoryManagerViewOperations["queryMemoryItems"]>()
      .mockResolvedValueOnce(page([memory("memory-1", "Private preference")]))
      .mockResolvedValueOnce(page([]));
    const requestForgetMemoryItem = vi
      .fn<MemoryManagerViewOperations["requestForgetMemoryItem"]>()
      .mockImplementation(async (options) => ({
        schemaVersion: 1,
        memoryId: options.memoryId,
        memoryScopeId: options.memoryScopeId,
        expectedRevision: options.expectedRevision,
        outcome: "forgotten",
      }));
    const host = await mountManager({
      queryMemoryItems,
      listUnresolvedForgetRequests: () => [],
      requestForgetMemoryItem,
    });

    await waitFor(() => host.textContent?.includes("Private preference") === true);
    button(host, "Forget").click();
    await waitFor(() => host.textContent?.includes("Removed from active recall") === true);
    expect(requestForgetMemoryItem).toHaveBeenCalledOnce();
    const request = requestForgetMemoryItem.mock.calls[0]?.[0];
    expect(request).toMatchObject({
      memoryId: "memory-1",
      memoryScopeId: "scope-1",
      expectedRevision: 2,
      text: "Private preference",
    });
    expect(request).not.toHaveProperty("actionId");
    expect(queryMemoryItems).toHaveBeenCalledTimes(2);
  });

  test("rejects any module binding that includes raw forget authority", () => {
    expect(() =>
      createMemoryModule({
        operations: {
          listUnresolvedForgetRequests: () => [],
          queryMemoryItems: vi.fn(),
          requestForgetMemoryItem: vi.fn(),
          forgetMemoryItem: vi.fn(),
        } as unknown as MemoryManagerViewOperations,
      }),
    ).toThrow("not narrowly bound");
  });

  test("reconciles an uncertain host request and never retries automatically", async () => {
    const retainedPage = page([memory("memory-1", "Still visible")]);
    const queryMemoryItems = vi
      .fn<MemoryManagerViewOperations["queryMemoryItems"]>()
      .mockResolvedValue(retainedPage);
    const requestForgetMemoryItem = vi
      .fn<MemoryManagerViewOperations["requestForgetMemoryItem"]>()
      .mockRejectedValueOnce(new ApiClientError("outcome unknown", "http", 503))
      .mockImplementationOnce(async (options) => ({
        schemaVersion: 1,
        memoryId: options.memoryId,
        memoryScopeId: options.memoryScopeId,
        expectedRevision: options.expectedRevision,
        outcome: "already_forgotten",
      }));
    const host = await mountManager({
      queryMemoryItems,
      listUnresolvedForgetRequests: () => [],
      requestForgetMemoryItem,
    });

    await waitFor(() => host.textContent?.includes("Still visible") === true);
    button(host, "Forget").click();
    await waitFor(() => host.textContent?.includes("Forget outcome is uncertain") === true);
    expect(requestForgetMemoryItem).toHaveBeenCalledTimes(1);
    expect(queryMemoryItems.mock.calls.length).toBeGreaterThanOrEqual(2);

    button(host, "Forget").click();
    await waitFor(() => requestForgetMemoryItem.mock.calls.length === 2);
  });
});

async function mountManager(
  operations: MemoryManagerViewOperations,
) {
  const abortController = new AbortController();
  const module = createMemoryModule({ operations });
  const runtime = await module.activate(moduleContext(abortController.signal));
  const context: FrontendViewContext = {
    view: {
      id: "view-1",
      moduleId: "ai.branespace.shell.memory",
      contributionId: MEMORY_MANAGER_CONTRIBUTION_ID,
      hostId: "ai.branespace.shell.native",
      createdAt: 1,
      title: "Memory manager",
      state: {},
    },
    abortSignal: abortController.signal,
    extensions: {
      createOutlet: () => disposable(),
    },
    setTitle: vi.fn(),
  };
  const controller = await runtime.createView(
    MEMORY_MANAGER_CONTRIBUTION_ID,
    context,
  );
  const host = document.createElement("div");
  document.body.append(host);
  const mounted = await controller.mount(host, context);
  disposers.push(async () => {
    abortController.abort();
    if (mounted !== undefined) await mounted.dispose();
    await controller.dispose();
    await runtime.dispose();
  });
  return host;
}

function moduleContext(abortSignal: AbortSignal): FrontendModuleContext {
  return {
    moduleId: "ai.branespace.shell.memory",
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

function page(
  items: readonly ReturnType<typeof memory>[],
  nextCursor?: string,
): MemoryManagerPage {
  return {
    schemaVersion: 1,
    items,
    ...(nextCursor === undefined ? {} : { nextCursor }),
  };
}

function memory(memoryId: string, text: string) {
  return {
    memoryId,
    memoryScopeId: "scope-1",
    revision: 2,
    retainedSequence: 7,
    text,
  };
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

async function waitFor(predicate: () => boolean, timeoutMs = 1_000) {
  const deadline = performance.now() + timeoutMs;
  while (!predicate()) {
    if (performance.now() > deadline) {
      throw new Error("Timed out waiting for Memory manager state.");
    }
    await new Promise((resolve) => window.setTimeout(resolve, 2));
  }
}
