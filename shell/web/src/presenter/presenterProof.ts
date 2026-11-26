import {
  canonicalJsonV1Bytes,
  type CanonicalJsonValue,
} from "./canonicalJson";

type PresenterDecision = "approve" | "deny";
const decisionsByTarget = {
  run_plan: ["approve", "deny"],
  computer_operation: ["approve", "deny"],
  computer_operation_for_request: ["approve"],
  computer_folder_for_request: ["approve"],
} satisfies Record<string, readonly PresenterDecision[]>;

export interface UnsignedWebShellPresenterProof {
  readonly schema_id: "agent.run.web_shell_presenter_proof.v1";
  readonly schema_version: 1;
  readonly presenter_session_id: string;
  readonly target_kind: keyof typeof decisionsByTarget;
  readonly target_id: string;
  readonly decision: PresenterDecision;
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
  const decisions: readonly PresenterDecision[] = Object.hasOwn(decisionsByTarget, unsigned.target_kind)
    ? decisionsByTarget[unsigned.target_kind] : [];
  if (!decisions.includes(unsigned.decision)) {
    throw new TypeError("This decision is unavailable for the selected approval.");
  }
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
