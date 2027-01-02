import type {
  PluginLifecycleMutationOptions,
  PluginLifecycleMutationResult,
  PluginLifecycleOperation,
  PluginLifecycleOperations,
  RuntimeReconciliation,
} from "../../contracts/plugins/pluginLifecycle";
import type { TrustedRouteClient } from "../transport/trustedRouteClient";
import { createSkillOperations } from "../agents/skillsClient";
import { ApiClientError } from "../transport/apiClient";
import { preparationReceipt, validPreparationToken } from "../../contracts/plugins/recordPreparation";

const MAX_RESPONSE_BYTES = 16_384;
const PLUGIN_ID = /^[a-z0-9]+(?:[._-][a-z0-9]+)*$/;
const DIGEST = /^sha256:[0-9a-f]{64}$/;
export const PLUGIN_AGENT_ACTIVITY_CODE = "plugin.agent_activity";
export const PLUGIN_AGENT_ACTIVITY_MESSAGE =
  "Plugins can only be installed, updated, enabled, disabled, activated, or uninstalled " +
  "when there is no agentic activity. Please try again after all agents finish.";

export function createPluginLifecycleOperations(
  client: TrustedRouteClient,
): PluginLifecycleOperations {
  return Object.freeze({
    skills: createSkillOperations(client),
    installPlugin: (options: PluginLifecycleMutationOptions) =>
      mutatePlugin(client, "install", options),
    enablePlugin: (options: PluginLifecycleMutationOptions) =>
      mutatePlugin(client, "enable", options),
    disablePlugin: (options: PluginLifecycleMutationOptions) =>
      mutatePlugin(client, "disable", options),
    uninstallPlugin: (options: PluginLifecycleMutationOptions) =>
      mutatePlugin(client, "uninstall", options),
    activatePlugin: (options: PluginLifecycleMutationOptions) =>
      mutatePlugin(client, "activate", options),
  });
}

async function mutatePlugin(
  client: TrustedRouteClient,
  operation: PluginLifecycleOperation,
  options: PluginLifecycleMutationOptions,
): Promise<PluginLifecycleMutationResult> {
  const pluginId = requirePluginId(options.plugin.pluginId);
  if (options.preparationToken !== undefined && (operation !== "activate" || !validPreparationToken(options.preparationToken))) {
    throw new TypeError("Database preparation requires an activation hold.");
  }
  let response: unknown;
  try {
    response = await client.post(
      `/api/v1/plugins/${encodeURIComponent(pluginId)}/${operation}`,
      {
        body: {
          expected_source_version: options.plugin.sourceVersion,
          expected_source_manifest_digest: options.plugin.sourceManifestDigest,
          expected_lifecycle_version: options.plugin.lifecycleVersion,
          expected_lifecycle_state: options.plugin.lifecycleState,
        },
        signal: options.signal,
        ...(options.preparationToken ? { headers: { "Branespace-Preparation-Token": options.preparationToken }, redirect: "error" } : {}),
        maxResponseBytes: MAX_RESPONSE_BYTES,
        errorDetails: { 422: [PLUGIN_AGENT_ACTIVITY_CODE] },
      },
    );
  } catch (error) {
    if (
      error instanceof ApiClientError &&
      error.status === 422 &&
      error.detailCode === PLUGIN_AGENT_ACTIVITY_CODE
    ) {
      throw new ApiClientError(
        PLUGIN_AGENT_ACTIVITY_MESSAGE, "http", 422, error.detailCode,
      );
    }
    throw error;
  }
  const result = parseMutationResult(response, operation, options.plugin);
  if (result.preparationReceipt && options.preparationToken && result.preparationReceipt.monitorToken !== options.preparationToken) {
    throw new TypeError("Database preparation response does not match this activation.");
  }
  return result;
}

