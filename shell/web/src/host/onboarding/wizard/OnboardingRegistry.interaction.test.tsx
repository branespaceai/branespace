import { render } from "solid-js/web";
import { afterEach, beforeEach, expect, test, vi } from "vitest";
import type { PluginRegistryCatalogPage, PluginRegistryOperations, PluginRegistryProbe, PluginRegistrySource } from "../../../contracts/plugins/pluginRegistry";
import { OnboardingWizard } from "./OnboardingWizard";
import {
  activeDisposers, buttonByLabel, deferred, onboardingOperations,
  onboardingSnapshot, registryOperations, waitFor,
} from "./onboarding.test.fixture";

beforeEach(() => {
  vi.stubGlobal("ResizeObserver", class { observe() {} unobserve() {} disconnect() {} });
});

afterEach(() => {
  for (const dispose of activeDisposers.splice(0)) dispose();
  vi.unstubAllGlobals();
  document.body.replaceChildren();
});

async function setup(options: { enabled?: boolean; missing?: boolean } = {}) {
  const registries = registryOperations();
  const initial = await registries.listPluginRegistries();
  const source: PluginRegistrySource = {
    ...initial.sources[0]!, kind: "custom", registryId: "ai.branespace.registry.localdev",
    displayName: "Local development registry", baseUrl: "http://127.0.0.1:5179",
    apiBaseUrl: "http://127.0.0.1:5179/api/registry/v1", allowInsecureHttp: true,
  };
  const probe: PluginRegistryProbe = { ...source, registryName: source.displayName };
  let sources: readonly PluginRegistrySource[] = options.enabled === undefined
    ? [] : [{ ...source, enabled: options.enabled }];
  const list = () => ({ ...initial, sources, recommended: {
    kind: "custom" as const, displayName: source.displayName,
    baseUrl: source.baseUrl, allowInsecureHttp: true,
  } });
  const listPluginRegistries = vi.fn().mockImplementation(async () => list());
  const probePluginRegistry = vi.fn().mockResolvedValue(probe);
  const listPluginRegistryCatalog = vi.fn<PluginRegistryOperations["listPluginRegistryCatalog"]>()
    .mockResolvedValue(emptyCatalog(source));
  const addPluginRegistry = vi.fn().mockImplementation(async () => {
    sources = [source];
    return { source, changed: true };
  });
  const updatePluginRegistry = vi.fn().mockImplementation(async () => {
    sources = [source];
    return { source, changed: true };
  });
  const snapshot = onboardingSnapshot();
  const inspectOnboarding = vi.fn().mockResolvedValue(options.missing ? {
    ...snapshot, foundations: [...snapshot.foundations, {
      ...snapshot.foundations[0], pluginId: "ai.branespace.provider.computer.local_macos",
      label: "Local computer resource", sourceDiscovered: false,
    }],
  } : snapshot);
  const host = document.createElement("div");
  document.body.append(host);
  activeDisposers.push(render(() => <OnboardingWizard
    operations={onboardingOperations({ inspectOnboarding })} agenticHost={undefined}
    registryOperations={{ ...registries, listPluginRegistries, probePluginRegistry,
      addPluginRegistry, updatePluginRegistry, listPluginRegistryCatalog }}
  />, host));
  await waitFor(() => document.body.textContent?.includes("Next: Inference"));
  await waitFor(() => document.activeElement === document.body.querySelector("#onboarding-title"));
  return { host: document.body, source, probe, list, inspectOnboarding, listPluginRegistries,
    probePluginRegistry, addPluginRegistry, updatePluginRegistry, listPluginRegistryCatalog };
}

function emptyCatalog(source: PluginRegistrySource): PluginRegistryCatalogPage {
  return { sourceId: source.sourceId, registryId: source.registryId, page: 1, pageSize: 24,
    total: 0, totalPages: 1, acquisitionAvailable: false, items: [] };
}

async function openRegistryMenu(host: HTMLElement): Promise<HTMLButtonElement> {
  const trigger = host.querySelector<HTMLButtonElement>('button[aria-label^="Actions and details for"]')!;
  trigger.dispatchEvent(new PointerEvent("pointerdown", { button: 0, pointerType: "mouse", bubbles: true }));
  await waitFor(() => host.querySelector(".registry-row-menu") !== null);
  await new Promise((resolve) => setTimeout(resolve, 0));
  return trigger;
}

