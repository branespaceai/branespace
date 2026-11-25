import { Badge, Icon } from "@brane-uikit";
import { Show, createMemo, createUniqueId, type JSX } from "solid-js";
import type { OAuthAuthorizationStatus } from "../../../contracts/connections/oauthConnections";
import { UiAsyncButton, UiTooltip } from "../../ui/UiPrimitives";
import { ConnectionDisclosure } from "./ConnectionControls";

interface AccountHeaderProps {
  status?: OAuthAuthorizationStatus;
  nowEpochMs: number;
  loading: boolean;
  busy: boolean;
  changeUnconfirmed: boolean;
  reauthorizationRequired?: boolean;
  savedClientNeedsSignIn: boolean;
  onRefresh?: () => Promise<void>;
  nextStep?: JSX.Element;
}

function accountStatus(props: AccountHeaderProps) {
  const current = props.status;
  if (!current) return props.loading
    ? { label: "Reading sign-in status…", tone: "neutral" }
    : { label: "Sign-in status unavailable", tone: "warning" };
  if (current.disconnectPending) return { label: "Disconnecting · local cleanup pending", tone: "warning" };
  if (props.savedClientNeedsSignIn) return { label: "Client setup saved · sign-in required", tone: "warning" };
  if (current.lifecycleState === "ready") {
    if (props.changeUnconfirmed) return { label: "Sign-in change unconfirmed", tone: "warning" };
    if (props.reauthorizationRequired) return { label: "Sign-in needs review", tone: "warning" };
    if (current.expiresAtEpochMs !== null && current.expiresAtEpochMs <= props.nowEpochMs)
      return { label: current.refreshAvailable ? "Credential refresh needed" : "Sign-in expired", tone: "warning" };
    if (current.expiresAtEpochMs === null && !current.refreshAvailable)
      return { label: "Sign-in expiry unavailable", tone: "warning" };
    return { label: "Signed in", tone: "success" };
  }
  if (["authorizing", "refreshing"].includes(current.lifecycleState) &&
      (current.operationDeadlineEpochMs ?? 0) <= props.nowEpochMs)
    return { label: "Sign-in needs recovery", tone: "warning" };
  return {
    absent: { label: "Not signed in", tone: "neutral" },
    authorizing: { label: "Sign-in in progress", tone: "accent" },
    refreshing: { label: "Refreshing sign-in", tone: "accent" },
    action_required: { label: "Sign-in needs attention", tone: "warning" },
    disconnected: { label: "Disconnected", tone: "neutral" },
    revoked: { label: "Access revoked", tone: "warning" },
    outcome_unknown: { label: "Sign-in result unconfirmed", tone: "warning" },
  }[current.lifecycleState];
}

export function OAuthAccountHeader(props: AccountHeaderProps) {
  const state = createMemo(() => accountStatus(props));
  return <header class="oauth-account__header">
    <div class="oauth-account__identity">
      <h3>Account sign-in</h3>
      <div class="oauth-account__status">
        <Badge class="br-badge oauth-account__badge" data-tone={state().tone}>
          <Show when={state().tone === "success"} fallback={<span class="br-live-dot" aria-hidden="true" />}>
            <Icon name="check" />
          </Show>
          {state().label}
        </Badge>
        <Show when={props.onRefresh}>{refresh =>
          <UiTooltip material="glass" label="Refresh sign-in status">{id =>
            <UiAsyncButton variant="quiet" size="small" class="br-icon-button connection-icon-action oauth-account__refresh"
              aria-label="Refresh sign-in status" aria-describedby={id} disabled={props.busy || props.loading}
              onClick={refresh()}><Icon name="reset" /></UiAsyncButton>
          }</UiTooltip>
        }</Show>
      </div>
    </div>
    {props.nextStep}
  </header>;
}

type AccountAction = () => Promise<unknown> | void;

function AccountSetting(props: {
  label: string; description: string; onClick: AccountAction; disabled: boolean; destructive?: boolean;
}) {
  const descriptionId = createUniqueId();
  return <div class="oauth-account__setting">
    <p id={descriptionId}>{props.description}</p>
    <UiAsyncButton variant={props.destructive ? "danger-quiet" : "secondary"} size="small"
      aria-describedby={descriptionId} disabled={props.disabled} onClick={props.onClick}>{props.label}</UiAsyncButton>
  </div>;
}

export function OAuthAccountSettings(props: {
  disabled: boolean; signInAgain?: AccountAction; editClient?: AccountAction; disconnect?: AccountAction;
}) {
  return <Show when={props.signInAgain || props.editClient || props.disconnect}>
    <div class="oauth-account__settings">
      <ConnectionDisclosure title="Manage sign-in">
        <Show when={props.signInAgain}>{action =>
          <AccountSetting label="Sign in again" description="Start a new sign-in with your provider."
            disabled={props.disabled} onClick={action()} />
        }</Show>
        <Show when={props.editClient}>{action =>
          <AccountSetting label="Edit client settings" description="Change the OAuth client or the permissions it requests."
            disabled={props.disabled} onClick={action()} />
        }</Show>
        <Show when={props.disconnect}>{action =>
          <AccountSetting label="Disconnect" description="Remove credentials from this device. Manage remote access with your provider."
            destructive disabled={props.disabled} onClick={action()} />
        }</Show>
      </ConnectionDisclosure>
    </div>
  </Show>;
}
