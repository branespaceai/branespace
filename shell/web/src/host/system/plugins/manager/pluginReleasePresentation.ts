import type { PluginLifecycleProjection } from "../../../../contracts/plugins/pluginSystem";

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

/** The installed and discovered release coordinates reviewed by the Plugins manager. */
export function installedReleaseKey(plugin: PluginLifecycleProjection): string {
  return [plugin.pluginId, plugin.lifecycleVersion, plugin.lifecycleState, plugin.sourceVersion, plugin.sourceManifestDigest].join("\u0000");
}

/** A card's version line: "v0.7.0", and in the mixed All list "v0.1.0 · Not installed". */
export function pluginVersionLabel(
  plugin: PluginLifecycleProjection,
  markNotInstalled: boolean,
): string {
  if (plugin.installed === true) {
    return plugin.lifecycleVersion === null ? "Installed release unavailable" : `v${plugin.lifecycleVersion}`;
  }
  if (!plugin.sourceDiscovered) return `v${plugin.version}`;
  const version = plugin.sourceVersion === null ? "Local source release unavailable" : `v${plugin.sourceVersion}`;
  return markNotInstalled && plugin.installed === false && !plugin.sourceOnly ? `${version} · Not installed` : version;
}
