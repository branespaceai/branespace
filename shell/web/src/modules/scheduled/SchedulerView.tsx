import { Button, DialogWindow, DropdownMenu, Icon } from "@brane-uikit";
import { For, Show, createMemo, createSignal, onCleanup, onMount } from "solid-js";
import type { SchedulerOperations, SchedulerSnapshot, ScheduleProfile, ScheduledTask, ScheduleDefinition } from "../../contracts/agents/scheduling";
import type { RunRequestControls, RunRequestControlsSource } from "../../contracts/agents/runRequestControls";
import { UiAlert, UiLoadingIndicator } from "../../host/ui/UiPrimitives";
import { ScheduleForm, promptText } from "./ScheduleForm";
import "./scheduled.css";

const ideas = [
  ["Morning briefing", "Each morning, give me a concise briefing on the topics I follow, with links to your sources."],
  ["Weekly review", "Review our conversations from the past week. Summarize progress, open questions, and useful next steps."],
  ["Research updates", "Find new research relevant to my current projects. Explain what changed and why it matters."],
  ["Inbox check", "Review new messages using my configured tools and tell me which need my attention. Do not send replies."],
];
export function SchedulerView(props: {
  operations?: SchedulerOperations; runControls?: RunRequestControlsSource;
  onOpenConversation(sessionId: string, title: string): void;
}) {
  const [snapshot, setSnapshot] = createSignal<SchedulerSnapshot>();
  const [profiles, setProfiles] = createSignal<ScheduleProfile[]>([]);
  const [controls, setControls] = createSignal<RunRequestControls>();
  const [selected, setSelected] = createSignal<string>();
  const [form, setForm] = createSignal<{ task?: ScheduledTask; seed?: string }>();
  const [deleting, setDeleting] = createSignal<ScheduledTask>();
  const [busy, setBusy] = createSignal(false);
  const [loading, setLoading] = createSignal(true);
  const [error, setError] = createSignal<string>();
  const controller = new AbortController();
  let querying = false;
  const task = createMemo(() => snapshot()?.tasks.find(t => t.schedule_id === selected()));
  async function refresh(initial = false) {
    if (querying || controller.signal.aborted || !props.operations) { setLoading(false); return; }
    querying = true;
    try {
      const value = await props.operations.snapshot(controller.signal);
      if (!controller.signal.aborted) setSnapshot(value);
      if (initial) {
        const choices = await props.operations.profiles(controller.signal);
        if (!controller.signal.aborted) setProfiles(choices);
        const limits = await props.runControls?.refresh({ signal: controller.signal });
        if (limits && !controller.signal.aborted) setControls(limits.controls);
      }
    } catch (caught) { if (!controller.signal.aborted) setError(message(caught)); }
    finally { querying = false; setLoading(false); }
  }
  onMount(() => { void refresh(true); const timer = window.setInterval(() => { if (!busy()) void refresh(); }, 5000); onCleanup(() => clearInterval(timer)); });
  onCleanup(() => controller.abort());
  async function save(definition: ScheduleDefinition, id: string, revision: number) {
    if (busy() || !props.operations) return;
    setBusy(true); setError(undefined);
    try {
      const value = await props.operations.save({ definition, schedule_id: id, expected_revision: revision, active: form()?.task?.state !== "paused" }, controller.signal);
      if (!controller.signal.aborted) { setSnapshot(value); setSelected(id); setForm(undefined); }
    } catch (caught) { if (!controller.signal.aborted) setError(message(caught)); }
    finally { setBusy(false); }
  }
  async function control(value: ScheduledTask, action: "pause" | "resume" | "delete") {
    if (busy() || !props.operations) return;
    setBusy(true); setError(undefined);
    try {
      const updated = await props.operations.control(value, action, controller.signal);
      if (!controller.signal.aborted) { setSnapshot(updated); setDeleting(undefined); }
    } catch (caught) { if (!controller.signal.aborted) setError(message(caught)); }
    finally { setBusy(false); }
  }
  const canCreate = () => !!props.operations && !!snapshot()?.providers.length && profiles().length > 0;
  return <section class="scheduled" aria-label="Scheduled tasks">
    <aside class="scheduled__sidebar">
      <header><h2>Scheduled</h2><Button variant="quiet" class="br-icon-button" aria-label="Refresh scheduled tasks" onClick={() => { setError(undefined); void refresh(true); }}><Icon name="reset" /></Button></header>
      <Button class="scheduled__new" variant="primary" disabled={!canCreate() || busy()} onClick={() => { setError(undefined); setForm({}); }}><Icon name="plus" /> New task</Button>
      <p class="scheduled__section-label">Your tasks <span>{snapshot()?.tasks.length ?? 0}</span></p>
      <nav class="scheduled__list" aria-label="Scheduled task list"><For each={snapshot()?.tasks}>{item =>
        <button type="button" class="scheduled__list-item" aria-current={selected() === item.schedule_id ? "true" : undefined} onClick={() => setSelected(item.schedule_id)}>
          <strong>{item.definition.title}</strong><span>{item.requires_review ? "Review after restore" : item.state === "active" ? date(item.next_at, item.definition.rule.timezone) : stateLabel(item.state)}</span>
        </button>
      }</For></nav>
      <Show when={snapshot()?.tasks.length === 0 && !loading()}><p class="scheduled__muted">No scheduled tasks yet.</p></Show>
    </aside>
    <main class="scheduled__main">
      <Show when={loading()}><UiLoadingIndicator label="Loading scheduled tasks…" /></Show>
      <Show when={error() ?? snapshot()?.error}>{text => <UiAlert severity="warning" role="alert">{text()}</UiAlert>}</Show>
      <Show when={!props.operations || snapshot()?.providers.length === 0}><UiAlert severity="warning">Install and activate a scheduling plugin in System → Settings → Plugins Manager to schedule tasks.</UiAlert></Show>
      <Show when={task()} fallback={<Show when={!loading()}><div class="scheduled__empty">
        <div class="scheduled__clock" aria-hidden="true">◷</div><h1>Make time for what matters</h1>
        <p>Give Branespace a task and a time. Come back to the results.</p>
        <div class="scheduled__ideas"><For each={ideas}>{idea => <Button variant="quiet" disabled={!canCreate()} onClick={() => { setError(undefined); setForm({ seed: idea[1] }); }}>
          <strong>{idea[0]}</strong><span>{idea[1]}</span>
        </Button>}</For></div>
      </div></Show>}>{current => <article class="scheduled__detail">
        <header><div><p class="scheduled__eyebrow">{current().requires_review ? "Review after restore" : stateLabel(current().state)}</p><h1>{current().definition.title}</h1></div>
          <div class="scheduled__actions"><Button size="small" disabled={busy() || current().occurrences.some(run => !run.historical && ["claimed", "running"].includes(run.state))} onClick={() => { setError(undefined); setForm({ task: current() }); }}><Icon name="edit" /> Edit</Button>
            <DropdownMenu><DropdownMenu.Trigger as={Button} variant="quiet" class="br-icon-button" aria-label="Task actions"><Icon name="more" /></DropdownMenu.Trigger>
              <DropdownMenu.Portal><DropdownMenu.Content class="br-popup br-menu" aria-label="Task actions">
                <DropdownMenu.Item class="br-menu-item" disabled={busy()} onSelect={() => void control(current(), current().state === "active" && !current().requires_review ? "pause" : "resume")}>
                  {current().requires_review ? "Resume future runs" : current().state === "active" ? "Pause task" : "Resume task"}</DropdownMenu.Item>
                <DropdownMenu.Separator class="br-menu-separator" />
                <DropdownMenu.Item class="br-menu-item" disabled={busy()} onSelect={() => setDeleting(current())}>Delete task</DropdownMenu.Item>
              </DropdownMenu.Content></DropdownMenu.Portal>
            </DropdownMenu>
          </div></header>
        <p class="scheduled__next">{current().requires_review ? "Waiting for your review" : current().next_at && current().state === "active" ? `Next run ${date(current().next_at, current().definition.rule.timezone)}` : stateLabel(current().state)} <span>· {current().definition.rule.timezone}</span></p>
        <Show when={current().requires_review}><UiAlert severity="warning">
          This task was restored from a backup. Review its instructions before resuming. Earlier runs will not be repeated.
          <Button size="small" variant="primary" disabled={busy()} onClick={() => void control(current(), "resume")}>Resume future runs</Button>
        </UiAlert></Show>
        <Show when={current().reason}>{text => <UiAlert severity="warning">{text()}</UiAlert>}</Show>
        <div class="scheduled__instructions">{promptText(current().definition)}</div>
        <p class="scheduled__muted">{current().definition.conversation_mode === "new" ? "A new conversation for every run" : "Continues one conversation for this task"}</p>
        <h3>Recent runs</h3>
        <Show when={current().occurrences.length} fallback={<p class="scheduled__muted">Results will appear here after the first run.</p>}>
          <ul class="scheduled__history"><For each={current().occurrences}>{run => <li>
            <div><strong>{run.historical ? "Before restore · " : ""}{stateLabel(run.state)}</strong><time datetime={run.due_at}>{date(run.due_at, current().definition.rule.timezone)}</time><Show when={run.reason}><p>{run.reason}</p></Show></div>
            <Show when={run.conversation_deleted}><span class="scheduled__muted">Conversation deleted</span></Show>
            <Show when={run.session_id && !run.conversation_deleted}><Button size="small" variant="quiet" onClick={() => props.onOpenConversation(run.session_id!, current().definition.title)}>Open conversation <Icon name="arrow" /></Button></Show>
          </li>}</For></ul>
        </Show>
      </article>}</Show>
    </main>
    <Show when={form()}>{editing => <ScheduleForm task={editing().task} seed={editing().seed} profiles={profiles()} providers={snapshot()?.providers ?? []}
      controls={controls()} busy={busy()} error={error()} onClose={() => { if (!busy()) { setForm(undefined); setError(undefined); } }} onSave={(...args) => void save(...args)} />}</Show>
    <Show when={deleting()}>{target => <DialogWindow title="Delete scheduled task?" size="small" closeLabel="Close delete task" closeDisabled={busy()} onClose={() => setDeleting(undefined)}
      footer={<div class="scheduled__actions"><Button disabled={busy()} onClick={() => setDeleting(undefined)}>Cancel</Button><Button variant="danger" disabled={busy()} onClick={() => void control(target(), "delete")}>Delete task</Button></div>}>
      <p>Delete “{target().definition.title}”? Its existing conversations will be kept.</p>
      <Show when={error()}>{text => <UiAlert severity="warning">{text()}</UiAlert>}</Show>
    </DialogWindow>}</Show>
  </section>;
}

function date(value: string | null, timeZone: string) { return value ? new Date(value).toLocaleString([], { dateStyle: "medium", timeStyle: "short", timeZone }) : "—"; }
function stateLabel(value: string) { return ({ active: "Scheduled", claimed: "Starting…", running: "In progress", completed: "Completed", paused: "Paused", failed: "Failed", cancelled: "Cancelled", outcome_unknown: "Needs review", missed: "Missed", skipped: "Skipped" } as Record<string, string>)[value] ?? value; }
function message(value: unknown) { return value instanceof Error ? value.message : "The change could not be confirmed. Refresh the task list before trying again."; }
