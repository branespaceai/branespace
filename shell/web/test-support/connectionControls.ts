import { afterEach, beforeEach, expect, vi } from "vitest";

beforeEach(() => {
  vi.stubGlobal("ResizeObserver", class { observe() {} unobserve() {} disconnect() {} });
  vi.spyOn(window, "scrollTo").mockImplementation(() => {});
});
afterEach(() => { vi.unstubAllGlobals(); vi.restoreAllMocks(); });

export async function chooseConnectionOption(root: ParentNode, label: string, value: string) {
  const trigger = root.querySelector<HTMLButtonElement>(`button[aria-label="${label}"]`);
  if (!trigger) throw new Error(`Missing select: ${label}`);
  await new Promise(resolve => setTimeout(resolve, 0));
  trigger.focus();
  trigger.dispatchEvent(new KeyboardEvent("keydown", { key: "ArrowDown", bubbles: true }));
  await vi.waitFor(() => expect(document.querySelector('[role="listbox"]')).not.toBeNull());
  let option: HTMLElement | undefined;
  await vi.waitFor(() => {
    option = Array.from(document.querySelectorAll<HTMLElement>('[role="option"]')).find(item => item.dataset.value === value);
    expect(option, `Option ${value} for ${label}`).toBeDefined();
  });
  option!.focus();
  option!.dispatchEvent(new KeyboardEvent("keydown", { key: "Enter", bubbles: true }));
  await vi.waitFor(() => expect(trigger.getAttribute("aria-expanded")).toBe("false"));
}

export function openConnectionDisclosure(root: ParentNode, label: string) {
  const trigger = Array.from(root.querySelectorAll<HTMLButtonElement>(".br-accordion__trigger"))
    .find(item => item.textContent?.trim() === label);
  if (!trigger) throw new Error(`Missing disclosure: ${label}`);
  trigger.click();
}
