import { Button, Icon } from "@brane-uikit";
import { Show, type JSX } from "solid-js";
import { Portal } from "solid-js/web";
import { UiTooltip } from "../../ui/UiPrimitives";

export interface ModuleActionTargets {
  header?: HTMLElement;
  footer?: HTMLElement;
  active?: boolean;
}

/** Keep form ownership local while presenting actions in the shared dialog chrome. */
export function ModuleFormActions(props: ModuleActionTargets & {
  formId: string;
  busy: boolean;
  saving: boolean;
  saveDisabled?: boolean;
  saveLabel: string;
  refreshLabel: string;
  onRefresh(): void;
}) {
  return <Show when={props.active !== false}>
    <ActionSlot mount={props.header}>
      <UiTooltip label={props.refreshLabel} material="glass">{descriptionId =>
        <Button variant="quiet" class="br-icon-button" aria-label={props.refreshLabel}
          aria-describedby={descriptionId} aria-busy={props.busy && !props.saving}
          disabled={props.busy} onClick={props.onRefresh}>
          <Show when={props.busy && !props.saving} fallback={<Icon name="reset" />}>
            <span class="ui-async-button__spinner" aria-hidden="true" />
          </Show>
        </Button>
      }</UiTooltip>
    </ActionSlot>
    <ActionSlot mount={props.footer}>
      <div class="module-settings__actions">
        <Button variant="primary" type="submit" form={props.formId}
          disabled={props.busy || props.saveDisabled} aria-busy={props.saving}>
          <Show when={props.saving}><span class="ui-async-button__spinner" aria-hidden="true" /></Show>
          {props.saveLabel}
        </Button>
      </div>
    </ActionSlot>
  </Show>;
}

function ActionSlot(props: { mount?: HTMLElement; children: JSX.Element }) {
  return <Show when={props.mount} fallback={props.children}>{target =>
    <Portal mount={target()}>{props.children}</Portal>
  }</Show>;
}
