import { Show, createSignal, createUniqueId, onCleanup, onMount } from "solid-js";

import {
  AgenticRunDefaultsMutationError,
  type AgenticRunDefaults,
  type AgenticRunDefaultsOperations,
  type AgenticRunDefaultsSnapshot,
} from "../../../contracts/agents/agenticRunDefaults";
import { UiAlert, UiLoadingIndicator } from "../../../host/ui/UiPrimitives";

interface AgenticSettingsViewProps {
  readonly operations: AgenticRunDefaultsOperations;
  readonly abortSignal: AbortSignal;
}

interface Feedback {
  readonly severity: "error" | "success" | "warning";
  readonly title: string;
  readonly message: string;
}

export function AgenticSettingsView(props: AgenticSettingsViewProps) {
  const id = createUniqueId();
  const lifetime = new AbortController();
  const [saved, setSaved] = createSignal<AgenticRunDefaultsSnapshot>();
  const [busy, setBusy] = createSignal<"loading" | "saving">();
  const [needsReload, setNeedsReload] = createSignal(true);
  const [closed, setClosed] = createSignal(props.abortSignal.aborted);
  const [feedback, setFeedback] = createSignal<Feedback>();
  const [actions, setActions] = createSignal("");
  const [minutes, setMinutes] = createSignal("");
  const [filterEnabled, setFilterEnabled] = createSignal(false);
  const [providers, setProviders] = createSignal("");
  const disabled = () => closed() || busy() !== undefined || needsReload();
  const parsed = () => parseDraft(actions(), minutes(), filterEnabled(), providers());
  const dirty = () => {
    const current = saved()?.defaults;
    const draft = parsed();
    return current !== undefined && (draft === undefined ||
      draft.computerAllowance !== current.computerAllowance ||
      draft.delegationLifetimeSeconds !== current.delegationLifetimeSeconds ||
      JSON.stringify(draft.responseOperators) !== JSON.stringify(current.responseOperators));
  };

  const stop = () => { setClosed(true); lifetime.abort(); };
  onMount(() => {
    if (props.abortSignal.aborted) stop();
    else props.abortSignal.addEventListener("abort", stop, { once: true });
    void inspect();
  });
  onCleanup(() => {
    props.abortSignal.removeEventListener("abort", stop);
    stop();
  });

  function applySnapshot(snapshot: AgenticRunDefaultsSnapshot) {
    setSaved(snapshot);
    setActions(String(snapshot.defaults.computerAllowance));
    setMinutes(String(snapshot.defaults.delegationLifetimeSeconds / 60));
    setFilterEnabled(snapshot.defaults.responseOperators !== null);
    setProviders(snapshot.defaults.responseOperators?.join("\n") ?? "");
    setNeedsReload(false);
  }

  async function inspect() {
    if (closed() || busy()) return;
    setBusy("loading");
    setNeedsReload(true);
    setFeedback(undefined);
    try {
      const snapshot = await boundedRequest(
        (signal) => props.operations.inspectAgenticRunDefaults({ signal }),
        lifetime.signal, 8_000,
      );
      if (closed()) return;
      applySnapshot(snapshot);
    } catch {
      if (closed()) return;
      setFeedback({ severity: "error", title: "Run defaults unavailable",
        message: "Current saved values could not be checked. Reload saved settings before making another change." });
    } finally {
      if (!closed()) setBusy(undefined);
    }
  }

  async function save(event: SubmitEvent) {
    event.preventDefault();
    const current = saved();
    const defaults = parsed();
    if (disabled() || !current || !defaults || !dirty()) return;
    setBusy("saving");
    setFeedback(undefined);
    try {
      const snapshot = await boundedRequest(
        (signal) => props.operations.replaceAgenticRunDefaults({
          expectedRevision: current.revision, defaults, signal,
        }), lifetime.signal, 15_000,
      );
      if (closed()) return;
      applySnapshot(snapshot);
      setFeedback({ severity: "success", title: "Run defaults saved",
        message: "These settings will be used for future runs." });
    } catch (error) {
      if (closed()) return;
      const state = error instanceof AgenticRunDefaultsMutationError
        ? error.state : "outcome_unknown";
      setNeedsReload(true);
      setFeedback(state === "conflict" ? {
        severity: "warning", title: "Run defaults changed elsewhere",
        message: "Reload saved settings and review the current values before saving again.",
      } : state === "outcome_unknown" ? {
        severity: "warning", title: "Save result is unknown",
        message: "Reload saved settings to check what was saved before making another change. The save will not be retried automatically.",
      } : {
        severity: "error", title: "Run defaults were not saved",
        message: "Reload saved settings before making another change.",
      });
    } finally {
      if (!closed()) setBusy(undefined);
    }
  }

  return <section class="agentic-settings" aria-label="Agentic Engine settings contents">
    <header class="agentic-settings__intro">
      <div><h3>Run defaults</h3><p>Saved for future runs in all conversations. Active runs keep their existing settings.</p></div>
      <button type="button" class="ui-action" disabled={closed() || busy() !== undefined}
        onClick={() => void inspect()}>Reload saved settings</button>
    </header>
    <Show when={busy() === "loading"}>
      <UiLoadingIndicator label="Loading run defaults…" />
    </Show>
    <Show when={closed()}>
      <UiAlert severity="warning" title="Settings session ended">Reopen Agentic Engine settings to continue.</UiAlert>
    </Show>
    <Show when={feedback()}>{(notice) => <UiAlert severity={notice().severity}
      title={notice().title} role="status">{notice().message}</UiAlert>}</Show>
    <form class="agentic-settings__form" onSubmit={save} noValidate>
      <fieldset class="agentic-settings__limits" disabled={disabled()}>
        <legend>Run limits</legend>
        <div class="agentic-settings__field">
          <label for={`${id}-actions`}>Computer action limit</label>
          <input id={`${id}-actions`} type="number" min="1" max="16" step="1"
            value={actions()} onInput={(event) => setActions(event.currentTarget.value)}
            aria-describedby={`${id}-actions-help`} />
          <small id={`${id}-actions-help`}>Maximum computer actions per run, from 1 to 16.</small>
        </div>
        <div class="agentic-settings__field">
          <label for={`${id}-minutes`}>Run lifetime (minutes)</label>
          <input id={`${id}-minutes`} type="number" min={1 / 60} max="60" step="any"
            value={minutes()} onInput={(event) => setMinutes(event.currentTarget.value)}
            aria-describedby={`${id}-minutes-help`} />
          <small id={`${id}-minutes-help`}>Up to 60 minutes. Use 0.5 for 30 seconds.</small>
        </div>
      </fieldset>
      <fieldset class="agentic-settings__filters" disabled={disabled()}>
        <legend>Response filters</legend>
        <label class="agentic-settings__toggle" for={`${id}-filters`}>
          <input id={`${id}-filters`} type="checkbox" checked={filterEnabled()}
            onChange={(event) => setFilterEnabled(event.currentTarget.checked)} />
          Apply response filters before saving responses
        </label>
        <p>For profiles that support response filters. Filters are reviewed before the run and receive the final response.</p>
        <Show when={filterEnabled()}>
          <label for={`${id}-providers`}>Filter providers, in execution order</label>
          <textarea id={`${id}-providers`} rows="3" maxLength="8192" value={providers()}
            placeholder="One installed response-filter provider ID per line"
            onInput={(event) => setProviders(event.currentTarget.value)} />
          <small>Up to 32 provider IDs, one per line. Repeated IDs retain their place in the order.</small>
        </Show>
      </fieldset>
      <Show when={saved() && !needsReload() && parsed() === undefined}>
        <UiAlert severity="error" title="Check the run defaults">
          Enter a whole action limit from 1 to 16 and a lifetime from 1 second to 60 minutes, in whole seconds.
          Filter IDs may contain letters, numbers, dots, underscores, colons and hyphens, with up to 255 characters per ID and 32 IDs.
        </UiAlert>
      </Show>
      <p class="agentic-settings__note">Saving defaults does not grant tool access. Permissions are reviewed separately for the selected profile.</p>
      <footer class="agentic-settings__actions">
        <span role="status">{!needsReload() && !busy() ? dirty() ? "Unsaved changes" : "No unsaved changes" : ""}</span>
        <button type="button" class="ui-action" disabled={disabled() || !dirty()}
          onClick={() => { applySnapshot(saved()!); setFeedback(undefined); }}>Discard changes</button>
        <button type="submit" class="ui-action ui-action--primary"
          disabled={disabled() || !dirty() || parsed() === undefined}>
          {busy() === "saving" ? "Saving…" : "Save defaults"}
        </button>
      </footer>
    </form>
  </section>;
}

