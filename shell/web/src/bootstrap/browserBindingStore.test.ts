import { webcrypto } from "node:crypto";
import { afterEach, beforeEach, describe, expect, test } from "vitest";

import {
  BROWSER_BINDING_CREDENTIAL_SCHEMA,
  createPendingBrowserBinding,
} from "./browserBindingStore";

const SHELL_ORIGIN = "http://127.0.0.1:49152";
const BINDING_ID = "10000000-0000-4000-8000-000000000001";
const REGISTRATION_ID = "10000000-0000-4000-8000-000000000002";

let originalCrypto: Crypto;

describe("durable browser-binding key custody", () => {
  beforeEach(() => {
    originalCrypto = globalThis.crypto;
    Object.defineProperty(globalThis, "crypto", {
      configurable: true,
      value: webcrypto,
    });
  });

  afterEach(() => {
    Object.defineProperty(globalThis, "crypto", {
      configurable: true,
      value: originalCrypto,
    });
  });

  test("creates one nonextractable P-256 key and canonical 91-byte SPKI", async () => {
    const identities = [BINDING_ID, REGISTRATION_ID][Symbol.iterator]();
    const pending = await createPendingBrowserBinding(
      SHELL_ORIGIN,
      () => identities.next().value ?? "",
    );

    expect(pending).toMatchObject({
      state: "pending",
      bindingId: BINDING_ID,
      registrationRequestId: REGISTRATION_ID,
      shellOrigin: SHELL_ORIGIN,
      credentialSchema: BROWSER_BINDING_CREDENTIAL_SCHEMA,
    });
    expect(pending.privateKey.extractable).toBe(false);
    expect(pending.privateKey.type).toBe("private");
    expect(pending.privateKey.usages).toEqual(["sign"]);
    await expect(
      crypto.subtle.exportKey("pkcs8", pending.privateKey),
    ).rejects.toThrow(/not extractable/i);
    expect(decodeBase64Url(pending.publicSpkiBase64url)).toHaveLength(91);
  });

  test("rejects non-loopback origins and colliding identities", async () => {
    await expect(
      createPendingBrowserBinding("http://localhost:49152"),
    ).rejects.toThrow("origin");
    await expect(
      createPendingBrowserBinding(SHELL_ORIGIN, () => BINDING_ID),
    ).rejects.toThrow("identities");
  });
});

function decodeBase64Url(value: string): Uint8Array {
  const remainder = value.length % 4;
  const decoded = atob(
    value.replace(/-/g, "+").replace(/_/g, "/") +
      (remainder === 0 ? "" : "=".repeat(4 - remainder)),
  );
  return Uint8Array.from(decoded, (character) => character.charCodeAt(0));
}
