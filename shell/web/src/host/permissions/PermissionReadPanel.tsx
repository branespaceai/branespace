import { Button } from "@brane-uikit";
import { Show, createSignal, onMount, type Accessor, type JSX } from "solid-js";

import { UiLoadingIndicator } from "../ui/UiPrimitives";

export function PermissionReadPanel<T extends { databaseError: string | null }>(props: {
  id: string;
  title: string;
  read: () => Promise<T>;
  badge: (snapshot: Accessor<T | undefined>) => JSX.Element;
  summary: (snapshot: T) => string;
  children: (snapshot: Accessor<T>) => JSX.Element;
}) {
  const [snapshot, setSnapshot] = createSignal<T>();
  const [error, setError] = createSignal<string>();
  const [loading, setLoading] = createSignal(false);

  async function refresh() {
    setLoading(true);
    setError(undefined);
    try {
      const result = await props.read();
      setSnapshot(() => result);
    } catch (caught) {
      setSnapshot(undefined);
      setError(
        caught instanceof Error ? caught.message : `Unable to read ${props.title.toLowerCase()}.`,
      );
    } finally {
      setLoading(false);
    }
  }

  function summary() {
    const current = snapshot();
    if (current !== undefined) return props.summary(current);
    return loading() ? "Checking" : "Not loaded";
  }

  onMount(() => void refresh());

  return (
    <section
      class={`dogfood-panel ${props.id}-panel`}
      aria-labelledby={`${props.id}-title`}
      aria-busy={loading()}
    >
      <div class="dogfood-panel__header">
        <div>
          <h2 class="dogfood-title" id={`${props.id}-title`}>{props.title}</h2>
          <div class="dogfood-summary">
            {props.badge(snapshot)}
            <span>{summary()}</span>
          </div>
        </div>
        <Button
          variant="secondary"
          class="shell-button"
          type="button"
          disabled={loading()}
          onClick={() => void refresh()}
        >
          Refresh
        </Button>
      </div>

      <Show when={error()}>
        {(message) => (
          <div class="status-message status-message--error" aria-live="polite" role="alert">
            {message()}
          </div>
        )}
      </Show>
      <Show when={!error() && loading()}>
        <UiLoadingIndicator class="status-message" label={`Reading ${props.title.toLowerCase()}…`} />
      </Show>
      <Show when={!error() && snapshot()}>
        {(value) => (
          <>
            <Show when={value().databaseError}>
              {(databaseError) => (
                <div class="status-message" aria-live="polite">
                  Database diagnostic: {databaseError()}
                </div>
              )}
            </Show>
            {props.children(value)}
          </>
        )}
      </Show>
    </section>
  );
}
