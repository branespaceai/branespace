import { webcrypto } from "node:crypto";
import { afterEach, beforeEach, describe, expect, test, vi } from "vitest";

import {
  redeemShellAuthorityHandoff,
  redeemWebShellPresenterHandoff,
} from "../bridge/shellAuthorityClient";
import { ApiClientError } from "../bridge/apiClient";
import { bootstrapShellSession } from "./trustedShellBootstrap";
import type { CapturedLaunchFragment } from "./launchFragment";
import {
  reattachmentRecordFromMaterial,
  type TrustedShellReattachmentRecord,
  type TrustedShellReattachmentStore,
} from "./trustedShellReattachment";

const COMMAND_HANDOFF = "A".repeat(43);
const PRESENTER_HANDOFF = "AAECAwQFBgcICQoLDA0ODxAREhMUFRYXGBkaGxwdHh8";
const PRESENTER_KEY = "Hx4dHBsaGRgXFhUUExIREA8ODQwLCgkIBwYFBAMCAQA";
const REATTACHMENT_KEY = "ERERERERERERERERERERERERERERERERERERERERERE";
const REPLACEMENT_REATTACHMENT_KEY =
  "IiIiIiIiIiIiIiIiIiIiIiIiIiIiIiIiIiIiIiIiIiI";
const SHELL_ORIGIN = "http://127.0.0.1:5173";
const AUTHORITY_TOKEN = "opaque.token:with=punctuation";

let originalCrypto: Crypto;

