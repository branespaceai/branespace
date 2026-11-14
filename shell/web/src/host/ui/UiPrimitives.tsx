import { Button, Collapsible, Icon, type ButtonProps } from "@brane-uikit";
import {
  Show,
  createEffect,
  createSignal,
  createUniqueId,
  onCleanup,
  onMount,
  splitProps,
  type JSX,
} from "solid-js";
import { Portal } from "solid-js/web";

import { bindUiTooltips, setUiTooltip } from "./tooltipOverlay";

export type UiAlertSeverity = "error" | "info" | "success" | "warning";
export type UiLoadingIndicatorVariant = "circular" | "linear";

/** Compact facts, shared by setup review and settings; rows use native table semantics. */
export function UiKeyValueTable(props: {
  readonly label: string;
  readonly class?: string;
  readonly compact?: boolean;
  readonly children: JSX.Element;
}) {
  return <table class={`ui-key-value-table ${props.class ?? ""}`}
    data-compact={props.compact ? "" : undefined} aria-label={props.label}>
    <tbody>{props.children}</tbody>
  </table>;
}

/** One compact decision surface; owners retain exact requests and authority. */
export function UiApprovalPanel(props: {
  readonly heading: JSX.Element;
  readonly description: JSX.Element;
  readonly actions: JSX.Element;
  readonly children: JSX.Element;
}) {
  return <UiAlert severity="warning" class="ui-approval">
    <div class="ui-approval__header">{props.heading}<div class="ui-approval__actions">{props.actions}</div></div>
    <div class="ui-approval__description">{props.description}</div>
    <div class="ui-approval__body">{props.children}</div>
  </UiAlert>;
}

/** Supplementary consent metadata only; request and destination stay visible. */
export function UiApprovalDetails(props: { readonly children: JSX.Element }) {
  const [open, setOpen] = createSignal(false);
  return <Collapsible class="br-collapsible ui-approval__details" open={open()} onOpenChange={setOpen} forceMount>
    <Collapsible.Trigger as={Button} variant="quiet" class="br-collapsible__trigger">
      <Icon name="chevron" />Approval details
    </Collapsible.Trigger>
    <Collapsible.Content class="br-collapsible__content" hidden={!open()}>{props.children}</Collapsible.Content>
  </Collapsible>;
}

export function UiCloseIcon() {
  return (
    <svg viewBox="0 0 20 20" aria-hidden="true">
      <path d="m5 5 10 10M15 5 5 15" />
    </svg>
  );
}

export function UiRefreshIcon() {
  return (
    <svg viewBox="0 0 20 20" aria-hidden="true">
      <path d="M15.4 6.1A6.2 6.2 0 1 0 16 12" />
      <path d="M15.4 2.8v3.8h-3.8" />
    </svg>
  );
}

interface UiAlertProps {
  readonly severity?: UiAlertSeverity;
  readonly title?: string;
  readonly role?: "alert" | "status";
  readonly class?: string;
  readonly children: JSX.Element;
  readonly actions?: JSX.Element;
  readonly onDismiss?: () => void;
}

export function UiAlert(props: UiAlertProps) {
  const severity = () => props.severity ?? "info";
  return (
    <div
      data-tone={severity()}
      class={`br-notice ui-alert ui-alert--${severity()}${props.class ? ` ${props.class}` : ""}`}
      role={props.role ?? (severity() === "error" ? "alert" : undefined)}
    >
      <span class="ui-alert__icon" aria-hidden="true">
        <AlertIcon severity={severity()} />
      </span>
      <div class="ui-alert__content">
        <Show when={props.title}>
          {(title) => <strong class="ui-alert__title">{title()}</strong>}
        </Show>
        <div class="ui-alert__message">{props.children}</div>
        <Show when={props.actions}>
          {(actions) => <div class="ui-alert__actions">{actions()}</div>}
        </Show>
      </div>
      <Show when={props.onDismiss !== undefined}>
        <Button variant="quiet"
          class="ui-alert__dismiss"
          type="button"
          aria-label="Dismiss notification"
          onClick={() => props.onDismiss?.()}
        >
          <svg viewBox="0 0 20 20" aria-hidden="true">
            <path d="m5 5 10 10M15 5 5 15" />
          </svg>
        </Button>
      </Show>
    </div>
  );
}

