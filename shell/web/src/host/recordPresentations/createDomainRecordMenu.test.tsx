import { afterEach, expect, test, vi } from "vitest";
import { createSignal } from "solid-js";
import { createDomainRecordMenu } from "./createDomainRecordMenu";

const disposers: (() => void)[] = [];
afterEach(() => {
  disposers.splice(0).forEach(dispose => dispose());
  vi.restoreAllMocks();
  document.body.replaceChildren();
});

function press(target: HTMLElement, key: string) {
  target.dispatchEvent(new KeyboardEvent("keydown", { key, bubbles: true, cancelable: true }));
}

function fixture(pluginName: (id: string) => string | undefined = id => ({
  crm: "Simple CRM", studio: "Cutroom Studio",
})[id]) {
  vi.spyOn(window, "scrollTo").mockImplementation(() => {});
  const owner = document.createElement("section");
  const select = vi.fn();
  const menu = createDomainRecordMenu(select, pluginName);
  owner.append(menu.element);
  document.body.append(owner);
  const options = [
    { pluginId: "crm", id: "account", title: "Create account" },
    { pluginId: "studio", id: "project", title: "Create project" },
    { pluginId: "crm", id: "contact", title: "Create contact" },
  ];
  menu.update(options);
  disposers.push(menu.dispose);
  const open = async () => {
    menu.trigger.focus();
    press(menu.trigger, "ArrowDown");
    await vi.waitFor(() => expect(document.querySelector('[role="menuitem"]')).not.toBeNull());
    return [...document.querySelectorAll<HTMLElement>('[role="menuitem"]')];
  };
  return { owner, menu, select, options, open };
}

async function openSubmenu(trigger: HTMLElement) {
  press(trigger, "ArrowRight");
  await vi.waitFor(() => expect(trigger.getAttribute("aria-expanded")).toBe("true"));
  const submenu = document.getElementById(trigger.getAttribute("aria-controls")!)!;
  return [...submenu.querySelectorAll<HTMLElement>('[role="menuitem"]')];
}

test("groups actions by plugin in portalled UIKit submenus with one keyboard create-form handoff", async () => {
  const { owner, menu, select, open } = fixture();
  owner.style.overflow = "hidden";
  const items = await open();
  expect(owner.querySelector('[role="menu"]')).toBeNull();
  expect(document.querySelector('[role="menu"]')?.classList.contains("br-menu")).toBe(true);
  expect(items.map(item => item.textContent)).toEqual(["Simple CRM", "Cutroom Studio"]);
  expect(items.every(item => item.classList.contains("br-menu-item") && !item.classList.contains("br-button"))).toBe(true);
  await vi.waitFor(() => expect(document.activeElement).toBe(items[0]));
  const crm = await openSubmenu(items[0]!);
  expect(crm.map(item => item.textContent)).toEqual(["Create account", "Create contact"]);
  expect(owner.querySelector('[role="menu"]')).toBeNull();
  expect(document.querySelectorAll('[role="menu"].br-menu')).toHaveLength(2);
  await vi.waitFor(() => expect(document.activeElement).toBe(crm[0]));
  press(crm[0]!, "End");
  expect(document.activeElement).toBe(crm[1]);
  press(crm[1]!, "ArrowLeft");
  await vi.waitFor(() => expect(document.activeElement).toBe(items[0]));
  expect(document.querySelectorAll('[role="menu"]')).toHaveLength(1);
  press(items[0]!, "ArrowDown");
  expect(document.activeElement).toBe(items[1]);
  const studio = await openSubmenu(items[1]!);
  expect(studio.map(item => item.textContent)).toEqual(["Create project"]);
  const form = document.createElement("input"); document.body.append(form);
  select.mockImplementation(() => form.focus());
  press(studio[0]!, "Enter");
  await vi.waitFor(() => expect(select).toHaveBeenCalledExactlyOnceWith("project", menu.trigger));
  expect(document.querySelector('[role="menu"]')).toBeNull();
  expect(document.activeElement).toBe(form);
});

test("Escape closes without selecting and restores focus to the plus trigger", async () => {
  const { menu, select, open } = fixture();
  const items = await open();
  const submenu = await openSubmenu(items[0]!);
  press(submenu[0]!, "Escape");
  await vi.waitFor(() => expect(menu.trigger.getAttribute("aria-expanded")).toBe("false"));
  await vi.waitFor(() => expect(document.activeElement).toBe(menu.trigger));
  expect(select).not.toHaveBeenCalled();
});

test.each(["catalog changed", "catalog removed", "hidden", "inert", "removed", "disposed"])(
  "closes stale portalled items when %s and prevents their selection", async reason => {
    const { owner, menu, select, options, open } = fixture();
    const items = await open();
    const [stale] = await openSubmenu(items[0]!);
    if (reason === "catalog changed") menu.update(options.slice(1));
    if (reason === "catalog removed") menu.update([]);
    if (reason === "hidden") owner.hidden = true;
    if (reason === "inert") owner.setAttribute("inert", "");
    if (reason === "removed") owner.remove();
    if (reason === "disposed") menu.dispose();
    await vi.waitFor(() => expect(document.querySelector('[role="menu"]')).toBeNull());
    stale!.click();
    await Promise.resolve();
    expect(select).not.toHaveBeenCalled();
    if (reason === "catalog removed") expect(menu.element.hidden).toBe(true);
  },
);

test("renders publisher titles as plain text and hides a catalog without create actions", async () => {
  const title = '<img src="private" onerror="unexpected()">';
  const { menu, open } = fixture(() => title);
  menu.update([{ pluginId: "plain", id: "plain", title }]);
  const items = await open();
  expect(items[0]!.textContent).toBe(title);
  expect(items[0]!.querySelector("img")).toBeNull();
  const submenu = await openSubmenu(items[0]!);
  expect(submenu[0]!.textContent).toBe(title);
  expect(submenu[0]!.querySelector("img")).toBeNull();
  menu.update([]);
  expect(menu.element.hidden).toBe(true);
  expect(document.querySelector('[role="menu"]')).toBeNull();
});

test("keeps different plugins with the same display name separate", async () => {
  const { menu, select, open } = fixture(() => "Records");
  const items = await open();
  expect(items.map(item => item.textContent)).toEqual(["Records", "Records"]);
  const submenu = await openSubmenu(items[1]!);
  expect(submenu.map(item => item.textContent)).toEqual(["Create project"]);
  press(submenu[0]!, "Enter");
  await vi.waitFor(() => expect(select).toHaveBeenCalledExactlyOnceWith("project", menu.trigger));
});

test("uses the identity until an installed name is available without replacing the open menu", async () => {
  const [names, setNames] = createSignal<Record<string, string>>({});
  const { open } = fixture(id => names()[id]);
  const items = await open();
  expect(items.map(item => item.textContent)).toEqual(["crm", "studio"]);
  await openSubmenu(items[0]!);
  setNames({ crm: "Customer records", studio: "Studio" });
  expect(items.map(item => item.textContent)).toEqual(["Customer records", "Studio"]);
  expect(items[0]!.getAttribute("aria-expanded")).toBe("true");
  expect(document.querySelector('[role="menu"][aria-label="Customer records"]')).not.toBeNull();
});
