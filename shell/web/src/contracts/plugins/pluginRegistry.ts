export type PluginRegistryKind = "official" | "custom";
export type PluginRegistryStatus = "active" | "deleted";

export interface PluginRegistryTrustedKey {
  readonly keyId: string;
  readonly algorithm: "ed25519";
  readonly fingerprint: string;
  readonly status: "active" | "retired" | "prototype-placeholder";
}

export interface PluginRegistrySource {
  readonly sourceId: string;
  readonly kind: PluginRegistryKind;
  readonly registryId: string;
  readonly displayName: string;
  readonly baseUrl: string;
  readonly apiBaseUrl: string;
  readonly protocolVersion: string;
  readonly anonymousAccess: boolean;
  readonly enabled: boolean;
  readonly priority: number;
  readonly allowInsecureHttp: boolean;
  readonly identityDigest: string;
  readonly revision: string;
  readonly status: PluginRegistryStatus;
  readonly createdAt: string;
  readonly updatedAt: string;
  readonly deletedAt: string | null;
  readonly acquisitionReady: boolean;
  readonly acquisitionAvailable: boolean;
  readonly acquisitionUnavailableReason: string;
  readonly trustedKeys: readonly PluginRegistryTrustedKey[];
}

export interface PluginRegistryProbe {
  readonly registryId: string;
  readonly registryName: string;
  readonly baseUrl: string;
  readonly apiBaseUrl: string;
  readonly protocolVersion: string;
  readonly anonymousAccess: boolean;
  readonly identityDigest: string;
  readonly acquisitionReady: boolean;
  readonly acquisitionAvailable: boolean;
  readonly acquisitionUnavailableReason: string;
  readonly trustedKeys: readonly PluginRegistryTrustedKey[];
}

export interface PluginRegistryList {
  readonly recommended: {
    readonly kind: PluginRegistryKind;
    readonly displayName: string;
    readonly baseUrl: string;
    readonly allowInsecureHttp: boolean;
  };
  readonly acquisitionAvailable: boolean;
  readonly acquisitionUnavailableReason: string;
  readonly sources: readonly PluginRegistrySource[];
}

export type PluginRegistryReleaseChannel = "stable" | "beta" | "alpha";
export type PluginRegistryVerification =
  | "official"
  | "verified"
  | "community"
  | "unverified";
export type PluginRegistryTrustMode =
  | "trusted-native"
  | "sandbox-only"
  | "backend-only";

export interface PluginRegistryCatalogItem {
  readonly pluginId: string;
  readonly displayName: string;
  readonly summary: string;
  readonly currentVersion: string;
  readonly releaseChannel: PluginRegistryReleaseChannel;
  readonly publisherId: string;
  readonly publisherName: string;
  readonly publisherVerification: PluginRegistryVerification;
  readonly trustMode: PluginRegistryTrustMode;
  readonly verification: PluginRegistryVerification;
  readonly categories: readonly string[];
}

export interface PluginRegistryCatalogPage {
  readonly sourceId: string;
  readonly registryId: string;
  readonly page: number;
  readonly pageSize: number;
  readonly total: number;
  readonly totalPages: number;
  readonly acquisitionAvailable: boolean;
  readonly items: readonly PluginRegistryCatalogItem[];
}

export interface PluginStarterReplacement {
  readonly expectedSourceVersion: string;
  readonly expectedSourceManifestDigest: string;
  readonly expectedLifecycleVersion: string;
  readonly expectedLifecycleState: "installed" | "enabled" | "disabled";
}

export interface PluginRegistryOperations {
  probeRegistryAcquisition?(input: { sourceId: string; expectedRevision: string }): Promise<{
    sourceId: string; sourceRevision: string; rootSha256: string;
  }>;
  trustRegistryAcquisition?(input: {
    sourceId: string; expectedRevision: string; expectedRootSha256: string;
  }): Promise<{ sourceId: string; sourceRevision: string }>;
  acquireRegistryPlugin?(input: {
    sourceId: string; expectedRevision: string; pluginId: string; version: string;
    replaceStarter?: PluginStarterReplacement;
  }): Promise<{ pluginId: string; version: string; sourceRevision: string; runtimeReconciliation: string }>;
  listPluginRegistries(options?: {
    signal?: AbortSignal;
  }): Promise<PluginRegistryList>;
  inspectPluginRegistry(input: {
    sourceId: string;
    signal?: AbortSignal;
  }): Promise<PluginRegistrySource>;
  probePluginRegistry(input: {
    baseUrl: string;
    allowInsecureHttp: boolean;
    signal?: AbortSignal;
  }): Promise<PluginRegistryProbe>;
  addPluginRegistry(input: {
    kind: PluginRegistryKind;
    baseUrl: string;
    allowInsecureHttp: boolean;
    displayName: string;
    enabled: boolean;
    priority: number;
    expectedRegistryId: string;
    expectedIdentityDigest: string;
    signal?: AbortSignal;
  }): Promise<{ readonly source: PluginRegistrySource; readonly changed: boolean }>;
  updatePluginRegistry(input: {
    sourceId: string;
    expectedRevision: string;
    displayName: string;
    enabled: boolean;
    priority: number;
    signal?: AbortSignal;
  }): Promise<{ readonly source: PluginRegistrySource; readonly changed: boolean }>;
  deletePluginRegistry(input: {
    sourceId: string;
    expectedRevision: string;
    signal?: AbortSignal;
  }): Promise<{ readonly source: PluginRegistrySource; readonly changed: boolean }>;
  listPluginRegistryCatalog(input: {
    sourceId: string;
    page?: number;
    pageSize?: number;
    query?: string;
    signal?: AbortSignal;
  }): Promise<PluginRegistryCatalogPage>;
}
