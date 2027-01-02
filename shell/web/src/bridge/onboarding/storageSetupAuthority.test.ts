import { afterEach, describe, expect, test, vi } from "vitest";
import { redeemStorageSetupAuthority, StorageSetupUnavailable, type StorageSetupOperation } from "./storageSetupAuthority";
import { captureAndScrubStorageSetupFragment } from "../../bootstrap/launchFragment";

const grant = "A".repeat(43);
const token = "AAECAwQFBgcICQoLDA0ODxAREhMUFRYXGBkaGxwdHh8";
const renewalToken = "B".repeat(42) + "A";
const nextToken = "C".repeat(42) + "A";
const nextRenewalToken = "D".repeat(42) + "A";
const generation = "10000000-0000-4000-8000-000000000001";
const now = Date.parse("2026-10-05T12:00:00Z");
const payload = { schema: "branespace.storage_setup.authority.v2", scheme: "Bearer", authority_token: token,
  expires_at: "2026-10-05T12:15:00Z", generation_id: generation, renewal_token: renewalToken, renewal_expires_at: "2026-10-05T16:00:00Z" };
const reply = (body: unknown = payload, status = 200) => new Response(JSON.stringify(body), { status, headers: { "Cache-Control": "no-store" } });
const captured = () => captureAndScrubStorageSetupFragment({ hash: `#branespace_storage_setup=${grant}`, pathname: "/storage-setup", search: "" }, { state: null, replaceState: vi.fn() }, "Branespace");
afterEach(() => vi.restoreAllMocks());

