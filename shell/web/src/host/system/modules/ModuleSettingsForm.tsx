import { Show, createSignal, onMount } from "solid-js";
import { ApiClientError } from "../../../bridge/transport/apiClient";
import type { JsonValue, PluginSettingsOperations, PluginSettingsSnapshot } from "../../../contracts/plugins/pluginSettings";
import { ConnectionSettingsFields, connectionDefaults } from "../connections/ConnectionSettingsFields";
import { formatSettings, parseSettingsDraft, systemErrorMessage } from "../settings/systemSettingsDraft";
import { moduleDeadline } from "./moduleDeadline";

export function ModuleSettingsForm(props: {
  pluginId: string;
  schema: JsonValue;
  operations: PluginSettingsOperations;
  signal: AbortSignal;
}) {
  const [snapshot, setSnapshot] = createSignal<PluginSettingsSnapshot>();
  const [draft, setDraft] = createSignal("{}");
  const [busy, setBusy] = createSignal(false);
  const [loaded, setLoaded] = createSignal(false);
  const [message, setMessage] = createSignal<string>();
  const values = () => { try { return { ...parseSettingsDraft(draft()) }; } catch { return {}; } };
  onMount(() => void refresh(false));

  async function refresh(preserveDraft: boolean) {
    const execution = moduleDeadline(props.signal);
    setBusy(true);
    setLoaded(false);
    try {
      const result = await props.operations.listPluginSettings({ signal: execution.signal });
      if (props.signal.aborted) return;
      const current = result.snapshots.find((item) => item.pluginId === props.pluginId);
      setSnapshot(current);
      if (!preserveDraft) setDraft(formatSettings(current?.settings ?? connectionDefaults(props.schema)));
      setLoaded(true);
    } catch {
      if (!props.signal.aborted) setMessage("Settings could not be read. Refresh before saving.");
    } finally {
      execution.dispose();
      if (!props.signal.aborted) setBusy(false);
    }
  }

  async function save(event: SubmitEvent) {
    event.preventDefault();
    if (busy() || !loaded() || props.signal.aborted) return;
    let settings: Readonly<Record<string, JsonValue>>;
    try { settings = parseSettingsDraft(draft()); }
    catch (error) { setMessage(systemErrorMessage(error)); return; }
    const execution = moduleDeadline(props.signal);
    setBusy(true);
    setMessage(undefined);
    try {
      const result = await props.operations.replacePluginSettings({
        pluginId: props.pluginId, expectedRevision: snapshot()?.revision ?? null,
        settings, signal: execution.signal,
      });
      if (props.signal.aborted) return;
      setSnapshot(result);
      setDraft(formatSettings(result.settings));
      setMessage("Settings saved.");
    } catch (error) {
      if (props.signal.aborted) return;
      await refresh(true);
      setMessage(error instanceof ApiClientError && error.status === 409
        ? "Core has a newer revision. Your draft was preserved. Review it before saving again."
        : "The save could not be confirmed. Your draft was preserved; nothing was retried automatically.");
    } finally {
      execution.dispose();
      if (!props.signal.aborted) setBusy(false);
    }
  }

  return <form class="module-credential__form" aria-label="Module settings" onSubmit={save}>
    <h3>Settings</h3>
    <ConnectionSettingsFields schema={props.schema} settings={values()} disabled={busy() || !loaded()}
      onChange={(value) => setDraft(formatSettings(value))} />
    <details><summary>Settings document</summary>
      <textarea rows={12} aria-label="Complete settings document" value={draft()} disabled={busy() || !loaded()}
        onInput={(event) => setDraft(event.currentTarget.value)} />
    </details>
    <Show when={message()}>{(value) => <p role="status">{value()}</p>}</Show>
    <div class="module-credential__actions">
      <button type="button" class="ui-action" disabled={busy()} onClick={() => void refresh(true)}>Refresh settings</button>
      <button type="submit" class="ui-action ui-action--primary" disabled={busy() || !loaded()}>Save current revision</button>
    </div>
  </form>;
}
