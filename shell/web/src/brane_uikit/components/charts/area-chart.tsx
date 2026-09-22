import { createMemo, createSignal, createUniqueId, For, onCleanup, Show } from "solid-js";
import { ChartTip } from "./chart-tip";
import { AREA_BOTTOM, AREA_HEIGHT, AREA_TOP, AREA_WIDTH, buildArea, sampleBand } from "./geometry";
import { formatChartValue } from "./types";
import type { AreaDatum, ChartTone, ChartValueFormatter } from "./types";

export interface AreaChartProps {
  label: string;
  data: readonly AreaDatum[];
  formatValue?: ChartValueFormatter;
  tone?: ChartTone;
  /** The table is available by default, including on devices without hover. */
  showTable?: boolean;
  class?: string;
}

export function AreaChart(props: AreaChartProps) {
  const uid = `br-area-${createUniqueId()}`;
  const model = createMemo(() => buildArea(props.data));
  const [active, setActive] = createSignal<number>();
  const [selected, setSelected] = createSignal<number>();
  const [tabStop, setTabStop] = createSignal(0);
  const refs = new Map<number, HTMLButtonElement>();
  const selectedIndex = () => Math.max(0, Math.min(selected() ?? model().points.length - 1, model().points.length - 1));
  const current = createMemo(() => model().points[selectedIndex()]);
  const inspected = createMemo(() => active() === undefined ? undefined : model().points[active()!]);
  const format = (value: number) => (props.formatValue ?? formatChartValue)(value);
  function inspect(index: number) { setSelected(index); setActive(index); }
  function navigate(event: KeyboardEvent, index: number) {
    const last = model().points.length - 1;
    const next = event.key === "ArrowRight" ? Math.min(last, index + 1)
      : event.key === "ArrowLeft" ? Math.max(0, index - 1)
      : event.key === "Home" ? 0 : event.key === "End" ? last : undefined;
    if (next !== undefined) { event.preventDefault(); setTabStop(next); refs.get(model().points[next].x)?.focus({ preventScroll: true }); }
  }
  return <figure class={`br-chart br-area ${props.class ?? ""}`} aria-label={props.label}
    data-chart-tone={props.tone ?? 1}>
    <Show when={model().state === "ready"}
      fallback={<div class="br-chart-empty" role="status">{model().message}</div>}>
      <p id={`${uid}-help`} class="br-sr-only">Use Left and Right arrows to inspect samples, Home and End to jump. {props.showTable !== false ? "Values are also available in the data table." : "The inspected value is shown below the plot."}</p>
      <div class="br-area__frame">
        <div class="br-area__scale" aria-hidden="true">
          <span>{format(model().ceiling)}</span><span>{format(model().ceiling / 2)}</span><span>{format(0)}</span>
        </div>
        <div class="br-area__plot">
          <svg viewBox={`0 0 ${AREA_WIDTH} ${AREA_HEIGHT}`} preserveAspectRatio="none"
            class="br-area__svg" aria-hidden="true">
            <defs><linearGradient id={`${uid}-fill`} x1="0" x2="0" y1="0" y2="1">
              <stop offset="0%" class="br-area__stop-start" />
              <stop offset="100%" class="br-area__stop-end" />
            </linearGradient></defs>
            <For each={[AREA_TOP, (AREA_TOP + AREA_BOTTOM) / 2, AREA_BOTTOM]}>{(y) =>
              <line x1="0" x2={AREA_WIDTH} y1={y} y2={y} class="br-area__grid" vector-effect="non-scaling-stroke" />
            }</For>
            <path d={model().area} fill={`url(#${uid}-fill)`} class="br-area__fill" />
            <path d={model().line} class="br-area__line" vector-effect="non-scaling-stroke" />
          </svg>
          <Show when={model().points.length === 1 || !inspected()}>
            <span class="br-area__dot br-area__dot--latest" aria-hidden="true"
              style={{ left: `${model().points[model().points.length - 1].px / AREA_WIDTH * 100}%`, top: `${model().points[model().points.length - 1].py / AREA_HEIGHT * 100}%` }} />
          </Show>
          <Show when={inspected()}>{(point) => <>
            <span class="br-area__guide" aria-hidden="true" style={{ left: `${point().px / AREA_WIDTH * 100}%` }} />
            <span class="br-area__dot" aria-hidden="true" style={{ left: `${point().px / AREA_WIDTH * 100}%`, top: `${point().py / AREA_HEIGHT * 100}%` }} />
          </>}</Show>
          <div class="br-area__hit-layer" role="group" aria-label={`${props.label}, sample inspection`} aria-describedby={`${uid}-help`}>
            <For each={model().points}>{(point, index) => {
              let button: HTMLButtonElement | undefined;
              onCleanup(() => { if (refs.get(point.x) === button) refs.delete(point.x); });
              return <ChartTip class="br-area__hit" label={point.label} value={format(point.value)}
                ref={(el) => { button = el; refs.set(point.x, el); }}
                style={{ left: `${sampleBand(model().points, index()).left}%`, width: `${sampleBand(model().points, index()).width}%` }}
                tabIndex={index() === Math.min(tabStop(), model().points.length - 1) ? 0 : -1}
                onPointerEnter={() => inspect(index())}
                onFocus={() => { setTabStop(index()); inspect(index()); }}
                onClick={() => inspect(index())}
                onKeyDown={(event) => navigate(event, index())}
                onOpenChange={(open) => { if (open) inspect(index()); else if (active() === index()) setActive(undefined); }}>
                <span class="br-sr-only">{point.label}: {format(point.value)}</span>
              </ChartTip>;
            }}</For>
          </div>
        </div>
      </div>
      <div class="br-area__axis" aria-hidden="true">
        <span>{model().points[0].label}</span>
        <span>{model().points.length} {model().points.length === 1 ? "sample" : "samples"}</span>
        <span>{model().points.length > 1 ? model().points[model().points.length - 1].label : ""}</span>
      </div>
      <figcaption class="br-area__readout">
        <span class="br-chart-swatch" aria-hidden="true" />
        <Show when={current()}>{(point) => <><span>{point().label}</span><strong>{format(point().value)}</strong></>}</Show>
        <span class="br-area__hint">Hover or tap to inspect</span>
      </figcaption>
      <Show when={props.showTable !== false}>
        <details class="br-chart-data">
          <summary>View data<span aria-hidden="true">+</span></summary>
          <table><caption class="br-sr-only">{props.label}</caption>
            <thead><tr><th scope="col">Sample</th><th scope="col">Value</th></tr></thead>
            <tbody><For each={props.data}>{(point) =>
              <tr><th scope="row">{point.label}</th><td>{format(point.value)}</td></tr>
            }</For></tbody>
          </table>
        </details>
      </Show>
    </Show>
  </figure>;
}
