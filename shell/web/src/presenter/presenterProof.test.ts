// @vitest-environment node

import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { describe, expect, test } from "vitest";

import {
  canonicalJsonV1,
  canonicalJsonV1Bytes,
  type CanonicalJsonValue,
} from "./canonicalJson";
import {
  signWebShellPresenterProof,
  type UnsignedWebShellPresenterProof,
} from "./presenterProof";

interface PresenterProofVector {
  session_key_base64url: string;
  unsigned_canonical_json: string;
  proof: UnsignedWebShellPresenterProof & { mac: string };
}

const VECTOR_PATH = fileURLToPath(
  new URL(
    "../../../../tests/fixtures/governance/web_shell_presenter_proof_v1.json",
    import.meta.url,
  ),
);

describe("Web Shell presenter proof v1", () => {
  test("reproduces the checked-in canonical bytes and WebCrypto MAC", async () => {
    const vector = JSON.parse(
      readFileSync(VECTOR_PATH, "utf8"),
    ) as PresenterProofVector;
    const { mac: expectedMac, ...unsigned } = vector.proof;
    const keyBytes = decodeBase64Url(vector.session_key_base64url);
    const key = await crypto.subtle.importKey(
      "raw",
      keyBytes,
      { name: "HMAC", hash: "SHA-256" },
      false,
      ["sign"],
    );
    keyBytes.fill(0);

    expect(new TextDecoder().decode(canonicalJsonV1Bytes(unsigned))).toBe(
      vector.unsigned_canonical_json,
    );
    await expect(signWebShellPresenterProof(unsigned, key)).resolves.toEqual(
      vector.proof,
    );
    expect(expectedMac).toBe(
      "hmac-sha256:b462f5bb9539233346704e51613f85028c9df462b33fe9ec54fc9587b52437cc",
    );
    expect(key.extractable).toBe(false);
    await expect(crypto.subtle.exportKey("raw", key)).rejects.toThrow();
  });

  test("uses scalar ordering and exact control escaping", () => {
    const value = {
      "\u{10000}": "line\n\u2028",
      "\ue000": '"\\\u0001',
    } as CanonicalJsonValue;

    expect(canonicalJsonV1(value)).toBe(
      '{"":"\\\"\\\\\\u0001","𐀀":"line\\u000a "}',
    );
  });

  test.each([
    ["computer_operation_for_request", "deny"],
    ["computer_folder_for_request", "deny"],
    ["unknown", "approve"],
    ["toString", "approve"],
  ])("refuses to sign %s with %s", async (target_kind, decision) => {
    const vector: PresenterProofVector = JSON.parse(readFileSync(VECTOR_PATH, "utf8"));
    const { mac: _mac, ...unsigned } = vector.proof;
    const key = await crypto.subtle.importKey("raw", decodeBase64Url(vector.session_key_base64url),
      { name: "HMAC", hash: "SHA-256" }, false, ["sign"]);
    await expect(signWebShellPresenterProof(
      { ...unsigned, target_kind, decision } as UnsignedWebShellPresenterProof, key,
    )).rejects.toThrow("unavailable for the selected approval");
  });

  test("rejects floats, negative zero, sparse arrays, and lone surrogates", () => {
    expect(() => canonicalJsonV1(1.5)).toThrow("only exact integers");
    expect(() => canonicalJsonV1(-0)).toThrow("only exact integers");
    expect(() =>
      canonicalJsonV1([, "gap"] as CanonicalJsonValue[]),
    ).toThrow("cannot contain holes");
    expect(() => canonicalJsonV1("\ud800")).toThrow("lone surrogates");
  });
});

function decodeBase64Url(value: string): Uint8Array<ArrayBuffer> {
  return new Uint8Array(
    Buffer.from(value.replace(/-/g, "+").replace(/_/g, "/"), "base64"),
  );
}
