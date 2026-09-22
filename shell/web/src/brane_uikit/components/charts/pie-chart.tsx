import { createMemo, createSignal, createUniqueId, For, onCleanup, Show } from "solid-js";
import { Tooltip } from "@kobalte/core/tooltip";
import { ChartTip } from "./chart-tip";
import { buildPie, PIE_SIZE, type PieSlice } from "./geometry";
import { formatChartPercent, formatChartValue } from "./types";
import type { ChartValueFormatter, PieDatum } from "./types";

export interface PieChartProps {
  label: string;
  data: readonly PieDatum[];
  variant?: "pie" | "donut";
  totalLabel?: string;
  formatValue?: ChartValueFormatter;
  class?: string;
}

export function PieChart(props: PieChartProps) {
  const uid = `br-pie-${createUniqueId()}`;
  const model = createMemo(() => buildPie(props.data, props.variant ?? "donut"));
  const [hovered, setHovered] = createSignal<string>();
  const [legendActive, setLegendActive] = createSignal<string>();
  const active = () => hovered() ?? legendActive();
  const refs = new Map<string, HTMLButtonElement>();
  const format = (value: number) => (props.formatValue ?? formatChartValue)(value);
  const activeSlice = createMemo(() => model().slices.find((slice) => slice.id === active()));
  const hoveredSlice = createMemo(() => model().slices.find((slice) => slice.id === hovered()));
  // Keep the last payload during the tooltip's short exit transition.
  const tipSlice = createMemo<PieSlice | undefined>((previous) => hoveredSlice() ?? previous);

  return <figure class={`br-chart br-pie ${props.class ?? ""}`} aria-label={props.label}>
    <Show when={model().state !== "invalid"}
      fallback={<div class="br-chart-empty" role="status">{model().message}</div>}>
      <Tooltip open={Boolean(hoveredSlice())} onOpenChange={(open) => { if (!open) setHovered(undefined); }}
        openDelay={140} closeDelay={80} placement="top" gutter={6} flip slide>
      <Tooltip.Trigger as="div" aria-hidden="true" class="br-pie__visual"
        data-empty={model().state === "empty" ? "" : undefined}>
        {/* Exact category values are exposed in the HTML legend, not only by color. */}
        <svg viewBox={`0 0 ${PIE_SIZE} ${PIE_SIZE}`} class="br-pie__svg" aria-hidden="true">
          <defs><For each={model().slices}>{(slice, index) =>
            <linearGradient id={`${uid}-${index()}`} x1="0" y1="0" x2=".8" y2="1" data-chart-tone={slice.tone}>
              <stop offset="0%" class="br-pie__stop-start" />
              <stop offset="100%" class="br-pie__stop-end" />
            </linearGradient>
          }</For></defs>
          <circle cx="90" cy="90" r="76" class="br-pie__track" />
          <For each={model().slices}>{(slice, index) =>
            <path d={slice.path} fill={`url(#${uid}-${index()})`} fill-rule="evenodd"
              class="br-pie__slice" data-chart-tone={slice.tone}
              data-active={active() === slice.id ? "" : undefined}
              data-muted={activeSlice() && active() !== slice.id ? "" : undefined}
              onPointerEnter={() => setHovered(slice.id)}
              onClick={() => refs.get(slice.id)?.focus({ preventScroll: true })} />
          }</For>
        </svg>
        <Show when={(props.variant ?? "donut") === "donut"}>
          <div class="br-pie__center" aria-hidden="true">
            <strong>{format(model().total)}</strong><span>{props.totalLabel ?? "total"}</span>
          </div>
        </Show>
      </Tooltip.Trigger>
      <Tooltip.Portal>
        <Tooltip.Content class="br-tooltip br-chart-tooltip" data-kb-top-layer="">
          <Show when={tipSlice()}>{(slice) => <>
            <span class="br-chart-tooltip__label">{slice().label}</span>
            <strong>{format(slice().value)}</strong>
            <span class="br-chart-tooltip__detail">{formatChartPercent(slice().fraction)}</span>
          </>}</Show>
        </Tooltip.Content>
      </Tooltip.Portal>
      </Tooltip>
      <figcaption class="br-pie__caption">
        <span class="br-sr-only">{props.label}: {format(model().total)} {props.totalLabel ?? "total"}.</span>
        <Show when={model().state === "empty"}><span class="br-chart-empty-note">{model().message}</span></Show>
        <ul class="br-pie__legend"><For each={model().slices}>{(slice) => {
          let button: HTMLButtonElement | undefined;
          onCleanup(() => { if (refs.get(slice.id) === button) refs.delete(slice.id); });
          return <li>
            <ChartTip class="br-pie__legend-row" data-chart-tone={slice.tone}
              data-active={active() === slice.id ? "" : undefined}
              label={slice.label} value={format(slice.value)} detail={formatChartPercent(slice.fraction)}
              ref={(el) => { button = el; refs.set(slice.id, el); }}
              onOpenChange={(open) => { if (open) setLegendActive(slice.id); else if (legendActive() === slice.id) setLegendActive(undefined); }}>
              <span class="br-chart-swatch" aria-hidden="true" />
              <span class="br-pie__legend-name">{slice.label}</span>
              <strong>{format(slice.value)}</strong>
              <span class="br-pie__percent">{formatChartPercent(slice.fraction)}</span>
            </ChartTip>
          </li>;
        }}</For></ul>
      </figcaption>
    </Show>
  </figure>;
}
