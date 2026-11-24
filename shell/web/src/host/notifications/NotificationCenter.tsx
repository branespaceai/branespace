import { Badge, Button, Collapsible, DialogWindow, Icon, Progress, SegmentedControl, Tabs, TextField } from "@brane-uikit";
import { For, Show, createEffect, createMemo, createSignal } from "solid-js";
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
  const [query, setQuery] = createSignal("");
  const [detail, setDetail] = createSignal<LocalNotification>();
  const [dismissReview, setDismissReview] = createSignal<number>();
  let cancelDismiss: HTMLButtonElement | undefined;
  createEffect(() => { props.operations; props.open; setDismissReview(undefined); setDetail(undefined); });
  const changing = () => !!current.bulkAction() || current.busy().size > 0;
  const unavailable = () => !props.operations || !!current.notificationError();
  const rows = createMemo(() => {
    const search = query().trim().toLocaleLowerCase();
    return current.notifications()?.items.filter(item =>
      (!search || [item.title, item.body, item.sourceId, item.severity].some(value => value.toLocaleLowerCase().includes(search)))) ?? [];
  });
  return <Show when={props.open}>
    <DialogWindow title="Notification Center" description="Your notifications and background activity."
      size="large" closeLabel="Close Notification Center" onClose={props.onClose}
      headerActions={<UiTooltip label="Refresh Notification Center">{id =>
        <Button variant="quiet" class="br-icon-button" aria-label="Refresh Notification Center" aria-describedby={id}
          disabled={current.loading() || !!current.bulkAction()} onClick={() => void current.refresh()}><Icon name="reset" /></Button>
      }</UiTooltip>}>
      <Show when={props.desktop}>{desktop => <section class="notification-center__desktop" aria-label="Desktop alerts">
        <div><strong>Desktop alerts</strong><p role="status">{desktop().status()}</p></div>
        <div class="notification-center__tools">
        <UiTooltip label="Get alerts for approval requests and for failed, cancelled, or uncertain turns while this page is open. Conversation contents stay private. Browser or system settings may delay or suppress delivery.">{id =>
          <Button variant="quiet" class="br-icon-button" aria-label="About desktop alerts" aria-describedby={id}><Icon name="info" /></Button>
        }</UiTooltip>
        <Button variant="secondary" size="small" disabled={!desktop().enabled() && !desktop().canEnable()}
          onClick={() => desktop().enabled() ? desktop().disable() : void desktop().enable()}>
          {desktop().requesting() ? "Waiting for browser permission…" : desktop().enabled() ? "Turn off desktop alerts" : "Enable desktop alerts"}
        </Button></div>
      </section>}</Show>
      <Tabs class="br-tabs notification-center" value={tab()} onChange={setTab}>
        <Tabs.List class="br-tab-list" aria-label="Notification Center sections">
          <Tabs.Trigger class="br-tab" value="notifications">Notifications</Tabs.Trigger>
          <Tabs.Trigger class="br-tab" value="work">Ongoing work</Tabs.Trigger>
          <Tabs.Indicator class="br-tab-indicator" />
        </Tabs.List>
        <Tabs.Content value="notifications" class="notification-center__content">
          <div class="notification-center__toolbar">
            <SegmentedControl class="br-segmented" aria-label="Filter notifications" value={current.filter()}
              disabled={changing()} onChange={value => current.filterNotifications(value as "all" | "unread" | "dismissed")}>
              <For each={[{ value: "all", label: "All" }, { value: "unread", label: "Unread" }, { value: "dismissed", label: "Dismissed" }]}>{item =>
                <SegmentedControl.Item class="br-segmented__item" value={item.value}>
                  <SegmentedControl.ItemInput /><SegmentedControl.ItemLabel class="br-segmented__label">{item.label}</SegmentedControl.ItemLabel>
                </SegmentedControl.Item>
              }</For><SegmentedControl.Indicator class="br-segmented__indicator" />
            </SegmentedControl>
            <TextField class="br-field notification-center__search" value={query()} onChange={setQuery}>
              <TextField.Input class="br-input" type="search" aria-label="Search this page" placeholder="Search this page…" />
            </TextField>
            <div class="notification-center__tools notification-center__bulk-actions">
              <Button variant="secondary" size="small" disabled={unavailable() || current.loading() || changing() || !current.notifications() || !current.unread().count}
                onClick={() => void current.changeAllAttention("read")}>Mark all as read</Button>
              <Button variant="secondary" size="small" disabled={unavailable() || current.loading() || changing() || current.filter() === "dismissed" || !current.notifications()?.items.length}
                onClick={() => setDismissReview(current.notifications()!.revision)}>Dismiss all…</Button>
            </div>
          </div>
          <div class="notification-center__summary">
            <p class="notification-center__observation"><strong>{current.unread().count === undefined ? "Unread count unavailable" : `${current.unread().count} unread`}</strong>
              <Show when={current.notifications()}>{page => <> · {rows().length} of {page().items.length} on this page</>}</Show>
              <Show when={current.unread().unavailable}> · Last known</Show>
            </p>
          </div>
          <Show when={current.notificationError()}>{message => <UiAlert severity="warning" role="status">{message()}</UiAlert>}</Show>
          <Show when={current.attentionError()}>{message => <UiAlert severity="warning" role="status">{message()}</UiAlert>}</Show>
          <Show when={current.attentionMessage()}>{message => <p class="notification-center__observation" role="status">{message()}</p>}</Show>
          <Show when={current.bulkAction()}><UiLoadingIndicator label={`${current.bulkAction() === "read" ? "Marking notifications as read" : "Dismissing notifications"}… ${current.bulkCount()} updated`} /></Show>
          <Show when={current.notifications()} fallback={<Show when={current.loading()}><UiLoadingIndicator label="Reading notifications…" /></Show>}>
            <Show when={rows().length > 0} fallback={<Show when={!current.notificationError()}>
              <div class="notification-center__empty" role="status"><strong>{query().trim() ? "No matching notifications on this page" : current.filter() === "unread" ? "You’re all caught up" : current.filter() === "dismissed" ? "No dismissed notifications" : "No notifications on this page"}</strong>
                <p>{query().trim() ? "Try another search or check older notifications." : current.filter() === "dismissed" ? "Notifications you dismiss will appear here." : "New updates will appear here. Choose Dismissed to view your history."}</p>
                <Show when={query().trim() || current.filter() !== "all"}><Button variant="secondary" size="small" onClick={() => { setQuery(""); current.filterNotifications("all"); }}>Clear filters</Button></Show>
              </div>
            </Show>}>
              <div class="system-inventory__scroll notification-center__scroll" tabIndex={0} aria-label="Notifications table">
                <table class="system-inventory__table notification-center__table" aria-label="Notifications">
                  <thead><tr><th scope="col">Notification</th><th scope="col">Status</th><th scope="col">Received</th><th scope="col">Actions</th></tr></thead>
                  <tbody><For each={rows().map(item => item.id)}>{id => <NotificationRow
                    item={current.notifications()!.items.find(item => item.id === id)!}
                    busy={current.busy().has(id) || !!current.bulkAction()} unavailable={unavailable()}
                    onDetails={() => setDetail(current.notifications()!.items.find(item => item.id === id)!)}
                    onAction={action => void current.changeAttention(current.notifications()!.items.find(item => item.id === id)!, action)} />}</For></tbody>
                </table>
              </div>
            </Show>
          </Show>
          <div class="notification-center__pagination">
            <p class="notification-center__observation">Opening notifications does not mark them as read.<Show when={current.notifications()}>{page => <> Updated {time(page().observedAt)}.</>}</Show></p>
            <div class="notification-center__tools">
            <Show when={current.before()}><Button variant="secondary" size="small" disabled={current.loading() || changing()} onClick={() => current.notificationPage()}>Latest notifications</Button></Show>
            <Show when={current.notifications()?.nextCursor}>{next => <Button variant="secondary" size="small" disabled={current.loading() || changing() || !!current.notificationError()}
              onClick={() => current.notificationPage(next())}>Older notifications</Button>}</Show>
            </div>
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
      <Show when={detail()}>{item => <DialogWindow title={item().title} description={`${item().sourceKind === "plugin" ? "Plugin" : "Core"} notification`}
        size="medium" closeLabel="Close notification details" onClose={() => setDetail(undefined)}>
        <p class="notification-center__full-body">{item().body}</p>
        <UiKeyValueTable label="Notification details" compact>
          <tr><th scope="row">Source</th><td>{item().sourceId}</td></tr>
          <tr><th scope="row">Received</th><td>{time(item().createdAt)}</td></tr>
          <tr><th scope="row">Type</th><td>{severity(item().severity)}</td></tr>
        </UiKeyValueTable>
      </DialogWindow>}</Show>
      <Show when={dismissReview() !== undefined}><DialogWindow title="Dismiss all notifications?" role="alertdialog" size="small"
        description="Move the notifications in your inbox to dismissed history, including older pages."
        closeLabel="Cancel dismissing notifications" onClose={() => setDismissReview(undefined)} initialFocus={() => cancelDismiss}
        footer={<div class="notification-center__tools notification-center__confirm-actions">
          <Button ref={cancelDismiss} variant="secondary" onClick={() => setDismissReview(undefined)}>Cancel</Button>
          <Button variant="primary" onClick={() => { const revision = dismissReview(); setDismissReview(undefined); void current.changeAllAttention("dismiss", revision); }}>Dismiss notifications</Button>
        </div>}>
        <p>You can view them again under Dismissed. New notifications received after this confirmation opened will stay in your inbox.</p>
      </DialogWindow></Show>
    </DialogWindow>
  </Show>;
}

