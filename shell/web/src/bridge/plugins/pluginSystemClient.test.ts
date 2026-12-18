import { describe, expect, test, vi } from "vitest";

import { createPluginInventoryOperations } from "./pluginSystemClient";
import { parsePluginRuntime } from "./pluginRuntimeInventoryParser";
import type { TrustedRouteClient } from "../transport/trustedRouteClient";

const DIGEST = `sha256:${"a".repeat(64)}`;
const ARTIFACT_DIGEST = `sha256:${"b".repeat(64)}`;
const RUNTIME_GENERATION_ID = "11111111-1111-4111-8111-111111111111";
const PROVIDER_ID = "ai.branespace.example.model";

describe("plugin runtime inventory bridge", () => {
  test("keeps installed-release activation history separate from current source and runtime activation", async () => {
    const documents = inventoryDocuments();
    const entry = (documents["/api/v1/plugins"] as { entries: Record<string, unknown>[] }).entries[0]!;
    Object.assign(entry, { activated: false, installed_release_activated: true, runtime_loaded: false });
    const operations = createPluginInventoryOperations(routeClient(async path => documents[path]));
    await expect(operations.inspectPluginInventory()).resolves.toMatchObject({ entries: [{
      activated: false, installedReleaseActivated: true, runtimeLoaded: false,
    }] });
    delete entry.installed_release_activated;
    expect((await operations.inspectPluginInventory()).entries[0]?.installedReleaseActivated).toBeUndefined();
  });

  test.each(["true", 1, null, {}, []])("rejects malformed installed-release activation evidence %j", async value => {
    const documents = inventoryDocuments();
    const entry = (documents["/api/v1/plugins"] as { entries: Record<string, unknown>[] }).entries[0]!;
    entry.installed_release_activated = value;
    const operations = createPluginInventoryOperations(routeClient(async path => documents[path]));
    await expect(operations.inspectPluginInventory()).rejects.toThrow("Installed release activation state is invalid");
  });

  test("rejects installed-release activation evidence for a disabled plugin", async () => {
    const documents = inventoryDocuments();
    const entry = (documents["/api/v1/plugins"] as { entries: Record<string, unknown>[] }).entries[0]!;
    Object.assign(entry, { activated: false, installed_release_activated: true, enabled: false, lifecycle_state: "disabled" });
    const operations = createPluginInventoryOperations(routeClient(async path => documents[path]));
    await expect(operations.inspectPluginInventory()).rejects.toThrow("installed release activation state is inconsistent");
  });

  test("rejects current activation without matching installed-release activation", async () => {
    const documents = inventoryDocuments();
    const entry = (documents["/api/v1/plugins"] as { entries: Record<string, unknown>[] }).entries[0]!;
    Object.assign(entry, { activated: true, installed_release_activated: false });
    const operations = createPluginInventoryOperations(routeClient(async path => documents[path]));
    await expect(operations.inspectPluginInventory()).rejects.toThrow("installed release activation state is inconsistent");
  });

  test("retains the exact runtime generation and complete activated identities", async () => {
    const documents = inventoryDocuments();
    const get = vi.fn<TrustedRouteClient["get"]>(async (path) => documents[path]);
    const operations = createPluginInventoryOperations(routeClient(get));
    const controller = new AbortController();

    await expect(
      operations.inspectPluginInventory({ signal: controller.signal }),
    ).resolves.toMatchObject({
      runtimeGenerationId: RUNTIME_GENERATION_ID,
      runtimeLifecycleError: null,
      runtimeActivationError: null,
      runtimeStarted: true,
      activatedRuntimeIdentityOmittedCount: 0,
      activatedRuntimeIdentities: [
        {
          pluginId: "ai.branespace.example",
          manifestDigest: DIGEST,
          runtimeArtifactRevision: ARTIFACT_DIGEST,
        },
      ],
      entries: [
        {
          pluginId: "ai.branespace.example",
          runtimeState: "loaded",
          runtimeLoaded: true,
        },
      ],
    });
    expect(get).toHaveBeenCalledTimes(3);
    for (const [, options] of get.mock.calls) {
      expect(options?.signal).toBe(controller.signal);
      expect(options?.maxResponseBytes).toBe(4_194_304);
    }
  });

  test("preserves Core reload evidence independently from matching mounted manifest digests", async () => {
    const documents = inventoryDocuments();
    const entry = (documents["/api/v1/plugins"] as { entries: Record<string, unknown>[] }).entries[0]!;
    const operations = createPluginInventoryOperations(routeClient(async path => documents[path]));
    for (const value of [true, false, null]) {
      entry.runtime_reconciliation_required = value;
      await expect(operations.inspectPluginInventory()).resolves.toMatchObject({ entries: [{ runtimeReconciliationRequired: value }] });
    }
    delete entry.runtime_reconciliation_required;
    await expect(operations.inspectPluginInventory()).resolves.toMatchObject({ entries: [{ runtimeReconciliationRequired: null }] });
  });

  test.each(["true", 1, {}, []])("rejects malformed Core reload evidence %j", async value => {
    const documents = inventoryDocuments();
    const entry = (documents["/api/v1/plugins"] as { entries: Record<string, unknown>[] }).entries[0]!;
    entry.runtime_reconciliation_required = value;
    const operations = createPluginInventoryOperations(routeClient(async path => documents[path]));
    await expect(operations.inspectPluginInventory()).rejects.toThrow("Runtime reconciliation state is invalid");
  });

  test("rejects reload evidence without a current canonical activation", async () => {
    const documents = inventoryDocuments();
    const entry = (documents["/api/v1/plugins"] as { entries: Record<string, unknown>[] }).entries[0]!;
    Object.assign(entry, { activated: false, runtime_reconciliation_required: true });
    const operations = createPluginInventoryOperations(routeClient(async path => documents[path]));
    await expect(operations.inspectPluginInventory()).rejects.toThrow("runtime reconciliation state is inconsistent");
  });

  test("rejects duplicate activated runtime identities", async () => {
    const documents = inventoryDocuments();
    const runtime = documents["/api/v1/plugins/runtime"] as Record<
      string,
      unknown
    >;
    runtime.activated_plugin_count = 2;
    runtime.activated_plugins = [
      ...(runtime.activated_plugins as unknown[]),
      ...(runtime.activated_plugins as unknown[]),
    ];
    const operations = createPluginInventoryOperations(
      routeClient(async (path) => documents[path]),
    );

    await expect(operations.inspectPluginInventory()).rejects.toThrow(
      "runtime identities are duplicated",
    );
  });

  test("rejects omission-incoherent activated runtime identity counts", async () => {
    const documents = inventoryDocuments();
    const runtime = documents["/api/v1/plugins/runtime"] as Record<
      string,
      unknown
    >;
    runtime.activated_plugin_count = 2;
    const operations = createPluginInventoryOperations(
      routeClient(async (path) => documents[path]),
    );

    await expect(operations.inspectPluginInventory()).rejects.toThrow(
      "runtime identity count is inconsistent",
    );
  });

  test("rejects a non-canonical runtime generation identity", async () => {
    const documents = inventoryDocuments();
    const runtime = documents["/api/v1/plugins/runtime"] as Record<
      string,
      unknown
    >;
    runtime.runtime_generation_id = "not-a-runtime-generation";
    const operations = createPluginInventoryOperations(
      routeClient(async (path) => documents[path]),
    );

    await expect(operations.inspectPluginInventory()).rejects.toThrow(
      "Runtime generation identity is invalid",
    );
  });

  test("rejects an open-ended runtime witness", async () => {
    const documents = inventoryDocuments();
    const runtime = documents["/api/v1/plugins/runtime"] as Record<
      string,
      unknown
    >;
    runtime.unexpected_runtime_authority = true;
    const operations = createPluginInventoryOperations(
      routeClient(async (path) => documents[path]),
    );

    await expect(operations.inspectPluginInventory()).rejects.toThrow(
      "Core projection shape is invalid",
    );
  });

  test.each([
    {
      label: "plugin result states",
      mutate(runtime: Record<string, unknown>) {
        runtime.loaded_plugin_count = 0;
      },
      message: "runtime result counts are inconsistent",
    },
    {
      label: "active providers",
      mutate(runtime: Record<string, unknown>) {
        runtime.active_provider_count = 0;
      },
      message: "Active provider runtime counts are inconsistent",
    },
    {
      label: "provider contract sidecars",
      mutate(runtime: Record<string, unknown>) {
        runtime.provider_contract_sidecar_count = 1;
      },
      message: "Provider contract sidecar count is inconsistent",
    },
    {
      label: "app lifecycle hooks",
      mutate(runtime: Record<string, unknown>) {
        runtime.app_lifecycle_hook_count = 1;
      },
      message: "App lifecycle hook count is inconsistent",
    },
  ])("rejects inconsistent $label counts", async ({ mutate, message }) => {
    const documents = inventoryDocuments();
    const runtime = documents["/api/v1/plugins/runtime"] as Record<
      string,
      unknown
    >;
    mutate(runtime);
    const operations = createPluginInventoryOperations(
      routeClient(async (path) => documents[path]),
    );

    await expect(operations.inspectPluginInventory()).rejects.toThrow(message);
  });

  test("accepts bounded optional publisher prose independently of lifecycle facts", async () => {
    const documents = inventoryDocuments();
    const list = documents["/api/v1/plugins"] as { entries: Record<string, unknown>[] };
    Object.assign(list.entries[0]!, { summary: "What this plugin does", description: "How to set it up." });
    const operations = createPluginInventoryOperations(routeClient(async path => documents[path]));
    await expect(operations.inspectPluginInventory()).resolves.toMatchObject({ entries: [{
      summary: "What this plugin does", description: "How to set it up.", activated: true, runtimeLoaded: true,
    }] });
    list.entries[0]!.description = "x".repeat(4097);
    await expect(operations.inspectPluginInventory()).rejects.toThrow("Plugin description is invalid.");
    list.entries[0]!.description = "bad\u0000text";
    await expect(operations.inspectPluginInventory()).rejects.toThrow("Plugin description is invalid.");
  });

  test("uses Core's canonical preview alt and drops only an unusable preview", async () => {
    const documents = inventoryDocuments();
    const list = documents["/api/v1/plugins"] as { entries: Record<string, unknown>[] };
    Object.assign(list.entries[0]!, { summary: "What this plugin does", description: "How to set it up." });
    const operations = createPluginInventoryOperations(routeClient(async path => documents[path]));
    expect((await operations.inspectPluginInventory()).entries[0]?.preview).toBeNull();
    // Core trims "﻿Screenshot" to "Screenshot", the same edges JavaScript's trim() removes.
    list.entries[0]!.preview = { alt: "Screenshot", descriptor_digest: DIGEST };
    await expect(operations.inspectPluginInventory()).resolves.toMatchObject({ entries: [{
      preview: { alt: "Screenshot", descriptorDigest: DIGEST },
    }] });
    for (const preview of ["Studio", { alt: "﻿Screenshot", descriptor_digest: DIGEST }, { alt: "Studio" },
      { alt: "Studio", descriptor_digest: DIGEST, path: "x.png" }, { alt: " padded", descriptor_digest: DIGEST },
      { alt: "two\nlines", descriptor_digest: DIGEST }, { alt: "x".repeat(257), descriptor_digest: DIGEST },
      { alt: "Studio", descriptor_digest: "sha256:abc" }]) {
      list.entries[0]!.preview = preview;
      await expect(operations.inspectPluginInventory()).resolves.toMatchObject({ entries: [{
        pluginId: "ai.branespace.example", summary: "What this plugin does", description: "How to set it up.",
        activated: true, runtimeLoaded: true, preview: null,
      }] });
    }
    list.entries[0]!.description = "bad\u0000text";
    await expect(operations.inspectPluginInventory()).rejects.toThrow("Plugin description is invalid.");
  });

  test("reads one bounded preview image over the bearer binary route", async () => {
    const getBinary = vi.fn<NonNullable<TrustedRouteClient["getBinary"]>>(
      async () => new Blob([new Uint8Array([1, 2, 3])], { type: "image/webp" }),
    );
    const operations = createPluginInventoryOperations({ ...routeClient(vi.fn()), getBinary });
    const request = { pluginId: "ai.branespace.example", descriptorDigest: DIGEST };
    const signal = new AbortController().signal;
    expect((await operations.readPluginPreview(request, { signal })).type).toBe("image/webp");
    expect(getBinary).toHaveBeenCalledWith(
      `/api/v1/plugins/ai.branespace.example/preview?descriptor_digest=${encodeURIComponent(DIGEST)}`,
      { signal, maxResponseBytes: 524_288 },
    );
    for (const blob of [new Blob([], { type: "image/png" }), new Blob(["<svg/>"], { type: "image/svg+xml" }),
      new Blob(["x"]), new Blob([new Uint8Array(524_289)], { type: "image/png" })]) {
      getBinary.mockResolvedValueOnce(blob);
      await expect(operations.readPluginPreview(request)).rejects.toThrow("Plugin preview is unavailable.");
    }
    await expect(createPluginInventoryOperations(routeClient(vi.fn())).readPluginPreview(request))
      .rejects.toThrow("Plugin preview reads are unavailable.");
  });

  test("preserves Core's source-only classification without inferring it for other plugins", async () => {
    const documents = inventoryDocuments();
    const list = documents["/api/v1/plugins"] as { entries: Record<string, unknown>[] };
    const operations = createPluginInventoryOperations(routeClient(async path => documents[path]));
    expect((await operations.inspectPluginInventory()).entries[0]?.sourceOnly).toBe(false);
    Object.assign(list.entries[0]!, { source_only: true, activated: false, runtime_loaded: false });
    const preflight = documents["/api/v1/plugins/preflight"] as { eligible_count: number; blocked_count: number; entries: Record<string, unknown>[] };
    preflight.eligible_count = 0;
    preflight.blocked_count = 1;
    Object.assign(preflight.entries[0]!, { preflight_state: "blocked", manifest_version: null,
      blockers: [{ code: "activation_manifest_invalid", detail: "entrypoints must not be empty" }] });
    await expect(operations.inspectPluginInventory()).resolves.toMatchObject({ entries: [{
      sourceOnly: true, installed: true, enabled: true, activated: false, runtimeLoaded: false,
      preflightState: "blocked", preflightBlockers: [{ code: "activation_manifest_invalid", detail: "entrypoints must not be empty" }],
    }] });
    list.entries[0]!.source_only = "true";
    await expect(operations.inspectPluginInventory()).rejects.toThrow("Source-only state");
  });

  test.each([
    { activated: true },
    { runtime_loaded: true },
    { source_discovered: false, manifest_path: null, source_version: null, source_manifest_digest: null },
  ])("rejects source-only classification with contradictory operational facts: %j", async (facts) => {
    const documents = inventoryDocuments();
    const list = documents["/api/v1/plugins"] as { entries: Record<string, unknown>[] };
    Object.assign(list.entries[0]!, { source_only: true, activated: false, runtime_loaded: false }, facts);
    const operations = createPluginInventoryOperations(routeClient(async path => documents[path]));
    await expect(operations.inspectPluginInventory()).rejects.toThrow("Plugin list source-only state is inconsistent");
  });

  test("accepts only a boolean bundled starter marker and defaults older inventories to false", async () => {
    const documents = inventoryDocuments();
    const list = documents["/api/v1/plugins"] as { entries: Record<string, unknown>[] };
    const entry = list.entries[0]!;
    const operations = createPluginInventoryOperations(routeClient(async path => documents[path]));
    const flag = async () => (await operations.inspectPluginInventory()).entries[0]?.bundledStarter;
    expect(await flag()).toBe(false);
    for (const value of [true, false]) {
      entry.bundled_starter = value;
      expect(await flag()).toBe(value);
    }
    for (const value of [null, 1, "true"]) {
      entry.bundled_starter = value;
      await expect(flag()).rejects.toThrow("Bundled starter state");
    }
  });

  test("accepts multiple handler registrations for one active provider", () => {
    const runtime = runtimeDocument();
    runtime.provider_handler_count = 4;

    expect(parsePluginRuntime(runtime).results).toHaveLength(1);
  });

  test("rejects fewer handlers than handler-backed active providers", () => {
    const runtime = runtimeDocument();
    runtime.provider_handler_count = 0;

    expect(() => parsePluginRuntime(runtime)).toThrow(
      "Active provider runtime counts are inconsistent",
    );
  });

  test("retains runtime health errors for fail-closed reconciliation", async () => {
    const documents = inventoryDocuments();
    const runtime = runtimeDocument(documents);
    runtime.source_error_count = 2;
    runtime.source_conflict_count = 3;
    runtime.lifecycle_error = "runtime lifecycle unavailable";
    runtime.activation_error = "runtime activation unavailable";
    const operations = createPluginInventoryOperations(
      routeClient(async (path) => documents[path]),
    );

    await expect(operations.inspectPluginInventory()).resolves.toMatchObject({
      runtimeSourceErrorCount: 2,
      runtimeSourceConflictCount: 3,
      runtimeLifecycleError: "runtime lifecycle unavailable",
      runtimeActivationError: "runtime activation unavailable",
    });
  });

  test.each([
    { started: true, ready: null },
    {
      started: false,
      ready: {
        signal_name: "app.lifecycle.ready",
        delivered_count: 0,
        skipped_count: 0,
        failed_count: 0,
        hook_results: [],
      },
    },
  ])(
    "rejects started=$started when ready-delivery presence disagrees",
    ({ started, ready }) => {
      const runtime = runtimeDocument();
      runtime.started = started;
      runtime.app_lifecycle_ready_delivery = ready;

      expect(() => parsePluginRuntime(runtime)).toThrow(
        "Plugin runtime started state is inconsistent",
      );
    },
  );

  test("accepts a stopped runtime only with no ready delivery", () => {
    const runtime = runtimeDocument();
    runtime.started = false;
    runtime.app_lifecycle_ready_delivery = null;

    expect(parsePluginRuntime(runtime).started).toBe(false);
  });

  test("rejects ready-delivery results for a different declared hook", () => {
    const runtime = runtimeDocument();
    runtime.app_lifecycle_hook_count = 1;
    runtime.app_lifecycle_hooks = [
      {
        hook_id: "ready",
        hook_plugin_id: "ai.branespace.example",
        signal_name: "app.lifecycle.ready",
      },
    ];
    runtime.app_lifecycle_ready_delivery = {
      signal_name: "app.lifecycle.ready",
      delivered_count: 1,
      skipped_count: 0,
      failed_count: 0,
      hook_results: [
        {
          hook_id: "ready",
          hook_plugin_id: "ai.branespace.other",
          signal_name: "app.lifecycle.ready",
          state: "delivered",
          detail: "delivered",
        },
      ],
    };

    expect(() => parsePluginRuntime(runtime)).toThrow(
      "App lifecycle ready delivery is inconsistent",
    );
  });

  test.each([
    {
      label: "a loaded result missing its active provider",
      mutate(runtime: Record<string, unknown>) {
        runtimeLoadResult(runtime).provider_ids = [];
      },
    },
    {
      label: "a loaded result missing its registered handler",
      mutate(runtime: Record<string, unknown>) {
        runtimeLoadResult(runtime).provider_handler_ids = [];
      },
    },
    {
      label: "an active provider owned by another plugin",
      mutate(runtime: Record<string, unknown>) {
        activeProvider(runtime).provider_plugin_id = "ai.branespace.other";
      },
    },
    {
      label: "a handler claim absent from active-provider truth",
      mutate(runtime: Record<string, unknown>) {
        activeProvider(runtime).handler_registered = false;
        runtime.provider_handler_count = 0;
      },
    },
    {
      label: "a skipped result that still owns an active provider",
      mutate(runtime: Record<string, unknown>) {
        runtimeLoadResult(runtime).state = "skipped_not_activated";
        runtime.loaded_plugin_count = 0;
        runtime.skipped_not_activated_count = 1;
      },
    },
    {
      label: "a failed result that still owns an active provider",
      mutate(runtime: Record<string, unknown>) {
        runtimeLoadResult(runtime).state = "failed_import";
        runtime.loaded_plugin_count = 0;
        runtime.failed_import_count = 1;
      },
    },
  ])("rejects $label", ({ mutate }) => {
    const runtime = runtimeDocument();
    mutate(runtime);

    expect(() => parsePluginRuntime(runtime)).toThrow(
      "Plugin runtime provider publication is inconsistent",
    );
  });

  test("rejects an unknown provider risk class", () => {
    const runtime = runtimeDocument();
    activeProvider(runtime).risk_class = "caller-defined";

    expect(() => parsePluginRuntime(runtime)).toThrow(
      "Provider risk class is invalid",
    );
  });

  test("accepts a descriptor-only provider with no registered handler claim", () => {
    const runtime = runtimeDocument();
    activeProvider(runtime).handler_registered = false;
    runtime.provider_handler_count = 0;
    runtimeLoadResult(runtime).provider_handler_ids = [];

    expect(() => parsePluginRuntime(runtime)).not.toThrow();
  });

  test("accepts 2,049 activated identities within the runtime inspection bounds", () => {
    const runtime = runtimeDocument();
    const additionalIdentities = Array.from({ length: 2_048 }, (_, index) => ({
      plugin_id: `ai.branespace.fixture${index}`,
      manifest_digest: DIGEST,
      runtime_artifact_revision: null,
    }));
    const additionalResults = additionalIdentities.map((identity) => ({
      plugin_id: identity.plugin_id,
      state: "skipped_no_runtime_entrypoint",
      detail: "no runtime entrypoint",
      provider_ids: [],
      provider_handler_ids: [],
    }));
    runtime.activated_plugins = [
      ...(runtime.activated_plugins as unknown[]),
      ...additionalIdentities,
    ];
    runtime.activated_plugin_count = 2_049;
    runtime.plugin_results = [
      ...(runtime.plugin_results as unknown[]),
      ...additionalResults,
    ];
    runtime.skipped_no_runtime_entrypoint_count = 2_048;
    const parsed = parsePluginRuntime(runtime);

    expect(parsed.activatedPlugins).toHaveLength(2_049);
  });

  test("rejects a runtime identity collection above 4,096 records", () => {
    const runtime = runtimeDocument();
    runtime.activated_plugins = Array.from({ length: 4_097 }, (_, index) => ({
      plugin_id: `ai.branespace.fixture${index}`,
      manifest_digest: DIGEST,
      runtime_artifact_revision: null,
    }));
    runtime.activated_plugin_count = 4_097;

    expect(() => parsePluginRuntime(runtime)).toThrow(
      "Activated plugin runtime identities is invalid",
    );
  });

  test("rejects returned sidecars above the exact UTF-8 byte ceiling", () => {
    const runtime = runtimeDocument();
    runtime.provider_contract_sidecars = runtimeSidecars(2_049, true);
    runtime.provider_contract_sidecar_count = 2_049;

    expect(() => parsePluginRuntime(runtime)).toThrow(
      "Provider contract sidecars exceed the runtime inspection byte bound",
    );
  });

  test("accepts backend-valid opaque provider, hook, and detail text", () => {
    const runtime = runtimeDocument();
    const opaqueProviderId = "Vendor::Provider/v1";
    const opaqueHookId = `Hook::${"x".repeat(300)}`;
    runtimeLoadResult(runtime).provider_ids = [opaqueProviderId];
    runtimeLoadResult(runtime).provider_handler_ids = [opaqueProviderId];
    runtimeLoadResult(runtime).detail = "x".repeat(2_000);
    activeProvider(runtime).provider_id = opaqueProviderId;
    runtime.app_lifecycle_hook_count = 1;
    runtime.app_lifecycle_hooks = [
      {
        hook_id: opaqueHookId,
        hook_plugin_id: "ai.branespace.example",
        signal_name: "app.lifecycle.ready",
      },
    ];
    runtime.app_lifecycle_ready_delivery = {
      signal_name: "app.lifecycle.ready",
      delivered_count: 1,
      skipped_count: 0,
      failed_count: 0,
      hook_results: [
        {
          hook_id: opaqueHookId,
          hook_plugin_id: "ai.branespace.example",
          signal_name: "app.lifecycle.ready",
          state: "delivered",
          detail: "x".repeat(2_000),
        },
      ],
    };

    expect(() => parsePluginRuntime(runtime)).not.toThrow();
  });

  test("accepts a manifest-valid plugin identity longer than 255 bytes", async () => {
    const documents = inventoryDocuments();
    const pluginId = `ai.${"x".repeat(300)}`;
    const list = documents["/api/v1/plugins"] as Record<string, unknown>;
    const preflight = documents["/api/v1/plugins/preflight"] as Record<
      string,
      unknown
    >;
    const runtime = runtimeDocument(documents);
    (list.entries as Record<string, unknown>[])[0].plugin_id = pluginId;
    (preflight.entries as Record<string, unknown>[])[0].plugin_id = pluginId;
    runtimeLoadResult(runtime).plugin_id = pluginId;
    activeProvider(runtime).provider_plugin_id = pluginId;
    (runtime.activated_plugins as Record<string, unknown>[])[0].plugin_id =
      pluginId;
    const operations = createPluginInventoryOperations(
      routeClient(async (path) => documents[path]),
    );

    await expect(operations.inspectPluginInventory()).resolves.toMatchObject({
      entries: [{ pluginId }],
    });
  });

  test("accepts a sidecar bound to its exact provider and activation", () => {
    const runtime = runtimeDocument();
    runtime.provider_contract_sidecars = runtimeSidecars(1);
    runtime.provider_contract_sidecar_count = 1;

    expect(() => parsePluginRuntime(runtime)).not.toThrow();
  });

  test.each([
    {
      label: "an orphan provider",
      mutate(runtime: Record<string, unknown>) {
        runtimeSidecar(runtime).provider_id = "ai.branespace.missing_provider";
      },
    },
    {
      label: "a mismatched provider owner",
      mutate(runtime: Record<string, unknown>) {
        runtimeSidecar(runtime).provider_plugin_id = "ai.branespace.other";
      },
    },
    {
      label: "a mismatched provider capability",
      mutate(runtime: Record<string, unknown>) {
        runtimeSidecar(runtime).capability_name = "model.embed";
        runtimeSidecar(runtime).contract_id = "model.embed.contract_0";
      },
    },
    {
      label: "a mismatched activation manifest",
      mutate(runtime: Record<string, unknown>) {
        runtimeSidecar(runtime).activated_manifest_digest = ARTIFACT_DIGEST;
      },
    },
    {
      label: "an orphan activation owner",
      mutate(runtime: Record<string, unknown>) {
        runtime.activated_plugins = [];
        runtime.activated_plugin_count = 0;
      },
    },
    {
      label: "a mismatched activation artifact",
      mutate(runtime: Record<string, unknown>) {
        runtimeSidecar(runtime).runtime_artifact_revision = DIGEST;
      },
    },
    {
      label: "an activation without an artifact revision",
      mutate(runtime: Record<string, unknown>) {
        (runtime.activated_plugins as Record<string, unknown>[])[0]
          .runtime_artifact_revision = null;
      },
    },
  ])("rejects a provider sidecar with $label", ({ mutate }) => {
    const runtime = runtimeDocument();
    runtime.provider_contract_sidecars = runtimeSidecars(1);
    runtime.provider_contract_sidecar_count = 1;
    mutate(runtime);

    expect(() => parsePluginRuntime(runtime)).toThrow(
      "Provider contract sidecar publication is inconsistent",
    );
  });

  test.each([
    {
      label: "list source errors",
      document: "/api/v1/plugins",
      count: "source_error_count",
    },
    {
      label: "list source conflicts",
      document: "/api/v1/plugins",
      count: "source_conflict_count",
    },
    {
      label: "preflight source errors",
      document: "/api/v1/plugins/preflight",
      count: "source_error_count",
    },
    {
      label: "preflight source conflicts",
      document: "/api/v1/plugins/preflight",
      count: "source_conflict_count",
    },
  ])("rejects incoherent $label arrays and counts", async ({ document, count }) => {
    const documents = inventoryDocuments();
    (documents[document] as Record<string, unknown>)[count] = 1;
    const operations = createPluginInventoryOperations(
      routeClient(async (path) => documents[path]),
    );

    await expect(operations.inspectPluginInventory()).rejects.toThrow(
      "source diagnostic counts are inconsistent",
    );
  });

  test.each([
    ["eligible_count", 0],
    ["blocked_count", 1],
    ["skipped_count", 1],
    ["lifecycle_record_count", 0],
  ])("rejects an incoherent preflight %s", async (field, count) => {
    const documents = inventoryDocuments();
    const preflight = documents["/api/v1/plugins/preflight"] as Record<
      string,
      unknown
    >;
    preflight[field] = count;
    const operations = createPluginInventoryOperations(
      routeClient(async (path) => documents[path]),
    );

    await expect(operations.inspectPluginInventory()).rejects.toThrow(
      "Plugin preflight counts are inconsistent",
    );
  });

  test("rejects an eligible preflight entry carrying blockers", async () => {
    const documents = inventoryDocuments();
    const preflight = documents["/api/v1/plugins/preflight"] as Record<
      string,
      unknown
    >;
    (preflight.entries as Record<string, unknown>[])[0].blockers = [
      {
        code: "required_capability_unavailable",
        detail: "missing provider",
      },
    ];
    const operations = createPluginInventoryOperations(
      routeClient(async (path) => documents[path]),
    );

    await expect(operations.inspectPluginInventory()).rejects.toThrow(
      "Plugin preflight state is inconsistent",
    );
  });

  test("rejects torn list and preflight projections", async () => {
    const documents = inventoryDocuments();
    const preflight = documents["/api/v1/plugins/preflight"] as Record<
      string,
      unknown
    >;
    preflight.source_roots = ["/different/plugins"];
    const operations = createPluginInventoryOperations(
      routeClient(async (path) => documents[path]),
    );

    await expect(operations.inspectPluginInventory()).rejects.toThrow(
      "Plugin inventory projections are inconsistent",
    );
  });

  test("rejects open-ended preflight documents", async () => {
    const documents = inventoryDocuments();
    const preflight = documents["/api/v1/plugins/preflight"] as Record<
      string,
      unknown
    >;
    preflight.unexpected_authority = true;
    const operations = createPluginInventoryOperations(
      routeClient(async (path) => documents[path]),
    );

    await expect(operations.inspectPluginInventory()).rejects.toThrow(
      "Core projection shape is invalid",
    );
  });

  test("rejects impossible source and lifecycle identities", async () => {
    const documents = inventoryDocuments();
    const list = documents["/api/v1/plugins"] as Record<string, unknown>;
    const entry = (list.entries as Record<string, unknown>[])[0];
    entry.installed = false;
    entry.enabled = false;
    const operations = createPluginInventoryOperations(
      routeClient(async (path) => documents[path]),
    );

    await expect(operations.inspectPluginInventory()).rejects.toThrow(
      "Plugin list lifecycle identity is inconsistent",
    );
  });
});

