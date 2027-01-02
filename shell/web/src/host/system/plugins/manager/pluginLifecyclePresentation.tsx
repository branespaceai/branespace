import { Button, DialogMenuTrigger, DropdownMenu, Icon } from "@brane-uikit";
import { For, Show, createSignal, createUniqueId, type JSX } from "solid-js";

import type { PluginLifecycleMutationResult, PluginLifecycleOperation } from "../../../../contracts/plugins/pluginLifecycle";
import { managedRuntimeInventoryHealthy } from "../../../../bridge/governance/authority/managedRuntimeVerification";
import type { PluginInventory, PluginLifecycleProjection } from "../../../../contracts/plugins/pluginSystem";
import { UiAlert, UiLoadingIndicator } from "../../../ui/UiPrimitives";
import { hasLocalPluginReleaseDifference } from "./pluginReleasePresentation";
import { pluginRuntimeReconciliationVerified } from "./pluginRuntimeReconciliation";

export interface PluginCardAction {
  readonly label: string;
  readonly disabled: boolean;
  readonly onSelect: (origin: HTMLButtonElement) => void;
}

/** Shared inventory/catalog presentation. Artwork remains a host-owned rendering slot. */
export function PluginCard(props: {
  readonly pluginId: string;
  readonly name: string;
  readonly summary: string;
  readonly release: JSX.Element;
  readonly icon?: JSX.Element;
  readonly actions?: readonly PluginCardAction[];
  readonly actionNote?: string;
  /** A status line on the card's bottom edge, below any notice, for a card that needs the owner. */
  readonly status?: JSX.Element;
  readonly children?: JSX.Element;
  readonly onOpen: (origin: HTMLButtonElement) => void;
}) {
  const summaryId = `plugin-summary-${createUniqueId()}`;
  const releaseId = `plugin-release-${createUniqueId()}`;
  const statusId = `plugin-status-${createUniqueId()}`;
  const describedBy = () => [releaseId, props.summary ? summaryId : undefined, props.status ? statusId : undefined]
    .filter((id) => id !== undefined).join(" ");
  const [owner, setOwner] = createSignal<HTMLElement>();
  const [menuOpen, setMenuOpen] = createSignal(false);
  let detailsButton!: HTMLButtonElement;
  let menuTrigger!: HTMLButtonElement;
  let openingDetails = false;
  // The menu portals into the enclosing dialog; Settings can reopen this card in a new window, so look it up on open.
  function changeMenuOpen(open: boolean) {
    if (open) setOwner(detailsButton.closest<HTMLElement>('[role="dialog"], [role="alertdialog"]') ?? document.body);
    setMenuOpen(open);
  }
  function openFromMenu() {
    openingDetails = true;
    setMenuOpen(false);
    detailsButton.focus();
    props.onOpen(detailsButton);
  }
  return <article class="plugin-card">
    <button class="plugin-card__open" type="button" ref={detailsButton} data-plugin-id={props.pluginId}
      aria-label={`Open details for ${props.name}`} aria-haspopup="dialog" aria-describedby={describedBy()}
      onClick={(event) => props.onOpen(event.currentTarget)} />
    <header class="plugin-card__header">
      <div class="plugin-card__identity">
        {props.icon ?? <PluginIcon pluginId={props.pluginId} />}
        <div><h4>{props.name}</h4><div id={releaseId} class="plugin-card__releases">{props.release}</div></div>
      </div>
      <Show when={props.actions !== undefined}>
        <div class="plugin-card__tools">
          <DropdownMenu open={menuOpen()} onOpenChange={changeMenuOpen} modal={false} placement="bottom-end" gutter={6} fitViewport>
            <DialogMenuTrigger ref={menuTrigger} variant="quiet" size="small" class="br-icon-button"
              aria-label={`Actions and details for ${props.name}`}><Icon name="more" /></DialogMenuTrigger>
            <DropdownMenu.Portal mount={owner()}>
              <DropdownMenu.Content class="br-popup br-menu plugin-card-menu__panel" aria-label={`Actions for ${props.name}`}
                onCloseAutoFocus={(event) => { if (openingDetails) { event.preventDefault(); openingDetails = false; } }}>
                <DropdownMenu.Item class="br-menu-item" onSelect={openFromMenu}>Open details</DropdownMenu.Item>
                <Show when={(props.actions?.length ?? 0) > 0}>
                  <DropdownMenu.Separator class="br-menu-separator" />
                  <DropdownMenu.Group aria-label="Lifecycle actions">
                    <For each={props.actions}>{(action) =>
                      <DropdownMenu.Item class="br-menu-item" disabled={action.disabled}
                        onSelect={() => action.onSelect(menuTrigger)}>{action.label}</DropdownMenu.Item>
                    }</For>
                  </DropdownMenu.Group>
                  <Show when={props.actionNote}><p class="plugin-menu-note">{props.actionNote}</p></Show>
                </Show>
              </DropdownMenu.Content>
            </DropdownMenu.Portal>
          </DropdownMenu>
        </div>
      </Show>
    </header>
    <Show when={props.summary}><p id={summaryId} class="plugin-card__summary">{props.summary}</p></Show>
    {props.children}
    <Show when={props.status}><div id={statusId} class="plugin-card__status">{props.status}</div></Show>
  </article>;
}

