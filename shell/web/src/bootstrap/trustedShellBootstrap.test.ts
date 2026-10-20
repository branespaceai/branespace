import {
  describe,
  expect,
  test,
  vi,
} from "vitest";
import { redeemShellAuthorityHandoff, redeemWebShellPresenterHandoff } from "../bridge/governance/authority/shellAuthorityClient";
import { ApiClientError } from "../bridge/transport/apiClient";
import type { PendingBrowserBindingRecord } from "../browserBindings/browserBindingStore";
import { createPendingBrowserBinding } from "../browserBindings/browserBindingStore";
import { bootstrapShellSession } from "./trustedShellBootstrap";
import {
  AUTHORITY_TOKEN,
  COMMAND_HANDOFF,
  PRESENTER_HANDOFF,
  RUNTIME_GENERATION_A,
  RUNTIME_GENERATION_B,
  SHELL_ORIGIN,
  SUPERVISOR_LIFETIME_A,
  activeBrowserBinding,
  browserChallengeResponse,
  browserErrorResponse,
  browserRegistrationResponse,
  browserRenewalResponse,
  capturedLaunch,
  commandResponse,
  jsonResponse,
  managedRuntimeInventoryDocuments,
  managedRuntimeSubject,
  memoryBrowserBindingStore,
  memoryReattachmentStore,
  parsedReattachmentMaterial,
  presenterResponse,
  reattachmentMaterialResponse,
  reattachmentResultResponse,
  renewalOnlyFetch,
  setupTrustedShellBootstrapFixtures,
} from "./trustedShellBootstrapFixtures";
import { reattachmentRecordFromMaterial } from "./trustedShellReattachment";

