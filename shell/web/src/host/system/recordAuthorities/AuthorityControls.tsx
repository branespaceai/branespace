import { Badge, Button, Icon, type IconName } from "@brane-uikit";
import { Show } from "solid-js";
import type { DomainRecordAuthorityMode } from "../../../contracts/records/domainRecordAuthorities";
import { UiTooltip } from "../../ui/UiPrimitives";

export function AuthorityIconAction(props: {
  label: string; tooltip?: string; icon: IconName; primary?: boolean;
  disabled?: boolean; busy?: boolean; onClick?: () => void;
}) {
  return <UiTooltip material="glass" label={props.tooltip ?? props.label}>{id =>
    <Button class="br-icon-button domain-authority-icon-action" variant={props.primary ? "primary" : "quiet"}
      size="small" aria-label={props.label} aria-describedby={id} aria-busy={props.busy}
      disabled={props.disabled} onClick={props.onClick}>
      <Show when={props.busy} fallback={<Icon name={props.icon} />}>
        <span class="ui-async-button__spinner" aria-hidden="true" />
      </Show>
    </Button>
  }</UiTooltip>;
}

export function AuthorityReadiness(props: { mode: DomainRecordAuthorityMode | undefined }) {
  return <Badge class="br-badge" data-tone={props.mode?.ready ? "success" : "warning"}>
    {props.mode?.ready ? "Ready" : props.mode ? "Setup needed" : "Unavailable"}
  </Badge>;
}
