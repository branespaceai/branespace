import { webcrypto } from "node:crypto";

import { afterEach, beforeEach, vi } from "vitest";

import type { CapturedLaunchFragment } from "./launchFragment";

import { type TrustedShellReattachmentRecord, type TrustedShellReattachmentStore } from "./trustedShellReattachment";

import type {
  ActiveBrowserBindingRecord,
  BrowserBindingRecord,
  BrowserBindingStore,
  ManagedRuntimeHoldRecord,
  ManagedRuntimeRecoveryNoticeRecord,
  PendingBrowserBindingRecord,
} from "../browserBindings/browserBindingStore";

import type { ManagedRuntimeVerificationSubject } from "../bridge/governance/authority/managedRuntimeVerification";

import { createPendingBrowserBinding } from "../browserBindings/browserBindingStore";

const COMMAND_HANDOFF = "A".repeat(43);

const PRESENTER_HANDOFF = "AAECAwQFBgcICQoLDA0ODxAREhMUFRYXGBkaGxwdHh8";

const PRESENTER_KEY = "Hx4dHBsaGRgXFhUUExIREA8ODQwLCgkIBwYFBAMCAQA";

const REATTACHMENT_KEY = "ERERERERERERERERERERERERERERERERERERERERERE";

const REPLACEMENT_REATTACHMENT_KEY =
  "IiIiIiIiIiIiIiIiIiIiIiIiIiIiIiIiIiIiIiIiIiI";

const SHELL_ORIGIN = "http://127.0.0.1:5173";

const AUTHORITY_TOKEN = "opaque.token:with=punctuation";

const SUPERVISOR_LIFETIME_A = "b0000000-0000-4000-8000-00000000000b";

const SUPERVISOR_LIFETIME_B = "c0000000-0000-4000-8000-00000000000c";

const RUNTIME_GENERATION_A = "90000000-0000-4000-8000-000000000009";

const RUNTIME_GENERATION_B = "d0000000-0000-4000-8000-00000000000d";

const MANAGED_HOLD_ID = "e0000000-0000-4000-8000-00000000000e";

const RECOVERY_NOTICE_ID = "a0000000-0000-4000-8000-00000000000a";

let originalCrypto: Crypto;

function capturedLaunch(): CapturedLaunchFragment {
  let consumed = false;
  return {
    state: "captured",
    consume() {
      if (consumed) {
        return undefined;
      }
      consumed = true;
      return {
        commandHandoff: COMMAND_HANDOFF,
        presenterHandoff: PRESENTER_HANDOFF,
      };
    },
  };
}

function commandResponse() {
  return {
    authorization_scheme: "Bearer",
    authority_token: AUTHORITY_TOKEN,
  };
}

function presenterResponse() {
  return {
    schema_id: "agent.run.web_shell_presenter_session.v1",
    schema_version: 1,
    presenter_session_id: "2aaaaaaa-0000-0000-8000-000000000002",
    presenter_session_key: PRESENTER_KEY,
    shell_origin: SHELL_ORIGIN,
    actor_id: "local.node.operator",
    authority_scope: "app_home:/tmp/brane-home",
    issued_at: "2026-08-02T10:00:00Z",
    expires_at: "2026-08-02T18:00:00Z",
  };
}

function replacementPresenterResponse() {
  return {
    ...presenterResponse(),
    presenter_session_id: "5aaaaaaa-0000-4000-8000-000000000005",
    presenter_session_key: "MzMzMzMzMzMzMzMzMzMzMzMzMzMzMzMzMzMzMzMzMzM",
  };
}

function reattachmentMaterialResponse() {
  return {
    schema_id: "shell.session_reattachment.v1" as const,
    schema_version: 1 as const,
    reattachment_id: "30000000-0000-4000-8000-000000000003",
    reattachment_key: REATTACHMENT_KEY,
    shell_origin: SHELL_ORIGIN,
    issued_at: "2026-08-02T10:00:00Z",
    expires_at: "2026-08-02T18:00:00Z",
  };
}

