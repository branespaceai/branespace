export type PluginViewAssetRole = "script" | "style" | "worker" | "data";
export type PluginViewFileAccess = "open" | "save" | "export";
import type { JsonValue } from "./pluginSettings";

export const MAX_PLUGIN_VIEW_OPERATION_RESULT_BYTES = 1_048_576;
// Fixed response fields, including a maximally escaped request id, fit in 1 KiB.
export const MAX_PLUGIN_VIEW_OPERATION_REPLY_BYTES = MAX_PLUGIN_VIEW_OPERATION_RESULT_BYTES + 1_024;

export interface PluginViewOperation {
  readonly operationId: string;
  readonly providerId: string;
  readonly capabilityName: string;
  readonly contractReference: {
    readonly stewardPluginId: string;
    readonly contractId: string;
    readonly contractDigest: string;
  };
}

export type PluginViewOperationResult =
  | { readonly outcome: "completed"; readonly result: JsonValue }
  | { readonly outcome: "refused" | "cancelled" | "outcome_unknown" };

export type PluginViewRecordOperation =
  | "query"
  | "read"
  | "present_create"
  | "present_update"
  | "present_delete"
  | "propose_update";

export interface PluginViewAssetDescriptor {
  readonly role: PluginViewAssetRole;
  readonly resourceId?: string;
  readonly path: string;
  readonly sizeBytes: number;
  readonly contentDigest: string;
}

export interface PluginViewRecordAccess {
  readonly recordTypeId: string;
  readonly declarationDigest: string;
  readonly operations: readonly PluginViewRecordOperation[];
}

/** A contextual renderer accepts only subjects owned by its declaring plugin. */
export interface PluginViewSubjectAccess {
  readonly kind: "domain_record";
  readonly recordTypeId: string;
  readonly declarationDigest: string;
}

export interface FilePreviewSubject {
  readonly mediaType: string;
  readonly extensions: readonly string[];
  readonly magic: string;
  readonly maxBytes: number;
}

export interface PluginFilePreviewOffer {
  readonly conversationId: string;
  readonly turnId: string;
  readonly versionId: string;
  readonly name: string;
  readonly mediaType: string;
  readonly sizeBytes: number;
  readonly sha256: string;
  readonly capturedAt: string;
  readonly view: PluginViewTypeDescriptor;
}

export type PluginFilePreview = Pick<PluginFilePreviewOffer, "name" | "mediaType" | "sizeBytes" | "sha256" | "capturedAt"> & { readonly blob: Blob };

export function isWorkspaceAppVersion(version: unknown): version is 5 | 6 {
  return version === 5 || version === 6;
}

/**
 * One exact activated installed-plugin view coordinate. This descriptor is
 * catalog data only; it carries neither executable bytes nor browser authority.
 */
export interface PluginViewTypeDescriptor {
  readonly bridgeVersion?: 2 | 3 | 4 | 5 | 6 | 7;
  readonly fileSubject?: FilePreviewSubject;
  readonly agentAccess?: { readonly describe: string; readonly propose: string };
  readonly fileAccess?: readonly PluginViewFileAccess[];
  readonly workerAccess?: boolean;
  readonly placement?: "workspace" | "system.module" | "contextual";
  readonly operationAccess?: readonly PluginViewOperation[];
  readonly subjectAccess?: readonly PluginViewSubjectAccess[];
  readonly toolResultAccess?: Omit<PluginViewOperation, "operationId"> & { readonly responseField: string };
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

export interface PluginToolResultOffer {
  /** Canonical conversation revision for ordinary contextual feedback. */
  readonly focusVersionId?: string;
  readonly sourceBindingDigest: string;
  readonly resultId: string;
  readonly conversationId: string;
  readonly turnId: string;
  readonly capturedAt: string;
  readonly view: PluginViewTypeDescriptor;
}

/** Narrow trusted-host facade for the ADR-153 catalog and exact asset read. */
export interface PluginViewOperations {
  listFilePreviews?(options: { conversationId: string; turnIds: readonly string[]; signal?: AbortSignal }): Promise<readonly PluginFilePreviewOffer[]>;
  readFilePreview?(options: { offer: PluginFilePreviewOffer; signal?: AbortSignal }): Promise<PluginFilePreview>;
  listPluginViewToolResults?(options: { readonly conversationId: string; readonly signal?: AbortSignal }): Promise<readonly PluginToolResultOffer[]>;
  readPluginViewToolResult?(options: { readonly offer: PluginToolResultOffer; readonly signal?: AbortSignal; readonly includeRecordLabels?: true }): Promise<Readonly<Record<string, JsonValue>>>;
  invokePluginViewOperation?(options: {
    readonly view: PluginViewTypeDescriptor;
    readonly operationId: string;
    readonly actionId: string;
    readonly payload: Readonly<Record<string, JsonValue>>;
    readonly signal?: AbortSignal;
  }): Promise<PluginViewOperationResult>;
  listPluginViewTypes(options?: {
    readonly signal?: AbortSignal;
  }): Promise<PluginViewTypeCatalog>;
  readPluginViewAsset(
    options: PluginViewAssetReadOptions,
  ): Promise<PluginViewAssetBytes>;
}