function registryAction(host: HTMLElement, label: string): HTMLElement {
  return Array.from(host.querySelectorAll<HTMLElement>('[role="menuitem"]'))
    .find((item) => item.textContent?.trim() === label)!;
}

async function browseCatalog(host: HTMLElement) {
  const trigger = await openRegistryMenu(host);
  registryAction(host, "Browse catalog").dispatchEvent(new KeyboardEvent("keydown", { key: "Enter", bubbles: true, cancelable: true }));
  await waitFor(() => host.querySelector(".registry-subdialog-layer") !== null);
  await waitFor(() => host.querySelector(".registry-row-menu") === null);
  return { trigger, dialog: host.querySelector<HTMLDivElement>(".registry-subdialog-layer")! };
}

function inferenceVisible(host: HTMLElement): boolean {
  return host.querySelector<HTMLElement>('[aria-labelledby="onboarding-step-inference"]')?.hidden === false;
}

test("Next checks the selected registry and only saves the identity after confirmation", async () => {
  const { host, source, probe, probePluginRegistry, addPluginRegistry } = await setup();
  const checking = deferred<PluginRegistryProbe>();
  probePluginRegistry.mockReturnValueOnce(checking.promise);
  expect(probePluginRegistry).not.toHaveBeenCalled();

  buttonByLabel(document.body, "Next: Inference").click();
  expect(buttonByLabel(document.body, "Checking registry…").disabled).toBe(true);
  expect(buttonByLabel(document.body, "Close").disabled).toBe(true);
  document.body.querySelector('[role="dialog"]')?.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape", bubbles: true, cancelable: true }));
  expect(document.body.querySelector('[role="dialog"].onboarding')).not.toBeNull();
  expect(document.body.querySelector('[role="alertdialog"]')).toBeNull();
  expect(probePluginRegistry).toHaveBeenCalledWith({
    baseUrl: source.baseUrl, allowInsecureHttp: true, signal: expect.any(AbortSignal),
  });
  checking.resolve(probe);
  await waitFor(() => document.body.textContent?.includes("Confirm registry & continue"));
  expect(addPluginRegistry).not.toHaveBeenCalled();
  expect(inferenceVisible(host)).toBe(false);
  expect(document.body.querySelector(".registry-proof")?.textContent).toContain(source.identityDigest);
  expect(document.body.querySelector('[role="alert"]')).toBeNull();

  buttonByLabel(document.body, "Confirm registry & continue").click();
  await waitFor(() => inferenceVisible(host));
  expect(addPluginRegistry).toHaveBeenCalledExactlyOnceWith({
    kind: "custom", baseUrl: source.baseUrl, allowInsecureHttp: true,
    displayName: source.displayName, enabled: true, priority: 0,
    expectedRegistryId: source.registryId, expectedIdentityDigest: source.identityDigest,
    signal: expect.any(AbortSignal),
  });
});

test("a registry failure offers recovery and an explicit Next retries the check", async () => {
  const { host, probePluginRegistry, addPluginRegistry } = await setup();
  probePluginRegistry.mockRejectedValueOnce(new Error("The registry could not be reached."));
  buttonByLabel(document.body, "Next: Inference").click();
  await waitFor(() => document.body.querySelector('[role="alert"]') !== null);
  const alert = document.body.querySelector('[role="alert"]')!;
  expect(alert.classList.contains("br-notice")).toBe(true);
  expect(alert.querySelector("svg")).not.toBeNull();
  expect(alert.textContent).toContain("Check that the selected registry is running");
  expect(inferenceVisible(host)).toBe(false);
  expect(addPluginRegistry).not.toHaveBeenCalled();
  buttonByLabel(document.body, "Next: Inference").click();
  await waitFor(() => document.body.textContent?.includes("Confirm registry & continue"));
  expect(probePluginRegistry).toHaveBeenCalledTimes(2);
});