/** A card's status line: its label as a toned badge, and the obvious next step as a quiet button.
 *  The group marks Disabled, the one status outside the attention groups. */
export function PluginStatusLine(props: {
  readonly status: PluginCardStatus;
  /** The plugin's name, so a list of buttons reads "Activate Example", not just "Activate". */
  readonly subject: string;
  readonly actionLabel?: string;
  readonly actionDisabled?: boolean;
  readonly onAction?: (origin: HTMLButtonElement) => void;
}) {
  return <>
    <span class="plugin-status" data-tone={props.status.tone} data-group={props.status.group}>{props.status.label}</span>
    <Show when={props.actionLabel && props.onAction}>
      <Button variant="secondary" size="small" type="button" class="plugin-card__action"
        aria-label={`${props.actionLabel} ${props.subject}`} disabled={props.actionDisabled}
        onClick={(event) => props.onAction?.(event.currentTarget)}>{props.actionLabel}</Button>
    </Show>
  </>;
}

export function PluginIcon(props: { pluginId: string }) {
  const kind = () => {
    if (props.pluginId.includes(".provider.")) return "provider";
    if (props.pluginId.includes(".core.")) return "core";
    if (props.pluginId.includes(".system.")) return "system";
    return "plugin";
  };
  return (
    <span class="plugin-icon" data-kind={kind()} aria-hidden="true">
      <svg viewBox="0 0 24 24">
        <Show
          when={kind() === "provider"}
          fallback={
            <Show
              when={kind() === "core"}
              fallback={
                <Show
                  when={kind() === "system"}
                  fallback={
                    <path d="M8 8.5V6a2 2 0 0 1 4 0v2.5h2.5a2 2 0 1 1 0 4H12V15a2 2 0 1 1-4 0v-2.5H5.5a2 2 0 1 1 0-4H8Z" />
                  }
                >
                  <>
                    <circle cx="12" cy="12" r="3.2" />
                    <path d="M12 3.5v2M12 18.5v2M3.5 12h2M18.5 12h2M6 6l1.4 1.4M16.6 16.6 18 18M18 6l-1.4 1.4M7.4 16.6 6 18" />
                  </>
                </Show>
              }
            >
              <>
                <path d="m12 3 7 4v8l-7 4-7-4V7l7-4Z" />
                <path d="m5 7 7 4 7-4M12 11v8" />
              </>
            </Show>
          }
        >
          <>
            <path d="M7.2 17.5h9.6a3.7 3.7 0 0 0 .5-7.4A5.5 5.5 0 0 0 6.8 8.7a4.5 4.5 0 0 0 .4 8.8Z" />
            <path d="M9 14h6" />
          </>
        </Show>
      </svg>
    </span>
  );
}


