import { Accordion, Icon, TextField } from "@brane-uikit";
import { Show, createMemo, createSignal, createUniqueId, onMount } from "solid-js";
import { ApiClientError } from "../../../bridge/transport/apiClient";
import type { JsonValue, PluginSettingsOperations, PluginSettingsSnapshot } from "../../../contracts/plugins/pluginSettings";
import { SchemaFields, schemaDefaults } from "../../ui/SchemaFields";
import type { CapabilityModelOptionsOperations } from "../../ui/CapabilityModelSelector";
import { formatSettings, parseSettingsDraft, systemErrorMessage } from "../settings/systemSettingsDraft";
import { moduleDeadline } from "./moduleDeadline";
import { UiAlert } from "../../ui/UiPrimitives";
import { ModuleFormActions, type ModuleActionTargets } from "./ModuleFormActions";

export function ModuleSettingsForm(props: ModuleActionTargets & {
  pluginId: string;
  activeManifestDigest?: string;
  schema: JsonValue;
  operations: PluginSettingsOperations;
  modelOptions?: CapabilityModelOptionsOperations;
  signal: AbortSignal;
  onSaved?(): void;
}) {
  const [snapshot, setSnapshot] = createSignal<PluginSettingsSnapshot>();
  const [draft, setDraft] = createSignal("{}");
  const [busy, setBusy] = createSignal(false);
  const [saving, setSaving] = createSignal(false);
  const [loaded, setLoaded] = createSignal(false);
  const [message, setMessage] = createSignal<string>();
  let draftInitialized = false;
  const formId = `module-settings-${createUniqueId()}`;
  const draftErrorId = `module-settings-draft-error-${createUniqueId()}`;
  const parsedDraft = createMemo(() => {
    try { return { values: { ...parseSettingsDraft(draft()) }, error: undefined }; }
    catch (error) { return { values: undefined, error: systemErrorMessage(error) }; }
  });
  const values = createMemo<Record<string, JsonValue>>((previous) => parsedDraft().values ?? previous, {});
  const typedEditsDisabled = () => busy() || !loaded() || parsedDraft().values === undefined;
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
      if (!preserveDraft || !draftInitialized) {
        setDraft(formatSettings(current?.settings ?? schemaDefaults(props.schema)));
        draftInitialized = true;
      }
      setLoaded(true);
      setMessage(undefined);
    } catch {
      if (!props.signal.aborted) setMessage("Settings could not be read. Refresh before saving.");
    } finally {
      execution.dispose();
      if (!props.signal.aborted) setBusy(false);
    }
  }

  async function save(event: SubmitEvent) {
    event.preventDefault();
    const settings = parsedDraft().values;
    if (typedEditsDisabled() || settings === undefined || props.signal.aborted) return;
    const execution = moduleDeadline(props.signal);
    setBusy(true);
    setSaving(true);
    setMessage(undefined);
    try {
      const result = await props.operations.replacePluginSettings({
        pluginId: props.pluginId, expectedRevision: snapshot()?.revision ?? null,
        ...(props.activeManifestDigest ? { expectedManifestDigest: props.activeManifestDigest } : {}),
        settings, signal: execution.signal,
      });
      if (props.signal.aborted) return;
      setSnapshot(result);
      setDraft(formatSettings(result.settings));
      setMessage("Settings saved.");
      props.onSaved?.();
    } catch (error) {
      if (props.signal.aborted) return;
      await refresh(true);
      if (error instanceof ApiClientError && error.status === 412) {
        setMessage("Core could not verify the saved settings for this release. Your draft was preserved. Check the module’s upgrade instructions.");
        return;
      }
      setMessage(error instanceof ApiClientError && error.status === 409
        ? "Core has a newer revision. Your draft was preserved. Review it before saving again."
        : "The save could not be confirmed. Your draft was preserved; nothing was retried automatically.");
    } finally {
      execution.dispose();
      setSaving(false);
      if (!props.signal.aborted) setBusy(false);
    }
  }

  return <form id={formId} class="module-settings__form" aria-label="Module settings" onSubmit={save}>
    <Show when={snapshot()?.manifestDigest && props.activeManifestDigest && snapshot()!.manifestDigest !== props.activeManifestDigest}>
      <UiAlert severity="warning" title="Review settings after the plugin update">
        These settings were saved for a different plugin release. Review and save them to apply them to the active release.
      </UiAlert>
    </Show>
    <div class="module-settings__fields">
      <SchemaFields schema={props.schema} values={values()} modelOptions={props.modelOptions} disabled={typedEditsDisabled()}
        onChange={(value) => {
          if (!typedEditsDisabled() && !props.signal.aborted) setDraft(formatSettings(value));
        }} />
    </div>
    <p class="schema-field__description">Saving settings can interrupt active work using this module.</p>
    <Accordion class="br-accordion" collapsible>
      <Accordion.Item class="br-accordion__item" value="document">
        <Accordion.Header class="br-accordion__heading">
          <Accordion.Trigger class="br-accordion__trigger">Settings document<Icon name="plus" /></Accordion.Trigger>
        </Accordion.Header>
        <Accordion.Content class="br-accordion__content">
          <TextField class="br-field" value={draft()} onChange={setDraft} disabled={busy() || !loaded()}
            validationState={parsedDraft().error ? "invalid" : "valid"}>
            <TextField.TextArea class="br-input module-settings__document" rows={8} aria-label="Complete settings document"
              aria-invalid={parsedDraft().error !== undefined} aria-describedby={parsedDraft().error ? draftErrorId : undefined}
            />
          </TextField>
        </Accordion.Content>
      </Accordion.Item>
    </Accordion>
    <Show when={parsedDraft().error}>{(error) => <p id={draftErrorId} class="br-error" role="alert">{error()} Repair the settings document to continue.</p>}</Show>
    <Show when={message()}>{(value) => <UiAlert role="status"
      severity={value() === "Settings saved." ? "success" : "warning"}>{value()}</UiAlert>}</Show>
    <ModuleFormActions header={props.header} footer={props.footer} active={props.active}
      formId={formId} busy={busy()} saving={saving()} saveDisabled={typedEditsDisabled()}
      saveLabel="Save settings" refreshLabel="Refresh settings" onRefresh={() => void refresh(true)} />
  </form>;
}