test("an existing disabled registry is enabled without a duplicate creation", async () => {
  const { host, source, updatePluginRegistry, addPluginRegistry } = await setup({ enabled: false });
  buttonByLabel(document.body, "Next: Inference").click();
  await waitFor(() => document.body.textContent?.includes("Confirm registry & continue"));
  buttonByLabel(document.body, "Confirm registry & continue").click();
  await waitFor(() => inferenceVisible(host));
  expect(updatePluginRegistry).toHaveBeenCalledExactlyOnceWith({
    sourceId: source.sourceId, expectedRevision: source.revision,
    displayName: source.displayName, enabled: true, priority: source.priority,
    signal: expect.any(AbortSignal),
  });
  expect(addPluginRegistry).not.toHaveBeenCalled();
});

test("a different selected registry cannot reuse another enabled source or the local-only choice", async () => {
  const { host, probe, probePluginRegistry } = await setup({ enabled: true });
  buttonByLabel(document.body, "Next: Inference").click();
  expect(inferenceVisible(host)).toBe(true);
  expect(probePluginRegistry).not.toHaveBeenCalled();
  buttonByLabel(document.body, "Back").click();
  buttonByLabel(document.body, "Continue with local plugin sources only").click();
  const custom = document.body.querySelector<HTMLInputElement>('input[value="custom"]')!;
  custom.click();
  const input = document.body.querySelector<HTMLInputElement>('input[type="url"]')!;
  input.value = "https://private.example";
  input.dispatchEvent(new Event("input", { bubbles: true }));
  probePluginRegistry.mockResolvedValueOnce({ ...probe,
    registryId: "private.registry", identityDigest: `sha256:${"c".repeat(64)}`,
    baseUrl: input.value, apiBaseUrl: `${input.value}/api/registry/v1`,
  });
  buttonByLabel(document.body, "Next: Inference").click();
  await waitFor(() => document.body.textContent?.includes("Confirm registry & continue"));
  expect(probePluginRegistry.mock.calls[0]?.[0].baseUrl).toBe("https://private.example");
  expect(inferenceVisible(host)).toBe(false);
});

test("changing the candidate discards the checked identity before it can be confirmed", async () => {
  const { host: _host, probePluginRegistry, addPluginRegistry } = await setup();
  buttonByLabel(document.body, "Next: Inference").click();
  await waitFor(() => document.body.textContent?.includes("Confirm registry & continue"));
  document.body.querySelector<HTMLInputElement>('input[value="custom"]')!.click();
  expect(document.body.querySelector(".registry-proof")).toBeNull();
  buttonByLabel(document.body, "Next: Inference").click();
  expect(document.body.querySelector('[role="alert"]')?.textContent).toContain("Enter the custom registry base URL");
  expect(probePluginRegistry).toHaveBeenCalledTimes(1);
  expect(addPluginRegistry).not.toHaveBeenCalled();
});

test("an uncertain add refetches durable state and never advances or retries the mutation automatically", async () => {
  const { host, addPluginRegistry, listPluginRegistries } = await setup();
  addPluginRegistry.mockRejectedValueOnce(new Error("Connection interrupted."));
  buttonByLabel(document.body, "Next: Inference").click();
  await waitFor(() => document.body.textContent?.includes("Confirm registry & continue"));
  buttonByLabel(document.body, "Confirm registry & continue").click();
  await waitFor(() => document.body.querySelector('[role="alert"]') !== null);
  expect(listPluginRegistries).toHaveBeenCalledTimes(2);
  expect(addPluginRegistry).toHaveBeenCalledTimes(1);
  expect(inferenceVisible(host)).toBe(false);
});

test("missing sources have an actionable warning and can be rechecked without resetting the selected step", async () => {
  const { host, inspectOnboarding } = await setup({ enabled: true, missing: true });
  const warning = document.body.querySelector('.onboarding__notice[data-tone="warning"]')!;
  expect(warning.querySelector("svg")).not.toBeNull();
  expect(warning.textContent).toContain("Local computer resource");
  expect(warning.textContent).toContain("agentic_computer_resource_local/plugins");
  expect(warning.textContent).toContain("--plugin-source-root");
  buttonByLabel(document.body, "Next: Inference").click();
  inspectOnboarding.mockResolvedValueOnce(onboardingSnapshot());
  buttonByLabel(document.body, "Check again").click();
  await waitFor(() => document.body.querySelector('.onboarding__notice[data-tone="warning"]') === null);
  expect(inferenceVisible(host)).toBe(true);
});

