import { isWorkspaceAppVersion } from "../../contracts/plugins/pluginViews";
import type {
  PluginViewAssetBytes,
  PluginViewAssetDescriptor,
  PluginViewAssetRole,
  PluginViewFileAccess,
  PluginViewOperations,
  PluginViewRecordAccess,
  PluginViewRecordOperation,
  PluginViewTypeCatalog,
  PluginViewTypeDescriptor,
  PluginViewOperation,
  PluginViewOperationResult,
  PluginViewSubjectAccess,
  PluginToolResultOffer,
  PluginFilePreviewOffer,
  FilePreviewSubject,
} from "../../contracts/plugins/pluginViews";
import type { JsonValue } from "../../contracts/plugins/pluginSettings";
import { MAX_PLUGIN_VIEW_OPERATION_REPLY_BYTES } from "../../contracts/plugins/pluginViews";
import type { TrustedRouteClient } from "../transport/trustedRouteClient";

const MAX_RESPONSE_BYTES = 8 * 1_024 * 1_024;
// ADR-153 caps declarations at sixteen per manifest; Core's activated catalog
// is independently bounded across all installed plugin releases.
const MAX_VIEW_TYPES = 512;
const MAX_RECORD_TYPES = 8;
const MAX_ASSETS = 2;
const MAX_APP_ASSET_BYTES = 16 * 1_024 * 1_024;
const FILE_ACCESS = new Set<PluginViewFileAccess>(["open", "save", "export"]);
const MAX_SCRIPT_BYTES = 4 * 1_024 * 1_024;
const MAX_STYLE_BYTES = 1 * 1_024 * 1_024;
const MAX_PATH_LENGTH = 1_024;
const ROUTE_ID = /^[a-z0-9](?:[a-z0-9._-]{0,254})$/;
// Match Core's versioned declaration identity, including underscore segments.
const VIEW_TYPE_ID = /^(?=.{1,255}$)[a-z][a-z0-9_]*(?:\.[a-z][a-z0-9_]*)*\.v[1-9][0-9]*$/;
const SHA256_DIGEST = /^sha256:[0-9a-f]{64}$/;
const ASSET_ROLES = new Set<PluginViewAssetRole>(["script", "style", "worker", "data"]);
const RECORD_OPERATIONS = new Set<PluginViewRecordOperation>([
  "query",
  "read",
  "present_create",
  "present_update",
  "present_delete",
  "propose_update",
]);

