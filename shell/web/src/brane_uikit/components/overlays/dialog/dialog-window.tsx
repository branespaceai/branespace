import { children, createMemo, createUniqueId, Show, type JSX } from "solid-js";
import { Dialog } from "./dialog";
import { Button } from "../../button/button";
import { Icon } from "../../icon/icon";

export interface DialogWindowProps {
  open?: boolean;
  title: JSX.Element;
  description?: JSX.Element;
  closeLabel?: string;
  closeDisabled?: boolean;
  dismissOnOutside?: boolean;
  onClose(): void;
  size?: "small" | "medium" | "large" | "wide";
  fill?: boolean;
  keepContentMounted?: boolean;
  class?: string;
  bodyClass?: string;
  id?: string;
  role?: "dialog" | "alertdialog";
  titleId?: string;
  descriptionId?: string;
  titleAccessory?: JSX.Element;
  headerActions?: JSX.Element;
  footer?: JSX.Element;
  children: JSX.Element;
  initialFocus?: () => HTMLElement | undefined;
  restoreFocus?: boolean;
  onOpenAutoFocus?: () => void;
  onCloseAutoFocus?: () => void;
  ref?: (element: HTMLDivElement) => void;
}

/** Shared window chrome; Kobalte owns modality, dismissal, focus and scroll locking. */
export function DialogWindow(props: DialogWindowProps) {
  const titleId = props.titleId ?? `dialog-title-${createUniqueId()}`;
  const descriptionId = props.descriptionId ?? `dialog-description-${createUniqueId()}`;
  const isOpen = createMemo(() => props.open ?? true);
  // Settings also owns background inventory. Its caller can explicitly retain
  // that content owner while Kobalte mounts only the open window's focus scope.
  const retainedContent = props.keepContentMounted ? children(() => props.children) : undefined;
  retainedContent?.();
  const footer = children(() => props.footer);
  let content: HTMLDivElement | undefined;
  let closeButton: HTMLButtonElement | undefined;
  let restoreTarget: HTMLElement | undefined;
  const close = () => { if (!props.closeDisabled) props.onClose(); };

  return <>
    <Show when={retainedContent}>
      <div hidden data-dialog-retained-content="">
        <Show when={!isOpen()}>{retainedContent?.()}</Show>
      </div>
    </Show>
    {/* A retained body moves out immediately on close. Its empty focus scope
        must not survive the exit animation and get reused on a quick reopen. */}
    <Show when={!retainedContent || isOpen()}>
    <Dialog open={isOpen()} modal onOpenChange={open => { if (!open) close(); }}>
    <Dialog.Portal>
      <Dialog.Overlay class="br-overlay" />
      <div class="br-dialog-positioner">
        <Dialog.Content ref={element => { content = element; props.ref?.(element); }} id={props.id}
          class={`br-dialog br-dialog-window ${props.class ?? ""}`}
          data-size={props.size ?? "medium"} data-fill={props.fill ? "" : undefined}
          role={props.role ?? "dialog"} aria-modal="true"
          aria-labelledby={titleId} aria-describedby={props.description ? descriptionId : undefined}
          onOpenAutoFocus={event => {
            restoreTarget = document.activeElement instanceof HTMLElement ? document.activeElement : undefined;
            event.preventDefault();
            // Let Kobalte pause the parent focus scope before focusing a child
            // window. The microtask also keeps focus handlers out of its effect.
            queueMicrotask(() => {
              if (content?.isConnected && isOpen()) {
                (props.initialFocus?.() ?? closeButton)?.focus({ preventScroll: true });
                props.onOpenAutoFocus?.();
              }
            });
          }}
          onCloseAutoFocus={event => {
            event.preventDefault();
            if (props.restoreFocus === false) return;
            queueMicrotask(() => {
              if (props.onCloseAutoFocus) props.onCloseAutoFocus();
              else if (restoreTarget?.isConnected) restoreTarget.focus({ preventScroll: true });
            });
          }}
          onPointerDownOutside={event => {
            if (props.closeDisabled || props.dismissOnOutside === false) event.preventDefault();
          }}
          onEscapeKeyDown={event => { if (props.closeDisabled) event.preventDefault(); }}>
          <header class="br-dialog-window__header">
            <div class="br-dialog-window__heading">
              <div class="br-dialog-window__title-row">
                <Dialog.Title id={titleId} class="br-dialog-window__title" tabIndex={-1}>{props.title}</Dialog.Title>
                {props.titleAccessory}
              </div>
              <Show when={props.description}>
                <Dialog.Description id={descriptionId} class="br-dialog-window__description">{props.description}</Dialog.Description>
              </Show>
            </div>
            <div class="br-dialog-window__header-actions">
              {props.headerActions}
              <Dialog.CloseButton as={Button} variant="quiet"
                class="br-icon-button br-dialog-window__close" ref={closeButton}
                aria-label={props.closeLabel ?? "Close"} disabled={props.closeDisabled}>
                <Icon name="close" />
              </Dialog.CloseButton>
            </div>
          </header>
          <div class={`br-dialog-window__body ${props.bodyClass ?? ""}`}>
            {retainedContent ? retainedContent() : props.children}
          </div>
          <Show when={footer()}><footer class="br-dialog-window__footer">{footer()}</footer></Show>
        </Dialog.Content>
      </div>
    </Dialog.Portal>
    </Dialog>
    </Show>
  </>;
}
