import { afterEach, describe, expect, test, vi } from "vitest";
import { instrumentFontReady } from "./telemetryTexture";

afterEach(() => {
  delete (document as { fonts?: unknown }).fonts;
  vi.useRealTimers();
});

describe("instrument font readiness", () => {
  test("is nothing to wait for without a font API, and otherwise waits for the face or the budget", async () => {
    expect(instrumentFontReady()).toBeUndefined();

    const load = vi.fn((_font: string) => Promise.resolve([] as FontFace[]));
    (document as { fonts?: unknown }).fonts = { load };
    await expect(instrumentFontReady()).resolves.toBeUndefined();
    expect(load).toHaveBeenCalledTimes(2);
    expect(load.mock.calls[0]?.[0]).toContain("B612");

    vi.useFakeTimers();
    (document as { fonts?: unknown }).fonts = { load: () => new Promise(() => undefined) };
    const slow = instrumentFontReady();
    vi.advanceTimersByTime(400);
    await expect(slow).resolves.toBeUndefined();
  });
});
