import { afterEach, describe, expect, test, vi } from "vitest";
import { createProfileMenu, type ProfileMenuControl } from "./ProfileMenu";
import { profileMenuItems, selectComposerProfile, waitFor } from "../interactionFixtures/browser.test.fixture";

const controls: ProfileMenuControl[] = [];
afterEach(() => { for (const control of controls.splice(0)) control.dispose(); document.body.replaceChildren(); });

function mount() {
  const select = vi.fn((value: string) => menu.setValue(value));
  const menu = createProfileMenu("test-profile", select);
  controls.push(menu);
  document.body.append(menu.element);
  menu.update([{ value: "first", label: "First profile · model-a · Default" },
    { value: "second", label: "Second profile · model-b" }], "first");
  menu.setDisabled(false);
  return { menu, select };
}

describe("composer profile dropdown", () => {
  test("selects the exact profile with radio items and updates the trigger", async () => {
    const { menu, select } = mount();
    expect(menu.element.querySelector("select")).toBeNull();
    expect(profileMenuItems(menu.element).map(item => item.getAttribute("aria-checked"))).toEqual(["true", "false"]);
    selectComposerProfile(menu.element, "second");
    expect(select).toHaveBeenCalledExactlyOnceWith("second");
    expect(menu.trigger.value).toBe("second");
    expect(menu.trigger.textContent).toBe("Second profile · model-b");
    await waitFor(() => menu.trigger.getAttribute("aria-expanded") === "false");
    const first = profileMenuItems(menu.element)[0]!;
    first.dispatchEvent(new KeyboardEvent("keydown", { key: "Enter", bubbles: true, cancelable: true }));
    expect(select).toHaveBeenLastCalledWith("first");
    await waitFor(() => menu.trigger.getAttribute("aria-expanded") === "false");
  });

  test("dismisses on outside focus and Escape without changing the selected profile", async () => {
    const { menu, select } = mount();
    const outside = document.createElement("input");
    document.body.append(outside);
    profileMenuItems(menu.element);
    outside.focus();
    await waitFor(() => menu.trigger.getAttribute("aria-expanded") === "false");
    expect(document.activeElement).toBe(outside);
    menu.trigger.dispatchEvent(new KeyboardEvent("keydown", { key: "ArrowDown", bubbles: true, cancelable: true }));
    expect(menu.trigger.getAttribute("aria-expanded")).toBe("true");
    document.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape", bubbles: true, cancelable: true }));
    await waitFor(() => menu.trigger.getAttribute("aria-expanded") === "false");
    expect(select).not.toHaveBeenCalled();
    expect(menu.trigger.value).toBe("first");
  });

  test("closes when locked, rejects a stale item, and reflects refreshed or empty catalogs", async () => {
    const { menu, select } = mount();
    const staleItem = profileMenuItems(menu.element)[1]!;
    menu.setDisabled(true);
    expect(menu.trigger.disabled).toBe(true);
    expect(menu.trigger.getAttribute("aria-expanded")).toBe("false");
    staleItem.dispatchEvent(new MouseEvent("pointerup", { button: 0, bubbles: true }));
    expect(select).not.toHaveBeenCalled();
    menu.update([{ value: "second", label: "Renamed profile" }], "second");
    menu.setDisabled(false);
    expect(menu.trigger.textContent).toBe("Renamed profile");
    expect(profileMenuItems(menu.element)).toHaveLength(1);
    menu.update([], "", "Run profiles unavailable");
    expect(menu.trigger.disabled).toBe(true);
    expect(menu.trigger.textContent).toBe("Run profiles unavailable");
    await waitFor(() => document.querySelector('[role="menu"]') === null);
  });

  test("removes its portal when the workspace is disposed", () => {
    const { menu } = mount();
    profileMenuItems(menu.element);
    expect(document.querySelector('[role="menu"]')).not.toBeNull();
    menu.dispose();
    expect(document.querySelector('[role="menu"]')).toBeNull();
  });
});
