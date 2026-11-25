import { Button, DialogWindow, Icon } from "@brane-uikit";
import { Show, type JSX } from "solid-js";
import { UiTooltip } from "./UiPrimitives";

interface SystemAgendaDialogProps {
  readonly title: string;
  readonly titleInfo?: string;
  readonly description: string;
  readonly closeLabel: string;
  readonly closeDisabled?: boolean;
  readonly onClose: () => void;
  readonly children: JSX.Element;
  readonly headerActions?: JSX.Element;
  readonly footer?: JSX.Element;
  readonly wizard?: boolean;
  readonly size?: "default" | "small" | "medium";
}

export function SystemAgendaDialog(props: SystemAgendaDialogProps) {
  return <DialogWindow class="system-agenda-dialog-layer" title={props.title}
    description={props.description} closeLabel={props.closeLabel}
    closeDisabled={props.closeDisabled} dismissOnOutside={!props.wizard}
    size={props.size === "default" ? "large" : props.size ?? "large"} fill={props.wizard} onClose={props.onClose}
    headerActions={props.headerActions} footer={props.footer}
    titleAccessory={<Show when={props.titleInfo}>{info =>
      <UiTooltip material="glass" label={info()}>{id =>
        <Button variant="quiet" class="br-icon-button" aria-label={`${props.title} information`}
          aria-describedby={id}><Icon name="info" /></Button>
      }</UiTooltip>
    }</Show>}>
    {props.children}
  </DialogWindow>;
}
