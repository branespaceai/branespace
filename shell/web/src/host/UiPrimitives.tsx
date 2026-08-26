import {
  Show,
  createEffect,
  createSignal,
  createUniqueId,
  onCleanup,
  onMount,
  type JSX,
} from "solid-js";
import { Portal } from "solid-js/web";

export type UiAlertSeverity = "error" | "info" | "success" | "warning";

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
      class={`ui-alert ui-alert--${severity()}${props.class ? ` ${props.class}` : ""}`}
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
        <button
          class="ui-alert__dismiss"
          type="button"
          aria-label="Dismiss notification"
          onClick={() => props.onDismiss?.()}
        >
          <svg viewBox="0 0 20 20" aria-hidden="true">
            <path d="m5 5 10 10M15 5 5 15" />
          </svg>
        </button>
      </Show>
    </div>
  );
}

interface UiTooltipProps {
  readonly label: string;
  readonly children: (descriptionId: string) => JSX.Element;
  readonly enterDelayMs?: number;
}

interface TooltipPosition {
  readonly left: number;
  readonly top: number;
  readonly placement: "bottom" | "top";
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
const UI_TOOLTIP_OPEN_EVENT = "branespace:ui-tooltip-open";

export function UiTooltip(props: UiTooltipProps) {
  const descriptionId = `ui-tooltip-${createUniqueId()}`;
  const [open, setOpen] = createSignal(false);
  const [overlayMount, setOverlayMount] = createSignal<HTMLElement>();
  const [position, setPosition] = createSignal<TooltipPosition>({
    left: -10_000,
    top: -10_000,
    placement: "top",
  });
  let anchor: HTMLSpanElement | undefined;
  let tooltip: HTMLSpanElement | undefined;
  let showTimer: number | undefined;
  let hideTimer: number | undefined;
  let animationFrame: number | undefined;

  const clearTimers = () => {
    if (showTimer !== undefined) window.clearTimeout(showTimer);
    if (hideTimer !== undefined) window.clearTimeout(hideTimer);
    showTimer = undefined;
    hideTimer = undefined;
  };

  const positionTooltip = () => {
    if (!open() || anchor === undefined || tooltip === undefined) return;
    const anchorRect = anchor.getBoundingClientRect();
    const tooltipRect = tooltip.getBoundingClientRect();
    const viewportPadding = 8;
    const gap = 7;
    const fitsAbove = anchorRect.top - tooltipRect.height - gap >= viewportPadding;
    const placement = fitsAbove ? "top" : "bottom";
    const desiredLeft =
      anchorRect.left + anchorRect.width / 2 - tooltipRect.width / 2;
    const maximumLeft = Math.max(
      viewportPadding,
      window.innerWidth - tooltipRect.width - viewportPadding,
    );
    setPosition({
      left: Math.min(Math.max(viewportPadding, desiredLeft), maximumLeft),
      top:
        placement === "top"
          ? anchorRect.top - tooltipRect.height - gap
          : anchorRect.bottom + gap,
      placement,
    });
  };

  const reveal = (delay: number) => {
    clearTimers();
    if (anchor !== undefined) {
      setOverlayMount(
        (anchor.closest("dialog") as HTMLDialogElement | null) ?? document.body,
      );
    }
    showTimer = window.setTimeout(() => {
      document.dispatchEvent(
        new CustomEvent<string>(UI_TOOLTIP_OPEN_EVENT, {
          detail: descriptionId,
        }),
      );
      setOpen(true);
      animationFrame = window.requestAnimationFrame(positionTooltip);
    }, delay);
  };

  const conceal = () => {
    clearTimers();
    hideTimer = window.setTimeout(() => setOpen(false), 70);
  };

  createEffect(() => {
    if (!open()) return;
    const reposition = () => positionTooltip();
    const dismissOnEscape = (event: KeyboardEvent) => {
      if (event.key === "Escape") setOpen(false);
    };
    window.addEventListener("resize", reposition);
    window.addEventListener("scroll", reposition, true);
    document.addEventListener("keydown", dismissOnEscape);
    onCleanup(() => {
      window.removeEventListener("resize", reposition);
      window.removeEventListener("scroll", reposition, true);
      document.removeEventListener("keydown", dismissOnEscape);
    });
  });

  onCleanup(() => {
    clearTimers();
    if (animationFrame !== undefined) window.cancelAnimationFrame(animationFrame);
  });

  onMount(() => {
    if (anchor === undefined) return;
    setOverlayMount(
      (anchor.closest("dialog") as HTMLDialogElement | null) ?? document.body,
    );
    const dismissOtherTooltip = (event: Event) => {
      if ((event as CustomEvent<string>).detail !== descriptionId) {
        setOpen(false);
      }
    };
    document.addEventListener(UI_TOOLTIP_OPEN_EVENT, dismissOtherTooltip);
    onCleanup(() => {
      document.removeEventListener(UI_TOOLTIP_OPEN_EVENT, dismissOtherTooltip);
    });
  });

  const theme = () =>
    anchor?.closest<HTMLElement>(".product-shell")?.dataset.theme ?? "dark";

  return (
    <span
      class="ui-tooltip-anchor"
      ref={(element) => {
        anchor = element;
      }}
      onPointerEnter={() => reveal(props.enterDelayMs ?? 320)}
      onPointerLeave={conceal}
      onPointerDown={() => setOpen(false)}
      onFocusIn={() => reveal(0)}
      onFocusOut={conceal}
    >
      {props.children(descriptionId)}
      <Show when={overlayMount()}>
        {(mount) => (
          <Portal mount={mount()}>
            <span
              id={descriptionId}
              class="ui-tooltip"
              classList={{ "ui-tooltip--visible": open() }}
              data-placement={position().placement}
              data-theme={theme()}
              role="tooltip"
              aria-hidden={!open()}
              ref={(element) => {
                tooltip = element;
              }}
              style={{
                left: `${position().left}px`,
                top: `${position().top}px`,
              }}
            >
              {props.label}
            </span>
          </Portal>
        )}
      </Show>
    </span>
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
  const [theme, setTheme] = createSignal("dark");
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
    const dialog = anchor.closest("dialog") as HTMLDialogElement | null;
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

  const reveal = () => {
    if (anchor === undefined) return;
    const productShell = anchor.closest<HTMLElement>(".product-shell");
    setTheme(productShell?.dataset.theme ?? "dark");
    setOverlayMount(
      (anchor.closest("dialog") as HTMLDialogElement | null) ?? document.body,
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
    const dialog = anchor?.closest("dialog") as HTMLDialogElement | null;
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
          <button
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
            <span class="entity-card-menu__dots" aria-hidden="true">
              <i />
              <i />
              <i />
            </span>
          </button>
        )}
      </UiTooltip>
      <Show when={open()}>
        <Portal mount={overlayMount()}>
          <div
            id={menuId}
            class={`ui-popover-menu__panel entity-card-menu__panel${
              props.panelClass ? ` ${props.panelClass}` : ""
            }`}
            data-placement={position().placement}
            data-theme={theme()}
            role="menu"
            aria-label={props.label}
            ref={(element) => {
              panel = element;
              schedulePosition();
            }}
            style={{
              left: `${position().left}px`,
              top: `${position().top}px`,
            }}
            onClick={(event) => {
              const action = (event.target as Element).closest("button");
              if (action instanceof HTMLButtonElement && !action.disabled) dismiss();
            }}
          >
            {props.children(() => dismiss())}
          </div>
        </Portal>
      </Show>
    </span>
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