export function createPluginViewOperations(
  client: TrustedRouteClient,
): PluginViewOperations {
  let currentViews = new Map<string, PluginViewTypeDescriptor>();

  const operations: PluginViewOperations = {
    async listFilePreviews({ conversationId, turnIds, signal }) {
      const response = requireRecord(await client.post("/api/v1/plugin-view-file-previews", {
        body: { conversation_id: conversationId, turn_ids: turnIds }, signal, maxResponseBytes: MAX_RESPONSE_BYTES,
      }), "File preview offers");
      requireKeys(response, ["schema_version", "items"]);
      if (response.schema_version !== 1) throw new TypeError("Invalid preview offers.");
      const items = requireArray(response.items, 64, "File previews").map((value): PluginFilePreviewOffer => {
        const item = requireRecord(value, "File preview");
        requireKeys(item, ["conversation_id", "turn_id", "version_id", "name", "media_type", "size_bytes", "sha256", "captured_at", "view"]);
        const view = parseViewType(item.view);
        const subject = view.fileSubject;
        const turnId = requireRouteId(item.turn_id, "Turn identity");
        const name = requireText(item.name, 1, 255, "File name");
        if (!subject || view.bridgeVersion !== 7 || item.conversation_id !== conversationId || !turnIds.includes(turnId) ||
            /[/\\\x00-\x1f\x7f]/.test(name) || item.media_type !== subject.mediaType ||
            !subject.extensions.some(ext => name.toLowerCase().endsWith(ext))) throw new TypeError("File preview does not match its declaration.");
        return { conversationId, turnId, versionId: requireRouteId(item.version_id, "Version identity"), name, mediaType: subject.mediaType,
          sizeBytes: requireInteger(item.size_bytes, subject.magic.length, subject.maxBytes, "Preview size"),
          sha256: requireMatchingText(item.sha256, /^[0-9a-f]{64}$/, "File digest"),
          capturedAt: requireUnpaddedUtf8Text(item.captured_at, 1, 64, "Capture time"), view };
      });
      requireUnique(items.map(item => item.versionId), "Duplicate file previews.");
      return items;
    },
    async readFilePreview({ offer, signal }) {
      const view = requireCurrentView(offer.view, currentViews);
      if (view.bridgeVersion !== 7 || !view.fileSubject || !client.postJsonBinary) throw new TypeError("File preview is unavailable.");
      const { name, mediaType, sizeBytes, sha256, capturedAt } = offer;
      const response = await client.postJsonBinary("/api/v1/plugin-view-file-previews/read", {
        body: { conversation_id: offer.conversationId, turn_id: offer.turnId, version_id: offer.versionId, sha256,
          view: { declaring_plugin_id: view.declaringPluginId, plugin_version: view.pluginVersion, view_type_id: view.viewTypeId,
            declaration_digest: view.declarationDigest, manifest_digest: view.manifestDigest,
            activation_lifecycle_revision: view.activationLifecycleRevision, runtime_artifact_revision: view.runtimeArtifactRevision } },
        signal, maxResponseBytes: sizeBytes,
      });
      if (response.size !== sizeBytes || sizeBytes > view.fileSubject.maxBytes) throw new TypeError("File preview size changed.");
      const bytes = new Uint8Array(await response.arrayBuffer());
      const actual = new Uint8Array(await crypto.subtle.digest("SHA-256", bytes));
      if (Array.from(actual, b => b.toString(16).padStart(2, "0")).join("") !== sha256 ||
          !new TextEncoder().encode(view.fileSubject.magic).every((b, i) => b === bytes[i])) {
        throw new TypeError("File preview content changed.");
      }
      return { name, mediaType, sizeBytes, sha256, capturedAt, blob: response.slice(0, sizeBytes, mediaType) };
    },
    async listPluginViewToolResults(options): Promise<readonly PluginToolResultOffer[]> {
      const response = requireRecord(await client.get(`/api/v1/plugin-view-results?conversation_id=${encodeURIComponent(options.conversationId)}`, {
        signal: options.signal, maxResponseBytes: 256 * 1024,
      }), "Tool-result offers");
      requireKeys(response, ["schema_version", "items"]);
      if (response.schema_version !== 1) throw new TypeError("Invalid tool-result offers.");
      const items = requireArray(response.items, 3, "Tool-result offers").map(value => {
        const item = requireRecord(value, "Tool-result offer");
        requireKeys(item, ["result_id", "conversation_id", "turn_id", "captured_at", "source_binding_digest", "view"], ["focus_version_id"]);
        const focusVersionId = item.focus_version_id === undefined ? undefined :
          requireUnpaddedUtf8Text(item.focus_version_id, 1, 512, "Feedback context version");
        if (focusVersionId !== undefined && !focusVersionId.startsWith(`${options.conversationId}@messages:`))
          throw new TypeError("Foreign feedback context.");
        const view = parseViewType(item.view);
        if (view.bridgeVersion !== 4 || item.conversation_id !== options.conversationId) throw new TypeError("Foreign tool-result offer.");
        currentViews.set(viewKey(view), view);
        return { ...(focusVersionId === undefined ? {} : { focusVersionId }),
          sourceBindingDigest: requireDigest(item.source_binding_digest, "Source binding digest"),
          resultId: requireRouteId(item.result_id, "Result identity"),
          conversationId: options.conversationId, turnId: requireRouteId(item.turn_id, "Turn identity"),
          capturedAt: requireUnpaddedUtf8Text(item.captured_at, 1, 64, "Capture time"), view };
      });
      requireUnique(items.map(item => item.resultId), "Duplicate tool-result offer.");
      return items;
    },
    async readPluginViewToolResult(options) {
      const view = requireCurrentView(options.offer.view, currentViews);
      if (view.bridgeVersion !== 4) throw new TypeError("Invalid tool-result renderer.");
      const response = requireRecord(await client.post("/api/v1/plugin-view-results/read", {
        body: { conversation_id: options.offer.conversationId, result_id: options.offer.resultId,
          ...(options.includeRecordLabels ? { include_record_labels: true } : {}),
          source_binding_digest: options.offer.sourceBindingDigest,
          view: { declaring_plugin_id: view.declaringPluginId, plugin_version: view.pluginVersion,
            view_type_id: view.viewTypeId, declaration_digest: view.declarationDigest, manifest_digest: view.manifestDigest,
            activation_lifecycle_revision: view.activationLifecycleRevision, runtime_artifact_revision: view.runtimeArtifactRevision } },
        signal: options.signal, maxResponseBytes: options.includeRecordLabels ? 52 * 1024 : 40 * 1024,
      }), "Tool-result context");
      const hasLabels = options.includeRecordLabels && "record_labels" in response;
      requireKeys(response, ["schema_version", "subject", "data", ...(hasLabels ? ["record_labels"] : [])]);
      const subject = requireRecord(response.subject, "Tool-result subject");
      requireKeys(subject, ["kind", "result_id", "conversation_id", "turn_id", "captured_at"]);
      if (response.schema_version !== 1 || subject.kind !== "tool_result" || subject.result_id !== options.offer.resultId ||
          subject.conversation_id !== options.offer.conversationId || subject.turn_id !== options.offer.turnId ||
          subject.captured_at !== options.offer.capturedAt) throw new TypeError("Tool-result subject changed.");
      const data = requireRecord(response.data, "Tool-result data");
      if (hasLabels && (!Array.isArray(response.record_labels) || !Array.isArray(data.rows) ||
          response.record_labels.length !== data.rows.length || response.record_labels.length > 50 ||
          response.record_labels.some(label => label !== null && (typeof label !== "string" || !label.length || [...label].length > 256)))) {
        throw new TypeError("Invalid historical record labels.");
      }
      return response as Readonly<Record<string, JsonValue>>;
    },
    async invokePluginViewOperation(options): Promise<PluginViewOperationResult> {
      const view = requireCurrentView(options.view, currentViews);
      if ((view.bridgeVersion !== 2 && view.bridgeVersion !== 3 && !isWorkspaceAppVersion(view.bridgeVersion)) || !view.operationAccess?.some((item) => item.operationId === options.operationId)) {
        return { outcome: "refused" };
      }
      const response = requireRecord(await client.post("/api/v1/plugin-view-operations/invoke", {
        body: {
          declaring_plugin_id: view.declaringPluginId, plugin_version: view.pluginVersion,
          view_type_id: view.viewTypeId, declaration_digest: view.declarationDigest,
          manifest_digest: view.manifestDigest, activation_lifecycle_revision: view.activationLifecycleRevision,
          runtime_artifact_revision: view.runtimeArtifactRevision,
          operation_id: options.operationId, action_id: options.actionId, payload: options.payload,
        }, signal: options.signal, maxResponseBytes: MAX_PLUGIN_VIEW_OPERATION_REPLY_BYTES,
      }), "View operation response");
      if (response.outcome === "completed") {
        requireKeys(response, ["outcome", "result"]);
        return { outcome: "completed", result: response.result as JsonValue };
      }
      requireKeys(response, ["outcome"]);
      if (response.outcome !== "refused" && response.outcome !== "outcome_unknown") throw new TypeError("Invalid view operation outcome.");
      return { outcome: response.outcome };
    },
    async listPluginViewTypes(options = {}): Promise<PluginViewTypeCatalog> {
      const response = await client.get("/api/v1/plugin-view-types", {
        signal: options.signal,
        maxResponseBytes: MAX_RESPONSE_BYTES,
      });
      const catalog = parseCatalog(response);
      currentViews = new Map(
        catalog.viewTypes.map((view) => [viewKey(view), view]),
      );
      return catalog;
    },

    async readPluginViewAsset(options): Promise<PluginViewAssetBytes> {
      const view = requireCurrentView(options.view, currentViews);
      const asset = view.assets.find(
        (candidate) =>
          candidate.role === options.asset.role &&
          candidate.path === options.asset.path,
      );
      if (asset === undefined || !sameAsset(asset, options.asset)) {
        throw new TypeError("Plugin view asset is not in the current catalog.");
      }
      const response = await client.post("/api/v1/plugin-view-assets/read", {
        body: {
          declaring_plugin_id: view.declaringPluginId,
          plugin_version: view.pluginVersion,
          view_type_id: view.viewTypeId,
          declaration_digest: view.declarationDigest,
          manifest_digest: view.manifestDigest,
          activation_lifecycle_revision: view.activationLifecycleRevision,
          runtime_artifact_revision: view.runtimeArtifactRevision,
          asset_role: asset.role,
          ...(asset.resourceId === undefined ? {} : { resource_id: asset.resourceId }),
          path: asset.path,
          size_bytes: asset.sizeBytes,
          content_digest: asset.contentDigest,
        },
        signal: options.signal,
        maxResponseBytes: isWorkspaceAppVersion(view.bridgeVersion) ? Math.ceil(asset.sizeBytes / 3) * 4 + 16_384 : MAX_RESPONSE_BYTES,
      });
      return parseAssetResponse(response, view, asset);
    },
  };
  return Object.freeze(operations);
}

