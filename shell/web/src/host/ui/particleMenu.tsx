import { Button, DropdownMenu, Icon, createIconElement, type IconName } from "@brane-uikit";
import { For, createSignal } from "solid-js";
import { render } from "solid-js/web";
import "./particle-menu.css";

export interface ParticleMenuAction {
  readonly id: string;
  readonly label: string;
  readonly icon: IconName;
  readonly disabled?: boolean;
  readonly run: (trigger: HTMLButtonElement) => void;
}

/** Shared inline-width control. The keyed card owns this local presentation state. */
export function createParticleWidthToggle(options: {
  readonly owner: HTMLElement;
  readonly title: () => string;
  readonly onLayoutChanged?: () => void;
}) {
  const element = document.createElement("button");
  element.type = "button";
  element.className = "br-button br-icon-button particle-width-toggle";
  element.dataset.variant = "quiet";
  const update = () => {
    const wide = options.owner.dataset.particleWide === "true";
    element.setAttribute("aria-label", `Full width: ${options.title()}`);
    element.setAttribute("aria-pressed", String(wide));
    element.title = wide ? "Restore card width" : "Stretch to full width";
    element.replaceChildren(createIconElement(wide ? "collapseHorizontal" : "expandHorizontal"));
  };
  // Native events stop before the card's selection and navigation handlers.
  for (const type of ["click", "pointerdown", "keydown", "focusin"])
    element.addEventListener(type, event => event.stopPropagation());
  element.addEventListener("click", () => {
    if (!options.owner.isConnected || options.owner.closest("[hidden], [inert], .spatial-enhancement--full")) return;
    options.owner.dataset.particleWide = String(options.owner.dataset.particleWide !== "true");
    update();
    options.onLayoutChanged?.();
  });
  update();
  return { element, update };
}

/** UIKit menu for keyed, imperative particle owners. Actions run after focus returns. */
export function createParticleMenu(options: {
  readonly owner: HTMLElement;
  readonly label: () => string;
  readonly actions: () => readonly ParticleMenuAction[];
  readonly available?: () => boolean;
}) {
  const element = document.createElement("span");
  element.className = "particle-menu";
  const [label, setLabel] = createSignal(options.label());
  const [open, setOpen] = createSignal(false);
  const [actions, setActions] = createSignal<readonly ParticleMenuAction[]>([]);
  let trigger!: HTMLButtonElement;
  let pending: string | undefined;
  let disposed = false;
  const available = () => !disposed && options.owner.isConnected &&
    !options.owner.closest("[hidden], [inert], .spatial-enhancement--full") &&
    (options.available?.() ?? true);
  // Portalled items must not outlive a filtered card, inactive workspace or source.
  const observer = new MutationObserver(() => { if (!available()) close(); });
  function close() {
    pending = undefined;
    observer.disconnect();
    setOpen(false);
  }
  function changeOpen(next: boolean) {
    if (next && !available()) return;
    if (next) {
      setLabel(options.label());
      setActions(options.actions());
      observer.observe(document.body, { subtree: true, childList: true, attributes: true,
        attributeFilter: ["hidden", "inert", "class"] });
    } else observer.disconnect();
    setOpen(next);
  }
  const disposeRoot = render(() => (
    <span onClick={event => event.stopPropagation()} onPointerDown={event => event.stopPropagation()}
      onKeyDown={event => event.stopPropagation()} onFocusIn={event => event.stopPropagation()}>
    <DropdownMenu open={open()} onOpenChange={changeOpen} placement="bottom-end"
      gutter={5} fitViewport modal={false}>
      <DropdownMenu.Trigger as={Button} ref={trigger} variant="quiet" type="button"
        class="br-icon-button particle-menu__trigger" aria-label={label()}>
        <Icon name="more" />
      </DropdownMenu.Trigger>
      <DropdownMenu.Portal>
        <DropdownMenu.Content class="br-popup br-menu particle-menu__items" aria-label={label()}
          onCloseAutoFocus={event => {
            if (!available()) event.preventDefault();
            const id = pending;
            pending = undefined;
            if (id !== undefined) queueMicrotask(() => {
              if (!available()) return;
              const action = options.actions().find(candidate => candidate.id === id);
              if (action && !action.disabled) action.run(trigger);
            });
          }}>
          <For each={actions()}>{action => (
            <DropdownMenu.Item class="br-menu-item" textValue={action.label} disabled={action.disabled}
              onSelect={() => { if (available()) pending = action.id; }}>
              <Icon name={action.icon} /><DropdownMenu.ItemLabel>{action.label}</DropdownMenu.ItemLabel>
            </DropdownMenu.Item>
          )}</For>
        </DropdownMenu.Content>
      </DropdownMenu.Portal>
    </DropdownMenu>
    </span>
  ), element);
  return {
    element, trigger,
    update() { setLabel(options.label()); if (open() && !available()) close(); },
    close,
    dispose() { disposed = true; close(); disposeRoot(); },
  };
}
