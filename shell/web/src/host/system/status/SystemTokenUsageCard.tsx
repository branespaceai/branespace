import { AreaChart, Button, Card, Icon, Tooltip, formatChartValue } from "@brane-uikit";
import { For, Show, createEffect, createMemo, createSignal, onCleanup } from "solid-js";
import type { NativeStatsOperations, TokenUsage, UsagePeriod } from "../../../contracts/statistics/tokenUsage";
import { UiLoadingIndicator } from "../../ui/UiPrimitives";

const PERIODS: readonly UsagePeriod[] = [7, 30, 90];

export function SystemTokenUsageCard(props: { operations?: NativeStatsOperations; refreshKey?: number; active?: boolean }) {
  const [period, setPeriod] = createSignal<UsagePeriod>(30);
  const [usage, setUsage] = createSignal<TokenUsage>();
  const [loading, setLoading] = createSignal(false);
  const [error, setError] = createSignal<string>();
  const [retry, setRetry] = createSignal(0);
  const dates = new Intl.DateTimeFormat(undefined, { month: "short", day: "numeric", timeZone: "UTC" });
  const samples = createMemo(() => (usage()?.daily ?? []).map((day) => ({
    x: Date.parse(`${day.date}T00:00:00Z`),
    label: dates.format(new Date(`${day.date}T00:00:00Z`)), value: day.totalTokens,
  })));

  createEffect(() => {
    if (props.active === false) return;
    const operations = props.operations, days = period();
    void props.refreshKey; retry();
    const controller = new AbortController();
    let active = true;
    setUsage(undefined); setError(undefined);
    setLoading(operations !== undefined);
    const timeout = window.setTimeout(() => {
      if (!active) return;
      active = false; controller.abort(); setLoading(false);
      setError("Token usage took too long to load. Try again.");
    }, 8_000);
    onCleanup(() => { active = false; controller.abort(); window.clearTimeout(timeout); });
    if (operations === undefined) { window.clearTimeout(timeout); return; }
    void operations.readTokenUsage(days, { signal: controller.signal }).then((result) => {
      if (active) setUsage(result);
    }, () => {
      if (active) setError("Token usage is unavailable. Check that Branespace is running and up to date, then try again.");
    }).finally(() => { window.clearTimeout(timeout); if (active) setLoading(false); });
  });

  return <Card title="Token usage" icon="spark" class="system-overview-card system-token-usage"
    action={<div class="system-token-usage__actions">
      <UsageInfo />
      <div class="br-chart-options" role="group" aria-label="Token usage period">
        <For each={PERIODS}>{(days) => <button type="button" aria-label={`Last ${days} days`}
          aria-pressed={period() === days} onClick={() => setPeriod(days)}>{days}d</button>}</For>
      </div>
    </div>}>
    <div class="system-token-usage__summary">
      <div><span class="br-caption">Recorded tokens</span>
        <strong class="system-token-usage__total">{usage()?.reportedCalls ? formatChartValue(usage()!.totalTokens) : "—"}</strong>
      </div>
      <Show when={usage()?.reportedCalls}>
        <div class="system-token-usage__split br-caption">
          <span>Input <strong>{formatChartValue(usage()!.inputTokens)}</strong></span>
          <span>Output <strong>{formatChartValue(usage()!.outputTokens)}</strong></span>
        </div>
      </Show>
      <span class="br-caption">Per day · UTC</span>
    </div>
    <Show when={loading()}><UiLoadingIndicator label="Loading token usage…" /></Show>
    <Show when={error()}>{(message) => <div class="system-note system-note--attention" role="alert">
      <p>{message()}</p><Button size="small" onClick={() => setRetry((value) => value + 1)}>Try again</Button>
    </div>}</Show>
    <Show when={!loading() && !error()}>
      <Show when={props.operations} fallback={<p class="br-chart-empty" role="status">Connect to Branespace to view token usage.</p>}>
        <Show when={usage()?.reportedCalls} fallback={<p class="br-chart-empty" role="status">
          No token usage recorded in this period. New calls from providers that support reporting will appear here.
        </p>}>
          <AreaChart label="Recorded tokens per day" data={samples()} formatValue={(value) => `${formatChartValue(value)} tokens`} />
        </Show>
      </Show>
    </Show>
    <Show when={usage()?.unreportedCalls}>{(count) => <p class="system-token-usage__coverage" role="status">
      <Icon name="info" />{count().toLocaleString()} model {count() === 1 ? "call has" : "calls have"} missing or incomplete usage. Recorded totals may be lower than actual consumption.
    </p>}</Show>
  </Card>;
}

function UsageInfo() {
  return <Tooltip openDelay={140} closeDelay={80} placement="bottom" gutter={8} flip slide>
    <Tooltip.Trigger class="br-icon-button" data-size="small" data-variant="quiet" type="button" aria-label="About token usage"><Icon name="info" /></Tooltip.Trigger>
    <Tooltip.Portal><Tooltip.Content class="br-tooltip br-chart-tooltip" data-kb-top-layer="">
      Input and output tokens reported by inference and embedding providers in this workspace, grouped by UTC day. Cached and reasoning tokens are included when counted by the provider. Reporting is optional; earlier or unreported usage cannot be reconstructed. These are usage counts, not billing totals.
    </Tooltip.Content></Tooltip.Portal>
  </Tooltip>;
}
