import { Button } from "@brane-uikit";
import { Show, createEffect, createSignal } from "solid-js";
import type { CapabilityPolicyOperations } from "../../contracts/agents/runRequestControls";
import type { JsonValue } from "../../contracts/plugins/pluginSettings";
import { UiAlert } from "../ui/UiPrimitives";
import { SchemaFields, schemaValuesIssue } from "../ui/SchemaFields";
import { ProfileIconAction } from "../system/profiles/configuration/ProfileControls";
import { createRunControlEditor } from "./runControlEditor";
import "./run-controls.css";

/** The policy owner supplies the complete field schema and current values. */
export function CapabilityPolicyPanel(props: {
  operations?: CapabilityPolicyOperations;
  onSavingChange?: (saving: boolean) => void;
}) {
  const [draft, setDraft] = createSignal<Record<string, JsonValue>>({});
  const editor = createRunControlEditor({
    available: () => props.operations !== undefined,
    inspect: (signal) => props.operations!.inspectPolicy({ signal }),
    apply: (snapshot) => setDraft({ ...snapshot.policy }),
  });
  createEffect(() => props.onSavingChange?.(editor.busy() === "saving"));
  const schema = () => editor.saved()?.policySchema;
  const issue = () => {
    const definition = schema();
    if (!definition) return "The policy description is unavailable. Reload before making a change.";
    const values = draft();
    const keys = Object.keys(definition.properties);
    if (!keys.length || Object.keys(values).some(key => !Object.hasOwn(definition.properties, key)))
      return "The policy values do not match its description. Reload before making a change.";
    return schemaValuesIssue(definition, values) ??
      (Object.values(values).some(value => typeof value !== "number" || !Number.isSafeInteger(value))
        ? "Enter whole numbers within the displayed limits." : undefined);
  };
  const dirty = () => {
    const saved = editor.saved()?.policy;
    return !!saved && (Object.keys(draft()).length !== Object.keys(saved).length ||
      Object.entries(saved).some(([key, value]) => draft()[key] !== value));
  };
  return <section class="run-controls" aria-label="Policy defaults">
    <header class="run-controls__heading"><div>
      <Show when={schema()}>{definition => <><h3>{definition().title}</h3><p>{definition().description}</p></>}</Show>
    </div><ProfileIconAction icon="reset" label="Reload policy defaults" busy={editor.busy() === "loading"}
      disabled={!props.operations || !!editor.busy()} onClick={() => void editor.reload()} />
    </header>
    <Show when={editor.notice()}>{notice => <UiAlert severity={notice().severity} title={notice().title}>{notice().message}</UiAlert>}</Show>
    <Show when={!props.operations}><UiAlert severity="warning">Policy defaults are unavailable while the workspace is disconnected.</UiAlert></Show>
    <form onSubmit={event => {
      event.preventDefault();
      if (!issue() && dirty()) {
        const policy = Object.fromEntries(Object.entries(draft()).map(([key, value]) => [key, value as number]));
        void editor.save((snapshot, signal) => props.operations!.replacePolicy({ expectedRevision: snapshot.revision, policy, signal }));
      }
    }}>
      <Show when={schema()}>{definition => <div class="run-controls__fields">
        <SchemaFields schema={definition()} values={draft()} disabled={editor.disabled()} onChange={setDraft} />
      </div>}</Show>
      <Show when={!editor.needsReload() && issue()}>{message => <UiAlert severity="error" title="Check policy values">{message()}</UiAlert>}</Show>
      <footer class="run-controls__actions">
        <Button type="button" variant="quiet" disabled={editor.disabled() || !dirty()} onClick={editor.discard}>Discard changes</Button>
        <Button type="submit" variant="primary" class="ui-async-button" disabled={editor.disabled() || !dirty() || !!issue()} aria-busy={editor.busy() === "saving"}>
          Save policy<Show when={editor.busy() === "saving"}><span class="ui-async-button__spinner" aria-hidden="true" /></Show>
        </Button>
      </footer>
    </form>
  </section>;
}
