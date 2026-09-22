import { Button } from "@brane-uikit";
import { For, Show, createEffect, createSignal, on, onCleanup } from "solid-js";
import type {
  FunctionToolLeafDependents as DependencyPage,
  FunctionToolOption,
  FunctionToolProfile,
  FunctionToolProfileOperations,
} from "../../../../contracts/functionTools/functionTools";
import { UiAlert } from "../../../ui/UiPrimitives";

export function FunctionToolLeafDependents(props: {
  readonly profile: FunctionToolProfile;
  readonly tool: FunctionToolOption;
  readonly operations: FunctionToolProfileOperations | undefined;
}) {
  const [page, setPage] = createSignal<DependencyPage>();
  const [loading, setLoading] = createSignal(false);
  const [error, setError] = createSignal<string>();
  let generation = 0;
  let read: AbortController | undefined;
  createEffect(
    on(
      () => [
        props.operations,
        props.profile.presetId,
        props.profile.revision,
        props.tool.bindingId,
      ],
      () => {
        generation += 1;
        read?.abort();
        read = undefined;
        setPage(undefined);
        setLoading(false);
        setError(undefined);
      },
    ),
  );
  onCleanup(() => {
    generation += 1;
    read?.abort();
  });

  async function inspect(afterPresetId?: string) {
    const operations = props.operations;
    const previous = page();
    if (!operations || loading() || (afterPresetId && !previous)) return;
    const expected = ++generation;
    read?.abort();
    const active = (read = new AbortController());
    const timer = window.setTimeout(() => active.abort(), 8_000);
    setPage(undefined);
    setLoading(true);
    setError(undefined);
    try {
      const result = await operations.listFunctionToolLeafDependents({
        presetId: props.profile.presetId,
        expectedRevision: props.profile.revision,
        toolBindingId: props.tool.bindingId,
        limit: 50,
        afterPresetId,
        signal: active.signal,
      });
      if (expected !== generation || read !== active || active.signal.aborted)
        return;
      if (
        result.grant.callerPluginId !== props.profile.agentProviderPluginId ||
        result.presetStatus !== props.profile.status ||
        (afterPresetId &&
          result.grant.authorityScopeDigest !==
            previous!.grant.authorityScopeDigest)
      )
        throw new Error("Permission selection changed.");
      setPage(result);
    } catch {
      if (expected === generation && read === active)
        setError(
          "Shared permission dependencies could not be read. Refresh the profile and try again.",
        );
    } finally {
      window.clearTimeout(timer);
      if (read === active) {
        read = undefined;
        setLoading(false);
      }
    }
  }

  return (
    <div class="function-tool-dependents" aria-busy={loading()}>
      <Button variant="quiet"
        type="button"
        class="system-action system-action--quiet"
        aria-label={`Show profiles sharing permission for ${props.tool.publicName}`}
        disabled={!props.operations || loading()}
        onClick={() => void inspect()}
      >
        {loading()
          ? "Reading shared permission…"
          : page()
            ? "Refresh shared permission list"
            : "Show shared permission"}
      </Button>
      <Show when={error()}>
        {(message) => <UiAlert severity="warning">{message()}</UiAlert>}
      </Show>
      <Show when={page()}>
        {(result) => (
          <section
            aria-label={`Shared permission for ${props.tool.publicName}`}
          >
            <p class="system-muted">
              These saved selections require the same MCP permission. Permission
              status is checked separately.
            </p>
            <Show
              when={result().profiles.length > 0}
              fallback={
                <p class="system-muted">No matching profiles on this page.</p>
              }
            >
              <ul>
                <For each={result().profiles}>
                  {(profile) => (
                    <li>
                      <strong>{profile.displayName}</strong>
                      <span>
                        {profile.selections
                          .map((tool) => tool.publicName)
                          .join(", ")}
                      </span>
                    </li>
                  )}
                </For>
              </ul>
            </Show>
            <p class="system-muted">
              Running work and direct tool use may also depend on this
              permission.
            </p>
            <Show when={result().nextAfterPresetId}>
              {(after) => (
                <Button variant="quiet"
                  type="button"
                  class="system-action system-action--quiet"
                  onClick={() => void inspect(after())}
                >
                  Next dependency page
                </Button>
              )}
            </Show>
          </section>
        )}
      </Show>
    </div>
  );
}