function parseMutationResult(
  value: unknown,
  operation: PluginLifecycleOperation,
  expectedPlugin: PluginLifecycleMutationOptions["plugin"],
): PluginLifecycleMutationResult {
  const record = requireRecord(value);
  const pluginId = requirePluginId(record.plugin_id);
  if (pluginId !== expectedPlugin.pluginId) {
    throw new TypeError("Plugin lifecycle response identity is inconsistent.");
  }

  if (operation === "install") {
    requireExactKeys(record, [
      "plugin_id",
      "name",
      "version",
      "state",
      "enabled",
      "already_installed",
      "release_replaced",
      "runtime_loaded",
      "runtime_reconciliation",
    ]);
    requireString(record.name);
    const version = requireString(record.version);
    if (version !== expectedPlugin.sourceVersion) {
      throw new TypeError("Plugin install source version is inconsistent.");
    }
    const state = requireString(record.state);
    if (state !== "installed" || requireBoolean(record.enabled)) {
      throw new TypeError("Plugin install response state is invalid.");
    }
    const alreadyInstalled = requireBoolean(record.already_installed);
    const releaseReplaced = requireBoolean(record.release_replaced);
    if (releaseReplaced && alreadyInstalled) {
      throw new TypeError("Plugin install replacement state is inconsistent.");
    }
    if (
      (expectedPlugin.installed && alreadyInstalled === releaseReplaced) ||
      (!expectedPlugin.installed && (alreadyInstalled || releaseReplaced))
    ) {
      throw new TypeError("Plugin install response contradicts submitted state.");
    }
    if (requireBoolean(record.runtime_loaded)) {
      throw new TypeError("Plugin install response runtime state is invalid.");
    }
    const runtimeReconciliation = requireRuntimeReconciliation(
      record.runtime_reconciliation,
    );
    requireReconciliationCoherence(releaseReplaced, runtimeReconciliation);
    return {
      operation,
      pluginId,
      version,
      state,
      activated: null,
      alreadyApplied: alreadyInstalled && !releaseReplaced,
      manifestDigest: null,
      runtimeArtifactRevision: null,
      runtimeReconciliation,
      failureCode: null,
      failureDetail: null,
    };
  }

  if (operation === "enable" || operation === "disable" || operation === "uninstall") {
    requireExactKeys(record, [
      "plugin_id",
      "name",
      "version",
      "state",
      "enabled",
      "changed",
      "runtime_reconciliation",
      ...(Object.hasOwn(record, "managed_skill_manifest_digest") ? ["managed_skill_manifest_digest"] : []),
    ]);
    requireString(record.name);
    const version = requireString(record.version);
    if (version !== expectedPlugin.lifecycleVersion) {
      throw new TypeError("Plugin lifecycle version is inconsistent.");
    }
    const enabled = requireBoolean(record.enabled);
    const changed = requireBoolean(record.changed);
    const targetState = ({ enable: "enabled", disable: "disabled", uninstall: null } as const)[operation];
    const state = record.state;
    if (state !== targetState || enabled !== (operation === "enable")) {
      throw new TypeError("Plugin lifecycle response transition is inconsistent.");
    }
    if (
      expectedPlugin.lifecycleState === null ||
      changed !== (expectedPlugin.lifecycleState !== targetState)
    ) {
      throw new TypeError("Plugin lifecycle response change claim is inconsistent.");
    }
    const runtimeReconciliation = requireRuntimeReconciliation(
      record.runtime_reconciliation,
    );
    // Core can remove an inactive installation without replacing the mounted generation.
    const inactiveRemoval = operation === "uninstall" && expectedPlugin.lifecycleState !== "enabled" && !expectedPlugin.runtimeLoaded;
    const skill = verifiedSkillChange(record, expectedPlugin, changed);
    if (!inactiveRemoval || skill) requireReconciliationCoherence(changed && !skill, runtimeReconciliation);
    return {
      operation,
      pluginId,
      version,
      state: targetState,
      activated: null,
      alreadyApplied: !changed,
      manifestDigest: null,
      runtimeArtifactRevision: null,
      runtimeReconciliation,
      failureCode: null,
      failureDetail: null,
    };
  }

  if (Object.hasOwn(record, "preparation_accepted")) {
    const hasMonitor = Object.hasOwn(record, "request_id") || Object.hasOwn(record, "monitor_token");
    requireExactKeys(record, [
      "plugin_id", "name", "version", "manifest_digest",
      "runtime_artifact_revision", "preparation_accepted", "runtime_reconciliation",
      ...(hasMonitor ? ["request_id", "monitor_token"] : []),
    ]);
    requireString(record.name);
    const version = requireString(record.version);
    const manifestDigest = requireNullableDigest(record.manifest_digest);
    const runtimeArtifactRevision = requireNullableDigest(record.runtime_artifact_revision);
    if (version !== expectedPlugin.sourceVersion) {
      throw new TypeError("Plugin preparation source version is inconsistent.");
    }
    if (manifestDigest === null || manifestDigest !== expectedPlugin.sourceManifestDigest) {
      throw new TypeError("Plugin preparation source identity is inconsistent.");
    }
    if (record.preparation_accepted !== true || record.runtime_reconciliation !== "managed_reconnect") {
      throw new TypeError("Plugin preparation acceptance is inconsistent.");
    }
    return {
      operation, pluginId, version, state: null, activated: null,
      preparationAccepted: true, alreadyApplied: false,
      ...(hasMonitor ? { preparationReceipt: preparationReceipt(record.request_id, record.monitor_token) } : {}),
      manifestDigest, runtimeArtifactRevision, runtimeReconciliation: "managed_reconnect",
      failureCode: null, failureDetail: null,
    };
  }

  requireExactKeys(record, [
    "plugin_id",
    "name",
    "version",
    "activated",
    "already_activated",
    "event_appended",
    "manifest_path",
    "manifest_digest",
    "runtime_artifact_revision",
    "failure_code",
    "failure_detail",
    "runtime_reconciliation",
    ...(Object.hasOwn(record, "managed_skill_manifest_digest") ? ["managed_skill_manifest_digest"] : []),
  ]);
  requireString(record.name);
  const version = requireString(record.version);
  const eventAppended = requireBoolean(record.event_appended);
  const manifestPath = requireNullableString(record.manifest_path);
  const activated = requireBoolean(record.activated);
  const alreadyActivated = requireBoolean(record.already_activated);
  const manifestDigest = requireNullableDigest(record.manifest_digest);
  const runtimeArtifactRevision = requireNullableDigest(
    record.runtime_artifact_revision,
  );
  const failureCode = requireNullableString(record.failure_code);
  const failureDetail = requireNullableString(record.failure_detail);
  if (version !== expectedPlugin.sourceVersion) {
    throw new TypeError("Plugin activation source version is inconsistent.");
  }
  if (
    manifestDigest !== null &&
    manifestDigest !== expectedPlugin.sourceManifestDigest
  ) {
    throw new TypeError("Plugin activation source identity is inconsistent.");
  }
  if (activated && (manifestPath === null || manifestDigest === null)) {
    throw new TypeError("Plugin activation identity is invalid.");
  }
  const runtimeReconciliation = requireRuntimeReconciliation(
    record.runtime_reconciliation,
  );
  const changed = activated && !alreadyActivated;
  const skill = verifiedSkillChange(
    record, expectedPlugin, changed && runtimeArtifactRevision !== null && expectedPlugin.lifecycleState === "enabled",
  );
  requireReconciliationCoherence(changed && !skill, runtimeReconciliation);
  if (
    (failureCode === null) !== (failureDetail === null) ||
    (activated &&
      (failureCode !== null ||
        failureDetail !== null ||
        eventAppended === alreadyActivated)) ||
    (!activated &&
      (alreadyActivated ||
        !eventAppended ||
        failureCode === null ||
        failureDetail === null ||
        runtimeArtifactRevision !== null))
  ) {
    throw new TypeError("Plugin activation outcome is inconsistent.");
  }
  if (expectedPlugin.activated && (!activated || !alreadyActivated)) {
    throw new TypeError("Plugin activation response contradicts submitted state.");
  }
  return {
    operation,
    pluginId,
    version,
    state: null,
    activated,
    alreadyApplied: alreadyActivated,
    manifestDigest,
    runtimeArtifactRevision,
    runtimeReconciliation,
    failureCode,
    failureDetail,
  };
}

