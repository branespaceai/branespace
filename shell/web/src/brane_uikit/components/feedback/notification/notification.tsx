import { Toast, toaster } from "@kobalte/core/toast";
import { Show } from "solid-js";
import { Portal } from "solid-js/web";
import { Icon } from "../../icon/icon";

export function notify(title: string, description = "") {
  return toaster.show((props) => (
    <Toast toastId={props.toastId} class="br-toast">
      <span class="br-toast__icon"><Icon name="check" /></span>
      <div class="br-toast__copy">
        <Toast.Title class="br-toast__title">{title}</Toast.Title>
        <Show when={description}><Toast.Description class="br-toast__description">{description}</Toast.Description></Show>
      </div>
      <Toast.CloseButton class="br-icon-button" aria-label="Dismiss notification"><Icon name="close" /></Toast.CloseButton>
    </Toast>
  ));
}
export function Notifications() {
  return <Portal><Toast.Region duration={4500} limit={3} swipeDirection="right" aria-label="Notifications">
    <Toast.List class="br-toast-list" />
  </Toast.Region></Portal>;
}
