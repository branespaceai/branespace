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
