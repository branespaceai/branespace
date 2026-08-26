import { render } from "solid-js/web";
import type { JSX } from "solid-js";
import { afterEach, beforeEach, describe, expect, test, vi } from "vitest";

import { UiAlert, UiPopoverMenu, UiTooltip } from "./UiPrimitives";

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

  test("keeps a tooltip inside its modal top-layer owner", async () => {
    const host = mount(() => (
      <div class="product-shell" data-theme="light">
        <dialog open>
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
        </dialog>
      </div>
    ));
    const trigger = host.querySelector<HTMLButtonElement>("button");
    trigger?.focus();
    await new Promise((resolve) => window.setTimeout(resolve, 0));

    const dialog = host.querySelector("dialog");
    const surface = host.querySelector(".system-surface");
    const panel = host.querySelector(".system-panel");
    const chart = host.querySelector(".system-chart");
    const tooltip = dialog?.querySelector<HTMLElement>('[role="tooltip"]');
    expect(tooltip?.textContent).toBe("About profiles");
    expect(tooltip?.closest("dialog")).toBe(dialog);
    expect(surface?.contains(tooltip ?? null)).toBe(false);
    expect(panel?.contains(tooltip ?? null)).toBe(false);
    expect(chart?.contains(tooltip ?? null)).toBe(false);
    expect(tooltip?.getAttribute("aria-hidden")).toBe("false");
    expect(tooltip?.dataset.theme).toBe("light");

    document.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape" }));
    expect(tooltip?.getAttribute("aria-hidden")).toBe("true");
  });

  test("keeps a light-theme popover in its modal overlay and dismisses it normally", async () => {
    const onDialogCancel = vi.fn();
    const host = mount(() => (
      <div class="product-shell" data-theme="light">
        <dialog open onCancel={onDialogCancel}>
          <article class="registry-source-card">
            <UiPopoverMenu label="Registry actions">
              {() => <button type="button">Edit source</button>}
            </UiPopoverMenu>
          </article>
        </dialog>
      </div>
    ));
    const trigger = host.querySelector<HTMLButtonElement>(
      'button[aria-label="Registry actions"]',
    );
    trigger?.click();

    const dialog = host.querySelector("dialog");
    const card = host.querySelector(".registry-source-card");
    const menu = dialog?.querySelector<HTMLElement>('[role="menu"]');
    expect(menu?.dataset.theme).toBe("light");
    expect(menu?.closest("dialog")).toBe(dialog);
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
    expect(dialog?.hasAttribute("open")).toBe(true);
    expect(onDialogCancel).not.toHaveBeenCalled();
    expect(cancelHandled).toBe(true);
  });
});

function mount(view: () => JSX.Element): HTMLElement {
  const host = document.createElement("div");
  document.body.append(host);
  const dispose = render(view, host);
  disposers.push(dispose);
  return host;
}
