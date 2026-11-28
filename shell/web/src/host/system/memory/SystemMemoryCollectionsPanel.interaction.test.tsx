import { render } from "solid-js/web";
import { afterEach, expect, test, vi } from "vitest";
import { chooseProfileOption, profileControl } from "../profiles/configuration/profileTestControls";
import {
  SystemMemoryCollectionsPanel,
  embeddingSelectorPath,
} from "./SystemMemoryCollectionsPanel";
import type {
  MemoryRebuildOperations,
  MemoryRebuildPreview,
} from "../../../contracts/memory/memoryRebuild";
import type {
  PluginSettingsOperations,
  PluginSettingsSnapshot,
} from "../../../contracts/plugins/pluginSettings";

let dispose: (() => void) | undefined;
afterEach(() => {
  dispose?.();
  document.body.replaceChildren();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});
const JOB = "d2712d08-83bb-4c7e-92a4-b22d04b495c9";
const DIGEST = `sha256:${"a".repeat(64)}`;
const preview: MemoryRebuildPreview = {
  resultState: "ready",
  approvalDigest: DIGEST,
  sourceModelId: "old",
  targetModelId: "new",
  targetProviderId: "cloud.embedding",
  externalEgress: true,
  jobId: null,
  jobState: null,
  latestJobId: null,
};
const saved: PluginSettingsSnapshot = {
  pluginId: "memory.plugin",
  pluginVersion: "1",
  manifestDigest: DIGEST,
  revision: "revision-1",
  createdAt: "now",
  updatedAt: "now",
  settings: {
    retain: "keep",
    vectors: { provider_id: "cloud.embedding", model_id: "new" },
  },
};
function setup(result: MemoryRebuildPreview = preview) {
  const operations: MemoryRebuildOperations = {
    previewMemoryRebuild: vi.fn().mockResolvedValue(result),
    startMemoryRebuild: vi
      .fn()
      .mockResolvedValue({
        ...preview,
        resultState: "queued",
        jobId: JOB,
        jobState: "queued",
      }),
    memoryRebuildStatus: vi
      .fn()
      .mockResolvedValue({
        jobId: JOB,
        jobState: "running",
        authorizationState: "active",
      }),
    cancelMemoryRebuild: vi.fn().mockResolvedValue(undefined),
  };
  const settings: PluginSettingsOperations = {
    listPluginSettings: vi
      .fn()
      .mockResolvedValue({ limit: 100, returnedCount: 1, snapshots: [saved] }),
    replacePluginSettings: vi.fn().mockResolvedValue(saved),
  };
  const container = document.createElement("div");
  document.body.append(container);
  dispose = render(
    () => (
      <SystemMemoryCollectionsPanel
        collections={[
          {
            pluginId: "memory.plugin",
            providerId: "memory.rebuild",
            scopeId: "default",
            profileNames: ["My agent"],
          },
        ]}
        operations={operations}
        settings={settings}
        settingsCatalog={{
          activatedPluginCount: 1,
          settingsSchemaCount: 1,
          connectionTypeCount: 0,
          lifecycleError: null,
          activationError: null,
          connectionTypes: [],
          schemas: [
            {
              pluginId: "memory.plugin",
              schema: {
                properties: {
                  vectors: {
                    "x-branespace-options": {
                      kind: "capability-model-selector",
                      capability: "model.embed",
                      cardinality: "one",
                    },
                  },
                },
              },
            },
          ],
        }}
        embeddingProfiles={[
          {
            presetId: "embedding-profile",
            displayName: "OpenAI",
            embeddingModelId: "text-embedding-3-small",
            embeddingProviderId: "openai.embed",
            embeddingProviderPluginId: "openai",
            revision: "r1",
            availability: "available",
            availabilityReason: null,
            resolvedVectorSpaceDigest: DIGEST,
          },
        ]}
      />
    ),
    container,
  );
  return { operations, settings, container };
}
function button(label: string) {
  const found = [...document.querySelectorAll("button")].find(
    (node) => node.textContent === label,
  );
  expect(found).toBeDefined();
  return found!;
}
test("compatible collection needs no rebuild or setting changes", async () => {
  const { operations, settings, container } = setup({
    ...preview,
    resultState: "compatible",
  });
  await vi.waitFor(() =>
    expect(container.textContent).toContain("no rebuild is needed"),
  );
  expect(container.textContent).toContain("default");
  expect(container.textContent).not.toContain("Approve and rebuild collection");
  expect(operations.startMemoryRebuild).not.toHaveBeenCalled();
  expect(settings.replacePluginSettings).not.toHaveBeenCalled();
});
test("one approval carries the exact collection, target preview and saved revision", async () => {
  const { operations, container } = setup();
  await vi.waitFor(() =>
    expect(container.textContent).toContain("Approve and rebuild collection"),
  );
  expect(container.textContent).toContain("sends the learned memories");
  button("Approve and rebuild collection").click();
  await vi.waitFor(() =>
    expect(container.textContent).toContain("Rebuild: running"),
  );
  expect(operations.startMemoryRebuild).toHaveBeenCalledTimes(1);
  expect(operations.startMemoryRebuild).toHaveBeenCalledWith({
    memoryProviderId: "memory.rebuild",
    memoryScopeId: "default",
    expectedSettingsRevision: "revision-1",
    approvalDigest: DIGEST,
    actionId: expect.any(String),
  });
});
test("reload finds the durable running job and cancellation uses its identity", async () => {
  const { operations, container } = setup({ ...preview, latestJobId: JOB });
  await vi.waitFor(() =>
    expect(container.textContent).toContain("Rebuild: running"),
  );
  expect(container.textContent).not.toContain("Approve and rebuild collection");
  button("Cancel rebuild").click();
  await vi.waitFor(() =>
    expect(operations.cancelMemoryRebuild).toHaveBeenCalledWith(
      JOB,
      expect.any(String),
    ),
  );
});
test("applying a saved embedding profile follows the SDK selector and preserves other settings", async () => {
  const { settings, container } = setup();
  await vi.waitFor(() =>
    expect(container.textContent).toContain("Approve and rebuild collection"),
  );
  const select = profileControl(container, "Embedding profile for Memory");
  expect(select.textContent).toContain("Keep current embedding model");
  chooseProfileOption(select, "embedding-profile");
  button("Use embedding profile for Memory").click();
  await vi.waitFor(() =>
    expect(settings.replacePluginSettings).toHaveBeenCalledWith({
      pluginId: "memory.plugin",
      expectedRevision: "revision-1",
      settings: {
        retain: "keep",
        vectors: {
          provider_id: "openai.embed",
          model_id: "text-embedding-3-small",
        },
      },
    }),
  );
});
test("uncertain start reuses its original idempotency key", async () => {
  const { operations, container } = setup();
  vi.mocked(operations.startMemoryRebuild).mockRejectedValueOnce(
    new Error("network"),
  );
  await vi.waitFor(() =>
    expect(container.textContent).toContain("Approve and rebuild collection"),
  );
  button("Approve and rebuild collection").click();
  await vi.waitFor(() =>
    expect(container.textContent).toContain("Check the previous start"),
  );
  button("Check the previous start").click();
  await vi.waitFor(() =>
    expect(container.textContent).toContain("Rebuild: running"),
  );
  const calls = vi.mocked(operations.startMemoryRebuild).mock.calls;
  expect(calls).toHaveLength(2);
  expect(calls[0]).toEqual(calls[1]);
});
test("ambiguous embedding selector schemas do not allow a guessed settings write", () => {
  const selector = {
    "x-branespace-options": {
      kind: "capability-model-selector",
      capability: "model.embed",
      cardinality: "one",
    },
  };
  expect(
    embeddingSelectorPath({
      properties: { first: selector, second: selector },
    }),
  ).toBeUndefined();
});