interface UiLoadingIndicatorProps {
  readonly label: string;
  readonly variant?: UiLoadingIndicatorVariant;
  readonly class?: string;
}

export function UiLoadingIndicator(props: UiLoadingIndicatorProps) {
  const variant = () => props.variant ?? "circular";
  return (
    <div
      class={`ui-loading-indicator ui-loading-indicator--${variant()}${props.class ? ` ${props.class}` : ""}`}
      role="status"
      aria-live="polite"
      aria-atomic="true"
    >
      <span class="ui-loading-indicator__graphic" aria-hidden="true">
        <span class="ui-loading-indicator__bar" />
      </span>
      <span class="ui-loading-indicator__label">{props.label}</span>
    </div>
  );
}

// The caller still owns errors, recovery and permission checks. This button
// only follows the clicked action's promise, including its final status read.
export function UiAsyncButton(props: Omit<ButtonProps, "onClick"> & {
  readonly onClick: () => Promise<unknown> | void;
}) {
  const [local, rest] = splitProps(props, ["onClick", "disabled", "class", "children", "variant"]);
  const [pending, setPending] = createSignal(false);
  let disposed = false;
  onCleanup(() => { disposed = true; });

  async function activate() {
    if (pending() || local.disabled) return;
    setPending(true);
    try {
      await local.onClick();
    } finally {
      if (!disposed) setPending(false);
    }
  }

  return <Button variant={local.variant ?? "secondary"} type="button" {...rest} class={`ui-async-button ${local.class ?? ""}`}
    disabled={local.disabled || pending()} aria-busy={pending()} onClick={activate}>
    {local.children}
    <span class="ui-async-button__spinner" aria-hidden="true" hidden={!pending()} />
  </Button>;
}

interface UiTooltipProps {
  readonly label: string;
  readonly children: (descriptionId: string) => JSX.Element;
  readonly enterDelayMs?: number;
  readonly material?: "glass";
}

interface UiPopoverMenuProps {
  readonly label: string;
  readonly tooltip?: string;
  readonly class?: string;
  readonly panelClass?: string;
  readonly children: (dismiss: () => void) => JSX.Element;
}

interface PopoverPosition {
  readonly left: number;
  readonly top: number;
  readonly placement: "bottom" | "top";
}

const UI_POPOVER_OPEN_EVENT = "branespace:ui-popover-open";

export function UiTooltip(props: UiTooltipProps) {
  const descriptionId = `ui-tooltip-${createUniqueId()}`;
  let anchor: HTMLSpanElement | undefined;

  createEffect(() => {
    const currentAnchor = anchor;
    if (currentAnchor === undefined) return;
    setUiTooltip(currentAnchor, props.label, {
      describedElement: tooltipDescriptionTarget(currentAnchor, descriptionId),
    });
  });

  onMount(() => {
    const currentAnchor = anchor;
    if (currentAnchor === undefined) return;
    setUiTooltip(currentAnchor, props.label, {
      describedElement: tooltipDescriptionTarget(currentAnchor, descriptionId),
    });
    const binding = bindUiTooltips(currentAnchor, {
      enterDelayMs: () => props.enterDelayMs ?? 320,
      tooltipId: descriptionId,
      material: props.material,
    });
    onCleanup(() => binding.dispose());
  });

  return (
    <span
      class="ui-tooltip-anchor"
      ref={(element) => {
        anchor = element;
      }}
    >
      {props.children(descriptionId)}
    </span>
  );
}

function tooltipDescriptionTarget(
  anchor: HTMLElement,
  descriptionId: string,
): HTMLElement {
  return (
    Array.from(
      anchor.querySelectorAll<HTMLElement>("[aria-describedby]"),
    ).find((element) =>
      (element.getAttribute("aria-describedby") ?? "")
        .split(/\s+/)
        .includes(descriptionId),
    ) ?? anchor
  );
}

/**
 * A compact, light-dismiss menu whose panel is portaled out of clipped cards.
 * The nearest dialog remains the overlay owner so a modal dialog keeps its
 * native top-layer and focus boundary.
 */
