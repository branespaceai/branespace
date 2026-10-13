import { afterEach, describe, expect, test, vi } from "vitest";
import { redeemStorageSetupAuthority, StorageSetupUnavailable, type StorageSetupOperation } from "./storageSetupAuthority";
import { captureAndScrubStorageSetupFragment } from "../../bootstrap/launchFragment";

const grant = "A".repeat(43);
const token = "AAECAwQFBgcICQoLDA0ODxAREhMUFRYXGBkaGxwdHh8";
const generation = "10000000-0000-4000-8000-000000000001";
const now = Date.parse("2026-10-05T12:00:00Z");
const payload = { schema: "branespace.storage_setup.authority.v1", scheme: "Bearer", authority_token: token,
  expires_at: "2026-10-05T12:15:00Z", generation_id: generation };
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
    expect(JSON.stringify(session)).not.toContain(token); expect(JSON.stringify(session)).not.toContain(grant);
    expect(await session.request("inspect", {})).toEqual({ state: "blank" });
    expect(fetchImpl.mock.calls[1]![0]).toBe("/api/v1/storage-setup/inspect");
    expect(fetchImpl.mock.calls[1]![1]?.headers).toMatchObject({ Authorization: `Bearer ${token}` });
    await expect(redeemStorageSetupAuthority(launch, { fetchImpl, now: () => now })).rejects.toBeInstanceOf(StorageSetupUnavailable);
    expect(fetchImpl).toHaveBeenCalledTimes(2); expect(persistence).not.toHaveBeenCalled();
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