export type PluginStatusTone = "success" | "accent" | "warning" | "danger" | "muted";

/** The one line a card shows when it needs the owner; a verified healthy plugin shows none. */
export interface PluginCardStatus {
  readonly label: string;
  readonly tone: PluginStatusTone;
  /** The obvious next lifecycle step, offered on the card as well as in its menu. */
  readonly action?: PluginLifecycleOperation;
  /** Release changes and attention items lead the list; the rest follows A to Z. */
  readonly group: "release" | "attention" | "rest";
}

export const PENDING_VERIFICATION: PluginCardStatus = {
  label: "Verification pending", tone: "warning", group: "attention",
};

const FAILED_RUNTIME_STATES: ReadonlySet<string> = new Set([
  "failed_import", "failed_entrypoint", "failed_provider_validation",
]);

export function pluginRuntimeFailed(plugin: PluginLifecycleProjection): boolean {
  return plugin.runtimeState !== null && FAILED_RUNTIME_STATES.has(plugin.runtimeState);
}

/** Describe a load failure only for the acknowledged activation. This never releases the hold. */
export function activationLoadFailed(
  inventory: PluginInventory, generation: string, plugin: PluginLifecycleProjection | undefined,
  result: PluginLifecycleMutationResult | undefined,
): boolean {
  if (!managedRuntimeInventoryHealthy(inventory) || inventory.runtimeGenerationId !== generation ||
      result?.operation !== "activate" || result.failureCode !== null || !result.activated || !result.runtimeArtifactRevision ||
      inventory.activatedRuntimeIdentityOmittedCount !== 0 || plugin?.lifecycleState !== "enabled" ||
      !plugin.activated || !plugin.enabled || !plugin.installed || !plugin.sourceDiscovered ||
      plugin.pluginId !== result.pluginId || plugin.sourceVersion !== result.version ||
      plugin.lifecycleVersion !== result.version || !result.manifestDigest || plugin.sourceManifestDigest !== result.manifestDigest ||
      plugin.runtimeReconciliationRequired !== false || plugin.runtimeLoaded || !pluginRuntimeFailed(plugin)) return false;
  const identities = inventory.activatedRuntimeIdentities.filter(item => item.pluginId === plugin.pluginId);
  return identities.length === 1 && identities[0]?.manifestDigest === result.manifestDigest &&
    identities[0].runtimeArtifactRevision === result.runtimeArtifactRevision;
}

/** As the lifecycle sentence: a loaded runtime Core has not confirmed, rather than one awaiting a reconnect. */
function runtimeLoadUnconfirmed(plugin: PluginLifecycleProjection, inventory?: PluginInventory): boolean {
  const identity = inventory?.activatedRuntimeIdentities.find((item) => item.pluginId === plugin.pluginId);
  return plugin.runtimeLoaded && (identity === undefined || identity.manifestDigest === plugin.sourceManifestDigest);
}

/**
 * Quiet only for a plugin that is not installed or whose activated runtime Core verified;
 * unknown is never quiet. Release differences keep exact versions and never say "update".
 */