export function UiPopoverMenu(props: UiPopoverMenuProps) {
  const menuId = `ui-popover-menu-${createUniqueId()}`;
  const [open, setOpen] = createSignal(false);
  const [overlayMount, setOverlayMount] = createSignal<HTMLElement>(document.body);
  const [position, setPosition] = createSignal<PopoverPosition>({
    left: -10_000,
    top: -10_000,
    placement: "bottom",
  });
  let anchor: HTMLButtonElement | undefined;
  let panel: HTMLDivElement | undefined;
  let animationFrame: number | undefined;

  const dismiss = (restoreFocus = false) => {
    setOpen(false);
    if (restoreFocus) anchor?.focus();
  };

  const positionMenu = () => {
    if (!open() || anchor === undefined || panel === undefined) return;
    const anchorRect = anchor.getBoundingClientRect();
    const panelRect = panel.getBoundingClientRect();
    const dialog = anchor.closest('[role="dialog"], [role="alertdialog"]') as HTMLElement | null;
    const dialogRect = dialog?.getBoundingClientRect();
    const hasDialogBounds =
      dialogRect !== undefined && dialogRect.width > 0 && dialogRect.height > 0;
    const boundary = hasDialogBounds
      ? dialogRect
      : {
          left: 0,
          right: window.innerWidth,
          top: 0,
          bottom: window.innerHeight,
        };
    const padding = 10;
    const gap = 6;
    const minimumLeft = boundary.left + padding;
    const maximumLeft = Math.max(
      minimumLeft,
      boundary.right - panelRect.width - padding,
    );
    const desiredLeft = anchorRect.right - panelRect.width;
    const bottomTop = anchorRect.bottom + gap;
    const fitsBelow = bottomTop + panelRect.height <= boundary.bottom - padding;
    const placement = fitsBelow ? "bottom" : "top";
    setPosition({
      left: Math.min(Math.max(minimumLeft, desiredLeft), maximumLeft),
      top:
        placement === "bottom"
          ? bottomTop
          : Math.max(boundary.top + padding, anchorRect.top - panelRect.height - gap),
      placement,
    });
  };

  const schedulePosition = () => {
    if (animationFrame !== undefined) window.cancelAnimationFrame(animationFrame);
    animationFrame = window.requestAnimationFrame(positionMenu);
  };

  const focusFirstMenuItem = (currentPanel: HTMLDivElement) => {
    queueMicrotask(() => {
      if (!open() || panel !== currentPanel) return;
      enabledPopoverMenuItems(currentPanel)[0]?.focus();
    });
  };

  const navigateMenu = (event: KeyboardEvent) => {
    if (
      event.key !== "ArrowDown" &&
      event.key !== "ArrowUp" &&
      event.key !== "Home" &&
      event.key !== "End"
    ) {
      return;
    }
    const currentPanel = panel;
    if (currentPanel === undefined) return;
    const items = enabledPopoverMenuItems(currentPanel);
    if (items.length === 0) return;
    const activeElement = document.activeElement;
    const currentIndex = items.findIndex(
      (item) => item === activeElement || item.contains(activeElement),
    );
    let nextIndex: number;
    if (event.key === "Home") {
      nextIndex = 0;
    } else if (event.key === "End") {
      nextIndex = items.length - 1;
    } else if (event.key === "ArrowUp") {
      nextIndex = currentIndex < 0
        ? items.length - 1
        : (currentIndex - 1 + items.length) % items.length;
    } else {
      nextIndex = currentIndex < 0 ? 0 : (currentIndex + 1) % items.length;
    }
    event.preventDefault();
    event.stopPropagation();
    items[nextIndex]?.focus();
  };

  const reveal = () => {
    if (anchor === undefined) return;
    setOverlayMount(
      (anchor.closest('[role="dialog"], [role="alertdialog"]') as HTMLElement | null) ?? document.body,
    );
    setOpen(true);
    document.dispatchEvent(
      new CustomEvent<string>(UI_POPOVER_OPEN_EVENT, { detail: menuId }),
    );
    schedulePosition();
  };

  onMount(() => {
    const dismissForAnotherMenu = (event: Event) => {
      if ((event as CustomEvent<string>).detail !== menuId) dismiss();
    };
    document.addEventListener(UI_POPOVER_OPEN_EVENT, dismissForAnotherMenu);
    onCleanup(() =>
      document.removeEventListener(UI_POPOVER_OPEN_EVENT, dismissForAnotherMenu),
    );
  });

  createEffect(() => {
    if (!open()) return;
    const dialog = anchor?.closest('[role="dialog"], [role="alertdialog"]') as HTMLElement | null;
    const dismissOnOutsidePointer = (event: PointerEvent) => {
      const target = event.target;
      if (!(target instanceof Node)) return;
      if (anchor?.contains(target) || panel?.contains(target)) return;
      dismiss();
    };
    const dismissOnEscape = (event: KeyboardEvent) => {
      if (event.key !== "Escape") return;
      event.preventDefault();
      event.stopImmediatePropagation();
      dismiss(true);
    };
    const dismissOnDialogCancel = (event: Event) => {
      event.preventDefault();
      event.stopImmediatePropagation();
      dismiss(true);
    };
    const reposition = () => schedulePosition();
    document.addEventListener("pointerdown", dismissOnOutsidePointer, true);
    document.addEventListener("keydown", dismissOnEscape, true);
    dialog?.addEventListener("cancel", dismissOnDialogCancel, true);
    window.addEventListener("resize", reposition);
    window.addEventListener("scroll", reposition, true);
    onCleanup(() => {
      document.removeEventListener("pointerdown", dismissOnOutsidePointer, true);
      document.removeEventListener("keydown", dismissOnEscape, true);
      dialog?.removeEventListener("cancel", dismissOnDialogCancel, true);
      window.removeEventListener("resize", reposition);
      window.removeEventListener("scroll", reposition, true);
    });
  });

  onCleanup(() => {
    if (animationFrame !== undefined) window.cancelAnimationFrame(animationFrame);
  });

  return (
    <span class={`ui-popover-menu${props.class ? ` ${props.class}` : ""}`}>
      <UiTooltip label={props.tooltip ?? props.label}>
        {(descriptionId) => (
          <Button variant="quiet"
            class="entity-card-menu__trigger"
            type="button"
            aria-label={props.label}
            aria-describedby={descriptionId}
            aria-haspopup="menu"
            aria-expanded={open()}
            aria-controls={menuId}
            ref={(element) => {
              anchor = element;
            }}
            onClick={() => (open() ? dismiss() : reveal())}
          >
            <span class="entity-card-menu__dots" aria-hidden="true">⋮</span>
          </Button>
        )}
      </UiTooltip>
      <Show when={open()}>
        <Portal mount={overlayMount()}>
          <div
            id={menuId}
            class={`br-popup ui-popover-menu__panel entity-card-menu__panel${
              props.panelClass ? ` ${props.panelClass}` : ""
            }`}
            data-placement={position().placement}
            role="menu"
            aria-label={props.label}
            ref={(element) => {
              panel = element;
              schedulePosition();
              focusFirstMenuItem(element);
            }}
            style={{
              left: `${position().left}px`,
              top: `${position().top}px`,
            }}
            onClick={(event) => {
              const action = (event.target as Element).closest("button");
              if (action instanceof HTMLButtonElement && !action.disabled) dismiss();
            }}
            onKeyDown={navigateMenu}
          >
            {props.children(() => dismiss())}
          </div>
        </Portal>
      </Show>
    </span>
  );
}

function enabledPopoverMenuItems(panel: HTMLElement): HTMLElement[] {
  return Array.from(
    panel.querySelectorAll<HTMLElement>('[role="menuitem"]'),
  ).filter(
    (item) =>
      item.closest("[hidden]") === null &&
      !item.matches(':disabled, [aria-disabled="true"]'),
  );
}

function AlertIcon(props: { severity: UiAlertSeverity }) {
  return (
    <svg viewBox="0 0 20 20">
      <Show
        when={props.severity === "success"}
        fallback={
          <Show
            when={props.severity === "warning"}
            fallback={
              <>
                <circle cx="10" cy="10" r="7" />
                <path d="M10 9v4M10 6.5h.01" />
              </>
            }
          >
            <path d="m10 3 7 13H3L10 3Z" />
            <path d="M10 8v3.5M10 14h.01" />
          </Show>
        }
      >
        <circle cx="10" cy="10" r="7" />
        <path d="m6.8 10.1 2.1 2.2 4.5-4.7" />
      </Show>
    </svg>
  );
}