test("an enabled identity found after an uncertain save can continue without replaying add", async () => {
  const { host, source, list, addPluginRegistry, listPluginRegistries } = await setup();
  addPluginRegistry.mockRejectedValueOnce(new Error("Connection interrupted."));
  listPluginRegistries.mockResolvedValueOnce({ ...list(), sources: [source] });
  buttonByLabel(document.body, "Next: Inference").click();
  await waitFor(() => document.body.textContent?.includes("Confirm registry & continue"));
  buttonByLabel(document.body, "Confirm registry & continue").click();
  await waitFor(() => document.body.querySelector('[role="alert"]') !== null);
  expect(inferenceVisible(host)).toBe(false);
  buttonByLabel(document.body, "Confirm registry & continue").click();
  await waitFor(() => inferenceVisible(host));
  expect(addPluginRegistry).toHaveBeenCalledTimes(1);
});

test("the simplified dialog exposes accessible close and glass help without a sidebar", async () => {
  const { host: _host } = await setup();
  expect(document.body.querySelector("#onboarding-title")?.textContent).toBe("branespace.ai setup - onboarding Wizard");
  expect(document.body.querySelector('[aria-label="Onboarding progress"]')).toBeNull();
  expect(document.body.textContent).not.toContain("Branespace setup");
  expect(document.body.textContent).not.toContain("Add or enable at least one checked");
  const close = buttonByLabel(document.body, "Close");
  expect(close.textContent).toBe("");
  expect(close.querySelector("svg")).not.toBeNull();
  await waitFor(() => document.activeElement === document.body.querySelector("#onboarding-title"));
  buttonByLabel(document.body, "About onboarding").focus();
  await waitFor(() => document.body.querySelector('.br-frosted[aria-hidden="false"]') !== null);
  expect(document.body.querySelector('.br-frosted[aria-hidden="false"]')?.textContent).toContain("five steps");
  expect(document.body.querySelector('.br-frosted[aria-hidden="false"]')?.getAttribute("data-glass")).toBe("true");
  close.click();
  expect(document.body.querySelector('[role="alertdialog"]')).not.toBeNull();
  buttonByLabel(document.body, "Close setup").click();
  expect(document.body.querySelector('[role="dialog"].onboarding')).toBeNull();
});

test("backdrop clicks leave onboarding open and closing requires explicit confirmation", async () => {
  const { host } = await setup({ enabled: true });
  const dialog = document.body.querySelector<HTMLDivElement>(".onboarding")!;
  await waitFor(() => document.activeElement === document.body.querySelector("#onboarding-title"));
  document.querySelector(".br-overlay")!.dispatchEvent(new MouseEvent("pointerdown", { bubbles: true }));
  expect(dialog.isConnected).toBe(true);
  expect(document.body.querySelector('[role="alertdialog"]')).toBeNull();

  buttonByLabel(document.body, "Next: Inference").click();
  const close = buttonByLabel(document.body, "Close");
  close.focus();
  close.click();
  const confirmation = document.body.querySelector<HTMLDivElement>('[role="alertdialog"]')!;
  expect(confirmation.isConnected).toBe(true);
  await waitFor(() => document.activeElement === buttonByLabel(document.body, "Continue setup"));
  confirmation.click();
  expect(confirmation.isConnected).toBe(true);
  expect(dialog.isConnected).toBe(true);

  buttonByLabel(document.body, "Continue setup").click();
  await waitFor(() => document.activeElement === close);
  expect(document.body.querySelector('[role="alertdialog"]')).toBeNull();
  expect(inferenceVisible(host)).toBe(true);
  close.click();
  buttonByLabel(document.body, "Close setup").click();
  expect(dialog.isConnected).toBe(false);
  expect(document.querySelector(".onboarding")).toBeNull();
});

