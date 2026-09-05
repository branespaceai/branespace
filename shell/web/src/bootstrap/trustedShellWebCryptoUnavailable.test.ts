import { describe, expect, test, vi } from "vitest";

import { bootstrapShellSession } from "./trustedShellBootstrap";
import type { TrustedShellReattachmentStore } from "./trustedShellReattachment";

const SHELL_ORIGIN = "http://127.0.0.1:8765";
const REATTACHMENT_ID = "30000000-0000-4000-8000-000000000003";

describe("trusted Shell WebCrypto-unavailable conformance", () => {
  test("fails closed and clears the exact stale selector when proof signing is unavailable", async () => {
    // A structurally valid record reaches the production WebCrypto call, while
    // the real SubtleCrypto implementation refuses this non-native opaque key.
    // This exercises the unavailable-signing branch without a production seam
    // or mutation of the browser/global WebCrypto implementation.
    const key = {
      algorithm: { name: "HMAC", hash: { name: "SHA-256" } },
      extractable: false,
      type: "secret",
      usages: ["sign"],
    } as CryptoKey;
    const clearIfMatches = vi.fn(async () => undefined);
    const store: TrustedShellReattachmentStore = {
      async load() {
        return {
          reattachmentId: REATTACHMENT_ID,
          reattachmentKey: key,
          shellOrigin: SHELL_ORIGIN,
          issuedAt: "2026-08-25T07:00:00Z",
          expiresAt: "2099-08-25T15:00:00Z",
        };
      },
      async replace() {
        throw new Error("replacement must not run");
      },
      clearIfMatches,
    };
    const fetchImpl = vi.fn<typeof fetch>();

    await expect(
      bootstrapShellSession(
        { state: "absent" },
        {
          authorityMode: "development_reattachment_v1",
          fetchImpl,
          shellOrigin: SHELL_ORIGIN,
          reattachmentStore: store,
        },
      ),
    ).resolves.toEqual({ state: "failed" });
    expect(fetchImpl).not.toHaveBeenCalled();
    expect(clearIfMatches).toHaveBeenCalledOnce();
    expect(clearIfMatches).toHaveBeenCalledWith(REATTACHMENT_ID);
  });
});
