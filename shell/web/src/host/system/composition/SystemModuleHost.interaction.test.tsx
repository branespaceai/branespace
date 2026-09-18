import { createSignal } from "solid-js";
import { render } from "solid-js/web";
import { afterEach, describe, expect, test, vi } from "vitest";

import { createBundledSystemModules } from "../../../bootstrap/bundledSystemModules";
import { ApiClientError } from "../../../bridge/transport/apiClient";
import type { FrontendContributionModule } from "../../../composition/contracts";
import { NATIVE_DOM_HOST_ID } from "../../../composition/hostRegistry";
import type { BundledSystemModuleRegistration, SystemModuleOpenRequest } from "../../../composition/systemModules";
import type {
  PluginInventory,
  PluginLifecycleProjection,
} from "../../../contracts/plugins/pluginSystem";
import type { MemoryManagerOperations } from "../../../contracts/memory/memoryManager";
import { SystemModuleHost } from "./SystemModuleHost";

const activeDisposers: Array<() => void> = [];

describe("System bundled module host", () => {
  afterEach(async () => {
    for (const dispose of activeDisposers.splice(0).reverse()) dispose();
    await new Promise((resolve) => window.setTimeout(resolve, 0));
    document.body.replaceChildren();
  });

  test("opens the exact requested compiled entry once and requires a new request after close", async () => {
    const current = moduleNavigationFixture();
    await waitFor(() => document.body.textContent?.includes("Private Memory manager") === true);
    expect(current.host.querySelector<HTMLDetailsElement>(".system-menu__modules")?.open).toBe(false);
    expect(current.loaderInvoked).toHaveBeenCalledOnce();
    expect(current.requestCloseMenu).toHaveBeenCalledOnce();
    expect(current.unavailable).not.toHaveBeenCalled();
    expect(document.querySelector("#system-module-dialog-title")?.textContent).toBe("Memory manager");

    document.querySelector<HTMLButtonElement>('button[aria-label="Close module manager"]')!.click();
    await waitFor(() => current.runtimeDisposed.mock.calls.length === 1);
    current.setRequest({ ...current.request });
    current.setInventory(readyInventory());
    await new Promise((resolve) => window.setTimeout(resolve, 0));
    expect(document.querySelector<HTMLDialogElement>(".system-module-dialog")?.open).toBe(false);
    expect(current.loaderInvoked).toHaveBeenCalledOnce();
    expect(current.requestCloseMenu).toHaveBeenCalledOnce();

    current.setRequest({ ...current.request, id: 2 });
    await waitFor(() => current.loaderInvoked.mock.calls.length === 2);
    await waitFor(() => document.body.textContent?.includes("Private Memory manager") === true);
    expect(document.querySelector<HTMLDialogElement>(".system-module-dialog")?.open).toBe(true);
    expect(current.requestCloseMenu).toHaveBeenCalledTimes(2);
    expect(current.unavailable).not.toHaveBeenCalled();
  });

  test("holds the request while inventory loads, then opens exactly once when ready", async () => {
    const current = moduleNavigationFixture({ inventoryLoading: true });
    await new Promise((resolve) => window.setTimeout(resolve, 0));
    expect(current.loaderInvoked).not.toHaveBeenCalled();
    expect(current.requestCloseMenu).not.toHaveBeenCalled();
    expect(current.unavailable).not.toHaveBeenCalled();
    current.setInventory(readyInventory());
    current.setLoading(false);
    await waitFor(() => current.loaderInvoked.mock.calls.length === 1);
    current.setInventory(readyInventory());
    await waitFor(() => document.body.textContent?.includes("Private Memory manager") === true);
    expect(current.loaderInvoked).toHaveBeenCalledOnce();
    expect(current.requestCloseMenu).toHaveBeenCalledOnce();
    expect(current.unavailable).not.toHaveBeenCalled();
  });

  test.each([
    ["unknown module", { request: { moduleId: "ai.branespace.shell.unknown" } }],
    ["unknown contribution", { request: { contributionId: "unregistered-manager" } }],
    ["safe mode", { safeMode: true }],
    ["missing backend", { inventory: { ...readyInventory(), entries: [] } }],
    ["missing authority", { authorityAvailable: false }],
  ])("rejects navigation with %s without loading a runtime", async (_label, options) => {
    const current = moduleNavigationFixture(options);
    await waitFor(() => current.unavailable.mock.calls.length === 1);
    expect(current.loaderInvoked).not.toHaveBeenCalled();
    expect(current.runtimeDisposed).not.toHaveBeenCalled();
    expect(current.requestCloseMenu).not.toHaveBeenCalled();
    expect(document.querySelector<HTMLDialogElement>(".system-module-dialog")?.open).toBe(false);
    current.setRequest({ ...current.request });
    await new Promise((resolve) => window.setTimeout(resolve, 0));
    expect(current.unavailable).toHaveBeenCalledOnce();
    expect(current.loaderInvoked).not.toHaveBeenCalled();
  });

  test("opens a host-owned modal and disposes the runtime when a dependency is lost", async () => {
    const runtimeDisposed = vi.fn();
    const [inventory, setInventory] = createSignal(readyInventory());
    const requestCloseMenu = vi.fn();
    const systemTrigger = document.createElement("button");
    systemTrigger.textContent = "System";
    const restoreFocus = vi.fn(() => systemTrigger.focus());
    const host = document.createElement("div");
    document.body.append(systemTrigger, host);
    activeDisposers.push(
      render(
        () => (
          <SystemModuleHost
            registrations={[registration(runtimeDisposed)]}
            inventory={inventory()}
            inventoryError={undefined}
            inventoryLoading={false}
            safeMode={false}
            onRequestCloseMenu={requestCloseMenu}
            onRequestRestoreFocus={restoreFocus}
          />
        ),
        host,
      ),
    );

    const modules = host.querySelector<HTMLDetailsElement>(
      ".system-menu__modules",
    );
    const moduleOptions = modules?.querySelector<HTMLElement>(
      ":scope > .system-menu__submenu-options",
    );
    expect(
      modules?.querySelector(":scope > summary")?.getAttribute("role"),
    ).toBeNull();
    expect(moduleOptions?.getAttribute("role")).toBe("group");
    expect(moduleOptions?.getAttribute("aria-label")).toBe("Module managers");
    expect(
      modules?.querySelector(
        '[role="menu"], [role="menuitem"], [role="menuitemradio"]',
      ),
    ).toBeNull();
    expect(button(host, "Memory manager").getAttribute("role")).toBeNull();

    summary(host, "Modules").click();
    button(host, "Memory manager").click();
    await waitFor(
      () =>
        document.body
          .querySelector(".system-module-dialog__mount")
          ?.textContent?.includes("Private Memory manager") === true,
    );
    const dialog = document.body.querySelector<HTMLDialogElement>(
      ".system-module-dialog",
    );
    expect(dialog?.open).toBe(true);
    expect(dialog?.getAttribute("aria-modal")).toBe("true");
    expect(requestCloseMenu).toHaveBeenCalledOnce();

    setInventory(
      readyInventory({ activated: false, runtimeLoaded: false, runtimeState: null }),
    );
    await waitFor(() => runtimeDisposed.mock.calls.length === 1);
    expect(dialog?.open).toBe(false);
    expect(
      document.body.querySelector(".system-module-dialog__mount")?.textContent,
    ).toBe("");
    expect(findButton(host, "Memory manager")).toBeUndefined();
    expect(host.textContent).toContain("No installed module managers");
    await waitFor(() => restoreFocus.mock.calls.length === 1);
    expect(document.activeElement).toBe(systemTrigger);
  });

  test("rechecks dependency readiness after queued disposal before reopening", async () => {
    const disposal = deferred<void>();
    const runtimeDisposed = vi.fn(() => disposal.promise);
    const loaderInvoked = vi.fn();
    const [inventory, setInventory] = createSignal(readyInventory());
    const host = document.createElement("div");
    document.body.append(host);
    activeDisposers.push(
      render(
        () => (
          <SystemModuleHost
            registrations={[
              registration(runtimeDisposed, () => true, loaderInvoked),
            ]}
            inventory={inventory()}
            inventoryError={undefined}
            inventoryLoading={false}
            safeMode={false}
            onRequestCloseMenu={() => undefined}
            onRequestRestoreFocus={() => undefined}
          />
        ),
        host,
      ),
    );

    summary(host, "Modules").click();
    button(host, "Memory manager").click();
    await waitFor(
      () =>
        document.body
          .querySelector(".system-module-dialog__mount")
          ?.textContent?.includes("Private Memory manager") === true,
    );
    expect(loaderInvoked).toHaveBeenCalledTimes(1);

    button(host, "Memory manager").click();
    await waitFor(() => runtimeDisposed.mock.calls.length === 1);
    setInventory(
      readyInventory({
        preflightState: "blocked",
        preflightBlockers: [
          { code: "artifact_drift", detail: "Release bytes drifted." },
        ],
      }),
    );
    disposal.resolve();

    await waitFor(() => findButton(host, "Memory manager") === undefined);
    await new Promise((resolve) => window.setTimeout(resolve, 0));
    expect(loaderInvoked).toHaveBeenCalledTimes(1);
    expect(
      document.body.querySelector<HTMLDialogElement>(".system-module-dialog")
        ?.open,
    ).toBe(false);
  });

  test("closes a newly created view when readiness is lost during the mount microtask", async () => {
    const runtimeDisposed = vi.fn();
    const loaderInvoked = vi.fn();
    const [inventory, setInventory] = createSignal(readyInventory());
    const host = document.createElement("div");
    document.body.append(host);
    activeDisposers.push(
      render(
        () => (
          <SystemModuleHost
            registrations={[
              registration(runtimeDisposed, () => true, loaderInvoked),
            ]}
            inventory={inventory()}
            inventoryError={undefined}
            inventoryLoading={false}
            safeMode={false}
            onRequestCloseMenu={() => undefined}
            onRequestRestoreFocus={() => undefined}
          />
        ),
        host,
      ),
    );

    summary(host, "Modules").click();
    vi.spyOn(crypto, "randomUUID").mockImplementationOnce(() => {
      queueMicrotask(() => {
        setInventory(
          readyInventory({
            runtimeLoaded: false,
            runtimeState: "skipped_not_activated",
          }),
        );
      });
      return "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa";
    });
    button(host, "Memory manager").click();

    await waitFor(() => findButton(host, "Memory manager") === undefined);
    await new Promise((resolve) => window.setTimeout(resolve, 0));
    expect(loaderInvoked).not.toHaveBeenCalled();
    expect(runtimeDisposed).not.toHaveBeenCalled();
    expect(
      document.body.querySelector<HTMLDialogElement>(".system-module-dialog")
        ?.open,
    ).toBe(false);
    expect(
      document.body.querySelector(".system-module-dialog__mount")?.textContent,
    ).toBe("");
  });

  test("fails closed when inventory is unavailable and unloads on safe mode", async () => {
    const runtimeDisposed = vi.fn();
    const [inventory, setInventory] = createSignal<PluginInventory>();
    const [inventoryError, setInventoryError] = createSignal<string>();
    const [safeMode, setSafeMode] = createSignal(false);
    const host = document.createElement("div");
    document.body.append(host);
    activeDisposers.push(
      render(
        () => (
          <SystemModuleHost
            registrations={[registration(runtimeDisposed)]}
            inventory={inventory()}
            inventoryError={inventoryError()}
            inventoryLoading={false}
            safeMode={safeMode()}
            onRequestCloseMenu={() => undefined}
            onRequestRestoreFocus={() => undefined}
          />
        ),
        host,
      ),
    );

    summary(host, "Modules").click();
    expect(host.textContent).toContain("availability cannot be verified");
    expect(findButton(host, "Memory manager")).toBeUndefined();

    setInventoryError(undefined);
    setInventory(readyInventory());
    await waitFor(() => findButton(host, "Memory manager") !== undefined);
    button(host, "Memory manager").click();
    await waitFor(
      () =>
        document.body
          .querySelector(".system-module-dialog__mount")
          ?.textContent?.includes("Private Memory manager") === true,
    );
    setSafeMode(true);
    await waitFor(() => runtimeDisposed.mock.calls.length === 1);
    expect(
      document.body.querySelector<HTMLDialogElement>(".system-module-dialog")
        ?.open,
    ).toBe(false);
    expect(host.textContent).toContain("Unavailable while the Web Shell is in safe mode");
  });

  test("immediately disposes and clears an open private view when trusted authority invalidates", async () => {
    const runtimeDisposed = vi.fn();
    const [authorityAvailable, setAuthorityAvailable] = createSignal(true);
    const systemTrigger = document.createElement("button");
    systemTrigger.textContent = "System";
    const host = document.createElement("div");
    document.body.append(systemTrigger, host);
    activeDisposers.push(
      render(
        () => (
          <SystemModuleHost
            registrations={[
              registration(runtimeDisposed, authorityAvailable),
            ]}
            inventory={readyInventory()}
            inventoryError={undefined}
            inventoryLoading={false}
            safeMode={false}
            onRequestCloseMenu={() => undefined}
            onRequestRestoreFocus={() => systemTrigger.focus()}
          />
        ),
        host,
      ),
    );

    summary(host, "Modules").click();
    button(host, "Memory manager").click();
    await waitFor(
      () =>
        document.body
          .querySelector(".system-module-dialog__mount")
          ?.textContent?.includes("Private Memory manager") === true,
    );

    setAuthorityAvailable(false);

    await waitFor(() => runtimeDisposed.mock.calls.length === 1);
    expect(
      document.body.querySelector<HTMLDialogElement>(".system-module-dialog")
        ?.open,
    ).toBe(false);
    expect(
      document.body.querySelector(".system-module-dialog__mount")?.textContent,
    ).toBe("");
    expect(button(host, "Memory manager").disabled).toBe(true);
    expect(host.textContent).toContain("Trusted Shell authority is unavailable");
    await waitFor(() => document.activeElement === systemTrigger);
  });

  test("requires host confirmation and treats cancel, Escape, and backdrop as non-effects", async () => {
    const forgetMemoryItem = vi.fn<MemoryManagerOperations["forgetMemoryItem"]>();
    const { host } = await mountBundledMemoryManager({
      queryMemoryItems: vi.fn().mockResolvedValue(memoryPage()),
      forgetMemoryItem,
    });
    const forget = await visibleForgetButton(host);

    for (const dismissal of ["button", "escape", "backdrop"] as const) {
      forget.focus();
      forget.click();
      const confirmation = await openConfirmation();
      expect(confirmation.getAttribute("role")).toBe("alertdialog");
      expect(confirmation.textContent).toContain("Private preference");
      expect(confirmation.textContent).toContain("not forensic erasure");
      expect(forgetMemoryItem).not.toHaveBeenCalled();

      if (dismissal === "button") {
        button(confirmation, "Cancel").click();
      } else if (dismissal === "escape") {
        confirmation.dispatchEvent(
          new Event("cancel", { bubbles: false, cancelable: true }),
        );
      } else {
        confirmation.click();
      }

      await waitFor(() => !confirmation.open && !forget.disabled);
      await waitFor(() => document.activeElement === forget);
      expect(forgetMemoryItem).not.toHaveBeenCalled();
      expect(confirmation.textContent).toBe("");
      expect(host.textContent).not.toContain("outcome is uncertain");
    }
  });

  test("enters raw forget authority exactly once after confirmation and restores connected fallback focus", async () => {
    const queryMemoryItems = vi
      .fn<MemoryManagerOperations["queryMemoryItems"]>()
      .mockResolvedValueOnce(memoryPage())
      .mockResolvedValueOnce({ schemaVersion: 1, items: [] });
    const forgetMemoryItem = vi
      .fn<MemoryManagerOperations["forgetMemoryItem"]>()
      .mockImplementation(async (options) => ({
        schemaVersion: 1,
        memoryId: options.memoryId,
        memoryScopeId: options.memoryScopeId,
        expectedRevision: options.expectedRevision,
        outcome: "forgotten",
      }));
    const { host } = await mountBundledMemoryManager({
      queryMemoryItems,
      forgetMemoryItem,
    });
    const forget = await visibleForgetButton(host);
    forget.focus();
    forget.click();
    const confirmation = await openConfirmation();
    expect(forgetMemoryItem).not.toHaveBeenCalled();

    button(confirmation, "Forget from active recall").click();

    await waitFor(() => forgetMemoryItem.mock.calls.length === 1);
    const request = forgetMemoryItem.mock.calls[0]?.[0];
    expect(request).toMatchObject({
      memoryId: "memory-1",
      memoryScopeId: "scope-1",
      expectedRevision: 2,
    });
    expect(request?.actionId).toMatch(
      /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/,
    );
    await waitFor(() => host.textContent?.includes("Removed from active recall") === true);
    await waitFor(() => !forget.isConnected);
    const close = document.body.querySelector<HTMLButtonElement>(
      'button[aria-label="Close module manager"]',
    );
    await waitFor(() => document.activeElement === close);
    expect(confirmation.textContent).toBe("");
  });

  test("keeps A's host-owned retry identity across an interleaved proven B result and close", async () => {
    const forgetMemoryItem = vi
      .fn<MemoryManagerOperations["forgetMemoryItem"]>()
      .mockRejectedValueOnce(new ApiClientError("outcome unknown", "http", 503))
      .mockImplementation(async (options) => ({
        schemaVersion: 1,
        memoryId: options.memoryId,
        memoryScopeId: options.memoryScopeId,
        expectedRevision: options.expectedRevision,
        outcome: "already_forgotten",
      }));
    const { host } = await mountBundledMemoryManager({
      queryMemoryItems: vi.fn().mockResolvedValue(twoMemoryPage()),
      forgetMemoryItem,
    });
    const forgetA = forgetButtonFor(host, "memory-1");
    forgetA.click();
    let confirmation = await openConfirmation();
    button(confirmation, "Forget from active recall").click();

    await waitFor(() => host.textContent?.includes("Forget outcome is uncertain") === true);
    expect(forgetMemoryItem).toHaveBeenCalledTimes(1);
    const actionId = forgetMemoryItem.mock.calls[0]?.[0].actionId;
    await new Promise((resolve) => window.setTimeout(resolve, 0));
    expect(forgetMemoryItem).toHaveBeenCalledTimes(1);

    forgetButtonFor(host, "memory-2").click();
    confirmation = await openConfirmation();
    button(confirmation, "Forget from active recall").click();
    await waitFor(() => forgetMemoryItem.mock.calls.length === 2);
    expect(forgetMemoryItem.mock.calls[1]?.[0].actionId).not.toBe(actionId);

    document.body
      .querySelector<HTMLButtonElement>(
        'button[aria-label="Close module manager"]',
      )
      ?.click();
    await waitFor(
      () =>
        document.body.querySelector<HTMLDialogElement>(".system-module-dialog")
          ?.open === false,
    );
    button(host, "Memory manager").click();
    await waitFor(() => findButton(host, "Forget") !== undefined);
    forgetButtonFor(host, "memory-1").click();
    confirmation = await openConfirmation();
    button(confirmation, "Retry the same forget request").click();
    await waitFor(() => forgetMemoryItem.mock.calls.length === 3);
    expect(forgetMemoryItem.mock.calls[2]?.[0].actionId).toBe(actionId);
  });

  test("recovers a committed-but-response-lost forget after its provider row disappears and the manager reopens", async () => {
    const queryMemoryItems = vi
      .fn<MemoryManagerOperations["queryMemoryItems"]>()
      .mockResolvedValueOnce(memoryPage())
      .mockResolvedValue({ schemaVersion: 1, items: [] });
    const forgetMemoryItem = vi
      .fn<MemoryManagerOperations["forgetMemoryItem"]>()
      .mockRejectedValueOnce(new ApiClientError("response lost", "network"))
      .mockImplementationOnce(async (options) => ({
        schemaVersion: 1,
        memoryId: options.memoryId,
        memoryScopeId: options.memoryScopeId,
        expectedRevision: options.expectedRevision,
        outcome: "already_forgotten",
      }));
    const { host } = await mountBundledMemoryManager({
      queryMemoryItems,
      forgetMemoryItem,
    });
    forgetButtonFor(host, "memory-1").click();
    let confirmation = await openConfirmation();
    button(confirmation, "Forget from active recall").click();
    await waitFor(() => forgetMemoryItem.mock.calls.length === 1);
    const actionId = forgetMemoryItem.mock.calls[0]?.[0].actionId;
    await waitFor(
      () => host.textContent?.includes("Uncertain forget requests") === true,
    );
    expect(findButton(host, "Forget")).toBeUndefined();
    expect(button(host, "Retry / reconcile")).toBeDefined();
    expect(host.textContent).not.toContain(actionId);

    document.body
      .querySelector<HTMLButtonElement>(
        'button[aria-label="Close module manager"]',
      )
      ?.click();
    await waitFor(
      () =>
        document.body.querySelector<HTMLDialogElement>(".system-module-dialog")
          ?.open === false,
    );
    button(host, "Memory manager").click();
    await waitFor(
      () => host.textContent?.includes("Uncertain forget requests") === true,
    );
    expect(findButton(host, "Forget")).toBeUndefined();

    button(host, "Retry / reconcile").click();
    confirmation = await openConfirmation();
    button(confirmation, "Retry the same forget request").click();
    await waitFor(() => forgetMemoryItem.mock.calls.length === 2);
    expect(forgetMemoryItem.mock.calls[1]?.[0].actionId).toBe(actionId);
    await waitFor(
      () => !host.textContent?.includes("Uncertain forget requests"),
    );
    expect(findButton(host, "Retry / reconcile")).toBeUndefined();
  });

  test("refuses a ninth unresolved target before confirmation or raw effect entry", async () => {
    const items = Array.from({ length: 9 }, (_, index) => ({
      memoryId: `memory-${index + 1}`,
      memoryScopeId: "scope-1",
      revision: 2,
      retainedSequence: index + 1,
      text: `Private preference ${index + 1}`,
    }));
    const forgetMemoryItem = vi
      .fn<MemoryManagerOperations["forgetMemoryItem"]>()
      .mockRejectedValue(new ApiClientError("outcome unknown", "http", 503));
    const { host } = await mountBundledMemoryManager({
      queryMemoryItems: vi.fn().mockResolvedValue({
        schemaVersion: 1,
        items,
      }),
      forgetMemoryItem,
    });

    for (const item of items.slice(0, 8)) {
      const forget = forgetButtonFor(host, item.memoryId);
      await waitFor(() => !forget.disabled);
      forget.click();
      const confirmation = await openConfirmation();
      button(confirmation, "Forget from active recall").click();
      await waitFor(
        () => forgetMemoryItem.mock.calls.length === item.retainedSequence,
      );
      await waitFor(
        () => host.textContent?.includes("Forget outcome is uncertain") === true,
      );
    }

    const ninth = forgetButtonFor(host, "memory-9");
    await waitFor(() => !ninth.disabled);
    ninth.click();
    await waitFor(
      () =>
        host.textContent?.includes("Resolve pending forget requests first") ===
        true,
    );
    expect(forgetMemoryItem).toHaveBeenCalledTimes(8);
    expect(host.textContent).toContain("Use a Retry / reconcile control");
    expect(
      Array.from(host.querySelectorAll("button")).filter(
        (candidate) => candidate.textContent?.trim() === "Retry / reconcile",
      ),
    ).toHaveLength(8);
    expect(
      document.body.querySelector<HTMLDialogElement>(
        ".system-module-confirmation-dialog",
      )?.open,
    ).toBe(false);
    expect(
      new Set(
        forgetMemoryItem.mock.calls.map(([request]) => request.actionId),
      ).size,
    ).toBe(8);
  });

  test("invalidating authority while confirmation is pending closes safely without entering the effect", async () => {
    const forgetMemoryItem = vi.fn<MemoryManagerOperations["forgetMemoryItem"]>();
    const systemTrigger = document.createElement("button");
    systemTrigger.textContent = "System";
    document.body.append(systemTrigger);
    const { host, setAuthority } = await mountBundledMemoryManager(
      {
        queryMemoryItems: vi.fn().mockResolvedValue(memoryPage()),
        forgetMemoryItem,
      },
      () => systemTrigger.focus(),
    );
    button(host, "Forget").click();
    const confirmation = await openConfirmation();

    setAuthority(undefined);

    await waitFor(
      () =>
        document.body.querySelector<HTMLDialogElement>(".system-module-dialog")
          ?.open === false,
    );
    await waitFor(() => document.activeElement === systemTrigger);
    expect(forgetMemoryItem).not.toHaveBeenCalled();
    expect(confirmation.open).toBe(false);
    expect(confirmation.textContent).toBe("");
  });

  test("invalidating authority after effect entry aborts the effect without recasting it as cancellation", async () => {
    const effectAborted = vi.fn();
    const forgetMemoryItem = vi
      .fn<MemoryManagerOperations["forgetMemoryItem"]>()
      .mockImplementation(
        (options) =>
          new Promise((_resolve, reject) => {
            options.signal?.addEventListener(
              "abort",
              () => {
                effectAborted();
                reject(new ApiClientError("outcome unknown", "aborted", 503));
              },
              { once: true },
            );
          }),
      );
    const systemTrigger = document.createElement("button");
    systemTrigger.textContent = "System";
    document.body.append(systemTrigger);
    const { host, setAuthority } = await mountBundledMemoryManager(
      {
        queryMemoryItems: vi.fn().mockResolvedValue(memoryPage()),
        forgetMemoryItem,
      },
      () => systemTrigger.focus(),
    );
    button(host, "Forget").click();
    const confirmation = await openConfirmation();
    button(confirmation, "Forget from active recall").click();
    await waitFor(() => forgetMemoryItem.mock.calls.length === 1);

    confirmation.dispatchEvent(
      new Event("cancel", { bubbles: false, cancelable: true }),
    );
    confirmation.click();
    expect(confirmation.open).toBe(true);
    expect(button(confirmation, "Cancel").disabled).toBe(true);
    expect(effectAborted).not.toHaveBeenCalled();
    expect(forgetMemoryItem).toHaveBeenCalledTimes(1);

    setAuthority(undefined);

    await waitFor(() => effectAborted.mock.calls.length === 1);
    await waitFor(() => document.activeElement === systemTrigger);
    expect(forgetMemoryItem).toHaveBeenCalledTimes(1);
    expect(confirmation.open).toBe(false);
    expect(confirmation.textContent).toBe("");
  });
});

