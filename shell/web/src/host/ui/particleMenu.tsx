import { Button, DropdownMenu, Icon, type IconName } from "@brane-uikit";
import { For, Show, createSignal, createUniqueId } from "solid-js";
import { render } from "solid-js/web";
import "./particle-menu.css";

export interface ParticleMenuAction {
  readonly id: string;
  readonly label: string;
  readonly icon: IconName;
  readonly disabled?: boolean;
  readonly run: (trigger: HTMLButtonElement) => void;
}

export type ParticleSize = "compact" | "regular" | "tall" | "wide" | "large";

/** Inline footprints: one or both grid columns, at a short, regular or full height. */
const PARTICLE_SIZES: readonly { readonly id: ParticleSize; readonly label: string;
  readonly wide: boolean; readonly height: number }[] = [
  { id: "compact", label: "Compact", wide: false, height: 3 },
  { id: "regular", label: "Regular", wide: false, height: 5.5 },
  { id: "tall", label: "Tall", wide: false, height: 9 },
  { id: "wide", label: "Wide", wide: true, height: 5.5 },
  { id: "large", label: "Large", wide: true, height: 9 },
];

function particleSize(owner: HTMLElement, fallback: () => ParticleSize): ParticleSize {
  return PARTICLE_SIZES.find(option => option.id === owner.dataset.particleSize)?.id ?? fallback();
}

/** The size choices with their footprints, shared by the size button and the ellipsis submenu. */
function ParticleSizeChoices(props: { readonly value: ParticleSize; readonly onChoose: (size: ParticleSize) => void }) {
  return (
    <DropdownMenu.RadioGroup value={props.value} aria-label="Card size">
      <For each={PARTICLE_SIZES}>{option => (
        <DropdownMenu.RadioItem class="br-menu-item" value={option.id} closeOnSelect
          onSelect={() => props.onChoose(option.id)}>
          <svg class="particle-size__footprint" viewBox="0 0 18 13" aria-hidden="true">
            <rect x=".5" y=".5" width="17" height="12" rx="2" />
            <rect x="2" y="2" width={option.wide ? 14 : 6.25} height={option.height} rx="1" />
          </svg>
          <DropdownMenu.ItemLabel>{option.label}</DropdownMenu.ItemLabel>
          <DropdownMenu.ItemIndicator><Icon name="check" /></DropdownMenu.ItemIndicator>
        </DropdownMenu.RadioItem>
      )}</For>
    </DropdownMenu.RadioGroup>
  );
}

/** Shared inline size control. The keyed card owns this local presentation state. */
export function createParticleSizeMenu(options: {
  readonly owner: HTMLElement;
  readonly title: () => string;
  readonly onLayoutChanged?: () => void;
  /** The size a card shows before one is chosen, such as Compact under the reader's density switch. */
  readonly defaultSize?: () => ParticleSize;
}) {
  const element = document.createElement("span");
  element.className = "particle-size";
  const effective = () => particleSize(options.owner, options.defaultSize ?? (() => "regular"));
  const [title, setTitle] = createSignal(options.title());
  const [size, setSize] = createSignal(effective());
  const [open, setOpen] = createSignal(false);
  let disposed = false;
  // A fullscreen app card has no inline size, so neither this menu nor the ellipsis submenu applies there.
  const available = () => !disposed && options.owner.isConnected &&
    !options.owner.closest("[hidden], [inert], .spatial-enhancement--full, .contextual-view--expanded");
  // The portalled choices must not outlive a filtered card or the inline presentation.
  const observer = new MutationObserver(() => { if (!available()) close(); });
  function close() {
    observer.disconnect();
    setOpen(false);
  }
  function changeOpen(next: boolean) {
    if (next && !available()) return;
    if (next) {
      setTitle(options.title());
      setSize(effective());
      observer.observe(document.body, { subtree: true, childList: true, attributes: true,
        attributeFilter: ["hidden", "inert", "class"] });
    } else observer.disconnect();
    setOpen(next);
  }
  /** Shows a size in place; undefined returns the card to having no chosen size. */
  function apply(next: ParticleSize | undefined) {
    if (next === undefined) {
      delete options.owner.dataset.particleSize;
      delete options.owner.dataset.particleWide;
    } else {
      options.owner.dataset.particleSize = next;
      options.owner.dataset.particleWide = String(PARTICLE_SIZES.some(option => option.id === next && option.wide));
    }
    setSize(effective());
    options.onLayoutChanged?.();
  }
  function choose(next: ParticleSize) {
    if (available()) apply(next);
  }
  const disposeRoot = render(() => (
    <span onClick={event => event.stopPropagation()} onPointerDown={event => event.stopPropagation()}
      onKeyDown={event => event.stopPropagation()} onFocusIn={event => event.stopPropagation()}>
    <DropdownMenu open={open()} onOpenChange={changeOpen} placement="bottom-end"
      gutter={5} fitViewport modal={false}>
      <DropdownMenu.Trigger as={Button} variant="quiet" type="button"
        class="br-icon-button particle-size__trigger" aria-label={`Card size: ${title()}`}
        data-ui-tooltip="Card size">
        <Icon name="resize" />
      </DropdownMenu.Trigger>
      <DropdownMenu.Portal>
        <DropdownMenu.Content class="br-popup br-menu particle-size__items" aria-label={`Card size: ${title()}`}>
          <ParticleSizeChoices value={size()} onChoose={choose} />
        </DropdownMenu.Content>
      </DropdownMenu.Portal>
    </DropdownMenu>
    </span>
  ), element);
  return {
    element,
    update() { setTitle(options.title()); setSize(effective()); if (open() && !available()) close(); },
    close,
    dispose() { disposed = true; close(); disposeRoot(); },
    /** The size the card shows, a guarded change, and whether sizing applies: for the submenu and the grip. */
    current: effective,
    choose,
    available,
    /** An unguarded change for the grip's live resize, which restores the card itself. */
    apply,
  };
}