function parseCatalog(value: unknown): PluginViewTypeCatalog {
  const record = requireRecord(value, "Plugin view catalog");
  requireKeys(record, ["schema_version", "view_types"]);
  if (record.schema_version !== 1) {
    throw new TypeError("Plugin view catalog schema version is unsupported.");
  }
  const viewTypes = requireArray(
    record.view_types,
    MAX_VIEW_TYPES,
    "Plugin view types",
  ).map(parseViewType);
  requireUnique(
    viewTypes.map((view) => viewKey(view)),
    "Plugin view catalog contains duplicate identities.",
  );
  return { schemaVersion: 1, viewTypes };
}

function parseViewType(value: unknown): PluginViewTypeDescriptor {
  const record = requireRecord(value, "Plugin view type");
  requireKeys(record, [
    ...(record.bridge_version === 2 || record.bridge_version === 3 || record.bridge_version === 4 || record.bridge_version === 7 || isWorkspaceAppVersion(record.bridge_version) ? ["bridge_version", "placement", "operation_access"] : []),
    ...(record.bridge_version === 3 || record.bridge_version === 7 ? ["subject_access"] : []),
    ...(record.bridge_version === 6 ? ["agent_access"] : []),
    ...(record.bridge_version === 4 ? ["tool_result_access"] : []),
    ...(isWorkspaceAppVersion(record.bridge_version) ? ["file_access", "worker_access"] : []),
    "declaring_plugin_id",
    "plugin_name",
    "plugin_version",
    "view_type_id",
    "title",
    "description",
    "declaration_digest",
    "manifest_digest",
    "activation_lifecycle_revision",
    "runtime_artifact_revision",
    "assets",
    "record_access",
  ]);
  const assets = requireArray(record.assets, isWorkspaceAppVersion(record.bridge_version) ? 34 : MAX_ASSETS, "Plugin view assets")
    .map(value => parseAssetDescriptor(value, isWorkspaceAppVersion(record.bridge_version)));
  requireUnique(
    assets.map((asset) => asset.resourceId === undefined ? asset.role : `resource:${asset.resourceId}`),
    "Plugin view contains duplicate asset roles.",
  );
  if (isWorkspaceAppVersion(record.bridge_version)) requireUnique(assets.map(asset => asset.path), "Duplicate asset path.");
  if (assets.filter(asset => asset.resourceId !== undefined).length > 32) throw new TypeError("Too many packaged resources.");
  if (assets.filter((asset) => asset.role === "script").length !== 1) {
    throw new TypeError("Plugin view must contain exactly one script asset.");
  }
  const recordAccess = requireArray(
    record.record_access,
    MAX_RECORD_TYPES,
    "Plugin view record access",
  ).map(parseRecordAccess);
  requireUnique(
    recordAccess.map((access) => access.recordTypeId),
    "Plugin view contains duplicate record access.",
  );
  const subjectAccess = record.bridge_version === 3 ? parseSubjectAccess(record, recordAccess) : undefined;
  if (record.bridge_version === 3 && recordAccess.some((access) =>
      access.operations.some((operation) => operation !== "read" && operation !== "propose_update"))) {
    throw new TypeError("Contextual record access is subject-bound.");
  }
  if (recordAccess.some((access) => access.operations.includes("propose_update") &&
      (record.bridge_version !== 3 || record.placement !== "contextual" ||
       !subjectAccess?.some((subject) => subject.recordTypeId === access.recordTypeId)))) {
    throw new TypeError("Record proposals require a declared contextual subject.");
  }
  return {
    ...(record.bridge_version === 2 || record.bridge_version === 3 || record.bridge_version === 4 || record.bridge_version === 7 || isWorkspaceAppVersion(record.bridge_version) ? parseOperationAccess(record) : {}),
    ...(record.bridge_version === 7 ? { fileSubject: parseFileSubject(record) } : {}),
    ...(isWorkspaceAppVersion(record.bridge_version) ? parseAppAccess(record, assets) : {}),
    ...(subjectAccess === undefined ? {} : { subjectAccess }),
    ...(record.bridge_version === 6 ? { agentAccess: parseAgentAccess(record.agent_access) } : {}),
    ...(record.bridge_version === 4 ? { toolResultAccess: parseToolResultAccess(record) } : {}),
    declaringPluginId: requireRouteId(
      record.declaring_plugin_id,
      "Plugin identity",
    ),
    pluginName: requireUnpaddedUtf8Text(record.plugin_name, 1, 128, "Plugin name"),
    pluginVersion: requireUnpaddedUtf8Text(
      record.plugin_version,
      1,
      128,
      "Plugin version",
    ),
    viewTypeId: requireMatchingText(
      record.view_type_id,
      VIEW_TYPE_ID,
      "Plugin view identity",
    ),
    title: requireUnpaddedUtf8Text(record.title, 1, 128, "Plugin view title"),
    description: requireUnpaddedUtf8Text(
      record.description,
      1,
      1_024,
      "Plugin view description",
    ),
    declarationDigest: requireDigest(
      record.declaration_digest,
      "Plugin view declaration digest",
    ),
    manifestDigest: requireDigest(record.manifest_digest, "Plugin manifest digest"),
    activationLifecycleRevision: requireInteger(
      record.activation_lifecycle_revision,
      1,
      Number.MAX_SAFE_INTEGER,
      "Plugin activation lifecycle revision",
    ),
    runtimeArtifactRevision: requireDigest(
      record.runtime_artifact_revision,
      "Plugin runtime artifact revision",
    ),
    assets,
    recordAccess,
  };
}

