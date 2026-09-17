import type {
  FrontendModuleDescriptor,
  FrontendModuleLoader,
} from "./contracts";

export interface SystemModuleOpenRequest {
  readonly id: number;
  readonly moduleId: string;
  readonly contributionId: string;
}

export interface HostDestructiveConfirmationRequest<Result> {
  readonly title: string;
  readonly subject: string;
  readonly explanation: string;
  readonly confirmLabel: string;
  readonly pendingLabel: string;
  readonly signal?: AbortSignal;
  readonly perform: (
    actionId: string,
    signal: AbortSignal,
  ) => Promise<Result>;
}

export interface BundledSystemModuleHostActions {
  requestDestructiveConfirmation<Result>(
    request: HostDestructiveConfirmationRequest<Result>,
  ): Promise<Result | undefined>;
}

/**
 * Audited Shell-bundled companion registration. Backend installation can make
 * a companion visible, but no plugin supplies executable browser code.
 */
export interface BundledSystemModuleRegistration {
  readonly descriptor: FrontendModuleDescriptor;
  readonly createLoader: (
    hostActions: BundledSystemModuleHostActions,
  ) => FrontendModuleLoader;
  /** Live host authority fence. A false transition must unload an open view. */
  readonly authorityAvailable: () => boolean;
  readonly authorityUnavailableReason?: () => string | undefined;
  /** Clears bounded provider-private mediation state on host/session retirement. */
  readonly releaseRetainedState?: () => void;
}
