import { Button } from "@brane-uikit";
import { Show, createEffect, createSignal, onCleanup } from "solid-js";
import { reasoningLevels, type ProfileReasoningOperations, type ProfileReasoningScope, type ReasoningEffort } from "../../../../contracts/onboarding/onboarding";
import { ProfileSelect } from "./ProfileControls";

const labels: Record<ReasoningEffort, string> = {
  default: "Use model default", none: "None", minimal: "Minimal", low: "Low",
  medium: "Medium", high: "High", xhigh: "Extra high", max: "Maximum",
};
const options = [{ value: "inherit", label: "Use connection setting" },
  ...reasoningLevels.map(value => ({ value, label: labels[value] }))];

export function ProfileReasoningEffort(props: { operations: ProfileReasoningOperations; scope: ProfileReasoningScope }) {
  const [saved, setSaved] = createSignal<ReasoningEffort | null>();
  const [draft, setDraft] = createSignal<ReasoningEffort | null>(null);
  const [busy, setBusy] = createSignal(false);
  const [message, setMessage] = createSignal("");
  const [reload, setReload] = createSignal(0);
  let session: AbortController;
  createEffect(() => {
    reload();
    const { family, profileId, revision } = props.scope;
    const operation = props.operations;
    const current = session = new AbortController();
    onCleanup(() => current.abort());
    setSaved(undefined); setDraft(null); setBusy(true); setMessage("");
    void operation.read({ family, profileId, revision }, current.signal).then(value => {
      if (!current.signal.aborted) { setSaved(value); setDraft(value); }
    }).catch(() => {
      if (!current.signal.aborted) setMessage("Couldn’t load the reasoning setting.");
    }).finally(() => { if (!current.signal.aborted) setBusy(false); });
  });

  async function save() {
    const expected = saved(), current = session;
    if (busy() || expected === undefined || expected === draft()) return;
    setBusy(true); setMessage("");
    try {
      const value = await props.operations.save(props.scope, expected, draft(), current.signal);
      if (!current.signal.aborted) { setSaved(value); setDraft(value); setMessage("Reasoning effort saved."); }
    } catch {
      if (!current.signal.aborted) { setSaved(undefined); setMessage("Reload the setting to check its saved value."); }
    } finally {
      if (!current.signal.aborted) setBusy(false);
    }
  }
  return <section class="profile-field-group" aria-label="Model reasoning">
    <ProfileSelect label="Reasoning effort" value={draft() ?? "inherit"} options={options}
      disabled={busy() || saved() === undefined} onChange={value => { setDraft(reasoningLevels.find(level => level === value) ?? null); setMessage(""); }} />
    <p class="br-field__hint">Applies to new requests. The model uses its default when a level is unavailable.</p>
    <Show when={saved() !== undefined}>
      <Button type="button" variant="secondary" disabled={busy() || draft() === saved()} onClick={() => void save()}>Save reasoning effort</Button>
    </Show>
    <Show when={!busy() && saved() === undefined}>
      <Button type="button" variant="secondary" onClick={() => setReload(value => value + 1)}>Reload setting</Button>
    </Show>
    <Show when={message()}>{value => <p role="status">{value()}</p>}</Show>
  </section>;
}
