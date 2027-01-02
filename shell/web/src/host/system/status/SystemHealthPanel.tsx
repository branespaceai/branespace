import { Badge, Button, Icon } from "@brane-uikit";
import { For, Show, createEffect, createSignal, onCleanup } from "solid-js";

import { fetchKernelStatus } from "../../../bridge/operational/statusClient";
import type { KernelStatus, StatusState } from "../../../contracts/operational/status";
import type { PluginInventory } from "../../../contracts/plugins/pluginSystem";
import { UiAlert, UiKeyValueTable, UiLoadingIndicator, UiRefreshIcon, UiTooltip } from "../../ui/UiPrimitives";

const HEALTH_QUERY_DEADLINE_MS = 5_000;

type HealthViewState = "loading" | "healthy" | "degraded" | "unavailable";

export function SystemHealthPanel(props: {
  readonly active?: boolean;
  readonly refreshKey?: number;
  readonly inventory?: PluginInventory;
  readonly inventoryLoading?: boolean;
  readonly onRefresh?: () => void;
  readonly operationalIssueCount?: number;
  readonly operationalStatusUnavailable?: boolean;
  readonly onOpenOperationalStatus?: () => void;
  readonly onOpenPlugins?: (pluginId?: string) => void;
}) {
  const [snapshot, setSnapshot] = createSignal<KernelStatus>();
  const [state, setState] = createSignal<HealthViewState>("loading");
  let controller: AbortController | undefined;
  let sequence = 0;
  let disposed = false;

  createEffect(() => {
    const active = props.active !== false;
    void props.refreshKey;
    if (active) void refresh();
    else {
      sequence += 1;
      controller?.abort();
      controller = undefined;
    }
  });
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
  const activationBlocked = () => snapshot()?.checks.some(
    (check) => check.name === "activation preflight" && check.state !== "pass",
  );
  const blockedPlugins = () => props.inventory?.entries.filter(
    (plugin) => plugin.enabled === true && plugin.preflightState === "blocked",
  ) ?? [];
  const operationalCaption = () => {
    if (props.operationalStatusUnavailable) return "Operational status (unavailable)";
    const count = props.operationalIssueCount;
    return count === undefined ? "Operational status"
      : `Operational status (${count} ${count === 1 ? "issue" : "issues"})`;
  };

  return (
    <section
      class="system-health"
      aria-labelledby="system-node-health-title"
      aria-busy={state() === "loading"}
      data-node-health-state={state()}
    >
      <header>
        <div class="system-health__heading">
          <h3 id="system-node-health-title">Node health</h3>
          <UiTooltip material="glass" label="Health checks your local installation, database, and plugin setup. Operational status tracks unresolved failures observed while running operations. Normal law does not mean every installation check has passed.">
            {(id) => <Button variant="quiet" class="br-icon-button" aria-label="About node health"
              aria-describedby={id}><Icon name="info" /></Button>}
          </UiTooltip>
        </div>
        <div class="system-health__actions">
          <Show when={props.onOpenOperationalStatus}>
            <Button variant="secondary" onClick={() => props.onOpenOperationalStatus?.()}>
              {operationalCaption()}
            </Button>
          </Show>
          <UiTooltip label="Refresh node health">
            {(id) => (
              <Button variant="quiet"
                class="br-icon-button system-icon-action"
                type="button"
                aria-label="Refresh node health"
                aria-describedby={id}
                disabled={state() === "loading" || props.inventoryLoading}
                onClick={() => props.onRefresh ? props.onRefresh() : void refresh()}
              >
                <UiRefreshIcon />
              </Button>
            )}
          </UiTooltip>
        </div>
      </header>

      <Show
        when={state() === "loading"}
        fallback={
          <Show when={state() === "healthy"} fallback={
            <UiAlert severity="warning" role="status" class="system-health__notice"
              title={state() === "degraded" ? "Installation checks need attention" : "Node health is temporarily unavailable"}
              actions={<>
                <Show when={activationBlocked() && !props.inventoryLoading && blockedPlugins().length === 0 && props.onOpenPlugins}>
                  <Button variant="secondary" onClick={() => props.onOpenPlugins?.()}>Open Plugins Manager</Button>
                </Show>
              </>}>
              <Show when={state() === "degraded"} fallback={
                <p>Branespace could not read the current health checks. Try refreshing when the connection is available.</p>
              }>
                <p>{healthSummary(state(), counts())}</p>
                <Show when={activationBlocked()}>
                  <Show when={!props.inventoryLoading} fallback={<p>Reading plugin diagnostics…</p>}>
                    <Show when={blockedPlugins().length > 0} fallback={
                      <p>{props.inventory
                        ? "The latest plugin inventory does not identify a blocked plugin. Refresh node health to recheck the installation."
                        : "Plugin diagnostics are unavailable. Refresh node health or inspect Plugins Manager for details."}</p>
                    }>
                      <ul class="system-health__plugins" aria-label="Plugins blocking activation">
                        <For each={blockedPlugins()}>{(plugin) => (
                          <li>
                            <strong>{plugin.name}</strong>
                            <code>{plugin.pluginId}</code>
                            <Show when={plugin.sourceOnly} fallback={
                              <For each={[...new Set(plugin.preflightBlockers.map((blocker) => blocker.code))]}>
                                {(code) => <p>{preflightGuidance(code)}</p>}
                              </For>
                            }><p>This source supplies shared contract definitions and needs no activation. Disable it in Plugins Manager to clear the unnecessary activation check.</p></Show>
                            <Show when={props.onOpenPlugins}>
                              <Button variant="secondary" aria-label={`Open ${plugin.name} in Plugins Manager`}
                                onClick={() => props.onOpenPlugins?.(plugin.pluginId)}>Open in Plugins Manager</Button>
                            </Show>
                          </li>
                        )}</For>
                      </ul>
                    </Show>
                  </Show>
                </Show>
              </Show>
            </UiAlert>
          }>
            <p class="system-health__summary" role="status" aria-live="polite">
              {healthSummary(state(), counts())}
            </p>
          </Show>
        }
      >
        <UiLoadingIndicator
          class="system-health__summary"
          label="Reading current node health from Core…"
        />
      </Show>

      <Show when={snapshot()}>
        {(current) => (
          <UiKeyValueTable compact label="Node health checks" class="system-health__table">
            <For each={current().checks}>
              {(check) => (
                <tr data-state={check.state}>
                  <th scope="row">{check.name[0].toUpperCase() + check.name.slice(1)}</th>
                  <td>
                    <Show when={check.state === "fail"} fallback={
                      <span class="system-health__status" data-state={check.state}>{statusLabel(check.state)}</span>
                    }>
                      <Badge class="br-badge system-health__status" data-state="fail" data-tone="danger">Fail</Badge>
                    </Show>
                  </td>
                </tr>
              )}
            </For>
          </UiKeyValueTable>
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
  return [
    counts.fail > 0 ? `${counts.fail} ${counts.fail === 1 ? "check failed" : "checks failed"}` : undefined,
    counts.warn > 0 ? `${counts.warn} ${counts.warn === 1 ? "check has a warning" : "checks have warnings"}` : undefined,
  ].filter(Boolean).join("; ") + ".";
}

function statusLabel(state: StatusState): string {
  if (state === "pass") return "Pass";
  if (state === "warn") return "Warning";
  return "Fail";
}

function preflightGuidance(code: string): string {
  switch (code) {
    case "source_manifest_missing":
      return "Source files are missing. Restore this plugin to a configured plugin source, or disable it in Plugins Manager if you no longer need it.";
    case "source_manifest_conflict":
      return "Multiple sources provide this plugin. Open the plugin in Plugins Manager for details. Leave bundled and Registry files in place.";
    case "activation_manifest_invalid":
      return "The plugin manifest is invalid. Restore a valid plugin release, or disable this plugin.";
    case "manifest_path_mismatch":
      return "The plugin source has moved. Restore its registered source location.";
    case "manifest_version_mismatch":
      return "The source version differs from the installed version. Install the matching release before activating it.";
    case "required_capability_unavailable":
      return "A required capability is unavailable. Open plugin details to identify the missing dependency, then restore or enable its provider.";
    case "activation_migration_missing":
      return "A migration file required by this plugin is missing. Restore the complete installed release.";
    default:
      return "Activation is blocked. Open plugin details to review the reported blocker.";
  }
}

export { HEALTH_QUERY_DEADLINE_MS };
