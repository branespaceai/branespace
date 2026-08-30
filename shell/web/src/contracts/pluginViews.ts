export type PluginViewAssetRole = "script" | "style";

export type PluginViewRecordOperation =
  | "query"
  | "read"
  | "present_create"
  | "present_update"
  | "present_delete";

export interface PluginViewAssetDescriptor {
  readonly role: PluginViewAssetRole;
  readonly path: string;
  readonly sizeBytes: number;
  readonly contentDigest: string;
}

export interface PluginViewRecordAccess {
  readonly recordTypeId: string;
  readonly declarationDigest: string;
  readonly operations: readonly PluginViewRecordOperation[];
}

/**
 * One exact activated installed-plugin view coordinate. This descriptor is
 * catalog data only; it carries neither executable bytes nor browser authority.
 */
export interface PluginViewTypeDescriptor {
  readonly declaringPluginId: string;
  readonly pluginName: string;
  readonly pluginVersion: string;
  readonly viewTypeId: string;
  readonly title: string;
  readonly description: string;
  readonly declarationDigest: string;
  readonly manifestDigest: string;
  readonly activationLifecycleRevision: number;
  readonly runtimeArtifactRevision: string;
  readonly assets: readonly PluginViewAssetDescriptor[];
  readonly recordAccess: readonly PluginViewRecordAccess[];
}

export interface PluginViewTypeCatalog {
  readonly schemaVersion: 1;
  readonly viewTypes: readonly PluginViewTypeDescriptor[];
}

export interface PluginViewAssetReadOptions {
  readonly view: PluginViewTypeDescriptor;
  readonly asset: PluginViewAssetDescriptor;
  readonly signal?: AbortSignal;
}

export interface PluginViewAssetBytes {
  readonly view: PluginViewTypeDescriptor;
  readonly asset: PluginViewAssetDescriptor;
  readonly bytesBase64: string;
}

/** Narrow trusted-host facade for the ADR-153 catalog and exact asset read. */
export interface PluginViewOperations {
  listPluginViewTypes(options?: {
    readonly signal?: AbortSignal;
  }): Promise<PluginViewTypeCatalog>;
  readPluginViewAsset(
    options: PluginViewAssetReadOptions,
  ): Promise<PluginViewAssetBytes>;
}
