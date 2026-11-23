import { createCoreStorageOperations } from "../../onboarding/storageSetupClient";
import type { CoreStorageOperations } from "../../../contracts/onboarding/coreStorage";
import type { ManagedContextOperations } from "../../../contracts/onboarding/managedContexts";
import type { ManagedQueueOperations } from "../../../contracts/onboarding/managedQueue";
import { createManagedQueueOperations } from "../../onboarding/managedQueueClient";
import type { ManagedConversationOperations } from "../../../contracts/onboarding/managedConversations";
import { createManagedConversationOperations } from "../../onboarding/managedConversationClient";
import { createManagedContextOperations } from "../../onboarding/managedContextClient";
import { createSchedulerOperations } from "../../operational/schedulingClient";
import type { SchedulerOperations } from "../../../contracts/agents/scheduling";
import { createUpdateSetupOperations } from "../permissions/updateSetupClient";
import type { UpdateSetupOperations } from "../../../contracts/plugins/updateSetup";
import { createRelevanceIndexOperations } from "../../relevance/reindexClient";
import type { RelevanceIndexOperations } from "../../../contracts/relevance/reindex";
import { createNativeStatsOperations } from "../../models/tokenUsageClient";
import type { NativeStatsOperations } from "../../../contracts/statistics/tokenUsage";
import {
  ApiClientError,
  deleteJson,
  fetchBinary,
  fetchJson,
  fetchTextEventStream,
  patchJson,
  postBinaryJson,
  postJson,
  postJsonBinary,
  postJsonWithoutBody,
  putJson,
} from "../../transport/apiClient";
import {
  createCapabilityInvocationOperations,
  type CapabilityInvocationOperations,
} from "../../capabilities/capabilityInvocationClient";
import {
  createPermissionPromptabilityOperations,
  type PermissionPromptabilityOperations,
} from "../permissions/permissionPromptabilityClient";
import {
  createPermissionRecoveryOperations,
  type PermissionRecoveryOperations,
} from "../permissions/permissionRecoveryClient";
import {
  createPluginSettingsOperations,
} from "../../plugins/pluginSettingsClient";
import { createPluginLifecycleOperations } from "../../plugins/pluginLifecycleClient";
import { createPluginRegistryOperations } from "../../plugins/pluginRegistryClient";
import { createOnboardingOperations } from "../../onboarding/onboardingClient";
import { createAgenticHostOperations } from "../../agents/agenticClient";
import { createRunControlsOperations } from "../../agents/runControlsClient";
import type { RunControlsOperations } from "../../../contracts/agents/runRequestControls";
import type { MemoryRebuildOperations } from "../../../contracts/memory/memoryRebuild";
import { createMemoryRebuildOperations } from "../../memory/memoryRebuildClient";
import { createMemoryManagerOperations } from "../../memory/memoryManagerClient";
import { createDomainRecordOperations } from "../../records/domainRecordClient";
import { createSpatialSemanticRecordOperations } from "../../relevance/spatialSemanticRecordClient";
import { createRelevanceSemanticRecordOperations } from "../../relevance/relevanceSemanticRecordClient";
import { createPluginViewOperations } from "../../plugins/pluginViewClient";
import { createChannelSetupOperations } from "../../plugins/channelSetupClient";
import type { ChannelSetupOperations } from "../../../contracts/channels/channelSetup";
import { createDefaultConnectionCredentialOperations } from "../../connections/defaultConnectionCredentialClient";
import { createConnectionOperations } from "../../connections/connectionClient";
import { createOAuthConnectionOperations } from "../../connections/oauthConnectionClient";
import { signOAuthPresenterProof } from "../../../presenter/oauthPresenterProof";
import { createRemoteToolOperations } from "../../connections/remoteToolClient";
import { signStaticMcpRecipientProof } from "../../../presenter/staticMcpRecipientProof";
import { createFunctionToolProfileOperations } from "../../functionTools/profiles/functionToolClient";
import { createRoutingProfileOperations } from "../../routing/routingProfileClient";
import type { RoutingProfileOperations } from "../../../contracts/routing/routingProfiles";
import { createFunctionToolGrantOperations } from "../../functionTools/authority/functionToolGrantClient";
import { createScheduledPresentationVault } from "../../functionTools/execution/scheduledPresentation";
import { createFunctionToolConversationHost } from "../../functionTools/execution/functionToolRunClient";
import {
  deriveToolPresenterKey,
  parseToolPresenterDescriptor,
} from "../../../presenter/functionToolProof";
import { createDomainRecordAuthorityOperations } from "../../records/domainRecordAuthorityClient";
import { createFeedbackOperations } from "../../feedback/feedbackClient";
import { createOperationalFailureOperations } from "../../operational/client";
import { createNotificationOperations } from "../../operational/notificationClient";
import { createRuntimeRestartRequest } from "../../operational/runtimeRestartRequest";
import { createAgentDebuggerOperations } from "../../operational/agentDebuggerClient";
import type { AgentDebuggerOperations } from "../../../contracts/agents/agentDebugger";
import type { NotificationOperations } from "../../../contracts/operational/notifications";
import { fetchKernelStatus } from "../../operational/statusClient";
import type { OperationalFailureOperations } from "../../operational/types";
import type { FeedbackOperations } from "../../../contracts/feedback/feedback";
import { createRelevanceAuthorizationOperations } from "../../relevance/relevanceAuthorizationClient";
import {
  signWebShellPresenterProof,
  type UnsignedWebShellPresenterProof,
  type WebShellPresenterProof,
} from "../../../presenter/presenterProof";
import type { AgenticHostOperations } from "../../../contracts/agents/agentic";
import type { OnboardingOperations } from "../../../contracts/onboarding/onboarding";
import type { MemoryManagerOperations } from "../../../contracts/memory/memoryManager";
import type { DefaultConnectionCredentialOperations } from "../../../contracts/connections/defaultConnectionCredential";
import type { ConnectionOperations } from "../../../contracts/connections/connections";
import type { RemoteToolOperations } from "../../../contracts/connections/remoteTools";
import type { FunctionToolProfileOperations } from "../../../contracts/functionTools/functionTools";
import type { FunctionToolGrantOperations } from "../../../contracts/functionTools/functionToolGrants";
import type { DomainRecordAuthorityOperations } from "../../../contracts/records/domainRecordAuthorities";
import type { RelevanceAuthorizationOperations } from "../../../contracts/relevance/relevanceAuthorizations";
import type { DomainRecordOperations } from "../../../contracts/records/domainRecords";
import type { SpatialSemanticRecordOperations } from "../../../contracts/relevance/spatial";
import type { PluginViewOperations } from "../../../contracts/plugins/pluginViews";
import type { PluginSettingsOperations } from "../../../contracts/plugins/pluginSettings";
import type { PluginLifecycleOperations } from "../../../contracts/plugins/pluginLifecycle";
import type { PluginRegistryOperations } from "../../../contracts/plugins/pluginRegistry";
import type {
  PluginInventoryOperations,
  PluginPreviewOperations,
} from "../../../contracts/plugins/pluginSystem";
import { createPluginInventoryOperations } from "../../plugins/pluginSystemClient";
import type {
  TrustedRouteBinaryPostOptions,
  TrustedRouteClient,
  TrustedRoutePostOptions,
  TrustedRouteRequestOptions,
  TrustedRouteStreamOptions,
} from "../../transport/trustedRouteClient";
import type { WebShellPresenterSessionMetadata } from "../../../contracts/governance/authority/shellAuthority";
import type {
  BrowserBindingOperations,
  BrowserBindingRevocationReason,
} from "./browserBindingClient";