export function pluginCardStatus(
  plugin: PluginLifecycleProjection,
  inventory?: PluginInventory,
): PluginCardStatus | undefined {
  if (plugin.sourceOnly || plugin.installed === false) return undefined;
  if (plugin.installed === null) return { label: "Status unknown", tone: "muted", group: "attention" };
  if (plugin.preflightBlockers.some((blocker) => blocker.code === "manifest_path_mismatch")) {
    return { label: "Source location changed", tone: "warning", action: "install", group: "release" };
  }
  if (hasLocalPluginReleaseDifference(plugin)) {
    return { label: `Local source v${plugin.sourceVersion}`, tone: "warning", action: "install", group: "release" };
  }
  if (!plugin.sourceDiscovered) {
    const blockers = plugin.preflightBlockers.map((blocker) => blocker.code);
    const label = blockers.includes("source_manifest_conflict") ? "Source conflict"
      : blockers.includes("source_manifest_missing") ? "Source missing" : "Source unavailable";
    return { label, tone: "warning", group: "attention" };
  }
  if (inventory?.activationError != null) return { label: "Activation unknown", tone: "muted", group: "attention" };
  if (plugin.activated) {
    if (plugin.runtimeReconciliationRequired === true) {
      return { label: "Reload to apply", tone: "accent", action: "activate", group: "attention" };
    }
    if (plugin.runtimeReconciliationRequired === null) {
      return { label: "Load not confirmed", tone: "muted", group: "attention" };
    }
    if (pluginRuntimeFailed(plugin)) return { label: "Failed to load", tone: "danger", group: "attention" };
    if (pluginRuntimeReconciliationVerified(inventory, plugin, "activate", undefined)) return undefined;
    return runtimeLoadUnconfirmed(plugin, inventory)
      ? { label: "Load not confirmed", tone: "muted", group: "attention" }
      : { label: "Waiting for reconnect", tone: "warning", group: "attention" };
  }
  if (plugin.enabled === true) {
    return plugin.preflightState === "eligible"
      ? { label: "Ready to activate", tone: "accent", action: "activate", group: "attention" }
      : { label: "Can't activate yet", tone: "warning", group: "attention" };
  }
  if (plugin.enabled === false) return { label: "Disabled", tone: "muted", group: "rest" };
  return { label: "Status unknown", tone: "muted", group: "attention" };
}

/** The details header chip: the card's status, or what a quiet card means. */
export function pluginStatusChip(
  plugin: PluginLifecycleProjection,
  inventory?: PluginInventory,
): { readonly label: string; readonly tone: PluginStatusTone } {
  const status = pluginCardStatus(plugin, inventory);
  if (status !== undefined) return status;
  if (plugin.sourceOnly) return { label: "Shared contracts", tone: "muted" };
  if (plugin.installed === false) return { label: "Not installed", tone: "muted" };
  return { label: "Active", tone: "success" };
}

export interface PluginLifecycleStep {
  readonly label: string;
  readonly state: "done" | "waiting" | "problem" | "unknown";
}

/** Installed › Enabled › Activated › Running, from the same facts the card status reads. */
export function pluginLifecycleTrack(
  plugin: PluginLifecycleProjection,
  inventory?: PluginInventory,
): readonly PluginLifecycleStep[] | undefined {
  if (plugin.sourceOnly) return undefined;
  const installed: PluginLifecycleStep["state"] =
    plugin.installed === true ? "done" : plugin.installed === null ? "unknown" : "waiting";
  const enabled: PluginLifecycleStep["state"] = plugin.enabled === true ? "done" : installed === "unknown" ? "unknown" : "waiting";
  const activated: PluginLifecycleStep["state"] = inventory?.activationError != null ? "unknown"
    : plugin.activated ? "done"
    : plugin.enabled === true && plugin.preflightState !== "eligible" ? "problem" : "waiting";
  let running: PluginLifecycleStep = { label: "Running", state: "waiting" };
  if (activated === "unknown") running = { label: "Running", state: "unknown" };
  else if (plugin.activated) {
    if (plugin.runtimeReconciliationRequired === null) running = { label: "Running", state: "unknown" };
    else if (plugin.runtimeReconciliationRequired === true) running = { label: "Reload to apply", state: "waiting" };
    else if (pluginRuntimeFailed(plugin)) running = { label: "Failed to load", state: "problem" };
    else if (pluginRuntimeReconciliationVerified(inventory, plugin, "activate", undefined)) {
      running = { label: plugin.runtimeState === "skipped_no_runtime_entrypoint" ? "No runtime needed" : "Running", state: "done" };
    } else if (runtimeLoadUnconfirmed(plugin, inventory)) running = { label: "Running", state: "unknown" };
  }
  return [
    { label: "Installed", state: installed },
    { label: plugin.installed === true && plugin.enabled === false ? "Disabled" : "Enabled", state: enabled },
    { label: "Activated", state: activated },
    running,
  ];
}

