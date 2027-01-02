import { afterEach, beforeEach, describe, expect, test, vi } from "vitest";
import { createHash, webcrypto } from "node:crypto";
import { Show, createSignal, onCleanup } from "solid-js";
import { render } from "solid-js/web";
import { startStorageSetup } from "../../../bootstrap/storageSetupBootstrap";
import { redeemStorageSetupAuthority } from "../../../bridge/onboarding/storageSetupAuthority";
import { createStorageSetupOperations } from "../../../bridge/onboarding/storageSetupClient";
import { readCssSource } from "../../../styles/foundation/cssSource.test.fixture";
import { StorageSetup } from "./StorageSetup";
import type { StorageSetupChoice, StorageSetupSnapshot } from "../../../contracts/onboarding/storageSetup";
import { blank, button, deferred, disposers, input, localChoice, managed, mount, operations, personal, personalPostgresql, prepared, type } from "./storageSetupFixtures";

beforeEach(() => { vi.stubGlobal("ResizeObserver", class { observe() {} unobserve() {} disconnect() {} }); vi.spyOn(window, "scrollTo").mockImplementation(() => {}); });
afterEach(() => { disposers.splice(0).forEach(dispose => dispose()); document.body.replaceChildren(); localStorage.clear(); vi.useRealTimers(); vi.restoreAllMocks(); vi.unstubAllGlobals(); });

function radio(label: string): HTMLInputElement {
  const found = document.querySelector<HTMLInputElement>(`input[type="radio"][aria-label="${label}"]`);
  if (!found) throw new Error(`Missing database choice: ${label}`); return found;
}
async function selectAdapter(label: string) { radio(label).click(); }
async function connectionStep(api = operations()) {
  mount(api); await vi.waitFor(() => expect(radio("Personal PostgreSQL")).toBeTruthy());
  await selectAdapter("Personal PostgreSQL"); button("Next: Connection").click();
  const choice = blank.profiles.find(item => item.label === "Personal PostgreSQL")!;
  for (const field of choice.fields) if (field.kind === "text") type(field.label, String(personalPostgresql.destination![field.key]));
  return choice;
}