function parseAgentAccess(value: unknown): NonNullable<PluginViewTypeDescriptor["agentAccess"]> {
  const item = requireRecord(value, "App Agent contracts");
  requireKeys(item, ["describe", "propose"]);
  const describe = requireMatchingText(item.describe, VIEW_TYPE_ID, "Inspection contract");
  const propose = requireMatchingText(item.propose, VIEW_TYPE_ID, "Preview contract");
  if ([describe, propose].some(id => Number(id.slice(id.lastIndexOf(".v") + 2)) > 2_147_483_647)) {
    throw new TypeError("App Agent contract version is out of range.");
  }
  if (describe === propose) throw new TypeError("App Agent contracts must be distinct.");
  return { describe, propose };
}

function parseFileSubject(record: Record<string, unknown>): FilePreviewSubject {
  const [value] = requireArray(record.subject_access, 1, "File type");
  const subject = requireRecord(value, "File type");
  requireKeys(subject, ["kind", "media_type", "extensions", "magic", "max_bytes"]);
  if (subject.kind !== "file_version") throw new TypeError("Invalid preview subject.");
  requireArray(record.operation_access, 0, "Preview operations");
  requireArray(record.record_access, 0, "Preview records");
  const mediaType = requireMatchingText(subject.media_type, /^(?=.{1,127}$)[a-z0-9][a-z0-9.+_-]*\/[a-z0-9][a-z0-9.+_-]*$/, "File type");
  const extensions = requireArray(subject.extensions, 8, "File extensions").map(ext =>
    requireMatchingText(ext, /^(?=.{1,64}$)(?:\.[a-z0-9][a-z0-9_-]*)+$/, "File extension"));
  if (!extensions.length) throw new TypeError("Missing file extension.");
  requireUnique(extensions, "Duplicate file extension.");
  const magic = requireMatchingText(subject.magic, /^[ -~]{1,64}$/, "File signature");
  return { mediaType, extensions, magic, maxBytes: requireInteger(subject.max_bytes, magic.length, MAX_APP_ASSET_BYTES, "Preview size limit") };
}

