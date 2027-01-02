import { Button, Collapsible, Icon } from "@brane-uikit";
import { Show, createEffect, createSignal } from "solid-js";
import { render } from "solid-js/web";
import { UiAlert, UiAsyncButton } from "../../../host/ui/UiPrimitives";

interface ToolRecoveryNotice {
  readonly message: string;
  readonly switchProfile?: { readonly label: string; readonly choose: () => void };
}

interface ShellReviewNotice extends ToolRecoveryNotice {
  readonly title: string;
  readonly open?: () => void;
}

export interface ProfileLoadNoticeControl {
  readonly element: HTMLDivElement;
  show(title: string, message: string): void;
  clear(): void;
  showProfileIssue(title: string, detail?: string | null): void;
  showSetup(context: "document" | "conversation"): void;
  clearProfileIssue(): void;
  setToolRecovery(notice?: ToolRecoveryNotice): void;
  setShellReview(notice?: ShellReviewNotice): void;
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
  const [profileIssue, setProfileIssue] = createSignal<{ title: string; detail?: string | null; setup?: "document" | "conversation" }>();
  const [toolRecovery, setToolRecovery] = createSignal<ToolRecoveryNotice>();
  const [shellReview, setShellReview] = createSignal<ShellReviewNotice>();
  const [loading, setLoading] = createSignal(false);
  const profilesLink = (label: string) => <a href="?settings=profiles" aria-haspopup="dialog" onClick={event => {
    if (!onOpenProfiles || event.button !== 0 || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
    event.preventDefault();
    onOpenProfiles(event.currentTarget);
  }}>{label}</a>;
  const issueDetails = () => <Show when={profileIssue()?.detail}>{detail => (
    <Collapsible class="br-collapsible">
      <Collapsible.Trigger as={Button} variant="quiet" size="small" class="br-collapsible__trigger">
        <Icon name="chevron" />Details
      </Collapsible.Trigger>
      <Collapsible.Content class="br-collapsible__content">{detail()}</Collapsible.Content>
    </Collapsible>
  )}</Show>;
  const dispose = render(() => {
    const visibleRecovery = () => !loading() && toolRecovery();
    const visibleIssue = () => !loading() && !toolRecovery() && profileIssue();
    createEffect(() => { element.hidden = !notice() && !visibleIssue() && !visibleRecovery() && !shellReview(); });
    return <>
      <Show when={shellReview()} keyed>{review =>
        <UiAlert severity="warning" role="status" title={review.title}
          actions={<>
            <Show when={review.switchProfile} keyed>{action =>
              <Button type="button" variant="primary" disabled={loading()} onClick={action.choose}>{action.label}</Button>}
            </Show>
            <Show when={review.open}>{open => <Button type="button" onClick={open()}>Review Windows PowerShell</Button>}</Show>
          </>}>
          {review.message}
        </UiAlert>
      }</Show>
      <Show when={notice()}>{current => (
        <UiAlert severity="warning" role="status" title={current().title}
          actions={<UiAsyncButton variant="primary" disabled={loading()} onClick={onRetry}>Retry</UiAsyncButton>}>
          {current().message}
        </UiAlert>
      )}</Show>
      <Show when={visibleIssue()} keyed>{issue => (
        <UiAlert severity="warning" role="status" title={issue.title} class="agentic-profile-issue">
          <Show when={issue.setup === "conversation"}>
            Review {profilesLink("Settings → Profiles")} or open System → Settings → Onboarding Wizard to check your setup.
          </Show>
          <Show when={!issue.setup}>Review this profile in {profilesLink("Settings → Profiles")} or choose another.</Show>
          <Show when={issue.setup === "document"}>
            In {profilesLink("Settings → Profiles")}, create or edit an Agent. Open Tools &amp; connections → Browse tools → Conversation inputs
            and confirm Unified. You can leave all tools unselected. For existing tool profiles, use Agent &amp; model → Input support.
          </Show>
          {issueDetails()}
        </UiAlert>
      )}</Show>
      <Show when={visibleRecovery()} keyed>{recovery => (
        <UiAlert severity="warning" role="status" class="agentic-profile-issue agentic-native-tool-notice"
          actions={<Show when={recovery.switchProfile} keyed fallback={profilesLink("Review tool settings in Profiles")}>
            {action => <Button type="button" variant="primary" size="small" onClick={action.choose}>{action.label}</Button>}
          </Show>}>
          {recovery.message}
          {issueDetails()}
        </UiAlert>
      )}</Show>
    </>;
  }, element);
  return {
    element, dispose, setLoading, setToolRecovery, setShellReview,
    show(title, message) { setNotice({ title, message }); },
    clear() { setNotice(undefined); },
    showProfileIssue(title, detail) { setProfileIssue({ title, detail }); },
    showSetup(setup) {
      setProfileIssue({ setup, title: setup === "document"
        ? "This document needs an Agent profile with “Unified tools, text and files”."
        : "No profiles are available for this conversation." });
    },
    clearProfileIssue() { setProfileIssue(undefined); },
  };
}