function parsedReattachmentMaterial() {
  return {
    schemaId: "shell.session_reattachment.v1" as const,
    schemaVersion: 1 as const,
    reattachmentId: "30000000-0000-4000-8000-000000000003",
    reattachmentKey: REATTACHMENT_KEY,
    shellOrigin: SHELL_ORIGIN,
    issuedAt: "2026-08-02T10:00:00Z",
    expiresAt: "2026-08-02T18:00:00Z",
  };
}

function reattachmentResultResponse() {
  return {
    schema_id: "shell.session_reattachment_result.v1",
    schema_version: 1,
    authorization_scheme: "Bearer",
    authority_token: AUTHORITY_TOKEN,
    presenter_session: replacementPresenterResponse(),
    reattachment: {
      ...reattachmentMaterialResponse(),
      reattachment_id: "40000000-0000-4000-8000-000000000004",
      reattachment_key: REPLACEMENT_REATTACHMENT_KEY,
    },
  };
}

function browserChallengeResponse(
  operation: "registration" | "renewal",
  bindingId: string,
  requestId: string,
) {
  return {
    schema: `shell.browser_binding.${operation}_challenge_result.v2`,
    version: 2,
    challenge_id:
      operation === "registration"
        ? "60000000-0000-4000-8000-000000000006"
        : "70000000-0000-4000-8000-000000000007",
    binding_id: bindingId,
    [`${operation}_request_id`]: requestId,
    signing_input_base64url: "AQIDBA",
    issued_at: "2026-08-02T10:00:00.000000Z",
    expires_at: "2026-08-02T10:00:30.000000Z",
  };
}

function browserRegistrationResponse(
  bindingId: string,
  registrationRequestId: string,
) {
  return {
    schema: "shell.browser_binding.registration_result.v2",
    version: 2,
    state: "active",
    binding_id: bindingId,
    registration_request_id: registrationRequestId,
    installation_id: "80000000-0000-4000-8000-000000000008",
    shell_origin: SHELL_ORIGIN,
    credential_schema: "shell.browser_binding_credential.ecdsa_p256.v2",
    registered_at: "2026-08-02T10:00:00.000000Z",
  };
}

function browserRenewalResponse(
  bindingId: string,
  pageInstanceId: string,
  runtimeGenerationId = RUNTIME_GENERATION_A,
  supervisorLifetimeId = SUPERVISOR_LIFETIME_A,
  installationId = "80000000-0000-4000-8000-000000000008",
) {
  return {
    schema: "shell.browser_binding.renewal_result.v2",
    version: 2,
    binding_id: bindingId,
    installation_id: installationId,
    shell_origin: SHELL_ORIGIN,
    authority_generation: {
      schema: "shell.browser_authority_generation.v2",
      generation_id: runtimeGenerationId,
      supervisor_lifetime_id: supervisorLifetimeId,
      authorization_scheme: "Bearer",
      authority_token: AUTHORITY_TOKEN,
      presenter_session: {
        schema: "agent.run.web_shell_presenter_session.v2",
        presenter_session_id: "a0000000-0000-4000-8000-00000000000a",
        presenter_session_key: `hmac-sha256:${"33".repeat(32)}`,
        binding_id: bindingId,
        page_instance_id: pageInstanceId,
        shell_origin: SHELL_ORIGIN,
        actor_id: "local.node.operator",
        authority_scope: "app_home:/tmp/brane-home",
        issued_at: "2026-08-02T10:00:00.000000Z",
        expires_at: "2026-08-02T18:00:00.000000Z",
      },
    },
  };
}

async function activeBrowserBinding(): Promise<ActiveBrowserBindingRecord> {
  const pending = await createPendingBrowserBinding(SHELL_ORIGIN);
  return Object.freeze({
    ...pending,
    state: "active",
    installationId: "80000000-0000-4000-8000-000000000008",
    activatedAt: "2026-08-02T10:00:00.000Z",
  });
}

