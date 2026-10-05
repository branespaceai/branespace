import { Slider } from "@brane-uikit";
import { createSignal } from "solid-js";
import { render } from "solid-js/web";

export const DEFAULT_COSINE_THRESHOLD = 0.64;

/** Mount the local display filter without changing retrieval or saved settings. */
export function mountCosineThreshold(
  root: HTMLElement,
  onChange: (minimum: number) => void,
  controlsId?: string,
): () => void {
  const [minimum, setMinimum] = createSignal(DEFAULT_COSINE_THRESHOLD);
  const tooltip = () => `Minimum relevance: ≥ ${minimum().toFixed(2)}`;
  return render(() => (
    <Slider class="br-slider spatial-threshold" orientation="vertical" data-ui-tooltip={tooltip()}
      defaultValue={[DEFAULT_COSINE_THRESHOLD]} minValue={-1} maxValue={1} step={0.01}
      getValueLabel={({ values }) => `≥ ${values[0]!.toFixed(2)}`}
      onChange={(values) => {
        const value = Math.round(values[0]! * 100) / 100;
        setMinimum(value);
        onChange(value);
      }}>
      <div class="spatial-threshold__heading br-sr-only">
        <Slider.Label>Minimum relevance</Slider.Label>
        <Slider.ValueLabel class="spatial-threshold__value" />
      </div>
      <Slider.Track class="br-slider__track">
        <Slider.Fill class="br-slider__fill" />
        <Slider.Thumb class="br-slider__thumb" aria-controls={controlsId} data-ui-tooltip={tooltip()}>
          <Slider.Input />
        </Slider.Thumb>
      </Slider.Track>
    </Slider>
  ), root);
}
