import { ApiClientError } from "../../../bridge/transport/apiClient";
import type { PluginSettingsOperations, PluginSettingsSnapshot } from "../../../contracts/plugins/pluginSettings";
import { UpdatePermissionAuthorizationError, type UpdatePermissionEntry } from "../../../contracts/plugins/updateSetup";

interface Release { version: string; digest: string }
export interface SettingsRenewalServices {
  settings: PluginSettingsOperations;
  release(pluginId: string): Release | undefined;
}
export interface SettingsRenewal {
  saved: PluginSettingsSnapshot;
  release: Release;
}

export class SettingsReleaseReviewError extends UpdatePermissionAuthorizationError {
  constructor() { super("rejected"); }
}

export async function inspectSettingsRenewal(entry: UpdatePermissionEntry, services: SettingsRenewalServices, signal: AbortSignal) {
  const id = entry.target.pluginId;
  if (entry.ownerKind !== "plugin_settings" || entry.reasonCode !== "settings_release_changed" || !id || !services.settings.getPluginSettings) return;
  const release = services.release(id);
  if (!release) return;
  const saved = await services.settings.getPluginSettings({ pluginId: id, signal });
  if (saved.pluginId === id && saved.manifestDigest !== release.digest) return { saved, release };
}

export async function applySettingsRenewal(plan: SettingsRenewal, services: SettingsRenewalServices, signal: AbortSignal) {
  const { saved, release } = plan;
  if (services.release(saved.pluginId)?.digest !== release.digest) throw new UpdatePermissionAuthorizationError("rejected");
  try {
    const result = await services.settings.replacePluginSettings({
      pluginId: saved.pluginId, expectedRevision: saved.revision, expectedManifestDigest: release.digest, settings: saved.settings, signal,
    });
    if (result.pluginId !== saved.pluginId || result.manifestDigest !== release.digest || result.pluginVersion !== release.version) {
      throw new UpdatePermissionAuthorizationError("unknown");
    }
  } catch (error) {
    if (error instanceof ApiClientError && error.status === 412) throw new SettingsReleaseReviewError();
    const refused = error instanceof ApiClientError && [400, 401, 403, 404, 409, 422].includes(error.status ?? 0);
    throw new UpdatePermissionAuthorizationError(refused ? "rejected" : "unknown");
  }
}