function renewalOnlyFetch(
  bindingId: string,
  runtimeGenerationId: string,
  supervisorLifetimeId: string,
  inventoryPluginId = "ai.branespace.example",
  installationId = "80000000-0000-4000-8000-000000000008",
  inventoryOptions: {
    readonly runtimeState?: "loaded" | "skipped_no_runtime_entrypoint" | "skipped_not_activated";
    readonly artifactRevision?: string | null;
  } = {},
) {
  let pageInstanceId = "";
  return vi.fn<typeof fetch>(async (input, init) => {
    const path = String(input);
    if (path.endsWith("/renewal-challenges")) {
      const request = JSON.parse(String(init?.body)) as Record<string, string>;
      pageInstanceId = request.page_instance_id;
      return jsonResponse(
        browserChallengeResponse(
          "renewal",
          bindingId,
          request.renewal_request_id,
        ),
        201,
      );
    }
    if (path.endsWith("/renewals")) {
      return jsonResponse(
        browserRenewalResponse(
          bindingId,
          pageInstanceId,
          runtimeGenerationId,
          supervisorLifetimeId,
          installationId,
        ),
        201,
      );
    }
    const inventory = managedRuntimeInventoryDocuments(
      runtimeGenerationId,
      inventoryPluginId,
      inventoryOptions,
    );
    const document = inventory[new URL(path, SHELL_ORIGIN).pathname];
    if (document !== undefined) return jsonResponse(document, 200);
    throw new Error(`Unexpected browser renewal request: ${path}`);
  });
}

function managedRuntimeSubject(): ManagedRuntimeVerificationSubject {
  return {
    operation: "activate",
    pluginId: "ai.branespace.example",
    sourceDiscovered: true,
    sourceVersion: "1.0.0",
    sourceManifestDigest: `sha256:${"a".repeat(64)}`,
    installed: true,
    lifecycleVersion: "1.0.0",
    lifecycleState: "enabled",
    enabled: true,
    activated: false,
  };
}

function managedRuntimeInventoryDocuments(
  runtimeGenerationId: string,
  pluginId: string,
  options: {
    readonly runtimeState?: "loaded" | "skipped_no_runtime_entrypoint" | "skipped_not_activated";
    readonly artifactRevision?: string | null;
  } = {},
): Record<string, unknown> {
  const manifestDigest = `sha256:${"a".repeat(64)}`;
  const runtimeState = options.runtimeState ?? "loaded";
  const activated = runtimeState !== "skipped_not_activated";
  const artifactRevision =
    options.artifactRevision === undefined
      ? `sha256:${"b".repeat(64)}`
      : options.artifactRevision;
  return {
    "/api/v1/plugins": {
      app_home: "/app",
      source_roots: ["/plugins"],
      source_discovered_count: 1,
      source_error_count: 0,
      source_conflict_count: 0,
      source_errors: [],
      source_conflicts: [],
      lifecycle_record_count: 1,
      lifecycle_error: null,
      activation_error: null,
      entries: [
        {
          plugin_id: pluginId,
          name: "Example",
          version: "1.0.0",
          source_discovered: true,
          manifest_path: "/plugins/example/plugin.json",
          source_version: "1.0.0",
          source_manifest_digest: manifestDigest,
          installed: true,
          lifecycle_version: "1.0.0",
          lifecycle_state: "enabled",
          enabled: true,
          activated,
          runtime_loaded: runtimeState === "loaded",
          runtime_reconciliation_required: false,
        },
      ],
    },
    "/api/v1/plugins/preflight": {
      app_home: "/app",
      source_roots: ["/plugins"],
      source_discovered_count: 1,
      source_error_count: 0,
      source_conflict_count: 0,
      source_errors: [],
      source_conflicts: [],
      lifecycle_record_count: 1,
      lifecycle_error: null,
      eligible_count: 1,
      blocked_count: 0,
      skipped_count: 0,
      entries: [
        {
          plugin_id: pluginId,
          name: "Example",
          lifecycle_state: "enabled",
          lifecycle_version: "1.0.0",
          preflight_state: "eligible",
          manifest_version: "1.0.0",
          manifest_path: "/plugins/example/plugin.json",
          blockers: [],
        },
      ],
    },
    "/api/v1/plugins/runtime": {
      runtime_generation_id: runtimeGenerationId,
      source_roots: ["/plugins"],
      source_error_count: 0,
      source_conflict_count: 0,
      lifecycle_error: null,
      activation_error: null,
      loaded_plugin_count: runtimeState === "loaded" ? 1 : 0,
      skipped_not_activated_count: activated ? 0 : 1,
      skipped_no_runtime_entrypoint_count:
        runtimeState === "skipped_no_runtime_entrypoint" ? 1 : 0,
      failed_import_count: 0,
      failed_entrypoint_count: 0,
      failed_provider_validation_count: 0,
      active_provider_count: 0,
      provider_handler_count: 0,
      provider_contract_sidecar_count: 0,
      provider_contract_sidecar_omitted_count: 0,
      activated_plugin_count: activated ? 1 : 0,
      activated_plugin_omitted_count: 0,
      app_lifecycle_hook_count: 0,
      started: true,
      app_lifecycle_ready_delivery: {
        signal_name: "app.lifecycle.ready",
        delivered_count: 0,
        skipped_count: 0,
        failed_count: 0,
        hook_results: [],
      },
      plugin_results: [
        {
          plugin_id: pluginId,
          state: runtimeState,
          detail:
            runtimeState === "loaded"
              ? "runtime loaded"
              : "no Python runtime entrypoint",
          provider_ids: [],
          provider_handler_ids: [],
        },
      ],
      active_providers: [],
      provider_contract_sidecars: [],
      activated_plugins: activated ? [
        {
          plugin_id: pluginId,
          manifest_digest: manifestDigest,
          runtime_artifact_revision: artifactRevision,
        },
      ] : [],
      app_lifecycle_hooks: [],
    },
  };
}