const SIZE_LEVELS = ["compact", "regular", "tall"] as const;

/**
 * The size a corner drag lands on. Moving right or left past a third of the card's
 * width changes columns (only where the grid has two); each full 56px down or up
 * changes the height one step. Wide sizes have no compact height.
 */
export function particleSizeForDrag(start: ParticleSize, dx: number, dy: number,
  width: number, columns: number): ParticleSize {
  const from = start === "wide" ? { wide: true, level: 1 }
    : start === "large" ? { wide: true, level: 2 }
    : { wide: false, level: SIZE_LEVELS.indexOf(start) };
  const reach = Math.max(48, width / 3);
  const wide = columns > 1 ? (from.wide ? dx > -reach : dx > reach) : from.wide;
  const level = Math.max(wide ? 1 : 0, Math.min(2, from.level + Math.trunc(dy / 56)));
  return wide ? (level === 2 ? "large" : "wide") : SIZE_LEVELS[level]!;
}

/**
 * A pointer-only corner grip that resizes its card live, snapping between the sizes as the
 * pointer moves; release keeps the size and Escape restores the card. The size menu covers keyboards.
 */
export function createParticleResizeGrip(options: {
  readonly owner: HTMLElement;
  readonly current: () => ParticleSize;
  /** Shows a size in place; undefined returns the card to having no chosen size. */
  readonly apply: (size: ParticleSize | undefined) => void;
  readonly columns: () => number;
}) {
  const element = document.createElement("span");
  element.className = "particle-resize-grip";
  element.setAttribute("aria-hidden", "true");
  const hint = document.createElement("span");
  hint.className = "particle-resize-grip__hint";
  element.append(hint);
  let drag: { pointer: number; x: number; y: number; width: number; from: ParticleSize;
    original: ParticleSize | undefined; shown: ParticleSize } | undefined;
  let gesture: number | undefined;
  const available = () => options.owner.isConnected &&
    !options.owner.closest("[hidden], [inert], .spatial-enhancement--full");
  const show = (size: ParticleSize) => {
    hint.textContent = PARTICLE_SIZES.find(option => option.id === size)!.label;
  };
  // The gesture is followed on the window, so a release anywhere ends it even if capture is lost.
  const onMove = (event: PointerEvent) => {
    if (!drag || event.pointerId !== drag.pointer) return;
    // A move with the button up means the page never saw the release; the drag ends here.
    if ((event.buttons & 1) === 0) {
      finish(true);
      endGesture();
      return;
    }
    const target = particleSizeForDrag(drag.from, event.clientX - drag.x, event.clientY - drag.y,
      drag.width, options.columns());
    // The pill names only a size the card takes.
    if (target === drag.shown || !available()) return;
    drag.shown = target;
    show(target);
    // Back at its starting size the card is exactly as it was, with or without a chosen size.
    options.apply(target === drag.from ? drag.original : target);
  };
  // A context menu would take the release, so none opens mid-drag; leaving the window cancels it.
  const onMenu = (event: MouseEvent) => { event.preventDefault(); event.stopPropagation(); };
  const onBlur = () => { finish(false); endGesture(); };
  const onUp = (event: PointerEvent) => {
    if (event.pointerId !== gesture) return;
    event.stopPropagation();
    finish(true);
    endGesture();
    // The click that follows the release belongs to the gesture, never to the card under it.
    const swallow = (click: MouseEvent) => { click.stopPropagation(); click.preventDefault(); };
    window.addEventListener("click", swallow, { capture: true, once: true });
    setTimeout(() => window.removeEventListener("click", swallow, { capture: true }), 0);
  };
  const onCancel = (event: PointerEvent) => {
    if (event.pointerId !== gesture) return;
    finish(false);
    endGesture();
  };
  const onKey = (event: KeyboardEvent) => { if (event.key === "Escape") finish(false); };
  /** Ends a drag, keeping the size it shows or restoring the card as it was. */
  function finish(keep: boolean) {
    if (!drag) return;
    const { pointer, from, original, shown } = drag;
    drag = undefined;
    delete options.owner.dataset.particleResizing;
    try {
      if (element.hasPointerCapture(pointer)) element.releasePointerCapture(pointer);
    } catch {
      // Capture is best effort; the gesture is followed on the window.
    }
    if (!keep && shown !== from) options.apply(original);
  }
  function endGesture() {
    gesture = undefined;
    window.removeEventListener("pointermove", onMove, true);
    window.removeEventListener("pointerup", onUp, true);
    window.removeEventListener("pointercancel", onCancel, true);
    window.removeEventListener("keydown", onKey, true);
    window.removeEventListener("contextmenu", onMenu, true);
    window.removeEventListener("blur", onBlur);
  }
  // The grip's own events never reach the card's selection or navigation handlers.
  for (const type of ["click", "dblclick"]) element.addEventListener(type, event => event.stopPropagation());
  element.addEventListener("pointerdown", event => {
    event.stopPropagation();
    // A Ctrl+click is a secondary click on a Mac, so it never starts a drag.
    if (event.button !== 0 || event.ctrlKey || !available()) return;
    event.preventDefault();
    finish(false);
    endGesture();
    const from = options.current();
    const chosen = options.owner.dataset.particleSize;
    gesture = event.pointerId;
    drag = { pointer: event.pointerId, x: event.clientX, y: event.clientY,
      width: options.owner.getBoundingClientRect().width, from, shown: from,
      original: PARTICLE_SIZES.find(option => option.id === chosen)?.id };
    try {
      element.setPointerCapture(event.pointerId);
    } catch {
      // Capture is best effort; the gesture is followed on the window.
    }
    options.owner.dataset.particleResizing = "true";
    window.addEventListener("pointermove", onMove, true);
    window.addEventListener("pointerup", onUp, true);
    window.addEventListener("pointercancel", onCancel, true);
    window.addEventListener("keydown", onKey, true);
    window.addEventListener("contextmenu", onMenu, true);
    window.addEventListener("blur", onBlur);
    show(from);
  });
  // A card going away keeps whatever it shows; restoring it would lay out a disposed reader.
  return { element, dispose: () => { finish(true); endGesture(); } };
}

