// @vitest-environment jsdom
import { render } from "solid-js/web";
import { afterEach, beforeEach, describe, expect, test, vi } from "vitest";

import type { AgenticRunDefaultsOperations } from "../contracts/agents/agenticRunDefaults";
import type { PluginInventory } from "../contracts/plugins/pluginSystem";
import { SystemModuleHost } from "../host/system/composition/SystemModuleHost";
import { AGENTIC_SETTINGS_FRONTEND_MODULE_ID } from "../modules/agentic/settings/settingsDescriptor";
import { createBundledSystemModules } from "./bundledSystemModules";

const moduleFactory = vi.hoisted(() => vi.fn(() => ({ apiVersion: 1, activate: vi.fn() })));
vi.mock("../modules/agentic/settings/settingsModule", () => ({ createAgenticSettingsModule: moduleFactory }));
const snapshot = { revision: 7, defaults: {
  computerAllowance: 8, delegationLifetimeSeconds: 600, responseOperators: null,
} } as const;
const disposers: Array<() => void> = [];

describe("Agentic Engine bundled registration", () => {
  beforeEach(() => moduleFactory.mockClear());
  afterEach(() => {
    for (const dispose of disposers.splice(0)) dispose();
    document.body.replaceChildren();
  });

  test("is an explicit compiled contribution with one exact backend dependency", () => {
    const operations = defaultsOperations();
    const registration = agenticRegistration(() => operations);
    expect(registration.descriptor).toMatchObject({
      id: AGENTIC_SETTINGS_FRONTEND_MODULE_ID,
      title: "Agentic Engine",
      trust: "bundled-trusted",
      backendPluginDependencies: ["ai.branespace.core.agentic_engine"],
      views: [{ id: "settings", placement: "system.module" }],
    });
    expect(operations.inspectAgenticRunDefaults).not.toHaveBeenCalled();
    expect(operations.replaceAgenticRunDefaults).not.toHaveBeenCalled();
    expect(createBundledSystemModules({ memoryManager: () => undefined })
      .some((entry) => entry.descriptor.id === AGENTIC_SETTINGS_FRONTEND_MODULE_ID)).toBe(false);
  });

  test("gives the compiled module only two frozen typed methods, never raw transport", async () => {
    const operations = { ...defaultsOperations(), fetch: vi.fn(), grantPermissions: vi.fn() };
    const registration = agenticRegistration(() => operations);
    const facade = await loadFacade(registration);
    expect(Reflect.ownKeys(facade).sort()).toEqual(["inspectAgenticRunDefaults", "replaceAgenticRunDefaults"]);
    expect(Object.isFrozen(facade)).toBe(true);
    expect(facade).not.toBe(operations);
    expect(operations.fetch).not.toHaveBeenCalled();
    expect(operations.grantPermissions).not.toHaveBeenCalled();
  });

  test("dispatches each exact request to the currently bound operations", async () => {
    const first = defaultsOperations();
    const second = defaultsOperations();
    let current: AgenticRunDefaultsOperations | undefined = first;
    const registration = agenticRegistration(() => current);
    const facade = await loadFacade(registration);
    const signal = new AbortController().signal;
    await expect(facade.inspectAgenticRunDefaults({ signal })).resolves.toEqual(snapshot);
    expect(first.inspectAgenticRunDefaults).toHaveBeenCalledExactlyOnceWith({ signal });
    current = second;
    const replacement = { expectedRevision: snapshot.revision, defaults: {
      ...snapshot.defaults, responseOperators: ["fixture.first", "fixture.second", "fixture.first"],
    }, signal };
    await facade.replaceAgenticRunDefaults(replacement);
    expect(first.replaceAgenticRunDefaults).not.toHaveBeenCalled();
    expect(second.replaceAgenticRunDefaults).toHaveBeenCalledExactlyOnceWith(replacement);
  });

  test("authority loss disables availability and refuses every later call before dispatch", async () => {
    const operations = defaultsOperations();
    let current: AgenticRunDefaultsOperations | undefined = operations;
    const registration = agenticRegistration(() => current);
    const facade = await loadFacade(registration);
    expect(registration.authorityAvailable()).toBe(true);
    current = undefined;
    expect(registration.authorityAvailable()).toBe(false);
    expect(registration.authorityUnavailableReason?.()).toContain("unavailable");
    await expect(facade.inspectAgenticRunDefaults()).rejects.toThrow("unavailable");
    await expect(facade.replaceAgenticRunDefaults({
      expectedRevision: snapshot.revision, defaults: snapshot.defaults,
    })).rejects.toMatchObject({ state: "unavailable" });
    expect(operations.inspectAgenticRunDefaults).not.toHaveBeenCalled();
    expect(operations.replaceAgenticRunDefaults).not.toHaveBeenCalled();
    current = operations;
    expect(registration.authorityAvailable()).toBe(true);
  });

  test.each([false, true])("System Modules uses the executable Agentic Engine dependency (loaded=%s)", (loaded) => {
    const registration = agenticRegistration(() => defaultsOperations());
    const host = document.createElement("div");
    document.body.append(host);
    disposers.push(render(() => SystemModuleHost({
      registrations: [registration], inventory: agenticInventory(loaded),
      inventoryError: undefined, inventoryLoading: false, safeMode: false,
      onRequestCloseMenu: () => undefined, onRequestRestoreFocus: () => undefined,
    }), host));
    host.querySelector<HTMLElement>("summary")!.click();
    const entry = Array.from(host.querySelectorAll("button"))
      .find((button) => button.textContent?.includes("Agentic Engine"));
    // A providerless contract steward is installed in both fixtures. It cannot
    // satisfy the manager's executable-runtime dependency by itself.
    if (loaded) expect(entry?.disabled).toBe(false);
    else expect(entry).toBeUndefined();
    expect(moduleFactory).not.toHaveBeenCalled();
  });
});