/** A to Z by display name, numbers in numeric order, plugin ID as the tie-break. */
export function comparePluginNames(left: PluginLifecycleProjection, right: PluginLifecycleProjection): number {
  return left.name.localeCompare(right.name, undefined, { sensitivity: "base", numeric: true })
    || left.pluginId.localeCompare(right.pluginId);
}

export function pluginActivationLabel(plugin: PluginLifecycleProjection, inventory?: PluginInventory): string | undefined {
  if (plugin.sourceOnly || plugin.installed === false) return undefined;
  if (plugin.installed === null) return "Status unknown";
  if (inventory?.activationError != null) return "Activation unknown";
  return plugin.activated ? "Activated" : "Not activated";
}

export function pluginLifecycleSummary(plugin: PluginLifecycleProjection, inventory?: PluginInventory): string {
  if (plugin.sourceOnly) {
    return "Shared contract definitions are available from this source. Installation and activation are not required.";
  }
  if (plugin.preflightBlockers.some((blocker) => blocker.code === "manifest_path_mismatch")) {
    return "The configured source location changed. Review and replace this local release before enabling it again.";
  }
  if (hasLocalPluginReleaseDifference(plugin)) {
    return `Local source release ${plugin.sourceVersion} differs from installed release ${plugin.lifecycleVersion}. Review the exact replacement before applying it.`;
  }
  if (!plugin.sourceDiscovered && plugin.installed === true) {
    return "Installed release present; its configured source is unavailable.";
  }
  if (plugin.activated) {
    if (plugin.runtimeReconciliationRequired === true) {
      return "Activated release is ready to load. Choose Reload activated release to apply it.";
    }
    if (plugin.runtimeReconciliationRequired === null) {
      return "Activated; Core could not confirm whether this release is loaded. Refresh Settings to check again.";
    }
    if (pluginRuntimeFailed(plugin)) {
      return plugin.runtimeDetail
        ? `Activated, but Core could not load its runtime: ${plugin.runtimeDetail}`
        : "Activated, but Core could not load its runtime.";
    }
    if (pluginRuntimeReconciliationVerified(inventory, plugin, "activate", undefined)) {
      return plugin.runtimeState === "skipped_no_runtime_entrypoint"
        ? "Activated; this plugin does not require an executable runtime."
        : "Installed, activated, and loaded in this Core process.";
    }
    if (plugin.runtimeLoaded) {
      const identity = inventory?.activatedRuntimeIdentities.find((item) => item.pluginId === plugin.pluginId);
      return identity !== undefined && identity.manifestDigest !== plugin.sourceManifestDigest
        ? "Activated; a different release is still loaded in Core. Reconnect Branespace to use this release."
        : "Activated; the loaded runtime has not been confirmed for this release.";
    }
    return "Activated; Branespace must reconnect before the runtime is available.";
  }
  if (plugin.enabled === true) {
    return plugin.preflightState === "eligible"
      ? "Installed and enabled; eligible for activation."
      : "Installed and enabled; activation needs attention. Open details for next steps.";
  }
  if (plugin.installed === true) {
    return "Installed but disabled.";
  }
  if (plugin.sourceDiscovered) {
    return "Available from a configured plugin source; not installed.";
  }
  return "Not installed; no configured source is currently available.";
}