describe("native database setup", () => {
  test.each([
    { duringRenewal: false, inspectFails: false },
    { duringRenewal: true, inspectFails: false },
    { duringRenewal: true, inspectFails: true },
  ])("presentation replacement preserves custody (renewing=$duringRenewal, failed inspection=$inspectFails)", async ({ duringRenewal, inspectFails }) => {
    vi.useFakeTimers(); vi.setSystemTime(new Date("2026-10-24T12:00:00Z"));
    const grant = "A".repeat(43); const token = "B".repeat(42) + "A";
    const renewalToken = "C".repeat(42) + "A"; const nextToken = "D".repeat(42) + "A"; const nextRenewal = "E".repeat(42) + "A";
    const payload = { schema: "branespace.storage_setup.authority.v2", scheme: "Bearer", authority_token: token,
      expires_at: "2026-10-24T12:00:01Z", generation_id: blank.generation_id,
      renewal_token: renewalToken, renewal_expires_at: "2026-10-24T16:00:00Z" };
    const response = (value: unknown) => new Response(JSON.stringify(value), { headers: { "Cache-Control": "no-store" } });
    const pendingRenewal = deferred<Response>(); const pendingInspection = deferred<Response>();
    let renewalDispatched = false; let inspectionHeld = false;
    const renewed = () => response({ ...payload, authority_token: nextToken,
      renewal_token: nextRenewal, expires_at: "2026-10-24T12:15:01Z" });
    const fetchImpl = vi.fn<typeof fetch>().mockImplementation(async path => {
      if (path === "/api/v1/storage-setup/authority-handoff") return response(payload);
      if (path === "/api/v1/storage-setup/authority-renew") {
        renewalDispatched = true; return duringRenewal ? pendingRenewal.promise : renewed();
      }
      if (path === "/api/v1/storage-setup/inspect") {
        if (duringRenewal && renewalDispatched && !inspectionHeld) { inspectionHeld = true; return pendingInspection.promise; }
        return response(blank);
      }
      throw new Error("Unexpected setup action");
    });
    const authority = await redeemStorageSetupAuthority({ state: "captured", consume: () => grant }, { fetchImpl });
    const api = createStorageSetupOperations(authority);
    const [view, setView] = createSignal(1);
    const host = document.createElement("div"); document.body.append(host);
    const dispose = render(() => {
      onCleanup(() => api.dispose());
      return <Show when={view()} keyed>{_revision => <StorageSetup operations={api} />}</Show>;
    }, host);
    disposers.push(dispose); await vi.advanceTimersByTimeAsync(0);
    expect(button("Next: Review").disabled).toBe(false);
    setView(2); await vi.advanceTimersByTimeAsync(0);
    expect(authority.canRenew()).toBe(true); expect(button("Next: Review").disabled).toBe(false);
    await vi.advanceTimersByTimeAsync(1000); button("Continue setup").click();
    if (duringRenewal) {
      setView(3); pendingRenewal.resolve(renewed());
      // Let the response replace the proof before the remounted view's old,
      // already-expired timer runs; keep the renewal's status read pending.
      for (let turn = 0; turn < 50 && !inspectionHeld; turn++) await Promise.resolve();
      expect(inspectionHeld).toBe(true); expect(api.expiresAt).toBe("2026-10-24T12:15:01Z");
      await vi.advanceTimersByTimeAsync(0);
      await expect(authority.request("inspect", {})).resolves.toMatchObject({ state: "blank" });
      if (inspectFails) pendingInspection.reject(new Error("synthetic status read failure"));
      else pendingInspection.resolve(response(blank));
    }
    await vi.advanceTimersByTimeAsync(0);
    if (inspectFails) {
      expect(document.body.textContent).toContain("Setup access was renewed, but its status could not be read");
      expect(document.querySelector("form")).toBeNull(); expect(button("Check setup status").disabled).toBe(false);
      button("Check setup status").click(); await vi.advanceTimersByTimeAsync(0);
    }
    expect(button("Next: Review").disabled).toBe(false);
    expect(fetchImpl.mock.calls.filter(([path]) => path === "/api/v1/storage-setup/authority-renew")).toHaveLength(1);
    expect(fetchImpl.mock.calls.every(([path]) => ["/api/v1/storage-setup/authority-handoff", "/api/v1/storage-setup/authority-renew", "/api/v1/storage-setup/inspect"].includes(String(path)))).toBe(true);
    dispose(); expect(authority.canRenew()).toBe(false);
    await expect(authority.renew()).rejects.toThrow();
  });

  test("Oracle switches between service name and SID without retaining an inactive identifier", async () => {
    const choice: StorageSetupChoice = { ...localChoice, engine: "oracle", provider_id: "fixture.oracle", is_default: false,
      label: "Personal Oracle", destination_kind: "coordinates", fields: [
        { key: "connection_type", label: "Oracle connection identifier", kind: "choice", default: "service-name", section: "connection",
          choices: [{ value: "service-name", label: "Service name" }, { value: "sid", label: "SID" }] },
        { key: "service_name", label: "Oracle service name", kind: "text", default: "", limit: 255, section: "connection", when: { key: "connection_type", value: "service-name" } },
        { key: "sid", label: "Oracle SID", kind: "text", default: "", limit: 255, section: "connection", when: { key: "connection_type", value: "sid" } },
      ] };
    const api = operations({ ...blank, profiles: [localChoice, choice] }); mount(api);
    await vi.waitFor(() => expect(radio("Personal Oracle")).toBeTruthy()); radio("Personal Oracle").click(); button("Next: Connection").click();
    expect(input("Oracle service name").required).toBe(true);
    type("Oracle service name", "FREEPDB1"); type("Runtime account password", "synthetic"); radio("SID").click();
    expect(input("Oracle SID").required).toBe(true); expect(input("Oracle SID").value).toBe("");
    expect(input("Runtime account password").value).toBe(""); expect(() => input("Oracle service name")).toThrow();
    type("Oracle SID", "FREE"); radio("Service name").click();
    expect(input("Oracle service name").value).toBe(""); radio("SID").click(); expect(input("Oracle SID").value).toBe("");
    type("Oracle SID", "FREE"); type("Runtime account password", "synthetic"); type("Migration account password", "synthetic"); button("Next: Review").click();
    await vi.waitFor(() => expect(api.prepare).toHaveBeenCalledExactlyOnceWith(choice, { connection_type: "sid", service_name: "", sid: "FREE" }));
  });
  test.each([false, true])("completed setup keeps its Open action when expiry precedes acknowledgement: %s", async lateAck => {
    vi.stubGlobal("fetch", vi.fn(async () => Response.json({ version: "0.1.0", package_version: null })));
    const api = operations({ ...prepared(), state: "personal_ready", intent: { ...personal, state: "published" } });
    const pending = deferred<void>(); api.continueToCore.mockReturnValue(pending.promise);
    api.expiresAt = new Date(Date.now() + 1000).toISOString(); vi.useFakeTimers(); mount(api);
    await vi.advanceTimersByTimeAsync(0);
    expect(document.querySelector('[aria-label="Prepared storage setup"]')?.textContent).toContain("Configuration saved");
    button("Open Branespace").click();
    if (lateAck) await vi.advanceTimersByTimeAsync(1001);
    pending.resolve(); await vi.advanceTimersByTimeAsync(1001);
    expect(document.body.textContent).toContain("Your workspace is ready"); expect(button("Open Branespace").disabled).toBe(false);
    expect(api.continueToCore).toHaveBeenCalledOnce(); expect(api.create).not.toHaveBeenCalled();
  });
  test("connection testing uses transient passwords without preparing or creating storage", async () => {
    const api = operations(); const choice = await connectionStep(api);
    const pending = deferred<StorageSetupSnapshot>(); api.testConnection.mockReturnValue(pending.promise);
    const store = vi.spyOn(Storage.prototype, "setItem");
    const style = document.createElement("style");
    // jsdom computes these declarations only outside their CSS cascade layer.
    style.textContent = readCssSource("foundation/ui-primitives.css")
      .replace("@layer br.layout {", "").replace(/}\s*$/, "");
    document.body.append(style);
    const testButton = button("Test connection");
    const spinner = testButton.querySelector<HTMLElement>(".ui-async-button__spinner");
    expect(testButton.type).toBe("button");
    expect(spinner?.hidden).toBe(true);
    expect(button("Next: Review").type).toBe("submit");
    type("Runtime account password", "synthetic-runtime"); type("Migration account password", "synthetic-operator");
    testButton.click();
    expect(input("Runtime account password").value).toBe("synthetic-runtime");
    expect(api.testConnection).toHaveBeenCalledExactlyOnceWith(choice, personalPostgresql.destination,
      { runtime: "synthetic-runtime", operator: "synthetic-operator" }, expect.any(String));
    expect(testButton.disabled).toBe(true); expect(button("Next: Review").disabled).toBe(true);
    expect(testButton.getAttribute("aria-busy")).toBe("true");
    expect(spinner?.hidden).toBe(false);
    expect(getComputedStyle(testButton).position).toBe("relative");
    const id = api.testConnection.mock.calls[0][3];
    pending.resolve({ ...blank, operation: { state: "completed", error_code: null, connection_test_id: id } });
    await vi.waitFor(() => expect(document.body.textContent).toContain("Connection test passed"));
    expect(spinner?.hidden).toBe(true);
    expect(testButton.getAttribute("aria-busy")).toBe("false");
    expect(store).not.toHaveBeenCalled(); expect(api.prepare).not.toHaveBeenCalled(); expect(api.create).not.toHaveBeenCalled();
    type("Database host", "changed.example.test");
    expect(document.body.textContent).not.toContain("Connection test passed");
    expect(input("Runtime account password").value).toBe("");
    expect(api.testConnection).toHaveBeenCalledOnce();
  });
  test("a failed or mismatched test never presents connection success", async () => {
    const api = operations(); await connectionStep(api);
    api.testConnection.mockImplementation(async (_choice, _destination, _passwords, id) =>
      ({ ...blank, operation: { state: "unavailable", error_code: "target_unavailable", connection_test_id: id } }));
    type("Runtime account password", "synthetic-runtime"); type("Migration account password", "synthetic-operator");
    button("Test connection").click();
    await vi.waitFor(() => expect(document.body.textContent).toContain("Connection test failed"));
    expect(document.querySelector(".storage-setup > .br-dialog-window__footer")?.textContent).toContain("TLS trust");
    expect(document.body.textContent).not.toContain("Connection test passed");
    expect(api.create).not.toHaveBeenCalled(); expect(api.prepare).not.toHaveBeenCalled();
    api.testConnection.mockResolvedValue({ ...blank, operation: { state: "completed", error_code: null, connection_test_id: "20000000-0000-4000-8000-000000000002" } });
    type("Runtime account password", "synthetic-runtime"); type("Migration account password", "synthetic-operator");
    button("Test connection").click();
    await vi.waitFor(() => expect(button("Test connection").disabled).toBe(false));
    expect(document.body.textContent).not.toContain("Connection test passed");
  });
  test("optional indexing guidance follows the exact Test then fresh Create result without blocking storage", async () => {
    const api = operations(); await connectionStep(api);
    api.prepare.mockResolvedValue(prepared(personalPostgresql));
    api.testConnection.mockImplementation(async (_choice, _destination, _passwords, id) => ({ ...blank,
      operation: { state: "completed", error_code: null, connection_test_id: id,
        native_index: { state: "ready", guidance: "oracle_vector_pool" } } }));
    api.create.mockResolvedValue({ ...prepared(personalPostgresql), state: "personal_ready",
      intent: { ...personalPostgresql, state: "published", revision: 4 },
      operation: { state: "completed", error_code: null,
        native_index: { state: "configuration_required", guidance: "oracle_vector_pool" } } });
    type("Runtime account password", "synthetic-runtime"); type("Migration account password", "synthetic-operator");
    button("Test connection").click();
    await vi.waitFor(() => expect(document.body.textContent).toContain("Indexing memory configuration checked"));
    expect(document.body.textContent).toContain("does not reserve capacity");
    expect(document.body.textContent).toContain("Connection test passed");
    expect(button("Next: Review").disabled).toBe(false);
    type("Database host", "changed.example.test");
    expect(document.body.textContent).not.toContain("Indexing memory configuration checked");
    type("Database host", String(personalPostgresql.destination!.host));
    type("Runtime account password", "synthetic-runtime"); type("Migration account password", "synthetic-operator");
    button("Next: Review").click();
    await vi.waitFor(() => expect(api.prepare).toHaveBeenCalledOnce());
    type("Runtime account password", "synthetic-runtime"); type("Migration account password", "synthetic-operator");
    expect(button("Create database storage").disabled).toBe(false); button("Create database storage").click();
    await vi.waitFor(() => expect(document.body.textContent).toContain("Indexing needs memory configuration"));
    expect(document.body.textContent).not.toContain("Indexing memory configuration checked");
    expect(document.body.textContent).toContain("Personal storage is ready");
    expect(document.body.textContent).toContain("Ask your database administrator");
    expect(document.body.textContent).toContain("retry indexing in Branespace");
    expect(button("Open Branespace").disabled).toBe(false);
    expect(api.create).toHaveBeenCalledOnce(); expect(api.testConnection).toHaveBeenCalledOnce();
  });
  test.each(["unavailable", null, undefined] as const)("unreadable or unreported indexing fact %s is never ready", async state => {
    const initial: StorageSetupSnapshot = { ...prepared(), state: "personal_ready", intent: { ...personal, state: "published" },
      operation: { state: "completed", error_code: null,
        ...(state === undefined ? {} : { native_index: state === null ? null : { state, guidance: "oracle_vector_pool" } }) } };
    mount(operations(initial));
    await vi.waitFor(() => expect(document.body.textContent).toContain("Personal storage is ready"));
    expect(document.body.textContent).not.toContain("Indexing memory configuration checked");
    expect(document.body.textContent).not.toContain("Indexing needs memory configuration");
    expect(document.body.textContent?.includes("Indexing memory configuration could not be checked")).toBe(state === "unavailable");
    expect(button("Open Branespace").disabled).toBe(false);
  });
  test("test credentials disappear when setup authority expires", async () => {
    const api = operations(); api.expiresAt = new Date(Date.now() + 60_000).toISOString();
    vi.useFakeTimers(); await connectionStep(api);
    type("Runtime account password", "synthetic-transient");
    await vi.advanceTimersByTimeAsync(60_000);
    expect(document.querySelector('input[type="password"]')).toBeNull();
    expect(document.body.textContent).toContain("Setup session expired");
    expect(api.expire).toHaveBeenCalledOnce(); expect(api.dispose).not.toHaveBeenCalled();
    expect(api.testConnection).not.toHaveBeenCalled();
  });
  test("Continue setup preserves connection drafts, clears passwords and does not repeat work", async () => {
    vi.useFakeTimers(); const api = operations(); api.expiresAt = new Date(Date.now() + 1000).toISOString();
    await connectionStep(api); type("Runtime account password", "synthetic-runtime"); type("Migration account password", "synthetic-operator");
    await vi.advanceTimersByTimeAsync(1000);
    expect(button("Continue setup").disabled).toBe(false); expect(api.renew).not.toHaveBeenCalled();
    const pending = deferred<StorageSetupSnapshot>();
    api.renew.mockImplementation(async () => {
      const result = await pending.promise; api.expiresAt = new Date(Date.now() + 900_000).toISOString(); return result;
    });
    button("Continue setup").click();
    expect(button("Continue setup").disabled).toBe(true); expect(button("Continue setup").getAttribute("aria-busy")).toBe("true");
    pending.resolve(blank); await vi.advanceTimersByTimeAsync(0);
    expect(input("Database host").value).toBe(personalPostgresql.destination!.host);
    expect(input("Runtime account password").value).toBe(""); expect(input("Migration account password").value).toBe("");
    expect(button("Next: Review").disabled).toBe(false); expect(api.renew).toHaveBeenCalledOnce();
    expect(api.testConnection).not.toHaveBeenCalled(); expect(api.prepare).not.toHaveBeenCalled(); expect(api.create).not.toHaveBeenCalled();
    await vi.advanceTimersByTimeAsync(900_000);
    expect(document.body.textContent).toContain("Setup session expired"); expect(button("Continue setup").disabled).toBe(false);
  });
  test("renewal inspects retained uncertain work without repeating its mutation", async () => {
    vi.useFakeTimers(); const prior = { ...prepared(managed), operation: { state: "outcome_unknown" as const, error_code: "storage_outcome_unknown" as const } };
    const api = operations(prior); api.expiresAt = new Date(Date.now() + 1000).toISOString(); mount(api);
    await vi.advanceTimersByTimeAsync(1000);
    api.renew.mockImplementation(async () => { api.expiresAt = new Date(Date.now() + 900_000).toISOString(); return prior; });
    button("Continue setup").click(); await vi.advanceTimersByTimeAsync(0);
    expect(document.body.textContent).toContain("Database initialization was not confirmed");
    expect(api.renew).toHaveBeenCalledOnce(); expect(api.create).not.toHaveBeenCalled(); expect(api.reconcile).not.toHaveBeenCalled();
  });
  test("lost renewal removes its button and gives actionable native launch instructions", async () => {
    vi.useFakeTimers(); const api = operations(); api.expiresAt = new Date(Date.now() + 1000).toISOString(); mount(api);
    await vi.advanceTimersByTimeAsync(1000);
    api.renew.mockImplementation(async () => { api.canRenew.mockReturnValue(false); throw new Error("synthetic lost renewal"); });
    button("Continue setup").click(); await vi.advanceTimersByTimeAsync(0);
    expect(() => button("Continue setup")).toThrow();
    expect(document.body.textContent).toContain("stop and rerun that same launch command");
    expect(document.body.textContent).toContain("No database action has been repeated");
    expect(api.renew).toHaveBeenCalledOnce(); expect(api.create).not.toHaveBeenCalled();
  });
  test("a renewed session with unreadable status permits inspection before further actions", async () => {
    vi.useFakeTimers(); const api = operations(); api.expiresAt = new Date(Date.now() + 1000).toISOString(); mount(api);
    await vi.advanceTimersByTimeAsync(1000);
    api.renew.mockImplementation(async () => { api.expiresAt = new Date(Date.now() + 900_000).toISOString(); throw new Error("synthetic inspection failure"); });
    button("Continue setup").click(); await vi.advanceTimersByTimeAsync(0);
    expect(document.body.textContent).toContain("Setup access was renewed, but its status could not be read");
    expect(button("Next: Review").disabled).toBe(true); expect(button("Check setup status").disabled).toBe(false);
    button("Check setup status").click(); await vi.advanceTimersByTimeAsync(0);
    expect(button("Next: Review").disabled).toBe(false); expect(api.renew).toHaveBeenCalledOnce(); expect(api.create).not.toHaveBeenCalled();
  });
  test("disposing during renewal retires the session and ignores its late reply", async () => {
    vi.useFakeTimers(); const api = operations(); api.expiresAt = new Date(Date.now() + 1000).toISOString();
    const dispose = mount(api); await vi.advanceTimersByTimeAsync(1000);
    const pending = deferred<StorageSetupSnapshot>(); api.renew.mockReturnValue(pending.promise);
    button("Continue setup").click(); dispose();
    expect(api.dispose).toHaveBeenCalledOnce();
    pending.resolve(blank); await vi.advanceTimersByTimeAsync(0);
    expect(document.querySelector(".storage-setup")).toBeNull();
    expect(api.renew).toHaveBeenCalledOnce(); expect(api.create).not.toHaveBeenCalled(); expect(api.prepare).not.toHaveBeenCalled();
  });
  test("the absolute setup limit removes renewal without making a request", async () => {
    vi.useFakeTimers(); const api = operations(); api.expiresAt = new Date(Date.now() + 1000).toISOString();
    api.renewalExpiresAt = new Date(Date.now() + 2000).toISOString(); mount(api);
    await vi.advanceTimersByTimeAsync(1000); expect(button("Continue setup").disabled).toBe(false);
    await vi.advanceTimersByTimeAsync(1000); expect(() => button("Continue setup")).toThrow();
    expect(api.dispose).toHaveBeenCalledOnce(); expect(api.renew).not.toHaveBeenCalled();
  });
  test.each([
    ["operator_permissions_required", "migration account is missing required setup permissions"],
    ["postgresql_version_unsupported", "requires PostgreSQL 17"],
    ["oracle_version_unsupported", "requires Oracle Database major version 23"],
    ["sqlserver_version_unsupported", "requires SQL Server 2025 (major version 17)"],
    ["sqlserver_snapshot_isolation_required", "enable ALLOW_SNAPSHOT_ISOLATION"],
    ["runtime_permissions_required", "runtime account is missing required access"],
    ["runtime_permissions_excessive", "runtime account has administrator or schema-changing permissions"],
    ["namespace_not_empty", "selected schema already contains objects"],
  ] as const)("probe diagnostic %s gives actionable guidance", async (code, expected) => {
    mount(operations({ ...blank, operation: { state: "unavailable", error_code: code } }));
    await vi.waitFor(() => expect(document.body.textContent).toContain(expected));
  });
  test("transport choices clear hidden trust and credentials while defaults need no CA", async () => {
    const api = operations(); const choice = await connectionStep(api);
    expect(radio("TLS · verify server identity").checked).toBe(true);
    expect(document.querySelector('[aria-label="CA certificate SHA-256"]')).toBeNull();
    type("Runtime account password", "synthetic-runtime"); type("Migration account password", "synthetic-operator");
    radio("Local TCP · this computer only").click();
    expect(input("Runtime account password").value).toBe("");
    expect(document.body.textContent).not.toContain("Custom CA certificate (optional)");
    type("Runtime account password", "synthetic-runtime"); type("Migration account password", "synthetic-operator");
    api.prepare.mockResolvedValue(prepared({ ...personalPostgresql, destination: { ...personalPostgresql.destination, transport: "local-tcp", tls_ca_certificate: "" } }));
    button("Next: Review").click();
    await vi.waitFor(() => expect(api.prepare).toHaveBeenCalledExactlyOnceWith(choice, { ...personalPostgresql.destination, transport: "local-tcp", tls_ca_certificate: "" }));
    expect(input("Runtime account password").value).toBe("synthetic-runtime");
    expect(document.querySelector(".ui-key-value-table")?.textContent).toContain("Local TCP · this computer only");
    expect(document.querySelector(".ui-key-value-table")?.textContent).not.toContain("Custom CA");
    expect(api.create).not.toHaveBeenCalled();
    button("Create database storage").click();
    await vi.waitFor(() => expect(api.create).toHaveBeenCalledOnce());
  });
  test("CA selection calculates its checksum and rejects private-key files", async () => {
    vi.stubGlobal("crypto", webcrypto);
    const api = operations(); await connectionStep(api);
    expect(document.querySelector('input[type="file"]')).toBeNull();
    expect(document.body.textContent).toContain("no certificate file is needed");
    const custom = document.querySelector<HTMLInputElement>('input[type="checkbox"][aria-label="Use a custom CA certificate"]')!;
    custom.click();
    const picker = input("Select public CA certificate");
    expect(picker.required).toBe(true); expect(picker.checkValidity()).toBe(false);
    type("Runtime account password", "synthetic-runtime"); type("Migration account password", "synthetic-operator");
    button("Test connection").click(); button("Next: Review").click();
    expect(api.testConnection).not.toHaveBeenCalled(); expect(api.prepare).not.toHaveBeenCalled();
    const select = (pem: string) => {
      const bytes = new TextEncoder().encode(pem);
      const file = new File([pem], "synthetic-ca.pem");
      Object.defineProperty(file, "arrayBuffer", { value: async () => bytes.buffer });
      Object.defineProperty(picker, "files", { configurable: true, value: [file] });
      picker.dispatchEvent(new Event("change", { bubbles: true }));
    };
    select("-----BEGIN PRIVATE KEY-----\nsynthetic\n-----END PRIVATE KEY-----\n");
    await vi.waitFor(() => expect(document.body.textContent).toContain("Private keys are not accepted"));
    expect(picker.validity.customError).toBe(true); expect(api.testConnection).not.toHaveBeenCalled();
    // This public-shaped fixture proves browser byte handling; the native adapter validates X.509.
    const pem = "-----BEGIN CERTIFICATE-----\nY2VydGlmaWNhdGU=\n-----END CERTIFICATE-----\n";
    select(pem);
    await vi.waitFor(() => expect(document.body.textContent).toContain(createHash("sha256").update(pem).digest("hex")));
    expect(picker.validity.customError).toBe(false);
    expect(picker.required).toBe(false);
    expect(button("Use default trust").dataset.variant).toBe("secondary");
    button("Use default trust").click();
    expect(custom.checked).toBe(false); expect(document.querySelector('input[type="file"]')).toBeNull();
    expect(document.activeElement).toBe(custom);
    expect(document.body.textContent).not.toContain("SHA-256 (calculated):");
    expect(document.body.textContent).toContain("no certificate file is needed");
  });
  test("leaving custom trust discards an unfinished file read and its validation state", async () => {
    const api = operations(); await connectionStep(api);
    const custom = document.querySelector<HTMLInputElement>('input[type="checkbox"][aria-label="Use a custom CA certificate"]')!;
    custom.click();
    const pending = deferred<ArrayBuffer>();
    const file = new File(["synthetic"], "pending.pem");
    Object.defineProperty(file, "arrayBuffer", { value: () => pending.promise });
    const picker = input("Select public CA certificate");
    Object.defineProperty(picker, "files", { value: [file] });
    picker.dispatchEvent(new Event("change", { bubbles: true }));
    expect(picker.validity.customError).toBe(true);
    button("Use default trust").click();
    pending.resolve(new TextEncoder().encode("-----BEGIN CERTIFICATE-----\nY2VydGlmaWNhdGU=\n-----END CERTIFICATE-----\n").buffer);
    await pending.promise;
    expect(custom.checked).toBe(false);
    expect(document.body.textContent).not.toContain("SHA-256 (calculated):");
    custom.click(); expect(input("Select public CA certificate").validity.customError).toBe(false);
    radio("Local TCP · this computer only").click();
    expect(document.querySelector('input[type="checkbox"][aria-label="Use a custom CA certificate"]')).toBeNull();
    radio("TLS · verify server identity").click();
    expect(document.querySelector<HTMLInputElement>('input[type="checkbox"][aria-label="Use a custom CA certificate"]')!.checked).toBe(false);
    expect(document.querySelector('input[type="file"]')).toBeNull();
  });
  test("a bookmark offers native re-open guidance without setup operations", () => {
    mount(); expect(document.body.textContent).toContain("Open a new setup link");
    expect(document.querySelector("form")).toBeNull(); expect(document.querySelector('input[type="password"]')).toBeNull();
  });
  test("defaults to personal SQLite and requires separate review and Create", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => Response.json({ version: "0.1.0", package_version: null })));
    const api = operations(); mount(api);
    await vi.waitFor(() => expect(radio("Personal SQLite").checked).toBe(true));
    const footer = document.querySelector(".storage-setup > .br-dialog-window__footer")!;
    expect(footer.textContent).toContain("Step 1 of 2");
    expect(button("Back").disabled).toBe(true);
    expect(footer.contains(button("Next: Review"))).toBe(true);
    expect(button("Next: Review").form?.id).toBe(button("Next: Review").getAttribute("form"));
    expect(api.prepare).not.toHaveBeenCalled(); expect(api.create).not.toHaveBeenCalled();
    button("Next: Review").click(); await vi.waitFor(() => expect(api.prepare).toHaveBeenCalledExactlyOnceWith(localChoice, null));
    expect(footer.textContent).toContain("Step 2 of 2");
    expect(footer.contains(button("Create database storage"))).toBe(true);
    expect(document.body.textContent).not.toContain("account password"); expect(api.create).not.toHaveBeenCalled();
    button("Create database storage").click(); await vi.waitFor(() => expect(api.create).toHaveBeenCalledExactlyOnceWith(personal, {}));
    expect(document.body.textContent).toContain("Personal storage is ready");
    expect(api.continueToCore).not.toHaveBeenCalled(); button("Open Branespace").click();
    await vi.waitFor(() => expect(api.continueToCore).toHaveBeenCalledExactlyOnceWith({ intent_id: personal.intent_id, expected_revision: 4 }));
    await vi.waitFor(() => expect(document.body.textContent).toContain("Your workspace is ready"));
    expect(button("Open Branespace").disabled).toBe(false);
    expect(button("Open Branespace").closest(".ui-alert")).not.toBeNull();
    expect(api.dispose).toHaveBeenCalled();
  });
  test("password entry clears immediately and never persists browser values", async () => {
    const api = operations(prepared(managed)); const pending = deferred<StorageSetupSnapshot>(); api.create.mockReturnValue(pending.promise);
    const store = vi.spyOn(Storage.prototype, "setItem"); mount(api);
    await vi.waitFor(() => expect(input("Runtime account password")).toBeTruthy());
    type("Runtime account password", "synthetic-runtime"); type("Migration account password", "synthetic-operator");
    button("Create database storage").click();
    expect(input("Runtime account password").value).toBe(""); expect(input("Migration account password").value).toBe("");
    expect(api.create).toHaveBeenCalledExactlyOnceWith(managed, { runtime: "synthetic-runtime", operator: "synthetic-operator" });
    expect(store).not.toHaveBeenCalled();
    pending.resolve({ ...prepared(managed), state: "managed_storage_ready", intent: { ...managed, state: "published", revision: 7 } });
    await vi.waitFor(() => expect(document.body.textContent).toContain("Managed storage is ready"));
    expect(document.body.textContent).toContain("Configure the service’s TLS listener");
    expect(document.body.textContent).not.toContain("Personal storage is ready");
  });
  test("wizard navigation focuses each heading, resets the scrolling body and keeps actions outside it", async () => {
    const api = operations(); mount(api);
    await vi.waitFor(() => expect(document.activeElement?.textContent).toBe("Choose your database"));
    await selectAdapter("Personal PostgreSQL");
    const body = document.querySelector<HTMLElement>(".storage-setup > .br-dialog-window__body")!;
    const footer = document.querySelector(".storage-setup > .br-dialog-window__footer")!;
    expect(footer.textContent).toContain("Step 1 of 3");
    expect(body.contains(button("Next: Connection"))).toBe(false);
    body.scrollTop = 200; button("Next: Connection").click();
    await vi.waitFor(() => expect(document.activeElement?.textContent).toBe("Connect your database"));
    expect(body.scrollTop).toBe(0); expect(footer.textContent).toContain("Step 2 of 3");
    expect(button("Next: Review").form?.contains(input("Database host"))).toBe(true);
    button("Next: Review").click(); expect(api.prepare).not.toHaveBeenCalled();
    button("Back").click();
    await vi.waitFor(() => expect(document.activeElement?.textContent).toBe("Choose your database"));
    expect(radio("Personal PostgreSQL").checked).toBe(true);
  });
  test("closing and resuming preserves the exact review but clears passwords without a storage operation", async () => {
    const api = operations(prepared(personalPostgresql)); mount(api);
    await vi.waitFor(() => expect(input("Runtime account password")).toBeTruthy());
    type("Runtime account password", "synthetic-transient");
    button("Close storage setup").click();
    await vi.waitFor(() => expect(document.querySelector('input[type="password"]')).toBeNull());
    button("Resume storage setup").click();
    await vi.waitFor(() => expect(input("Runtime account password").value).toBe(""));
    expect(document.body.textContent).toContain("db.example.test");
    expect(document.querySelector(".storage-setup__footer")?.textContent).toContain("Step 3 of 3");
    expect(api.abandon).not.toHaveBeenCalled(); expect(api.prepare).not.toHaveBeenCalled();
    expect(api.create).not.toHaveBeenCalled(); expect(api.dispose).not.toHaveBeenCalled();
  });
  test("a status refresh keeps focus and scroll position on the current step", async () => {
    const api = operations(prepared(personalPostgresql)); mount(api);
    await vi.waitFor(() => expect(document.activeElement?.textContent).toBe("Review your storage setup"));
    const body = document.querySelector<HTMLElement>(".storage-setup > .br-dialog-window__body")!;
    input("Runtime account password").focus(); body.scrollTop = 200;
    api.inspect.mockResolvedValue({ ...prepared(personalPostgresql) }); button("Check setup status").click();
    await vi.waitFor(() => expect(button("Check setup status").disabled).toBe(false));
    expect(document.activeElement).toBe(input("Runtime account password"));
    expect(body.scrollTop).toBe(200);
  });
  test("an unavailable provider stays visible with its prerequisite and cannot replace SQLite", async () => {
    const external: StorageSetupChoice = { ...localChoice, provider_id: "fixture.unavailable", label: "Private SQL Server",
      is_default: false, available: false, unavailable_reason: "Requires Microsoft ODBC Driver 18 for SQL Server on the computer running Core." };
    const api = operations({ ...blank, profiles: [...blank.profiles, external] }); mount(api);
    await vi.waitFor(() => expect(radio(localChoice.label).checked).toBe(true));
    expect(document.body.textContent).toContain(external.unavailable_reason);
    const item = radio(external.label);
    expect(item.disabled).toBe(true); item.click();
    item.dispatchEvent(new KeyboardEvent("keydown", { key: "Enter", bubbles: true, cancelable: true }));
    expect(radio(localChoice.label).checked).toBe(true);
    expect(api.prepare).not.toHaveBeenCalled(); expect(api.create).not.toHaveBeenCalled();
  });
  test("a separately packaged adapter with the same engine is selected exactly", async () => {
    const external: StorageSetupChoice = { ...localChoice, provider_id: "fixture.private.sqlite", label: "Private SQLite adapter", artifact_digest: "c".repeat(64), is_default: false };
    const api = operations({ ...blank, profiles: [...blank.profiles, external] }); mount(api);
    await vi.waitFor(() => expect(radio(localChoice.label).checked).toBe(true));
    await selectAdapter(external.label); expect(radio(external.label).checked).toBe(true);
    button("Next: Review").click(); await vi.waitFor(() => expect(api.prepare).toHaveBeenCalledExactlyOnceWith(external, null));
  });
  test("adapter fields render without engine-specific presentation and bound numeric inputs", async () => {
    const external: StorageSetupChoice = { ...localChoice, provider_id: "fixture.remote", label: "Private database adapter", engine: "example-rdbms",
      destination_kind: "coordinates", is_default: false, fields: [
        { key: "endpoint", label: "Server endpoint", kind: "text", default: "internal", limit: 64 },
        { key: "partition", label: "Database partition", kind: "integer", default: 0, minimum: 0, maximum: 9 },
      ] };
    const api = operations({ ...blank, profiles: [...blank.profiles, external] }); mount(api);
    await vi.waitFor(() => expect(radio(localChoice.label)).toBeTruthy()); await selectAdapter(external.label);
    expect(api.prepare).not.toHaveBeenCalled(); button("Next: Connection").click();
    expect(input("Server endpoint").value).toBe("internal"); expect(input("Database partition").value).toBe("0");
    expect(document.body.textContent).not.toContain("Database host");
    type("Server endpoint", "lan-db"); button("Increase Database partition").click();
    expect(input("Database partition").value).toBe("1");
    type("Runtime account password", "synthetic-runtime"); type("Migration account password", "synthetic-operator");
    button("Next: Review").click(); await vi.waitFor(() => expect(api.prepare).toHaveBeenCalledExactlyOnceWith(external, { endpoint: "lan-db", partition: 1 }));
  });
  test("catalog refresh cannot silently replace a reviewed adapter artifact", async () => {
    const external: StorageSetupChoice = { ...localChoice, provider_id: "fixture.private", label: "Private adapter", is_default: false };
    const initial = { ...blank, profiles: [...blank.profiles, external] };
    const api = operations(initial); mount(api);
    await vi.waitFor(() => expect(radio(localChoice.label)).toBeTruthy()); await selectAdapter(external.label);
    const updated = { ...external, artifact_digest: "c".repeat(64) };
    api.inspect.mockResolvedValue({ ...blank, profiles: [...blank.profiles, updated] }); button("Check setup status").click();
    await vi.waitFor(() => expect(document.body.textContent).toContain("This adapter changed or became unavailable"));
    expect(button("Next: Review").disabled).toBe(true); expect(api.prepare).not.toHaveBeenCalled();
    await selectAdapter(updated.label); button("Next: Review").click();
    await vi.waitFor(() => expect(api.prepare).toHaveBeenCalledExactlyOnceWith(updated, null));
  });
  test("Back edits a planned destination only after settling the exact abandoned review", async () => {
    const api = operations(prepared(personalPostgresql)); mount(api);
    await vi.waitFor(() => expect(button("Back")).toBeTruthy());
    type("Runtime account password", "synthetic-transient"); button("Back").click();
    await vi.waitFor(() => expect(api.abandon).toHaveBeenCalledExactlyOnceWith(personalPostgresql));
    await vi.waitFor(() => expect(input("Database host").value).toBe("db.example.test"));
    expect(input("Runtime account password").value).toBe("");
    expect(api.create).not.toHaveBeenCalled(); expect(api.prepare).not.toHaveBeenCalled();
    button("Back").click(); expect(radio("Personal PostgreSQL").checked).toBe(true);
    button("Next: Connection").click(); expect(input("Database host").value).toBe("db.example.test");
  });
  test("unused or fully cleaned reviews are not presented as unresolved credential work", async () => {
    const unused = { ...personal, state: "abandoned" as const, revision: 2 };
    const cleaned = { ...managed, intent_id: "20000000-0000-4000-8000-000000000002", state: "abandoned" as const, revision: 6,
      credentials: { runtime: "deleted" as const, operator: "unentered" as const } };
    const api = operations({ ...blank, retained_intents: [unused, cleaned] }); mount(api);
    await vi.waitFor(() => expect(radio(localChoice.label)).toBeTruthy());
    expect(document.body.textContent).not.toContain("Unresolved earlier setup");
    expect(api.cleanup).not.toHaveBeenCalled();
  });
  test("unconfirmed Back cannot unlock destination editing or retry abandonment", async () => {
    const api = operations(prepared(personalPostgresql)); api.abandon.mockRejectedValue(new Error("synthetic lost response")); mount(api);
    await vi.waitFor(() => expect(button("Back")).toBeTruthy()); button("Back").click();
    await vi.waitFor(() => expect(document.body.textContent).toContain("No request has been retried"));
    expect(document.querySelector(".storage-setup > .br-dialog-window__footer [role=alert]")?.textContent).toContain("No request has been retried");
    expect(button("Back").disabled).toBe(true); expect(button("Create database storage").disabled).toBe(true);
    expect(api.abandon).toHaveBeenCalledOnce(); expect(api.prepare).not.toHaveBeenCalled();
  });
  test("adapter guidance is text, supports keyboard tooltips, and keeps trust help visible", async () => {
    const choice: StorageSetupChoice = { ...localChoice, provider_id: "fixture.guided", label: "Guided database", is_default: false, destination_kind: "coordinates", fields: [
      { key: "owner", label: "Schema owner", kind: "text", default: "", limit: 30, section: "accounts", help: "Use the dedicated owner, not your everyday account." },
      { key: "ca", label: "CA file", kind: "text", default: "", limit: 1024, section: "security", help: "Obtain the CA file from your administrator. <script>inert</script>" },
    ] };
    const api = operations({ ...blank, profiles: [...blank.profiles, choice] }); mount(api);
    await vi.waitFor(() => expect(radio(choice.label)).toBeTruthy()); await selectAdapter(choice.label); button("Next: Connection").click();
    expect(document.body.textContent).toContain("Obtain the CA file from your administrator.");
    expect(document.querySelector("script")).toBeNull();
    button("About Schema owner").focus();
    await vi.waitFor(() => expect(document.body.textContent).toContain("Use the dedicated owner, not your everyday account."));
    expect(api.prepare).not.toHaveBeenCalled();
  });
  test("personal and managed selections stay separate without starting setup", async () => {
    const profiles = blank.profiles.map(choice => ({ ...choice, label: choice.id === "personal-core.v1"
      ? `Personal Core · ${choice.engine === "sqlite" ? "local SQLite" : "PostgreSQL"}` : "Managed model service · PostgreSQL" }));
    const api = operations({ ...blank, profiles }); mount(api);
    await vi.waitFor(() => expect(radio("local SQLite").checked).toBe(true));
    expect(radio("PostgreSQL")).toBeTruthy();
    expect(document.querySelector(".storage-setup__databases")?.textContent).not.toContain("Personal Core ·");
    const mode = [...document.querySelectorAll<HTMLLabelElement>("label")].find(item => item.textContent === "Managed team service")!;
    mode.click(); expect(radio("PostgreSQL").checked).toBe(true);
    expect(document.querySelector(".storage-setup__databases")?.textContent).not.toContain("Managed model service ·");
    expect(document.body.textContent).not.toContain("local SQLite");
    expect(api.prepare).not.toHaveBeenCalled(); expect(api.create).not.toHaveBeenCalled();
  });
  test("a retained intent never displays metadata from a different adapter artifact", async () => {
    const api = operations({ ...prepared(personal), profiles: [{ ...localChoice, artifact_digest: "c".repeat(64), label: "Changed adapter label" }] });
    mount(api); await vi.waitFor(() => expect(document.body.textContent).toContain(personal.provider_id));
    expect(document.body.textContent).not.toContain("Changed adapter label");
    expect(api.create).not.toHaveBeenCalled();
  });
  test("personal PostgreSQL review, password entry and Continue retain personal mode", async () => {
    const api = operations(prepared(personalPostgresql));
    api.create.mockResolvedValue({ ...prepared(personalPostgresql), state: "personal_ready", intent: { ...personalPostgresql, state: "published", revision: 7 } });
    mount(api);
    await vi.waitFor(() => expect(document.body.textContent).toContain("Personal PostgreSQL"));
    expect(document.body.textContent).not.toContain("Managed PostgreSQL");
    type("Runtime account password", "synthetic-runtime"); type("Migration account password", "synthetic-operator");
    button("Create database storage").click();
    await vi.waitFor(() => expect(api.create).toHaveBeenCalledExactlyOnceWith(personalPostgresql, { runtime: "synthetic-runtime", operator: "synthetic-operator" }));
    expect(document.body.textContent).toContain("Personal storage is ready");
    expect(document.body.textContent).not.toContain("Configure the service’s TLS listener");
    button("Open Branespace").click();
    await vi.waitFor(() => expect(api.continueToCore).toHaveBeenCalledExactlyOnceWith({ intent_id: personalPostgresql.intent_id, expected_revision: 7 }));
  });
  test("lost Create acknowledgement fences another mutation until explicit inspection", async () => {
    const api = operations(prepared()); api.create.mockRejectedValue(new Error("synthetic lost acknowledgement")); mount(api);
    await vi.waitFor(() => expect(button("Create database storage")).toBeTruthy()); button("Create database storage").click();
    await vi.waitFor(() => expect(document.body.textContent).toContain("No request has been retried"));
    expect(button("Create database storage").disabled).toBe(true); expect(api.create).toHaveBeenCalledOnce();
    api.inspect.mockResolvedValue({ ...prepared(), intent: { ...personal, state: "storage_entered", revision: 2 } });
    button("Check setup status").click(); await vi.waitFor(() => expect(button("Reconcile setup")).toBeTruthy());
    expect(document.body.textContent).not.toContain("Create database storage"); expect(api.create).toHaveBeenCalledOnce();
  });
  test("unknown credentials offer reconciliation without password reentry or adoption cleanup", async () => {
    const target = { ...managed, state: "storage_entered" as const, credentials: { runtime: "verified" as const, operator: "verified" as const } };
    const api = operations({ ...prepared(target), operation: { state: "outcome_unknown", error_code: "storage_outcome_unknown" } }); mount(api);
    await vi.waitFor(() => expect(button("Reconcile setup")).toBeTruthy());
    expect(document.querySelector('input[type="password"]')).toBeNull();
    expect(document.body.textContent).not.toContain("Abandon this setup");
    expect(document.body.textContent).not.toContain("Clean up unused credentials");
    expect(api.reconcile).not.toHaveBeenCalled(); button("Reconcile setup").click();
    await vi.waitFor(() => expect(api.reconcile).toHaveBeenCalledExactlyOnceWith(target));
  });
  test("abandonment is explicit and retained attempts remain visible for exact cleanup", async () => {
    const api = operations(prepared(managed)); const abandoned = { ...managed, state: "abandoned" as const, revision: 3, credentials: { runtime: "write_entered" as const, operator: "unentered" as const } };
    api.abandon.mockResolvedValue({ ...blank, retained_intents: [abandoned] }); mount(api);
    await vi.waitFor(() => expect(button("Recovery options")).toBeTruthy()); button("Recovery options").click();
    await vi.waitFor(() => expect(button("Abandon this setup…")).toBeTruthy()); button("Abandon this setup…").click();
    expect(api.abandon).not.toHaveBeenCalled(); button("Confirm abandonment").click();
    await vi.waitFor(() => expect(api.abandon).toHaveBeenCalledExactlyOnceWith(managed));
    await vi.waitFor(() => expect(button("Review cleanup…")).toBeTruthy()); button("Review cleanup…").click();
    expect(api.cleanup).not.toHaveBeenCalled(); button("Confirm cleanup").click();
    await vi.waitFor(() => expect(api.cleanup).toHaveBeenCalledExactlyOnceWith(abandoned));
  });
  test("expiry clears password fields and prevents new requests without cancelling accepted work", async () => {
    vi.useFakeTimers(); const api = operations(prepared(managed)); api.expiresAt = new Date(Date.now() + 1000).toISOString(); mount(api);
    await vi.advanceTimersByTimeAsync(0); type("Runtime account password", "synthetic-transient");
    await vi.advanceTimersByTimeAsync(1000);
    expect(document.body.textContent).toContain("Setup session expired");
    expect(document.querySelector('input[type="password"]')).toBeNull(); expect(api.create).not.toHaveBeenCalled(); expect(api.expire).toHaveBeenCalledOnce(); expect(api.dispose).not.toHaveBeenCalled();
  });
  test("running operations poll only inspection and never repeat Create", async () => {
    vi.useFakeTimers(); const api = operations({ ...prepared(), operation: { state: "running", error_code: null } }); mount(api);
    await vi.advanceTimersByTimeAsync(0); await vi.advanceTimersByTimeAsync(1000);
    expect(api.inspect).toHaveBeenCalledTimes(2); expect(api.create).not.toHaveBeenCalled();
    expect(button("Create database storage").disabled).toBe(true);
  });
  test("existing personal recovery confirms exact maintenance then explicitly hands off without a new intent", async () => {
    const recovery = { profile: "personal-core.v1" as const, engine: localChoice.engine, provider_id: localChoice.provider_id,
      artifact_digest: localChoice.artifact_digest, binding_digest: "a".repeat(64) };
    const api = operations({ ...blank, state: "recovery_required", recovery });
    api.maintain.mockResolvedValue({ ...blank, state: "personal_ready", recovery: { ...recovery, binding_digest: "b".repeat(64) } });
    mount(api); await vi.waitFor(() => expect(button("Review storage maintenance…")).toBeTruthy());
    expect(() => button("Apply storage update")).toThrow();
    button("Review storage maintenance…").click();
    button("Cancel").click();
    expect(api.maintain).not.toHaveBeenCalled();
    button("Review storage maintenance…").click(); button("Apply storage update").click();
    await vi.waitFor(() => expect(api.maintain).toHaveBeenCalledExactlyOnceWith("a".repeat(64)));
    expect(() => button("Review storage maintenance…")).toThrow();
    expect(api.continueToCore).not.toHaveBeenCalled(); button("Open Branespace").click();
    await vi.waitFor(() => expect(api.continueToCore).toHaveBeenCalledExactlyOnceWith({ expected_binding_digest: "b".repeat(64) }));
    expect(api.create).not.toHaveBeenCalled();
  });
  test("a lost handoff acknowledgement never repeats database creation or Continue", async () => {
    const api = operations({ ...prepared(), state: "personal_ready", intent: { ...personal, state: "published" } });
    api.continueToCore.mockRejectedValue(new Error("synthetic lost handoff")); mount(api);
    await vi.waitFor(() => expect(button("Open Branespace")).toBeTruthy()); button("Open Branespace").click();
    await vi.waitFor(() => expect(document.body.textContent).toContain("The handoff was not confirmed"));
    expect(button("Open Branespace").disabled).toBe(true);
    expect(api.continueToCore).toHaveBeenCalledOnce(); expect(api.create).not.toHaveBeenCalled();
  });

  test.each(["confirmed", "malformed", "late"])("retiring the setup tab with a %s handoff reply", async reply => {
    vi.useFakeTimers(); vi.setSystemTime(new Date("2026-10-24T12:00:00Z"));
    document.body.innerHTML = '<div id="root"></div>';
    const response = (value: unknown) => Response.json(value, { headers: { "Cache-Control": "no-store" } });
    const acknowledgement = { schema: "branespace.storage_setup.continue.v1", generation_id: blank.generation_id, state: "personal_handoff_requested" };
    const pending = deferred<Response>();
    const requests: string[] = [];
    vi.stubGlobal("fetch", async (path: string) => {
      requests.push(path);
      if (path === "/api/v1/storage-setup/authority-handoff") return response({
        schema: "branespace.storage_setup.authority.v2", scheme: "Bearer", generation_id: blank.generation_id,
        authority_token: "B".repeat(42) + "A", renewal_token: "C".repeat(42) + "A",
        expires_at: "2026-10-24T12:15:00Z", renewal_expires_at: "2026-10-24T16:00:00Z" });
      if (path === "/api/v1/storage-setup/inspect") return response({ ...prepared(), state: "personal_ready", intent: { ...personal, state: "published" } });
      if (path === "/api/v1/storage-setup/continue") return reply === "late" ? pending.promise : response(reply === "confirmed" ? acknowledgement : {});
      if (path === "/api/v1/about") return response({ version: "0.1.0", package_version: null });
      throw new Error("Unexpected request");
    });
    disposers.push(await startStorageSetup({ state: "captured", consume: () => "A".repeat(43) }));
    await vi.advanceTimersByTimeAsync(0); button("Open Branespace").click(); await vi.advanceTimersByTimeAsync(0);
    const confirmed = reply === "confirmed";
    expect(document.body.textContent).toContain(confirmed ? "Your workspace is ready"
      : reply === "late" ? "Opening your workspace" : "The handoff was not confirmed");
    const beforeHide = [...requests];
    for (const event of ["pagehide", "pageshow"]) {
      window.dispatchEvent(new PageTransitionEvent(event, { persisted: true }));
      expect(document.body.textContent).toContain(confirmed ? "You can close this tab" : "Open a new setup link");
      if (confirmed) {
        expect(document.body.textContent).not.toContain("Open a new setup link");
        expect(document.querySelector('[role="dialog"]')).toBeNull();
        const heading = document.querySelector("main h1");
        expect(heading?.textContent).toBe("Storage setup is complete");
        expect(heading?.closest('[aria-hidden="true"]')).toBeNull();
      }
      expect(document.querySelector("form, input")).toBeNull();
      if (event === "pagehide" && reply === "late") {
        pending.resolve(response(acknowledgement));
        await vi.advanceTimersByTimeAsync(0);
        expect(document.body.textContent).not.toContain("Storage setup is complete");
      }
    }
    await vi.advanceTimersByTimeAsync(120_000); expect(requests).toEqual(beforeHide);
  });

  test("Open shows progress through a slow handoff and Core startup; repeated clicks only read status", async () => {
    vi.useFakeTimers();
    const api = operations({ ...prepared(), state: "personal_ready", intent: { ...personal, state: "published" } });
    const ack = deferred<void>(); api.continueToCore.mockReturnValue(ack.promise);
    const read = vi.fn().mockResolvedValueOnce(Response.json({}, { status: 502 }))
      .mockResolvedValueOnce(Response.json({})).mockResolvedValueOnce(Response.json({ version: "0.1.0", package_version: null }));
    vi.stubGlobal("fetch", read); mount(api); await vi.advanceTimersByTimeAsync(0);
    const open = button("Open Branespace"); open.click(); open.click();
    expect(button("Opening Branespace…").disabled).toBe(true);
    expect(open.getAttribute("aria-busy")).toBe("true"); expect(read).not.toHaveBeenCalled();
    ack.resolve(); await vi.advanceTimersByTimeAsync(0);
    expect(document.body.textContent).toContain("Starting your workspace");
    expect(button("Opening Branespace…").disabled).toBe(true);
    await vi.advanceTimersByTimeAsync(1500); expect(button("Opening Branespace…").disabled).toBe(true);
    await vi.advanceTimersByTimeAsync(1500); expect(button("Open Branespace").disabled).toBe(false);
    for (const [url, options] of read.mock.calls) {
      expect(url).toBe("/api/v1/about"); expect(options.credentials).toBe("omit");
      expect(options.headers).not.toHaveProperty("Authorization");
    }
    expect(api.continueToCore).toHaveBeenCalledOnce(); expect(api.create).not.toHaveBeenCalled();
  });

  test("checking after a startup timeout only probes the workspace and cancels on unmount", async () => {
    vi.useFakeTimers();
    const api = operations({ ...prepared(), state: "personal_ready", intent: { ...personal, state: "published" } });
    const read = vi.fn(() => new Promise<Response>(() => {})); vi.stubGlobal("fetch", read);
    mount(api); await vi.advanceTimersByTimeAsync(0); button("Open Branespace").click();
    await vi.advanceTimersByTimeAsync(120_000);
    expect(document.body.textContent).toContain("has not answered yet");
    button("Check workspace status").click(); expect(read).toHaveBeenCalledTimes(2);
    expect(api.continueToCore).toHaveBeenCalledOnce(); expect(api.create).not.toHaveBeenCalled();
    disposers.splice(0).forEach(dispose => dispose());
    await vi.advanceTimersByTimeAsync(120_000); expect(read).toHaveBeenCalledTimes(2);
  });
});
