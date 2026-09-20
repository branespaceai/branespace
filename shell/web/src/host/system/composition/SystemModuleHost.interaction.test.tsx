import { createSignal } from "solid-js";
import { render } from "solid-js/web";
import { afterEach, describe, expect, test, vi } from "vitest";

import type { FrontendContributionModule } from "../../../composition/contracts";
import { NATIVE_DOM_HOST_ID } from "../../../composition/hostRegistry";
import type { BundledSystemModuleRegistration, SystemModuleOpenRequest } from "../../../composition/systemModules";
import type {
  PluginInventory,
  PluginLifecycleProjection,
} from "../../../contracts/plugins/pluginSystem";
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
    await waitFor(() => document.body.textContent?.includes("Private Example manager") === true);
    expect(current.host.querySelector<HTMLDetailsElement>(".system-menu__modules")?.open).toBe(false);
    expect(current.loaderInvoked).toHaveBeenCalledOnce();
    expect(current.requestCloseMenu).toHaveBeenCalledOnce();
    expect(current.unavailable).not.toHaveBeenCalled();
    expect(document.querySelector("#system-module-dialog-title")?.textContent).toBe("Example manager");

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
    await waitFor(() => document.body.textContent?.includes("Private Example manager") === true);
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
    await waitFor(() => document.body.textContent?.includes("Private Example manager") === true);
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
    expect(button(host, "Example manager").getAttribute("role")).toBeNull();

    summary(host, "Modules").click();
    button(host, "Example manager").click();
    await waitFor(
      () =>
        document.body
          .querySelector(".system-module-dialog__mount")
          ?.textContent?.includes("Private Example manager") === true,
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
    expect(findButton(host, "Example manager")).toBeUndefined();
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
    button(host, "Example manager").click();
    await waitFor(
      () =>
        document.body
          .querySelector(".system-module-dialog__mount")
          ?.textContent?.includes("Private Example manager") === true,
    );
    expect(loaderInvoked).toHaveBeenCalledTimes(1);

    button(host, "Example manager").click();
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

    await waitFor(() => findButton(host, "Example manager") === undefined);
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
    button(host, "Example manager").click();

    await waitFor(() => findButton(host, "Example manager") === undefined);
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
    expect(findButton(host, "Example manager")).toBeUndefined();

    setInventoryError(undefined);
    setInventory(readyInventory());
    await waitFor(() => findButton(host, "Example manager") !== undefined);
    button(host, "Example manager").click();
    await waitFor(
      () =>
        document.body
          .querySelector(".system-module-dialog__mount")
          ?.textContent?.includes("Private Example manager") === true,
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
    button(host, "Example manager").click();
    await waitFor(
      () =>
        document.body
          .querySelector(".system-module-dialog__mount")
          ?.textContent?.includes("Private Example manager") === true,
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
    expect(button(host, "Example manager").disabled).toBe(true);
    expect(host.textContent).toContain("Trusted Shell authority is unavailable");
    await waitFor(() => document.activeElement === systemTrigger);
  });

});

function moduleNavigationFixture(options: {
  readonly request?: Partial<SystemModuleOpenRequest>;
  readonly inventory?: PluginInventory;
  readonly inventoryLoading?: boolean;
  readonly safeMode?: boolean;
  readonly authorityAvailable?: boolean;
} = {}) {
  const request = { id: 1, moduleId: "example.shell.feature", contributionId: "manager", ...options.request };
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
      id: "example.shell.feature",
      title: "Example",
      version: "1.0.0",
      apiVersion: 1,
      trust: "bundled-trusted",
      backendPluginDependencies: ["example.feature"],
      views: [
        {
          id: "manager",
          title: "Example manager",
          description: "Manage active Example state.",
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
                    container.textContent = "Private Example manager";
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
        pluginId: "example.feature",
        name: "Example",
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
