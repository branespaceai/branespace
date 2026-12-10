// @vitest-environment node
import { describe, expect, test, vi } from "vitest";
import { claimPreparationRecovery, createRecordPreparationMonitor } from "./recordPreparationMonitor";

const requestId = "10000000-0000-4000-8000-000000000005";
const attemptId = "10000000-0000-4000-8000-000000000006";
const resumeId = "10000000-0000-4000-8000-000000000007";
const receipt = { requestId, monitorToken: "a".repeat(43) };
const preparing = { request_id: requestId, phase: "preparing", completed: 2, total: 10,
  stop_requested: false, attempt_id: attemptId, resume_id: null };
function reply(value: unknown) { return new Response(JSON.stringify(value), { headers: { "Content-Type": "application/json", "Cache-Control": "no-store" } }); }

describe("native database preparation monitor", () => {
  test("only a verified claim response can open the preparation monitor", async () => {
    const fetcher = vi.fn<typeof fetch>().mockResolvedValue(new Response(JSON.stringify({
      request_id: requestId, monitor_token: receipt.monitorToken, plugin_id: "ai.test.cutroom", version: "0.8.0",
    }), { headers: { "Content-Type": "application/json" } }));
    await expect(claimPreparationRecovery("x".repeat(43), new AbortController().signal, fetcher)).rejects.toThrow();
    expect(fetcher).toHaveBeenCalledOnce();
    const [path, init] = fetcher.mock.calls[0];
    expect(path).toBe("/api/v1/plugins/record-preparation/claim");
    expect(init).toMatchObject({ credentials: "omit", mode: "same-origin", redirect: "error", referrerPolicy: "no-referrer" });
    expect(new Headers(init?.headers).has("Idempotency-Key")).toBe(false);
  });

  test("coalesces concurrent reads and fences explicit commands to the displayed attempt", async () => {
    const fetcher = vi.fn<typeof fetch>()
      .mockResolvedValueOnce(reply(preparing))
      .mockResolvedValueOnce(reply({ ...preparing, stop_requested: true }))
      .mockResolvedValueOnce(reply({ ...preparing, phase: "stopped", resume_id: resumeId, attempt_id: null }))
      .mockResolvedValueOnce(reply(preparing));
    const monitor = createRecordPreparationMonitor(receipt, fetcher);
    const [first] = await Promise.all([monitor.read(), monitor.read()]);
    expect(first).toMatchObject({ requestId, total: 10, completed: 2, attemptId });
    await monitor.stop(first.attemptId!);
    const stopped = await monitor.read();
    await monitor.resume(stopped.resumeId!);
    const calls = fetcher.mock.calls.map(([path, init]) => {
      expect(init).toMatchObject({ method: "POST", mode: "same-origin", redirect: "error", credentials: "omit", cache: "no-store" });
      expect(init?.body).toBeUndefined();
      expect(String(path)).not.toContain(receipt.monitorToken);
      expect(new Headers(init?.headers).get("Authorization")).toBe("Bearer " + receipt.monitorToken);
      return [String(path).split("/").pop(), new Headers(init?.headers).get("Idempotency-Key")];
    });
    expect(calls).toEqual([["status", null], ["stop", attemptId], ["status", null], ["resume", resumeId]]);
  });

  test("starts a fresh read after a stop even with an older poll still in flight", async () => {
    let finishOld: (value: Response) => void = () => { throw new Error("missing previous poll"); };
    const fetcher = vi.fn<typeof fetch>()
      .mockImplementationOnce(() => new Promise((resolve) => { finishOld = resolve; }))
      .mockResolvedValueOnce(reply({ ...preparing, stop_requested: true }))
      .mockResolvedValueOnce(reply({ ...preparing, phase: "stopped", attempt_id: null, resume_id: resumeId }));
    const monitor = createRecordPreparationMonitor(receipt, fetcher);
    const old = monitor.read();
    await monitor.stop(attemptId);
    const latest = monitor.read();
    finishOld(reply(preparing));
    expect((await latest).phase).toBe("stopped");
    expect((await old).phase).toBe("preparing");
    expect(fetcher).toHaveBeenCalledTimes(3);
  });

  test.each([
    { request_id: attemptId }, { completed: 11 }, { total: null }, { completed: 1.5 },
    { phase: "unknown" }, { resume_id: resumeId }, { stop_requested: 1 }, { extra: "unexpected" },
    { reason: "storage_unavailable" }, { phase: "failed", attempt_id: null, reason: "free-form database error" },
  ])("rejects mismatched or incoherent status without sending any command", async (overrides) => {
    const fetcher = vi.fn<typeof fetch>().mockResolvedValue(reply({ ...preparing, ...overrides }));
    await expect(createRecordPreparationMonitor(receipt, fetcher).read()).rejects.toThrow();
    expect(fetcher).toHaveBeenCalledOnce();
  });

  test.each(["storage_unavailable", "approval_changed", "schema_unverified"])("accepts the native failure reason %s", async (reason) => {
    const fetcher = vi.fn<typeof fetch>().mockResolvedValue(reply({ ...preparing, phase: "failed", attempt_id: null, resume_id: resumeId, reason }));
    await expect(createRecordPreparationMonitor(receipt, fetcher).read()).resolves.toMatchObject({ phase: "failed", reason, resumeId });
  });

  test("accepts the replacement Core's terminal preparation receipt", async () => {
    const result = { ...preparing, phase: "completed", completed: 10, attempt_id: null, resume_id: null };
    const fetcher = vi.fn<typeof fetch>().mockResolvedValue(reply(result));
    const monitor = createRecordPreparationMonitor(receipt, fetcher);
    await expect(monitor.read()).resolves.toMatchObject({ phase: "completed", attemptId: null, resumeId: null });
    expect((await monitor.read()).phase).toBe("completed");
    expect(fetcher).toHaveBeenCalledOnce();
  });

  test("recovers the receipt after a lost acceptance and rejects a later request substitution", async () => {
    const fetcher = vi.fn<typeof fetch>()
      .mockResolvedValueOnce(reply(preparing)).mockResolvedValueOnce(reply({ ...preparing, request_id: resumeId }));
    const monitor = createRecordPreparationMonitor({ monitorToken: receipt.monitorToken }, fetcher);
    expect((await monitor.read()).requestId).toBe(requestId);
    await expect(monitor.read()).rejects.toThrow();
  });
});
