import { Button, DropdownMenu, Icon } from "@brane-uikit";
import { For, Show, createSignal, createUniqueId, onMount, type JSX } from "solid-js";

import type { PluginLifecycleOperation } from "../../../contracts/plugins/pluginLifecycle";
import type { PluginInventory, PluginLifecycleProjection } from "../../../contracts/plugins/pluginSystem";
import { UiAlert } from "../../ui/UiPrimitives";
import { hasLocalPluginReleaseDifference } from "./pluginReleasePresentation";
import { pluginRuntimeReconciliationVerified } from "./pluginRuntimeReconciliation";

export interface PluginCardAction {
  readonly label: string;
  readonly disabled: boolean;
  readonly onSelect: () => void;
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
  readonly children?: JSX.Element;
  readonly onOpen: (origin: HTMLButtonElement) => void;
}) {
  const summaryId = `plugin-summary-${createUniqueId()}`;
  const [owner, setOwner] = createSignal<HTMLElement>();
  const [menuOpen, setMenuOpen] = createSignal(false);
  let detailsButton!: HTMLButtonElement;
  let openingDetails = false;
  onMount(() => setOwner(detailsButton.closest<HTMLElement>('[role="dialog"], [role="alertdialog"]') ?? document.body));
  function openFromMenu() {
    openingDetails = true;
    setMenuOpen(false);
    detailsButton.focus();
    props.onOpen(detailsButton);
  }
  return <article class="plugin-card">
    <button class="plugin-card__open" type="button" ref={detailsButton}
      aria-label={`Open details for ${props.name}`} aria-haspopup="dialog" aria-describedby={summaryId}
      onClick={(event) => props.onOpen(event.currentTarget)} />
    <header class="plugin-card__header">
      <div class="plugin-card__identity">
        {props.icon ?? <PluginIcon pluginId={props.pluginId} />}
        <div><h4>{props.name}</h4><div class="plugin-card__releases">{props.release}</div></div>
      </div>
      <Show when={props.actions !== undefined}>
        <div class="plugin-card__tools">
          <DropdownMenu open={menuOpen()} onOpenChange={setMenuOpen} modal={false} placement="bottom-end" gutter={6} fitViewport>
            <DropdownMenu.Trigger as={Button} variant="quiet" size="small" class="br-icon-button"
              aria-label={`Actions and details for ${props.name}`}><Icon name="more" /></DropdownMenu.Trigger>
            <DropdownMenu.Portal mount={owner()}>
              <DropdownMenu.Content class="br-popup br-menu plugin-card-menu__panel" aria-label={`Actions for ${props.name}`}
                onCloseAutoFocus={(event) => { if (openingDetails) { event.preventDefault(); openingDetails = false; } }}>
                <DropdownMenu.Item class="br-menu-item" onSelect={openFromMenu}>Open details</DropdownMenu.Item>
                <Show when={(props.actions?.length ?? 0) > 0}>
                  <DropdownMenu.Separator class="br-menu-separator" />
                  <DropdownMenu.Group aria-label="Lifecycle actions">
                    <For each={props.actions}>{(action) =>
                      <DropdownMenu.Item class="br-menu-item" disabled={action.disabled}
                        onSelect={action.onSelect}>{action.label}</DropdownMenu.Item>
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
    <p id={summaryId} class="plugin-card__summary">{props.summary}</p>
    {props.children}
  </article>;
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

export function pluginSummary(plugin: PluginLifecycleProjection, inventory?: PluginInventory): string {
  return plugin.summary ?? pluginLifecycleSummary(plugin, inventory);
}

export function pluginLifecycleSummary(plugin: PluginLifecycleProjection, inventory?: PluginInventory): string {
  if (hasLocalPluginReleaseDifference(plugin)) {
    return `Local source release ${plugin.sourceVersion} differs from installed release ${plugin.lifecycleVersion}. Review the exact replacement before applying it.`;
  }
  if (!plugin.sourceDiscovered && plugin.installed === true) {
    return "Installed release present; its configured source is unavailable.";
  }
  if (plugin.activated) {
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
      : "Installed and enabled; activation is blocked by Core preflight.";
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
  if (plugin.sourceDiscovered && plugin.installed === false) return ["install"];
  if (plugin.installed !== true) return [];
  if (hasLocalPluginReleaseDifference(plugin)) {
    return ["install"];
  }
  if (plugin.enabled === false) return ["enable"];
  if (plugin.enabled === true) {
    return plugin.activated ? ["disable"] : ["activate", "disable"];
  }
  return [];
}

export function pluginLifecycleOperationAvailable(
  plugin: PluginLifecycleProjection,
  operation: PluginLifecycleOperation,
): boolean {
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
  return operation[0]?.toUpperCase() + operation.slice(1);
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
