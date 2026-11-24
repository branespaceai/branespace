import { beforeEach, vi } from "vitest";

beforeEach(() => {
  vi.stubGlobal("ResizeObserver", class { observe() {} unobserve() {} disconnect() {} });
  vi.spyOn(window, "scrollTo").mockImplementation(() => {});
  Element.prototype.scrollIntoView ??= () => {};
});

export function profileButton(root: ParentNode, label: string): HTMLButtonElement {
  const find = (scope: ParentNode) => [...scope.querySelectorAll<HTMLButtonElement>("button")].find(item =>
    (item.getAttribute("aria-label") ?? item.textContent?.trim()) === label);
  const result = find(root);
  if (!result) throw new Error(`Button missing: ${label}`);
  return result;
}

export function profileStep(root: ParentNode, label: string): HTMLElement {
  const trigger = profileButton(root, "Go to profile step");
  if (trigger.disabled) throw new Error("Profile step navigation is disabled");
  if (trigger.getAttribute("aria-expanded") !== "true") trigger.dispatchEvent(new KeyboardEvent("keydown", { key: "ArrowDown", bubbles: true }));
  const menu = document.getElementById(trigger.getAttribute("aria-controls")!);
  const item = [...menu?.querySelectorAll<HTMLElement>('[role="menuitem"]') ?? []]
    .find(item => item.getAttribute("aria-label") === label);
  if (!item) throw new Error(`Profile step missing: ${label}`);
  return item;
}

export function profileControl(root: ParentNode, label: string): HTMLElement {
  const element = root.querySelector<HTMLElement>(`[aria-label="${label}"]`);
  if (!element) throw new Error(`Control missing: ${label}`);
  return element;
}

export function profileOptions(control: HTMLElement): HTMLElement[] {
  if (control.getAttribute("aria-expanded") !== "true") control.dispatchEvent(new KeyboardEvent("keydown", { key: "ArrowDown", bubbles: true }));
  const id = control.getAttribute("aria-controls");
  return [...(id ? document.getElementById(id) : null)?.querySelectorAll<HTMLElement>('[role="option"]') ?? []];
}

export function chooseProfileOption(control: HTMLElement, value: string) {
  if (control instanceof HTMLInputElement) control.focus();
  const option = profileOptions(control).find(item => item.dataset.value === value);
  if (!option) throw new Error(`Option missing: ${control.getAttribute("aria-label")} / ${value}`);
  if (control instanceof HTMLInputElement) {
    const options = profileOptions(control);
    // Combobox navigation does not wrap; start before any currently selected option.
    control.dispatchEvent(new KeyboardEvent("keydown", { key: "Home", bubbles: true }));
    for (let i = 0; i < options.length && control.getAttribute("aria-activedescendant") !== option.id; i++) {
      control.dispatchEvent(new KeyboardEvent("keydown", { key: "ArrowDown", bubbles: true }));
    }
    control.dispatchEvent(new KeyboardEvent("keydown", { key: "Enter", bubbles: true }));
    return;
  }
  option.focus();
  option.dispatchEvent(new KeyboardEvent("keydown", { key: "Enter", bubbles: true }));
}

export function profileValue(control: HTMLElement): string {
  return control.dataset.value ?? (control as HTMLInputElement).value ?? "";
}

export function changeProfileControl(control: HTMLElement, value: string) {
  if (control.getAttribute("role") === "combobox" || control.getAttribute("aria-haspopup") === "listbox") chooseProfileOption(control, value);
  else if (control instanceof HTMLInputElement) {
    control.value = value;
    control.dispatchEvent(new Event("input", { bubbles: true }));
  } else throw new Error(`Unsupported field: ${control.getAttribute("aria-label")}`);
}

export function nativeModelRow(root: ParentNode, label = "Image generation") {
  const title = label === "Web search" ? "Search the web" : "Generate images";
  const heading = [...root.querySelectorAll("h3")].find(item => item.textContent === title);
  if (!heading) throw new Error("Missing tool row " + title);
  return heading.closest("section")!;
}

export function openNativeModels(root: ParentNode, role = "Image generation") {
  const row = nativeModelRow(root, role);
  const toggle = row.querySelector<HTMLButtonElement>("header button")!;
  if (toggle.getAttribute("aria-expanded") === "true") profileButton(row, "Refresh models").click();
  else toggle.click();
}