function NotificationRow(props: { item: LocalNotification; busy: boolean; unavailable: boolean; onDetails(): void; onAction(action: "read" | "dismiss"): void }) {
  return <tr data-notification-id={props.item.id} data-unread={!props.item.readAt && !props.item.dismissedAt}>
    <td class="notification-center__message"><div class="notification-center__title"><strong>{props.item.title}</strong>
      <Badge class="br-badge" data-tone={props.item.severity === "error" ? "danger" : props.item.severity}>{severity(props.item.severity)}</Badge></div>
      <p class="notification-center__preview">{props.item.body}</p><span class="notification-center__observation">{props.item.sourceKind === "plugin" ? "Plugin" : "Core"}</span>
    </td>
    <td><Badge class="br-badge" data-tone={!props.item.readAt && !props.item.dismissedAt ? "accent" : undefined}>{props.item.dismissedAt ? "Dismissed" : props.item.readAt ? "Read" : "Unread"}</Badge></td>
    <td class="notification-center__date"><time dateTime={props.item.createdAt} title={time(props.item.createdAt)}>{new Date(props.item.createdAt).toLocaleDateString()}
      <span>{new Date(props.item.createdAt).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" })}</span></time></td>
    <td><div class="notification-center__row-actions">
      <Button variant="secondary" size="small" onClick={props.onDetails}>Details</Button>
      <Show when={!props.item.readAt && !props.item.dismissedAt}><Button variant="secondary" size="small" disabled={props.busy || props.unavailable} onClick={() => props.onAction("read")}>Mark as read</Button></Show>
      <Show when={!props.item.dismissedAt}><Button variant="secondary" size="small" disabled={props.busy || props.unavailable} onClick={() => props.onAction("dismiss")}>Dismiss</Button></Show>
    </div></td>
  </tr>;
}

function WorkRow(props: { item: BackgroundWork; onOpenIndexes(): void; onOpenOperationalStatus(): void }) {
  const state = () => props.item.ownerState.replaceAll("_", " ");
  return <article class="notification-center__item" data-work-key={props.item.key}>
    <header><h3>{props.item.title}</h3><Badge class="br-badge">{props.item.kind === "job" ? `Recorded as ${state()}` : state()}</Badge></header>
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
function severity(value: LocalNotification["severity"]) { return { info: "Info", success: "Success", warning: "Warning", error: "Error" }[value]; }
