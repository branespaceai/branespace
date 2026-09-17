import {
  ApiClientError,
  deleteJson,
  fetchBinary,
  fetchJson,
  fetchTextEventStream,
  patchJson,
  postBinaryJson,
  postJson,
  postJsonWithoutBody,
  putJson,
} from "./apiClient";
import {
  createCapabilityInvocationOperations,
  type CapabilityInvocationOperations,
} from "./capabilityInvocationClient";
import {
  createPermissionPromptabilityOperations,
  type PermissionPromptabilityOperations,
} from "./permissionPromptabilityClient";
import {
  createPermissionRecoveryOperations,
  type PermissionRecoveryOperations,
} from "./permissionRecoveryClient";
import {
  createPluginSettingsOperations,
} from "./pluginSettingsClient";
import { createPluginLifecycleOperations } from "./pluginLifecycleClient";
import { createPluginRegistryOperations } from "./pluginRegistryClient";
import { createOnboardingOperations } from "./onboardingClient";
import { createAgenticHostOperations } from "./agenticClient";
import { createAgenticRunDefaultsOperations } from "./agenticRunDefaultsClient";
import type { AgenticRunDefaultsOperations } from "../contracts/agenticRunDefaults";
import type { MemoryRebuildOperations } from "../contracts/memoryRebuild";
import { createMemoryRebuildOperations } from "./memoryRebuildClient";
import { createMemoryManagerOperations } from "./memoryManagerClient";
import { createDomainRecordOperations } from "./domainRecordClient";
import { createSpatialSemanticRecordOperations } from "./spatialSemanticRecordClient";
import { createRelevanceSemanticRecordOperations } from "./relevanceSemanticRecordClient";
import { createPluginViewOperations } from "./pluginViewClient";
import { createDefaultConnectionCredentialOperations } from "./defaultConnectionCredentialClient";
import { createConnectionOperations } from "./connectionClient";
import { createOAuthConnectionOperations } from "./oauthConnectionClient";
import { signOAuthPresenterProof } from "../presenter/oauthPresenterProof";
import { createRemoteToolOperations } from "./remoteToolClient";
import { signStaticMcpRecipientProof } from "../presenter/staticMcpRecipientProof";
import { createFunctionToolProfileOperations } from "./functionToolClient";
import { createFunctionToolGrantOperations } from "./functionToolGrantClient";
import { createFunctionToolConversationHost } from "./functionToolRunClient";
import {
  deriveToolPresenterKey,
  parseToolPresenterDescriptor,
} from "../presenter/functionToolProof";
import { createDomainRecordAuthorityOperations } from "./domainRecordAuthorityClient";
import { createFeedbackOperations } from "./feedbackClient";
import type { FeedbackOperations } from "../contracts/feedback";
import { createRelevanceAuthorizationOperations } from "./relevanceAuthorizationClient";
import {
  signWebShellPresenterProof,
  type UnsignedWebShellPresenterProof,
  type WebShellPresenterProof,
} from "../presenter/presenterProof";
import type { AgenticHostOperations } from "../contracts/agentic";
import type { OnboardingOperations } from "../contracts/onboarding";
import type { MemoryManagerOperations } from "../contracts/memoryManager";
import type { DefaultConnectionCredentialOperations } from "../contracts/defaultConnectionCredential";
import type { ConnectionOperations } from "../contracts/connections";
import type { RemoteToolOperations } from "../contracts/remoteTools";
import type { FunctionToolProfileOperations } from "../contracts/functionTools";
import type { FunctionToolGrantOperations } from "../contracts/functionToolGrants";
import type { DomainRecordAuthorityOperations } from "../contracts/domainRecordAuthorities";
import type { RelevanceAuthorizationOperations } from "../contracts/relevanceAuthorizations";
import type { DomainRecordOperations } from "../contracts/domainRecords";
import type { SpatialSemanticRecordOperations } from "../contracts/spatial";
import type { PluginViewOperations } from "../contracts/pluginViews";
import type { PluginSettingsOperations } from "../contracts/pluginSettings";
import type { PluginLifecycleOperations } from "../contracts/pluginLifecycle";
import type { PluginRegistryOperations } from "../contracts/pluginRegistry";
import type { PluginInventoryOperations } from "../contracts/pluginSystem";
import { createPluginInventoryOperations } from "./pluginSystemClient";
import type {
  TrustedRouteBinaryPostOptions,
  TrustedRouteClient,
  TrustedRoutePostOptions,
  TrustedRouteRequestOptions,
  TrustedRouteStreamOptions,
} from "./trustedRouteClient";
import type { WebShellPresenterSessionMetadata } from "../contracts/shellAuthority";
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
    PluginRegistryOperations,
    OnboardingOperations,
    AgenticHostOperations,
    AgenticRunDefaultsOperations,
    DomainRecordOperations,
    SpatialSemanticRecordOperations,
    PluginViewOperations,
    MemoryManagerOperations,
    MemoryRebuildOperations,
    DefaultConnectionCredentialOperations,
    ConnectionOperations,
    RemoteToolOperations,
    FunctionToolProfileOperations,
    FunctionToolGrantOperations,
    DomainRecordAuthorityOperations,
    RelevanceAuthorizationOperations,
    FeedbackOperations,
    Partial<BrowserBindingOperations> {}

