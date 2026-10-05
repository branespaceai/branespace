import { Button, DialogWindow, TextField } from "@brane-uikit";
import { Show, createSignal } from "solid-js";
import type { ScheduleDefinition, ScheduleProfile, ScheduleRule, ScheduledTask, SchedulerSnapshot } from "../../contracts/agents/scheduling";
import type { RunRequestControls } from "../../contracts/agents/runRequestControls";
import { UiAlert } from "../../host/ui/UiPrimitives";
import { ScheduleInput, ScheduleSelect } from "./controls";

const repeats = [ ["once", "Once"], ["hourly", "Hourly"], ["daily", "Daily"], ["weekly", "Weekly"], ["monthly", "Monthly"] ].map(([value, label]) => ({ value: value!, label: label! }));
const weekdays = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"].map((label, i) => ({ value: String(i), label }));
const pad = (value: number) => String(value).padStart(2, "0");

export function ScheduleForm(props: {
  task?: ScheduledTask; seed?: string; profiles: ScheduleProfile[]; providers: SchedulerSnapshot["providers"];
  controls?: RunRequestControls; busy: boolean; error?: string; onClose(): void;
  onSave(definition: ScheduleDefinition, id: string, revision: number): void;
}) {
  const original = props.task?.definition;
  const deviceZone = Intl.DateTimeFormat().resolvedOptions().timeZone;
  const id = props.task?.schedule_id ?? crypto.randomUUID();
  const [title, setTitle] = createSignal(original?.title ?? "");
  const [instructions, setInstructions] = createSignal(original ? promptText(original) : props.seed ?? "");
  const [frequency, setFrequency] = createSignal(original?.rule.frequency ?? "daily");
  const [time, setTime] = createSignal(original ? `${pad(original.rule.hour)}:${pad(original.rule.minute)}` : "09:00");
  const [timezone, setTimezone] = createSignal(original?.rule.timezone ?? deviceZone);
  const [day, setDay] = createSignal(String(original?.rule.weekday ?? 0));
  const [monthday, setMonthday] = createSignal(String(original?.rule.monthday ?? 1));
  const [once, setOnce] = createSignal(original?.rule.once_at ? localDateTime(new Date(original.rule.once_at)) : "");
  const [provider, setProvider] = createSignal(original?.provider_id ?? props.providers[0]?.provider_id ?? "");
  const [mode, setMode] = createSignal(original?.conversation_mode ?? props.providers[0]?.conversation_mode ?? "new");
  const [profile, setProfile] = createSignal(original ? profileKey(original) : "");
  const [validation, setValidation] = createSignal<string>();
  const zones = [deviceZone, "UTC", ...Intl.supportedValuesOf("timeZone")].filter((value, i, a) => a.indexOf(value) === i);
  const selectedProfile = () => props.profiles.find(p => `${p.family}:${p.id}` === profile());
  const canSave = () => !!title().trim() && !!instructions().trim() && !!provider() && !!selectedProfile() && !props.busy;
  function submit() {
    const selection = selectedProfile();
    if (!canSave() || !selection) return;
    setValidation(undefined);
    const [hour, minute] = time().split(":").map(Number);
    const onceTime = new Date(once());
    if (frequency() === "once" && (!Number.isFinite(onceTime.getTime()) || onceTime.getTime() <= Date.now())) {
      setValidation("Choose a future date and time."); return;
    }
    if (!Number.isInteger(hour) || !Number.isInteger(minute) || !Number.isInteger(Number(monthday())) || Number(monthday()) < 1 || Number(monthday()) > 31) {
      setValidation("Check the time and day of month."); return;
    }
    if (selection.family !== "ordinary" && !props.controls) { setValidation("Run controls are unavailable. Refresh before saving."); return; }
    const goal = [{ type: "text", text: instructions().trim() }];
    const retained = original && profileKey(original) === profile() ? original.submission : {};
    const base = selection.family === "ordinary" ? { ...retained, preset_id: selection.id, preset_revision: selection.revision, goal } : {
      ...(selection.family === "routing" ? { router_profile_id: selection.id } : { preset_id: selection.id }),
      expected_revision: selection.revision, goal,
      computer_allowance: retained.computer_allowance ?? props.controls!.computerAllowance,
      delegation_lifetime_seconds: retained.delegation_lifetime_seconds ?? props.controls!.delegationLifetimeSeconds,
      ...(retained.read_requests ? { read_requests: retained.read_requests } : {}),
      ...(retained.response_construction ? { response_construction: retained.response_construction } : props.controls!.responseOperators === null ? {} : { response_construction: {
        schema_id: "agent.run.sequential.response_construction_selection.v1", schema_version: 1,
        operator_provider_ids: props.controls!.responseOperators,
      } }),
    };
    props.onSave({ title: title().trim(), provider_id: provider(), conversation_mode: mode(), family: selection.family,
      rule: { frequency: frequency(), timezone: frequency() === "once" ? deviceZone : timezone(), hour: hour!, minute: minute!,
        weekday: Number(day()), monthday: Number(monthday()), once_at: frequency() === "once" ? onceTime.toISOString().replace(/\.\d{3}Z$/, "Z") : "" },
      submission: base }, id, props.task?.revision ?? 0);
  }
  return <DialogWindow title={props.task ? "Edit scheduled task" : "Schedule a task"} size="large"
    closeLabel="Close scheduled task" onClose={props.onClose} closeDisabled={props.busy} dismissOnOutside={false}
    footer={<div class="scheduled__actions"><Button disabled={props.busy} onClick={props.onClose}>Cancel</Button>
      <Button variant="primary" disabled={!canSave()} onClick={submit}>{props.busy ? "Saving…" : props.task ? "Save changes" : "Create task"}</Button></div>}>
    <div class="scheduled-form">
      <ScheduleInput label="Task name" value={title()} onChange={setTitle} maxLength={160} disabled={props.busy} />
      <TextField class="br-field" value={instructions()} onChange={setInstructions} disabled={props.busy}>
        <TextField.Label class="br-label">Instructions</TextField.Label>
        <TextField.TextArea class="br-input scheduled-form__instructions" placeholder="What should Branespace do?" maxLength={16384} />
      </TextField>
      <div class="scheduled-form__row">
        <ScheduleSelect label="Repeat" value={frequency()} options={repeats} onChange={v => setFrequency(v as ScheduleRule["frequency"])} disabled={props.busy} />
        <Show when={frequency() !== "once"} fallback={<ScheduleInput label={`Date and time · ${deviceZone}`} type="datetime-local" value={once()} onChange={setOnce} disabled={props.busy} />}>
          <Show when={frequency() === "hourly"} fallback={<ScheduleInput label="Time" type="time" value={time()} onChange={setTime} disabled={props.busy} />}>
            <ScheduleInput label="Minute past the hour" type="number" min="0" max="59" value={String(Number(time().split(":")[1]))} onChange={v => setTime(`00:${v}`)} disabled={props.busy} />
          </Show>
        </Show>
      </div>
      <Show when={frequency() === "weekly"}><ScheduleSelect label="Day" value={day()} options={weekdays} onChange={setDay} disabled={props.busy} /></Show>
      <Show when={frequency() === "monthly"}><ScheduleInput label="Day of month" type="number" min="1" max="31" value={monthday()} onChange={setMonthday} disabled={props.busy} /></Show>
      <ScheduleSelect label="Profile" value={profile()} options={props.profiles.map(p => ({ value: `${p.family}:${p.id}`, label: p.label }))} onChange={setProfile} disabled={props.busy} />
      <Show when={props.task}><p class="scheduled__muted">Saving uses the selected Profile’s current revision.</p></Show>
      <details class="scheduled-form__advanced"><summary>Advanced</summary><div class="scheduled-form__advanced-fields">
        <Show when={frequency() !== "once"}><ScheduleSelect label="Time zone" value={timezone()} options={zones.map(value => ({ value, label: value }))} onChange={setTimezone} disabled={props.busy} /></Show>
        <ScheduleSelect label="Conversations" value={mode()} options={[{ value: "new", label: "New conversation for each run" }, { value: "reuse", label: "Continue this task’s conversation" }]} onChange={v => setMode(v as "new" | "reuse")} disabled={props.busy} />
        <Show when={props.providers.length > 1}><ScheduleSelect label="Scheduler" value={provider()} options={props.providers.map(p => ({ value: p.provider_id, label: p.plugin_id }))} onChange={setProvider} disabled={props.busy} /></Show>
        <p class="scheduled__muted">Change the default conversation behavior in the scheduler’s settings under System → Modules.</p>
      </div></details>
      <p class="scheduled__muted">Runs while Branespace is running. Missed times are skipped. Actions that need approval will wait for you.</p>
      <Show when={validation() ?? props.error}>{error => <UiAlert severity="warning" role="alert">{error()}</UiAlert>}</Show>
    </div>
  </DialogWindow>;
}

export function promptText(definition: ScheduleDefinition) {
  const goal = definition.submission.goal;
  return Array.isArray(goal) ? goal.map(block => typeof block?.text === "string" ? block.text : "").join("\n") : "";
}
function profileKey(definition: ScheduleDefinition) {
  return `${definition.family}:${definition.submission.router_profile_id ?? definition.submission.preset_id}`;
}
function localDateTime(value: Date) {
  return `${value.getFullYear()}-${pad(value.getMonth() + 1)}-${pad(value.getDate())}T${pad(value.getHours())}:${pad(value.getMinutes())}`;
}