export interface TrustedCommandOperations
  extends CapabilityInvocationOperations,
    PermissionPromptabilityOperations,
    PermissionRecoveryOperations,
    PluginSettingsOperations,
    PluginLifecycleOperations,
    PluginInventoryOperations,
    PluginPreviewOperations,
    PluginRegistryOperations,
    OnboardingOperations,
    AgenticHostOperations,
    RunControlsOperations,
    DomainRecordOperations,
    SpatialSemanticRecordOperations,
    PluginViewOperations,
    ChannelSetupOperations,
    MemoryManagerOperations,
    MemoryRebuildOperations,
    DefaultConnectionCredentialOperations,
    ConnectionOperations,
    RemoteToolOperations,
    FunctionToolProfileOperations,
    FunctionToolGrantOperations,
    DomainRecordAuthorityOperations,
    RelevanceAuthorizationOperations,
    RelevanceIndexOperations,
    FeedbackOperations,
    OperationalFailureOperations,
    NotificationOperations,
    Partial<BrowserBindingOperations> {
  readonly coreStorage?: CoreStorageOperations;
  readonly nativeStats?: NativeStatsOperations;
  readonly agentDebugger?: AgentDebuggerOperations;
  readonly updateSetup: UpdateSetupOperations;
  readonly routingProfiles: RoutingProfileOperations;
  readonly scheduler: SchedulerOperations;
  readonly managedContexts?: ManagedContextOperations;
  readonly managedConversations?: ManagedConversationOperations;
  readonly managedQueue?: ManagedQueueOperations;
}