function parseOperationAccess(record: Record<string, unknown>): Pick<PluginViewTypeDescriptor, "bridgeVersion" | "placement" | "operationAccess"> {
  if (isWorkspaceAppVersion(record.bridge_version) && record.placement !== "workspace") throw new TypeError("App views require workspace placement.");
  const contextual = record.bridge_version === 3 || record.bridge_version === 4 || record.bridge_version === 7;
  if (contextual && record.placement !== "contextual") throw new TypeError("Invalid contextual view placement.");
  if (record.placement !== "workspace" && record.placement !== "system.module" &&
      !(contextual && record.placement === "contextual")) throw new TypeError("Invalid view placement.");
  const declaringPluginId = requireRouteId(record.declaring_plugin_id, "Plugin identity");
  const operations: PluginViewOperation[] = requireArray(record.operation_access, 16, "View operations").map((value) => {
    const item = requireRecord(value, "View operation");
    requireKeys(item, ["operation_id", "provider_id", "capability_name", "contract_reference"]);
    const reference = requireRecord(item.contract_reference, "View operation contract");
    requireKeys(reference, ["steward_plugin_id", "contract_id", "contract_digest"]);
    const providerId = requireRouteId(item.provider_id, "View provider");
    const capabilityName = requireRouteId(item.capability_name, "View capability");
    const contractId = requireRouteId(reference.contract_id, "View contract");
    if (!providerId.startsWith(`${declaringPluginId}.`) || !contractId.startsWith(`${capabilityName}.`)) throw new TypeError("Foreign view operation.");
    return {
      operationId: requireRouteId(item.operation_id, "View operation identity"), providerId, capabilityName,
      contractReference: { stewardPluginId: requireRouteId(reference.steward_plugin_id, "View contract steward"),
        contractId, contractDigest: requireDigest(reference.contract_digest, "View contract digest") },
    };
  });
  requireUnique(operations.map((item) => item.operationId), "Duplicate view operation.");
  return { bridgeVersion: record.bridge_version as PluginViewTypeDescriptor["bridgeVersion"], placement: record.placement as PluginViewTypeDescriptor["placement"], operationAccess: operations };
}

