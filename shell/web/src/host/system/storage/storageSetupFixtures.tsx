import { onCleanup } from "solid-js";
import { render } from "solid-js/web";
import { vi } from "vitest";
import type { StorageSetupChoice, StorageSetupIntent, StorageSetupOperations, StorageSetupSnapshot } from "../../../contracts/onboarding/storageSetup";
import { StorageSetup } from "./StorageSetup";

export const generationId = "10000000-0000-4000-8000-000000000001";
export const localChoice: StorageSetupChoice = { id: "personal-core.v1", provider_id: "branespace.storage.sqlite.bundled", artifact_digest: "a".repeat(64),
  label: "Personal SQLite", engine: "sqlite", destination_kind: "local-path", fields: [], available: true, unavailable_reason: null, is_default: true };
export const remoteChoice: StorageSetupChoice = { ...localChoice, provider_id: "branespace.storage.postgresql.bundled", artifact_digest: "b".repeat(64),
  label: "Personal PostgreSQL", engine: "postgresql", destination_kind: "coordinates", is_default: false,
  fields: [
    { key: "host", label: "Database host", kind: "text", default: "", limit: 253 },
    { key: "port", label: "Database port", kind: "integer", default: 5432, minimum: 1, maximum: 65535 },
    ...["database", "namespace", "runtime_user", "operator_user"].map(key =>
      ({ key, label: key.replaceAll("_", " "), kind: "text" as const, default: "", limit: 1024 })),
    { key: "transport", label: "Connection security", kind: "choice", default: "tls", section: "security", choices: [
      { value: "tls", label: "TLS · verify server identity" }, { value: "local-tcp", label: "Local TCP · this computer only" }] },
    { key: "tls_ca_certificate", label: "Custom CA certificate (optional)", kind: "certificate", default: "", limit: 24576, optional: true, section: "security", when: { key: "transport", value: "tls" } },
  ] };
export const personal: StorageSetupIntent = { intent_id: generationId, revision: 1, profile: "personal-core.v1", engine: localChoice.engine,
  provider_id: localChoice.provider_id, artifact_digest: localChoice.artifact_digest, state: "planned", credentials: {}, destination: null };
export const managed: StorageSetupIntent = { ...personal, profile: "managed-core.model-only.v1", engine: remoteChoice.engine,
  provider_id: remoteChoice.provider_id, artifact_digest: remoteChoice.artifact_digest, credentials: { runtime: "unentered", operator: "unentered" },
  destination: { host: "db.example.test", port: 5432, database: "company", namespace: "core", runtime_user: "core_runtime", operator_user: "core_operator", transport: "tls", tls_ca_certificate: "" } };
export const personalPostgresql: StorageSetupIntent = { ...managed, profile: "personal-core.v1" };
export const blank: StorageSetupSnapshot = { schema: "branespace.storage_setup.snapshot.v1", generation_id: generationId, state: "blank",
  profiles: [localChoice, remoteChoice, { ...remoteChoice, id: "managed-core.model-only.v1", label: "Managed PostgreSQL" }],
  intent: null, retained_intents: [], recovery: null, operation: { state: "idle", error_code: null } };
export const prepared = (intent = personal): StorageSetupSnapshot => ({ ...blank, state: "setup", intent });
export const operations = (initial = blank) => ({
  expiresAt: new Date(Date.now() + 900_000).toISOString(),
  renewalExpiresAt: new Date(Date.now() + 4 * 60 * 60_000).toISOString(),
  canRenew: vi.fn<StorageSetupOperations["canRenew"]>().mockReturnValue(true),
  renew: vi.fn<StorageSetupOperations["renew"]>().mockResolvedValue(initial),
  expire: vi.fn<StorageSetupOperations["expire"]>(),
  inspect: vi.fn<StorageSetupOperations["inspect"]>().mockResolvedValue(initial),
  prepare: vi.fn<StorageSetupOperations["prepare"]>().mockResolvedValue(prepared()),
  testConnection: vi.fn<StorageSetupOperations["testConnection"]>().mockImplementation(async (_choice, _destination, _passwords, id) =>
    ({ ...blank, operation: { state: "completed", error_code: null, connection_test_id: id } })),
  create: vi.fn<StorageSetupOperations["create"]>().mockResolvedValue({ ...prepared(), state: "personal_ready", intent: { ...personal, state: "published", revision: 4 } }),
  reconcile: vi.fn<StorageSetupOperations["reconcile"]>().mockResolvedValue(prepared()),
  cleanup: vi.fn<StorageSetupOperations["cleanup"]>().mockResolvedValue(prepared()),
  abandon: vi.fn<StorageSetupOperations["abandon"]>().mockResolvedValue(blank), dispose: vi.fn(),
  maintain: vi.fn<StorageSetupOperations["maintain"]>().mockResolvedValue(blank),
  continueToCore: vi.fn<StorageSetupOperations["continueToCore"]>().mockResolvedValue(undefined),
} satisfies StorageSetupOperations);
export const disposers: (() => void)[] = [];
export function mount(api?: StorageSetupOperations) {
  const host = document.createElement("div"); document.body.append(host);
  const dispose = render(() => { onCleanup(() => api?.dispose()); return <StorageSetup operations={api} />; }, host);
  disposers.push(dispose); return dispose;
}
export function button(label: string): HTMLButtonElement {
  const found = Array.from(document.querySelectorAll<HTMLButtonElement>("button")).find(item => item.textContent?.trim() === label || item.getAttribute("aria-label") === label);
  if (!found) throw new Error(`Missing button: ${label}`); return found;
}
export function input(label: string): HTMLInputElement {
  const found = Array.from(document.querySelectorAll("label")).find(item => item.textContent === label);
  if (!found) throw new Error(`Missing input label: ${label}`);
  return document.getElementById(found.htmlFor) as HTMLInputElement;
}
export function type(label: string, value: string) { const field = input(label); field.value = value; field.dispatchEvent(new Event("input", { bubbles: true })); }
export function deferred<T>() { let resolve!: (value: T) => void; let reject!: (error: unknown) => void;
  const promise = new Promise<T>((yes, no) => { resolve = yes; reject = no; }); return { promise, resolve, reject }; }