function moduleNavigationFixture(options: {
  readonly request?: Partial<SystemModuleOpenRequest>;
  readonly inventory?: PluginInventory;
  readonly inventoryLoading?: boolean;
  readonly safeMode?: boolean;
  readonly authorityAvailable?: boolean;
} = {}) {
  const request = { id: 1, moduleId: "ai.branespace.shell.memory", contributionId: "manager", ...options.request };
  const [moduleRequest, setRequest] = createSignal<SystemModuleOpenRequest>(request);
  const [inventory, setInventory] = createSignal(options.inventory ?? readyInventory());
  const [loading, setLoading] = createSignal(options.inventoryLoading ?? false);
  const runtimeDisposed = vi.fn();
  const loaderInvoked = vi.fn();
  const requestCloseMenu = vi.fn();
  const unavailable = vi.fn();
  const registrations = [registration(runtimeDisposed, () => options.authorityAvailable !== false, loaderInvoked)];
  const host = document.createElement("div");
  document.body.append(host);
  activeDisposers.push(render(() => (
    <SystemModuleHost registrations={registrations} inventory={inventory()}
      inventoryError={undefined} inventoryLoading={loading()} safeMode={options.safeMode ?? false}
      moduleRequest={moduleRequest()} onModuleRequestUnavailable={unavailable}
      onRequestCloseMenu={requestCloseMenu} onRequestRestoreFocus={() => undefined} />
  ), host));
  return { host, request, setRequest, setInventory, setLoading, runtimeDisposed, loaderInvoked, requestCloseMenu, unavailable };
}

