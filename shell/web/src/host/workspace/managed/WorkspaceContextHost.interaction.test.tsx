import { createSignal, onCleanup } from "solid-js";
import { afterEach, describe, expect, test, vi } from "vitest";
import type { ManagedContextOperations } from "../../../contracts/onboarding/managedContexts";
import { WorkspaceContextHost } from "./WorkspaceContextHost";
import { button, contexts, disposers, menu, mount, operations } from "./managedFixtures";

afterEach(() => { disposers.splice(0).forEach(dispose => dispose()); document.body.replaceChildren(); localStorage.clear(); vi.restoreAllMocks(); });
function selectorMount() {
  const node = document.createElement("div"); document.body.append(node); return node;
}
describe("explicit Personal and managed selection", () => {
  test("only mounts the switcher in its Settings slot and keeps the active workspace when that slot closes", async () => {
    const [slot, setSlot] = createSignal<HTMLElement>(); const api = operations();
    mount(() => <WorkspaceContextHost contexts={contexts()} conversations={api} selectorMount={slot()} personal={() => <p>Personal view</p>} />);
    expect(document.querySelector('[aria-label="Choose workspace"]')).toBeNull();
    const settingsSlot = selectorMount(); setSlot(settingsSlot);
    expect(settingsSlot.querySelector('[aria-label="Choose workspace"]')).not.toBeNull();
    await menu("Choose workspace", "Company · https://workspace.example"); button("Switch workspace").click();
    await vi.waitFor(() => expect(api.sessionState).toHaveBeenCalledOnce());
    setSlot(undefined);
    expect(settingsSlot.childElementCount).toBe(0);
    expect(document.querySelector('[aria-label="Choose workspace"]')).toBeNull();
    expect(document.querySelector('[aria-label="Managed conversation workspace"]')).not.toBeNull();
    expect(document.body.textContent).not.toContain("Personal view");
  });
  test("defaults to Personal without a human session and confirms clearing unsent drafts before switching", async () => {
    const api = operations(); const local = contexts(); const cleanup = vi.fn(); let mounts = 0;
    const Personal = () => { mounts++; onCleanup(cleanup); return <p>Personal view</p>; };
    mount(() => <WorkspaceContextHost contexts={local} conversations={api} selectorMount={selectorMount()} personal={() => <Personal />} />);
    expect(document.body.textContent).toContain("Personal view"); expect(api.sessionState).not.toHaveBeenCalled();
    await menu("Choose workspace", "Company · https://workspace.example");
    expect(document.body.textContent).toContain("Unsent text"); expect(cleanup).not.toHaveBeenCalled();
    button("Cancel").click(); expect(api.sessionState).not.toHaveBeenCalled();
    await menu("Choose workspace", "Company · https://workspace.example"); button("Switch workspace").click();
    await vi.waitFor(() => expect(api.sessionState).toHaveBeenCalledOnce()); expect(cleanup).toHaveBeenCalledOnce();
    expect(document.body.textContent).not.toContain("Personal view");
    await menu("Choose workspace", "Personal"); button("Switch workspace").click();
    await vi.waitFor(() => expect(document.body.textContent).toContain("Personal view")); expect(mounts).toBe(2);
  });
  test("an unavailable saved selection never mounts Personal as a fallback", async () => {
    const [available, setAvailable] = createSignal<ManagedContextOperations | undefined>(contexts()); const personal = vi.fn(() => <p>Personal view</p>);
    mount(() => <WorkspaceContextHost contexts={available()} conversations={operations()} selectorMount={selectorMount()} personal={personal} />);
    await menu("Choose workspace", "Company · https://workspace.example"); button("Switch workspace").click();
    await vi.waitFor(() => expect(document.querySelector('[aria-label="Managed conversation workspace"]')).not.toBeNull());
    setAvailable(undefined);
    await vi.waitFor(() => expect(document.body.textContent).toContain("This managed workspace cannot currently be opened"));
    expect(personal).toHaveBeenCalledOnce(); expect(document.body.textContent).not.toContain("Personal view");
  });
  test("refreshing identical connection metadata does not remount or clear the current managed draft", async () => {
    const api = operations(); const local = contexts();
    mount(() => <WorkspaceContextHost contexts={local} conversations={api} selectorMount={selectorMount()} personal={() => <p>Personal view</p>} />);
    await menu("Choose workspace", "Company · https://workspace.example"); button("Switch workspace").click();
    await vi.waitFor(() => expect(document.querySelector("textarea")).not.toBeNull());
    const textarea = document.querySelector("textarea")!; textarea.value = "Draft stays"; textarea.dispatchEvent(new Event("input", { bubbles: true }));
    button("Choose workspace").dispatchEvent(new KeyboardEvent("keydown", { key: "ArrowDown", bubbles: true }));
    await vi.waitFor(() => expect(local.list).toHaveBeenCalledTimes(3));
    expect(document.querySelector("textarea")).toBe(textarea); expect(textarea.value).toBe("Draft stays"); expect(api.sessionState).toHaveBeenCalledOnce();
  });
});
