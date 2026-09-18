import { render } from "solid-js/web";
import { afterEach, describe, expect, test, vi } from "vitest";

import type {
  BrowserBindingInventoryItem,
  BrowserBindingOperations,
} from "../../../bridge/authority/browserBindingClient";
import { SystemBrowsersPanel } from "./SystemBrowsersPanel";

const CURRENT_BINDING_ID = "10000000-0000-4000-8000-000000000001";
const OTHER_BINDING_ID = "20000000-0000-4000-8000-000000000001";
const PAIRING_URL =
  `http://127.0.0.1:49152/#branespace_handoff=${"a".repeat(43)}` +
  `&branespace_presenter_handoff=${"b".repeat(43)}`;
const disposers: Array<() => void> = [];

describe("System paired-browsers panel", () => {
  afterEach(() => {
    for (const dispose of disposers.splice(0)) dispose();
    document.body.replaceChildren();
    Reflect.deleteProperty(navigator, "clipboard");
    vi.restoreAllMocks();
  });

  test("lists independent bindings and identifies the current browser profile", async () => {
    const operations = browserOperations();
    const host = mount(operations);

    await waitFor(() => host.textContent?.includes(CURRENT_BINDING_ID));

    expect(host.textContent).toContain(OTHER_BINDING_ID);
    expect(host.textContent).toContain("Current profile");
    expect(operations.listBrowserBindings).toHaveBeenCalledOnce();
  });

  test("refreshes the binding inventory from the panel", async () => {
    const listBrowserBindings = vi
      .fn<BrowserBindingOperations["listBrowserBindings"]>()
      .mockResolvedValueOnce([binding()])
      .mockResolvedValueOnce([binding(), binding(OTHER_BINDING_ID)]);
    const operations = browserOperations({ listBrowserBindings });
    const host = mount(operations);
    await waitFor(() => host.textContent?.includes(CURRENT_BINDING_ID));

    button(host, "Refresh").click();

    await waitFor(() => listBrowserBindings.mock.calls.length === 2);
    await waitFor(() => host.textContent?.includes(OTHER_BINDING_ID));
  });

  test("copies a proof-gated one-time launch without rendering the secret URL", async () => {
    const writeText = vi.fn().mockResolvedValue(undefined);
    Object.defineProperty(navigator, "clipboard", {
      configurable: true,
      value: { writeText },
    });
    const operations = browserOperations();
    const host = mount(operations);
    await waitFor(() => host.textContent?.includes(CURRENT_BINDING_ID));
    const target = requiredElement<HTMLSelectElement>(
      host,
      'select[aria-label="Pairing target"]',
    );
    target.value = "safari";
    target.dispatchEvent(new Event("change", { bubbles: true }));

    button(host, "Copy one-time pairing link").click();

    await waitFor(() => writeText.mock.calls.length === 1);
    expect(operations.pairBrowserProfile).toHaveBeenCalledWith("safari");
    expect(writeText).toHaveBeenCalledWith(PAIRING_URL);
    expect(host.textContent).toContain("one-time pairing link was copied for Safari");
    expect(host.innerHTML).not.toContain(PAIRING_URL);
  });

  test("requires an in-panel confirmation before revoking one binding", async () => {
    const listBrowserBindings = vi
      .fn<BrowserBindingOperations["listBrowserBindings"]>()
      .mockResolvedValueOnce([binding(), binding(OTHER_BINDING_ID)])
      .mockResolvedValueOnce([
        binding(),
        binding(OTHER_BINDING_ID, { lifecycleState: "revoked" }),
      ]);
    const revokeBrowserBinding = vi.fn(async (bindingId: string) => ({
      revocationRequestId: "40000000-0000-4000-8000-000000000001",
      bindingId,
      reasonCode: "user_requested" as const,
      revokedAt: "2026-09-05T12:05:00.000000Z",
    }));
    const operations = browserOperations({
      listBrowserBindings,
      revokeBrowserBinding,
    });
    const host = mount(operations);
    await waitFor(() => host.textContent?.includes(OTHER_BINDING_ID));
    const otherRow = Array.from(host.querySelectorAll("tbody tr")).find((row) =>
      row.textContent?.includes(OTHER_BINDING_ID),
    );
    if (otherRow === undefined) throw new Error("Missing other browser row.");

    button(otherRow, "Revoke").click();
    expect(revokeBrowserBinding).not.toHaveBeenCalled();
    button(otherRow, "Confirm revoke").click();

    await waitFor(() => revokeBrowserBinding.mock.calls.length === 1);
    expect(revokeBrowserBinding).toHaveBeenCalledWith(
      OTHER_BINDING_ID,
      "user_requested",
    );
    await waitFor(() => listBrowserBindings.mock.calls.length === 2);
    expect(host.textContent).toContain("was revoked");
  });

  test("does not offer management without a durable browser binding", async () => {
    const host = mount(undefined);

    expect(host.textContent).toContain("no active browser binding");
    expect(findButton(host, "Copy one-time pairing link")).toBeUndefined();
  });
});

function mount(
  operations: Partial<BrowserBindingOperations> | undefined,
): HTMLElement {
  const host = document.createElement("div");
  document.body.append(host);
  disposers.push(render(() => <SystemBrowsersPanel operations={operations} />, host));
  return host;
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
    (item) => item.textContent?.trim() === text,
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