async function mountBundledMemoryManager(
  operations: MemoryManagerOperations,
  restoreFocus: () => void = () => undefined,
) {
  const [authority, setAuthority] =
    createSignal<MemoryManagerOperations | undefined>(operations);
  const host = document.createElement("div");
  document.body.append(host);
  activeDisposers.push(
    render(
      () => (
        <SystemModuleHost
          registrations={createBundledSystemModules({
            memoryManager: authority,
          })}
          inventory={readyInventory()}
          inventoryError={undefined}
          inventoryLoading={false}
          safeMode={false}
          onRequestCloseMenu={() => undefined}
          onRequestRestoreFocus={restoreFocus}
        />
      ),
      host,
    ),
  );
  summary(host, "Modules").click();
  button(host, "Memory manager").click();
  await waitFor(
    () =>
      document.body.textContent?.includes("Private preference") === true ||
      document.body.textContent?.includes("Module manager unavailable") === true,
  );
  if (!document.body.textContent?.includes("Private preference")) {
    throw new Error(`Bundled Memory manager failed to open: ${document.body.textContent}`);
  }
  return { host: document.body, setAuthority };
}

function memoryPage() {
  return {
    schemaVersion: 1 as const,
    items: [
      {
        memoryId: "memory-1",
        memoryScopeId: "scope-1",
        revision: 2,
        retainedSequence: 7,
        text: "Private preference",
      },
    ],
  };
}

