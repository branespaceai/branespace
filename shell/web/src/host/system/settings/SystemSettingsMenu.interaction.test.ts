import { render } from "solid-js/web";
import { expect, test, vi } from "vitest";

import { ProductSurfaceHost } from "../../app/SurfaceHost";
import { button, emptyOperations, key, menuItem, openSubmenu, waitFor } from "../../app/surfaceHost.test.fixture";

vi.mock("../../workspace/composition/ShellCompositionWorkspace", () => ({
  ShellCompositionWorkspace: () => document.createElement("div"),
}));
vi.mock("../composition/SystemSurface", () => ({
  SystemSurface: () => document.createElement("div"),
}));

test("a Settings menu Enter is consumed once and leaves the next dialog activation available", async () => {
  const host = document.createElement("div");
  document.body.append(host);
  const dispose = render(() => ProductSurfaceHost(emptyOperations), host);
  try {
    const trigger = button(host, "Open System menu");
    trigger.focus();
    key(trigger, "Enter");
    await waitFor(() => trigger.getAttribute("aria-expanded") === "true");
    openSubmenu("Settings");
    const action = menuItem("All settings");
    action.focus();
    const opening = new KeyboardEvent("keydown", { key: "Enter", bubbles: true, cancelable: true });
    action.dispatchEvent(opening);
    expect(opening.defaultPrevented).toBe(true);
    const close = button(document.querySelector('.system-modal[role="dialog"]'), "Close system settings");
    await waitFor(() => document.activeElement === close);

    const next = new KeyboardEvent("keydown", { key: "Enter", bubbles: true, cancelable: true });
    close.dispatchEvent(next);
    expect(next.defaultPrevented).toBe(false);
    close.click();
    await waitFor(() => document.activeElement === trigger);
    expect(document.querySelector(".system-modal[data-expanded]")).toBeNull();
  } finally {
    dispose();
    host.remove();
  }
});
