import { createSignal } from "solid-js";
import { render } from "solid-js/web";
import { afterEach, describe, expect, test, vi } from "vitest";

import { createBundledSystemModules } from "../../../bootstrap/bundledSystemModules";
import {
  DefaultConnectionCredentialMutationError,
  type DefaultConnectionCredentialOperations,
} from "../../../contracts/connections/defaultConnectionCredential";
import type { PluginInventory } from "../../../contracts/plugins/pluginSystem";
import { SystemModuleHost } from "./SystemModuleHost";

const CONNECTION_TYPE_ID = "ai.branespace.search.brave.connection.account";
const REQUIREMENT_NAME = "api_key";
const activeDisposers: Array<() => void> = [];

describe("Brave Search bundled System Module host", () => {
  afterEach(async () => {
    vi.useRealTimers();
    for (const dispose of activeDisposers.splice(0).reverse()) dispose();
    await new Promise((resolve) => window.setTimeout(resolve, 0));
    document.body.replaceChildren();
    vi.restoreAllMocks();
  });

  test("does not show Brave Search settings when its backend is not installed", () => {
    const operations: DefaultConnectionCredentialOperations = {
      inspectDefaultConnectionCredential: vi.fn(),
      configureDefaultConnectionCredential: vi.fn(),
    };
    const host = document.createElement("div");
    document.body.append(host);
    activeDisposers.push(
      render(
        () => (
          <SystemModuleHost
            registrations={createBundledSystemModules({
              memoryManager: () => undefined,
              defaultConnectionCredentials: () => operations,
            })}
            inventory={emptyInventory()}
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
    expect(findButton(host, "Brave Search settings")).toBeUndefined();
    expect(host.textContent).toContain("No installed module managers");
  });

  test("hides the manager for every incomplete backend lifecycle projection", async () => {
    const [inventory, setInventory] = createSignal(braveInventory());
    const operations: DefaultConnectionCredentialOperations = {
      inspectDefaultConnectionCredential: vi.fn(),
      configureDefaultConnectionCredential: vi.fn(),
    };
    const host = document.createElement("div");
    document.body.append(host);
    activeDisposers.push(
      render(
        () => (
          <SystemModuleHost
            registrations={createBundledSystemModules({
              memoryManager: () => undefined,
              defaultConnectionCredentials: () => operations,
            })}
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
    for (const lifecycleDrift of [
      { installed: false },
      { enabled: false },
      { lifecycleState: "installed" },
      { activated: false },
      { preflightState: "blocked" },
      {
        preflightBlockers: [
          { code: "artifact_drift", detail: "Release bytes drifted." },
        ],
      },
      { runtimeLoaded: false },
      { runtimeState: "failed" },
    ] as const) {
      setInventory(braveInventory(lifecycleDrift));
      await waitFor(
        () => findButton(host, "Brave Search settings") === undefined,
      );
      setInventory(braveInventory());
      await waitFor(
        () => findButton(host, "Brave Search settings") !== undefined,
      );
    }
  });

  test("shows the audited manager for the exact backend and binds only its exact credential", async () => {
    const inspectDefaultConnectionCredential = vi
      .fn<DefaultConnectionCredentialOperations["inspectDefaultConnectionCredential"]>()
      .mockResolvedValue({
        schemaVersion: 1,
        connectionTypeId: CONNECTION_TYPE_ID,
        requirementName: REQUIREMENT_NAME,
        configured: false,
      });
    const configureDefaultConnectionCredential = vi
      .fn<DefaultConnectionCredentialOperations["configureDefaultConnectionCredential"]>()
      .mockResolvedValueOnce({
        schemaVersion: 2,
        connectionTypeId: CONNECTION_TYPE_ID,
        requirementName: REQUIREMENT_NAME,
        configured: true,
        operation: "created",
        managedProfileReconciliation: "required",
      })
      .mockRejectedValueOnce(
        new DefaultConnectionCredentialMutationError(
          "refused",
          "Credential update was refused.",
        ),
      );
    const operations: DefaultConnectionCredentialOperations = {
      inspectDefaultConnectionCredential,
      configureDefaultConnectionCredential,
    };
    const [authority, setAuthority] =
      createSignal<DefaultConnectionCredentialOperations | undefined>(operations);
    const systemTrigger = document.createElement("button");
    systemTrigger.textContent = "System";
    const host = document.createElement("div");
    document.body.append(systemTrigger, host);
    activeDisposers.push(
      render(
        () => (
          <SystemModuleHost
            registrations={createBundledSystemModules({
              memoryManager: () => undefined,
              defaultConnectionCredentials: authority,
            })}
            inventory={braveInventory()}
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
    expect(findButton(host, "Memory manager")).toBeUndefined();
    button(host, "Brave Search settings").click();
    await waitFor(
      () => document.body.textContent?.includes("API key not configured") === true,
    );
    expect(inspectDefaultConnectionCredential).toHaveBeenCalledOnce();
    expect(inspectDefaultConnectionCredential.mock.calls[0]?.[0]).toMatchObject({
      connectionTypeId: CONNECTION_TYPE_ID,
      requirementName: REQUIREMENT_NAME,
    });

    const input = document.body.querySelector<HTMLInputElement>(
      'input[type="password"]',
    );
    if (input === null) throw new Error("Brave Search API key input is missing.");
    input.value = "host-bound-secret";
    button(document.body, "Save API key").click();
    expect(input.value).toBe("");
    await waitFor(() => configureDefaultConnectionCredential.mock.calls.length === 1);
    expect(configureDefaultConnectionCredential.mock.calls[0]?.[0]).toMatchObject({
      connectionTypeId: CONNECTION_TYPE_ID,
      requirementName: REQUIREMENT_NAME,
      secretValue: "host-bound-secret",
    });
    expect(document.body.textContent).not.toContain("host-bound-secret");
    await waitFor(
      () => document.body.textContent?.includes("API key configured") === true,
    );
    expect(document.body.textContent).toContain("profile update required");

    input.value = "definitely-refused-secret";
    button(document.body, "Replace API key").click();
    await waitFor(
      () => document.body.textContent?.includes("API key not saved") === true,
    );
    expect(configureDefaultConnectionCredential).toHaveBeenCalledTimes(2);
    expect(document.body.textContent).toContain("API key configured");
    expect(document.body.textContent).not.toContain("definitely-refused-secret");

    input.value = "unsubmitted-transient-secret";
    setAuthority(undefined);
    await waitFor(
      () =>
        document.body.querySelector<HTMLDialogElement>(
          ".system-module-dialog",
        )?.open === false,
    );
    expect(input.value).toBe("");
    expect(document.body.textContent).not.toContain("unsubmitted-transient-secret");
    expect(button(host, "Brave Search settings").disabled).toBe(true);
  });

  test("aborts a hung credential status inspection at the shared operation deadline", async () => {
    let operationSignal: AbortSignal | undefined;
    const inspectDefaultConnectionCredential = vi
      .fn<DefaultConnectionCredentialOperations["inspectDefaultConnectionCredential"]>()
      .mockImplementation((options) => {
        operationSignal = options.signal;
        return new Promise((_, reject) => {
          options.signal?.addEventListener(
            "abort",
            () => reject(new Error("credential inspection aborted")),
            { once: true },
          );
        });
      });
    const operations: DefaultConnectionCredentialOperations = {
      inspectDefaultConnectionCredential,
      configureDefaultConnectionCredential: vi.fn(),
    };
    const host = document.createElement("div");
    document.body.append(host);
    activeDisposers.push(
      render(
        () => (
          <SystemModuleHost
            registrations={createBundledSystemModules({
              memoryManager: () => undefined,
              defaultConnectionCredentials: () => operations,
            })}
            inventory={braveInventory()}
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

    vi.useFakeTimers();
    summary(host, "Modules").click();
    button(host, "Brave Search settings").click();
    await flushFakeTimersUntil(
      () => inspectDefaultConnectionCredential.mock.calls.length === 1,
    );
    expect(operationSignal?.aborted).toBe(false);

    await vi.advanceTimersByTimeAsync(15_000);
    expect(operationSignal?.aborted).toBe(true);
    await flushFakeTimersUntil(
      () =>
        document.body.textContent?.includes(
          "Configuration status unavailable",
        ) === true,
    );
    expect(inspectDefaultConnectionCredential).toHaveBeenCalledTimes(1);
  });

  test("aborts a hung credential update at the deadline without retrying", async () => {
    let operationSignal: AbortSignal | undefined;
    const configureDefaultConnectionCredential = vi
      .fn<DefaultConnectionCredentialOperations["configureDefaultConnectionCredential"]>()
      .mockImplementation((options) => {
        operationSignal = options.signal;
        return new Promise((_, reject) => {
          options.signal?.addEventListener(
            "abort",
            () => reject(new Error("credential operation aborted")),
            { once: true },
          );
        });
      });
    const operations: DefaultConnectionCredentialOperations = {
      inspectDefaultConnectionCredential: vi.fn().mockResolvedValue({
        schemaVersion: 1,
        connectionTypeId: CONNECTION_TYPE_ID,
        requirementName: REQUIREMENT_NAME,
        configured: false,
      }),
      configureDefaultConnectionCredential,
    };
    const host = document.createElement("div");
    document.body.append(host);
    activeDisposers.push(
      render(
        () => (
          <SystemModuleHost
            registrations={createBundledSystemModules({
              memoryManager: () => undefined,
              defaultConnectionCredentials: () => operations,
            })}
            inventory={braveInventory()}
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
    button(host, "Brave Search settings").click();
    await waitFor(
      () => document.body.textContent?.includes("API key not configured") === true,
    );

    vi.useFakeTimers();
    const input = document.body.querySelector<HTMLInputElement>(
      'input[type="password"]',
    );
    if (input === null) throw new Error("Brave Search API key input is missing.");
    input.value = "deadline-bound-secret";
    button(document.body, "Save API key").click();

    expect(input.value).toBe("");
    expect(configureDefaultConnectionCredential).toHaveBeenCalledTimes(1);
    expect(operationSignal?.aborted).toBe(false);

    await vi.advanceTimersByTimeAsync(15_000);

    expect(operationSignal?.aborted).toBe(true);
    expect(configureDefaultConnectionCredential).toHaveBeenCalledTimes(1);
    expect(document.body.textContent).toContain("outcome is uncertain");
    expect(document.body.textContent).not.toContain("deadline-bound-secret");

    await vi.advanceTimersByTimeAsync(60_000);
    expect(configureDefaultConnectionCredential).toHaveBeenCalledTimes(1);
  });
});

function braveInventory(
  overrides: Partial<PluginInventory["entries"][number]> = {},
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
        pluginId: "ai.branespace.search.brave",
        name: "Brave Search",
        version: "0.1.0",
        sourceDiscovered: true,
        sourceVersion: "0.1.0",
        sourceManifestDigest: `sha256:${"1".repeat(64)}`,
        installed: true,
        lifecycleVersion: "0.1.0",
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

function emptyInventory(): PluginInventory {
  return {
    runtimeGenerationId: "10000000-0000-4000-8000-000000000001",
    sourceDiscoveredCount: 0,
    sourceErrorCount: 0,
    sourceConflictCount: 0,
    lifecycleRecordCount: 0,
    lifecycleError: null,
    activationError: null,
    runtimeSourceErrorCount: 0,
    runtimeSourceConflictCount: 0,
    runtimeLifecycleError: null,
    runtimeActivationError: null,
    runtimeStarted: true,
    activatedRuntimeIdentityOmittedCount: 0,
    activatedRuntimeIdentities: [],
    entries: [],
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
      throw new Error("Timed out waiting for Brave Search System Module state.");
    }
    await new Promise((resolve) => window.setTimeout(resolve, 2));
  }
}

async function flushFakeTimersUntil(predicate: () => boolean) {
  for (let attempt = 0; attempt < 50; attempt += 1) {
    if (predicate()) return;
    await vi.advanceTimersByTimeAsync(0);
    await Promise.resolve();
  }
  throw new Error("Timed out waiting for fake-timer Brave Search state.");
}
