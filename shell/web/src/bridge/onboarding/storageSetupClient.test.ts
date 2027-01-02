// @vitest-environment node
import { createCoreStorageOperations, parseCoreStorageInfo } from "./storageSetupClient";
import type { TrustedRouteClient } from "../transport/trustedRouteClient";
import { describe, expect, test, vi } from "vitest";
import { createStorageSetupOperations, parseSetupDestination, parseStorageSetupSnapshot } from "./storageSetupClient";
import type { StorageSetupAuthority } from "./storageSetupAuthority";
import type { StorageSetupChoice, StorageSetupDestination, StorageSetupIntent, StorageSetupSnapshot } from "../../contracts/onboarding/storageSetup";

const id = "10000000-0000-4000-8000-000000000001";
const destination: StorageSetupDestination = { host: "db.example.test", port: 5432, database: "company", namespace: "core",
  runtime_user: "core_runtime", operator_user: "core_operator", tls_root_certificate: "/public/ca.pem", tls_root_sha256: "a".repeat(64) };
const localChoice: StorageSetupChoice = { id: "personal-core.v1", provider_id: "fixture.local", artifact_digest: "a".repeat(64),
  label: "Personal SQLite", engine: "sqlite", destination_kind: "local-path", fields: [], available: true, unavailable_reason: null, is_default: true };
const remoteChoice: StorageSetupChoice = { ...localChoice, id: "managed-core.model-only.v1", provider_id: "fixture.remote", artifact_digest: "b".repeat(64),
  label: "Managed PostgreSQL", engine: "postgresql", destination_kind: "coordinates", is_default: false,
  fields: Object.entries(destination).map(([key, value]) => typeof value === "string"
    ? { key, label: key, kind: "text", default: "", limit: 1024 }
    : { key, label: key, kind: "integer", default: value, minimum: 1, maximum: 65535 }) };
const intent: StorageSetupIntent = { intent_id: id, revision: 1, profile: "managed-core.model-only.v1", engine: "postgresql", state: "planned",
  provider_id: remoteChoice.provider_id, artifact_digest: remoteChoice.artifact_digest,
  credentials: { runtime: "unentered", operator: "unentered" }, destination };
const snapshot: StorageSetupSnapshot = { schema: "branespace.storage_setup.snapshot.v1", generation_id: id, state: "setup",
  profiles: [localChoice, remoteChoice],
  intent, retained_intents: [], recovery: null, operation: { state: "idle", error_code: null } };
function fixture(value: unknown = snapshot) {
  const authority = { generationId: id, expiresAt: "2026-10-05T12:15:00Z", renewalExpiresAt: "2026-10-05T16:00:00Z", canRenew: vi.fn().mockReturnValue(true), renew: vi.fn().mockResolvedValue(undefined), expire: vi.fn(), request: vi.fn().mockResolvedValue(value), dispose: vi.fn() } satisfies StorageSetupAuthority;
  return { authority, operations: createStorageSetupOperations(authority) };
}

