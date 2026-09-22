export type UsagePeriod = 7 | 30 | 90;

export interface DailyTokenUsage {
  date: string;
  inputTokens: number;
  outputTokens: number;
  totalTokens: number;
  reportedCalls: number;
  unreportedCalls: number;
}

export interface TokenUsage {
  days: UsagePeriod;
  timezone: "UTC";
  startDate: string;
  endDate: string;
  inputTokens: number;
  outputTokens: number;
  totalTokens: number;
  reportedCalls: number;
  unreportedCalls: number;
  daily: readonly DailyTokenUsage[];
}

export interface NativeStatsOperations {
  readTokenUsage(days: UsagePeriod, options?: { signal?: AbortSignal }): Promise<TokenUsage>;
}
