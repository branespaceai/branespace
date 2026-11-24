export type JsonScalar = null | boolean | number | string;
export type JsonValue =
  | JsonScalar
  | readonly JsonValue[]
  | { readonly [key: string]: JsonValue };

export interface PluginSettingsSnapshot {
  readonly pluginId: string;
  readonly pluginVersion: string;
  readonly manifestDigest: string;
  readonly revision: string;
  readonly settings: Readonly<Record<string, JsonValue>>;
  readonly createdAt: string;
  readonly updatedAt: string;
}

export interface PluginSettingsList {
  readonly limit: number;
  readonly returnedCount: number;
  readonly snapshots: readonly PluginSettingsSnapshot[];
}

export interface PluginSettingsOperations {
  getPluginSettings?(options: { pluginId: string; signal?: AbortSignal }): Promise<PluginSettingsSnapshot>;
  listPluginSettings(options?: {
    signal?: AbortSignal;
  }): Promise<PluginSettingsList>;
  replacePluginSettings(options: {
    pluginId: string;
    expectedRevision: string | null;
    expectedManifestDigest?: string;
    settings: Readonly<Record<string, JsonValue>>;
    signal?: AbortSignal;
  }): Promise<PluginSettingsSnapshot>;
}
