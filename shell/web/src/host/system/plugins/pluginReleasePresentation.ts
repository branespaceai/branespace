import type { PluginLifecycleProjection } from "../../../contracts/plugins/pluginSystem";

export function hasLocalPluginReleaseDifference(
  plugin: PluginLifecycleProjection,
): boolean {
  return (
    plugin.sourceDiscovered &&
    plugin.installed === true &&
    plugin.sourceVersion !== null &&
    plugin.lifecycleVersion !== null &&
    (plugin.sourceVersion !== plugin.lifecycleVersion
      || plugin.preflightBlockers.some((blocker) => blocker.code === "manifest_path_mismatch"))
  );
}

export function primaryPluginReleaseLabel(
  plugin: PluginLifecycleProjection,
): string {
  if (plugin.installed === true) {
    return plugin.lifecycleVersion === null
      ? "Installed release unavailable"
      : `Installed v${plugin.lifecycleVersion}`;
  }
  if (plugin.sourceDiscovered) {
    return plugin.sourceVersion === null
      ? "Local source release unavailable"
      : `Local source v${plugin.sourceVersion}`;
  }
  return `Release v${plugin.version}`;
}

export function differingLocalSourceReleaseLabel(
  plugin: PluginLifecycleProjection,
): string | undefined {
  return hasLocalPluginReleaseDifference(plugin)
    ? `Local source v${plugin.sourceVersion}`
    : undefined;
}
