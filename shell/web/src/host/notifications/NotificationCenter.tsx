import { Badge, Button, Collapsible, DialogWindow, Icon, Progress, Tabs } from "@brane-uikit";
import { For, Show, createEffect, createSignal } from "solid-js";
import type { BackgroundWork, LocalNotification, NotificationOperations } from "../../contracts/operational/notifications";
import { UiAlert, UiKeyValueTable, UiLoadingIndicator, UiTooltip } from "../ui/UiPrimitives";
import { createNotificationCenterController, type NotificationUnreadState } from "./controller";
import "./notifications.css";
import type { DesktopNotifications } from "./desktop";

export function NotificationCenter(props: {
  open: boolean;
  operations: NotificationOperations | undefined;
  desktop?: DesktopNotifications;
  onClose(): void;
  onOpenIndexes(): void;
  onOpenOperationalStatus(): void;
  onUnreadStateChange?(state: NotificationUnreadState): void;
}) {
  const current = createNotificationCenterController({ operations: () => props.operations, enabled: () => props.open, observeUnread: true });
  createEffect(() => props.onUnreadStateChange?.(current.unread()));
  const [tab, setTab] = createSignal("notifications");
  return <Show when={props.open}>
    <DialogWindow title="Notification Center" description="Local notifications and the last reported state of background work."
      size="large" closeLabel="Close Notification Center" onClose={props.onClose}
      headerActions={<UiTooltip label="Refresh Notification Center">{id =>
        <Button variant="quiet" class="br-icon-button" aria-label="Refresh Notification Center" aria-describedby={id}
          disabled={current.loading()} onClick={() => void current.refresh()}><Icon name="reset" /></Button>
      }</UiTooltip>}>
      <Show when={props.desktop}>{desktop => <section class="notification-center__desktop" aria-label="Desktop alerts">
        <p role="status">{desktop().status()}</p>
        <p>Alerts for new approval requests and observed turn outcomes while this page is running. Conversation contents stay private. Browser or system settings may delay or suppress alerts.</p>
        <Button variant="secondary" disabled={!desktop().enabled() && !desktop().canEnable()}
          onClick={() => desktop().enabled() ? desktop().disable() : void desktop().enable()}>
          {desktop().requesting() ? "Waiting for browser permission…" : desktop().enabled() ? "Turn off desktop alerts" : "Enable desktop alerts"}
        </Button>
      </section>}</Show>
      <Tabs class="br-tabs notification-center" value={tab()} onChange={setTab}>
        <Tabs.List class="br-tab-list" aria-label="Notification Center sections">
          <Tabs.Trigger class="br-tab" value="notifications">Notifications</Tabs.Trigger>
          <Tabs.Trigger class="br-tab" value="work">Ongoing work</Tabs.Trigger>
          <Tabs.Indicator class="br-tab-indicator" />
        </Tabs.List>
        <Tabs.Content value="notifications" class="notification-center__content">
          <div class="notification-center__tools">
            <p>Opening this panel does not mark messages as read.</p>
            <Button variant="quiet" aria-pressed={current.includeDismissed()} onClick={() => current.showDismissed(!current.includeDismissed())}>
              {current.includeDismissed() ? "Hide dismissed" : "Show dismissed"}
            </Button>
          </div>
          <Show when={current.notificationError()}>{message => <UiAlert severity="warning" role="status">{message()}</UiAlert>}</Show>
          <Show when={current.attentionError()}>{message => <UiAlert severity="warning" role="status">{message()}</UiAlert>}</Show>
          <Show when={current.notifications()} fallback={<Show when={current.loading()}><UiLoadingIndicator label="Reading notifications…" /></Show>}>
            <p class="notification-center__observation">{current.notifications()!.unreadCount} unread · Last observed {time(current.notifications()!.observedAt)}</p>
            <Show when={current.notifications()!.items.length === 0 && !current.notificationError()}><p>No notifications on this page.</p></Show>
          </Show>
          <For each={current.notifications()?.items.map(item => item.id)}>{id => <NotificationRow
            item={current.notifications()!.items.find(item => item.id === id)!}
            busy={current.busy().has(id)} unavailable={!props.operations || !!current.notificationError()}
            onAction={action => void current.changeAttention(current.notifications()!.items.find(item => item.id === id)!, action)} />}</For>
          <div class="notification-center__tools">
            <Show when={current.before()}><Button variant="secondary" disabled={current.loading()} onClick={() => current.notificationPage()}>Latest notifications</Button></Show>
            <Show when={current.notifications()?.nextCursor}>{next => <Button variant="secondary" disabled={current.loading() || !!current.notificationError()}
              onClick={() => current.notificationPage(next())}>Older notifications</Button>}</Show>
          </div>
        </Tabs.Content>
        <Tabs.Content value="work" class="notification-center__content">
          <p>States come from each operation’s owner. Work without measured progress has no completion estimate.</p>
          <Show when={current.workError()}>{message => <UiAlert severity="warning" role="status">{message()}</UiAlert>}</Show>
          <Show when={current.work()} fallback={<Show when={current.loading()}><UiLoadingIndicator label="Reading ongoing work…" /></Show>}>
            <p class="notification-center__observation">{current.work()!.totalCount} reported items · Last observed {time(current.work()!.observedAt)}</p>
            <Show when={current.work()!.items.length === 0 && !current.workError()}><p>No ongoing work was reported on this page.</p></Show>
          </Show>
          <For each={current.work()?.items.map(item => item.key)}>{key => <WorkRow item={current.work()!.items.find(item => item.key === key)!}
            onOpenIndexes={props.onOpenIndexes} onOpenOperationalStatus={props.onOpenOperationalStatus} />}</For>
          <div class="notification-center__tools">
            <Show when={current.cursor()}><Button variant="secondary" disabled={current.loading()} onClick={() => current.workPage()}>First work page</Button></Show>
            <Show when={current.work()?.nextCursor}>{next => <Button variant="secondary" disabled={current.loading() || !!current.workError()}
              onClick={() => current.workPage(next())}>More ongoing work</Button>}</Show>
          </div>
          <p class="notification-center__observation">Pages reflect live observations. An item disappearing from a page does not prove it completed.</p>
        </Tabs.Content>
      </Tabs>
    </DialogWindow>
  </Show>;
}

