import { createSignal, Show } from "solid-js";
import { render } from "solid-js/web";
import { afterEach, beforeEach, expect, test, vi } from "vitest";
import { RestartDialog } from "./RestartDialog";
import { ProductSurfaceHost } from "./SurfaceHost";

vi.mock("../workspace/composition/ShellCompositionWorkspace", () => ({ ShellCompositionWorkspace: () => <div data-test-workspace /> }));
const disposers: (() => void)[] = [];
beforeEach(() => {
  vi.stubGlobal("ResizeObserver", class { observe() {} unobserve() {} disconnect() {} });
  vi.spyOn(window, "scrollTo").mockImplementation(() => undefined);
});
afterEach(() => {
  disposers.splice(0).forEach(dispose => dispose()); document.body.innerHTML = "";
  vi.unstubAllGlobals(); vi.restoreAllMocks();
});
function button(label: string) {
  const found = [...document.querySelectorAll<HTMLButtonElement>("button")]
    .find(item => item.textContent?.trim() === label || item.getAttribute("aria-label") === label);
  if (!found) throw new Error(`Missing button: ${label}`);
  return found;
}
function mount(restart?: (signal?: AbortSignal) => Promise<void>) {
  const host = document.createElement("div"); document.body.append(host);
  const [open, setOpen] = createSignal(true);
  disposers.push(render(() => <Show when={open()}><RestartDialog restart={restart} onClose={() => setOpen(false)} /></Show>, host));
}

test("Cancel is initially focused and neither opening nor cancelling restarts", async () => {
  const restart = vi.fn(async () => undefined);
  mount(restart);
  await vi.waitFor(() => expect(document.activeElement).toBe(button("Cancel")));
  expect(restart).not.toHaveBeenCalled();
  expect(document.querySelector('[role="alertdialog"]')?.textContent).toContain("queued prompts will pause");
  button("Cancel").click();
  await vi.waitFor(() => expect(document.querySelector('[role="alertdialog"]')).toBeNull());
  expect(restart).not.toHaveBeenCalled();
});

test("confirmation is single-shot, blocks dismissal while waiting, and reports an uncertain result", async () => {
  let reject!: (error: Error) => void;
  const restart = vi.fn(() => new Promise<void>((_resolve, failure) => { reject = failure; }));
  mount(restart);
  button("Restart").click(); button("Restart").click();
  expect(restart).toHaveBeenCalledOnce();
  expect(button("Restart").disabled).toBe(true);
  expect(button("Close restart dialog").disabled).toBe(true);
  document.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape", bubbles: true }));
  expect(document.querySelector('[role="alertdialog"]')).not.toBeNull();
  reject(new Error("The restart could not be verified."));
  await vi.waitFor(() => expect(document.querySelector('[role="alert"]')?.textContent).toContain("could not be verified"));
  expect(button("Restart").disabled).toBe(true);
  button("Close").click();
  expect(restart).toHaveBeenCalledOnce();
});

test("the System menu opens restart above About between separators even when workspace commands are locked", async () => {
  const restart = vi.fn(async () => undefined);
  const host = document.createElement("div"); document.body.append(host);
  disposers.push(render(() => <ProductSurfaceHost pluginSettings={undefined} pluginLifecycle={undefined}
    agenticHost={undefined} onboarding={undefined} pluginRegistries={undefined}
    workspaceAuthorityState="locked" restartRuntime={restart} />, host));
  const trigger = button("Open System menu");
  trigger.focus();
  trigger.dispatchEvent(new MouseEvent("pointerdown", { bubbles: true, button: 0 }));
  const item = [...document.querySelectorAll<HTMLElement>('[role="menuitem"]')].find(item => item.textContent === "Restart")!;
  expect(item.previousElementSibling?.matches('hr, [role="separator"]')).toBe(true);
  expect(item.nextElementSibling?.matches('hr, [role="separator"]')).toBe(true);
  expect(item.nextElementSibling?.nextElementSibling?.textContent).toBe("About");
  item.focus();
  item.dispatchEvent(new KeyboardEvent("keydown", { key: "Enter", bubbles: true }));
  await vi.waitFor(() => expect(document.querySelector('[role="alertdialog"]')).not.toBeNull());
  expect(restart).not.toHaveBeenCalled();
  button("Cancel").click();
  await vi.waitFor(() => expect(document.activeElement).toBe(trigger));
  expect(host.querySelector("[data-test-workspace]")).not.toBeNull();
});