function runtimeDocument(
  documents: Record<string, unknown> = inventoryDocuments(),
): Record<string, unknown> {
  return documents["/api/v1/plugins/runtime"] as Record<string, unknown>;
}

function runtimeLoadResult(
  runtime: Record<string, unknown>,
): Record<string, unknown> {
  return (runtime.plugin_results as Record<string, unknown>[])[0];
}

function activeProvider(
  runtime: Record<string, unknown>,
): Record<string, unknown> {
  return (runtime.active_providers as Record<string, unknown>[])[0];
}

function runtimeSidecar(
  runtime: Record<string, unknown>,
): Record<string, unknown> {
  return (runtime.provider_contract_sidecars as Record<string, unknown>[])[0];
}

function runtimeSidecars(
  count: number,
  exceedByteBound = false,
): Record<string, unknown>[] {
  return Array.from({ length: count }, (_, index) => {
    const suffix = `_${index}`;
    const contractPrefix = "model.infer.";
    return {
      provider_id: PROVIDER_ID,
      provider_plugin_id: "ai.branespace.example",
      capability_name: "model.infer",
      activated_manifest_digest: DIGEST,
      runtime_artifact_revision: ARTIFACT_DIGEST,
      steward_plugin_id: "ai.branespace.contracts",
      contract_id: exceedByteBound
        ? `${contractPrefix}${"x".repeat(
            255 - contractPrefix.length - suffix.length,
          )}${suffix}`
        : `${contractPrefix}contract${suffix}`,
      contract_digest: DIGEST,
    };
  });
}

