// @vitest-environment node
import { describe, expect, test, vi } from "vitest";
import { ApiClientError, fetchJson } from "../../transport/apiClient";
import { isProfileToolsChangedHttp, PROFILE_TOOLS_CHANGED_HTTP } from "./functionToolProfileErrors";

describe("known tool change HTTP detail", () => {
  test.each([
    [409, '{"detail":"profile_tools_changed"}', true],
    [409, ' { "detail" : "profile_tools_changed" } ', true],
    [409, '{"detail":"another_conflict"}', false],
    [503, '{"detail":"profile_tools_changed"}', false],
    [409, '{"detail":"profile_tools_changed","extra":"private error"}', false],
    [409, '{"detail":"unavailable","detail":"profile_tools_changed"}', false],
    [409, '{"detail":"profile_tools_changed","detail":"unavailable"}', false],
    [409, '\u00a0{"detail":"profile_tools_changed"}', false],
    [409, '\ufeff{"detail":"profile_tools_changed"}', false],
    [409, '{"detail":{"secret":"private error"}}', false],
    [409, '[{"detail":"profile_tools_changed"}]', false],
    [409, '{"detail":', false],
    [409, ' '.repeat(1_025) + '{"detail":"profile_tools_changed"}', false],
  ])("status %s and bounded exact error shape produce only the opted-in code", async (status, body, known) => {
    const request = fetchJson("/fixture", {
      apiBase: "http://127.0.0.1:18874",
      fetchImpl: vi.fn(async () => new Response(body as string, { status: status as number })),
      errorDetails: PROFILE_TOOLS_CHANGED_HTTP,
    });
    const error = await request.catch((error: unknown) => error);
    expect(error).toBeInstanceOf(ApiClientError);
    expect(isProfileToolsChangedHttp(error)).toBe(known);
    expect((error as ApiClientError).message).not.toContain("private");
    expect((error as ApiClientError).detailCode).toBe(known ? "profile_tools_changed" : undefined);
  });

  test("ordinary errors do not opt into body decoding", async () => {
    const body = new ReadableStream<Uint8Array>({ pull() { throw new Error("must not be read"); } });
    await expect(fetchJson("/fixture", {
      apiBase: "http://127.0.0.1:18874",
      fetchImpl: vi.fn(async () => new Response(body, { status: 409 })),
    })).rejects.toMatchObject({ kind: "http", status: 409, detailCode: undefined });
  });
});
