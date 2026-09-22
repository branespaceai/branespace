import { render } from "solid-js/web";
import { createSignal, type JSX } from "solid-js";
import { afterEach, beforeEach, describe, expect, test, vi } from "vitest";
import { DialogWindow } from "@brane-uikit";

import {
  UiAlert,
  UiLoadingIndicator,
  UiPopoverMenu,
  UiTooltip,
} from "./UiPrimitives";
import { bindUiTooltips, setUiTooltip } from "./tooltipOverlay";

const disposers: Array<() => void> = [];

describe("shared UI feedback primitives", () => {
  beforeEach(() => {
    vi.stubGlobal("requestAnimationFrame", (callback: FrameRequestCallback) => {
      callback(0);
      return 1;
    });
    vi.stubGlobal("cancelAnimationFrame", vi.fn());
  });

  afterEach(() => {
    for (const dispose of disposers.splice(0)) dispose();
    document.body.replaceChildren();
    vi.restoreAllMocks();
    vi.unstubAllGlobals();
  });

  test("uses compact severity semantics and supports explicit dismissal", () => {
    const onDismiss = vi.fn();
    const host = mount(() => (
      <UiAlert severity="warning" role="status" title="Needs attention" onDismiss={onDismiss}>
        Core state changed.
      </UiAlert>
    ));

    const alert = host.querySelector<HTMLElement>(".ui-alert");
    expect(alert?.getAttribute("role")).toBe("status");
    expect(alert?.classList.contains("ui-alert--warning")).toBe(true);
    expect(alert?.textContent).toContain("Needs attention");
    host.querySelector<HTMLButtonElement>(".ui-alert__dismiss")?.click();
    expect(onDismiss).toHaveBeenCalledTimes(1);
  });

  test("exposes an accessible indeterminate loading status in both layouts", () => {
    const host = mount(() => (
      <div>
        <UiLoadingIndicator label="Loading Core state…" />
        <UiLoadingIndicator
          class="onboarding__activity"
          label="Fetching available models…"
          variant="linear"
        />
      </div>
    ));

    const statuses = Array.from(
      host.querySelectorAll<HTMLElement>('[role="status"]'),
    );
    expect(statuses).toHaveLength(2);
    expect(statuses[0]?.classList.contains("ui-loading-indicator--circular")).toBe(
      true,
    );
    expect(statuses[0]?.getAttribute("aria-live")).toBe("polite");
    expect(statuses[0]?.getAttribute("aria-atomic")).toBe("true");
    expect(statuses[0]?.textContent).toBe("Loading Core state…");
    expect(
      statuses[0]?.querySelector(".ui-loading-indicator__graphic")?.getAttribute(
        "aria-hidden",
      ),
    ).toBe("true");
    expect(statuses[1]?.classList.contains("ui-loading-indicator--linear")).toBe(
      true,
    );
    expect(statuses[1]?.classList.contains("onboarding__activity")).toBe(true);
    expect(statuses[1]?.textContent).toBe("Fetching available models…");
  });

  test("reveals an accessible portal tooltip on focus and dismisses it with Escape", async () => {
    const host = mount(() => (
      <UiTooltip label="Refresh Core state">
        {(descriptionId) => (
          <button type="button" aria-describedby={descriptionId}>
            Refresh
          </button>
        )}
      </UiTooltip>
    ));
    const trigger = host.querySelector<HTMLButtonElement>("button");
    trigger?.focus();
    await new Promise((resolve) => window.setTimeout(resolve, 0));

    const tooltip = document.body.querySelector<HTMLElement>('[role="tooltip"]');
    expect(tooltip?.textContent).toBe("Refresh Core state");
    expect(trigger?.getAttribute("aria-describedby")).toBe(tooltip?.id);
    expect(tooltip?.getAttribute("aria-hidden")).toBe("false");

    document.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape" }));
    expect(tooltip?.getAttribute("aria-hidden")).toBe("true");
  });

  test("shows only one shared tooltip at a time", async () => {
    const host = mount(() => (
      <div>
        <UiTooltip label="First tooltip">
          {(descriptionId) => (
            <button type="button" aria-describedby={descriptionId}>
              First
            </button>
          )}
        </UiTooltip>
        <UiTooltip label="Second tooltip">
          {(descriptionId) => (
            <button type="button" aria-describedby={descriptionId}>
              Second
            </button>
          )}
        </UiTooltip>
      </div>
    ));
    const [first, second] = Array.from(
      host.querySelectorAll<HTMLButtonElement>("button"),
    );

    first?.focus();
    await new Promise((resolve) => window.setTimeout(resolve, 0));
    expect(
      document.body.querySelectorAll('.ui-tooltip[aria-hidden="false"]'),
    ).toHaveLength(1);

    second?.focus();
    await new Promise((resolve) => window.setTimeout(resolve, 0));
    const visible = document.body.querySelectorAll<HTMLElement>(
      '.ui-tooltip[aria-hidden="false"]',
    );
    expect(visible).toHaveLength(1);
    expect(visible[0]?.textContent).toBe("Second tooltip");
  });

  test("restores a focused tooltip after a temporary hover elsewhere", async () => {
    const host = mount(() => (
      <div>
        <UiTooltip label="Focused tooltip" enterDelayMs={0}>
          {(descriptionId) => (
            <button type="button" aria-describedby={descriptionId}>
              Focused
            </button>
          )}
        </UiTooltip>
        <UiTooltip label="Hovered tooltip" enterDelayMs={0}>
          {(descriptionId) => (
            <button type="button" aria-describedby={descriptionId}>
              Hovered
            </button>
          )}
        </UiTooltip>
      </div>
    ));
    const [focused, hovered] = Array.from(
      host.querySelectorAll<HTMLButtonElement>("button"),
    );

    focused?.focus();
    await new Promise((resolve) => window.setTimeout(resolve, 0));
    hovered?.dispatchEvent(new MouseEvent("pointerover", { bubbles: true }));
    await new Promise((resolve) => window.setTimeout(resolve, 0));
    expect(
      document.body.querySelector<HTMLElement>(
        '.ui-tooltip[aria-hidden="false"]',
      )?.textContent,
    ).toBe("Hovered tooltip");

    hovered?.dispatchEvent(
      new MouseEvent("pointerout", { bubbles: true, relatedTarget: host }),
    );
    await new Promise((resolve) => window.setTimeout(resolve, 80));
    expect(document.activeElement).toBe(focused);
    expect(
      document.body.querySelector<HTMLElement>(
        '.ui-tooltip[aria-hidden="false"]',
      )?.textContent,
    ).toBe("Focused tooltip");

    document.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape" }));
    hovered?.dispatchEvent(new MouseEvent("pointerover", { bubbles: true }));
    await new Promise((resolve) => window.setTimeout(resolve, 0));
    hovered?.dispatchEvent(
      new MouseEvent("pointerout", { bubbles: true, relatedTarget: host }),
    );
    await new Promise((resolve) => window.setTimeout(resolve, 80));
    expect(
      document.body.querySelector('.ui-tooltip[aria-hidden="false"]'),
    ).toBeNull();
  });

  test.each(["dialog", "alertdialog"] as const)("portals a tooltip outside a clipped %s", async (role) => {
    const host = mount(() => (
      <div class="product-shell" data-theme="light">
        <div role={role} style={{ overflow: "hidden", transform: "translateY(8px)" }}>
          <section class="system-surface">
            <div class="system-panel" style={{ overflow: "auto" }}>
              <article class="system-chart" style={{ overflow: "hidden" }}>
                <UiTooltip label="About profiles">
                  {(descriptionId) => (
                    <button type="button" aria-describedby={descriptionId}>
                      Profile help
                    </button>
                  )}
                </UiTooltip>
              </article>
            </div>
          </section>
        </div>
      </div>
    ));
    const trigger = host.querySelector<HTMLButtonElement>("button");
    trigger?.focus();
    await new Promise((resolve) => window.setTimeout(resolve, 0));

    const dialog = host.querySelector(`[role="${role}"]`);
    const surface = host.querySelector(".system-surface");
    const panel = host.querySelector(".system-panel");
    const chart = host.querySelector(".system-chart");
    const tooltip = document.body.querySelector<HTMLElement>('[role="tooltip"]');
    expect(tooltip?.textContent).toBe("About profiles");
    expect(tooltip?.parentElement).toBe(document.body);
    expect(dialog?.contains(tooltip ?? null)).toBe(false);
    expect(surface?.contains(tooltip ?? null)).toBe(false);
    expect(panel?.contains(tooltip ?? null)).toBe(false);
    expect(chart?.contains(tooltip ?? null)).toBe(false);
    expect(tooltip?.getAttribute("aria-hidden")).toBe("false");
    expect(tooltip?.classList.contains("br-tooltip")).toBe(true);

    const shell = host.querySelector<HTMLElement>(".product-shell");
    if (shell !== null) shell.dataset.theme = "windows98";
    await Promise.resolve();
    expect(tooltip?.hasAttribute("data-theme")).toBe(false);

    document.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape" }));
    expect(tooltip?.getAttribute("aria-hidden")).toBe("true");
  });

  test("keeps a portaled header tooltip accessible in a Kobalte modal and removes it on close", async () => {
    const [open, setOpen] = createSignal(false);
    const host = mount(() => <>
      <button type="button" onClick={() => setOpen(true)}>Open settings</button>
      <DialogWindow open={open()} title="Settings" onClose={() => setOpen(false)}
        headerActions={<UiTooltip label="Refresh settings">
          {descriptionId => <button type="button" aria-label="Refresh" aria-describedby={descriptionId}>Refresh</button>}
        </UiTooltip>}>
        Settings content
      </DialogWindow>
    </>);
    const openButton = host.querySelector<HTMLButtonElement>("button")!;
    openButton.focus();
    openButton.click();
    await vi.waitFor(() => expect(document.activeElement?.getAttribute("aria-label")).toBe("Close"));

    const refresh = document.querySelector<HTMLButtonElement>('[aria-label="Refresh"]')!;
    refresh.focus();
    await vi.waitFor(() => expect(document.querySelector('.ui-tooltip[aria-hidden="false"]')).not.toBeNull());

    const tooltip = document.getElementById(refresh.getAttribute("aria-describedby")!);
    expect(tooltip?.parentElement).toBe(document.body);
    expect(tooltip?.textContent).toBe("Refresh settings");
    expect(tooltip?.closest('[aria-hidden="true"]')).toBeNull();
    expect(openButton.closest('[aria-hidden="true"]')).not.toBeNull();
    expect(document.activeElement).toBe(refresh);

    document.querySelector<HTMLButtonElement>('[aria-label="Close"]')!.click();
    await vi.waitFor(() => expect(document.querySelector('[role="tooltip"]')).toBeNull());
    await vi.waitFor(() => expect(document.activeElement).toBe(openButton));
  });

  test("delegates one tooltip across replaced descendants and disposes cleanly", async () => {
    const root = document.createElement("section");
    document.body.append(root);
    const binding = bindUiTooltips(root);
    const first = document.createElement("button");
    first.type = "button";
    first.setAttribute("aria-describedby", "persistent-help");
    setUiTooltip(first, "Open first artifact");
    root.append(first);

    first.focus();
    await new Promise((resolve) => window.setTimeout(resolve, 0));

    const tooltip = document.body.querySelector<HTMLElement>(
      `#${binding.descriptionId}`,
    );
    expect(tooltip?.textContent).toBe("Open first artifact");
    expect(tooltip?.getAttribute("aria-hidden")).toBe("false");
    expect(first.getAttribute("aria-describedby")?.split(/\s+/)).toEqual([
      "persistent-help",
      binding.descriptionId,
    ]);

    const second = document.createElement("button");
    second.type = "button";
    setUiTooltip(second, "Download second artifact");
    root.replaceChildren(second);
    await Promise.resolve();

    expect(first.getAttribute("aria-describedby")).toBe("persistent-help");
    expect(tooltip?.getAttribute("aria-hidden")).toBe("true");

    second.focus();
    await new Promise((resolve) => window.setTimeout(resolve, 0));
    expect(document.body.querySelectorAll('[role="tooltip"]')).toHaveLength(1);
    expect(document.body.querySelector('[role="tooltip"]')).toBe(tooltip);
    expect(tooltip?.textContent).toBe("Download second artifact");
    expect(second.getAttribute("aria-describedby")).toBe(binding.descriptionId);

    binding.dispose();
    binding.dispose();
    expect(document.body.querySelector(`#${binding.descriptionId}`)).toBeNull();
    expect(second.hasAttribute("aria-describedby")).toBe(false);
  });

  test("keeps a delegated modal tooltip stable outside its observed root", async () => {
    const root = document.createElement("section");
    const dialog = document.createElement("div");
    const trigger = document.createElement("button");
    trigger.type = "button";
    dialog.setAttribute("role", "dialog");
    dialog.append(trigger);
    root.append(dialog);
    document.body.append(root);
    setUiTooltip(trigger, "Download enlarged image");
    const binding = bindUiTooltips(root, { enterDelayMs: 0 });

    trigger.focus();
    await new Promise((resolve) => window.setTimeout(resolve, 0));
    await Promise.resolve();

    const tooltip = document.body.querySelector<HTMLElement>(
      `#${binding.descriptionId}`,
    );
    expect(root.contains(tooltip)).toBe(false);
    expect(tooltip?.textContent).toBe("Download enlarged image");
    expect(tooltip?.getAttribute("aria-hidden")).toBe("false");
    expect(trigger.getAttribute("aria-describedby")).toBe(
      binding.descriptionId,
    );

    binding.dispose();
  });

  test("reveals delegated tooltips on hover and reflects live label changes", async () => {
    const root = document.createElement("section");
    const trigger = document.createElement("button");
    trigger.type = "button";
    root.append(trigger);
    document.body.append(root);
    setUiTooltip(trigger, "Open image preview");
    const binding = bindUiTooltips(root, { enterDelayMs: 0 });
    const tooltip = document.body.querySelector<HTMLElement>(
      `#${binding.descriptionId}`,
    );
    vi.stubGlobal("innerWidth", 200);
    vi.stubGlobal("innerHeight", 100);
    vi.spyOn(document.documentElement, "clientWidth", "get").mockReturnValue(
      190,
    );
    vi.spyOn(document.documentElement, "clientHeight", "get").mockReturnValue(
      100,
    );
    trigger.getBoundingClientRect = () =>
      ({
        bottom: 21,
        height: 20,
        left: 180,
        right: 200,
        top: 1,
        width: 20,
      }) as DOMRect;
    if (tooltip !== null) {
      tooltip.getBoundingClientRect = () =>
        ({ height: 40, width: 80 }) as DOMRect;
    }

    trigger.dispatchEvent(
      new MouseEvent("pointerover", { bubbles: true, relatedTarget: null }),
    );
    await new Promise((resolve) => window.setTimeout(resolve, 0));

    expect(tooltip?.getAttribute("aria-hidden")).toBe("false");
    expect(tooltip?.textContent).toBe("Open image preview");
    expect(tooltip?.dataset.placement).toBe("bottom");
    expect(tooltip?.style.left).toBe("102px");
    expect(tooltip?.style.top).toBe("28px");

    setUiTooltip(trigger, "Enlarge image preview");
    await Promise.resolve();
    expect(tooltip?.textContent).toBe("Enlarge image preview");

    trigger.dispatchEvent(
      new MouseEvent("pointerout", { bubbles: true, relatedTarget: root }),
    );
    await new Promise((resolve) => window.setTimeout(resolve, 80));
    expect(tooltip?.getAttribute("aria-hidden")).toBe("true");

    binding.dispose();
  });

  test("keeps tooltips inside an offset visual viewport", async () => {
    const visualViewport = Object.assign(new EventTarget(), {
      height: 120,
      offsetLeft: 100,
      offsetTop: 50,
      pageLeft: 100,
      pageTop: 50,
      scale: 2,
      width: 180,
      onresize: null,
      onscroll: null,
    }) as VisualViewport;
    vi.stubGlobal("visualViewport", visualViewport);
    const root = document.createElement("section");
    const trigger = document.createElement("button");
    trigger.type = "button";
    root.append(trigger);
    document.body.append(root);
    setUiTooltip(trigger, "Create a record from an installed module");
    const binding = bindUiTooltips(root, { enterDelayMs: 0 });
    const tooltip = document.body.querySelector<HTMLElement>(
      `#${binding.descriptionId}`,
    );
    trigger.getBoundingClientRect = () =>
      ({
        bottom: 75,
        height: 20,
        left: 102,
        right: 122,
        top: 55,
        width: 20,
      }) as DOMRect;
    if (tooltip !== null) {
      tooltip.getBoundingClientRect = () =>
        ({ height: 40, width: 220 }) as DOMRect;
    }

    trigger.dispatchEvent(
      new MouseEvent("pointerover", { bubbles: true, relatedTarget: null }),
    );
    await new Promise((resolve) => window.setTimeout(resolve, 0));

    expect(tooltip?.getAttribute("aria-hidden")).toBe("false");
    expect(tooltip?.style.maxWidth).toBe("164px");
    expect(tooltip?.style.left).toBe("108px");
    expect(tooltip?.style.top).toBe("82px");
    expect(tooltip?.dataset.placement).toBe("bottom");

    binding.dispose();
  });

  test("keeps the hovered tooltip active across delegated subtree mutations", async () => {
    const root = document.createElement("section");
    const focused = document.createElement("button");
    const hovered = document.createElement("button");
    focused.type = "button";
    hovered.type = "button";
    root.append(focused, hovered);
    document.body.append(root);
    setUiTooltip(focused, "Focused action");
    setUiTooltip(hovered, "Hovered action");
    const binding = bindUiTooltips(root, { enterDelayMs: 0 });

    focused.focus();
    await new Promise((resolve) => window.setTimeout(resolve, 0));
    hovered.dispatchEvent(new MouseEvent("pointerover", { bubbles: true }));
    await new Promise((resolve) => window.setTimeout(resolve, 0));

    setUiTooltip(hovered, "Updated hovered action");
    await Promise.resolve();
    const tooltip = document.body.querySelector<HTMLElement>(
      `#${binding.descriptionId}`,
    );
    expect(document.activeElement).toBe(focused);
    expect(tooltip?.textContent).toBe("Updated hovered action");
    expect(tooltip?.getAttribute("aria-hidden")).toBe("false");

    binding.dispose();
  });

  test("clears a focused wrapper tooltip when its focused child is removed", async () => {
    const root = document.createElement("section");
    const wrapper = document.createElement("span");
    const trigger = document.createElement("button");
    trigger.type = "button";
    trigger.setAttribute("aria-describedby", "persistent-help");
    wrapper.append(trigger);
    root.append(wrapper);
    document.body.append(root);
    setUiTooltip(wrapper, "Open the attached file", {
      describedElement: trigger,
    });
    const binding = bindUiTooltips(root);

    trigger.focus();
    await new Promise((resolve) => window.setTimeout(resolve, 0));
    const tooltip = document.body.querySelector<HTMLElement>(
      `#${binding.descriptionId}`,
    );
    expect(tooltip?.getAttribute("aria-hidden")).toBe("false");

    trigger.remove();
    await Promise.resolve();

    expect(document.activeElement).toBe(document.body);
    expect(tooltip?.getAttribute("aria-hidden")).toBe("true");
    expect(wrapper.hasAttribute("aria-describedby")).toBe(false);
    expect(trigger.getAttribute("aria-describedby")).toBe("persistent-help");

    binding.dispose();
  });

  test("forgets pointer state when an active tooltip label is cleared", async () => {
    const root = document.createElement("section");
    const first = document.createElement("button");
    const second = document.createElement("button");
    first.type = "button";
    second.type = "button";
    root.append(first, second);
    document.body.append(root);
    setUiTooltip(first, "First action");
    setUiTooltip(second, "Second action");
    const binding = bindUiTooltips(root, { enterDelayMs: 0 });

    first.dispatchEvent(new MouseEvent("pointerover", { bubbles: true }));
    await new Promise((resolve) => window.setTimeout(resolve, 0));
    const tooltip = document.body.querySelector<HTMLElement>(
      `#${binding.descriptionId}`,
    );
    expect(tooltip?.textContent).toBe("First action");

    setUiTooltip(first, "");
    await Promise.resolve();
    expect(tooltip?.getAttribute("aria-hidden")).toBe("true");

    second.focus();
    await new Promise((resolve) => window.setTimeout(resolve, 0));
    expect(tooltip?.textContent).toBe("Second action");
    second.blur();
    await new Promise((resolve) => window.setTimeout(resolve, 80));
    expect(tooltip?.getAttribute("aria-hidden")).toBe("true");

    binding.dispose();
  });

  test("supports a focusable tooltip wrapper for a disabled control", async () => {
    const root = document.createElement("section");
    const wrapper = document.createElement("span");
    const disabledButton = document.createElement("button");
    wrapper.className = "ui-tooltip-anchor";
    wrapper.tabIndex = 0;
    disabledButton.disabled = true;
    disabledButton.title = "System hint";
    disabledButton.setAttribute("aria-describedby", "disabled-reason");
    wrapper.append(disabledButton);
    root.append(wrapper);
    document.body.append(root);

    setUiTooltip(wrapper, "Available after the current turn finishes", {
      describedElement: disabledButton,
    });
    const binding = bindUiTooltips(root);

    expect(disabledButton.hasAttribute("title")).toBe(false);
    wrapper.focus();
    await new Promise((resolve) => window.setTimeout(resolve, 0));

    const tooltip = document.body.querySelector<HTMLElement>(
      `#${binding.descriptionId}`,
    );
    expect(tooltip?.textContent).toBe(
      "Available after the current turn finishes",
    );
    expect(disabledButton.getAttribute("aria-describedby")?.split(/\s+/)).toEqual([
      "disabled-reason",
      binding.descriptionId,
    ]);
    expect(wrapper.getAttribute("aria-describedby")).toBe(
      binding.descriptionId,
    );

    document.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape" }));
    expect(tooltip?.getAttribute("aria-hidden")).toBe("true");

    binding.dispose();
    expect(disabledButton.getAttribute("aria-describedby")).toBe(
      "disabled-reason",
    );
    expect(wrapper.hasAttribute("aria-describedby")).toBe(false);
  });

  test("keeps a light-theme popover in its modal overlay and dismisses it normally", async () => {
    const onDialogCancel = vi.fn();
    const host = mount(() => (
      <div class="product-shell" data-theme="light">
        <div role="dialog" on:cancel={onDialogCancel}>
          <article class="registry-source-card">
            <UiPopoverMenu label="Registry actions">
              {() => <button type="button">Edit source</button>}
            </UiPopoverMenu>
          </article>
        </div>
      </div>
    ));
    const trigger = host.querySelector<HTMLButtonElement>(
      'button[aria-label="Registry actions"]',
    );
    trigger?.click();

    const dialog = host.querySelector('[role="dialog"]');
    const card = host.querySelector(".registry-source-card");
    const menu = dialog?.querySelector<HTMLElement>('[role="menu"]');
    expect(menu?.classList.contains("br-popup")).toBe(true);
    expect(menu?.closest('[role="dialog"]')).toBe(dialog);
    expect(card?.contains(menu ?? null)).toBe(false);
    expect(trigger?.getAttribute("aria-expanded")).toBe("true");

    const escapeHandled = !document.dispatchEvent(
      new KeyboardEvent("keydown", { key: "Escape", cancelable: true }),
    );
    expect(dialog?.querySelector('[role="menu"]')).toBeNull();
    expect(trigger?.getAttribute("aria-expanded")).toBe("false");
    expect(document.activeElement).toBe(trigger);
    expect(escapeHandled).toBe(true);

    trigger?.click();
    expect(dialog?.querySelector('[role="menu"]')).not.toBeNull();
    const cancelHandled = !dialog?.dispatchEvent(
      new Event("cancel", { cancelable: true }),
    );
    expect(dialog?.querySelector('[role="menu"]')).toBeNull();
    expect(dialog?.isConnected).toBe(true);
    expect(onDialogCancel).not.toHaveBeenCalled();
    expect(cancelHandled).toBe(true);
  });

  test("focuses and navigates enabled popover menu items without trapping Tab", async () => {
    const host = mount(() => (
      <UiPopoverMenu label="Conversation actions">
        {() => (
          <>
            <button type="button" role="menuitem" disabled>
              Unavailable
            </button>
            <button type="button" role="menuitem">
              Rename
            </button>
            <button type="button" role="menuitem" aria-disabled="true">
              Also unavailable
            </button>
            <button type="button" role="menuitem">
              Archive
            </button>
            <button type="button" role="menuitem">
              Info
            </button>
          </>
        )}
      </UiPopoverMenu>
    ));
    const trigger = host.querySelector<HTMLButtonElement>(
      'button[aria-label="Conversation actions"]',
    );
    trigger?.focus();
    trigger?.click();
    await Promise.resolve();

    const menu = document.body.querySelector<HTMLElement>('[role="menu"]');
    const enabledItems = Array.from(
      menu?.querySelectorAll<HTMLButtonElement>(
        '[role="menuitem"]:not(:disabled):not([aria-disabled="true"])',
      ) ?? [],
    );
    expect(enabledItems.map((item) => item.textContent?.trim())).toEqual([
      "Rename",
      "Archive",
      "Info",
    ]);
    expect(document.activeElement).toBe(enabledItems[0]);

    enabledItems[0]?.dispatchEvent(menuKey("ArrowDown"));
    expect(document.activeElement).toBe(enabledItems[1]);
    enabledItems[1]?.dispatchEvent(menuKey("End"));
    expect(document.activeElement).toBe(enabledItems[2]);
    enabledItems[2]?.dispatchEvent(menuKey("Home"));
    expect(document.activeElement).toBe(enabledItems[0]);
    enabledItems[0]?.dispatchEvent(menuKey("ArrowUp"));
    expect(document.activeElement).toBe(enabledItems[2]);
    enabledItems[2]?.dispatchEvent(menuKey("ArrowDown"));
    expect(document.activeElement).toBe(enabledItems[0]);

    const tabEvent = menuKey("Tab");
    expect(enabledItems[0]?.dispatchEvent(tabEvent)).toBe(true);
    expect(tabEvent.defaultPrevented).toBe(false);
    expect(trigger?.getAttribute("aria-expanded")).toBe("true");

    const escapeEvent = menuKey("Escape");
    expect(enabledItems[0]?.dispatchEvent(escapeEvent)).toBe(false);
    expect(document.body.querySelector('[role="menu"]')).toBeNull();
    expect(trigger?.getAttribute("aria-expanded")).toBe("false");
    expect(document.activeElement).toBe(trigger);
  });
});

function menuKey(key: string): KeyboardEvent {
  return new KeyboardEvent("keydown", {
    key,
    bubbles: true,
    cancelable: true,
  });
}

function mount(view: () => JSX.Element): HTMLElement {
  const host = document.createElement("div");
  document.body.append(host);
  const dispose = render(view, host);
  disposers.push(dispose);
  return host;
}
