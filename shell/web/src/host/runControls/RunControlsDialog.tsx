import { Button, TextField } from "@brane-uikit";
import { Show, createSignal } from "solid-js";
import type { RunControlsOperations } from "../../contracts/agents/runRequestControls";
import { SystemAgendaDialog } from "../ui/SystemAgendaDialog";
import { UiAlert } from "../ui/UiPrimitives";
import { ProfileCheckbox, ProfileIconAction } from "../system/profiles/configuration/ProfileControls";
import { createRunControlEditor } from "./runControlEditor";
import "./run-controls.css";

export function RunControlsDialog(props: { operations?: RunControlsOperations; onClose: () => void; onOpenCapabilityContracts: () => void }) {
  const [enabled, setEnabled] = createSignal(false);
  const [providers, setProviders] = createSignal("");
  const editor = createRunControlEditor({
    available: () => props.operations !== undefined,
    inspect: (signal) => props.operations!.inspectSelection({ signal }),
    apply: (snapshot) => { setEnabled(snapshot.operatorProviderIds !== null); setProviders(snapshot.operatorProviderIds?.join("\n") ?? ""); },
  });
  const selection = (): readonly string[] | null | undefined => {
    if (!enabled()) return null;
    const ids = providers().split(/\r?\n/).map(id => id.trim()).filter(Boolean);
    return ids.length <= 32 && ids.every(id => /^[A-Za-z0-9_.:-]{1,255}$/.test(id)) ? ids : undefined;
  };
  const dirty = () => JSON.stringify(selection()) !== JSON.stringify(editor.saved()?.operatorProviderIds);
  return <SystemAgendaDialog title="Run controls" description="Choose response processing for future requests. Plugin configuration remains in Modules."
    closeLabel="Close run controls" size="small" closeDisabled={editor.busy() === "saving"} onClose={props.onClose}>
    <section class="run-controls" aria-label="Response construction selection">
      <header class="run-controls__heading"><h3>Response filters</h3>
        <ProfileIconAction icon="reset" label="Reload response filters" busy={editor.busy() === "loading"}
          disabled={!props.operations || !!editor.busy()} onClick={() => void editor.reload()} />
      </header>
      <Show when={editor.notice()}>{notice => <UiAlert severity={notice().severity} title={notice().title}>{notice().message}</UiAlert>}</Show>
      <Show when={!props.operations}><UiAlert severity="warning">Run controls are unavailable while the workspace is disconnected.</UiAlert></Show>
      <form onSubmit={event => { event.preventDefault(); const ids = selection(); if (ids !== undefined && dirty()) void editor.save((snapshot, signal) => props.operations!.replaceSelection({ expectedRevision: snapshot.revision, operatorProviderIds: ids, signal })); }}>
        <ProfileCheckbox label="Choose response filter providers" checked={enabled()} onChange={setEnabled} disabled={editor.disabled()} />
        <p>For profiles that support response processing. Selected filters receive the final response and are reviewed before a run.</p>
        <Show when={enabled()}>
          <TextField class="br-field" value={providers()} onChange={setProviders} disabled={editor.disabled()} validationState={selection() === undefined ? "invalid" : "valid"}>
            <TextField.Label class="br-label">Filter providers, in execution order</TextField.Label>
            <TextField.TextArea class="br-input" rows={3} maxLength={8192} placeholder="One installed response-filter provider ID per line" />
            <TextField.Description class="br-description">Up to 32 provider IDs. Repeated IDs retain their place. An empty list explicitly selects no filters.</TextField.Description>
            <TextField.ErrorMessage class="br-error">Use up to 32 IDs containing letters, numbers, dots, underscores, colons or hyphens, with at most 255 characters each.</TextField.ErrorMessage>
          </TextField>
        </Show>
        <footer class="run-controls__actions">
          <Button type="button" variant="quiet" disabled={editor.disabled() || !dirty()} onClick={editor.discard}>Discard changes</Button>
          <Button type="submit" variant="primary" class="ui-async-button" disabled={editor.disabled() || !dirty() || selection() === undefined} aria-busy={editor.busy() === "saving"}>
            Save response filters<Show when={editor.busy() === "saving"}><span class="ui-async-button__spinner" aria-hidden="true" /></Show>
          </Button>
        </footer>
      </form>
      <div class="run-controls__policy-link"><p>Computer-action authority and delegation validity are controlled separately.</p>
        <Button variant="secondary" disabled={editor.busy() === "saving"} onClick={props.onOpenCapabilityContracts}>Capability contracts</Button>
      </div>
    </section>
  </SystemAgendaDialog>;
}