function twoMemoryPage() {
  return {
    schemaVersion: 1 as const,
    items: [
      ...memoryPage().items,
      {
        memoryId: "memory-2",
        memoryScopeId: "scope-1",
        revision: 2,
        retainedSequence: 8,
        text: "Second private preference",
      },
    ],
  };
}

function forgetButtonFor(root: Element, memoryId: string): HTMLButtonElement {
  const match = root.querySelector<HTMLButtonElement>(
    `button[aria-label="Forget memory ${memoryId} from active recall"]`,
  );
  if (match === null) throw new Error(`Forget button for ${memoryId} was not found.`);
  return match;
}

async function visibleForgetButton(host: HTMLElement): Promise<HTMLButtonElement> {
  await waitFor(() => findButton(host, "Forget") !== undefined);
  return button(host, "Forget");
}

async function openConfirmation(): Promise<HTMLDialogElement> {
  const confirmation = document.body.querySelector<HTMLDialogElement>(
    ".system-module-confirmation-dialog",
  );
  if (confirmation === null) {
    throw new Error("Host confirmation dialog was not found.");
  }
  await waitFor(() => confirmation.open && confirmation.textContent !== "");
  return confirmation;
}

function registration(
  runtimeDisposed: () => void | Promise<void>,
  authorityAvailable: () => boolean = () => true,
  loaderInvoked: () => void = () => undefined,
): BundledSystemModuleRegistration {
  return {
    authorityAvailable,
    authorityUnavailableReason: () =>
      authorityAvailable()
        ? undefined
        : "Trusted Shell authority is unavailable.",
    descriptor: {
      id: "ai.branespace.shell.memory",
      title: "Memory",
      version: "1.0.0",
      apiVersion: 1,
      trust: "bundled-trusted",
      backendPluginDependencies: ["ai.branespace.memory.local_vector"],
      views: [
        {
          id: "manager",
          title: "Memory manager",
          description: "Manage active Memory state.",
          hostId: NATIVE_DOM_HOST_ID,
          placement: "system.module",
        },
      ],
    },
    createLoader: () =>
      async (): Promise<FrontendContributionModule> => {
        loaderInvoked();
        return {
          apiVersion: 1,
          activate() {
            return {
              createView() {
                return {
                  kind: "dom",
                  mount(container) {
                    container.textContent = "Private Memory manager";
                    return {
                      dispose() {
                        container.replaceChildren();
                      },
                    };
                  },
                  dispose() {},
                };
              },
              dispose: runtimeDisposed,
            };
          },
        };
      },
  };
}

