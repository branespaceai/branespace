import { createSignal, type Accessor } from "solid-js";
import { render } from "solid-js/web";
import { afterEach, beforeEach, describe, expect, test, vi } from "vitest";
import {
  BrowserBindingClientError,
  type BrowserBindingInventoryItem,
  type BrowserBindingOperations,
} from "../../../bridge/governance/authority/browserBindingClient";
import { SystemBrowsersPanel } from "./SystemBrowsersPanel";

const CURRENT_BINDING_ID = "10000000-0000-4000-8000-000000000001";
const OTHER_BINDING_ID = "20000000-0000-4000-8000-000000000001";
const CURRENT_SHORT_ID = "10000000…0001";
const OTHER_SHORT_ID = "20000000…0001";
const PAIRING_URL =
  `http://127.0.0.1:49152/#branespace_handoff=${"a".repeat(43)}` +
  `&branespace_presenter_handoff=${"b".repeat(43)}`;
const disposers: Array<() => void> = [];

beforeEach(() => {
  vi.stubGlobal("ResizeObserver", class { observe() {} unobserve() {} disconnect() {} });
  vi.spyOn(window, "scrollTo").mockImplementation(() => {});
});
afterEach(() => {
  for (const dispose of disposers.splice(0)) dispose();
  document.body.replaceChildren();
  Reflect.deleteProperty(navigator, "clipboard");
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

describe("System paired-browsers panel", () => {
  test("lists active pairings, identifies this browser and puts the count below the table", async () => {
    const operations = browserOperations();
    const host = mount(operations);
    await waitFor(() => host.textContent?.includes(CURRENT_SHORT_ID));
    expect(host.textContent).toContain(OTHER_SHORT_ID);
    expect(host.querySelector("tr[data-current]")?.textContent).toContain("This browser");
    expect(host.textContent).not.toContain(CURRENT_BINDING_ID);
    const count = requiredElement(host, ".browser-bindings-manager__count");
    expect(count.textContent).toBe("Paired browsers: 2");
    expect(host.querySelector("table")!.compareDocumentPosition(count) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    expect(operations.listBrowserBindings).toHaveBeenCalledOnce();
  });

  test("refreshes with an in-button spinner and keeps the existing inventory visible", async () => {
    const next = deferred<readonly BrowserBindingInventoryItem[]>();
    const listBrowserBindings = vi.fn<BrowserBindingOperations["listBrowserBindings"]>()
      .mockResolvedValueOnce([binding()]).mockImplementationOnce(() => next.promise);
    const host = mount(browserOperations({ listBrowserBindings }));
    await waitFor(() => host.textContent?.includes(CURRENT_SHORT_ID));
    const refresh = button(host, "Refresh paired browsers");
    refresh.click();
    await waitFor(() => listBrowserBindings.mock.calls.length === 2);
    expect(refresh.getAttribute("aria-busy")).toBe("true");
    expect(refresh.querySelector(".ui-async-button__spinner")).not.toBeNull();
    expect(refresh.disabled).toBe(true);
    expect(host.textContent).toContain(CURRENT_SHORT_ID);
    expect(host.querySelector(".ui-loading-indicator--linear")).toBeNull();
    next.resolve([binding(), binding(OTHER_BINDING_ID)]);
    await waitFor(() => host.textContent?.includes(OTHER_SHORT_ID));
    expect(refresh.getAttribute("aria-busy")).toBe("false");
  });

  test("shows full facts in the shared details grid and restores focus after closing", async () => {
    const host = mount(browserOperations());
    await waitFor(() => host.textContent?.includes(CURRENT_SHORT_ID));
    const trigger = button(row(host, CURRENT_SHORT_ID), "Browser details");
    trigger.focus(); trigger.click();
    const dialog = requiredElement(document, '[role="dialog"]');
    expect(dialog.textContent).toContain(CURRENT_BINDING_ID);
    expect(dialog.textContent).toContain("http://127.0.0.1:49152");
    expect(dialog.textContent).toContain("shell.browser_binding_credential.ecdsa_p256.v2");
    expect(dialog.querySelector(".ui-key-value-table[data-compact]")).not.toBeNull();
    await waitFor(() => document.activeElement === button(dialog, "Close browser details"));
    button(dialog, "Close browser details").click();
    await waitFor(() => document.querySelector('[role="dialog"]') === null);
    await waitFor(() => document.activeElement === trigger);
  });

  test("includes revoked profiles only on request and offers details without a revoke action", async () => {
    const host = mount(browserOperations({ listBrowserBindings: vi.fn(async () => [binding(), binding(OTHER_BINDING_ID, {
      lifecycleState: "revoked", revokedAt: "2026-09-05T12:05:00.000000Z", lastUsedAt: undefined,
    })]) }));
    await waitFor(() => host.textContent?.includes(CURRENT_SHORT_ID));
    expect(host.textContent).not.toContain(OTHER_SHORT_ID);
    requiredElement<HTMLLabelElement>(host, ".br-checkbox label").click();
    expect(host.textContent).toContain(OTHER_SHORT_ID);
    const revoked = row(host, OTHER_SHORT_ID);
    expect(revoked.textContent).toContain("Revoked");
    expect(revoked.textContent).toContain("Never");
    expect(findButton(revoked, "Revoke browser access")).toBeUndefined();
    button(revoked, "Browser details").click();
    expect(document.querySelector('[role="dialog"]')?.textContent).toContain("Revoked");
    expect(document.querySelector('[role="dialog"]')?.textContent).toContain(new Date("2026-09-05T12:05:00Z").toLocaleString());
  });

  test("opens pairing without creating a link, allows keyboard target selection and cancels safely", async () => {
    const operations = browserOperations();
    const host = mount(operations);
    await waitFor(() => host.textContent?.includes(CURRENT_SHORT_ID));
    button(host, "Pair browser").click();
    const dialog = requiredElement(document, '[role="dialog"]');
    expect(dialog.textContent).toContain("grants access to your Branespace workspace");
    await chooseTarget("firefox");
    expect(button(dialog, "Pairing target").textContent).toContain("Firefox");
    expect(operations.pairBrowserProfile).not.toHaveBeenCalled();
    button(dialog, "Cancel").click();
    expect(document.querySelector('[role="dialog"]')).toBeNull();
    expect(operations.pairBrowserProfile).not.toHaveBeenCalled();
  });

  test("copies the selected one-time link without rendering or retaining it in the DOM", async () => {
    const writeText = clipboard();
    const operations = browserOperations();
    const host = mount(operations);
    await waitFor(() => host.textContent?.includes(CURRENT_SHORT_ID));
    button(host, "Pair browser").click();
    await chooseTarget("safari");
    button(document, "Copy one-time pairing link").click();
    await waitFor(() => writeText.mock.calls.length === 1);
    expect(operations.pairBrowserProfile).toHaveBeenCalledWith("safari");
    expect(writeText).toHaveBeenCalledWith(PAIRING_URL);
    await waitFor(() => host.textContent?.includes("one-time pairing link was copied for Safari"));
    expect(document.querySelector('[role="dialog"]')).toBeNull();
    expect(host.querySelector('[role="status"]')?.textContent).toContain("before");
    expect(document.body.innerHTML).not.toContain(PAIRING_URL);
  });

  test("shows copy progress in its button and prevents duplicate requests or dismissal while pending", async () => {
    clipboard();
    const pending = deferred<Awaited<ReturnType<BrowserBindingOperations["pairBrowserProfile"]>>>();
    const operations = browserOperations({ pairBrowserProfile: vi.fn(() => pending.promise) });
    const host = mount(operations);
    await waitFor(() => host.textContent?.includes(CURRENT_SHORT_ID));
    button(host, "Pair browser").click();
    const copy = button(document, "Copy one-time pairing link");
    copy.click(); copy.click();
    expect(copy.getAttribute("aria-busy")).toBe("true");
    expect(copy.disabled).toBe(true);
    expect(copy.querySelector(".ui-async-button__spinner:not([hidden])")).not.toBeNull();
    expect(button(document, "Close browser pairing").disabled).toBe(true);
    expect(operations.pairBrowserProfile).toHaveBeenCalledOnce();
    pending.resolve(await browserOperations().pairBrowserProfile("default"));
    await waitFor(() => document.querySelector('[role="dialog"]') === null);
  });

  test("does not create a pairing link when clipboard access is unavailable", async () => {
    const operations = browserOperations();
    const host = mount(operations);
    await waitFor(() => host.textContent?.includes(CURRENT_SHORT_ID));
    button(host, "Pair browser").click();
    button(document, "Copy one-time pairing link").click();
    expect(operations.pairBrowserProfile).not.toHaveBeenCalled();
    expect(document.querySelector('[role="alert"]')?.textContent).toContain("Clipboard access is unavailable");
  });

  test("shows a pairing request failure in the dialog and does not copy or retry", async () => {
    const writeText = clipboard();
    const operations = browserOperations({ pairBrowserProfile: vi.fn().mockRejectedValue(new BrowserBindingClientError("transport_failure")) });
    const host = mount(operations);
    await waitFor(() => host.textContent?.includes(CURRENT_SHORT_ID));
    button(host, "Pair browser").click();
    button(document, "Copy one-time pairing link").click();
    await waitFor(() => document.querySelector('[role="alert"]') !== null);
    expect(document.querySelector('[role="alert"]')?.textContent).toContain("could not confirm the request");
    expect(operations.pairBrowserProfile).toHaveBeenCalledOnce();
    expect(writeText).not.toHaveBeenCalled();
    expect(document.querySelector('[role="dialog"]')).not.toBeNull();
  });

  test("reports clipboard rejection without revealing the link or automatically creating another", async () => {
    clipboard(vi.fn().mockRejectedValue(new Error(PAIRING_URL)));
    const operations = browserOperations();
    const host = mount(operations);
    await waitFor(() => host.textContent?.includes(CURRENT_SHORT_ID));
    button(host, "Pair browser").click();
    button(document, "Copy one-time pairing link").click();
    await waitFor(() => document.querySelector('[role="alert"]')?.textContent?.includes("created, but could not be copied"));
    expect(operations.pairBrowserProfile).toHaveBeenCalledOnce();
    expect(document.body.innerHTML).not.toContain(PAIRING_URL);
  });

  test("cancels revocation without changing access, then revokes only the explicitly confirmed profile", async () => {
    const listBrowserBindings = vi.fn<BrowserBindingOperations["listBrowserBindings"]>()
      .mockResolvedValueOnce([binding(), binding(OTHER_BINDING_ID)])
      .mockResolvedValueOnce([binding(), binding(OTHER_BINDING_ID, { lifecycleState: "revoked" })]);
    const operations = browserOperations({ listBrowserBindings });
    const host = mount(operations);
    await waitFor(() => host.textContent?.includes(OTHER_SHORT_ID));
    button(row(host, OTHER_SHORT_ID), "Revoke browser access").click();
    expect(operations.revokeBrowserBinding).not.toHaveBeenCalled();
    let dialog = requiredElement(document, '[role="alertdialog"]');
    expect(dialog.textContent).toContain(OTHER_SHORT_ID);
    expect(dialog.textContent).not.toContain("This is your current browser");
    button(dialog, "Cancel").click();
    expect(operations.revokeBrowserBinding).not.toHaveBeenCalled();
    button(row(host, OTHER_SHORT_ID), "Revoke browser access").click();
    dialog = requiredElement(document, '[role="alertdialog"]');
    button(dialog, "Revoke access").click();
    await waitFor(() => listBrowserBindings.mock.calls.length === 2);
    expect(operations.revokeBrowserBinding).toHaveBeenCalledWith(OTHER_BINDING_ID, "user_requested");
    await waitFor(() => !host.textContent?.includes(OTHER_SHORT_ID) || host.querySelectorAll("tbody tr").length === 1);
    expect(host.querySelector('[role="status"]')?.textContent).toContain("was revoked");
    expect(document.querySelector('[role="alertdialog"]')).toBeNull();
  });

  test("warns about disconnecting this browser and stops management after self-revocation", async () => {
    const operations = browserOperations();
    const host = mount(operations);
    await waitFor(() => host.textContent?.includes(CURRENT_SHORT_ID));
    button(row(host, CURRENT_SHORT_ID), "Revoke browser access").click();
    const dialog = requiredElement(document, '[role="alertdialog"]');
    expect(dialog.textContent).toContain("You will be disconnected in this browser");
    expect(dialog.textContent).toContain("saved conversations and settings will remain");
    button(dialog, "Revoke access").click();
    await waitFor(() => button(host, "Pair browser").disabled);
    await waitFor(() => host.textContent?.includes("no active browser binding"));
    expect(operations.revokeBrowserBinding).toHaveBeenCalledWith(CURRENT_BINDING_ID, "user_requested");
    expect(operations.listBrowserBindings).toHaveBeenCalledOnce();
  });

  test("reports an uncertain revocation with recovery guidance and never retries automatically", async () => {
    const operations = browserOperations({ revokeBrowserBinding: vi.fn().mockRejectedValue(new BrowserBindingClientError("transport_failure")) });
    const host = mount(operations);
    await waitFor(() => host.textContent?.includes(OTHER_SHORT_ID));
    button(row(host, OTHER_SHORT_ID), "Revoke browser access").click();
    button(document, "Revoke access").click();
    await waitFor(() => document.querySelector('[role="alert"]') !== null);
    expect(document.querySelector('[role="alert"]')?.textContent).toContain("check whether access was revoked");
    expect(operations.revokeBrowserBinding).toHaveBeenCalledOnce();
    expect(host.querySelector('.ui-alert[role="status"]')).toBeNull();
  });

  test("keeps revocation progress in the confirming button and blocks duplicate requests", async () => {
    const pending = deferred<Awaited<ReturnType<BrowserBindingOperations["revokeBrowserBinding"]>>>();
    const operations = browserOperations({ revokeBrowserBinding: vi.fn(() => pending.promise) });
    const host = mount(operations);
    await waitFor(() => host.textContent?.includes(OTHER_SHORT_ID));
    button(row(host, OTHER_SHORT_ID), "Revoke browser access").click();
    const revoke = button(document, "Revoke access");
    revoke.click(); revoke.click();
    expect(revoke.getAttribute("aria-busy")).toBe("true");
    expect(revoke.querySelector(".ui-async-button__spinner:not([hidden])")).not.toBeNull();
    expect(button(document, "Cancel browser revocation").disabled).toBe(true);
    expect(operations.revokeBrowserBinding).toHaveBeenCalledOnce();
    pending.resolve(await browserOperations().revokeBrowserBinding(OTHER_BINDING_ID, "user_requested"));
    await waitFor(() => document.querySelector('[role="alertdialog"]') === null);
  });

  test("shows initial inventory errors and supports explicit recovery through Refresh", async () => {
    const listBrowserBindings = vi.fn<BrowserBindingOperations["listBrowserBindings"]>()
      .mockRejectedValueOnce(new BrowserBindingClientError("coordinator_unavailable"))
      .mockResolvedValueOnce([binding()]);
    const host = mount(browserOperations({ listBrowserBindings }));
    await waitFor(() => host.querySelector('[role="alert"]') !== null);
    expect(host.textContent).toContain("Could not load paired browsers");
    expect(host.textContent).toContain("Check that it is running");
    expect(button(host, "Pair browser").disabled).toBe(true);
    button(host, "Refresh paired browsers").click();
    await waitFor(() => host.textContent?.includes(CURRENT_SHORT_ID));
    expect(host.querySelector('[role="alert"]')).toBeNull();
  });

  test.each(["authority loss", "unmount"])("discards a pending pairing result on %s without copying its secret", async reason => {
    const writeText = clipboard();
    const pending = deferred<Awaited<ReturnType<BrowserBindingOperations["pairBrowserProfile"]>>>();
    const operations = browserOperations({ pairBrowserProfile: vi.fn(() => pending.promise) });
    const [currentOperations, setCurrentOperations] = createSignal<BrowserBindingOperations | undefined>(operations);
    const host = mount(currentOperations);
    await waitFor(() => host.textContent?.includes(CURRENT_SHORT_ID));
    button(host, "Pair browser").click();
    button(document, "Copy one-time pairing link").click();
    if (reason === "authority loss") setCurrentOperations(undefined);
    else disposers.pop()!();
    pending.resolve(await browserOperations().pairBrowserProfile("default"));
    await pending.promise;
    await new Promise(resolve => setTimeout(resolve, 0));
    expect(writeText).not.toHaveBeenCalled();
    expect(document.body.innerHTML).not.toContain(PAIRING_URL);
    expect(document.querySelector('[role="dialog"]')).toBeNull();
  });

  test("does not offer management without an active browser binding", () => {
    const host = mount(undefined);
    expect(host.textContent).toContain("no active browser binding");
    expect(button(host, "Pair browser").disabled).toBe(true);
    expect(findButton(document, "Copy one-time pairing link")).toBeUndefined();
  });
});

function mount(operations: Partial<BrowserBindingOperations> | undefined | Accessor<Partial<BrowserBindingOperations> | undefined>): HTMLElement {
  const host = document.createElement("div");
  document.body.append(host);
  disposers.push(render(() => <SystemBrowsersPanel operations={typeof operations === "function" ? operations() : operations} />, host));
  return host;
}

function clipboard(writeText = vi.fn().mockResolvedValue(undefined)) {
  Object.defineProperty(navigator, "clipboard", { configurable: true, value: { writeText } });
  return writeText;
}

function row(host: HTMLElement, id: string): Element {
  const found = Array.from(host.querySelectorAll("tbody tr")).find(item => item.textContent?.includes(id));
  if (!found) throw new Error(`Missing browser row ${id}`);
  return found;
}

function deferred<T>() {
  let resolve!: (value: T) => void;
  const promise = new Promise<T>(done => { resolve = done; });
  return { promise, resolve };
}

async function chooseTarget(value: string) {
  const trigger = button(document, "Pairing target");
  await new Promise(resolve => setTimeout(resolve, 0));
  trigger.focus();
  trigger.dispatchEvent(new KeyboardEvent("keydown", { key: "ArrowDown", bubbles: true }));
  await waitFor(() => document.querySelector('[role="listbox"]'));
  await waitFor(() => document.querySelector(`[role="option"][data-value="${value}"]`));
  const option = requiredElement<HTMLElement>(document, `[role="option"][data-value="${value}"]`);
  option.focus(); option.dispatchEvent(new KeyboardEvent("keydown", { key: "Enter", bubbles: true }));
  await waitFor(() => trigger.getAttribute("aria-expanded") === "false");
}

function browserOperations(
  overrides: Partial<BrowserBindingOperations> = {},
) {
  return {
    currentBrowserBindingId: vi.fn(async () => CURRENT_BINDING_ID),
    pairBrowserProfile: vi.fn(async () => ({
      pairingRequestId: "30000000-0000-4000-8000-000000000001",
      pairingLaunchId: "30000000-0000-4000-8000-000000000002",
      trustedLaunchUrl: PAIRING_URL,
      expiresAt: "2026-09-05T12:05:00.000000Z",
    })),
    listBrowserBindings: vi.fn(async () => [
      binding(),
      binding(OTHER_BINDING_ID),
    ]),
    revokeBrowserBinding: vi.fn(async (bindingId: string) => ({
      revocationRequestId: "40000000-0000-4000-8000-000000000001",
      bindingId,
      reasonCode: "user_requested" as const,
      revokedAt: "2026-09-05T12:05:00.000000Z",
    })),
    ...overrides,
  };
}

function binding(
  bindingId = CURRENT_BINDING_ID,
  overrides: Partial<BrowserBindingInventoryItem> = {},
): BrowserBindingInventoryItem {
  return {
    bindingId,
    credentialSchema: "shell.browser_binding_credential.ecdsa_p256.v2",
    shellOrigin: "http://127.0.0.1:49152",
    lifecycleState: "active",
    registeredAt: "2026-09-05T12:00:00.000000Z",
    lastUsedAt: "2026-09-05T12:01:00.000000Z",
    ...overrides,
  };
}

function button(root: ParentNode, text: string): HTMLButtonElement {
  const found = findButton(root, text);
  if (found === undefined) throw new Error(`Missing button: ${text}`);
  return found;
}

function findButton(
  root: ParentNode,
  text: string,
): HTMLButtonElement | undefined {
  return Array.from(root.querySelectorAll<HTMLButtonElement>("button")).find(
    (item) => item.getAttribute("aria-label") === text || item.textContent?.trim() === text,
  );
}

function requiredElement<T extends Element>(root: ParentNode, selector: string): T {
  const found = root.querySelector<T>(selector);
  if (found === null) throw new Error(`Missing element: ${selector}`);
  return found;
}

async function waitFor(predicate: () => unknown, timeoutMs = 1_000): Promise<void> {
  const deadline = Date.now() + timeoutMs;
  while (!predicate()) {
    if (Date.now() >= deadline) throw new Error("Timed out waiting for UI state.");
    await new Promise((resolve) => window.setTimeout(resolve, 0));
  }
}
