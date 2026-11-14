import { Button, DropdownMenu, Icon } from "@brane-uikit";
import { For, batch, createSignal } from "solid-js";
import { render } from "solid-js/web";
import { setUiTooltip } from "../ui/tooltipOverlay";

interface CreateOption {
  readonly pluginId: string;
  readonly id: string;
  readonly title: string;
}

/** UIKit presentation for the host's already validated create declarations. */
export function createDomainRecordMenu(
  onSelect: (id: string, trigger: HTMLButtonElement) => void,
  pluginName: (id: string) => string | undefined = () => undefined,
) {
  const element = document.createElement("div");
  element.className = "domain-record-create-menu";
  element.hidden = true;
  const [options, setOptions] = createSignal<readonly CreateOption[]>([]);
  const [open, setOpen] = createSignal(false);
  const groups = () => {
    const byPlugin = new Map<string, CreateOption[]>();
    for (const option of options()) {
      const items = byPlugin.get(option.pluginId);
      if (items) items.push(option);
      else byPlugin.set(option.pluginId, [option]);
    }
    return [...byPlugin].map(([pluginId, items]) => ({ pluginId, items }));
  };
  let trigger!: HTMLButtonElement;
  let pending: CreateOption | undefined;
  let disposed = false;
  const available = () => !disposed && element.isConnected &&
    !element.closest('[hidden], [inert], [aria-hidden="true"]') && options().length > 0;
  // Observe only this trigger's ancestors while open, never the whole subtree.
  const observer = new MutationObserver(() => { if (!available()) close(); });
  function close() {
    pending = undefined;
    observer.disconnect();
    setOpen(false);
  }
  function changeOpen(next: boolean) {
    if (next && !available()) return;
    observer.disconnect();
    if (next) {
      for (let owner: HTMLElement | null = element; owner; owner = owner.parentElement) {
        observer.observe(owner, { childList: true, attributes: true,
          attributeFilter: ["hidden", "inert", "aria-hidden"] });
      }
    }
    setOpen(next);
  }
  const disposeRoot = render(() => (
    <DropdownMenu open={open()} onOpenChange={changeOpen} placement="right-start"
      gutter={8} fitViewport modal={false}>
      <DropdownMenu.Trigger as={Button} ref={trigger} type="button"
        class="domain-record-create-menu__trigger" aria-label="New record">
        <Icon name="plus" /><span class="domain-record-create-menu__label">New record</span>
      </DropdownMenu.Trigger>
      <DropdownMenu.Portal>
        <DropdownMenu.Content class="br-popup br-menu domain-record-create-menu__content" aria-label="Create a record"
          onCloseAutoFocus={event => {
            if (!available()) event.preventDefault();
            const selected = pending;
            pending = undefined;
            if (selected) queueMicrotask(() => {
              if (available() && options().includes(selected)) onSelect(selected.id, trigger);
            });
          }}>
          <For each={groups()}>{group => {
            const label = () => pluginName(group.pluginId) || group.pluginId;
            return <DropdownMenu.Sub gutter={6} fitViewport overlap>
              <DropdownMenu.SubTrigger class="br-menu-item" textValue={label()}>
                <span>{label()}</span><Icon name="right" />
              </DropdownMenu.SubTrigger>
              <DropdownMenu.Portal>
                <DropdownMenu.SubContent class="br-popup br-menu domain-record-create-menu__content" aria-label={label()}>
                  <For each={group.items}>{option => (
                    <DropdownMenu.Item class="br-menu-item" textValue={option.title}
                      onSelect={() => { if (available()) pending = option; }}>
                      <DropdownMenu.ItemLabel>{option.title}</DropdownMenu.ItemLabel>
                    </DropdownMenu.Item>
                  )}</For>
                </DropdownMenu.SubContent>
              </DropdownMenu.Portal>
            </DropdownMenu.Sub>;
          }}</For>
        </DropdownMenu.Content>
      </DropdownMenu.Portal>
    </DropdownMenu>
  ), element);
  setUiTooltip(trigger, "Create a record from an installed module");
  return {
    element, trigger,
    update(next: readonly CreateOption[]) {
      batch(() => { close(); setOptions(next); element.hidden = next.length === 0; });
    },
    dispose() { if (disposed) return; disposed = true; close(); disposeRoot(); element.remove(); },
  };
}