test("paused rebuild explains why it stopped, refreshes after cancel, and allows starting a fresh rebuild", async () => {
  const FRESH_JOB = "11111111-2222-4333-8444-555555555555";
  const onChanged = vi.fn();
  const operations: MemoryRebuildOperations = {
    previewMemoryRebuild: vi.fn().mockResolvedValue({ ...preview, latestJobId: JOB }),
    startMemoryRebuild: vi.fn().mockResolvedValue({
      ...preview,
      resultState: "queued",
      jobId: FRESH_JOB,
      jobState: "queued",
    }),
    memoryRebuildStatus: vi.fn().mockResolvedValue({
      jobId: JOB,
      jobState: "running",
      authorizationState: "active",
      pausedReason: "outcome_unconfirmed",
    }),
    cancelMemoryRebuild: vi.fn().mockResolvedValue(undefined),
  };
  const settings: PluginSettingsOperations = {
    listPluginSettings: vi
      .fn()
      .mockResolvedValue({ limit: 100, returnedCount: 1, snapshots: [saved] }),
    replacePluginSettings: vi.fn().mockResolvedValue(saved),
  };
  const container = document.createElement("div");
  document.body.append(container);
  dispose = render(
    () => (
      <SystemMemoryCollectionsPanel
        collections={[
          {
            pluginId: "memory.plugin",
            providerId: "memory.rebuild",
            scopeId: "default",
            profileNames: ["Default agent"],
          },
          {
            pluginId: "memory.plugin",
            providerId: "memory.rebuild",
            scopeId: "research",
            profileNames: ["Research agent"],
          },
        ]}
        collectionRequest={{
          id: 1,
          target: {
            pluginId: "memory.plugin",
            providerId: "memory.rebuild",
            scopeId: "research",
            jobId: JOB,
          },
        }}
        operations={operations}
        settings={settings}
        embeddingProfiles={[]}
        onChanged={onChanged}
      />
    ),
    container,
  );

  await vi.waitFor(() =>
    expect(container.textContent).toContain("Rebuild: paused (embedding outcome unconfirmed)."),
  );
  expect(operations.previewMemoryRebuild).toHaveBeenCalledWith({
    memoryProviderId: "memory.rebuild",
    memoryScopeId: "research",
    expectedSettingsRevision: "revision-1",
  });
  expect(container.textContent).toContain("will not repeat model work automatically");
  expect(container.querySelector('[role="progressbar"]')).toBeNull();
  expect(container.textContent).not.toContain("Approve and rebuild collection");

  vi.mocked(operations.memoryRebuildStatus).mockResolvedValueOnce({
    jobId: JOB,
    jobState: "cancelled",
    authorizationState: "invalidated",
    pausedReason: null,
  });
  vi.mocked(operations.previewMemoryRebuild).mockResolvedValueOnce({
    ...preview,
    latestJobId: JOB,
  });

  button("Cancel rebuild").click();
  await vi.waitFor(() =>
    expect(container.textContent).toContain("Approve and rebuild collection"),
  );
  expect(operations.cancelMemoryRebuild).toHaveBeenCalledWith(JOB, expect.any(String));
  expect(onChanged).toHaveBeenCalledTimes(1);
  expect(container.textContent).toContain("Rebuild: cancelled.");

  vi.mocked(operations.memoryRebuildStatus).mockResolvedValueOnce({
    jobId: FRESH_JOB,
    jobState: "completed",
    authorizationState: "invalidated",
    pausedReason: null,
  });
  vi.mocked(operations.previewMemoryRebuild).mockResolvedValueOnce({
    ...preview,
    resultState: "compatible",
    sourceModelId: "new",
    latestJobId: FRESH_JOB,
  });

  button("Approve and rebuild collection").click();
  await vi.waitFor(() =>
    expect(container.textContent).toContain("no rebuild is needed"),
  );
  expect(operations.startMemoryRebuild).toHaveBeenCalledWith({
    memoryProviderId: "memory.rebuild",
    memoryScopeId: "research",
    expectedSettingsRevision: "revision-1",
    approvalDigest: DIGEST,
    actionId: expect.any(String),
  });
  expect(container.textContent).toContain("Rebuild: completed.");
  expect(onChanged).toHaveBeenCalledTimes(2);
});