export interface TrustedShellSession {
  readonly commands: TrustedCommandOperations;
  readonly runtimeGenerationId: string | undefined;
  readonly supervisorLifetimeId: string | undefined;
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
  const presenterExpiresAt = Date.parse(presenterMetadata.expiresAt);
  if (!Number.isFinite(presenterExpiresAt)) {
    throw new Error("Web Shell presenter expiry is invalid.");
  }
  let retainedAuthorityToken: string | undefined = authorityToken;
  let retainedPresenterMetadata: WebShellPresenterSessionMetadata | undefined =
    presenterMetadata;
  let retainedPresenterKey: CryptoKey | undefined = presenterKey;
  let clearAgenticAttempts: () => void = () => undefined;
  let releaseBrowserBindingOperations =
    options.releaseBrowserBindingOperations ?? (() => undefined);
  let expiryTimer: number | undefined;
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
    clearAgenticAttempts();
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

  async function withAuthority<T>(operation: () => Promise<T>): Promise<T> {
    try {
      return await operation();
    } catch (error) {
      if (
        error instanceof ApiClientError &&
        (error.status === 401 ||
          error.status === 502 ||
          error.kind === "network")
      ) {
        invalidate();
      }
      throw error;
    }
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
      return withAuthority(() =>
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
      );
    },
    postBinary(path: string, requestOptions: TrustedRouteBinaryPostOptions) {
      return withAuthority(() =>
        postBinaryJson<unknown>(path, {
          apiBase: options.apiBase,
          fetchImpl: options.fetchImpl,
          signal: requestOptions.signal,
          headers: authorizedHeaders(requestOptions.headers),
          body: requestOptions.body,
          contentType: requestOptions.contentType,
          acceptedStatuses: requestOptions.acceptedStatuses,
          maxResponseBytes: requestOptions.maxResponseBytes,
        }),
      );
    },
    put(path: string, requestOptions: TrustedRoutePostOptions) {
      return withAuthority(() =>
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
      return withAuthority(() =>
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
      return withAuthority(() =>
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
      return withAuthority(() =>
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
  const functionTools = createFunctionToolConversationHost(routeClient, {
    current() {
      const { metadata, generation } = functionToolParent();
      return { metadata, generation };
    },
    async signInitial(unsigned) {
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
  }, functionToolGrants);
  const agentic = createAgenticHostOperations(routeClient, {
    currentMetadata() {
      const metadata = retainedPresenterMetadata;
      if (!isActive() || metadata === undefined) {
        throw new Error("Presenter authority unavailable.");
      }
      return metadata;
    },
    async sign(
      unsigned: UnsignedWebShellPresenterProof,
    ): Promise<WebShellPresenterProof> {
      const metadata = retainedPresenterMetadata;
      const key = retainedPresenterKey;
      if (
        !isActive() ||
        metadata === undefined ||
        key === undefined ||
        unsigned.target_kind !== "computer_operation" ||
        unsigned.presenter_session_id !== metadata.presenterSessionId ||
        unsigned.actor_id !== metadata.actorId ||
        unsigned.authority_scope !== metadata.authorityScope ||
        unsigned.shell_origin !== metadata.shellOrigin
      ) {
        throw new Error("Presenter authority unavailable.");
      }
      return signWebShellPresenterProof(unsigned, key);
    },
  }, functionTools);
  clearAgenticAttempts = agentic.clear;
  const domainRecordAuthorities = createDomainRecordAuthorityOperations(
    routeClient,
  );
  const domainRecords = createDomainRecordOperations(routeClient);
  const browserBindings =
    options.browserBindingOperations ?? unavailableBrowserBindingOperations();
  const commands: TrustedCommandOperations = Object.freeze({
    ...createCapabilityInvocationOperations(routeClient),
    ...createPermissionPromptabilityOperations(routeClient),
    ...createPermissionRecoveryOperations(routeClient),
    ...createPluginLifecycleOperations(routeClient),
    ...createPluginInventoryOperations(routeClient),
    ...createPluginRegistryOperations(routeClient),
    ...createPluginSettingsOperations(routeClient),
    ...createOnboardingOperations(routeClient),
    ...createAgenticRunDefaultsOperations(routeClient, () => {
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
    ...functionToolGrants,
    ...domainRecordAuthorities,
    ...createRelevanceAuthorizationOperations(routeClient),
    ...createFeedbackOperations(routeClient),
    ...domainRecords,
    ...createSpatialSemanticRecordOperations(routeClient),
    ...createRelevanceSemanticRecordOperations(
      routeClient,
      domainRecords,
      domainRecordAuthorities,
    ),
    ...createPluginViewOperations(routeClient),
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
    runtimeGenerationId: options.runtimeGenerationId,
    supervisorLifetimeId: options.supervisorLifetimeId,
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