describe("trusted Web Shell bootstrap", () => {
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

  test("redeems command then presenter and exposes only typed operations", async () => {
    const reattachment = memoryReattachmentStore();
    const fetchImpl = vi.fn<typeof fetch>(async (input, init) => {
      const path = String(input);
      if (path.endsWith("/api/v1/shell/authority-handoff")) {
        expect(new Headers(init?.headers).has("Authorization")).toBe(false);
        expect(JSON.parse(String(init?.body))).toEqual({
          handoff_code: COMMAND_HANDOFF,
        });
        return jsonResponse(commandResponse(), 200);
      }
      if (path.endsWith("/api/v1/shell/presenter-sessions")) {
        expect(new Headers(init?.headers).get("Authorization")).toBe(
          `Bearer ${AUTHORITY_TOKEN}`,
        );
        expect(new Headers(init?.headers).has("Origin")).toBe(false);
        expect(JSON.parse(String(init?.body))).toEqual({
          schema_id: "agent.run.web_shell_presenter_bootstrap.v1",
          schema_version: 1,
          handoff_code: PRESENTER_HANDOFF,
        });
        return jsonResponse(presenterResponse(), 201);
      }
      if (path.endsWith("/api/v1/shell/session-reattachments")) {
        expect(new Headers(init?.headers).get("Authorization")).toBe(
          `Bearer ${AUTHORITY_TOKEN}`,
        );
        expect(JSON.parse(String(init?.body))).toEqual({
          schema_id: "shell.session_reattachment_registration.v1",
          schema_version: 1,
          presenter_session_id: "2aaaaaaa-0000-0000-8000-000000000002",
        });
        return jsonResponse(reattachmentMaterialResponse(), 201);
      }
      return new Response(null, { status: 401 });
    });

    const result = await bootstrapShellSession(capturedLaunch(), {
      fetchImpl,
      shellOrigin: SHELL_ORIGIN,
      reattachmentStore: reattachment.store,
    });

    expect(fetchImpl).toHaveBeenCalledTimes(3);
    expect(reattachment.current()?.reattachmentId).toBe(
      "30000000-0000-4000-8000-000000000003",
    );
    expect(reattachment.current()?.reattachmentKey.extractable).toBe(false);
    expect(result.state).toBe("redeemed");
    if (result.state !== "redeemed") {
      throw new Error("expected redeemed session");
    }
    expect(result.session.isActive()).toBe(true);
    expect(Object.keys(result.session).sort()).toEqual([
      "commands",
      "invalidate",
      "isActive",
      "subscribeInvalidation",
    ]);
    expect(Object.keys(result.session.commands).sort()).toEqual([
      "activatePlugin",
      "addPluginRegistry",
      "applyOnboarding",
      "bindAgenticView",
      "clearDefaultCompositionPreset",
      "clearDefaultEmbeddingTargetPreset",
      "clearDefaultSequentialCompositionPreset",
      "configureDefaultConnectionCredential",
      "createCompositionPreset",
      "createConnection",
      "createDomainRecord",
      "createEmbeddingTargetPreset",
      "createSequentialCompositionPreset",
      "deleteCompositionPreset",
      "deleteConnection",
      "deleteEmbeddingTargetPreset",
      "deletePluginRegistry",
      "deleteSequentialCompositionPreset",
      "disableConnection",
      "disablePlugin",
      "enablePlugin",
      "fetchPermissionPromptability",
      "forgetMemoryItem",
      "inspectDefaultConnectionCredential",
      "inspectDomainRecordAuthority",
      "inspectOnboarding",
      "inspectPluginRegistry",
      "installPlugin",
      "invokeSystemProviderProbe",
      "listCompositionPresets",
      "listConnections",
      "listDomainRecordAuthorities",
      "listDomainRecordTypes",
      "listEmbeddingTargetPresets",
      "listPluginRegistries",
      "listPluginRegistryCatalog",
      "listPluginSettings",
      "listPluginViewTypes",
      "listSequentialCompositionOptions",
      "listSequentialCompositionPresets",
      "onboardConnection",
      "preflightSystemProviderProbe",
      "prepareProvider",
      "probePluginRegistry",
      "queryDomainRecords",
      "queryMemoryItems",
      "queryPagedSpatialSemanticRecordNeighborhood",
      "querySpatialSemanticRecordNeighborhood",
      "readDomainRecord",
      "readPluginViewAsset",
      "recoverPermissionGate",
      "replaceCompositionPreset",
      "replaceDomainRecord",
      "replaceEmbeddingTargetPreset",
      "replacePluginSettings",
      "replaceSequentialCompositionPreset",
      "selectExternalDomainRecordAuthority",
      "selectLocalDomainRecordAuthority",
      "sessionWorkspace",
      "setDefaultCompositionPreset",
      "setDefaultConnection",
      "setDefaultEmbeddingTargetPreset",
      "setDefaultSequentialCompositionPreset",
      "tombstoneDomainRecord",
      "updateConnection",
      "updatePluginRegistry",
    ]);

    const invalidated = vi.fn();
    result.session.subscribeInvalidation(invalidated);
    await expect(
      result.session.commands.fetchPermissionPromptability(),
    ).rejects.toBeInstanceOf(ApiClientError);
    expect(result.session.isActive()).toBe(false);
    expect(invalidated).toHaveBeenCalledOnce();
  });

  test("reattaches a bare reload with a one-use proof and rotates browser custody", async () => {
    const reattachment = memoryReattachmentStore();
    await reattachment.store.replace(
      await reattachmentRecordFromMaterial(parsedReattachmentMaterial()),
    );
    const fetchImpl = vi.fn<typeof fetch>(async (input, init) => {
      expect(String(input)).toMatch(/\/api\/v1\/shell\/session-reattachments\/proofs$/);
      const headers = new Headers(init?.headers);
      expect(headers.has("Authorization")).toBe(false);
      const proof = JSON.parse(String(init?.body)) as Record<string, unknown>;
      expect(proof).toMatchObject({
        schema_id: "shell.session_reattachment_proof.v1",
        schema_version: 1,
        reattachment_id: "30000000-0000-4000-8000-000000000003",
        shell_origin: SHELL_ORIGIN,
      });
      expect(proof.nonce).toMatch(/^[A-Za-z0-9_-]{43}$/);
      expect(proof.mac).toMatch(/^hmac-sha256:[0-9a-f]{64}$/);
      return jsonResponse(reattachmentResultResponse(), 200);
    });

    const result = await bootstrapShellSession(
      { state: "absent" },
      {
        fetchImpl,
        shellOrigin: SHELL_ORIGIN,
        reattachmentStore: reattachment.store,
      },
    );

    expect(result.state).toBe("redeemed");
    expect(fetchImpl).toHaveBeenCalledOnce();
    expect(reattachment.current()?.reattachmentId).toBe(
      "40000000-0000-4000-8000-000000000004",
    );
    expect(reattachment.current()?.reattachmentKey.extractable).toBe(false);
  });

  test("fails closed without retry when either response is not exact", async () => {
    const commandWrongStatus = vi.fn<typeof fetch>(async () =>
      jsonResponse(commandResponse(), 201),
    );
    await expect(
      bootstrapShellSession(capturedLaunch(), {
        fetchImpl: commandWrongStatus,
        shellOrigin: SHELL_ORIGIN,
      }),
    ).resolves.toEqual({ state: "failed" });
    expect(commandWrongStatus).toHaveBeenCalledOnce();

    const presenterWrongStatus = vi.fn<typeof fetch>(async (_input, _init) => {
      if (presenterWrongStatus.mock.calls.length === 1) {
        return jsonResponse(commandResponse(), 200);
      }
      return jsonResponse(presenterResponse(), 200);
    });
    await expect(
      bootstrapShellSession(capturedLaunch(), {
        fetchImpl: presenterWrongStatus,
        shellOrigin: SHELL_ORIGIN,
      }),
    ).resolves.toEqual({ state: "failed" });
    expect(presenterWrongStatus).toHaveBeenCalledTimes(2);
  });

  test("checks no-store before parsing a sensitive success body", async () => {
    const parseSensitiveBody = vi.fn(async () => commandResponse());
    const fetchImpl = vi.fn<typeof fetch>(async () => {
      return {
        status: 200,
        headers: new Headers(),
        json: parseSensitiveBody,
      } as unknown as Response;
    });

    await expect(
      redeemShellAuthorityHandoff(COMMAND_HANDOFF, { fetchImpl }),
    ).rejects.toThrow("cacheable");
    expect(parseSensitiveBody).not.toHaveBeenCalled();
  });

  test("accepts opaque bearer punctuation and rejects invalid presenter scope", async () => {
    await expect(
      redeemShellAuthorityHandoff(COMMAND_HANDOFF, {
        fetchImpl: vi.fn<typeof fetch>(async () =>
          jsonResponse(commandResponse(), 200),
        ),
      }),
    ).resolves.toEqual({
      authorizationScheme: "Bearer",
      authorityToken: AUTHORITY_TOKEN,
    });

    await expect(
      redeemWebShellPresenterHandoff(
        PRESENTER_HANDOFF,
        AUTHORITY_TOKEN,
        SHELL_ORIGIN,
        {
          fetchImpl: vi.fn<typeof fetch>(async () =>
            jsonResponse(
              { ...presenterResponse(), authority_scope: "bad\ud800" },
              201,
            ),
          ),
        },
      ),
    ).rejects.toThrow("invalid");
  });
});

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
