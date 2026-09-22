import type { DailyTokenUsage, NativeStatsOperations, TokenUsage, UsagePeriod } from "../../contracts/statistics/tokenUsage";
import type { TrustedRouteClient } from "../transport/trustedRouteClient";

export function createNativeStatsOperations(client: TrustedRouteClient): NativeStatsOperations {
  return Object.freeze({
    async readTokenUsage(days: UsagePeriod, options: { signal?: AbortSignal } = {}) {
      if (![7, 30, 90].includes(days)) throw new TypeError("Invalid token usage period.");
      return parseTokenUsage(await client.get(`/api/v1/model-token-usage?days=${days}`, {
        ...options, maxResponseBytes: 65_536,
      }), days);
    },
  });
}

export function parseTokenUsage(value: unknown, requestedDays: UsagePeriod): TokenUsage {
  const record = object(value);
  const keys = ["input_tokens", "output_tokens", "total_tokens", "reported_calls", "unreported_calls"] as const;
  exactKeys(record, ["days", "timezone", "start_date", "end_date", "daily", ...keys]);
  if (record.days !== requestedDays || record.timezone !== "UTC" || !Array.isArray(record.daily) || record.daily.length !== requestedDays) fail();
  const startDate = date(record.start_date), endDate = date(record.end_date);
  const daily = record.daily.map((value, index): DailyTokenUsage => {
    const row = object(value);
    exactKeys(row, ["date", ...keys]);
    const day = date(row.date);
    if (Date.parse(`${day}T00:00:00Z`) !== Date.parse(`${startDate}T00:00:00Z`) + index * 86_400_000) fail();
    return { date: day, ...counts(row) };
  });
  const totals = counts(record);
  for (const key of ["inputTokens", "outputTokens", "totalTokens", "reportedCalls", "unreportedCalls"] as const) {
    if (daily.reduce((sum, day) => sum + day[key], 0) !== totals[key]) fail();
  }
  if (daily.at(-1)?.date !== endDate) fail();
  return { days: requestedDays, timezone: "UTC", startDate, endDate, daily, ...totals };
}

function counts(row: Record<string, unknown>) {
  const inputTokens = count(row.input_tokens), outputTokens = count(row.output_tokens);
  const totalTokens = count(row.total_tokens);
  if (inputTokens + outputTokens !== totalTokens) fail();
  const reportedCalls = count(row.reported_calls);
  if (reportedCalls === 0 && totalTokens !== 0) fail();
  return { inputTokens, outputTokens, totalTokens, reportedCalls, unreportedCalls: count(row.unreported_calls) };
}

function object(value: unknown): Record<string, unknown> {
  if (value === null || typeof value !== "object" || Array.isArray(value)) return fail();
  return value as Record<string, unknown>;
}
function exactKeys(value: Record<string, unknown>, keys: readonly string[]) {
  if (Object.keys(value).length !== keys.length || !keys.every((key) => Object.hasOwn(value, key))) fail();
}
function count(value: unknown): number {
  if (typeof value !== "number" || !Number.isSafeInteger(value) || value < 0) return fail();
  return value;
}
function date(value: unknown): string {
  if (typeof value !== "string" || !/^\d{4}-\d{2}-\d{2}$/.test(value)) return fail();
  const timestamp = Date.parse(`${value}T00:00:00Z`);
  if (!Number.isFinite(timestamp) || new Date(timestamp).toISOString().slice(0, 10) !== value) return fail();
  return value;
}
function fail(): never { throw new TypeError("Token usage data is invalid."); }
