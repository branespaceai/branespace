import { afterEach, describe, expect, test, vi } from "vitest";
import { createParticleMenu } from "./particleMenu";

const disposers: (() => void)[] = [];
afterEach(() => { disposers.splice(0).forEach(dispose => dispose()); document.body.replaceChildren(); });

function setup() {
  const owner = document.createElement("article");
  document.body.append(owner);
  let enabled = true;
  const run = vi.fn();
  const selected = vi.fn();
  owner.addEventListener("click", event => {
    if (event.target instanceof Element && event.target.closest(".particle-menu")) return;
    selected();
  });
  const menu = createParticleMenu({ owner, label: () => "Particle options: Image message",
    available: () => enabled, actions: () => [{ id: "open", label: "Open conversation", icon: "message", run }] });
  owner.append(menu.element);
  disposers.push(menu.dispose);
  const open = async () => {
    menu.trigger.focus();
    menu.trigger.dispatchEvent(new KeyboardEvent("keydown", { key: "ArrowDown", bubbles: true, cancelable: true }));
    await vi.waitFor(() => expect(document.querySelector('[role="menuitem"]')).not.toBeNull());
    return document.querySelector<HTMLElement>('[role="menuitem"]')!;
  };
  return { owner, menu, run, selected, open, disable() { enabled = false; menu.update(); } };
}

describe("particle overflow menu", () => {
  test("portals beyond clipping, does not select the card, and hands off focus after closing", async () => {
    const { owner, menu, run, selected, open } = setup();
    owner.style.overflow = "hidden";
    const destination = document.createElement("button"); document.body.append(destination);
    run.mockImplementation(() => destination.focus());
    menu.trigger.click();
    expect(selected).not.toHaveBeenCalled();
    const item = await open();
    expect(owner.contains(item)).toBe(false);
    item.dispatchEvent(new KeyboardEvent("keydown", { key: "Enter", bubbles: true, cancelable: true }));
    await vi.waitFor(() => expect(run).toHaveBeenCalledExactlyOnceWith(menu.trigger));
    expect(menu.trigger.getAttribute("aria-expanded")).toBe("false");
    expect(document.activeElement).toBe(destination);
  });

  test("Escape returns focus without opening the message", async () => {
    const { menu, run, open } = setup();
    const item = await open();
    item.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape", bubbles: true, cancelable: true }));
    await vi.waitFor(() => expect(menu.trigger.getAttribute("aria-expanded")).toBe("false"));
    expect(run).not.toHaveBeenCalled();
    expect(document.activeElement).toBe(menu.trigger);
  });

  test.each(["filtered", "stale", "removed", "disposed"])("closes a %s card's portal and prevents stale actions", async reason => {
    const { owner, menu, run, open, disable } = setup();
    const item = await open();
    if (reason === "filtered") owner.hidden = true;
    if (reason === "stale") disable();
    if (reason === "removed") owner.remove();
    if (reason === "disposed") menu.dispose();
    await vi.waitFor(() => expect(document.querySelector('[role="menu"]')).toBeNull());
    item.dispatchEvent(new KeyboardEvent("keydown", { key: "Enter", bubbles: true, cancelable: true }));
    await Promise.resolve();
    expect(run).not.toHaveBeenCalled();
  });
});
