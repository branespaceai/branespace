import type { JsonValue } from "./pluginSettings";

export interface PluginLifecycleProjection {
  readonly summary?: string | null;
  readonly description?: string | null;
  readonly preview?: PluginPreviewDescriptor | null;
  readonly pluginId: string;
  readonly name: string;
  readonly version: string;
  readonly sourceDiscovered: boolean;
  readonly sourceOnly?: boolean;
  readonly bundledStarter?: boolean;
  readonly sourceVersion: string | null;
  readonly sourceManifestDigest: string | null;
  readonly installed: boolean | null;
  readonly lifecycleVersion: string | null;
  readonly lifecycleState: string | null;
  readonly enabled: boolean | null;
  readonly activated: boolean;
  /** Enabled installed release has a matching successful activation in history;
   * this does not admit the currently discovered source or mounted runtime. */
  readonly installedReleaseActivated?: boolean;
  readonly runtimeLoaded: boolean;
  readonly runtimeReconciliationRequired?: boolean | null;
  readonly preflightState: string | null;
  readonly preflightBlockers: readonly {
    readonly code: string;
    readonly detail: string;
  }[];
  readonly runtimeState: string | null;
  readonly runtimeDetail: string | null;
}

export interface ActivatedPluginRuntimeIdentity {
  readonly pluginId: string;
  readonly manifestDigest: string;
  readonly runtimeArtifactRevision: string | null;
}

export interface PluginInventory {
  readonly runtimeGenerationId: string;
  readonly sourceDiscoveredCount: number;
  readonly sourceErrorCount: number;
  readonly sourceConflictCount: number;
  readonly lifecycleRecordCount: number;
  readonly lifecycleError: string | null;
  readonly activationError: string | null;
  readonly runtimeSourceErrorCount: number;
  readonly runtimeSourceConflictCount: number;
  readonly runtimeLifecycleError: string | null;
  readonly runtimeActivationError: string | null;
  readonly runtimeStarted: boolean;
  readonly activatedRuntimeIdentityOmittedCount: number;
  readonly activatedRuntimeIdentities: readonly ActivatedPluginRuntimeIdentity[];
  readonly entries: readonly PluginLifecycleProjection[];
}

export interface PluginInventoryOperations {
  inspectPluginInventory(options?: {
    readonly signal?: AbortSignal;
  }): Promise<PluginInventory>;
}

/** A publisher preview declared by a discovered source; the image is read only on demand. */
export interface PluginPreviewDescriptor {
  readonly alt: string;
  /** Core's derived binding to the inspected source and declaration, never an authority. */
  readonly descriptorDigest: string;
}

export interface PluginPreviewOperations {
  readPluginPreview(
    request: { readonly pluginId: string; readonly descriptorDigest: string },
    options?: { readonly signal?: AbortSignal },
  ): Promise<Blob>;
}

export interface ActivatedPluginSettingsSchema {
  readonly pluginId: string;
  readonly schema: JsonValue;
}

export interface ActivatedPluginConnectionSecretRequirement {
  readonly name: string;
  readonly kind: string;
  readonly required: boolean;
  readonly displayName: string;
}

export interface ActivatedPluginConnectionType {
  readonly pluginId: string;
  readonly connectionTypeId: string;
  readonly displayName: string;
  readonly aliases: readonly string[];
  readonly settingsSchema: JsonValue;
  readonly secretRequirements: readonly ActivatedPluginConnectionSecretRequirement[];
  readonly advertisedRoles: readonly string[];
  readonly defaultRecommended: boolean;
  readonly digest: string;
}

export interface ActivatedSettingsCatalog {
  readonly activatedPluginCount: number;
  readonly settingsSchemaCount: number;
  readonly connectionTypeCount: number;
  readonly lifecycleError: string | null;
  readonly activationError: string | null;
  readonly schemas: readonly ActivatedPluginSettingsSchema[];
  readonly connectionTypes: readonly ActivatedPluginConnectionType[];
}

export interface ContractProfile {
  readonly profileId: string;
  readonly contractId: string;
  readonly capabilityName: string;
  readonly stewardPluginId: string;
  readonly mediaType: string;
  readonly contractDigest: string;
  readonly requestSchemaId: string;
  readonly responseSchemaId: string;
}

export interface ContractProfileCatalog {
  readonly structurallyValid: boolean;
  readonly allReferencesResolved: boolean;
  readonly profiles: readonly ContractProfile[];
}
