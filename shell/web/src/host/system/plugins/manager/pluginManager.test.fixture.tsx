import { render } from "solid-js/web";
import { vi } from "vitest";

import type { PluginInventory, PluginLifecycleProjection } from "../../../../contracts/plugins/pluginSystem";
import type { PluginRegistryOperations, PluginRegistrySource } from "../../../../contracts/plugins/pluginRegistry";
import { SystemPluginsPanel } from "./SystemPluginsPanel";

/** Shared plugin-manager test data and DOM helpers; each test file disposes its own renders. */
export const disposers: Array<() => void> = [];

export function inventory(entries: PluginLifecycleProjection[]): PluginInventory {
  return {
    runtimeGenerationId: "10000000-0000-4000-8000-000000000001",
    sourceDiscoveredCount: entries.filter((entry) => entry.sourceDiscovered)
      .length,
    sourceErrorCount: 0,
    sourceConflictCount: 0,
    lifecycleRecordCount: entries.filter((entry) => entry.installed === true)
      .length,
    lifecycleError: null,
    activationError: null,
    runtimeSourceErrorCount: 0,
    runtimeSourceConflictCount: 0,
    runtimeLifecycleError: null,
    runtimeActivationError: null,
    runtimeStarted: true,
    activatedRuntimeIdentityOmittedCount: 0,
    activatedRuntimeIdentities: [],
    entries,
  };
}

export function renderPanel(
  host: HTMLElement,
  /** A fixed inventory, or an accessor for one that changes while the panel is open. */
  pluginInventory: PluginInventory | (() => PluginInventory),
  onAction = vi.fn(),
  registryOperations?: PluginRegistryOperations,
  extra: Partial<Parameters<typeof SystemPluginsPanel>[0]> = {},
): void {
  const dispose = render(
    () => (
      <SystemPluginsPanel
        authorityAvailable
        registryOperations={registryOperations}
        inventory={typeof pluginInventory === "function" ? pluginInventory() : pluginInventory}
        error={undefined}
        loading={false}
        busyPluginId={undefined}
        lifecycleError={undefined}
        lifecycleStatus={undefined}
        lifecycleFeedbackPluginId={undefined}
        runtimeVerificationRetryAvailable={false}
        activationConfirmation={undefined}
        onRetryRuntimeVerification={() => undefined}
        onAction={onAction}
        onDismissLifecycleFeedback={vi.fn()}
        {...extra}
      />
    ),
    host,
  );
  disposers.push(dispose);
}

export function registryOperations(
  overrides: Partial<PluginRegistryOperations>,
): PluginRegistryOperations {
  const unexpected = async (): Promise<never> => {
    throw new Error("Unexpected registry operation.");
  };
  return {
    listPluginRegistries: overrides.listPluginRegistries ?? unexpected,
    inspectPluginRegistry: overrides.inspectPluginRegistry ?? unexpected,
    probePluginRegistry: overrides.probePluginRegistry ?? unexpected,
    addPluginRegistry: overrides.addPluginRegistry ?? unexpected,
    updatePluginRegistry: overrides.updatePluginRegistry ?? unexpected,
    deletePluginRegistry: overrides.deletePluginRegistry ?? unexpected,
    listPluginRegistryCatalog:
      overrides.listPluginRegistryCatalog ?? unexpected,
  };
}

export function registrySource(): PluginRegistrySource {
  return {
    sourceId: "source-local",
    kind: "custom",
    registryId: "ai.branespace.registry.local",
    displayName: "Local registry",
    baseUrl: "http://127.0.0.1:5179",
    apiBaseUrl: "http://127.0.0.1:5179/api/registry/v1",
    protocolVersion: "1.0",
    anonymousAccess: true,
    enabled: true,
    priority: 10,
    allowInsecureHttp: true,
    identityDigest: `sha256:${"b".repeat(64)}`,
    revision: "revision-1",
    status: "active",
    createdAt: "2026-01-01T00:00:00Z",
    updatedAt: "2026-01-01T00:00:00Z",
    deletedAt: null,
    acquisitionReady: false,
    acquisitionAvailable: false,
    acquisitionUnavailableReason: "Not available in this milestone.",
    trustedKeys: [],
  };
}

export function catalogPage(
  source: PluginRegistrySource,
  pluginId: string,
  summary: string,
): Awaited<ReturnType<PluginRegistryOperations["listPluginRegistryCatalog"]>> {
  return {
    sourceId: source.sourceId,
    registryId: source.registryId,
    page: 1,
    pageSize: 50,
    total: 1,
    totalPages: 1,
    acquisitionAvailable: false,
    items: [
      {
        pluginId,
        displayName: pluginId,
        summary,
        currentVersion: "1.0.0",
        releaseChannel: "stable",
        publisherId: "ai.branespace.publisher",
        publisherName: "Branespace",
        publisherVerification: "official",
        trustMode: "sandbox-only",
        verification: "official",
        categories: [],
      },
    ],
  };
}

export function deferred<T>(): {
  readonly promise: Promise<T>;
  readonly resolve: (value: T) => void;
} {
  let resolve!: (value: T) => void;
  const promise = new Promise<T>((settle) => {
    resolve = settle;
  });
  return { promise, resolve };
}