test("Escape requests confirmation and cancelling the confirmation keeps setup open", async () => {
  const { host: _host } = await setup();
  const dialog = document.body.querySelector<HTMLDivElement>(".onboarding")!;
  const dismissEvent = () => new KeyboardEvent("keydown", { key: "Escape", cancelable: true, bubbles: true });
  const cancel = dismissEvent();
  dialog.dispatchEvent(cancel);
  expect(dialog.isConnected).toBe(true);
  const confirmation = document.body.querySelector<HTMLDivElement>('[role="alertdialog"]')!;
  const cancelConfirmation = dismissEvent();
  confirmation.dispatchEvent(cancelConfirmation);
  expect(document.body.querySelector('[role="alertdialog"]')).toBeNull();
  expect(dialog.isConnected).toBe(true);
});

test("the registry row menu remains inside the modal and dismisses independently", async () => {
  const { host } = await setup({ enabled: true });
  const dialog = document.body.querySelector<HTMLDivElement>(".onboarding")!;
  const trigger = await openRegistryMenu(host);
  const menu = document.body.querySelector('[role="menu"]')!;
  expect(menu).not.toBeNull();
  expect(dialog.contains(menu)).toBe(true);
  expect(document.body.querySelector(".registry-inventory__scroll")?.contains(menu)).toBe(false);
  registryAction(host, "Edit source").dispatchEvent(new KeyboardEvent("keydown", { key: "Escape", bubbles: true, cancelable: true }));
  await waitFor(() => document.body.querySelector('[role="menu"]') === null);
  await waitFor(() => document.activeElement === trigger);
  expect(document.body.querySelector('[role="alertdialog"]')).toBeNull();
  expect(dialog.isConnected).toBe(true);

  await openRegistryMenu(host);
  dialog.dispatchEvent(new PointerEvent("pointerdown", { bubbles: true }));
  dialog.click();
  await waitFor(() => document.body.querySelector('[role="menu"]') === null);
  expect(document.body.querySelector('[role="alertdialog"]')).toBeNull();
  expect(dialog.isConnected).toBe(true);
});

test("registry details are read-only and only appear in the keyboard-accessible submenu", async () => {
  const { host, source } = await setup({ enabled: true });
  expect(document.body.querySelector(".onboarding-registry-table .registry-source-icon")).toBeNull();
  await openRegistryMenu(host);
  expect(document.body.querySelector(".registry-row-details")).toBeNull();
  expect(document.body.querySelector(".registry-row-menu")?.textContent).not.toContain(source.identityDigest);
  const details = registryAction(host, "Details");
  details.focus();
  details.dispatchEvent(new KeyboardEvent("keydown", { key: "ArrowRight", bubbles: true, cancelable: true }));
  await waitFor(() => document.body.querySelector(".registry-row-details") !== null);
  const submenu = document.body.querySelector<HTMLElement>(".registry-row-details")!;
  expect(submenu.textContent).toContain(source.identityDigest);
  expect(submenu.textContent).toContain(source.revision);
  expect(submenu.querySelector("button, input, [role=menuitem]")).toBeNull();
  submenu.dispatchEvent(new KeyboardEvent("keydown", { key: "ArrowLeft", bubbles: true, cancelable: true }));
  await waitFor(() => document.body.querySelector(".registry-row-details") === null);
  expect(document.activeElement).toBe(details);
  expect(document.body.querySelector(".registry-row-menu")).not.toBeNull();
  expect(document.body.querySelector('[role="alertdialog"]')).toBeNull();
});

