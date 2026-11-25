import {
  canonicalJsonV1Bytes,
  type CanonicalJsonValue,
} from "./canonicalJson";

export interface UnsignedWebShellPresenterProof {
  readonly schema_id: "agent.run.web_shell_presenter_proof.v1";
  readonly schema_version: 1;
  readonly presenter_session_id: string;
  readonly target_kind: "run_plan" | "computer_operation" | "computer_operation_for_request";
  readonly target_id: string;
  readonly decision: "approve" | "deny";
  readonly target_commitment: string;
  readonly fingerprint: string;
  readonly actor_id: "local.node.operator";
  readonly authority_scope: string;
  readonly shell_origin: string;
  readonly presenter_nonce: string;
  readonly issued_at: string;
  readonly expires_at: string;
}

export interface WebShellPresenterProof extends UnsignedWebShellPresenterProof {
  readonly mac: string;
}

export async function signWebShellPresenterProof(
  unsigned: UnsignedWebShellPresenterProof,
  presenterKey: CryptoKey,
): Promise<WebShellPresenterProof> {
  const canonicalBytes = canonicalJsonV1Bytes(
    unsigned as unknown as CanonicalJsonValue,
  );
  const signature = await crypto.subtle.sign(
    "HMAC",
    presenterKey,
    canonicalBytes,
  );
  return {
    ...unsigned,
    mac: `hmac-sha256:${lowercaseHex(new Uint8Array(signature))}`,
  };
}

function lowercaseHex(bytes: Uint8Array): string {
  return Array.from(bytes, (byte) => byte.toString(16).padStart(2, "0")).join("");
}