function browserErrorResponse(code: "not_found" | "binding_revoked"): Response {
  return jsonResponse(
    {
      schema: "shell.browser_binding.error.v2",
      version: 2,
      code,
      message: code === "not_found"
        ? "The browser binding was not found."
        : "The browser binding is unavailable.",
      retryable: false,
    },
    code === "not_found" ? 404 : 403,
  );
}

function memoryBrowserBindingStore() {
  let current: BrowserBindingRecord | undefined;
  let managedRuntimeState:
    | ManagedRuntimeHoldRecord
    | ManagedRuntimeRecoveryNoticeRecord
    | undefined;
  const isRecoveryNotice = (
    state: ManagedRuntimeHoldRecord | ManagedRuntimeRecoveryNoticeRecord,
  ): state is ManagedRuntimeRecoveryNoticeRecord =>
    "recoverySupervisorLifetimeId" in state;
  const requireActive = (
    binding: ActiveBrowserBindingRecord,
  ): ActiveBrowserBindingRecord => {
    if (
      current?.state !== "active" ||
      current.bindingId !== binding.bindingId ||
      current.installationId !== binding.installationId ||
      current.shellOrigin !== binding.shellOrigin
    ) {
      throw new Error("active binding changed");
    }
    return current;
  };
  const store: BrowserBindingStore = {
    async load(shellOrigin) {
      return current?.shellOrigin === shellOrigin ? current : undefined;
    },
    async claimPending(proposed) {
      current ??= proposed;
      return current;
    },
    async promote(pending, installationId) {
      if (
        current?.bindingId !== pending.bindingId ||
        current.registrationRequestId !== pending.registrationRequestId
      ) {
        throw new Error("pending binding changed");
      }
      const active: ActiveBrowserBindingRecord = {
        ...pending,
        state: "active",
        installationId,
        activatedAt: new Date().toISOString(),
      };
      current = active;
      return active;
    },
    async armManagedRuntimeHold(
      binding,
      supervisorLifetimeId,
      runtimeGenerationId,
      subject,
      preparationToken,
    ) {
      requireActive(binding);
      if (managedRuntimeState !== undefined) {
        throw new Error("managed runtime hold or recovery notice already armed");
      }
      managedRuntimeState = Object.freeze({
        ...(preparationToken ? { preparation: { monitorToken: preparationToken } } : {}),
        holdId: MANAGED_HOLD_ID,
        bindingId: binding.bindingId,
        installationId: binding.installationId,
        shellOrigin: binding.shellOrigin,
        supervisorLifetimeId,
        runtimeGenerationId,
        subject: Object.freeze({ ...subject }),
      });
      return MANAGED_HOLD_ID;
    },
    async retainPreparationReceipt(binding, holdId, supervisor, generation, receipt) {
      requireActive(binding);
      if (!managedRuntimeState || isRecoveryNotice(managedRuntimeState) || managedRuntimeState.holdId !== holdId ||
        managedRuntimeState.supervisorLifetimeId !== supervisor || managedRuntimeState.runtimeGenerationId !== generation ||
        managedRuntimeState.preparation?.monitorToken !== receipt.monitorToken) throw new Error("managed runtime hold changed");
      managedRuntimeState = Object.freeze({ ...managedRuntimeState, preparation: receipt });
    },
    async loadPreparationHold(binding) {
      requireActive(binding);
      if (managedRuntimeState && !isRecoveryNotice(managedRuntimeState) && managedRuntimeState.preparation) return managedRuntimeState;
    },
    async clearManagedRuntimeHold(
      binding,
      holdId,
      supervisorLifetimeId,
      runtimeGenerationId,
    ) {
      requireActive(binding);
      if (managedRuntimeState === undefined) return;
      if (
        isRecoveryNotice(managedRuntimeState) ||
        managedRuntimeState.bindingId !== binding.bindingId ||
        managedRuntimeState.installationId !== binding.installationId ||
        managedRuntimeState.shellOrigin !== binding.shellOrigin ||
        managedRuntimeState.holdId !== holdId ||
        managedRuntimeState.supervisorLifetimeId !== supervisorLifetimeId ||
        managedRuntimeState.runtimeGenerationId !== runtimeGenerationId
      ) {
        throw new Error("managed runtime hold changed");
      }
      managedRuntimeState = undefined;
    },
    async inspectManagedRuntimeHold(
      binding,
      supervisorLifetimeId,
      runtimeGenerationId,
    ) {
      requireActive(binding);
      if (managedRuntimeState === undefined) return { state: "not_held" };
      if (managedRuntimeState.shellOrigin !== binding.shellOrigin) {
        throw new Error("managed runtime state changed");
      }
      if (isRecoveryNotice(managedRuntimeState)) {
        return {
          state: "full_restart_recovery_notice_pending",
          notice: managedRuntimeState,
        };
      }
      if (managedRuntimeState.supervisorLifetimeId !== supervisorLifetimeId) {
        return { state: "supervisor_restarted", hold: managedRuntimeState };
      }
      if (
        managedRuntimeState.bindingId !== binding.bindingId ||
        managedRuntimeState.installationId !== binding.installationId
      ) {
        return { state: "stale_binding_held", hold: managedRuntimeState };
      }
      if (managedRuntimeState.runtimeGenerationId === runtimeGenerationId) {
        return { state: "held_same_generation", hold: managedRuntimeState };
      }
      return { state: "verification_required", hold: managedRuntimeState };
    },
    async retireManagedRuntimeHoldAfterSupervisorRestart(
      binding,
      holdId,
      heldSupervisorLifetimeId,
      heldRuntimeGenerationId,
      currentSupervisorLifetimeId,
    ) {
      requireActive(binding);
      if (managedRuntimeState === undefined) {
        throw new Error("managed runtime hold unavailable");
      }
      if (isRecoveryNotice(managedRuntimeState)) {
        if (
          managedRuntimeState.shellOrigin !== binding.shellOrigin ||
          managedRuntimeState.holdId !== holdId ||
          managedRuntimeState.heldSupervisorLifetimeId !==
            heldSupervisorLifetimeId ||
          managedRuntimeState.heldRuntimeGenerationId !==
            heldRuntimeGenerationId ||
          managedRuntimeState.recoverySupervisorLifetimeId !==
            currentSupervisorLifetimeId
        ) {
          throw new Error("managed runtime recovery notice changed");
        }
        return managedRuntimeState;
      }
      if (
        managedRuntimeState.shellOrigin !== binding.shellOrigin ||
        managedRuntimeState.holdId !== holdId ||
        managedRuntimeState.supervisorLifetimeId !== heldSupervisorLifetimeId ||
        managedRuntimeState.runtimeGenerationId !== heldRuntimeGenerationId ||
        heldSupervisorLifetimeId === currentSupervisorLifetimeId
      ) {
        throw new Error("managed runtime hold changed");
      }
      managedRuntimeState = Object.freeze({
        noticeId: RECOVERY_NOTICE_ID,
        bindingId: managedRuntimeState.bindingId,
        installationId: managedRuntimeState.installationId,
        shellOrigin: managedRuntimeState.shellOrigin,
        holdId: managedRuntimeState.holdId,
        heldSupervisorLifetimeId: managedRuntimeState.supervisorLifetimeId,
        heldRuntimeGenerationId: managedRuntimeState.runtimeGenerationId,
        recoverySupervisorLifetimeId: currentSupervisorLifetimeId,
      });
      return managedRuntimeState;
    },
    async acknowledgeFullRestartRecoveryNotice(
      binding,
      holdId,
      noticeId,
      recoverySupervisorLifetimeId,
    ) {
      requireActive(binding);
      if (managedRuntimeState === undefined) return;
      if (
        !isRecoveryNotice(managedRuntimeState) ||
        managedRuntimeState.shellOrigin !== binding.shellOrigin ||
        managedRuntimeState.holdId !== holdId ||
        managedRuntimeState.noticeId !== noticeId ||
        managedRuntimeState.recoverySupervisorLifetimeId !==
          recoverySupervisorLifetimeId
      ) {
        throw new Error("managed runtime recovery notice changed");
      }
      managedRuntimeState = undefined;
    },
    async clearIfMatches(bindingId) {
      if (current?.bindingId === bindingId) current = undefined;
    },
  };
  return {
    store,
    current: () => current,
    managedRuntimeHold: () =>
      managedRuntimeState === undefined || isRecoveryNotice(managedRuntimeState)
        ? undefined
        : managedRuntimeState,
    recoveryNotice: () =>
      managedRuntimeState !== undefined && isRecoveryNotice(managedRuntimeState)
        ? managedRuntimeState
        : undefined,
    set(record: PendingBrowserBindingRecord | ActiveBrowserBindingRecord) {
      current = record;
    },
  };
}

