import type { PluginViewTypeDescriptor } from "./pluginViews";

export interface DocumentCall {
  id: string;
  operation: "describe" | "propose";
  payload: string;
  revision: string | null;
  replaces: string | null;
}

export interface WorkspaceConversation {
  readonly sessionId: string;
  readonly title: string;
}

export interface WorkspaceDocument {
  readonly mountId: string;
  readonly view: PluginViewTypeDescriptor;
  readonly label: string;
  readonly epoch: number;
  readonly signal: AbortSignal;
  deliver(call: DocumentCall, authority: AbortSignal): Promise<{ status: string }>;
  detach(): void;
}
