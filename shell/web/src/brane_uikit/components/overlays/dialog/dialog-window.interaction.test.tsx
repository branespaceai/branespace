import { createSignal, onCleanup, onMount, Show } from "solid-js";
import { render } from "solid-js/web";
import { afterEach, expect, test, vi } from "vitest";
import { DropdownMenu } from "../menu/menu";
import { DialogWindow } from "./dialog-window";

const disposers: (() => void)[] = [];
afterEach(() => {
  disposers.splice(0).reverse().forEach(dispose => dispose());
  document.body.replaceChildren();
});
function mount(view: () => ReturnType<typeof DialogWindow>) {
  const host = document.createElement("div");
  document.body.append(host);
  disposers.push(render(view, host));
}
function key(target: Element, value: string) {
  target.dispatchEvent(new KeyboardEvent("keydown", { key: value, bubbles: true, cancelable: true }));
}
const tick = () => new Promise(resolve => setTimeout(resolve, 0));

test("a dialog with conditional visibility releases its subscriptions after autofocus and disposal", async () => {
  const [open, setOpen] = createSignal(true);
  const [navigating] = createSignal(false);
  const observedOpen = vi.fn(open);
  const focused = vi.fn();
  mount(() => <DialogWindow open={observedOpen() && !navigating()} title="Review update"
    onOpenAutoFocus={focused} onClose={() => setOpen(false)}>Review</DialogWindow>);
  await vi.waitFor(() => expect(focused).toHaveBeenCalledOnce());
  disposers.pop()!();
  await tick();
  observedOpen.mockClear();
  setOpen(false);
  expect(observedOpen).not.toHaveBeenCalled();
});

test("retains explicitly persistent content without mounting a closed modal's focus scope", async () => {
  const [open, setOpen] = createSignal(false);
  const mounted = vi.fn(), cleaned = vi.fn();
  function Content() {
    onMount(mounted);
    onCleanup(cleaned);
    return <input aria-label="Saved draft" />;
  }
  mount(() => <DialogWindow open={open()} keepContentMounted title="Settings" onClose={() => setOpen(false)}>
    <Content />
  </DialogWindow>);
  expect(mounted).toHaveBeenCalledOnce();
  expect(document.querySelector('[role="dialog"]')).toBeNull();
  expect(document.body.style.pointerEvents).not.toBe("none");
  setOpen(true);
  await tick();
  const draft = document.querySelector<HTMLInputElement>('input[aria-label="Saved draft"]')!;
  draft.value = "Keep this draft";
  setOpen(false);
  await tick();
  setOpen(true);
  await tick();
  expect(document.querySelector('input[aria-label="Saved draft"]')).toBe(draft);
  expect(draft.value).toBe("Keep this draft");
  expect(mounted).toHaveBeenCalledOnce();
  expect(cleaned).not.toHaveBeenCalled();
});

test("a nested alert closes alone and returns focus to its parent action", async () => {
  const [nested, setNested] = createSignal(false);
  const closeParent = vi.fn();
  mount(() => <DialogWindow title="Parent" onClose={closeParent}>
    <button onClick={() => setNested(true)}>Open confirmation</button>
    <Show when={nested()}><DialogWindow role="alertdialog" title="Confirm" onClose={() => setNested(false)}>
      <button>Cancel</button>
    </DialogWindow></Show>
  </DialogWindow>);
  const trigger = document.querySelector<HTMLButtonElement>('.br-dialog-window__body > button')!;
  trigger.focus(); trigger.click();
  await tick();
  key(document.querySelector('[role="alertdialog"]')!, "Escape");
  await vi.waitFor(() => expect(document.querySelector('[role="alertdialog"]')).toBeNull());
  expect(closeParent).not.toHaveBeenCalled();
  await vi.waitFor(() => expect(document.activeElement).toBe(trigger));
});

test("Escape dismisses a portaled menu before its dialog", async () => {
  const close = vi.fn();
  mount(() => <DialogWindow title="With menu" onClose={close}>
    <DropdownMenu>
      <DropdownMenu.Trigger>Options</DropdownMenu.Trigger>
      <DropdownMenu.Portal><DropdownMenu.Content>
        <DropdownMenu.Item>Choice</DropdownMenu.Item>
      </DropdownMenu.Content></DropdownMenu.Portal>
    </DropdownMenu>
  </DialogWindow>);
  const trigger = document.querySelector<HTMLButtonElement>('[aria-haspopup="true"]')!;
  trigger.dispatchEvent(new MouseEvent("pointerdown", { button: 0, bubbles: true }));
  await tick();
  key(document.querySelector('[role="menuitem"]')!, "Escape");
  await vi.waitFor(() => expect(document.querySelector('[role="menu"]')).toBeNull());
  expect(close).not.toHaveBeenCalled();
  key(trigger, "Escape");
  expect(close).toHaveBeenCalledOnce();
});

test("a wizard ignores the backdrop and requests its explicit close flow on Escape", async () => {
  const close = vi.fn();
  mount(() => <DialogWindow title="Wizard" dismissOnOutside={false} onClose={close}>Steps</DialogWindow>);
  await tick();
  document.querySelector('.br-overlay')!.dispatchEvent(new MouseEvent("pointerdown", { button: 0, bubbles: true }));
  expect(close).not.toHaveBeenCalled();
  key(document.querySelector('[role="dialog"]')!, "Escape");
  expect(close).toHaveBeenCalledOnce();
});