export interface TrustedShellSession {
  readonly commands: TrustedCommandOperations;
  /** Non-secret, stable browser preference namespace. Never grants authority. */
  readonly preferenceScope?: string;
  readonly runtimeGenerationId: string | undefined;
  readonly supervisorLifetimeId: string | undefined;
  readonly requestRuntimeRestart?: (signal?: AbortSignal) => Promise<void>;
  isActive(): boolean;
  invalidate(): void;
  subscribeInvalidation(listener: () => void): () => void;
}

interface TrustedSessionOptions {
  apiBase?: string;
  fetchImpl?: typeof fetch;
  runtimeGenerationId?: string;
  supervisorLifetimeId?: string;
  browserBindingOperations?: BrowserBindingOperations;
  releaseBrowserBindingOperations?: () => void;
}

const MAX_EXPIRY_TIMER_DELAY_MS = 2_147_000_000;
const REACHABILITY_DEADLINE_MS = 2_000;

/**
 * Owns both credentials inside one closure. Callers receive only the fixed,
 * typed host operations admitted by Core; no raw bearer, key, signer, or
 * generic authenticated transport escapes this module.
 */
export function createTrustedShellSession(
  authorityToken: string,
  presenterMetadata: WebShellPresenterSessionMetadata,
  presenterKey: CryptoKey,
  options: TrustedSessionOptions = {},
): TrustedShellSession {
  const preferenceScope = presenterMetadata.authorityScope;
  const presenterExpiresAt = Date.parse(presenterMetadata.expiresAt);
  if (!Number.isFinite(presenterExpiresAt)) {
    throw new Error("Web Shell presenter expiry is invalid.");
  }
  let retainedAuthorityToken: string | undefined = authorityToken;
  let retainedPresenterMetadata: WebShellPresenterSessionMetadata | undefined =
    presenterMetadata;
  let retainedPresenterKey: CryptoKey | undefined = presenterKey;
  let clearAgenticAttempts: () => void = () => undefined;
  let invalidateCatalogReads: () => void = () => undefined;
  let clearScheduledPresentations: () => void = () => undefined;
  let releaseBrowserBindingOperations =
    options.releaseBrowserBindingOperations ?? (() => undefined);
  let expiryTimer: number | undefined;
  let reachabilityProbe: Promise<void> | undefined;
  let reachabilityController: AbortController | undefined;
  const invalidationListeners = new Set<() => void>();

  // Best-effort release of the factory arguments. JavaScript strings cannot be
  // wiped, but the long-lived closure retains only the revocable references.
  authorityToken = "";
  presenterMetadata = undefined as never;
  presenterKey = undefined as never;

  function hasRetainedAuthority(): boolean {
    return (
      retainedAuthorityToken !== undefined &&
      retainedPresenterMetadata !== undefined &&
      retainedPresenterKey !== undefined
    );
  }

  function invalidate(): void {
    if (!hasRetainedAuthority()) {
      return;
    }
    if (expiryTimer !== undefined) {
      window.clearTimeout(expiryTimer);
      expiryTimer = undefined;
    }
    retainedAuthorityToken = undefined;
    retainedPresenterMetadata = undefined;
    retainedPresenterKey = undefined;
    reachabilityController?.abort();
    clearAgenticAttempts();
    clearScheduledPresentations();
    releaseBrowserBindingOperations();
    releaseBrowserBindingOperations = () => undefined;
    const listeners = [...invalidationListeners];
    invalidationListeners.clear();
    for (const listener of listeners) {
      try {
        listener();
      } catch {
        // Credential retirement must notify every subscriber exactly once;
        // one disposable presentation listener cannot retain authority or
        // prevent the remaining listeners from observing invalidation.
      }
    }
  }

  function expireIfNeeded(): void {
    if (hasRetainedAuthority() && Date.now() >= presenterExpiresAt) {
      invalidate();
    }
  }

  function scheduleExpiry(): void {
    if (!hasRetainedAuthority()) {
      return;
    }
    const remaining = presenterExpiresAt - Date.now();
    if (remaining <= 0) {
      invalidate();
      return;
    }
    expiryTimer = window.setTimeout(() => {
      expiryTimer = undefined;
      expireIfNeeded();
      scheduleExpiry();
    }, Math.min(remaining, MAX_EXPIRY_TIMER_DELAY_MS));
  }

  function isActive(): boolean {
    // Timers may be delayed while a browser is suspended. Every authority
    // check therefore revalidates the absolute presenter expiry as well.
    expireIfNeeded();
    return hasRetainedAuthority();
  }

  function subscribeInvalidation(listener: () => void): () => void {
    if (!isActive()) {
      listener();
      return () => undefined;
    }
    invalidationListeners.add(listener);
    return () => {
      invalidationListeners.delete(listener);
    };
  }

  function authorizedHeaders(
    headers: Record<string, string> = {},
  ): Record<string, string> {
    const token = retainedAuthorityToken;
    if (!isActive() || token === undefined) {
      throw new Error("Command authority unavailable.");
    }
    return { ...headers, Authorization: `Bearer ${token}` };
  }

  async function withAuthority<T>(operation: () => Promise<T>, managedConversation = false, managedSend = false): Promise<T> {
    try {
      return await operation();
    } catch (error) {
      if (error instanceof ApiClientError && error.status === 401 &&
        !(managedConversation && error.detailCode === "managed_conversation.authentication_required") &&
        !(managedSend && error.detailCode === "managed_conversation.authentication_required_before_send")) {
        invalidate();
      } else if (error instanceof ApiClientError &&
        (error.status === 502 || error.kind === "network")) {
        await confirmTransportLoss();
      }
      throw error;
    }
  }

  async function withCommand<T>(operation: () => Promise<T>, managedConversation = false, managedSend = false): Promise<T> {
    // Share only in-flight reads within one command generation, never a saved
    // catalog or an observation from before a configuration/authority change.
    invalidateCatalogReads();
    try {
      return await withAuthority(operation, managedConversation, managedSend);
    } finally {
      invalidateCatalogReads();
    }
  }

  function confirmTransportLoss(): Promise<void> {
    if (!isActive()) return Promise.resolve();
    if (reachabilityProbe !== undefined) return reachabilityProbe;
    const controller = new AbortController();
    reachabilityController = controller;
    const deadline = window.setTimeout(() => controller.abort(), REACHABILITY_DEADLINE_MS);
    // One failed operation does not prove whole-Core or credential loss. This
    // public typed read tests reachability only, never authority or runtime
    // identity. A replacement Core still rejects the old bearer with 401.
    const probe = fetchKernelStatus(options.apiBase, {
      signal: controller.signal,
      fetchImpl: options.fetchImpl,
    }).then(
      () => undefined,
      () => invalidate(),
    ).finally(() => {
      window.clearTimeout(deadline);
      if (reachabilityController === controller) reachabilityController = undefined;
      if (reachabilityProbe === probe) reachabilityProbe = undefined;
    });
    reachabilityProbe = probe;
    return probe;
  }

  const routeClient: TrustedRouteClient = Object.freeze({
    get(path: string, requestOptions: TrustedRouteRequestOptions = {}) {
      return withAuthority(() =>
        fetchJson<unknown>(path, {
          apiBase: options.apiBase,
          fetchImpl: options.fetchImpl,
          signal: requestOptions.signal,
          headers: authorizedHeaders(requestOptions.headers),
          acceptedStatuses: requestOptions.acceptedStatuses,
          maxResponseBytes: requestOptions.maxResponseBytes,
          errorDetails: requestOptions.errorDetails,
        }),
      );
    },
    getBinary(path: string, requestOptions: TrustedRouteRequestOptions = {}) {
      return withAuthority(() =>
        fetchBinary(path, {
          apiBase: options.apiBase,
          fetchImpl: options.fetchImpl,
          signal: requestOptions.signal,
          headers: authorizedHeaders(requestOptions.headers),
          acceptedStatuses: requestOptions.acceptedStatuses,
          maxResponseBytes: requestOptions.maxResponseBytes,
        }),
      );
    },
    post(path: string, requestOptions: TrustedRoutePostOptions) {
      return withCommand(() =>
        postJson<unknown>(path, {
          apiBase: options.apiBase,
          fetchImpl: options.fetchImpl,
          signal: requestOptions.signal,
          headers: authorizedHeaders(requestOptions.headers),
          body: requestOptions.body,
          acceptedStatuses: requestOptions.acceptedStatuses,
          maxResponseBytes: requestOptions.maxResponseBytes,
          errorDetails: requestOptions.errorDetails,
        }),
        /^\/api\/v1\/managed\/contexts\/[a-f0-9-]{36}\/(?:conversations|artifacts)(?:\/|$)/.test(path),
        /^\/api\/v1\/managed\/contexts\/[a-f0-9]{8}-(?:[a-f0-9]{4}-){3}[a-f0-9]{12}\/conversations\/[a-f0-9]{8}-(?:[a-f0-9]{4}-){3}[a-f0-9]{12}\/turns$/.test(path),
      );
    },
    postJsonBinary(path: string, requestOptions: TrustedRoutePostOptions) {
      return withAuthority(() => postJsonBinary(path, {
        apiBase: options.apiBase,
        fetchImpl: options.fetchImpl,
        ...requestOptions,
        headers: authorizedHeaders(requestOptions.headers),
      }), /^\/api\/v1\/managed\/contexts\/[a-f0-9-]{36}\/artifacts\//.test(path));
    },
    postBinary(path: string, requestOptions: TrustedRouteBinaryPostOptions) {
      return withCommand(() =>
        postBinaryJson<unknown>(path, {
          apiBase: options.apiBase,
          fetchImpl: options.fetchImpl,
          signal: requestOptions.signal,
          headers: authorizedHeaders(requestOptions.headers),
          body: requestOptions.body,
          contentType: requestOptions.contentType,
          acceptedStatuses: requestOptions.acceptedStatuses,
          maxResponseBytes: requestOptions.maxResponseBytes,
          errorDetails: requestOptions.errorDetails,
        }),
        /^\/api\/v1\/managed\/contexts\/[a-f0-9-]{36}\/artifacts\//.test(path),
      );
    },
    put(path: string, requestOptions: TrustedRoutePostOptions) {
      return withCommand(() =>
        putJson<unknown>(path, {
          apiBase: options.apiBase,
          fetchImpl: options.fetchImpl,
          signal: requestOptions.signal,
          headers: authorizedHeaders(requestOptions.headers),
          body: requestOptions.body,
          acceptedStatuses: requestOptions.acceptedStatuses,
          maxResponseBytes: requestOptions.maxResponseBytes,
        }),
      );
    },
    patch(path: string, requestOptions: TrustedRoutePostOptions) {
      return withCommand(() =>
        patchJson<unknown>(path, {
          apiBase: options.apiBase,
          fetchImpl: options.fetchImpl,
          signal: requestOptions.signal,
          headers: authorizedHeaders(requestOptions.headers),
          body: requestOptions.body,
          acceptedStatuses: requestOptions.acceptedStatuses,
          maxResponseBytes: requestOptions.maxResponseBytes,
        }),
      );
    },
    delete(path: string, requestOptions: TrustedRoutePostOptions) {
      return withCommand(() =>
        deleteJson<unknown>(path, {
          apiBase: options.apiBase,
          fetchImpl: options.fetchImpl,
          signal: requestOptions.signal,
          headers: authorizedHeaders(requestOptions.headers),
          body: requestOptions.body,
          acceptedStatuses: requestOptions.acceptedStatuses,
          maxResponseBytes: requestOptions.maxResponseBytes,
        }),
      );
    },
    postWithoutBody(
      path: string,
      requestOptions: TrustedRouteRequestOptions = {},
    ) {
      return withCommand(() =>
        postJsonWithoutBody<unknown>(path, {
          apiBase: options.apiBase,
          fetchImpl: options.fetchImpl,
          signal: requestOptions.signal,
          headers: authorizedHeaders(requestOptions.headers),
          acceptedStatuses: requestOptions.acceptedStatuses,
          maxResponseBytes: requestOptions.maxResponseBytes,
        }),
      );
    },
    stream(path: string, requestOptions: TrustedRouteStreamOptions) {
      return withAuthority(() =>
        fetchTextEventStream(path, {
          apiBase: options.apiBase,
          fetchImpl: options.fetchImpl,
          signal: requestOptions.signal,
          headers: authorizedHeaders(requestOptions.headers),
          maxEventBytes: requestOptions.maxEventBytes,
          onEvent: requestOptions.onEvent,
        }),
      );
    },
  });
  function functionToolParent() {
    const metadata = retainedPresenterMetadata;
    const key = retainedPresenterKey;
    const generation = options.runtimeGenerationId;
    if (
      !isActive() ||
      metadata === undefined ||
      key === undefined ||
      generation === undefined
    ) {
      throw new Error("Function-tool presenter authority unavailable.");
    }
    return { metadata, key, generation };
  }
  const functionToolGrants = createFunctionToolGrantOperations(routeClient, () => {
    const metadata = retainedPresenterMetadata;
    if (!isActive() || metadata === undefined) {
      throw new Error("Presenter authority unavailable.");
    }
    return metadata.presenterSessionId;
  });
  const scheduled = createScheduledPresentationVault(routeClient, functionToolParent);
  clearScheduledPresentations = scheduled.clear;
  const functionTools = createFunctionToolConversationHost(routeClient, {
    current() {
      const { metadata, generation } = functionToolParent();
      return { metadata, generation };
    },
    async signWorkspaceReview(digest) {
      if (!/^[0-9a-f]{64}$/.test(digest)) throw Error("Invalid workspace review.");
      const {key} = functionToolParent();
      const bytes = new TextEncoder().encode("core.workspace.app_recipient_review.v1\0"+digest);
      const signature = await crypto.subtle.sign("HMAC",key,bytes);
      if (functionToolParent().key !== key) throw Error("Workspace review expired.");
      return Array.from(new Uint8Array(signature),n=>n.toString(16).padStart(2,"0")).join("");
    },
    async signInitial(unsigned) {
      if (unsigned.target_kind === "run_plan" && scheduled.hasPresenter(unsigned.presenter_session_id)) return scheduled.sign(unsigned);
      const { metadata, key } = functionToolParent();
      if (
        unsigned.target_kind !== "run_plan" ||
        unsigned.presenter_session_id !== metadata.presenterSessionId ||
        unsigned.actor_id !== metadata.actorId ||
        unsigned.authority_scope !== metadata.authorityScope ||
        unsigned.shell_origin !== metadata.shellOrigin
      ) {
        throw new Error("Function-tool presenter authority unavailable.");
      }
      const proof = await signWebShellPresenterProof(unsigned, key);
      if (functionToolParent().key !== key) {
        throw new Error("Function-tool presenter authority unavailable.");
      }
      return proof;
    },
    async deriveKey(descriptor) {
      if (scheduled.hasPresenter(descriptor.parent_presenter_session_id)) return scheduled.derive(descriptor);
      const { metadata, key, generation } = functionToolParent();
      const exact = parseToolPresenterDescriptor(
        descriptor, metadata, generation, descriptor.job_id,
      );
      const derived = await deriveToolPresenterKey(exact, key);
      if (functionToolParent().key !== key) {
        throw new Error("Function-tool presenter authority unavailable.");
      }
      return derived;
    },
  }, functionToolGrants, scheduled);
  const agentic = createAgenticHostOperations(routeClient, {
    async prepareTurnPresentation(sessionId, turnId, signal) { await scheduled.claim(sessionId, turnId, signal); },
    currentMetadata(turnId) {
      if (turnId && scheduled.metadata(turnId)) return scheduled.metadata(turnId)!;
      const metadata = retainedPresenterMetadata;
      if (!isActive() || metadata === undefined) {
        throw new Error("Presenter authority unavailable.");
      }
      return metadata;
    },
    async sign(
      unsigned: UnsignedWebShellPresenterProof,
    ): Promise<WebShellPresenterProof> {
      if (["run_plan", "computer_operation"].includes(unsigned.target_kind) && scheduled.hasPresenter(unsigned.presenter_session_id)) return scheduled.sign(unsigned);
      const metadata = retainedPresenterMetadata;
      const key = retainedPresenterKey;
      if (
        !isActive() ||
        metadata === undefined ||
        key === undefined ||
        !["computer_operation", "run_plan"].includes(unsigned.target_kind) ||
        unsigned.presenter_session_id !== metadata.presenterSessionId ||
        unsigned.actor_id !== metadata.actorId ||
        unsigned.authority_scope !== metadata.authorityScope ||
        unsigned.shell_origin !== metadata.shellOrigin
      ) {
        throw new Error("Presenter authority unavailable.");
      }
      const proof = await signWebShellPresenterProof(unsigned, key);
      if (!isActive() || retainedPresenterKey !== key || retainedPresenterMetadata !== metadata) {
        throw new Error("Presenter authority unavailable.");
      }
      return proof;
    },
  }, functionTools);
  clearAgenticAttempts = agentic.clear;
  invalidateCatalogReads = agentic.invalidateCatalogs;
  const domainRecordAuthorities = createDomainRecordAuthorityOperations(
    routeClient,
  );
  const domainRecords = createDomainRecordOperations(routeClient);
  const browserBindings =
    options.browserBindingOperations ?? unavailableBrowserBindingOperations();
  const commands: TrustedCommandOperations = Object.freeze({
    managedContexts: createManagedContextOperations(routeClient),
    managedConversations: createManagedConversationOperations(routeClient),
    managedQueue: createManagedQueueOperations(routeClient),
    coreStorage: createCoreStorageOperations(routeClient),
    nativeStats: createNativeStatsOperations(routeClient),
    agentDebugger: createAgentDebuggerOperations(routeClient, () => {
      if (!isActive() || !retainedPresenterMetadata) throw new Error("Presenter authority unavailable.");
      return retainedPresenterMetadata.presenterSessionId;
    }),
    ...createCapabilityInvocationOperations(routeClient),
    ...createPermissionPromptabilityOperations(routeClient),
    ...createPermissionRecoveryOperations(routeClient),
    ...createPluginLifecycleOperations(routeClient),
    ...createPluginInventoryOperations(routeClient),
    ...createPluginRegistryOperations(routeClient),
    ...createPluginSettingsOperations(routeClient),
    ...createOnboardingOperations(routeClient),
    async listSequentialCompositionPresets(readOptions = {}) {
      if (!isActive()) throw new Error("Command authority unavailable.");
      return agentic.listSequentialCompositionPresets(readOptions);
    },
    ...createRunControlsOperations(routeClient, () => {
      const metadata = retainedPresenterMetadata;
      if (!isActive() || metadata === undefined) throw new Error("Presenter authority unavailable.");
      return metadata;
    }),
    ...createMemoryManagerOperations(routeClient),
    ...createMemoryRebuildOperations(routeClient),
    ...createDefaultConnectionCredentialOperations(routeClient),
    ...createConnectionOperations(routeClient),
    ...createOAuthConnectionOperations(routeClient, {
      current: functionToolParent,
      async sign(review, decision) {
        const parent = functionToolParent();
        const proof = await signOAuthPresenterProof(review, decision, parent);
        if (functionToolParent().key !== parent.key) throw new Error("OAuth presenter unavailable.");
        return proof;
      },
    }),
    ...createRemoteToolOperations(routeClient, {
      async sign(review) {
        const parent = functionToolParent();
        const proof = await signStaticMcpRecipientProof(review, parent);
        if (functionToolParent().key !== parent.key) throw new Error("MCP recipient presenter unavailable.");
        return proof;
      },
    }),
    ...createFunctionToolProfileOperations(routeClient),
    updateSetup: createUpdateSetupOperations(routeClient, () => functionToolParent().metadata),
    scheduler: createSchedulerOperations(routeClient, () => functionToolParent().metadata),
    routingProfiles: createRoutingProfileOperations(routeClient, () => functionToolParent().metadata),
    ...functionToolGrants,
    ...domainRecordAuthorities,
    ...createRelevanceAuthorizationOperations(routeClient),
    ...createRelevanceIndexOperations(routeClient),
    ...createFeedbackOperations(routeClient),
    ...createOperationalFailureOperations(routeClient),
    ...createNotificationOperations(routeClient),
    ...domainRecords,
    ...createSpatialSemanticRecordOperations(routeClient),
    ...createRelevanceSemanticRecordOperations(
      routeClient,
      domainRecords,
      domainRecordAuthorities,
    ),
    ...createPluginViewOperations(routeClient),
    ...createChannelSetupOperations(routeClient, () => {
      if (!isActive() || !retainedPresenterMetadata) throw new Error("Channel setup authority unavailable.");
      return retainedPresenterMetadata.presenterSessionId;
    }, functionToolGrants),
    ...agentic.operations,
    ...browserBindings,
    async revokeBrowserBinding(
      targetBindingId: string,
      reason: BrowserBindingRevocationReason,
    ) {
      const currentBindingId = await browserBindings.currentBrowserBindingId();
      const result = await browserBindings.revokeBrowserBinding(
        targetBindingId,
        reason,
      );
      if (targetBindingId === currentBindingId) {
        invalidate();
      }
      return result;
    },
  });

  scheduleExpiry();

  return Object.freeze({
    commands,
    preferenceScope,
    runtimeGenerationId: options.runtimeGenerationId,
    supervisorLifetimeId: options.supervisorLifetimeId,
    requestRuntimeRestart: createRuntimeRestartRequest(routeClient, options.runtimeGenerationId),
    isActive,
    invalidate,
    subscribeInvalidation,
  });
}

function unavailableBrowserBindingOperations(): BrowserBindingOperations {
  const unavailable = async (): Promise<never> => {
    throw new Error("Browser-binding authority unavailable.");
  };
  return Object.freeze({
    currentBrowserBindingId: async () => undefined,
    pairBrowserProfile: unavailable,
    listBrowserBindings: unavailable,
    revokeBrowserBinding: unavailable,
  });
}