describe("pre-Core setup protocol", () => {
  test("explicit renewal updates expiry and only inspects current state", async () => {
    const f = fixture();
    f.authority.renew.mockImplementation(async () => { f.authority.expiresAt = "2026-10-05T12:30:00Z"; });
    expect(await f.operations.renew()).toEqual(parseStorageSetupSnapshot(snapshot, id));
    expect(f.authority.renew).toHaveBeenCalledOnce();
    expect(f.authority.request).toHaveBeenCalledExactlyOnceWith("inspect", {});
    expect(f.operations.expiresAt).toBe("2026-10-05T12:30:00Z");
    f.operations.expire(); expect(f.authority.expire).toHaveBeenCalledOnce();
    f.operations.dispose(); expect(f.authority.dispose).toHaveBeenCalledOnce();
  });
  test("inspection during explicit renewal joins its status read without issuing another renewal", async () => {
    const f = fixture(); let release!: () => void;
    f.authority.renew.mockReturnValue(new Promise<void>(resolve => { release = resolve; }));
    const renewed = f.operations.renew(); const inspected = f.operations.inspect();
    expect(f.authority.renew).toHaveBeenCalledOnce(); expect(f.authority.request).not.toHaveBeenCalled();
    await expect(f.operations.renew()).rejects.toThrow();
    release();
    expect(await inspected).toEqual(await renewed);
    expect(f.authority.renew).toHaveBeenCalledOnce();
    expect(f.authority.request).toHaveBeenCalledExactlyOnceWith("inspect", {});
  });
  test("failed renewal never inspects or repeats database work", async () => {
    const f = fixture(); f.authority.renew.mockRejectedValue(new Error("synthetic renewal failure"));
    await expect(f.operations.renew()).rejects.toThrow();
    expect(f.authority.request).not.toHaveBeenCalled();
  });
  test.each(["operator_permissions_required", "runtime_permissions_required", "runtime_permissions_excessive", "namespace_not_empty", "postgresql_version_unsupported", "oracle_version_unsupported", "sqlserver_version_unsupported", "sqlserver_snapshot_isolation_required"])("accepts closed probe diagnostic %s", code => {
    const result = parseStorageSetupSnapshot({ ...snapshot, operation: { state: "unavailable", error_code: code } }, id);
    expect(result.operation.error_code).toBe(code);
  });
  test.each(["ready", "configuration_required", "unavailable"])("preserves optional native indexing fact %s only after settlement", state => {
    const native_index = { state, guidance: "oracle_vector_pool" };
    const operation = { state: "completed", error_code: null, connection_test_id: id, native_index };
    expect(parseStorageSetupSnapshot({ ...snapshot, operation }, id).operation.native_index).toEqual(native_index);
    for (const unsettled of ["idle", "running", "unavailable", "outcome_unknown"]) {
      expect(() => parseStorageSetupSnapshot({ ...snapshot, operation: { ...operation, state: unsettled } }, id)).toThrow();
    }
    expect(() => parseStorageSetupSnapshot({ ...snapshot, operation: { ...operation, error_code: "setup_recovery_required" } }, id)).toThrow();
  });
  test("unreported, unreadable and malformed facts cannot become native readiness", () => {
    for (const optional of [{}, { native_index: null }]) {
      expect(parseStorageSetupSnapshot({ ...snapshot, operation: { state: "completed", error_code: null, ...optional } }, id).operation.native_index).toBeUndefined();
    }
    for (const native_index of [
      { state: "unknown", guidance: "oracle_vector_pool" }, { state: "ready", guidance: "execute SQL" },
      { state: "ready", guidance: "oracle_vector_pool", detail: "private error" }, { state: "ready" }, [],
    ]) {
      expect(() => parseStorageSetupSnapshot({ ...snapshot, operation: { state: "completed", error_code: null, native_index } }, id)).toThrow();
    }
  });
  test("conditional required fields validate only the active identifier and reject hidden values", () => {
    const fields: StorageSetupChoice["fields"] = [
      { key: "kind", label: "Identifier", kind: "choice", default: "service", choices: [{ value: "service", label: "Service" }, { value: "sid", label: "SID" }] },
      { key: "service", label: "Service", kind: "text", default: "", limit: 255, when: { key: "kind", value: "service" } },
      { key: "sid", label: "SID", kind: "text", default: "", limit: 255, when: { key: "kind", value: "sid" } },
    ];
    for (const value of [{ kind: "service", service: "FREEPDB1", sid: "" }, { kind: "sid", service: "", sid: "FREE" }]) {
      expect(parseSetupDestination(value, fields)).toEqual(value);
      expect(() => parseSetupDestination({ ...value, [value.kind]: "" }, fields)).toThrow();
      expect(() => parseSetupDestination({ ...value, [value.kind === "sid" ? "service" : "sid"]: "ambiguous" }, fields)).toThrow();
    }
  });
  test("connection tests bind provider, destination and both transient passwords to an exact result", async () => {
    const result = { ...snapshot, state: "blank", intent: null,
      operation: { state: "completed", error_code: null, connection_test_id: id } };
    const f = fixture(result);
    const passwords = { runtime: "synthetic-runtime", operator: "synthetic-operator" };
    await f.operations.testConnection(remoteChoice, destination, passwords, id);
    expect(f.authority.request).toHaveBeenCalledExactlyOnceWith("test-connection", {
      profile: remoteChoice.id, provider_id: remoteChoice.provider_id, artifact_digest: remoteChoice.artifact_digest,
      destination, passwords, test_id: id,
    });
    expect(() => f.operations.testConnection(localChoice, destination, passwords, id)).toThrow();
    expect(() => f.operations.testConnection(remoteChoice, destination, { ...passwords, operator: "" }, id)).toThrow();
    expect(() => f.operations.testConnection(remoteChoice, destination, passwords, "invalid")).toThrow();
    for (const operation of [{ state: "completed", error_code: null }, { ...result.operation, connection_test_id: "20000000-0000-4000-8000-000000000002" }]) {
      const wrong = fixture({ ...result, operation });
      await expect(wrong.operations.testConnection(remoteChoice, destination, passwords, id)).rejects.toMatchObject({ uncertain: true });
      expect(wrong.authority.request).toHaveBeenCalledOnce();
    }
  });
  test("accepts bounded adapter guidance and rejects executable or malformed metadata", () => {
    const field = { ...remoteChoice.fields[0], help: "Provided by the database administrator.", section: "accounts" };
    const withField = (value: unknown) => ({ ...snapshot, profiles: [localChoice, { ...remoteChoice, fields: [value] }] });
    const parsed = parseStorageSetupSnapshot(withField(field), id);
    expect(parsed.profiles[1].fields[0].help).toBe(field.help);
    expect(parsed.profiles[1].fields[0].section).toBe("accounts");
    for (const invalid of [{ ...field, help: "x".repeat(1025) }, { ...field, help: "two\nlines" }, { ...field, section: "run-code" }, { ...field, script: "execute()" }]) {
      expect(() => parseStorageSetupSnapshot(withField(invalid), id)).toThrow();
    }
  });
  test("uses exact non-secret preparation and revision-bound Create shapes", async () => {
    const f = fixture();
    await f.operations.inspect(); expect(f.authority.request).toHaveBeenLastCalledWith("inspect", {});
    await f.operations.prepare(remoteChoice, destination);
    expect(f.authority.request).toHaveBeenLastCalledWith("prepare", { profile: intent.profile, provider_id: intent.provider_id, artifact_digest: intent.artifact_digest, destination });
    await f.operations.create(intent, { runtime: "synthetic-one", operator: "synthetic-two" });
    expect(f.authority.request).toHaveBeenLastCalledWith("create", { intent_id: id, expected_revision: 1,
      passwords: { runtime: "synthetic-one", operator: "synthetic-two" } });
    for (const action of ["reconcile", "cleanup", "abandon"] as const) {
      await f.operations[action](intent); expect(f.authority.request).toHaveBeenLastCalledWith(action, { intent_id: id, expected_revision: 1 });
    }
    await f.operations.maintain("b".repeat(64));
    expect(f.authority.request).toHaveBeenLastCalledWith("maintain", { expected_binding_digest: "b".repeat(64) });
  });
  test("does not accept another password for a possibly written credential", () => {
    const f = fixture();
    expect(() => f.operations.create({ ...intent, credentials: { runtime: "write_entered", operator: "unentered" } },
      { runtime: "must-not-overwrite", operator: "synthetic" })).toThrow();
    expect(() => f.operations.create(intent, { runtime: "synthetic" })).toThrow();
    expect(() => f.operations.create(intent, { runtime: "\0", operator: "synthetic" })).toThrow();
    expect(f.authority.request).not.toHaveBeenCalled();
  });
  test("personal SQLite prepares and creates without any credential field", async () => {
    const f = fixture();
    const personal = { ...intent, profile: localChoice.id, engine: localChoice.engine, provider_id: localChoice.provider_id, artifact_digest: localChoice.artifact_digest, credentials: {}, destination: null };
    await f.operations.prepare(localChoice, null); await f.operations.create(personal, {});
    expect(f.authority.request).toHaveBeenLastCalledWith("create", { intent_id: id, expected_revision: 1, passwords: {} });
    expect(() => f.operations.prepare(localChoice, destination)).toThrow();
    expect(parseStorageSetupSnapshot({ ...snapshot, intent: personal, profiles: [snapshot.profiles[0]] }, id).profiles).toHaveLength(1);
  });
  test("personal PostgreSQL has its own catalog choice without a separate deployment profile", async () => {
    const personal = { ...intent, profile: "personal-core.v1" as const };
    const choice = { ...remoteChoice, id: personal.profile, label: "Personal PostgreSQL" };
    const value = { ...snapshot, intent: personal, profiles: [...snapshot.profiles,
      choice], recovery: { profile: personal.profile, engine: "postgresql", provider_id: personal.provider_id, artifact_digest: personal.artifact_digest, binding_digest: "a".repeat(64) } };
    const f = fixture(value);
    expect(parseStorageSetupSnapshot(value, id).profiles).toHaveLength(3);
    await f.operations.prepare(choice, destination);
    expect(f.authority.request).toHaveBeenLastCalledWith("prepare", { profile: personal.profile, provider_id: personal.provider_id, artifact_digest: personal.artifact_digest, destination });
    await f.operations.create(personal, { runtime: "synthetic-one", operator: "synthetic-two" });
    expect(f.authority.request).toHaveBeenLastCalledWith("create", { intent_id: id, expected_revision: 1, passwords: { runtime: "synthetic-one", operator: "synthetic-two" } });
    expect(() => f.operations.prepare(choice, null)).toThrow();
  });
  test.each([
    { ...snapshot, generation_id: "20000000-0000-4000-8000-000000000002" },
    { ...snapshot, password: "forbidden" }, { ...snapshot, profiles: [...snapshot.profiles, snapshot.profiles[0]] },
    { ...snapshot, intent: { ...intent, credential_ref: "forbidden" } },
    { ...snapshot, intent: { ...intent, credentials: { ...intent.credentials, bearer: "forbidden" } } },
    { ...snapshot, intent: { ...intent, revision: true } },
    { ...snapshot, intent: { ...intent, provider_id: "injected/provider" } },
    { ...snapshot, intent: { ...intent, profile: "personal-core.v1", credentials: {} } },
    { ...snapshot, intent: { ...intent, profile: "personal-core.v1", destination: null } },
    { ...snapshot, recovery: { profile: intent.profile, engine: "postgresql", provider_id: intent.provider_id, artifact_digest: "unverified", binding_digest: "a".repeat(64) } },
    { ...snapshot, intent: { ...intent, destination: { ...destination, runtime_secret_ref: "foreign" } } },
    { ...snapshot, profiles: [remoteChoice] },
    { ...snapshot, profiles: [localChoice, { ...remoteChoice, unavailable_reason: "Driver unavailable" }] },
    { ...snapshot, profiles: [localChoice, { ...remoteChoice, available: false, unavailable_reason: "invalid\nreason" }] },
    { ...snapshot, profiles: [localChoice, { ...remoteChoice, fields: [...remoteChoice.fields, remoteChoice.fields[0]] }] },
    { ...snapshot, profiles: [localChoice, { ...remoteChoice, fields: [{ key: "port", label: "Port", kind: "integer", default: 1, minimum: 2, maximum: 5 }] }] },
    { ...snapshot, retained_intents: [intent] },
    { ...snapshot, retained_intents: [{ ...intent, state: "abandoned" }] },
    { ...snapshot, operation: { state: "outcome_unknown", error_code: "private underlying error" } },
  ])("rejects mismatched, expanded or ambiguous inspection state", value => {
    expect(() => parseStorageSetupSnapshot(value, id)).toThrow();
  });
  test("unavailable adapters retain their explanation and cannot prepare storage", async () => {
    const unavailable = { ...remoteChoice, available: false, unavailable_reason: "Requires a database driver on the computer running Core." };
    const f = fixture({ ...snapshot, profiles: [localChoice, unavailable] });
    const result = await f.operations.inspect();
    expect(result.profiles[1].unavailable_reason).toBe(unavailable.unavailable_reason);
    f.authority.request.mockClear();
    expect(() => f.operations.prepare(result.profiles[1], destination)).toThrow();
    expect(f.authority.request).not.toHaveBeenCalled();
  });
  test("same-engine adapters remain distinct and their declared fields bound preparation", async () => {
    const custom: StorageSetupChoice = { ...remoteChoice, id: "personal-core.v1", provider_id: "fixture.remote.custom", label: "Custom adapter",
      fields: [{ key: "endpoint", label: "Endpoint", kind: "text", default: "", limit: 20 },
        { key: "partition", label: "Partition", kind: "integer", default: 0, minimum: 0, maximum: 9 }] };
    const f = fixture({ ...snapshot, profiles: [...snapshot.profiles, custom] });
    expect((await f.operations.inspect()).profiles).toHaveLength(3);
    await f.operations.prepare(custom, { endpoint: "internal", partition: 0 });
    expect(f.authority.request).toHaveBeenLastCalledWith("prepare", { profile: custom.id, provider_id: custom.provider_id,
      artifact_digest: custom.artifact_digest, destination: { endpoint: "internal", partition: 0 } });
    f.authority.request.mockClear();
    const invalidDestinations: StorageSetupDestination[] = [{ endpoint: "too-long".repeat(10), partition: 0 }, { endpoint: "internal", partition: 10 },
      { endpoint: "internal", partition: "1" }, { endpoint: "internal", partition: 1, password: "private" }];
    for (const value of invalidDestinations) {
      expect(() => f.operations.prepare(custom, value)).toThrow();
    }
    expect(() => f.operations.prepare({ ...custom, available: false }, { endpoint: "internal", partition: 0 })).toThrow();
    expect(f.authority.request).not.toHaveBeenCalled();
  });
  test("malformed mutation acknowledgement is uncertain and never retried", async () => {
    const f = fixture({ ...snapshot, password: "forbidden" });
    await expect(f.operations.create(intent, { runtime: "synthetic-one", operator: "synthetic-two" })).rejects.toMatchObject({ uncertain: true });
    expect(f.authority.request).toHaveBeenCalledOnce();
  });
  test("Continue targets exactly one ready identity and drops setup authority only after its receipt", async () => {
    const f = fixture({ schema: "branespace.storage_setup.continue.v1", generation_id: id, state: "personal_handoff_requested" });
    await f.operations.continueToCore({ intent_id: id, expected_revision: 4 });
    expect(f.authority.request).toHaveBeenLastCalledWith("continue", { intent_id: id, expected_revision: 4 });
    expect(f.authority.dispose).toHaveBeenCalledOnce();
    const existing = fixture({ schema: "branespace.storage_setup.continue.v1", generation_id: id, state: "personal_handoff_requested" });
    await existing.operations.continueToCore({ expected_binding_digest: "b".repeat(64) });
    expect(existing.authority.request).toHaveBeenLastCalledWith("continue", { expected_binding_digest: "b".repeat(64) });
    const invalid = fixture();
    await expect(invalid.operations.continueToCore({ intent_id: id, expected_revision: 4, expected_binding_digest: "b".repeat(64) })).rejects.toThrow();
    expect(invalid.authority.request).not.toHaveBeenCalled();
  });
  test("an ambiguous Continue receipt cannot be treated as a successful handoff", async () => {
    const f = fixture({ schema: "branespace.storage_setup.continue.v1", generation_id: id, state: "personal_handoff_requested", authority_token: "forbidden" });
    await expect(f.operations.continueToCore({ expected_binding_digest: "b".repeat(64) })).rejects.toMatchObject({ uncertain: true });
    expect(f.authority.request).toHaveBeenCalledOnce(); expect(f.authority.dispose).not.toHaveBeenCalled();
  });
});


describe("running Core storage inspection", () => {
  const info = { engine: "oracle", provider_id: "fixture.oracle", profile: "personal-core.v1", available: true,
    home: "/example/home", store_id: id, history_id: id, selection_revision: 1,
    details: [{ label: "Oracle SID", value: "FREE", help: "Oracle instance identifier." }] };
  test("normal authority exposes only a bounded parameterless read", async () => {
    const get = vi.fn().mockResolvedValue(info);
    const operations = createCoreStorageOperations({ get } as unknown as TrustedRouteClient);
    const signal = new AbortController().signal;
    expect(await operations.inspect({ signal })).toEqual(info);
    expect(get).toHaveBeenCalledExactlyOnceWith("/api/v1/core-storage", { signal, maxResponseBytes: 32_768 });
    expect(Object.keys(operations)).toEqual(["inspect"]);
  });
  test("rejects malformed responses and undeclared or secret fields", () => {
    for (const value of [{ ...info, available: "true" }, { ...info, runtime_secret_ref: "private" },
      { ...info, details: [{ ...info.details[0], password: "private" }] }, { ...info, selection_revision: 0 }]) {
      expect(() => parseCoreStorageInfo(value)).toThrow("Core storage details are invalid.");
    }
  });
});
