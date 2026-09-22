import { Button } from "@brane-uikit";
import { For, Show, createSignal, onCleanup, onMount } from "solid-js";
import type { OperationalFailureOperations, OperationalHistoryPage } from "../../bridge/operational/types";

export function FailureHistory(props: { id: string; operations: OperationalFailureOperations }) {
  const [page, setPage] = createSignal<OperationalHistoryPage>();
  const [loading, setLoading] = createSignal(false);
  const [error, setError] = createSignal(false);
  const [after, setAfter] = createSignal<string>();
  let sequence = 0;
  let controller: AbortController | undefined;

  async function load(cursor?: string): Promise<void> {
    const current = ++sequence;
    controller?.abort();
    controller = new AbortController();
    setLoading(true);
    setError(false);
    try {
      const result = await props.operations.readOperationalFailureHistory(props.id, cursor, controller.signal);
      if (current !== sequence) return;
      setPage(result);
      setAfter(cursor);
    } catch {
      if (current === sequence) setError(true);
    } finally {
      if (current === sequence) setLoading(false);
    }
  }

  onMount(() => void load());
  onCleanup(() => { sequence += 1; controller?.abort(); });

  return (
    <section class="operational-history" aria-label="Failure history" aria-busy={loading()}>
      <Show when={error()}>
        <p role="alert">History is unavailable. The failure remains unresolved.</p>
        <Button variant="secondary" type="button" class="system-action" disabled={loading()} onClick={() => void load(after())}>Refresh history</Button>
      </Show>
      <Show when={loading()}><p role="status">Reading history…</p></Show>
      <ol>
        <For each={page()?.items}>{(item) => (
          <li>
            <time dateTime={item.timestamp}>{formatObservationTime(item.timestamp)}</time>
            <p>{item.detail}</p>
          </li>
        )}</For>
      </ol>
      <div class="operational-actions">
        <Show when={after() !== undefined}>
          <Button variant="secondary" type="button" class="system-action" disabled={loading()} onClick={() => void load()}>Latest history</Button>
        </Show>
        <Show when={page()?.nextCursor}>{(cursor) => (
          <Button variant="secondary" type="button" class="system-action" disabled={loading()} onClick={() => void load(cursor())}>Older history</Button>
        )}</Show>
      </div>
    </section>
  );
}

export function formatObservationTime(value: string): string {
  return new Date(value).toLocaleString();
}
