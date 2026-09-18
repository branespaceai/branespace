import { For, Show, createSignal, onCleanup, onMount } from "solid-js";

import { fetchKernelStatus } from "../../../bridge/operational/statusClient";
import type { KernelStatus, StatusState } from "../../../contracts/operational/status";
import { UiLoadingIndicator } from "../../ui/UiPrimitives";

const HEALTH_QUERY_DEADLINE_MS = 5_000;

type HealthViewState = "loading" | "healthy" | "degraded" | "unavailable";

export function SystemHealthPanel() {
  const [snapshot, setSnapshot] = createSignal<KernelStatus>();
  const [state, setState] = createSignal<HealthViewState>("loading");
  let controller: AbortController | undefined;
  let sequence = 0;
  let disposed = false;

  onMount(() => void refresh());
  onCleanup(() => {
    disposed = true;
    sequence += 1;
    controller?.abort();
    controller = undefined;
  });

  async function refresh(): Promise<void> {
    const currentSequence = sequence + 1;
    sequence = currentSequence;
    controller?.abort();
    const currentController = new AbortController();
    controller = currentController;
    const timeout = window.setTimeout(
      () => currentController.abort(),
      HEALTH_QUERY_DEADLINE_MS,
    );
    setState("loading");
    try {
      const current = await fetchKernelStatus(undefined, {
        signal: currentController.signal,
      });
      if (disposed || sequence !== currentSequence) return;
      setSnapshot(current);
      setState(current.healthy ? "healthy" : "degraded");
    } catch {
      if (disposed || sequence !== currentSequence) return;
      setSnapshot(undefined);
      setState("unavailable");
    } finally {
      window.clearTimeout(timeout);
      if (controller === currentController) controller = undefined;
    }
  }

  const counts = () => statusCounts(snapshot());

  return (
    <section
      class="system-health"
      aria-labelledby="system-node-health-title"
      aria-busy={state() === "loading"}
      data-node-health-state={state()}
    >
      <header>
        <div>
          <p class="system-chart__eyebrow">Live Core projection</p>
          <h3 id="system-node-health-title">Node health</h3>
        </div>
        <button
          class="system-icon-action"
          type="button"
          aria-label="Refresh node health"
          disabled={state() === "loading"}
          onClick={() => void refresh()}
        >
          <RefreshIcon />
        </button>
      </header>

      <Show
        when={state() === "loading"}
        fallback={
          <p class="system-health__summary" role="status" aria-live="polite">
            {healthSummary(state(), counts())}
          </p>
        }
      >
        <UiLoadingIndicator
          class="system-health__summary"
          label="Reading current node health from Core…"
        />
      </Show>

      <Show when={snapshot()}>
        {(current) => (
          <div
            class="system-inventory__scroll system-health__scroll"
            aria-label="Node health checks"
            tabIndex={0}
          >
            <table class="system-inventory__table system-health__table">
              <caption class="system-visually-hidden">
                Current Core health checks
              </caption>
              <thead>
                <tr>
                  <th scope="col">Check</th>
                  <th class="system-health__status-heading" scope="col">
                    Status
                  </th>
                </tr>
              </thead>
              <tbody>
                <For each={current().checks}>
                  {(check) => (
                    <tr data-state={check.state}>
                      <th scope="row">{check.name}</th>
                      <td>
                        <strong
                          class="system-health__status"
                          data-state={check.state}
                        >
                          {statusLabel(check.state)}
                        </strong>
                      </td>
                    </tr>
                  )}
                </For>
              </tbody>
            </table>
          </div>
        )}
      </Show>
    </section>
  );
}

interface HealthCounts {
  readonly total: number;
  readonly pass: number;
  readonly warn: number;
  readonly fail: number;
}

function statusCounts(snapshot: KernelStatus | undefined): HealthCounts {
  const checks = snapshot?.checks ?? [];
  return {
    total: checks.length,
    pass: checks.filter((check) => check.state === "pass").length,
    warn: checks.filter((check) => check.state === "warn").length,
    fail: checks.filter((check) => check.state === "fail").length,
  };
}

function healthSummary(state: HealthViewState, counts: HealthCounts): string {
  if (state === "loading") return "Reading current node health from Core.";
  if (state === "unavailable") return "Node health is temporarily unavailable.";
  if (state === "healthy") {
    return `Healthy · ${counts.pass} of ${counts.total} checks pass.`;
  }
  return `Degraded · ${counts.fail} failed and ${counts.warn} warning checks.`;
}

function statusLabel(state: StatusState): string {
  if (state === "pass") return "Pass";
  if (state === "warn") return "Warning";
  return "Fail";
}

function RefreshIcon() {
  return (
    <svg viewBox="0 0 20 20" aria-hidden="true">
      <path d="M15.4 6.1A6.2 6.2 0 1 0 16 12" />
      <path d="M15.4 2.8v3.8h-3.8" />
    </svg>
  );
}

export { HEALTH_QUERY_DEADLINE_MS };