function parseSubjectAccess(record: Record<string, unknown>, recordAccess: readonly PluginViewRecordAccess[]): readonly PluginViewSubjectAccess[] {
  const subjects = requireArray(record.subject_access, MAX_RECORD_TYPES, "View subjects").map((value): PluginViewSubjectAccess => {
    const item = requireRecord(value, "View subject");
    requireKeys(item, ["kind", "record_type_id", "declaration_digest"]);
    if (item.kind !== "domain_record") throw new TypeError("Unsupported view subject.");
    const recordTypeId = requireRouteId(item.record_type_id, "Subject record type");
    const declarationDigest = requireDigest(item.declaration_digest, "Subject declaration digest");
    if (!recordAccess.some((access) => access.recordTypeId === recordTypeId &&
        access.declarationDigest === declarationDigest && access.operations.includes("read"))) {
      throw new TypeError("View subject requires matching record read access.");
    }
    return { kind: "domain_record", recordTypeId, declarationDigest };
  });
  requireUnique(subjects.map((subject) => subject.recordTypeId), "Duplicate view subject.");
  if ((record.placement === "contextual") !== (subjects.length > 0) || subjects.length !== recordAccess.length) {
    throw new TypeError("Contextual view subject scope is invalid.");
  }
  return subjects;
}

function parseAssetDescriptor(value: unknown, app = false): PluginViewAssetDescriptor {
  const record = requireRecord(value, "Plugin view asset");
  const resource = record.role === "worker" || record.role === "data";
  requireKeys(record, ["role", "path", "size_bytes", "content_digest", ...(app && resource ? ["resource_id"] : [])]);
  if (resource && !app) throw new TypeError("Resources require an app view.");
  const role = requireEnum(record.role, ASSET_ROLES, "Plugin view asset role");
  const maximum = role === "style" ? MAX_STYLE_BYTES : app ? MAX_APP_ASSET_BYTES : MAX_SCRIPT_BYTES;
  return {
    role,
    ...(resource ? { resourceId: requireMatchingText(record.resource_id, /^(?=.{1,255}$)[a-z][a-z0-9_]*(?:\.[a-z][a-z0-9_]*)*$/, "Resource identity") } : {}),
    path: requireAssetPath(record.path),
    sizeBytes: requireInteger(
      record.size_bytes,
      role === "data" ? 0 : 1,
      maximum,
      "Plugin view asset size",
    ),
    contentDigest: requireDigest(
      record.content_digest,
      "Plugin view asset digest",
    ),
  };
}

function parseAppAccess(record: Record<string, unknown>, assets: readonly PluginViewAssetDescriptor[]): Pick<PluginViewTypeDescriptor, "fileAccess" | "workerAccess"> {
  const fileAccess = requireArray(record.file_access, 3, "File actions").map(value => requireEnum(value, FILE_ACCESS, "File action"));
  requireUnique(fileAccess, "Duplicate file action.");
  if (typeof record.worker_access !== "boolean" || (!record.worker_access && assets.some(asset => asset.role === "worker")))
    throw new TypeError("Worker resources require explicit admission.");
  return { fileAccess, workerAccess: record.worker_access };
}

function parseRecordAccess(value: unknown): PluginViewRecordAccess {
  const record = requireRecord(value, "Plugin view record access");
  requireKeys(record, ["record_type_id", "declaration_digest", "operations"]);
  const recordOperations = requireArray(
    record.operations,
    RECORD_OPERATIONS.size,
    "Plugin view record operations",
  ).map((operation) =>
    requireEnum(operation, RECORD_OPERATIONS, "Plugin view record operation")
  );
  if (recordOperations.length === 0) {
    throw new TypeError("Plugin view record operations are empty.");
  }
  requireUnique(
    recordOperations,
    "Plugin view record operations contain duplicates.",
  );
  return {
    recordTypeId: requireRouteId(record.record_type_id, "Record type identity"),
    declarationDigest: requireDigest(
      record.declaration_digest,
      "Record declaration digest",
    ),
    operations: recordOperations,
  };
}

function parseAssetResponse(
  value: unknown,
  view: PluginViewTypeDescriptor,
  asset: PluginViewAssetDescriptor,
): PluginViewAssetBytes {
  const record = requireRecord(value, "Plugin view asset response");
  requireKeys(record, [
    "schema_version",
    "declaring_plugin_id",
    "plugin_version",
    "view_type_id",
    "declaration_digest",
    "manifest_digest",
    "activation_lifecycle_revision",
    "runtime_artifact_revision",
    "asset_role",
    ...(asset.resourceId === undefined ? [] : ["resource_id"]),
    "path",
    "size_bytes",
    "content_digest",
    "encoding",
    "bytes_base64",
  ]);
  if (
    record.schema_version !== 1 ||
    record.declaring_plugin_id !== view.declaringPluginId ||
    record.plugin_version !== view.pluginVersion ||
    record.view_type_id !== view.viewTypeId ||
    record.declaration_digest !== view.declarationDigest ||
    record.manifest_digest !== view.manifestDigest ||
    record.activation_lifecycle_revision !== view.activationLifecycleRevision ||
    record.runtime_artifact_revision !== view.runtimeArtifactRevision ||
    record.asset_role !== asset.role ||
    record.resource_id !== asset.resourceId ||
    record.path !== asset.path ||
    record.size_bytes !== asset.sizeBytes ||
    record.content_digest !== asset.contentDigest ||
    record.encoding !== "base64"
  ) {
    throw new TypeError("Plugin view asset response coordinate is inconsistent.");
  }
  const bytesBase64 = requireBase64(record.bytes_base64, asset.sizeBytes);
  return { view, asset, bytesBase64 };
}

