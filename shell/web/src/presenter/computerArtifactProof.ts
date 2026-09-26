import { canonicalJsonV1Bytes, type CanonicalJsonValue } from "./canonicalJson";
import type { UnsignedToolOperationProof } from "./functionToolProof";

export const COMPUTER_ARTIFACT_PROOF_SCHEMA =
  "agent.run.web_shell_computer_artifact_presenter_proof.v1";

/** Distinct authority and MAC domain: neither command nor tool consent. */
export interface UnsignedComputerArtifactProof extends Omit<
  UnsignedToolOperationProof, "schema_id" | "target_kind" | "remember_scope"
> {
  readonly schema_id: typeof COMPUTER_ARTIFACT_PROOF_SCHEMA;
  readonly target_kind: "computer_artifact";
  readonly stage: "read" | "disclose";
}

export async function signComputerArtifactProof(
  unsigned: UnsignedComputerArtifactProof,
  key: CryptoKey,
): Promise<UnsignedComputerArtifactProof & { readonly mac: string }> {
  const domain = new TextEncoder().encode(COMPUTER_ARTIFACT_PROOF_SCHEMA + "\0");
  const canonical = canonicalJsonV1Bytes(unsigned as unknown as CanonicalJsonValue);
  const bytes = new Uint8Array(domain.length + canonical.length);
  bytes.set(domain);
  bytes.set(canonical, domain.length);
  const signed = await crypto.subtle.sign("HMAC", key, bytes);
  const hex = Array.from(new Uint8Array(signed), byte => byte.toString(16).padStart(2, "0")).join("");
  return { ...unsigned, mac: `hmac-sha256:${hex}` };
}
