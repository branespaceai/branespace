import { Button, DropdownMenu, Icon } from "@brane-uikit";
import { For, batch, createSignal } from "solid-js";
import { render } from "solid-js/web";

export interface ProfileMenuOption {
  readonly value: string;
  readonly label: string;
}

export interface ProfileMenuControl {
  readonly element: HTMLDivElement;
  readonly trigger: HTMLButtonElement;
  update(options: readonly ProfileMenuOption[], value: string, placeholder?: string): void;
  setValue(value: string): void;
  setDisabled(disabled: boolean): void;
  close(): void;
  dispose(): void;
}

/** Mount the Solid menu at the imperative workspace's presentation boundary. */
export function createProfileMenu(id: string, onSelect: (value: string) => void): ProfileMenuControl {
  const element = document.createElement("div");
  element.className = "agentic-field--profile";
  const [options, setOptions] = createSignal<readonly ProfileMenuOption[]>([]);
  const [value, setValue] = createSignal("");
  const [placeholder, setPlaceholder] = createSignal("Choose a saved run profile");
  const [disabled, setDisabled] = createSignal(true);
  const [open, setOpen] = createSignal(false);
  const label = () => options().find((option) => option.value === value())?.label ?? placeholder();
  let trigger!: HTMLButtonElement;
  const dispose = render(() => (
    <DropdownMenu open={open()} onOpenChange={setOpen} placement="top-start" gutter={6} fitViewport modal={false}>
      <DropdownMenu.Trigger as={Button} ref={trigger} id={id} type="button" variant="quiet"
        class="agentic-profile-trigger" aria-label="Active profile" value={value()}
        disabled={disabled() || options().length === 0} title={label()}>
        <span class="agentic-profile-trigger__label">{label()}</span><Icon name="chevron" />
      </DropdownMenu.Trigger>
      <DropdownMenu.Portal>
        <DropdownMenu.Content class="br-popup br-menu agentic-profile-menu" aria-label="Saved run profiles">
          <DropdownMenu.RadioGroup value={value()} onChange={(next) => {
            if (!disabled() && options().some((option) => option.value === next)) onSelect(next);
          }}>
            <For each={options()}>{(option) => (
              <DropdownMenu.RadioItem class="br-menu-item" value={option.value} data-profile-id={option.value}
                textValue={option.label} disabled={disabled()} closeOnSelect>
                <DropdownMenu.ItemLabel>{option.label}</DropdownMenu.ItemLabel>
                <DropdownMenu.ItemIndicator><Icon name="check" /></DropdownMenu.ItemIndicator>
              </DropdownMenu.RadioItem>
            )}</For>
          </DropdownMenu.RadioGroup>
        </DropdownMenu.Content>
      </DropdownMenu.Portal>
    </DropdownMenu>
  ), element);
  return {
    element, trigger, dispose,
    update(next, selected, emptyLabel = "Choose a saved run profile") {
      batch(() => {
        setOptions(next);
        setValue(next.some((option) => option.value === selected) ? selected : "");
        setPlaceholder(emptyLabel);
        if (!next.length) setOpen(false);
      });
    },
    setValue,
    setDisabled(next) { batch(() => { setDisabled(next); if (next) setOpen(false); }); },
    close: () => setOpen(false),
  };
}