function readyInventory(
  overrides: Partial<PluginLifecycleProjection> = {},
): PluginInventory {
  return {
    runtimeGenerationId: "10000000-0000-4000-8000-000000000001",
    sourceDiscoveredCount: 1,
    sourceErrorCount: 0,
    sourceConflictCount: 0,
    lifecycleRecordCount: 1,
    lifecycleError: null,
    activationError: null,
    runtimeSourceErrorCount: 0,
    runtimeSourceConflictCount: 0,
    runtimeLifecycleError: null,
    runtimeActivationError: null,
    runtimeStarted: true,
    activatedRuntimeIdentityOmittedCount: 0,
    activatedRuntimeIdentities: [],
    entries: [
      {
        pluginId: "ai.branespace.memory.local_vector",
        name: "Memory",
        version: "0.2.2",
        sourceDiscovered: true,
        sourceVersion: "0.2.2",
        sourceManifestDigest: `sha256:${"1".repeat(64)}`,
        installed: true,
        lifecycleVersion: "0.2.2",
        lifecycleState: "enabled",
        enabled: true,
        activated: true,
        runtimeLoaded: true,
        preflightState: "eligible",
        preflightBlockers: [],
        runtimeState: "loaded",
        runtimeDetail: "Runtime provider registered.",
        ...overrides,
      },
    ],
  };
}

function summary(root: Element, label: string): HTMLElement {
  const match = Array.from(root.querySelectorAll("summary")).find(
    (candidate) => candidate.textContent?.includes(label),
  );
  if (!(match instanceof HTMLElement)) {
    throw new Error(`Summary ${label} was not found.`);
  }
  return match;
}

function findButton(root: Element, label: string): HTMLButtonElement | undefined {
  return Array.from(root.querySelectorAll("button")).find(
    (candidate) => candidate.textContent?.trim() === label,
  );
}

function button(root: Element, label: string): HTMLButtonElement {
  const match = findButton(root, label);
  if (match === undefined) throw new Error(`Button ${label} was not found.`);
  return match;
}

async function waitFor(predicate: () => boolean, timeoutMs = 1_000) {
  const deadline = performance.now() + timeoutMs;
  while (!predicate()) {
    if (performance.now() > deadline) {
      throw new Error("Timed out waiting for system module state.");
    }
    await new Promise((resolve) => window.setTimeout(resolve, 2));
  }
}

function deferred<T>() {
  let resolve!: (value: T) => void;
  const promise = new Promise<T>((accept) => {
    resolve = accept;
  });
  return { promise, resolve };
}
