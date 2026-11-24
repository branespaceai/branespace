import { Button, Collapsible, Icon } from "@brane-uikit";
import { Show, createEffect, createSignal } from "solid-js";
import { render } from "solid-js/web";
import { UiAlert, UiAsyncButton } from "../../../host/ui/UiPrimitives";

export interface ProfileLoadNoticeControl {
  readonly element: HTMLDivElement;
  show(title: string, message: string): void;
  clear(): void;
  showProfileIssue(title: string, detail?: string | null): void;
  clearProfileIssue(): void;
  setLoading(loading: boolean): void;
  dispose(): void;
}

/** Present catalog retrieval failures and the selected profile's recovery action in the composer. */
export function createProfileLoadNotice(
  onRetry: () => Promise<void>,
  onOpenProfiles?: (origin: HTMLAnchorElement) => void,
): ProfileLoadNoticeControl {
  const element = document.createElement("div");
  element.className = "agentic-profile-load-notice";
  element.hidden = true;
  const [notice, setNotice] = createSignal<{ title: string; message: string }>();
  const [profileIssue, setProfileIssue] = createSignal<{ title: string; detail?: string | null }>();
  const [loading, setLoading] = createSignal(false);
  const dispose = render(() => {
    const visibleIssue = () => !loading() && profileIssue();
    createEffect(() => { element.hidden = !notice() && !visibleIssue(); });
    return <>
      <Show when={notice()}>{current => (
        <UiAlert severity="warning" role="status" title={current().title}
          actions={<UiAsyncButton variant="primary" disabled={loading()} onClick={onRetry}>Retry</UiAsyncButton>}>
          {current().message}
        </UiAlert>
      )}</Show>
      <Show when={visibleIssue()} keyed>{issue => (
        <UiAlert severity="warning" role="status" title={issue.title} class="agentic-profile-issue">
          Review this profile in{" "}
          <a href="?settings=profiles" aria-haspopup="dialog" onClick={event => {
            if (!onOpenProfiles || event.button !== 0 || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
            event.preventDefault();
            onOpenProfiles(event.currentTarget);
          }}>Settings → Profiles</a> or choose another.
          <Show when={issue.detail}>{detail => (
            <Collapsible class="br-collapsible">
              <Collapsible.Trigger as={Button} variant="quiet" size="small" class="br-collapsible__trigger">
                <Icon name="chevron" />Details
              </Collapsible.Trigger>
              <Collapsible.Content class="br-collapsible__content">{detail()}</Collapsible.Content>
            </Collapsible>
          )}</Show>
        </UiAlert>
      )}</Show>
    </>;
  }, element);
  return {
    element, dispose, setLoading,
    show(title, message) { setNotice({ title, message }); },
    clear() { setNotice(undefined); },
    showProfileIssue(title, detail) { setProfileIssue({ title, detail }); },
    clearProfileIssue() { setProfileIssue(undefined); },
  };
}