export function pluginLifecycleActions(
  plugin: PluginLifecycleProjection,
): readonly PluginLifecycleOperation[] {
  if (plugin.installed !== true) {
    return !plugin.sourceOnly && plugin.sourceDiscovered && plugin.installed === false ? ["install"] : [];
  }
  if (plugin.sourceOnly) return plugin.enabled ? ["disable", "uninstall"] : ["uninstall"];
  if (hasLocalPluginReleaseDifference(plugin)) return ["install", "uninstall"];
  if (plugin.enabled === false) return ["enable", "uninstall"];
  if (plugin.enabled === true) {
    return !plugin.activated || plugin.runtimeReconciliationRequired === true
      ? ["activate", "disable", "uninstall"] : ["disable", "uninstall"];
  }
  return ["uninstall"];
}

export function pluginLifecycleOperationAvailable(
  plugin: PluginLifecycleProjection,
  operation: PluginLifecycleOperation,
): boolean {
  if (operation === "uninstall") return plugin.installed === true;
  if (plugin.sourceOnly) return operation === "disable" && plugin.installed === true && plugin.enabled === true;
  return operation !== "activate" || plugin.preflightState === "eligible";
}

export function lifecycleOperationLabel(
  operation: PluginLifecycleOperation,
  plugin: PluginLifecycleProjection,
): string {
  if (
    operation === "install" &&
    hasLocalPluginReleaseDifference(plugin)
  ) {
    return "Replace release";
  }
  if (operation === "activate" && plugin.activated) return "Reload activated release";
  return operation[0]?.toUpperCase() + operation.slice(1);
}

export interface PluginLifecycleNotice {
  readonly kind: "progress" | "success" | "info";
  readonly message: string;
}

export function PluginLifecycleStatus(props: { notice: PluginLifecycleNotice }) {
  const tone = () => props.notice.kind === "progress" ? undefined : props.notice.kind;
  return <Show when={tone()} fallback={<UiLoadingIndicator label={props.notice.message} />}>
    {(severity) => <UiAlert severity={severity()} role="status">{props.notice.message}</UiAlert>}
  </Show>;
}

export function SystemError(props: { message: string }) {
  return (
    <UiAlert severity="error" role="alert">
      {props.message}
    </UiAlert>
  );
}

export function InfoIcon() {
  return <Icon name="info" />;
}

export function pluginActivationRepair(code: string): { readonly title: string; readonly nextStep: string } {
  switch (code) {
    case "activation_runtime_artifact_drift":
      return { title: "Plugin source changed without a new release version", nextStep: "Ask the plugin publisher for a new release version. Once that release is available from a configured local source, refresh Settings, choose Replace release, then enable and activate it. Retrying the unchanged release cannot activate the changed code." };
    case "manifest_version_mismatch":
    case "manifest_path_mismatch":
      return { title: "Installed release and source differ", nextStep: "Review the configured local release, choose Replace release, then enable and activate it again." };
    case "source_manifest_missing":
      return { title: "Plugin source is missing", nextStep: "Restore this plugin in its configured source location, then refresh Settings. Activation cannot continue while its files are unavailable." };
    case "source_manifest_conflict":
      return {
        title: "More than one source defines this plugin",
        nextStep: "Review any extra plugin folders you configured. Leave bundled and Registry files in place. If those two sources conflict, check the official Registry for an approved release newer than the bundled version. If you can’t verify the versions, stop here.",
      };
    case "required_capability_unavailable":
      return { title: "A required capability is unavailable", nextStep: "Install and enable a plugin that provides the capability shown above, then return here to activate this plugin." };
    case "activation_migration_missing":
    case "activation_manifest_invalid":
      return { title: "Plugin release needs repair", nextStep: "Ask the plugin publisher for a complete, valid release. Replace the local release after its files are repaired, then retry activation." };
    default:
      return { title: "Plugin is not ready for activation", nextStep: "Review the reported reason, correct the plugin setup, then refresh Settings before trying activation again." };
  }
}
