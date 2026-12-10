// @vitest-environment node
import { describe, expect, test, vi } from "vitest";
import { createNativeStatsOperations, parseTokenUsage } from "./tokenUsageClient";
import type { TrustedRouteClient } from "../transport/trustedRouteClient";

function response() {
  return {
    days: 7, timezone: "UTC", start_date: "2026-09-15", end_date: "2026-09-21",
    input_tokens: 100, output_tokens: 20, total_tokens: 120, reported_calls: 1, unreported_calls: 2,
    daily: Array.from({ length: 7 }, (_, i) => ({
      date: `2026-09-${15 + i}`, input_tokens: i === 6 ? 100 : 0,
      output_tokens: i === 6 ? 20 : 0, total_tokens: i === 6 ? 120 : 0,
      reported_calls: i === 6 ? 1 : 0, unreported_calls: i === 6 ? 2 : 0,
    })),
  };
}

describe("Native token usage client", () => {
  test("uses the trusted route, bounds the response and forwards cancellation", async () => {
    const get = vi.fn().mockResolvedValue(response());
    const controller = new AbortController();
    const usage = await createNativeStatsOperations({ get } as unknown as TrustedRouteClient)
      .readTokenUsage(7, { signal: controller.signal });
    expect(get).toHaveBeenCalledWith("/api/v1/model-token-usage?days=7", { signal: controller.signal, maxResponseBytes: 65_536 });
    expect(usage.totalTokens).toBe(120);
    expect(usage.unreportedCalls).toBe(2);
    expect(usage.daily.at(-1)?.inputTokens).toBe(100);
  });

  test("rejects mismatched periods, corrupt counts, totals and duplicate or missing days", () => {
    const mutations = [
      (v: any) => { v.days = 30; }, (v: any) => { v.timezone = "local"; },
      (v: any) => { v.total_tokens = 999; }, (v: any) => { v.input_tokens = true; },
      (v: any) => { v.daily[6].output_tokens = -1; }, (v: any) => { v.daily[6].input_tokens = 1.2; },
      (v: any) => { v.daily[6].reported_calls = 0; }, (v: any) => { v.daily[1].date = v.daily[0].date; },
      (v: any) => { v.end_date = "2026-09-22"; }, (v: any) => { v.daily.pop(); },
      (v: any) => { v.private_response = "not allowed"; },
    ];
    for (const mutate of mutations) {
      const value = response(); mutate(value);
      expect(() => parseTokenUsage(value, 7)).toThrow("Token usage data is invalid");
    }
  });
});
