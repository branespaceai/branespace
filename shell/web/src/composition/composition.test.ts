import { describe, expect, test, vi } from "vitest";

import { FrontendModuleCatalog } from "./catalog";
import type {
  FrontendContributionModule,
  FrontendModuleDescriptor,
  FrontendModuleRuntime,
  FrontendViewController,
} from "./contracts";
import { ExtensionRegistry } from "./extensionRegistry";
import {
  FrontendHostRegistry,
  NATIVE_DOM_HOST_ID,
  nativeDomHost,
} from "./hostRegistry";
import { AsyncDisposalStack } from "./lifecycle";
import { LocalUiCommandRegistry } from "./localUiCommandRegistry";
import { FrontendModuleRuntimeManager } from "./moduleRuntime";
import { PresentationRegistry } from "./presentationRegistry";
import { FrontendViewManager } from "./viewManager";

describe("frontend contribution composition boundary", () => {
  test("keeps descriptors inert, loads one module lazily, and mounts independent views", async () => {
    const loadModule = vi.fn(async () => viewModule());
    const harness = createHarness(loadModule);
    const first = harness.views.createView("ai.test.module", "workspace");
    const second = harness.views.createView("ai.test.module", "workspace");

    expect(loadModule).not.toHaveBeenCalled();
    expect(harness.views.activeViewId).toBe(second);

    const firstRoot = document.createElement("div");
    const secondRoot = document.createElement("div");
    harness.views.attachView(first, firstRoot);
    harness.views.attachView(second, secondRoot);
    await waitFor(() =>
      harness.views.snapshot().every((view) => view.state === "mounted"),
    );

    expect(loadModule).toHaveBeenCalledOnce();
    expect(firstRoot.textContent).toBe(first);
    expect(secondRoot.textContent).toBe(second);
    expect(harness.views.activeViewId).toBe(second);

    await harness.views.closeView(first);
    expect(harness.views.snapshot().map((view) => view.instance.id)).toEqual([
      second,
    ]);
    expect(secondRoot.textContent).toBe(second);
    await harness.views.closeAll();
    await harness.modules.disposeAll();
  });

  test("releases an exact view attachment before a development remount", async () => {
    let controllerNumber = 0;
    let resolveFirstDisposal: (() => void) | undefined;
    let firstDisposalStarted = false;
    const firstDisposal = new Promise<void>((resolve) => {
      resolveFirstDisposal = resolve;
    });
    const disposedControllers: number[] = [];
    const harness = createHarness(async () =>
      viewModule({
        controller() {
          controllerNumber += 1;
          const exactControllerNumber = controllerNumber;
          return {
            kind: "dom",
            mount(container) {
              container.textContent = `controller ${exactControllerNumber}`;
            },
            async dispose() {
              if (exactControllerNumber === 1) {
                firstDisposalStarted = true;
                await firstDisposal;
              }
              disposedControllers.push(exactControllerNumber);
            },
          };
        },
      }),
    );
    const viewId = harness.views.createView("ai.test.module", "workspace");
    const originalRoot = document.createElement("div");
    const replacementRoot = document.createElement("div");

    harness.views.attachView(viewId, originalRoot);
    await waitFor(() => harness.views.snapshot()[0]?.state === "mounted");
    harness.views.attachView(viewId, originalRoot);
    expect(() => harness.views.attachView(viewId, replacementRoot)).toThrow(
      `Frontend view ${viewId} is already attached.`,
    );

    await harness.views.detachView(viewId, replacementRoot);
    expect(harness.views.snapshot()[0]?.state).toBe("mounted");
    expect(disposedControllers).toEqual([]);

    const detachment = harness.views.detachView(viewId, originalRoot);
    harness.views.attachView(viewId, replacementRoot);
    await nextTasks();
    expect(firstDisposalStarted).toBe(true);
    expect(controllerNumber).toBe(1);
    expect(harness.views.snapshot()[0]?.state).toBe("loading");

    resolveFirstDisposal?.();
    await detachment;
    await waitFor(() => harness.views.snapshot()[0]?.state === "mounted");
    expect(disposedControllers).toEqual([1]);
    expect(replacementRoot.textContent).toBe("controller 2");
    expect(harness.views.activeViewId).toBe(viewId);

    await harness.views.closeAll();
    expect(disposedControllers).toEqual([1, 2]);
    await harness.modules.disposeAll();
  });

  test("disposes scoped resources in LIFO order and remains idempotent", async () => {
    const order: string[] = [];
    const stack = new AsyncDisposalStack();
    stack.defer(() => {
      order.push("first");
    });
    stack.defer(async () => {
      await Promise.resolve();
      order.push("second");
    });

    await stack.dispose();
    await stack.dispose();
    expect(order).toEqual(["second", "first"]);
  });

  test("reconciles extension contributions in either load order and cleans late mounts", async () => {
    const registry = new ExtensionRegistry();
    const firstContainer = document.createElement("div");
    const mounted: string[] = [];
    const disposed: string[] = [];
    const contribution = registry
      .contributionApi("ai.test.contributor")
      .contribute<{ value: string }>({
        id: "toolbar.action",
        target: "agentic.toolbar/v1",
        mount(container, context) {
          container.textContent = context.getSnapshot().value;
          mounted.push(context.outletInstanceId);
          return {
            dispose() {
              disposed.push(context.outletInstanceId);
            },
          };
        },
      });
    const firstOutlet = registry.outletApi("view.one").createOutlet({
      target: "agentic.toolbar/v1",
      instanceId: "toolbar",
      container: firstContainer,
      cardinality: "many",
      getSnapshot: () => ({ value: "one" }),
    });
    await nextTasks();

    const secondContainer = document.createElement("div");
    const secondOutlet = registry.outletApi("view.two").createOutlet({
      target: "agentic.toolbar/v1",
      instanceId: "toolbar",
      container: secondContainer,
      cardinality: "many",
      getSnapshot: () => ({ value: "two" }),
    });
    await nextTasks();
    expect(mounted).toEqual(["toolbar", "toolbar"]);
    expect(firstContainer.textContent).toBe("one");
    expect(secondContainer.textContent).toBe("two");

    await firstOutlet.dispose();
    expect(disposed).toEqual(["toolbar"]);
    await contribution.dispose();
    await nextTasks();
    expect(disposed).toEqual(["toolbar", "toolbar"]);
    await secondOutlet.dispose();

    let resolveLate: (() => void) | undefined;
    let observedAbort = false;
    let lateDisposed = false;
    const late = registry
      .contributionApi("ai.test.late")
      .contribute({
        id: "late.action",
        target: "agentic.late/v1",
        async mount(_container, context) {
          await new Promise<void>((resolve) => {
            resolveLate = resolve;
          });
          observedAbort = context.abortSignal.aborted;
          return {
            dispose() {
              lateDisposed = true;
            },
          };
        },
      });
    const lateOutlet = registry.outletApi("view.late").createOutlet({
      target: "agentic.late/v1",
      instanceId: "late",
      container: document.createElement("div"),
      cardinality: "many",
      getSnapshot: () => ({}),
    });
    await nextTasks();
    await late.dispose();
    resolveLate?.();
    await nextTasks();
    expect(observedAbort).toBe(true);
    expect(lateDisposed).toBe(true);
    await lateOutlet.dispose();
  });

  test("resolves exact presentations before wildcard fallback and applies decorators", () => {
    const registry = new PresentationRegistry();
    registry.contributionApi("ai.test.spatial").register({
      id: "fallback",
      type: "*",
      context: "satellite",
      priority: 100,
      present: () => ({ title: "fallback" }),
    });
    registry.contributionApi("ai.test.crm").register({
      id: "contact",
      type: "crm.contact",
      context: "satellite",
      priority: 0,
      present: () => ({ title: "Ada" }),
    });
    registry.contributionApi("ai.test.decorator").decorate({
      id: "review",
      type: "crm.contact",
      context: "satellite",
      decorate: () => ({ badges: ["Review"] }),
    });

    expect(
      registry.resolve({
        type: "crm.contact",
        context: "satellite",
        value: { id: "contact.1" },
      }),
    ).toEqual({ title: "Ada", badges: ["Review"] });
  });

  test("rejects ownership conflicts and unknown descriptor API versions", () => {
    const hosts = new FrontendHostRegistry();
    hosts.register("ai.test.first", nativeDomHost);
    expect(() => hosts.register("ai.test.second", nativeDomHost)).toThrow(
      "already has an owner",
    );

    const commands = new LocalUiCommandRegistry();
    commands.registrationApi("ai.test.first").register({
      id: "view.focus",
      title: "Focus",
      execute: () => undefined,
    });
    expect(() =>
      commands.registrationApi("ai.test.second").register({
        id: "view.focus",
        title: "Focus again",
        execute: () => undefined,
      }),
    ).toThrow("already has an owner");

    expect(
      () =>
        new FrontendModuleCatalog([
          {
            descriptor: {
              ...descriptor(),
              apiVersion: 2,
            } as unknown as FrontendModuleDescriptor,
            load: async () => viewModule(),
          },
        ]),
    ).toThrow("descriptor is invalid");

    expect(
      () =>
        new FrontendModuleCatalog([
          {
            descriptor: {
              ...descriptor(),
              views: [
                {
                  ...descriptor().views[0],
                  placement: "plugin.injected.route",
                },
              ],
            } as unknown as FrontendModuleDescriptor,
            load: async () => viewModule(),
          },
        ]),
    ).toThrow("descriptor is invalid");
  });

  test("keeps system module views out of the workspace catalog lane", () => {
    const workspace = descriptor().views[0];
    if (workspace === undefined) throw new Error("Workspace fixture is missing.");
    const catalog = new FrontendModuleCatalog([
      {
        descriptor: {
          ...descriptor(),
          views: [
            workspace,
            {
              id: "manager",
              title: "Manager",
              description: "A bundled system manager.",
              hostId: NATIVE_DOM_HOST_ID,
              placement: "system.module",
            },
          ],
        },
        load: async () => viewModule(),
      },
    ]);

    expect(catalog.listViews().map((view) => view.id)).toEqual(["workspace"]);
    expect(
      catalog.listViews("system.module").map((view) => ({
        id: view.id,
        placement: view.placement,
      })),
    ).toEqual([{ id: "manager", placement: "system.module" }]);
    expect(catalog.findView("ai.test.module", "manager")?.placement).toBe(
      "system.module",
    );
  });

  test("contains missing-host and mount failures to the affected view", async () => {
    const failingModule = viewModule({
      controller() {
        return {
          kind: "dom",
          mount() {
            throw new Error("private mount detail");
          },
          dispose: vi.fn(),
        };
      },
    });
    const harness = createHarness(async () => failingModule);
    const failed = harness.views.createView("ai.test.module", "workspace");
    harness.views.attachView(failed, document.createElement("div"));
    await waitFor(
      () => harness.views.snapshot()[0]?.state === "failed",
    );
    expect(harness.views.snapshot()[0]?.error).toBe(
      "Frontend view unavailable.",
    );

    const missingHostDescriptor = {
      ...descriptor(),
      views: [
        {
          ...descriptor().views[0],
          hostId: "ai.test.missing",
        },
      ],
    };
    const missingHostHarness = createHarness(
      async () => viewModule(),
      missingHostDescriptor,
      false,
    );
    const missing = missingHostHarness.views.createView(
      "ai.test.module",
      "workspace",
    );
    missingHostHarness.views.attachView(
      missing,
      document.createElement("div"),
    );
    await waitFor(
      () => missingHostHarness.views.snapshot()[0]?.state === "failed",
    );
    expect(missingHostHarness.views.snapshot()[0]?.error).toBe(
      "Frontend view unavailable.",
    );
  });

  test("aborts close-during-load and disposes a late controller exactly once", async () => {
    let resolveController:
      | ((controller: FrontendViewController) => void)
      | undefined;
    const disposeController = vi.fn();
    const module = viewModule({
      createView() {
        return new Promise<FrontendViewController>((resolve) => {
          resolveController = resolve;
        });
      },
    });
    const harness = createHarness(async () => module);
    const viewId = harness.views.createView("ai.test.module", "workspace");
    harness.views.attachView(viewId, document.createElement("div"));
    await waitFor(() => resolveController !== undefined);

    await harness.views.closeView(viewId);
    resolveController?.({
      kind: "dom",
      mount() {},
      dispose: disposeController,
    });
    await nextTasks();

    expect(disposeController).toHaveBeenCalledOnce();
    expect(harness.views.snapshot()).toEqual([]);
  });

  test("aborts close-during-mount and disposes late host resources exactly once", async () => {
    let resolveMount: (() => void) | undefined;
    let mountSignal: AbortSignal | undefined;
    const mountDisposed = vi.fn();
    const controllerDisposed = vi.fn();
    const module = viewModule({
      controller() {
        return {
          kind: "dom",
          mount(_container, context) {
            mountSignal = context.abortSignal;
            return new Promise<{ dispose(): void }>((resolve) => {
              resolveMount = () => resolve({ dispose: mountDisposed });
            });
          },
          dispose: controllerDisposed,
        };
      },
    });
    const harness = createHarness(async () => module);
    const viewId = harness.views.createView("ai.test.module", "workspace");
    harness.views.attachView(viewId, document.createElement("div"));
    await waitFor(() => resolveMount !== undefined);

    await harness.views.closeView(viewId);
    await harness.views.closeView(viewId);
    expect(mountSignal?.aborted).toBe(true);
    resolveMount?.();
    await nextTasks();

    expect(mountDisposed).toHaveBeenCalledOnce();
    expect(controllerDisposed).toHaveBeenCalledOnce();
  });

  test("aborts module activation during disposal and cleans a late runtime", async () => {
    let activationSignal: AbortSignal | undefined;
    let resolveRuntime: ((runtime: FrontendModuleRuntime) => void) | undefined;
    const runtimeDisposed = vi.fn();
    const module: FrontendContributionModule = {
      apiVersion: 1,
      activate(context) {
        activationSignal = context.abortSignal;
        return new Promise<FrontendModuleRuntime>((resolve) => {
          resolveRuntime = resolve;
        });
      },
    };
    const harness = createHarness(async () => module);
    const loadResult = harness.modules.load("ai.test.module").then(
      () => "loaded",
      () => "rejected",
    );
    await waitFor(() => resolveRuntime !== undefined);

    const disposal = harness.modules.disposeModule("ai.test.module");
    expect(activationSignal?.aborted).toBe(true);
    resolveRuntime?.({
      createView() {
        throw new Error("must not create after cancellation");
      },
      dispose: runtimeDisposed,
    });

    await disposal;
    expect(await loadResult).toBe("rejected");
    expect(runtimeDisposed).toHaveBeenCalledOnce();
    expect(harness.modules.snapshot()[0]?.state).toBe("unloaded");
  });

  test("safe mode unloads modules and blocks loading until explicitly left", async () => {
    const runtimeDisposed = vi.fn();
    const module = viewModule({ runtimeDisposed });
    const harness = createHarness(async () => module);
    await harness.modules.load("ai.test.module");
    expect(harness.modules.snapshot()[0]?.state).toBe("loaded");

    await harness.modules.enterSafeMode();
    expect(runtimeDisposed).toHaveBeenCalledOnce();
    expect(harness.modules.snapshot()[0]?.state).toBe("unloaded");
    await expect(harness.modules.load("ai.test.module")).rejects.toThrow(
      "safe mode",
    );

    harness.modules.leaveSafeMode();
    await expect(harness.modules.load("ai.test.module")).resolves.toBeDefined();
    await harness.modules.disposeAll();
  });
});