function memoryReattachmentStore(): {
  readonly store: TrustedShellReattachmentStore;
  readonly current: () => TrustedShellReattachmentRecord | undefined;
} {
  let current: TrustedShellReattachmentRecord | undefined;
  return {
    store: {
      async load(shellOrigin) {
        return current?.shellOrigin === shellOrigin ? current : undefined;
      },
      async replace(record) {
        current = record;
      },
      async clearIfMatches(reattachmentId) {
        if (current?.reattachmentId === reattachmentId) {
          current = undefined;
        }
      },
    },
    current: () => current,
  };
}

function jsonResponse(payload: unknown, status: number): Response {
  return new Response(JSON.stringify(payload), {
    status,
    headers: {
      "Cache-Control": "private, no-store",
      "Content-Type": "application/json",
    },
  });
}

export function setupTrustedShellBootstrapFixtures(): void {
  beforeEach(() => {
    vi.useFakeTimers();
    vi.setSystemTime(new Date("2026-08-02T10:00:00Z"));
    originalCrypto = globalThis.crypto;
    Object.defineProperty(globalThis, "crypto", {
      configurable: true,
      value: webcrypto,
    });
    window.history.replaceState({}, "", "/");
  });

  afterEach(() => {
    Object.defineProperty(globalThis, "crypto", {
      configurable: true,
      value: originalCrypto,
    });
    vi.useRealTimers();
    vi.restoreAllMocks();
  });
}

export {
  activeBrowserBinding,
  AUTHORITY_TOKEN,
  browserChallengeResponse,
  browserErrorResponse,
  browserRegistrationResponse,
  browserRenewalResponse,
  capturedLaunch,
  COMMAND_HANDOFF,
  commandResponse,
  jsonResponse,
  MANAGED_HOLD_ID,
  managedRuntimeInventoryDocuments,
  managedRuntimeSubject,
  memoryBrowserBindingStore,
  memoryReattachmentStore,
  originalCrypto,
  parsedReattachmentMaterial,
  PRESENTER_HANDOFF,
  PRESENTER_KEY,
  presenterResponse,
  REATTACHMENT_KEY,
  reattachmentMaterialResponse,
  reattachmentResultResponse,
  RECOVERY_NOTICE_ID,
  renewalOnlyFetch,
  REPLACEMENT_REATTACHMENT_KEY,
  replacementPresenterResponse,
  RUNTIME_GENERATION_A,
  RUNTIME_GENERATION_B,
  SHELL_ORIGIN,
  SUPERVISOR_LIFETIME_A,
  SUPERVISOR_LIFETIME_B,
};
