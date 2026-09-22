import type { DomainRecordAuthority, DomainRecordAuthorityDisclosureCode, DomainRecordAuthorityMode } from "../../../contracts/records/domainRecordAuthorities";

export const DISCLOSURES: Readonly<
  Record<
    DomainRecordAuthorityDisclosureCode,
    { readonly title: string; readonly detail: string }
  >
> = Object.freeze({
  remote_canonical_ownership: {
    title: "Remote canonical ownership",
    detail:
      "In remote mode, the configured external service is the only canonical store for these records.",
  },
  user_owned_remote_egress: {
    title: "Record data leaves this device",
    detail:
      "Record content is sent to the user-configured remote service when this mode is active.",
  },
  remote_record_mutation: {
    title: "Remote records can change",
    detail:
      "Creates, full replacements, and logical deletes mutate the remote dataset.",
  },
  no_synchronization: {
    title: "No synchronization or fallback",
    detail:
      "Branespace does not mirror, merge, synchronize, or silently fall back to local records.",
  },
  dataset_switch: {
    title: "Switching changes the visible dataset",
    detail:
      "Changing modes copies or deletes nothing. Returning to a mode reveals the records already owned there.",
  },
});

export const CONNECTION_BLOCKER_CODES = new Set([
  "connection_required",
  "connection_unavailable",
  "credential_required",
]);

export function canAuthorizeExternal(mode: DomainRecordAuthorityMode): boolean {
  return (
    mode.kind === "external_provider" &&
    (mode.ready ||
      mode.blockerCodes.every((code) => code === "authorization_required"))
  );
}

export function selectedModeLabel(authority: DomainRecordAuthority): string {
  const mode = authority.modes.find(
    (candidate) => candidate.modeId === authority.selectedModeId,
  );
  if (mode?.kind === "external_provider") return "Remote records";
  if (mode?.kind === "plugin_local_provider") return "Plugin-local records";
  return "Local records";
}

export function resolvedModuleName(
  candidate: string | undefined,
  pluginId: string,
): string | undefined {
  const normalized = candidate?.trim();
  return normalized && normalized !== pluginId ? normalized : undefined;
}

export function modeLabel(mode: DomainRecordAuthorityMode): string {
  switch (mode.kind) {
    case "core_local":
      return "Local records";
    case "plugin_local_provider":
      return "Plugin-local records";
    case "external_provider":
      return "Remote records";
    default:
      return unreachableAuthorityModeKind(mode.kind);
  }
}

export function authorityModeKey(pluginId: string, modeId: string): string {
  return `${pluginId}\0${modeId}`;
}

export function blockerMessage(code: string): string {
  const messages: Readonly<Record<string, string>> = {
    settings_required: "Save this module's settings first.",
    authorization_required: "Authorize the exact current remote scope below.",
    connection_required: "Configure a usable default connection first.",
    connection_unavailable: "The configured default connection is unavailable.",
    credential_required: "Configure every required connection credential first.",
    runtime_unavailable:
      "Restart Branespace so the exact activated runtime is available.",
    release_mismatch:
      "The installed module release does not match the active runtime.",
  };
  return messages[code] ?? `${humanizeCode(code)} is not ready.`;
}

export function pluginLocalBlockerMessage(code: string): string {
  const messages: Readonly<Record<string, string>> = {
    settings_required: "Save this module's settings first.",
    runtime_unavailable: "The exact plugin-local runtime is unavailable.",
    release_mismatch: "The installed module release does not match the active runtime.",
  };
  return messages[code] ?? `${humanizeCode(code)} is not ready.`;
}

export function unreachableAuthorityModeKind(value: never): never {
  throw new TypeError(
    `Unsupported domain-record authority kind: ${String(value)}`,
  );
}

export function humanizeCode(code: string): string {
  const words = code.replaceAll(/[._-]+/g, " ");
  return `${words.slice(0, 1).toUpperCase()}${words.slice(1)}`;
}

