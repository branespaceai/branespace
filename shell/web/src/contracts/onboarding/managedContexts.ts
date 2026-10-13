/** Non-secret local selections. Remote credentials never cross this interface. */
export interface ManagedContextConfiguration {
  readonly service_origin: string;
  readonly store_id: string;
  readonly history_id: string;
  readonly context_id: string;
  readonly issuer: string;
  readonly discovery_url: string;
  readonly client_id: string;
  readonly redirect_uri: string;
  readonly signing_algorithm: "RS256" | "ES256" | "PS256";
  readonly resource: string;
  readonly issuer_ca_file: string | null;
  readonly service_ca_file: string | null;
}

export interface ManagedContext {
  readonly context_id: string;
  readonly ownership_relation_id: string;
  readonly local_principal_id: string;
  readonly configuration: ManagedContextConfiguration;
  readonly remote_principal_id: string;
  readonly remote_private_space_id: string;
  readonly state: "active" | "left";
  readonly revision: number;
}

export interface ManagedContextReview {
  readonly configuration: ManagedContextConfiguration;
  readonly configuration_digest: string;
}

export interface ManagedContextAttempt {
  readonly attempt_id: string;
  readonly state: "checking" | "signing_in" | "ready" | "completing" | "completed" | "cancelled" | "failed" | "outcome_unknown";
  readonly reason: "cancelled" | "sign_in_unavailable" | "admission_unavailable" | "inspect_contexts" | null;
  readonly context: ManagedContext | null;
}

export type ManagedContextStart = {
  readonly attempt_id: string;
  readonly configuration_digest: string;
} & ({ readonly action: "join"; readonly configuration: ManagedContextConfiguration }
  | { readonly action: "rejoin"; readonly context_id: string; readonly expected_revision: number });

export interface ManagedContextOperations {
  list(options?: { signal?: AbortSignal }): Promise<readonly ManagedContext[]>;
  review(configuration: unknown, options?: { signal?: AbortSignal }): Promise<ManagedContextReview>;
  start(request: ManagedContextStart): Promise<ManagedContextAttempt>;
  inspect(attemptId: string, options?: { signal?: AbortSignal }): Promise<ManagedContextAttempt>;
  complete(attemptId: string): Promise<ManagedContextAttempt>;
  cancel(attemptId: string): Promise<ManagedContextAttempt>;
  leave(contextId: string, expectedRevision: number): Promise<ManagedContext>;
}
