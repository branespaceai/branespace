import { Show, createSignal } from "solid-js";
import { render } from "solid-js/web";
import { UiAlert, UiAsyncButton } from "../../../host/ui/UiPrimitives";

export interface ProfileLoadNoticeControl {
  readonly element: HTMLDivElement;
  show(title: string, message: string): void;
  clear(): void;
  setLoading(loading: boolean): void;
  dispose(): void;
}

/** Share the settings alert and async action with the imperative composer. */
export function createProfileLoadNotice(onRetry: () => Promise<void>): ProfileLoadNoticeControl {
  const element = document.createElement("div");
  element.className = "agentic-profile-load-notice";
  element.hidden = true;
  const [notice, setNotice] = createSignal<{ title: string; message: string }>();
  const [loading, setLoading] = createSignal(false);
  const dispose = render(() => (
    <Show when={notice()}>{current => (
      <UiAlert severity="warning" role="status" title={current().title}
        actions={<UiAsyncButton variant="primary" disabled={loading()} onClick={onRetry}>Retry</UiAsyncButton>}>
        {current().message}
      </UiAlert>
    )}</Show>
  ), element);
  return {
    element, dispose, setLoading,
    show(title, message) { setNotice({ title, message }); element.hidden = false; },
    clear() { element.hidden = true; setNotice(undefined); },
  };
}
