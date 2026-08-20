import { webcrypto } from "node:crypto";
import { afterEach, beforeEach, describe, expect, test, vi } from "vitest";

import {
  redeemShellAuthorityHandoff,
  redeemWebShellPresenterHandoff,
} from "../bridge/shellAuthorityClient";
import { ApiClientError } from "../bridge/apiClient";
import { bootstrapShellSession } from "./trustedShellBootstrap";
import type { CapturedLaunchFragment } from "./launchFragment";

const COMMAND_HANDOFF = "A".repeat(43);
const PRESENTER_HANDOFF = "AAECAwQFBgcICQoLDA0ODxAREhMUFRYXGBkaGxwdHh8";
const PRESENTER_KEY = "Hx4dHBsaGRgXFhUUExIREA8ODQwLCgkIBwYFBAMCAQA";
const SHELL_ORIGIN = "http://127.0.0.1:5173";
const AUTHORITY_TOKEN = "opaque.token:with=punctuation";

let originalCrypto: Crypto;

describe("trusted Web Shell bootstrap", () => {
  beforeEach(() => {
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
    vi.restoreAllMocks();
  });

  test("redeems command then presenter and exposes only typed operations", async () => {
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
      return new Response(null, { status: 401 });
    });

    const result = await bootstrapShellSession(capturedLaunch(), {
      fetchImpl,
      shellOrigin: SHELL_ORIGIN,
    });

    expect(fetchImpl).toHaveBeenCalledTimes(2);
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
      "bindAgenticView",
      "clearDefaultCompositionPreset",
      "createCompositionPreset",
      "deleteCompositionPreset",
      "disablePlugin",
      "enablePlugin",
      "fetchPermissionPromptability",
      "inspectOnboarding",
      "installPlugin",
      "invokeSystemProviderProbe",
      "listCompositionPresets",
      "listPluginSettings",
      "onboardConnection",
      "preflightSystemProviderProbe",
      "recoverPermissionGate",
      "replaceCompositionPreset",
      "replacePluginSettings",
      "setDefaultCompositionPreset",
    ]);

    const invalidated = vi.fn();
    result.session.subscribeInvalidation(invalidated);
    await expect(
      result.session.commands.fetchPermissionPromptability(),
    ).rejects.toBeInstanceOf(ApiClientError);
    expect(result.session.isActive()).toBe(false);
    expect(invalidated).toHaveBeenCalledOnce();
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

function jsonResponse(payload: unknown, status: number): Response {
  return new Response(JSON.stringify(payload), {
    status,
    headers: {
      "Cache-Control": "private, no-store",
      "Content-Type": "application/json",
    },
  });
}
