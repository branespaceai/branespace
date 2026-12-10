// @vitest-environment node
import { afterEach, describe, expect, test, vi } from "vitest";

import { fetchKernelStatus } from "./statusClient";

describe("typed Core status projection", () => {
  afterEach(() => vi.unstubAllGlobals());

  test("forwards cancellation and accepts the exact closed status shape", async () => {
    const fetchMock = vi.fn<typeof fetch>(async () =>
      response({
        healthy: false,
        checks: [{ name: "plugin runtime", state: "warn", detail: "safe" }],
      }),
    );
    vi.stubGlobal("fetch", fetchMock);
    const controller = new AbortController();

    const status = await fetchKernelStatus(undefined, {
      signal: controller.signal,
    });

    expect(status).toEqual({
      healthy: false,
      checks: [{ name: "plugin runtime", state: "warn", detail: "safe" }],
    });
    expect(fetchMock).toHaveBeenCalledWith(
      "/api/v1/status",
      expect.objectContaining({ signal: controller.signal }),
    );
  });

  test.each([
    {
      healthy: true,
      checks: [],
      injected: "not in the contract",
    },
    {
      healthy: true,
      checks: [
        { name: "database", state: "pass", detail: "safe" },
        { name: "database", state: "pass", detail: "duplicate" },
      ],
    },
    {
      healthy: true,
      checks: [{ name: " database", state: "pass", detail: "safe" }],
    },
    {
      healthy: true,
      checks: [
        {
          name: "database",
          state: "pass",
          detail: "safe",
          injected: true,
        },
      ],
    },
  ])("rejects an ambiguous or widened status contract", async (payload) => {
    vi.stubGlobal("fetch", vi.fn<typeof fetch>(async () => response(payload)));

    await expect(fetchKernelStatus()).rejects.toThrow();
  });
});

function response(value: unknown): Response {
  return new Response(JSON.stringify(value), {
    status: 200,
    headers: { "Content-Type": "application/json" },
  });
}