test("catalog browsing opens a separate dialog with search and returns to the wizard", async () => {
  const { host, source, listPluginRegistryCatalog } = await setup({ enabled: true });
  expect(listPluginRegistryCatalog).not.toHaveBeenCalled();
  const { dialog, trigger } = await browseCatalog(host);
  await waitFor(() => dialog.querySelector(".registry-catalog") !== null);
  expect(dialog.isConnected).toBe(true);
  expect(dialog.querySelector(".registry-catalog")?.closest('[role="dialog"]')).toBe(dialog);
  expect(dialog.textContent).toContain(`${source.displayName} catalog`);
  const close = buttonByLabel(dialog, `Close ${source.displayName} catalog`);
  await waitFor(() => document.activeElement === close);
  const search = dialog.querySelector<HTMLInputElement>('input')!;
  search.value = "nonexistent";
  search.dispatchEvent(new Event("input", { bubbles: true }));
  dialog.querySelector("form")!.dispatchEvent(new Event("submit", { bubbles: true, cancelable: true }));
  await waitFor(() => listPluginRegistryCatalog.mock.calls.length === 2);
  expect(listPluginRegistryCatalog).toHaveBeenLastCalledWith({
    sourceId: source.sourceId, page: 1, pageSize: 24, query: "nonexistent", signal: expect.any(AbortSignal),
  });
  await waitFor(() => dialog.textContent?.includes("No plugins match this search."));
  dialog.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape", bubbles: true, cancelable: true }));
  await waitFor(() => !dialog.isConnected);
  await waitFor(() => document.activeElement === trigger);
  expect(document.body.querySelector<HTMLDivElement>(".onboarding")?.hasAttribute("data-expanded") ?? false).toBe(true);
  expect(document.body.querySelector('[role="alertdialog"]')).toBeNull();
});

test("closing a loading catalog aborts its read and ignores a late result after reopening", async () => {
  const { host, source, listPluginRegistryCatalog } = await setup({ enabled: true });
  const stale = deferred<PluginRegistryCatalogPage>();
  const current = deferred<PluginRegistryCatalogPage>();
  listPluginRegistryCatalog.mockReturnValueOnce(stale.promise).mockReturnValueOnce(current.promise);
  const first = await browseCatalog(host);
  expect(first.dialog.textContent).toContain("Loading catalog from Core");
  const staleSignal = listPluginRegistryCatalog.mock.calls[0]![0].signal;
  buttonByLabel(first.dialog, `Close ${source.displayName} catalog`).click();
  await waitFor(() => !first.dialog.isConnected);
  await waitFor(() => document.activeElement === first.trigger);
  expect(staleSignal?.aborted).toBe(true);
  const second = await browseCatalog(host);
  stale.resolve({ ...emptyCatalog(source), total: 99 });
  await Promise.resolve();
  expect(second.dialog.textContent).not.toContain("99 plugins");
  expect(second.dialog.textContent).toContain("Loading catalog from Core");
  current.resolve(emptyCatalog(source));
  await waitFor(() => second.dialog.textContent?.includes("0 plugins"));
  expect(listPluginRegistryCatalog).toHaveBeenCalledTimes(2);
});

test("catalog errors stay inside the dialog, support retry, and do not block registry readiness", async () => {
  const { host, source, listPluginRegistryCatalog } = await setup({ enabled: true });
  listPluginRegistryCatalog.mockRejectedValueOnce(new Error("Registry unavailable."));
  const { dialog } = await browseCatalog(host);
  await waitFor(() => dialog.querySelector('[role="alert"]') !== null);
  expect(dialog.textContent).toContain("Catalog could not be loaded");
  expect(dialog.textContent).toContain("use Search to retry");
  buttonByLabel(dialog, "Search").click();
  await waitFor(() => dialog.textContent?.includes("0 plugins"));
  expect(dialog.querySelector('[role="alert"]')).toBeNull();
  buttonByLabel(dialog, `Close ${source.displayName} catalog`).click();
  await waitFor(() => !dialog.isConnected);
  expect(document.body.querySelector('[role="alert"]')).toBeNull();
  buttonByLabel(document.body, "Next: Inference").click();
  expect(inferenceVisible(host)).toBe(true);
});

test("closing the catalog preserves an unfinished registry edit", async () => {
  const { host, source } = await setup({ enabled: true });
  await openRegistryMenu(host);
  registryAction(host, "Edit source").dispatchEvent(new KeyboardEvent("keydown", { key: "Enter", bubbles: true }));
  const name = document.body.querySelector<HTMLInputElement>('[aria-label="Registry display name"]')!;
  name.value = "My registry draft";
  name.dispatchEvent(new Event("input", { bubbles: true }));
  await waitFor(() => document.body.querySelector(".registry-row-menu") === null);
  const { dialog } = await browseCatalog(host);
  buttonByLabel(dialog, `Close ${source.displayName} catalog`).click();
  await waitFor(() => !dialog.isConnected);
  expect(name.isConnected).toBe(true);
  expect(name.value).toBe("My registry draft");
});
