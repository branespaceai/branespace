/** A bounded diagnostic projection; never a provider-native wire request. */
export interface AgentDebuggerNode {
  readonly id: string;
  readonly label: string;
  readonly kind: string;
  readonly ownerPluginId: string | null;
  readonly sourceRevision: string | null;
  readonly contentState: "captured" | "not_captured" | "metadata";
  readonly content: string | null;
  readonly contentFormat: "text" | "json" | "none";
  readonly details: readonly { readonly label: string; readonly value: string }[];
}

export interface AgentDebuggerGraphData {
  readonly nodes: readonly AgentDebuggerNode[];
  readonly edges: readonly { readonly source: string; readonly target: string; readonly label: string }[];
}

export interface AgentDebuggerCapture {
  readonly enabled: boolean;
  readonly enabledUntil: string | null;
  readonly ttlSeconds: 900;
  readonly maxSnapshotBytes: 1_048_576;
  readonly maxTotalBytes: 16_777_216;
  readonly maxSnapshots: 64;
  readonly capturedRequests: number;
}

export type AgentDebuggerCaptureState = "captured" | "omitted" | "not_captured";
export interface AgentDebuggerRound {
  readonly moveId: string;
  readonly ordinal: number;
  readonly createdAt: string;
  readonly captureState: AgentDebuggerCaptureState;
  readonly reason: string | null;
}
export interface AgentDebuggerRun {
  readonly runId: string;
  readonly jobId: string;
  readonly sessionId: string | null;
  readonly turnId: string | null;
  readonly profileRevision: string;
  readonly createdAt: string;
  readonly roundsLimited: boolean;
  readonly rounds: readonly AgentDebuggerRound[];
}

export interface AgentDebuggerOverview {
  readonly schemaVersion: 1;
  readonly profile: {
    readonly presetId: string;
    readonly revision: string;
    readonly displayName: string;
    readonly executionProfile: string;
  };
  readonly capture: AgentDebuggerCapture;
  readonly configuredGraph: AgentDebuggerGraphData;
  readonly historyLimit: 20;
  readonly runs: readonly AgentDebuggerRun[];
}

export interface AgentDebuggerRequest {
  readonly schemaVersion: 1;
  readonly presetId: string;
  readonly profileRevision: string;
  readonly runId: string;
  readonly jobId: string;
  readonly sessionId: string | null;
  readonly turnId: string | null;
  readonly moveId: string;
  readonly ordinal: number;
  readonly preparedAt: string | null;
  readonly expiresAt: string | null;
  readonly captureState: AgentDebuggerCaptureState;
  readonly reason: string | null;
  readonly graph: AgentDebuggerGraphData;
}

export interface AgentDebuggerCaptureResult {
  readonly schemaVersion: 1;
  readonly presetId: string;
  readonly profileRevision: string;
  readonly capture: AgentDebuggerCapture;
}

export interface AgentDebuggerSelection {
  readonly presetId: string;
  readonly expectedRevision: string;
  readonly signal?: AbortSignal;
}
export interface AgentDebuggerOperations {
  inspectProfile(options: AgentDebuggerSelection): Promise<AgentDebuggerOverview>;
  inspectRequest(options: AgentDebuggerSelection & { readonly moveId: string }): Promise<AgentDebuggerRequest>;
  setCapture(options: AgentDebuggerSelection & { readonly enabled: boolean }): Promise<AgentDebuggerCaptureResult>;
  clearCapture(options: AgentDebuggerSelection): Promise<AgentDebuggerCaptureResult>;
}