function defaultsOperations() {
  return {
    inspectAgenticRunDefaults: vi.fn<AgenticRunDefaultsOperations["inspectAgenticRunDefaults"]>().mockResolvedValue(snapshot),
    replaceAgenticRunDefaults: vi.fn<AgenticRunDefaultsOperations["replaceAgenticRunDefaults"]>()
      .mockImplementation(async ({ defaults }) => ({ revision: 8, defaults })),
  };
}
function agenticRegistration(current: () => AgenticRunDefaultsOperations | undefined) {
  return createBundledSystemModules({ memoryManager: () => undefined, agenticRunDefaults: current })
    .find((registration) => registration.descriptor.id === AGENTIC_SETTINGS_FRONTEND_MODULE_ID)!;
}
async function loadFacade(registration: ReturnType<typeof agenticRegistration>): Promise<AgenticRunDefaultsOperations> {
  await registration.createLoader({ requestDestructiveConfirmation: vi.fn() })();
  return (moduleFactory.mock.calls.at(-1) as unknown as [{ operations: AgenticRunDefaultsOperations }])[0].operations;
}

function agenticInventory(loaded: boolean): PluginInventory {
  const common = {
    version: "0.1.0", sourceDiscovered: true, sourceVersion: "0.1.0",
    sourceManifestDigest: `sha256:${"1".repeat(64)}`, installed: true,
    lifecycleVersion: "0.1.0", lifecycleState: "enabled", enabled: true,
    activated: true, preflightState: "eligible", preflightBlockers: [],
    runtimeDetail: null,
  } as const;
  return {
    runtimeGenerationId: "10000000-0000-4000-8000-000000000001",
    sourceDiscoveredCount: loaded ? 2 : 1, sourceErrorCount: 0, sourceConflictCount: 0,
    lifecycleRecordCount: loaded ? 2 : 1, lifecycleError: null, activationError: null,
    runtimeSourceErrorCount: 0, runtimeSourceConflictCount: 0,
    runtimeLifecycleError: null, runtimeActivationError: null, runtimeStarted: true,
    activatedRuntimeIdentityOmittedCount: 0, activatedRuntimeIdentities: [],
    entries: [{ ...common, pluginId: "ai.branespace.core.agent_runtime", name: "Core Agent Runtime",
      runtimeLoaded: false, runtimeState: "skipped_no_runtime_entrypoint" },
      ...(loaded ? [{ ...common, pluginId: "ai.branespace.core.agentic_engine", name: "Core Agentic Engine",
        runtimeLoaded: true, runtimeState: "loaded" }] : [])],
  };
}