function NotificationRow(props: { item: LocalNotification; busy: boolean; unavailable: boolean; onAction(action: "read" | "dismiss"): void }) {
  return <article class="notification-center__item" data-notification-id={props.item.id}>
    <header><h3>{props.item.title}</h3><Badge data-tone={props.item.severity === "error" ? "danger" : props.item.severity}>{props.item.severity}</Badge></header>
    <p class="notification-center__body">{props.item.body}</p>
    <p class="notification-center__observation">{props.item.sourceKind === "plugin" ? "Plugin" : "Core"} · {props.item.sourceId} · <time dateTime={props.item.createdAt}>{time(props.item.createdAt)}</time></p>
    <div class="notification-center__tools">
      <span>{props.item.dismissedAt ? "Dismissed" : props.item.readAt ? "Read" : "Unread"}</span>
      <Show when={!props.item.readAt && !props.item.dismissedAt}><Button variant="secondary" disabled={props.busy || props.unavailable} onClick={() => props.onAction("read")}>Mark as read</Button></Show>
      <Show when={!props.item.dismissedAt}><Button variant="quiet" disabled={props.busy || props.unavailable} onClick={() => props.onAction("dismiss")}>Dismiss</Button></Show>
    </div>
  </article>;
}

function WorkRow(props: { item: BackgroundWork; onOpenIndexes(): void; onOpenOperationalStatus(): void }) {
  const state = () => props.item.ownerState.replaceAll("_", " ");
  return <article class="notification-center__item" data-work-key={props.item.key}>
    <header><h3>{props.item.title}</h3><Badge>{props.item.kind === "job" ? `Recorded as ${state()}` : state()}</Badge></header>
    <Show when={props.item.progress}>{progress => <Progress class="br-progress" minValue={0}
      maxValue={progress().total || 1} value={progress().completed} indeterminate={progress().total === 0}>
      <Progress.Label>{progress().completed} of {progress().total} source revisions</Progress.Label>
      <Progress.Track class="br-progress__track"><Progress.Fill class="br-progress__fill" /></Progress.Track>
    </Progress>}</Show>
    <Collapsible><Collapsible.Trigger class="br-button br-collapsible__trigger" data-variant="quiet" data-size="small"><Icon name="chevron" />Details</Collapsible.Trigger>
      <Collapsible.Content class="br-collapsible__content"><UiKeyValueTable label="Work details" compact>
      <Show when={props.item.ownerPluginId}><tr><th scope="row">Owner</th><td>{props.item.ownerPluginId}</td></tr></Show>
      <Show when={props.item.jobState}><tr><th scope="row">Recorded job state</th><td>{props.item.jobState}</td></tr></Show>
      <Show when={props.item.sessionId}><tr><th scope="row">Conversation</th><td>{props.item.sessionId}</td></tr></Show>
      <Show when={props.item.jobId}><tr><th scope="row">Job</th><td>{props.item.jobId}</td></tr></Show>
      <tr><th scope="row">Last changed</th><td>{time(props.item.updatedAt)}</td></tr>
    </UiKeyValueTable></Collapsible.Content></Collapsible>
    <div class="notification-center__tools">
      <Show when={props.item.kind === "relevance_index" || props.item.kind === "memory_revectorization"}><Button variant="secondary" onClick={props.onOpenIndexes}>Review indexes</Button></Show>
      <Show when={props.item.ownerState === "outcome_unknown"}><Button variant="secondary" onClick={props.onOpenOperationalStatus}>Operational status</Button></Show>
    </div>
  </article>;
}
function time(value: string) { return new Date(value).toLocaleString(); }
