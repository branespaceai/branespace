import { Button, DialogWindow, Progress } from "@brane-uikit";
import { For, Show } from "solid-js";
import { UiAlert, UiAsyncButton, UiKeyValueTable } from "../ui/UiPrimitives";
import { indexComplete, indexRunning, type IndexEntry, type IndexingController } from "./controller";
import "./indexing.css";

export function IndexingDialog(props: {
  controller: IndexingController;
  name: (pluginId: string) => string;
  onPermissions(): void;
  onOperationalStatus(): void;
}) {
  const current = props.controller;
  const candidates = () => current.selected().filter(item => item.canStart && !indexComplete(item) && !current.uncertain().includes(item.id));
  const partialRebuild = () => candidates().length > 0 && candidates().length < current.selected().length;
  const running = () => current.selected().some(indexRunning);
  return <Show when={current.opened()}>
    <DialogWindow title="Reindex" size="medium" onClose={current.close} closeLabel="Close reindexing"
      footer={<div class="indexing-actions">
        <Button variant="secondary" onClick={current.close}>{running() || !candidates().length ? "Close" : "Later"}</Button>
        <Show when={candidates().length > 0}>
          <UiAsyncButton variant="primary" disabled={current.busy()} onClick={async () => {
            for (const item of candidates()) {
              if (candidates().some(live => live.id === item.id)) await current.start(item);
            }
          }}>{partialRebuild() ? `Reindex ${candidates().length} eligible ${candidates().length === 1 ? "index" : "indexes"}` : "Reindex now"}</UiAsyncButton>
        </Show>
      </div>}>
      <div class="indexing-content">
        <p>Reindexing can take substantial time. Your conversations, files and learned memories are preserved;
          each existing index stays intact until its replacement is ready.</p>
        <Show when={partialRebuild()}>
          <p>This action rebuilds {candidates().map(item => props.name(item.source)).join(", ")}.
            <Show when={current.selected().some(item => item.state === "outcome_unknown" || current.uncertain().includes(item.id))}> It cannot settle an earlier unconfirmed attempt.</Show></p>
        </Show>
        <Show when={current.selected().some(item => item.external)}>
          <UiAlert severity="warning">The affected sources will be sent to the selected embedding providers.
            Provider usage charges may apply.</UiAlert>
        </Show>
        <Show when={candidates().some(item => item.memory)}>
          <p>Reindex now also authorizes the listed Memory collections to use their exact selected embedding models for this rebuild.</p>
        </Show>
        <For each={current.selected()}>{item => <section class="indexing-entry" aria-label={props.name(item.source)}>
          <h3>{props.name(item.source)}</h3>
          <UiKeyValueTable label="Index target" compact>
            <tr><th scope="row">Owner</th><td>{item.ownerPluginId ? props.name(item.ownerPluginId) : "Unavailable"}</td></tr>
            <tr><th scope="row">Embedding model</th><td>{item.provider ? props.name(item.provider) : "Unavailable"}{" "}
              <Show when={item.model}><span class="indexing-model">({item.model})</span></Show></td></tr>
            <tr><th scope="row">Status</th><td>{indexStatus(item)}</td></tr>
          </UiKeyValueTable>
          <Show when={item.state === "needs_reindex"}>
            <p>The model or plugin setup has changed. Rebuild this index to use related items with the current setup.</p>
            <Show when={item.total !== null}><p>{sourceUpdateCount(item.total!)}</p></Show>
          </Show>
          <Show when={current.owner() && indexComplete(item) && item.canStart && !current.uncertain().includes(item.id)}>
            <UiAsyncButton variant="quiet" disabled={current.busy()} onClick={() => current.start(item)}>
              Rebuild this index again
            </UiAsyncButton>
          </Show>
          <Show when={indexRunning(item)}>
            <IndexProgress entry={item} />
            <p class="indexing-hint">You can close this window. Reindexing continues in the background.</p>
          </Show>
          <Show when={item.state === "settling"}>
            <p>The saved embedding target changed. Core is settling the previous job before another rebuild can begin.</p>
          </Show>
          <Show when={item.inspectionUnavailable}>
            <UiAlert severity="warning">This collection could not be inspected. Check its module settings and refresh status.</UiAlert>
          </Show>
          <Show when={item.relevance && item.state === "unavailable"}>
            <UiAlert severity="warning">Indexing setup is unavailable. Review its permissions and module settings, then refresh status.
              <Button variant="primary" onClick={props.onPermissions}>Review indexing setup</Button>
            </UiAlert>
          </Show>
          <Show when={item.state === "permission_needed"}>
            <UiAlert severity="warning">The selected model or source needs authorization before reindexing.
              <Button variant="primary" onClick={props.onPermissions}>Open permissions</Button>
            </UiAlert>
          </Show>
          <Show when={item.state === "outcome_unknown"}>
            <UiAlert severity="warning">An earlier indexing attempt remains unconfirmed. Operational status shows recovery
              and any action that needs your attention. The earlier attempt is not retried.
              <Button variant="primary" onClick={() => { current.close(); props.onOperationalStatus(); }}>Operational status</Button>
            </UiAlert>
          </Show>
          <Show when={current.uncertain().includes(item.id)}>
            <UiAsyncButton variant="secondary" disabled={current.busy()} onClick={() => current.start(item)}>Check previous start</UiAsyncButton>
          </Show>
        </section>}</For>
        <Show when={current.error()}>{message => <UiAlert severity="warning" role="alert">{message()}</UiAlert>}</Show>
        <Button variant="quiet" onClick={() => void current.refresh()}>Refresh status</Button>
      </div>
    </DialogWindow>
  </Show>;
}

export function sourceUpdateCount(count: number) {
  return `${count.toLocaleString()} source ${count === 1 ? "update" : "updates"}`;
}

export function IndexProgress(props: { entry: Pick<IndexEntry, "state" | "jobId" | "completed" | "total"> }) {
  const determinate = () => props.entry.total !== null && props.entry.total! > 0 &&
    props.entry.completed !== null && props.entry.state !== "finalizing";
  return <Progress class="br-progress indexing-progress" value={determinate() ? props.entry.completed! : undefined}
    minValue={0} maxValue={determinate() ? props.entry.total! : 100} indeterminate={!determinate()}>
    <div class="indexing-progress__caption">
      <Progress.Label>{indexStatus(props.entry)}</Progress.Label>
      <Show when={determinate()}><span>{props.entry.completed!.toLocaleString()} of {sourceUpdateCount(props.entry.total!)}</span></Show>
    </div>
    <Progress.Track class="br-progress__track"><Progress.Fill class="br-progress__fill" /></Progress.Track>
  </Progress>;
}

export function indexStatus(item: Pick<IndexEntry, "state" | "jobId" | "relevance">) {
  // A compatible saved index can predate the latest job or source update.
  if (item.relevance && item.state === "ready" && item.jobId) return "Index saved";
  return ({ ready: item.jobId ? "Complete" : "Ready", needs_reindex: "Reindexing needed",
    not_indexed: "No index yet", unavailable: "Unavailable", permission_needed: "Authorization required",
    preparing: "Preparing", indexing: "Indexing", finalizing: "Finalizing", settling: "Waiting for the previous job", outcome_unknown: "Needs attention",
    completed: "Complete", failed: "Failed", cancelled: "Cancelled" } as Record<string, string>)[item.state] ?? "Needs attention";
}
