import type { JsonValue } from "../plugins/pluginSettings";
import type { OAuthConnectionOperations } from "./oauthConnections";

export type ConnectionStatus = "active" | "disabled" | "deleted";

export interface ConnectionRecord {
  readonly connectionId: string;
  readonly displayName: string;
  readonly connectionTypeId: string;
  readonly declaringPluginId: string;
  readonly connectionTypeDigest: string;
  readonly status: ConnectionStatus;
  readonly settings: Readonly<Record<string, JsonValue>>;
  readonly secretRefs: Readonly<Record<string, string>>;
  readonly createdAt: string;
  readonly updatedAt: string;
  readonly disabledAt: string | null;
  readonly deletedAt: string | null;
}

export interface ConnectionDefaultProjection {
  readonly connectionTypeId: string;
  readonly connectionId: string | null;
  readonly available: boolean;
  readonly reason: string | null;
}

export interface ConnectionList {
  readonly schemaVersion: 1;
  readonly returnedCount: number;
  readonly defaultCount: number;
  readonly connections: readonly ConnectionRecord[];
  readonly defaults: readonly ConnectionDefaultProjection[];
}

export interface ConnectionDefaultSelection {
  readonly connectionTypeId: string;
  readonly connectionId: string;
  readonly setAt: string;
}

export type ConnectionMutationFailureOutcome = "refused" | "outcome_unknown";

/**
 * Distinguishes a command proven not to have run from one whose durable result
 * must be inspected before a user decides whether to retry.
 */
export class ConnectionMutationError extends Error {
  readonly outcome: ConnectionMutationFailureOutcome;

  constructor(outcome: ConnectionMutationFailureOutcome, message: string) {
    super(message);
    this.name = "ConnectionMutationError";
    this.outcome = outcome;
  }
}

export interface ConnectionOperations extends Partial<OAuthConnectionOperations> {
  listConnections(options?: {
    readonly signal?: AbortSignal;
  }): Promise<ConnectionList>;

  createConnection(options: {
    readonly connectionTypeId: string;
    readonly displayName: string;
    readonly settings: Readonly<Record<string, JsonValue>>;
    readonly secretValues: Readonly<Record<string, string>>;
    readonly explicitSecretRefs: Readonly<Record<string, string>>;
    readonly setDefault: boolean;
    readonly signal?: AbortSignal;
  }): Promise<ConnectionRecord>;

  updateConnection(options: {
    readonly connectionId: string;
    readonly displayName: string;
    readonly settings: Readonly<Record<string, JsonValue>>;
    readonly secretRefs: Readonly<Record<string, string>>;
    readonly definitionReview?: { savedDigest: string; currentDigest: string; updatedAt: string };
    readonly signal?: AbortSignal;
  }): Promise<ConnectionRecord>;

  setDefaultConnection(options: {
    readonly connectionTypeId: string;
    readonly connectionId: string;
    readonly signal?: AbortSignal;
  }): Promise<ConnectionDefaultSelection>;

  disableConnection(options: {
    readonly connectionId: string;
    readonly signal?: AbortSignal;
  }): Promise<ConnectionRecord>;

  deleteConnection(options: {
    readonly connectionId: string;
    readonly signal?: AbortSignal;
  }): Promise<ConnectionRecord>;
}
