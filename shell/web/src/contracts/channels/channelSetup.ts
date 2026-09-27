import type { JsonValue } from "../plugins/pluginSettings";

export interface ChannelModule {
  readonly plugin_id: string;
  readonly title: string;
  readonly provider_id: string;
  readonly runtime_revision: string;
  readonly manifest_digest: string;
}
export interface ChannelProfile { readonly profile_id: string; readonly revision: string; readonly title: string }
export interface ChannelDestination {
  readonly account_id: string;
  readonly chat_id: string;
  readonly participant_id: string;
  readonly direction: "incoming" | "self";
  readonly settings_json: string;
  readonly label: string;
}
export interface ChannelNativeStatus {
  readonly schema_version: 1;
  readonly supported: boolean;
  readonly helper_state: "missing" | "identified" | "incompatible" | "unavailable";
  readonly message: string;
  readonly settings_json: string;
  readonly checks: readonly { readonly id: string; readonly title: string; readonly state: "ready" | "action_required" | "unknown" | "unavailable"; readonly detail: string }[];
  readonly actions: readonly { readonly id: string; readonly title: string; readonly description: string; readonly available: boolean }[];
}
export interface ChannelRoute {
  readonly route_id: string;
  readonly revision: number;
  readonly state: "inactive" | "enabled" | "paused" | "revoked";
  readonly plugin_id: string;
  readonly profile_id: string;
  readonly profile_revision: string;
  readonly chat_label: string;
  readonly direction: "incoming" | "self";
  readonly allow_submit: boolean;
  readonly allow_reply: boolean;
  readonly allow_review: boolean;
  readonly listener: { readonly state: string; readonly message: string };
}
export interface ChannelSetupCatalog {
  readonly modules: readonly ChannelModule[];
  readonly profiles: readonly ChannelProfile[];
  readonly routes: readonly ChannelRoute[];
}
export interface ChannelSetupReview {
  readonly review_id: string;
  readonly title: string;
  readonly items: readonly { readonly label: string; readonly value: string }[];
  readonly expires_seconds: number;
}
export interface ChannelSetupResult {
  readonly status: "ok" | "failed" | "review_required" | "outcome_unknown";
  readonly message: string;
  readonly review?: ChannelSetupReview;
  readonly native?: ChannelNativeStatus;
  readonly destinations?: readonly ChannelDestination[];
  readonly route?: ChannelRoute;
}
export type ChannelSetupOperation = "inspect_native" | "review_native_action" | "review_inspect" |
  "review_pair" | "review_enable" | "pause" | "revoke" | "review_test" | "confirm";

/** Trusted Shell facade; no transport, local authority or grant writer reaches plugin code. */
export interface ChannelSetupOperations {
  listChannelSetup(options?: { readonly signal?: AbortSignal }): Promise<ChannelSetupCatalog>;
  channelSetupCommand(options: {
    readonly operation: ChannelSetupOperation;
    readonly pluginId?: string;
    readonly routeId?: string;
    readonly payload: Readonly<Record<string, JsonValue>>;
    readonly signal?: AbortSignal;
  }): Promise<ChannelSetupResult>;
}
