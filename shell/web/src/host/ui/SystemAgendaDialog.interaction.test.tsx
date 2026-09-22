import { Show, createSignal } from "solid-js";
import { render } from "solid-js/web";
import { afterEach, describe, expect, test } from "vitest";

import { SystemAgendaDialog } from "./SystemAgendaDialog";

const disposers: Array<() => void> = [];

describe("System agenda dialog", () => {
  afterEach(() => {
    for (const dispose of disposers.splice(0)) dispose();
    document.body.replaceChildren();
  });

  test("opens modally, focuses its close action, closes with Escape, and restores focus", async () => {
    const { host, trigger } = mountDialog();
    trigger.focus();
    trigger.click();

    const dialog = await openDialog(host);
    const close = requiredButton(dialog, "Close details");
    await waitFor(() => document.activeElement === close);

    dialog.dispatchEvent(
      new KeyboardEvent("keydown", { key: "Escape", bubbles: true }),
    );
    await waitFor(() => document.querySelector('[role="dialog"]') === null);
    await waitFor(() => document.activeElement === trigger);
  });

  test("keeps a busy dialog open until closing is enabled, then supports backdrop close", async () => {
    const { host, trigger, setCloseDisabled } = mountDialog(true);
    trigger.click();

    let dialog = await openDialog(host);
    await new Promise(resolve => setTimeout(resolve, 0));
    requiredButton(dialog, "Close details").click();
    dialog.dispatchEvent(
      new KeyboardEvent("keydown", { key: "Escape", bubbles: true }),
    );
    document.querySelector(".br-overlay")!.dispatchEvent(new MouseEvent("pointerdown", { button: 0, bubbles: true }));
    expect(document.querySelector('[role="dialog"]')).not.toBeNull();

    setCloseDisabled(false);
    await Promise.resolve();
    dialog = requiredElement<HTMLDivElement>(document, '[role="dialog"]');
    document.querySelector(".br-overlay")!.dispatchEvent(new MouseEvent("pointerdown", { button: 0, bubbles: true }));
    await waitFor(() => document.querySelector('[role="dialog"]') === null);
  });
});

function mountDialog(initiallyDisabled = false): {
  readonly host: HTMLElement;
  readonly trigger: HTMLButtonElement;
  readonly setCloseDisabled: (value: boolean) => void;
} {
  const host = document.createElement("div");
  document.body.append(host);
  const [open, setOpen] = createSignal(false);
  const [closeDisabled, setCloseDisabled] = createSignal(initiallyDisabled);
  disposers.push(
    render(
      () => (
        <>
          <button type="button" onClick={() => setOpen(true)}>
            Open details
          </button>
          <Show when={open()}>
            <SystemAgendaDialog
              title="Details"
              description="Focused settings details"
              closeLabel="Close details"
              closeDisabled={closeDisabled()}
              onClose={() => setOpen(false)}
            >
              <button type="button">Dialog action</button>
            </SystemAgendaDialog>
          </Show>
        </>
      ),
      host,
    ),
  );
  return {
    host,
    trigger: requiredButton(host, "Open details"),
    setCloseDisabled,
  };
}

async function openDialog(_host: ParentNode): Promise<HTMLDivElement> {
  await waitFor(() => document.querySelector('[role="dialog"][data-expanded]') !== null);
  return requiredElement(document, '[role="dialog"][data-expanded]');
}

function requiredButton(root: ParentNode, label: string): HTMLButtonElement {
  const button = Array.from(root.querySelectorAll("button")).find(
    (candidate) => candidate.textContent?.trim() === label ||
      candidate.getAttribute("aria-label") === label,
  );
  if (!(button instanceof HTMLButtonElement)) {
    throw new Error(`Button not found: ${label}`);
  }
  return button;
}

function requiredElement<T extends Element>(
  root: ParentNode,
  selector: string,
): T {
  const element = root.querySelector(selector);
  if (element === null) throw new Error(`Element not found: ${selector}`);
  return element as T;
}

async function waitFor(predicate: () => unknown, timeoutMs = 1_000): Promise<void> {
  const deadline = Date.now() + timeoutMs;
  while (!predicate()) {
    if (Date.now() >= deadline) throw new Error("Timed out waiting for dialog state.");
    await new Promise((resolve) => window.setTimeout(resolve, 0));
  }
}