function requireCurrentView(
  requested: PluginViewTypeDescriptor,
  current: ReadonlyMap<string, PluginViewTypeDescriptor>,
): PluginViewTypeDescriptor {
  const observed = current.get(viewKey(requested));
  if (observed === undefined || !sameViewCoordinate(observed, requested)) {
    throw new TypeError("Plugin view is not in the current activated catalog.");
  }
  return observed;
}

export function samePluginViewCoordinate(
  left: PluginViewTypeDescriptor,
  right: PluginViewTypeDescriptor,
): boolean {
  return sameViewCoordinate(left, right);
}

function sameViewCoordinate(
  left: PluginViewTypeDescriptor,
  right: PluginViewTypeDescriptor,
): boolean {
  return (
    left.bridgeVersion === right.bridgeVersion &&
    left.agentAccess?.describe === right.agentAccess?.describe &&
    left.agentAccess?.propose === right.agentAccess?.propose &&
    left.placement === right.placement &&
    left.workerAccess === right.workerAccess &&
    JSON.stringify(left.fileAccess) === JSON.stringify(right.fileAccess) &&
    JSON.stringify(left.operationAccess) === JSON.stringify(right.operationAccess) &&
    JSON.stringify(left.subjectAccess) === JSON.stringify(right.subjectAccess) &&
    JSON.stringify(left.fileSubject) === JSON.stringify(right.fileSubject) &&
    JSON.stringify(left.toolResultAccess) === JSON.stringify(right.toolResultAccess) &&
    left.declaringPluginId === right.declaringPluginId &&
    left.pluginVersion === right.pluginVersion &&
    left.viewTypeId === right.viewTypeId &&
    left.declarationDigest === right.declarationDigest &&
    left.manifestDigest === right.manifestDigest &&
    left.activationLifecycleRevision === right.activationLifecycleRevision &&
    left.runtimeArtifactRevision === right.runtimeArtifactRevision &&
    left.assets.length === right.assets.length &&
    left.assets.every((asset, index) => sameAsset(asset, right.assets[index])) &&
    left.recordAccess.length === right.recordAccess.length &&
    left.recordAccess.every((access, index) => {
      const other = right.recordAccess[index];
      return other !== undefined &&
        access.recordTypeId === other.recordTypeId &&
        access.declarationDigest === other.declarationDigest &&
        access.operations.length === other.operations.length &&
        access.operations.every((operation, operationIndex) =>
          operation === other.operations[operationIndex]
        );
    })
  );
}

function sameAsset(
  left: PluginViewAssetDescriptor,
  right: PluginViewAssetDescriptor | undefined,
): boolean {
  return right !== undefined &&
    left.role === right.role &&
    left.resourceId === right.resourceId &&
    left.path === right.path &&
    left.sizeBytes === right.sizeBytes &&
    left.contentDigest === right.contentDigest;
}

export function viewKey(view: Pick<PluginViewTypeDescriptor, "declaringPluginId" | "viewTypeId">): string {
  return JSON.stringify([view.declaringPluginId, view.viewTypeId]);
}

function requireAssetPath(value: unknown): string {
  const path = requireUnpaddedUtf8Text(value, 1, MAX_PATH_LENGTH, "Plugin view asset path");
  if (
    path.startsWith("/") ||
    path.includes("\\") ||
    path.split("/").some((segment) => segment.length === 0 || segment === "." || segment === "..")
  ) {
    throw new TypeError("Plugin view asset path is invalid.");
  }
  return path;
}

function requireBase64(value: unknown, expectedBytes: number): string {
  if (expectedBytes === 0 && value === "") return "";
  if (typeof value !== "string" || value.length === 0 || value.length > Math.ceil(expectedBytes / 3) * 4) {
    throw new TypeError("Plugin view asset bytes are invalid.");
  }
  const padding = value.endsWith("==") ? 2 : value.endsWith("=") ? 1 : 0;
  if (value.length % 4 !== 0 || /[^A-Za-z0-9+/]/.test(value.slice(0, value.length - padding))) {
    throw new TypeError("Plugin view asset bytes are invalid.");
  }
  const decodedLength = (value.length / 4) * 3 - padding;
  if (decodedLength !== expectedBytes) {
    throw new TypeError("Plugin view asset byte length is inconsistent.");
  }
  return value;
}