function descriptor(): FrontendModuleDescriptor {
  return {
    id: "ai.test.module",
    title: "Test module",
    version: "1.0.0",
    apiVersion: 1,
    trust: "bundled-trusted",
    backendPluginDependencies: ["ai.test.backend"],
    views: [
      {
        id: "workspace",
        title: "Workspace",
        description: "A bounded test workspace.",
        hostId: NATIVE_DOM_HOST_ID,
      },
    ],
  };
}

function createHarness(
  load: () => Promise<FrontendContributionModule>,
  moduleDescriptor = descriptor(),
  registerNativeHost = true,
) {
  const catalog = new FrontendModuleCatalog([
    { descriptor: moduleDescriptor, load },
  ]);
  const extensions = new ExtensionRegistry();
  const presentations = new PresentationRegistry();
  const uiCommands = new LocalUiCommandRegistry();
  const modules = new FrontendModuleRuntimeManager(
    catalog,
    extensions,
    presentations,
    uiCommands,
  );
  const hosts = new FrontendHostRegistry();
  if (registerNativeHost) {
    hosts.register("ai.branespace.shell", nativeDomHost);
  }
  const views = new FrontendViewManager(modules, hosts, extensions);
  return { catalog, extensions, presentations, uiCommands, modules, hosts, views };
}

function viewModule(
  options: {
    controller?: () => FrontendViewController;
    createView?: () => Promise<FrontendViewController>;
    runtimeDisposed?: () => void;
  } = {},
): FrontendContributionModule {
  return {
    apiVersion: 1,
    activate(): FrontendModuleRuntime {
      return {
        async createView(_contributionId, context) {
          if (options.createView !== undefined) {
            return options.createView();
          }
          if (options.controller !== undefined) {
            return options.controller();
          }
          return {
            kind: "dom",
            mount(container) {
              container.textContent = context.view.id;
            },
            dispose() {},
          };
        },
        dispose() {
          options.runtimeDisposed?.();
        },
      };
    },
  };
}

async function waitFor(predicate: () => boolean, timeoutMs = 1_000) {
  const deadline = performance.now() + timeoutMs;
  while (!predicate()) {
    if (performance.now() > deadline) {
      throw new Error("Timed out waiting for composition state.");
    }
    await new Promise((resolve) => window.setTimeout(resolve, 2));
  }
}

async function nextTasks(): Promise<void> {
  await Promise.resolve();
  await new Promise((resolve) => window.setTimeout(resolve, 0));
  await Promise.resolve();
}
