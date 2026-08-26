export interface ShellAuthorityHandoffResponse {
  authorizationScheme: "Bearer";
  authorityToken: string;
}

export interface WebShellPresenterSessionResponse {
  schemaId: "agent.run.web_shell_presenter_session.v1";
  schemaVersion: 1;
  presenterSessionId: string;
  presenterSessionKey: string;
  shellOrigin: string;
  actorId: "local.node.operator";
  authorityScope: string;
  issuedAt: string;
  expiresAt: string;
}

export type WebShellPresenterSessionMetadata = Omit<
  WebShellPresenterSessionResponse,
  "schemaId" | "schemaVersion" | "presenterSessionKey"
>;

export interface ShellSessionReattachmentMaterialResponse {
  schemaId: "shell.session_reattachment.v1";
  schemaVersion: 1;
  reattachmentId: string;
  reattachmentKey: string;
  shellOrigin: string;
  issuedAt: string;
  expiresAt: string;
}

export interface ShellSessionReattachmentResultResponse {
  schemaId: "shell.session_reattachment_result.v1";
  schemaVersion: 1;
  authorizationScheme: "Bearer";
  authorityToken: string;
  presenterSession: WebShellPresenterSessionResponse;
  reattachment: ShellSessionReattachmentMaterialResponse;
}

export interface ShellSessionReattachmentProof {
  readonly schema_id: "shell.session_reattachment_proof.v1";
  readonly schema_version: 1;
  readonly reattachment_id: string;
  readonly shell_origin: string;
  readonly nonce: string;
  readonly issued_at: string;
  readonly expires_at: string;
  readonly mac: string;
}
