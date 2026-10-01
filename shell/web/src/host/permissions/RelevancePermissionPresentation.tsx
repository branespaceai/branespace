import { Badge, Button, Icon, type IconName } from "@brane-uikit";
import { Show } from "solid-js";
import type { RelevanceAuthorizationRoute, RelevanceMaintenanceAuthorizationRoute } from "../../contracts/relevance/relevanceAuthorizations";
import { UiTooltip } from "../ui/UiPrimitives";

export type PermissionKind = "query" | "maintenance";
export type PermissionRoute =
  | { kind: "query"; route: RelevanceAuthorizationRoute }
  | { kind: "maintenance"; route: RelevanceMaintenanceAuthorizationRoute };
export interface PermissionSelection { kind: PermissionKind; sourcePluginId: string }

export function PermissionIconAction(props: {
  label: string; tooltip?: string; icon: IconName; primary?: boolean;
  disabled?: boolean; busy?: boolean; onClick?: () => void;
}) {
  return <UiTooltip material="glass" label={props.tooltip ?? props.label}>{id =>
    <Button class="br-icon-button relevance-permission-icon" variant={props.primary ? "primary" : "quiet"}
      size="small" aria-label={props.label} aria-describedby={id} aria-busy={props.busy}
      disabled={props.disabled} onClick={props.onClick}>
      <Show when={props.busy} fallback={<Icon name={props.icon} />}><span class="ui-async-button__spinner" aria-hidden="true" /></Show>
    </Button>
  }</UiTooltip>;
}

export function PermissionState(props: { state: RelevanceAuthorizationRoute["state"]; embeddingNeeded?: boolean; settingsReviewNeeded?: boolean }) {
  return <Badge class="br-badge relevance-permission-state" data-state={props.state}
    data-tone={props.state === "authorized" ? "success" : props.state === "permission_needed" || props.embeddingNeeded || props.settingsReviewNeeded ? "warning" : undefined}>
    {props.settingsReviewNeeded ? "Settings review needed" : props.embeddingNeeded ? "Model permission needed" : permissionStateLabel(props.state)}
  </Badge>;
}

export function permissionStateLabel(state: RelevanceAuthorizationRoute["state"]): string {
  switch (state) {
    case "authorized": return "Authorized";
    case "permission_needed": return "Permission needed";
    case "not_participating": return "Not participating";
    case "not_declared": return "Not declared";
    case "unavailable": return "Unavailable";
  }
}

export function egressLabel(value: string | undefined): string {
  switch (value) {
    case "local_process": return "This device";
    case "user_owned_remote": return "Your remote service";
    case "external_provider": return "External provider";
    case undefined: return "Not available";
    default: return value.replaceAll("_", " ");
  }
}

export function permissionKindLabel(kind: PermissionKind): string {
  return kind === "query" ? "Conversation relevance" : "Semantic indexing";
}

export function PermissionSharing(props: { selection: PermissionRoute }) {
  return <span class="relevance-permission-sharing">
    <Show when={props.selection.kind === "query" ? props.selection.route : undefined}>{route =>
      <Show when={route().disclosureClass} fallback="—">
        {route().disclosureClass === "query_content" ? "Conversation content" : "Query vector"} · {egressLabel(route().dataEgressClass)}
      </Show>
    }</Show>
    <Show when={props.selection.kind === "maintenance" ? props.selection.route : undefined}>{route =>
      <Show when={route().destinationId} fallback={route().embeddingPermission ? `Embeddings: ${egressLabel(route().embeddingPermission?.dataEgressClass)}` : "—"}>
        <span>Index: {egressLabel(route().dataEgressClass)}</span>
        <span>Embeddings: {egressLabel(route().embeddingDataEgressClass)}</span>
      </Show>
    }</Show>
  </span>;
}