describe("trusted Web Shell bootstrap", () => {
  setupTrustedShellBootstrapFixtures();

  test("redeems command then presenter and exposes only typed operations", async () => {
    const reattachment = memoryReattachmentStore();
    const browserBinding = memoryBrowserBindingStore();
    let bindingId = "";
    let registrationRequestId = "";
    let pageInstanceId = "";
    let renewalRequestId = "";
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
      if (path.endsWith("/api/v2/shell/browser-bindings/registration-challenges")) {
        expect(new Headers(init?.headers).get("Authorization")).toBe(
          `Bearer ${AUTHORITY_TOKEN}`,
        );
        const request = JSON.parse(String(init?.body)) as Record<string, string>;
        bindingId = request.binding_id;
        registrationRequestId = request.registration_request_id;
        expect(request.launch_presenter_session_id).toBe(
          "2aaaaaaa-0000-0000-8000-000000000002",
        );
        return jsonResponse(
          browserChallengeResponse(
            "registration",
            bindingId,
            registrationRequestId,
          ),
          201,
        );
      }
      if (path.endsWith("/api/v2/shell/browser-bindings/registrations")) {
        return jsonResponse(
          browserRegistrationResponse(bindingId, registrationRequestId),
          201,
        );
      }
      if (path.endsWith("/renewal-challenges")) {
        expect(new Headers(init?.headers).has("Authorization")).toBe(false);
        const request = JSON.parse(String(init?.body)) as Record<string, string>;
        pageInstanceId = request.page_instance_id;
        renewalRequestId = request.renewal_request_id;
        return jsonResponse(
          browserChallengeResponse("renewal", bindingId, renewalRequestId),
          201,
        );
      }
      if (path.endsWith("/renewals")) {
        expect(new Headers(init?.headers).has("Authorization")).toBe(false);
        return jsonResponse(
          browserRenewalResponse(bindingId, pageInstanceId),
          201,
        );
      }
      return new Response(null, { status: 401 });
    });

    const result = await bootstrapShellSession(capturedLaunch(), {
      fetchImpl,
      shellOrigin: SHELL_ORIGIN,
      reattachmentStore: reattachment.store,
      browserBindingStore: browserBinding.store,
    });

    expect(fetchImpl).toHaveBeenCalledTimes(6);
    expect(reattachment.current()).toBeUndefined();
    expect(browserBinding.current()?.state).toBe("active");
    expect(result.state).toBe("redeemed");
    if (result.state !== "redeemed") {
      throw new Error("expected redeemed session");
    }
    expect(result.session.isActive()).toBe(true);
    expect(result.session.runtimeGenerationId).toBe(
      "90000000-0000-4000-8000-000000000009",
    );
    expect(result.session.supervisorLifetimeId).toBe(SUPERVISOR_LIFETIME_A);
    expect(result.recoveryNotice).toBeUndefined();
    expect(Object.keys(result.session).sort()).toEqual([
      "commands",
      "invalidate",
      "isActive",
      "preferenceScope",
      "requestRuntimeRestart",
      "runtimeGenerationId",
      "subscribeInvalidation",
      "supervisorLifetimeId",
    ]);

    const invalidated = vi.fn();
    result.session.subscribeInvalidation(invalidated);
    await expect(
      result.session.commands.fetchPermissionPromptability(),
    ).rejects.toBeInstanceOf(ApiClientError);
    expect(result.session.isActive()).toBe(false);
    expect(invalidated).toHaveBeenCalledOnce();
  });

  test("preserves explicit legacy v1 reattachment compatibility", async () => {
    const reattachment = memoryReattachmentStore();
    const browserBinding = memoryBrowserBindingStore();
    const fetchImpl = vi.fn<typeof fetch>(async (input, init) => {
      const path = String(input);
      if (path.endsWith("/api/v1/plugins/runtime")) {
        expect(new Headers(init?.headers).get("Authorization")).toBe(`Bearer ${AUTHORITY_TOKEN}`);
        return jsonResponse(managedRuntimeInventoryDocuments(RUNTIME_GENERATION_A, "ai.branespace.fixture")["/api/v1/plugins/runtime"], 200);
      }
      if (path.endsWith("/oauth/inspect")) {
        expect(JSON.parse(String(init?.body)).presenter.host_generation_id).toBe(RUNTIME_GENERATION_A);
        return jsonResponse({ schema_version: 1, connection_id: "conn_" + "a".repeat(32), request_id: null, step: "idle", options: null, review: null }, 200);
      }
      if (path.endsWith("/api/v1/shell/authority-handoff")) {
        return jsonResponse(commandResponse(), 200);
      }
      if (path.endsWith("/api/v1/shell/presenter-sessions")) {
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
      throw new Error(`Unexpected development bootstrap request: ${path}`);
    });

    const result = await bootstrapShellSession(capturedLaunch(), {
      authorityMode: "development_reattachment_v1",
      fetchImpl,
      shellOrigin: SHELL_ORIGIN,
      reattachmentStore: reattachment.store,
      browserBindingStore: browserBinding.store,
    });

    expect(fetchImpl).toHaveBeenCalledTimes(4);
    expect(browserBinding.current()).toBeUndefined();
    expect(reattachment.current()?.reattachmentKey.extractable).toBe(false);
    expect(result.state).toBe("redeemed");
    if (result.state !== "redeemed") {
      throw new Error("expected redeemed development session");
    }
    expect(result.session.runtimeGenerationId).toBe(RUNTIME_GENERATION_A);
    await expect(result.session.commands.inspectOAuthSetup!({ connectionId: "conn_" + "a".repeat(32) })).resolves.toMatchObject({ step: "idle" });
    expect(result.recovery).toBeUndefined();
    expect(result.session.isActive()).toBe(true);
    result.session.invalidate();
  });

  test("does not downgrade an installed v2 bootstrap to v1 reattachment", async () => {
    const reattachment = memoryReattachmentStore();
    await reattachment.store.replace(
      await reattachmentRecordFromMaterial(parsedReattachmentMaterial()),
    );
    const fetchImpl = vi.fn<typeof fetch>();

    const result = await bootstrapShellSession(
      { state: "absent" },
      {
        fetchImpl,
        shellOrigin: SHELL_ORIGIN,
        reattachmentStore: reattachment.store,
        browserBindingStore: memoryBrowserBindingStore().store,
      },
    );

    expect(result).toEqual({ state: "absent" });
    expect(fetchImpl).not.toHaveBeenCalled();
    expect(reattachment.current()).toBeDefined();
  });

  test("bounds a bare reload renewal attempt", async () => {
    const browserBinding = memoryBrowserBindingStore();
    const active = await activeBrowserBinding();
    browserBinding.set(active);
    let renewalSignal: AbortSignal | undefined;
    const fetchImpl = vi.fn<typeof fetch>(async (_input, init) => {
      renewalSignal = init?.signal ?? undefined;
      return await new Promise<Response>((_resolve, reject) => {
        if (renewalSignal?.aborted) {
          reject(new DOMException("aborted", "AbortError"));
          return;
        }
        renewalSignal?.addEventListener(
          "abort",
          () => reject(new DOMException("aborted", "AbortError")),
          { once: true },
        );
      });
    });

    const bootstrap = bootstrapShellSession(
      { state: "absent" },
      {
        fetchImpl,
        shellOrigin: SHELL_ORIGIN,
        browserBindingStore: browserBinding.store,
      },
    );
    await Promise.resolve();
    await vi.advanceTimersByTimeAsync(10_000);

    await expect(bootstrap).resolves.toEqual({ state: "temporarily_unavailable" });
    expect(fetchImpl).toHaveBeenCalledOnce();
    expect(renewalSignal?.aborted).toBe(true);
    expect(browserBinding.current()).toBe(active);
  });

  test.each([
    ["challenge_unknown", 404, "The browser-binding challenge is unknown."],
    ["challenge_consumed", 409, "The browser-binding challenge was already consumed."],
    ["expired", 410, "The browser-binding challenge expired."],
    ["quota_exceeded", 429, "The browser-binding quota was exceeded."],
  ] as const)("allows a later renewal after %s while preserving the key and runtime hold", async (code, status, message) => {
    const browserBinding = memoryBrowserBindingStore();
    const active = await activeBrowserBinding();
    browserBinding.set(active);
    await browserBinding.store.armManagedRuntimeHold(active, SUPERVISOR_LIFETIME_A, RUNTIME_GENERATION_A, managedRuntimeSubject());
    const hold = browserBinding.managedRuntimeHold();
    const fetchImpl = vi.fn<typeof fetch>(async (input, init) => {
      if (String(input).endsWith("/renewal-challenges")) {
        const request = JSON.parse(String(init?.body));
        return jsonResponse(browserChallengeResponse("renewal", active.bindingId, request.renewal_request_id), 201);
      }
      expect(String(input)).toMatch(/\/renewals$/);
      return jsonResponse({
        schema: "shell.browser_binding.error.v2", version: 2,
        code, message, retryable: false,
      }, status);
    });
    const result = await bootstrapShellSession({ state: "absent" }, {
      fetchImpl, shellOrigin: SHELL_ORIGIN, browserBindingStore: browserBinding.store,
    });
    expect(result).toEqual({ state: "temporarily_unavailable" });
    expect(browserBinding.current()).toBe(active);
    expect(browserBinding.current()?.privateKey).toBe(active.privateKey);
    expect(browserBinding.managedRuntimeHold()).toBe(hold);
    expect(fetchImpl).toHaveBeenCalledTimes(2);
  });

  test("recovers from a temporarily stopped Core using only the retained binding", async () => {
    const browserBinding = memoryBrowserBindingStore();
    const active = await activeBrowserBinding();
    browserBinding.set(active);
    const renewal = renewalOnlyFetch(active.bindingId, RUNTIME_GENERATION_A, SUPERVISOR_LIFETIME_A);
    const fetchImpl = vi.fn<typeof fetch>().mockRejectedValueOnce(new TypeError("Connection refused")).mockImplementation(renewal);
    const options = { fetchImpl, shellOrigin: SHELL_ORIGIN, browserBindingStore: browserBinding.store };
    expect(await bootstrapShellSession({ state: "absent" }, options)).toEqual({ state: "temporarily_unavailable" });
    expect(browserBinding.current()).toBe(active);
    const recovered = await bootstrapShellSession({ state: "absent" }, options);
    expect(recovered.state).toBe("redeemed");
    expect(browserBinding.current()).toBe(active);
    expect(fetchImpl.mock.calls.every(([path]) => /\/(renewal-challenges|renewals)$/.test(String(path)))).toBe(true);
    const pageIds = fetchImpl.mock.calls.filter(([path]) => String(path).endsWith("/renewal-challenges"))
      .map(([, init]) => JSON.parse(String(init?.body)).page_instance_id);
    expect(new Set(pageIds).size).toBe(1);
    if (recovered.state === "redeemed") recovered.session.invalidate();
  });

  test.each([
    ["proof_invalid", 401, "The browser-binding proof is invalid."],
    ["origin_mismatch", 403, "The trusted Shell origin is required."],
    ["coordinator_unavailable", 503, "Browser-binding authority is unavailable."],
  ] as const)("does not automatically retry %s or discard the retained key", async (code, status, message) => {
    const browserBinding = memoryBrowserBindingStore();
    const active = await activeBrowserBinding();
    browserBinding.set(active);
    const fetchImpl = vi.fn<typeof fetch>(async () => jsonResponse({
      schema: "shell.browser_binding.error.v2", version: 2, code, message, retryable: false,
    }, status));
    expect(await bootstrapShellSession({ state: "absent" }, {
      fetchImpl, shellOrigin: SHELL_ORIGIN, browserBindingStore: browserBinding.store,
    })).toEqual({ state: "failed" });
    expect(browserBinding.current()).toBe(active);
    expect(fetchImpl).toHaveBeenCalledOnce();
  });

  test("reattaches a bare development reload with a one-use v1 proof", async () => {
    const reattachment = memoryReattachmentStore();
    await reattachment.store.replace(
      await reattachmentRecordFromMaterial(parsedReattachmentMaterial()),
    );
    const fetchImpl = vi.fn<typeof fetch>(async (input, init) => {
      if (String(input).endsWith("/api/v1/plugins/runtime")) {
        expect(new Headers(init?.headers).get("Authorization")).toBe(`Bearer ${AUTHORITY_TOKEN}`);
        return jsonResponse(managedRuntimeInventoryDocuments(RUNTIME_GENERATION_B, "ai.branespace.fixture")["/api/v1/plugins/runtime"], 200);
      }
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
        authorityMode: "development_reattachment_v1",
        fetchImpl,
        shellOrigin: SHELL_ORIGIN,
        reattachmentStore: reattachment.store,
        browserBindingStore: memoryBrowserBindingStore().store,
      },
    );

    expect(result.state).toBe("redeemed");
    if (result.state === "redeemed") expect(result.session.runtimeGenerationId).toBe(RUNTIME_GENERATION_B);
    expect(fetchImpl).toHaveBeenCalledTimes(2);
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
        browserBindingStore: memoryBrowserBindingStore().store,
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
        browserBindingStore: memoryBrowserBindingStore().store,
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

  test.each([
    { code: "binding_revoked", held: false },
    { code: "not_found", held: false },
    { code: "binding_revoked", held: true },
  ] as const)(
    "fresh explicit pairing replaces $code custody while preserving runtime hold=$held",
    async ({ code, held }) => {
      const browserBinding = memoryBrowserBindingStore();
      const previous = await activeBrowserBinding();
      browserBinding.set(previous);
      if (held) {
        await browserBinding.store.armManagedRuntimeHold(
          previous, SUPERVISOR_LIFETIME_A, RUNTIME_GENERATION_A, managedRuntimeSubject(),
        );
      }
      const clear = vi.spyOn(browserBinding.store, "clearIfMatches");
      let replacementBindingId = "";
      let registrationRequestId = "";
      let pageInstanceId = "";
      const fetchImpl = vi.fn<typeof fetch>(async (input, init) => {
        const path = String(input);
        if (path.endsWith("/api/v1/shell/authority-handoff")) {
          return jsonResponse(commandResponse(), 200);
        }
        if (path.endsWith("/api/v1/shell/presenter-sessions")) {
          return jsonResponse(presenterResponse(), 201);
        }
        if (path.includes(`/${previous.bindingId}/`)) {
          return browserErrorResponse(code);
        }
        const request = JSON.parse(String(init?.body)) as Record<string, string>;
        if (path.endsWith("/registration-challenges")) {
          replacementBindingId = request.binding_id;
          registrationRequestId = request.registration_request_id;
          expect(request.public_spki_base64url).not.toBe(previous.publicSpkiBase64url);
          expect(request.launch_presenter_session_id).toBe(presenterResponse().presenter_session_id);
          expect(new Headers(init?.headers).get("Authorization")).toBe(`Bearer ${AUTHORITY_TOKEN}`);
          return jsonResponse(browserChallengeResponse("registration", replacementBindingId, registrationRequestId), 201);
        }
        if (path.endsWith("/registrations")) {
          expect(request.launch_presenter_mac).toMatch(/^hmac-sha256:[0-9a-f]{64}$/);
          expect(request.ecdsa_signature_base64url).toMatch(/^[A-Za-z0-9_-]{86}$/);
          return jsonResponse(browserRegistrationResponse(replacementBindingId, registrationRequestId), 201);
        }
        if (path.endsWith("/renewal-challenges")) {
          pageInstanceId = request.page_instance_id;
          return jsonResponse(browserChallengeResponse("renewal", replacementBindingId, request.renewal_request_id), 201);
        }
        if (path.endsWith("/renewals")) {
          return jsonResponse(browserRenewalResponse(replacementBindingId, pageInstanceId), 201);
        }
        throw new Error("Unexpected pairing request.");
      });

      const result = await bootstrapShellSession(capturedLaunch(), {
        fetchImpl,
        shellOrigin: SHELL_ORIGIN,
        browserBindingStore: browserBinding.store,
      });

      expect(result.state).toBe(held ? "runtime_restart_required" : "redeemed");
      expect(clear).toHaveBeenCalledExactlyOnceWith(previous.bindingId);
      expect(browserBinding.current()?.state).toBe("active");
      expect(browserBinding.current()?.bindingId).toBe(replacementBindingId);
      expect(replacementBindingId).not.toBe(previous.bindingId);
      expect(fetchImpl).toHaveBeenCalledTimes(7);
      if (result.state === "redeemed") result.session.invalidate();
    },
  );

  test.each(["transport_failure", "proof_invalid", "origin_mismatch"] as const)(
    "explicit pairing keeps active custody when renewal has %s",
    async (code) => {
      const browserBinding = memoryBrowserBindingStore();
      const previous = await activeBrowserBinding();
      browserBinding.set(previous);
      const clear = vi.spyOn(browserBinding.store, "clearIfMatches");
      const claim = vi.spyOn(browserBinding.store, "claimPending");
      const fetchImpl = vi.fn<typeof fetch>(async (input) => {
        const path = String(input);
        if (path.endsWith("/api/v1/shell/authority-handoff")) {
          return jsonResponse(commandResponse(), 200);
        }
        if (path.endsWith("/api/v1/shell/presenter-sessions")) {
          return jsonResponse(presenterResponse(), 201);
        }
        if (code === "transport_failure") throw new TypeError("Connection unavailable.");
        return jsonResponse({
          schema: "shell.browser_binding.error.v2",
          version: 2,
          code,
          message: code === "proof_invalid"
            ? "The browser-binding proof is invalid."
            : "The trusted Shell origin is required.",
          retryable: false,
        }, code === "proof_invalid" ? 401 : 403);
      });

      await expect(bootstrapShellSession(capturedLaunch(), {
        fetchImpl,
        shellOrigin: SHELL_ORIGIN,
        browserBindingStore: browserBinding.store,
      })).resolves.toEqual({ state: "failed" });

      expect(browserBinding.current()).toBe(previous);
      expect(clear).not.toHaveBeenCalled();
      expect(claim).not.toHaveBeenCalled();
      expect(fetchImpl).toHaveBeenCalledTimes(3);
    },
  );

  test("bare renewal of a revoked binding never creates replacement pairing authority", async () => {
    const browserBinding = memoryBrowserBindingStore();
    browserBinding.set(await activeBrowserBinding());
    const claim = vi.spyOn(browserBinding.store, "claimPending");
    const fetchImpl = vi.fn<typeof fetch>(async () => browserErrorResponse("binding_revoked"));
    const options = { fetchImpl, shellOrigin: SHELL_ORIGIN, browserBindingStore: browserBinding.store };

    await expect(bootstrapShellSession({ state: "absent" }, options)).resolves.toEqual({ state: "failed" });
    await expect(bootstrapShellSession({ state: "absent" }, options)).resolves.toEqual({ state: "absent" });

    expect(browserBinding.current()).toBeUndefined();
    expect(claim).not.toHaveBeenCalled();
    expect(fetchImpl).toHaveBeenCalledTimes(1);
  });

  test.each([false, true])("explicit pairing retains a valid sibling credential after concurrent replacement=%s", async (concurrentReplacement) => {
    const browserBinding = memoryBrowserBindingStore();
    const previous = await activeBrowserBinding();
    const retained = concurrentReplacement ? await activeBrowserBinding() : previous;
    browserBinding.set(previous);
    const clear = vi.spyOn(browserBinding.store, "clearIfMatches");
    if (concurrentReplacement) {
      clear.mockImplementation(async () => {
        // A sibling completed re-pairing before this stale conditional clear.
        browserBinding.set(retained);
      });
    }
    const renew = renewalOnlyFetch(retained.bindingId, RUNTIME_GENERATION_A, SUPERVISOR_LIFETIME_A);
    const fetchImpl = vi.fn<typeof fetch>(async (input, init) => {
      const path = String(input);
      if (path.endsWith("/api/v1/shell/authority-handoff")) {
        return jsonResponse(commandResponse(), 200);
      }
      if (path.endsWith("/api/v1/shell/presenter-sessions")) {
        return jsonResponse(presenterResponse(), 201);
      }
      if (concurrentReplacement && path.includes(`/${previous.bindingId}/`)) {
        return browserErrorResponse("binding_revoked");
      }
      return renew(input, init);
    });

    const result = await bootstrapShellSession(capturedLaunch(), {
      fetchImpl,
      shellOrigin: SHELL_ORIGIN,
      browserBindingStore: browserBinding.store,
    });

    expect(result.state).toBe("redeemed");
    expect(browserBinding.current()).toBe(retained);
    expect(fetchImpl.mock.calls.some(([path]) => String(path).includes("/registration"))).toBe(false);
    expect(clear).toHaveBeenCalledTimes(concurrentReplacement ? 1 : 0);
    if (result.state === "redeemed") result.session.invalidate();
  });

  test("preserves a pre-commit pending key for a fresh explicit pairing grant", async () => {
    const browserBinding = memoryBrowserBindingStore();
    const pending = await createPendingBrowserBinding(SHELL_ORIGIN);
    browserBinding.set(pending);
    const absentFetch = vi.fn<typeof fetch>(async () =>
      browserErrorResponse("not_found"),
    );

    await expect(
      bootstrapShellSession(
        { state: "absent" },
        {
          fetchImpl: absentFetch,
          shellOrigin: SHELL_ORIGIN,
          browserBindingStore: browserBinding.store,
          reattachmentStore: memoryReattachmentStore().store,
        },
      ),
    ).resolves.toEqual({ state: "absent" });
    expect(browserBinding.current()?.bindingId).toBe(pending.bindingId);
    expect(browserBinding.current()?.privateKey).toBe(pending.privateKey);

    let pageInstanceId = "";
    const pairedFetch = vi.fn<typeof fetch>(async (input, init) => {
      const path = String(input);
      if (path.endsWith("/api/v1/shell/authority-handoff")) {
        return jsonResponse(commandResponse(), 200);
      }
      if (path.endsWith("/api/v1/shell/presenter-sessions")) {
        return jsonResponse(presenterResponse(), 201);
      }
      const request = JSON.parse(String(init?.body)) as Record<string, string>;
      if (path.endsWith("/registration-challenges")) {
        expect(request.binding_id).toBe(pending.bindingId);
        expect(request.registration_request_id).toBe(
          pending.registrationRequestId,
        );
        expect(request.public_spki_base64url).toBe(
          pending.publicSpkiBase64url,
        );
        return jsonResponse(
          browserChallengeResponse(
            "registration",
            pending.bindingId,
            pending.registrationRequestId,
          ),
          201,
        );
      }
      if (path.endsWith("/registrations")) {
        return jsonResponse(
          browserRegistrationResponse(
            pending.bindingId,
            pending.registrationRequestId,
          ),
          201,
        );
      }
      if (path.endsWith("/renewal-challenges")) {
        pageInstanceId = request.page_instance_id;
        return jsonResponse(
          browserChallengeResponse(
            "renewal",
            pending.bindingId,
            request.renewal_request_id,
          ),
          201,
        );
      }
      return jsonResponse(
        browserRenewalResponse(pending.bindingId, pageInstanceId),
        201,
      );
    });

    const paired = await bootstrapShellSession(capturedLaunch(), {
      fetchImpl: pairedFetch,
      shellOrigin: SHELL_ORIGIN,
      browserBindingStore: browserBinding.store,
    });

    expect(paired.state).toBe("redeemed");
    expect(browserBinding.current()).toMatchObject({
      state: "active",
      bindingId: pending.bindingId,
      registrationRequestId: pending.registrationRequestId,
    });
  });

  test("recovers a committed registration whose response was lost by renewal", async () => {
    const browserBinding = memoryBrowserBindingStore();
    let pending: PendingBrowserBindingRecord | undefined;
    const firstFetch = vi.fn<typeof fetch>(async (input, init) => {
      const path = String(input);
      if (path.endsWith("/api/v1/shell/authority-handoff")) {
        return jsonResponse(commandResponse(), 200);
      }
      if (path.endsWith("/api/v1/shell/presenter-sessions")) {
        return jsonResponse(presenterResponse(), 201);
      }
      const request = JSON.parse(String(init?.body)) as Record<string, string>;
      if (path.endsWith("/registration-challenges")) {
        pending = browserBinding.current() as PendingBrowserBindingRecord;
        return jsonResponse(
          browserChallengeResponse(
            "registration",
            request.binding_id,
            request.registration_request_id,
          ),
          201,
        );
      }
      throw new TypeError("response lost after durable commit");
    });

    await expect(
      bootstrapShellSession(capturedLaunch(), {
        fetchImpl: firstFetch,
        shellOrigin: SHELL_ORIGIN,
        browserBindingStore: browserBinding.store,
      }),
    ).resolves.toEqual({ state: "failed" });
    expect(pending).toBeDefined();
    expect(browserBinding.current()?.state).toBe("pending");
    if (pending === undefined) throw new Error("pending binding unavailable");
    const committedPending = pending;

    let pageInstanceId = "";
    const recoveryFetch = vi.fn<typeof fetch>(async (input, init) => {
      const path = String(input);
      const request = JSON.parse(String(init?.body)) as Record<string, string>;
      if (path.endsWith("/renewal-challenges")) {
        pageInstanceId = request.page_instance_id;
        return jsonResponse(
          browserChallengeResponse(
            "renewal",
            committedPending.bindingId,
            request.renewal_request_id,
          ),
          201,
        );
      }
      return jsonResponse(
        browserRenewalResponse(committedPending.bindingId, pageInstanceId),
        201,
      );
    });
    const recovered = await bootstrapShellSession(
      { state: "absent" },
      {
        fetchImpl: recoveryFetch,
        shellOrigin: SHELL_ORIGIN,
        browserBindingStore: browserBinding.store,
      },
    );

    expect(recovered.state).toBe("redeemed");
    expect(browserBinding.current()?.state).toBe("active");
    expect(browserBinding.current()?.bindingId).toBe(committedPending.bindingId);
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