// Only the lifecycle writer can attest to the reviewed manifest being code-free.
// A plugin name, an unloaded runtime or a lost response conveys no such evidence.
function verifiedSkillChange(
  record: Record<string, unknown>,
  plugin: PluginLifecycleMutationOptions["plugin"],
  changed: boolean,
): boolean {
  if (!Object.hasOwn(record, "managed_skill_manifest_digest")) return false;
  const digest = requireNullableDigest(record.managed_skill_manifest_digest);
  if (
    !changed || !/^local[.]skills[.]s[0-9a-f]{32}$/.test(plugin.pluginId) || plugin.runtimeLoaded ||
    !plugin.installed || !plugin.sourceDiscovered || plugin.sourceVersion !== plugin.lifecycleVersion ||
    digest === null || digest !== plugin.sourceManifestDigest
  ) {
    throw new TypeError("Managed skill receipt does not match the reviewed release.");
  }
  return true;
}

function requireRecord(value: unknown): Record<string, unknown> {
  if (typeof value !== "object" || value === null || Array.isArray(value)) {
    throw new TypeError("Plugin lifecycle response is invalid.");
  }
  return value as Record<string, unknown>;
}

function requireExactKeys(
  record: Record<string, unknown>,
  expected: readonly string[],
): void {
  const actual = Object.keys(record);
  if (
    actual.length !== expected.length ||
    !expected.every((key) => Object.hasOwn(record, key))
  ) {
    throw new TypeError("Plugin lifecycle response shape is invalid.");
  }
}

function requirePluginId(value: unknown): string {
  const pluginId = requireString(value);
  if (!PLUGIN_ID.test(pluginId)) {
    throw new TypeError("Plugin lifecycle identity is invalid.");
  }
  return pluginId;
}

function requireString(value: unknown): string {
  if (
    typeof value !== "string" ||
    value.length < 1 ||
    value.length > 2_048 ||
    value !== value.trim() ||
    value.includes("\0")
  ) {
    throw new TypeError("Plugin lifecycle response string is invalid.");
  }
  return value;
}

function requireNullableString(value: unknown): string | null {
  return value === null ? null : requireString(value);
}

function requireNullableDigest(value: unknown): string | null {
  if (value === null) return null;
  const digest = requireString(value);
  if (!DIGEST.test(digest)) {
    throw new TypeError("Plugin activation digest is invalid.");
  }
  return digest;
}

function requireRuntimeReconciliation(value: unknown): RuntimeReconciliation {
  switch (value) {
    case "not_required":
    case "managed_reconnect":
    case "manual_development_restart":
      return value;
    default:
      throw new TypeError("Plugin runtime reconciliation response is invalid.");
  }
}

function requireReconciliationCoherence(
  required: boolean,
  reconciliation: RuntimeReconciliation,
): void {
  if (
    (required && reconciliation === "not_required") ||
    (!required && reconciliation !== "not_required")
  ) {
    throw new TypeError("Plugin runtime reconciliation response is inconsistent.");
  }
}

function requireBoolean(value: unknown): boolean {
  if (typeof value !== "boolean") {
    throw new TypeError("Plugin lifecycle response boolean is invalid.");
  }
  return value;
}
