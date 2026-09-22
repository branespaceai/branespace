import { DropdownMenu } from "@brane-uikit";
import { Show, type JSX } from "solid-js";

/** Keep the menu visible while standalone host tests exercise module lifetimes. */
export function renderModuleMenu(items: () => JSX.Element, empty: () => boolean) {
  return <DropdownMenu open modal={false}>
    <DropdownMenu.Trigger>Modules</DropdownMenu.Trigger>
    <DropdownMenu.Content>{items()}<Show when={empty()}>No installed module managers.</Show></DropdownMenu.Content>
  </DropdownMenu>;
}

export function activateMenuItem(item: HTMLElement) {
  item.dispatchEvent(new KeyboardEvent("keydown", { key: "Enter", bubbles: true, cancelable: true }));
}