export function plugin(
  index: number,
  options: {
    installed?: boolean | null;
    enabled?: boolean;
    activated?: boolean;
    runtimeLoaded?: boolean;
  } = {},
): PluginLifecycleProjection {
  const installed = options.installed === undefined ? false : options.installed;
  const enabled = installed === true ? (options.enabled ?? false) : null;
  const activated = installed === true && (options.activated ?? false);
  const runtimeLoaded = activated && (options.runtimeLoaded ?? false);
  return {
    pluginId: `ai.branespace.example.${index}`,
    name: `Plugin ${index}`,
    version: "1.0.0",
    sourceDiscovered: true,
    sourceVersion: "1.0.0",
    sourceManifestDigest: `sha256:${"a".repeat(64)}`,
    installed,
    lifecycleVersion: installed ? "1.0.0" : null,
    lifecycleState:
      installed === true ? (enabled ? "enabled" : "installed") : null,
    enabled,
    activated,
    runtimeLoaded,
    preflightState: installed && enabled ? "eligible" : "blocked",
    preflightBlockers:
      installed && enabled
        ? []
        : [
            {
              code: installed ? "not_enabled" : "not_installed",
              detail: installed
                ? "Plugin is not enabled."
                : "Plugin is not installed.",
            },
          ],
    runtimeState: runtimeLoaded ? "loaded" : null,
    runtimeDetail: runtimeLoaded ? "Runtime provider registered." : null,
  };
}

/** An activated plugin whose runtime Core verified, once the inventory carries its identity. */
export function healthyPlugin(
  index: number,
  overrides: Partial<PluginLifecycleProjection> = {},
): PluginLifecycleProjection {
  return {
    ...plugin(index, { installed: true, enabled: true, activated: true, runtimeLoaded: true }),
    runtimeReconciliationRequired: false,
    ...overrides,
  };
}

/** An inventory reporting the runtime identity Core loaded for every activated entry. */
export function verifiedInventory(entries: PluginLifecycleProjection[]): PluginInventory {
  return {
    ...inventory(entries),
    activatedRuntimeIdentities: entries
      .filter((entry) => entry.activated && entry.sourceManifestDigest !== null)
      .map((entry) => ({
        pluginId: entry.pluginId,
        manifestDigest: entry.sourceManifestDigest!,
        runtimeArtifactRevision: `sha256:${"c".repeat(64)}`,
      })),
  };
}

export function setInput(element: HTMLInputElement | null, value: string): void {
  if (element === null) throw new Error("Search input was not found.");
  element.value = value;
  element.dispatchEvent(new Event("input", { bubbles: true }));
}

export function button(root: ParentNode, label: string): HTMLButtonElement {
  const found = Array.from(root.querySelectorAll("button")).find(
    (item) => item.textContent?.trim() === label,
  );
  if (found === undefined) throw new Error(`Button not found: ${label}`);
  return found;
}

export function buttonByAriaLabel(root: ParentNode, label: string): HTMLButtonElement {
  const found = root.querySelector<HTMLButtonElement>(
    `button[aria-label="${label}"]`,
  );
  if (found === null) throw new Error(`Button not found: ${label}`);
  return found;
}

export function selectedFilter(root: ParentNode): HTMLInputElement | null {
  return root.querySelector<HTMLInputElement>('.br-segmented input:checked');
}
export function filterInput(root: ParentNode, value: string): HTMLInputElement {
  return root.querySelector<HTMLInputElement>(`.br-segmented input[value="${value}"]`)!;
}
export function openMenu(root: ParentNode, name: string): void {
  buttonByAriaLabel(root, `Actions and details for ${name}`).dispatchEvent(
    new PointerEvent("pointerdown", { button: 0, pointerType: "mouse", bubbles: true }),
  );
}

export function selectMenuItem(root: ParentNode, label: string): void {
  const item = [...root.querySelectorAll<HTMLElement>('[role="menuitem"]')].find((item) => item.textContent?.trim() === label);
  if (!item) throw new Error(`Menu item not found: ${label}`);
  item.focus();
  item.dispatchEvent(new KeyboardEvent("keydown", { key: "Enter", bubbles: true, cancelable: true }));
}

/** Opens the toolbar's "Plugin options" menu and returns the item whose label starts the text. */
export function pluginOption(root: ParentNode, label: string): HTMLElement {
  buttonByAriaLabel(root, "Plugin options").dispatchEvent(
    new PointerEvent("pointerdown", { button: 0, pointerType: "mouse", bubbles: true }),
  );
  const item = [...document.querySelectorAll<HTMLElement>('[role="menuitem"]')]
    .find((candidate) => candidate.textContent?.trim().startsWith(label));
  if (!item) throw new Error(`Plugin option not found: ${label}`);
  return item;
}

/** Chooses an item of the toolbar's "Plugin options" menu, as a keyboard user would. */
export function choosePluginOption(root: ParentNode, label: string): void {
  const item = pluginOption(root, label);
  item.focus();
  item.dispatchEvent(new KeyboardEvent("keydown", { key: "Enter", bubbles: true, cancelable: true }));
}