function requireRecord(value: unknown, label: string): Record<string, unknown> {
  if (typeof value !== "object" || value === null || Array.isArray(value)) {
    throw new TypeError(`${label} is invalid.`);
  }
  return value as Record<string, unknown>;
}

function requireKeys(record: Record<string, unknown>, required: readonly string[], optional: readonly string[] = []): void {
  const allowed = new Set([...required, ...optional]);
  if (
    !required.every((key) => Object.hasOwn(record, key)) ||
    Object.keys(record).some((key) => !allowed.has(key))
  ) {
    throw new TypeError("Plugin view response shape is invalid.");
  }
}

function requireArray(value: unknown, maximum: number, label: string): readonly unknown[] {
  if (!Array.isArray(value) || value.length > maximum) {
    throw new TypeError(`${label} is invalid.`);
  }
  return value;
}

function requireUnique(values: readonly string[], message: string): void {
  if (new Set(values).size !== values.length) throw new TypeError(message);
}

function requireRouteId(value: unknown, label: string): string {
  return requireMatchingText(value, ROUTE_ID, label);
}

function requireDigest(value: unknown, label: string): string {
  return requireMatchingText(value, SHA256_DIGEST, label);
}

function requireMatchingText(value: unknown, pattern: RegExp, label: string): string {
  if (typeof value !== "string" || !pattern.test(value)) {
    throw new TypeError(`${label} is invalid.`);
  }
  return value;
}

function requireEnum<T extends string>(
  value: unknown,
  allowed: ReadonlySet<T>,
  label: string,
): T {
  if (typeof value !== "string" || !allowed.has(value as T)) {
    throw new TypeError(`${label} is invalid.`);
  }
  return value as T;
}

function requireInteger(
  value: unknown,
  minimum: number,
  maximum: number,
  label: string,
): number {
  if (!Number.isSafeInteger(value) || (value as number) < minimum || (value as number) > maximum) {
    throw new TypeError(`${label} is invalid.`);
  }
  return value as number;
}

function requireText(value: unknown, minimum: number, maximum: number, label: string): string {
  if (typeof value !== "string") throw new TypeError(`${label} is invalid.`);
  const scalars = [...value];
  if (scalars.length < minimum || scalars.length > maximum || scalars.some((character) => {
    const codePoint = character.codePointAt(0);
    return codePoint === undefined || (codePoint >= 0xd800 && codePoint <= 0xdfff);
  })) {
    throw new TypeError(`${label} is invalid.`);
  }
  return value;
}

function requireUtf8Text(
  value: unknown,
  minimumBytes: number,
  maximumBytes: number,
  label: string,
): string {
  const result = requireText(value, 1, maximumBytes, label);
  const size = new TextEncoder().encode(result).byteLength;
  if (
    size < minimumBytes ||
    size > maximumBytes ||
    result.normalize("NFC") !== result ||
    /[\p{C}\p{Zl}\p{Zp}]/u.test(result)
  ) {
    throw new TypeError(`${label} is invalid.`);
  }
  return result;
}

function requireUnpaddedUtf8Text(
  value: unknown,
  minimumBytes: number,
  maximumBytes: number,
  label: string,
): string {
  const result = requireUtf8Text(value, minimumBytes, maximumBytes, label);
  if (result.trim() !== result) throw new TypeError(`${label} is invalid.`);
  return result;
}


function parseToolResultAccess(record: Record<string, unknown>): NonNullable<PluginViewTypeDescriptor["toolResultAccess"]> {
  if (record.placement !== "contextual" || !Array.isArray(record.record_access) || record.record_access.length ||
      !Array.isArray(record.operation_access) || record.operation_access.length) throw new TypeError("Invalid tool-result scope.");
  const value = requireRecord(record.tool_result_access, "Tool-result access");
  requireKeys(value, ["provider_id", "capability_name", "contract_reference", "response_field"]);
  const synthetic = { ...record, operation_access: [{ operation_id: "result.read", provider_id: value.provider_id,
    capability_name: value.capability_name, contract_reference: value.contract_reference }] };
  const operation = parseOperationAccess(synthetic).operationAccess![0]!;
  if (operation.contractReference.stewardPluginId !== record.declaring_plugin_id) throw new TypeError("Foreign tool-result contract.");
  return { providerId: operation.providerId, capabilityName: operation.capabilityName,
    contractReference: operation.contractReference, responseField: requireRouteId(value.response_field, "Response field") };
}