describe("native setup authority", () => {
  test("exchanges once, retains only in memory and confines requests to the setup surface", async () => {
    const persistence = vi.spyOn(Storage.prototype, "setItem");
    const fetchImpl = vi.fn<typeof fetch>().mockResolvedValueOnce(reply()).mockResolvedValueOnce(reply({ state: "blank" }));
    const launch = captured();
    const session = await redeemStorageSetupAuthority(launch, { fetchImpl, now: () => now });
    expect(fetchImpl.mock.calls[0]![0]).toBe("/api/v1/storage-setup/authority-handoff");
    expect(fetchImpl.mock.calls[0]![1]).toMatchObject({ method: "POST", credentials: "omit", cache: "no-store", redirect: "error" });
    expect(fetchImpl.mock.calls[0]![1]?.body).toBe(JSON.stringify({ handoff_code: grant }));
    expect(JSON.stringify(session)).not.toContain(token); expect(JSON.stringify(session)).not.toContain(grant); expect(JSON.stringify(session)).not.toContain(renewalToken);
    expect(await session.request("inspect", {})).toEqual({ state: "blank" });
    expect(fetchImpl.mock.calls[1]![0]).toBe("/api/v1/storage-setup/inspect");
    expect(fetchImpl.mock.calls[1]![1]?.headers).toMatchObject({
      Authorization: `Bearer ${token}`, Accept: 'application/json; profile="branespace.storage-setup.diagnostics.v2"',
    });
    await expect(redeemStorageSetupAuthority(launch, { fetchImpl, now: () => now })).rejects.toBeInstanceOf(StorageSetupUnavailable);
    expect(fetchImpl).toHaveBeenCalledTimes(2); expect(persistence).not.toHaveBeenCalled();
  });
  test("a slow initial inspection finishes once within its grant and mutations retain their own deadline", async () => {
    vi.useFakeTimers();
    try {
      vi.setSystemTime(now);
      vi.spyOn(AbortSignal, "timeout").mockImplementation(milliseconds => {
        const timer = new AbortController();
        setTimeout(() => timer.abort(), milliseconds);
        return timer.signal;
      });
      let finishInspect!: (response: Response) => void;
      const fetchImpl = vi.fn<typeof fetch>().mockResolvedValueOnce(reply()).mockImplementation((path, init) =>
        new Promise((resolve, reject) => {
          init!.signal!.addEventListener("abort", () => reject(new Error("request expired")), { once: true });
          if (path === "/api/v1/storage-setup/inspect") finishInspect = resolve;
        }));
      const session = await redeemStorageSetupAuthority(captured(), { fetchImpl });
      const inspection = session.request("inspect", {});
      await vi.advanceTimersByTimeAsync(125_000);
      expect(fetchImpl.mock.calls[1]![1]!.signal!.aborted).toBe(false);
      finishInspect(reply({ state: "blank" }));
      await expect(inspection).resolves.toEqual({ state: "blank" });
      const uncertain = expect(session.request("prepare", {})).rejects.toMatchObject({ uncertain: true });
      await vi.advanceTimersByTimeAsync(30_000);
      await uncertain;
      vi.setSystemTime(now + 15 * 60_000 - 1_000);
      const expired = expect(session.request("inspect", {})).rejects.toMatchObject({ uncertain: false });
      await vi.advanceTimersByTimeAsync(1_000);
      await expired;
      expect(fetchImpl.mock.calls.map(([path]) => path)).toEqual([
        "/api/v1/storage-setup/authority-handoff", "/api/v1/storage-setup/inspect",
        "/api/v1/storage-setup/prepare", "/api/v1/storage-setup/inspect",
      ]);
    } finally { vi.useRealTimers(); }
  });
  test("closing setup cancels a pending catalog inspection", async () => {
    const fetchImpl = vi.fn<typeof fetch>().mockResolvedValueOnce(reply()).mockImplementationOnce((_path, init) =>
      new Promise((_resolve, reject) => init!.signal!.addEventListener("abort", () => reject(new Error("closed")), { once: true })));
    const session = await redeemStorageSetupAuthority(captured(), { fetchImpl, now: () => now });
    const closed = expect(session.request("inspect", {})).rejects.toMatchObject({ uncertain: false });
    session.dispose();
    await closed;
    expect(fetchImpl).toHaveBeenCalledTimes(2);
  });
  test.each(["absent", "invalid"] as const)("does not contact any service for a %s grant", async state => {
    const fetchImpl = vi.fn<typeof fetch>();
    await expect(redeemStorageSetupAuthority({ state }, { fetchImpl })).rejects.toBeInstanceOf(StorageSetupUnavailable);
    expect(fetchImpl).not.toHaveBeenCalled();
  });
  test.each([
    { ...payload, schema: "branespace.shell.authority.v1" }, { ...payload, extra: true },
    { ...payload, expires_at: "2026-10-05T12:00:00Z" }, { ...payload, expires_at: "2026-10-06T12:00:00Z" },
    { ...payload, expires_at: "2026-10-05T12:15:00+00:00" }, { ...payload, authority_token: "B".repeat(43) },
    { ...payload, generation_id: "other" }, { ...payload, scheme: "Basic" },
    { ...payload, schema: "branespace.storage_setup.authority.v1" },
    { ...payload, renewal_token: token }, { ...payload, renewal_token: "B".repeat(43) },
    { ...payload, renewal_expires_at: "2026-10-05T16:00:01Z" },
    { ...payload, renewal_expires_at: "2026-10-05T12:14:00Z" },
  ])("rejects a malformed or wrong-purpose response without replay", async body => {
    const fetchImpl = vi.fn<typeof fetch>().mockResolvedValue(reply(body));
    await expect(redeemStorageSetupAuthority(captured(), { fetchImpl, now: () => now })).rejects.toBeInstanceOf(StorageSetupUnavailable);
    expect(fetchImpl).toHaveBeenCalledOnce();
  });
  test("rejects caching or oversized authority replies", async () => {
    for (const response of [new Response(JSON.stringify(payload)),
      new Response("x".repeat(4097), { headers: { "Cache-Control": "no-store" } })]) {
      const fetchImpl = vi.fn<typeof fetch>().mockResolvedValue(response);
      await expect(redeemStorageSetupAuthority(captured(), { fetchImpl, now: () => now })).rejects.toBeInstanceOf(StorageSetupUnavailable);
      expect(fetchImpl).toHaveBeenCalledOnce();
    }
  });
  test("expiry, disposal and arbitrary paths prevent new dispatch", async () => {
    for (const disposition of ["expired", "disposed", "path"]) {
      let clock = now;
      const fetchImpl = vi.fn<typeof fetch>().mockResolvedValueOnce(reply());
      const session = await redeemStorageSetupAuthority(captured(), { fetchImpl, now: () => clock });
      if (disposition === "expired") clock += 15 * 60_000;
      if (disposition === "disposed") session.dispose();
      await expect(session.request(disposition === "path" ? "../shell/authority" as StorageSetupOperation : "inspect", {})).rejects.toBeInstanceOf(StorageSetupUnavailable);
      expect(fetchImpl).toHaveBeenCalledOnce();
    }
  });
  test("expiry retains separate renewal proof; explicit renewal rotates custody without replaying an operation", async () => {
    let clock = now;
    const persistence = vi.spyOn(Storage.prototype, "setItem");
    const renewed = { ...payload, authority_token: nextToken, renewal_token: nextRenewalToken, expires_at: "2026-10-05T12:30:00Z" };
    const fetchImpl = vi.fn<typeof fetch>().mockResolvedValueOnce(reply()).mockResolvedValueOnce(reply(renewed)).mockResolvedValueOnce(reply({ state: "blank" }));
    const session = await redeemStorageSetupAuthority(captured(), { fetchImpl, now: () => clock });
    clock += 15 * 60_000;
    session.expire();
    expect(session.canRenew()).toBe(true);
    await expect(session.request("create", {})).rejects.toBeInstanceOf(StorageSetupUnavailable);
    expect(fetchImpl).toHaveBeenCalledOnce();
    await session.renew();
    expect(fetchImpl.mock.calls[1]![0]).toBe("/api/v1/storage-setup/authority-renew");
    expect(fetchImpl.mock.calls[1]![1]).toMatchObject({ body: "{}", headers: { Authorization: `Bearer ${renewalToken}` }, credentials: "omit", cache: "no-store", redirect: "error" });
    expect(session.expiresAt).toBe(renewed.expires_at); expect(session.renewalExpiresAt).toBe(payload.renewal_expires_at);
    await session.request("inspect", {});
    expect(fetchImpl.mock.calls[2]![1]?.headers).toMatchObject({ Authorization: `Bearer ${nextToken}` });
    expect(fetchImpl.mock.calls.map(([path]) => path)).not.toContain("/api/v1/storage-setup/create");
    expect(JSON.stringify(session)).not.toContain(nextRenewalToken); expect(persistence).not.toHaveBeenCalled();
  });
  test("lost renewal consumes local proof and cannot be retried or used for normal work", async () => {
    const fetchImpl = vi.fn<typeof fetch>().mockResolvedValueOnce(reply()).mockRejectedValue(new Error("synthetic lost response"));
    const session = await redeemStorageSetupAuthority(captured(), { fetchImpl, now: () => now });
    await expect(session.renew()).rejects.toBeInstanceOf(StorageSetupUnavailable);
    expect(session.canRenew()).toBe(false);
    await expect(session.renew()).rejects.toBeInstanceOf(StorageSetupUnavailable);
    await expect(session.request("inspect", {})).rejects.toBeInstanceOf(StorageSetupUnavailable);
    expect(fetchImpl).toHaveBeenCalledTimes(2);
  });
  test.each(["absolute-expiry", "dispose"])("%s retires renewal without a network request", async disposition => {
    let clock = now;
    const fetchImpl = vi.fn<typeof fetch>().mockResolvedValueOnce(reply());
    const session = await redeemStorageSetupAuthority(captured(), { fetchImpl, now: () => clock });
    if (disposition === "absolute-expiry") clock += 4 * 60 * 60_000; else session.dispose();
    expect(session.canRenew()).toBe(false);
    await expect(session.renew()).rejects.toBeInstanceOf(StorageSetupUnavailable);
    expect(fetchImpl).toHaveBeenCalledOnce();
  });
  test.each([
    { ...payload, authority_token: nextToken, renewal_token: nextRenewalToken, generation_id: "20000000-0000-4000-8000-000000000002" },
    { ...payload, authority_token: nextToken, renewal_token: nextRenewalToken, renewal_expires_at: "2026-10-05T15:59:59Z" },
    { ...payload, authority_token: nextToken },
    { ...payload, renewal_token: nextRenewalToken },
  ])("renewal rejects changed identity, deadline or unrotated proof", async value => {
    const fetchImpl = vi.fn<typeof fetch>().mockResolvedValueOnce(reply()).mockResolvedValueOnce(reply(value));
    const session = await redeemStorageSetupAuthority(captured(), { fetchImpl, now: () => now });
    await expect(session.renew()).rejects.toBeInstanceOf(StorageSetupUnavailable);
    expect(session.canRenew()).toBe(false);
    await expect(session.renew()).rejects.toBeInstanceOf(StorageSetupUnavailable);
    expect(fetchImpl).toHaveBeenCalledTimes(2);
  });
  test("a concurrent renewal cannot duplicate dispatch and disposal fences a late response", async () => {
    let resolve!: (response: Response) => void;
    const pending = new Promise<Response>(yes => { resolve = yes; });
    const fetchImpl = vi.fn<typeof fetch>().mockResolvedValueOnce(reply()).mockReturnValueOnce(pending);
    const session = await redeemStorageSetupAuthority(captured(), { fetchImpl, now: () => now });
    const first = session.renew();
    await expect(session.renew()).rejects.toBeInstanceOf(StorageSetupUnavailable);
    session.dispose();
    resolve(reply({ ...payload, authority_token: nextToken, renewal_token: nextRenewalToken }));
    await expect(first).rejects.toBeInstanceOf(StorageSetupUnavailable);
    expect(session.canRenew()).toBe(false); expect(fetchImpl).toHaveBeenCalledTimes(2);
  });
  test("lost mutation acknowledgement is uncertain and never replayed", async () => {
    const fetchImpl = vi.fn<typeof fetch>().mockResolvedValueOnce(reply()).mockRejectedValue(new Error("private database diagnostic"));
    const session = await redeemStorageSetupAuthority(captured(), { fetchImpl, now: () => now });
    await expect(session.request("create", { intent_id: generation })).rejects.toMatchObject({ uncertain: true });
    expect(fetchImpl).toHaveBeenCalledTimes(2);
  });
  test("password-bearing Create forbids redirect forwarding and never retries", async () => {
    const fetchImpl = vi.fn<typeof fetch>().mockResolvedValueOnce(reply()).mockImplementation(async (_input, init) => {
      expect(init?.redirect).toBe("error");
      throw new TypeError("redirect refused");
    });
    const session = await redeemStorageSetupAuthority(captured(), { fetchImpl, now: () => now });
    await expect(session.request("create", { passwords: { runtime: "synthetic-only" } })).rejects.toMatchObject({ uncertain: true });
    expect(fetchImpl).toHaveBeenCalledTimes(2);
  });
});