function inventoryDocuments(): Record<string, unknown> {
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
          plugin_id: "ai.branespace.example",
          name: "Example",
          version: "1.0.0",
          source_discovered: true,
          manifest_path: "/plugins/example/plugin.json",
          source_version: "1.0.0",
          source_manifest_digest: DIGEST,
          installed: true,
          lifecycle_version: "1.0.0",
          lifecycle_state: "enabled",
          enabled: true,
          activated: true,
          runtime_loaded: true,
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
          plugin_id: "ai.branespace.example",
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
      runtime_generation_id: RUNTIME_GENERATION_ID,
      source_roots: ["/plugins"],
      source_error_count: 0,
      source_conflict_count: 0,
      lifecycle_error: null,
      activation_error: null,
      loaded_plugin_count: 1,
      skipped_not_activated_count: 0,
      skipped_no_runtime_entrypoint_count: 0,
      failed_import_count: 0,
      failed_entrypoint_count: 0,
      failed_provider_validation_count: 0,
      active_provider_count: 1,
      provider_handler_count: 1,
      provider_contract_sidecar_count: 0,
      provider_contract_sidecar_omitted_count: 0,
      activated_plugin_count: 1,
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
          plugin_id: "ai.branespace.example",
          state: "loaded",
          detail: "runtime loaded",
          provider_ids: [PROVIDER_ID],
          provider_handler_ids: [PROVIDER_ID],
        },
      ],
      active_providers: [
        {
          provider_id: PROVIDER_ID,
          provider_plugin_id: "ai.branespace.example",
          capability_name: "model.infer",
          risk_class: "high",
          handler_registered: true,
        },
      ],
      provider_contract_sidecars: [],
      activated_plugins: [
        {
          plugin_id: "ai.branespace.example",
          manifest_digest: DIGEST,
          runtime_artifact_revision: ARTIFACT_DIGEST,
        },
      ],
      app_lifecycle_hooks: [],
    },
  };
}

function routeClient(get: TrustedRouteClient["get"]): TrustedRouteClient {
  return {
    get,
    post: vi.fn(),
    postBinary: vi.fn(),
    put: vi.fn(),
    delete: vi.fn(),
    postWithoutBody: vi.fn(),
  };
}
