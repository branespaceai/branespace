import { Show } from "solid-js";

import type { PluginLifecycleOperation } from "../../../contracts/plugins/pluginLifecycle";
import type { PluginLifecycleProjection } from "../../../contracts/plugins/pluginSystem";
import { UiAlert } from "../../ui/UiPrimitives";
import { hasLocalPluginReleaseDifference } from "./pluginReleasePresentation";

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

export function pluginSummary(plugin: PluginLifecycleProjection): string {
  if (hasLocalPluginReleaseDifference(plugin)) {
    return `Local source release ${plugin.sourceVersion} differs from installed release ${plugin.lifecycleVersion}. Review the exact replacement before applying it.`;
  }
  if (!plugin.sourceDiscovered && plugin.installed === true) {
    return "Installed release present; its configured source is unavailable.";
  }
  if (plugin.runtimeLoaded) {
    return "Installed, activated, and loaded in this Core process.";
  }
  if (plugin.activated) {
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
  return (
    <svg viewBox="0 0 20 20" aria-hidden="true">
      <circle cx="10" cy="10" r="7" />
      <path d="M10 9v4M10 6.5h.01" />
    </svg>
  );
}
