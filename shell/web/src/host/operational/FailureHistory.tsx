import { Button, DialogWindow, Icon } from "@brane-uikit";
import { For, Show, createSignal, onCleanup, onMount } from "solid-js";
import type { OperationalFailure, OperationalFailureOperations, OperationalHistoryPage } from "../../bridge/operational/types";
import { UiAlert, UiTooltip } from "../ui/UiPrimitives";

export function FailureHistory(props: { failure: OperationalFailure; operations: OperationalFailureOperations; onClose(): void }) {
  const [page, setPage] = createSignal<OperationalHistoryPage>();
  const [loading, setLoading] = createSignal(false);
  const [error, setError] = createSignal(false);
  const [after, setAfter] = createSignal<string>();
  const [copyState, setCopyState] = createSignal<"idle" | "copied" | "failed">("idle");
  const partial = () => after() !== undefined || Boolean(page()?.nextCursor);
  let sequence = 0;
  let controller: AbortController | undefined;
  let list: HTMLOListElement | undefined;
  let resetCopy: ReturnType<typeof setTimeout> | undefined;
  let disposed = false;

  async function load(cursor?: string): Promise<void> {
    const current = ++sequence;
    controller?.abort();
    controller = new AbortController();
    setLoading(true);
    setError(false);
    try {
      const result = await props.operations.readOperationalFailureHistory(props.failure.id, cursor, controller.signal);
      if (current !== sequence) return;
      setPage(result);
      setAfter(cursor);
      // The pager stays fixed in the footer, so a new page must not open mid-scroll.
      if (list?.parentElement) list.parentElement.scrollTop = 0;
    } catch {
      if (current === sequence) setError(true);
    } finally {
      if (current === sequence) setLoading(false);
    }
  }

  async function copy(): Promise<void> {
    const current = page();
    if (current === undefined) return;
    clearTimeout(resetCopy);
    setCopyState("idle");
    try {
      await navigator.clipboard.writeText(historyText(props.failure, current, partial()));
      if (disposed) return;
      setCopyState("copied");
      resetCopy = setTimeout(() => setCopyState("idle"), 2200);
    } catch { if (!disposed) setCopyState("failed"); }
  }

  onMount(() => void load());
  onCleanup(() => { sequence += 1; controller?.abort(); disposed = true; clearTimeout(resetCopy); });

  return (
    <DialogWindow class="operational-history-dialog" bodyClass="operational-history-dialog__body" size="small"
      title="Issue history" description={`${props.failure.title} · ${props.failure.scopeLabel}`} closeLabel="Close history" onClose={props.onClose}
      headerActions={<UiTooltip label={copyState() === "copied" ? "Copied to clipboard" : partial() ? "Copy this page to clipboard" : "Copy history to clipboard"}>{id =>
        <Button variant="quiet" class="br-icon-button" aria-label="Copy history" aria-describedby={id}
          disabled={!page()?.items.length} onClick={() => void copy()}><Icon name={copyState() === "copied" ? "check" : "copy"} /></Button>
      }</UiTooltip>}
      footer={<Show when={partial()}><div class="br-dialog__actions">
        <Show when={after() !== undefined}>
          <Button variant="secondary" type="button" disabled={loading()} onClick={() => void load()}>Latest history</Button>
        </Show>
        <Show when={page()?.nextCursor}>{(cursor) => (
          <Button variant="secondary" type="button" disabled={loading()} onClick={() => void load(cursor())}>Older history</Button>
        )}</Show>
      </div></Show>}>
      <span class="br-sr-only" role="status">{copyState() === "copied" ? "History copied." : ""}</span>
      <Show when={copyState() === "failed"}>
        <UiAlert severity="warning" role="alert">Could not copy. Select the history and copy it manually.</UiAlert>
      </Show>
      <Show when={error()}>
        <UiAlert severity="warning" role="alert" actions={
          <Button variant="secondary" size="small" type="button" disabled={loading()} onClick={() => void load(after())}>Refresh history</Button>
        }>History is unavailable. The failure remains unresolved.</UiAlert>
      </Show>
      <Show when={loading()}><p role="status" class={page() === undefined ? "operational-history-note" : "br-sr-only"}>Reading history…</p></Show>
      <Show when={page()?.items.length === 0}><p class="operational-history-note">No history on this page.</p></Show>
      <ol class="operational-history" aria-busy={loading()} ref={list}>
        <For each={page()?.items}>{(item) => (
          <li>
            <time dateTime={item.timestamp}>{formatObservationTime(item.timestamp)}</time>
            <p>{item.detail}</p>
          </li>
        )}</For>
      </ol>
    </DialogWindow>
  );
}

export function formatObservationTime(value: string): string {
  return new Date(value).toLocaleString();
}

function historyText(failure: OperationalFailure, page: OperationalHistoryPage, partial: boolean): string {
  return [failure.title, failure.scopeLabel, `${failure.pluginId} · ${failure.operation}`, "",
    ...page.items.map(item => `${item.timestamp}  ${item.detail}`),
    ...(partial ? ["", "This is one page of a longer history."] : [])].join("\n");
}
