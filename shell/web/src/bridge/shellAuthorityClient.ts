import { postJson } from "./apiClient";
import type { ShellAuthorityHandoffResponse } from "../contracts/shellAuthority";

export async function redeemShellAuthorityHandoff(
  handoffCode: string,
  apiBase?: string,
): Promise<ShellAuthorityHandoffResponse> {
  const payload = await postJson<unknown>("/api/v1/shell/authority-handoff", {
    apiBase,
    body: {
      handoff_code: handoffCode,
    },
  });
  return parseShellAuthorityHandoffResponse(payload);
}

function parseShellAuthorityHandoffResponse(
  payload: unknown,
): ShellAuthorityHandoffResponse {
  if (!isRecord(payload)) {
    throw new Error("Shell authority handoff response must be a JSON object.");
  }
  if (payload.authorization_scheme !== "Bearer") {
    throw new Error("Shell authority handoff response scheme must be Bearer.");
  }
  if (
    typeof payload.authority_token !== "string" ||
    payload.authority_token.length === 0 ||
    payload.authority_token !== payload.authority_token.trim() ||
    /\s/.test(payload.authority_token) ||
    !/^[A-Za-z0-9_-]+$/.test(payload.authority_token)
  ) {
    throw new Error("Shell authority handoff token must be an unpadded string.");
  }

  return {
    authorizationScheme: payload.authorization_scheme,
    authorityToken: payload.authority_token,
  };
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}