/** UIKit menu for keyed, imperative particle owners. Actions run after focus returns. */
export function createParticleMenu(options: {
  readonly owner: HTMLElement;
  readonly label: () => string;
  readonly actions: () => readonly ParticleMenuAction[];
  readonly available?: () => boolean;
  /** Offers the size menu's choices again as a Size submenu. */
  readonly size?: { readonly current: () => ParticleSize; readonly choose: (size: ParticleSize) => void;
    readonly available?: () => boolean };
  /** A quiet line under the actions, such as when the card was written and its relevance. */
  readonly note?: () => string | undefined;
}) {
  const element = document.createElement("span");
  element.className = "particle-menu";
  const [label, setLabel] = createSignal(options.label());
  const [open, setOpen] = createSignal(false);
  const [actions, setActions] = createSignal<readonly ParticleMenuAction[]>([]);
  const [size, setSize] = createSignal<ParticleSize>("regular");
  const [note, setNote] = createSignal<string>();
  const noteId = createUniqueId();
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
      setNote(options.note?.());
      if (options.size) setSize(options.size.current());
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
          aria-describedby={note() ? noteId : undefined}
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
          <Show when={options.size && (options.size.available?.() ?? true) ? options.size : undefined}>{sizing => <>
            <DropdownMenu.Separator class="br-menu-separator" />
            <DropdownMenu.Sub gutter={6} fitViewport overlap>
              <DropdownMenu.SubTrigger class="br-menu-item particle-menu__size" textValue="Size">
                <Icon name="resize" /><span>Size</span><Icon name="right" />
              </DropdownMenu.SubTrigger>
              <DropdownMenu.Portal>
                <DropdownMenu.SubContent class="br-popup br-menu particle-size__items" aria-label="Card size">
                  <ParticleSizeChoices value={size()} onChoose={next => {
                    if (!available()) return;
                    sizing().choose(next);
                    setSize(sizing().current());
                  }} />
                </DropdownMenu.SubContent>
              </DropdownMenu.Portal>
            </DropdownMenu.Sub>
          </>}</Show>
          <Show when={note()}>{text => <>
            <DropdownMenu.Separator class="br-menu-separator" />
            <div id={noteId} class="particle-menu__note">{text()}</div>
          </>}</Show>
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
