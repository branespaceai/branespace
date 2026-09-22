import { beforeEach, vi } from "vitest";

beforeEach(() => {
  vi.stubGlobal("ResizeObserver", class { observe() {} unobserve() {} disconnect() {} });
  vi.spyOn(window, "scrollTo").mockImplementation(() => {});
  Element.prototype.scrollIntoView ??= () => {};
});

export function profileButton(root: ParentNode, label: string): HTMLButtonElement {
  const find = (scope: ParentNode) => [...scope.querySelectorAll<HTMLButtonElement>("button")].find(item =>
    (item.getAttribute("aria-label") ?? item.textContent?.trim()) === label);
  let result = find(root);
  if (!result) {
    const menu = root.querySelector<HTMLButtonElement>('[aria-label="Go to profile step"]');
    if (menu && ["Purpose", "Name", "Model", "Agent & model", "Memory", "Computer", "Tools & connections", "Review"].includes(label)) {
      if (menu.disabled) return menu;
      if (menu.getAttribute("aria-expanded") !== "true") menu.dispatchEvent(new KeyboardEvent("keydown", { key: "ArrowDown", bubbles: true }));
      result = find(document.body);
    }
  }
  if (!result) throw new Error(`Button missing: ${label}`);
  return result;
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
