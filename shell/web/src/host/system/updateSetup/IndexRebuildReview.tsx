import { Checkbox, Icon } from "@brane-uikit";
import { For, Show } from "solid-js";
import { IndexProgress, indexStatus, sourceUpdateCount } from "../../indexing/IndexingDialog";
import { indexComplete, indexRunning } from "../../indexing/controller";
import type { UpdatePermissionsController } from "./permissionsController";

export function IndexRebuildReview(props: { controller: UpdatePermissionsController }) {
  const state = props.controller;
  return <Show when={state.rebuilds().length > 0}>
    <section class="update-setup__rebuilds" aria-label="Search index rebuilds">
      <h4>Search index rebuilds</h4>
      <p class="update-setup__hint">Selected rebuilds regenerate embeddings in the background.</p>
      <ul class="update-setup__steps"><For each={state.rebuilds()}>{row => {
        const live = () => state.indexes?.entries().find(entry => entry.id === row.entry.id && entry.targetKey === row.entry.targetKey);
        const total = () => live()?.total ?? row.entry.total;
        const result = () => state.results()[row.entry.id];
        const unconfirmed = () => state.indexes?.uncertain().includes(row.entry.id);
        const showProgress = () => !!live() && indexRunning(live()!) && !unconfirmed();
        const status = () => {
          const entry = live();
          if (unconfirmed()) return "Start unconfirmed";
          if (result() === "current" && (!entry || entry.state === "not_indexed")) return "No rebuild needed";
          if (result() === "current" || entry && indexComplete(entry)) return "Complete";
          if (result() === "unknown") return "Start unconfirmed";
          if (result() === "rejected" || !entry) return "Review the current index";
          if (result() === "applying") return "Starting…";
          if (result() === "started" && entry.state === "needs_reindex") return "Start confirmed";
          return indexStatus(entry);
        };
        const locked = () => state.phase() !== "review" || !!row.permission && !state.selected().includes(row.permission.ownerKey);
        return <li class="update-setup__rebuild">
          <div class="update-setup__permission-heading">
            <Show when={state.phase() === "review" && state.canSelectRebuild(row)} fallback={<strong>{row.label}</strong>}>
              <Checkbox class="br-checkbox" checked={state.selected().includes(row.entry.id)} disabled={locked()}
                onChange={checked => state.selectRebuild(row, checked === true)}>
                <Checkbox.Input /><Checkbox.Control class="br-checkbox__control"><Checkbox.Indicator><Icon name="check" /></Checkbox.Indicator></Checkbox.Control>
                <Checkbox.Label>Rebuild {row.label}</Checkbox.Label>
              </Checkbox>
            </Show>
            <Show when={!showProgress()}><span class="update-setup__state" role="status">{status()}</span></Show>
          </div>
          <p>{[row.entry.provider, row.entry.model, total() === null ? undefined : sourceUpdateCount(total()!)].filter(Boolean).join(" · ")}</p>
          <Show when={row.entry.memory && row.selectable}><p>Approving this rebuild lets this Memory collection use the selected embedding model.</p></Show>
          <Show when={row.entry.external}><p>Rebuilding sends this source’s data to the embedding provider above. Usage charges may apply.</p></Show>
          <Show when={showProgress()}><IndexProgress entry={live()!} /></Show>
        </li>;
      }}</For></ul>
    </section>
  </Show>;
}
