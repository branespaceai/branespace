import { splitProps, Show } from "solid-js";
import type { JSX } from "solid-js";
import { Tooltip } from "@kobalte/core/tooltip";

type ChartTipProps = Omit<JSX.ButtonHTMLAttributes<HTMLButtonElement>, "value"> & {
  label: string;
  value: string;
  detail?: string;
  open?: boolean;
  onOpenChange?: (open: boolean) => void;
};

/** HTML triggers keep tooltips and focus out of SVG's namespace/polymorphism. */
export function ChartTip(props: ChartTipProps) {
  const [local, button] = splitProps(props, ["label", "value", "detail", "open", "onOpenChange", "children"]);
  return <Tooltip open={local.open} onOpenChange={local.onOpenChange}
    openDelay={140} closeDelay={80} placement="top" gutter={8} flip slide>
    <Tooltip.Trigger {...button} type="button"
      aria-label={`${local.label}: ${local.value}${local.detail ? `, ${local.detail}` : ""}`}>
      {local.children}
    </Tooltip.Trigger>
    <Tooltip.Portal>
      {/* Keep the portaled tooltip in Kobalte's modal accessibility scope. */}
      <Tooltip.Content class="br-tooltip br-chart-tooltip" data-kb-top-layer="">
        <span class="br-chart-tooltip__label">{local.label}</span>
        <strong>{local.value}</strong>
        <Show when={local.detail}><span class="br-chart-tooltip__detail">{local.detail}</span></Show>
      </Tooltip.Content>
    </Tooltip.Portal>
  </Tooltip>;
}