function parseDraft(actions: string, minutes: string, enabled: boolean, text: string): AgenticRunDefaults | undefined {
  const computerAllowance = Number(actions);
  const seconds = Number(minutes) * 60;
  const delegationLifetimeSeconds = Math.round(seconds);
  const responseOperators = enabled
    ? text.split(/\r?\n/).map((item) => item.trim()).filter(Boolean) : null;
  if (!Number.isInteger(computerAllowance) || computerAllowance < 1 || computerAllowance > 16 ||
      !Number.isFinite(seconds) || delegationLifetimeSeconds < 1 || delegationLifetimeSeconds > 3600 ||
      Math.abs(seconds - delegationLifetimeSeconds) > 1e-7 ||
      responseOperators !== null && (responseOperators.length > 32 ||
        responseOperators.some((item) => !/^[A-Za-z0-9_.:-]{1,255}$/.test(item)))) return undefined;
  return { computerAllowance, delegationLifetimeSeconds, responseOperators };
}

async function boundedRequest<T>(operation: (signal: AbortSignal) => Promise<T>, parent: AbortSignal, milliseconds: number): Promise<T> {
  const request = new AbortController();
  const abort = () => request.abort();
  const timeout = setTimeout(abort, milliseconds);
  parent.addEventListener("abort", abort, { once: true });
  if (parent.aborted) abort();
  let onAbort: (() => void) | undefined;
  try {
    request.signal.throwIfAborted();
    return await Promise.race([
      new Promise<never>((_, reject) => {
        onAbort = () => reject(new DOMException("Settings request ended.", "AbortError"));
        request.signal.addEventListener("abort", onAbort, { once: true });
      }),
      operation(request.signal),
    ]);
  } finally {
    clearTimeout(timeout);
    parent.removeEventListener("abort", abort);
    if (onAbort) request.signal.removeEventListener("abort", onAbort);
  }
}
