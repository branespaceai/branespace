import { describe, expect, test } from "vitest";

// Install the shared Three.js mocks before importing the renderer.
import {
  drainFrames,
  frameCallbacks,
  mockRect,
  rect,
  rendererState,
} from "./threeRenderer.test.fixture";
import * as THREE from "three";
import type { SpatialRendererPrimary, SpatialRendererProjection, SpatialRendererTurn } from "./contracts";
import { LIVE_RESULT_PRIMARY_ID } from "../layers/runGyroscope";
import { ARC_SEGMENTS } from "../layers/sceneGeometry";
import { mountThreeSpatialRenderer } from "./threeRenderer";

function turn(values: Partial<SpatialRendererTurn> = {}): SpatialRendererTurn {
  return {
    turnId: "turn-live",
    state: "running",
    submittedMessageBraneId: "u1",
    outputMessageBraneId: null,
    modelProviderId: "openai-provider",
    modelProviderPluginId: "ai.branespace.provider.openai",
    modelId: "gpt",
    startedAt: null,
    terminalAt: null,
    attachmentCount: 0,
    outputArtifactCount: 0,
    acquiredArtifactCount: 0,
    providerFailureCode: null,
    toolActivity: [],
    awaitingApproval: false,
    ...values,
  };
}

describe("ThreeSpatialRenderer run and provenance layers", () => {
  test("keeps frames alive for a live run, settles once it completes, and threads a hovered reply", async () => {
    const container = document.createElement("div");
    mockRect(container, rect(0, 0, 1000, 600));
    const reader = document.createElement("main");
    mockRect(reader, rect(100, 60, 800, 480));
    const composer = document.createElement("form");
    mockRect(composer, rect(350, 470, 300, 110));
    const makePrimary = (
      id: string,
      role: "user" | "assistant",
      top: number,
      braneId?: string,
    ): SpatialRendererPrimary => {
      const element = document.createElement("article");
      mockRect(element, rect(400, top, 200, 90));
      const cardElement = document.createElement("button");
      Object.defineProperties(cardElement, {
        offsetWidth: { configurable: true, value: 220 },
        offsetHeight: { configurable: true, value: 100 },
      });
      container.append(element, cardElement);
      return { id, braneId, turnId: braneId === undefined ? undefined : "turn-live", role, title: id, summary: "", element, cardElement };
    };
    const prompt = makePrimary("prompt", "user", 120, "u1");
    const liveResult = makePrimary(LIVE_RESULT_PRIMARY_ID, "assistant", 260);
    container.append(reader, composer);
    document.body.append(container);
    const renderer = await mountThreeSpatialRenderer(container, {});
    const project = (primary: readonly SpatialRendererPrimary[], turns: readonly SpatialRendererTurn[]): SpatialRendererProjection => ({
      readerRoot: reader,
      composerRoot: composer,
      primary,
      turns,
      bodies: [{
        role: "leaf_model",
        providerId: "openai-provider",
        providerPluginId: "ai.branespace.provider.openai",
        modelId: "gpt",
        providerClass: "cloud_api",
        dataEgressClass: "external_provider",
        connectionTypeId: "openai.account",
        grantState: "active",
      }],
    });

    renderer?.syncProjection(project([prompt, liveResult], [turn()]));
    renderer?.setMode("sphere");
    expect(drainFrames(frameCallbacks)).toBe(300);
    expect(frameCallbacks.size).toBeGreaterThan(0);
    const scene = rendererState.gpuScenes.at(-1) as THREE.Scene;
    const gyroscope = scene.getObjectByName("spatial-run:turn-live")!;
    expect(gyroscope.visible).toBe(true);
    const globe = scene.getObjectByName("spatial-source-globe-surface")!;
    const body = scene.getObjectByName("spatial-provider:leaf_model:openai-provider")!;
    expect(body.visible).toBe(true);
    expect(body.position.y).toBeGreaterThan(globe.position.y + 1.5 * globe.scale.x);
    expect(scene.getObjectByName("spatial-provider:pulse:openai-provider")!.visible).toBe(true);

    const reply = makePrimary("reply", "assistant", 260, "a1");
    renderer?.syncProjection(project(
      [prompt, reply],
      [turn({ state: "completed", outputMessageBraneId: "a1" })],
    ));
    expect(drainFrames(frameCallbacks)).toBeLessThan(300);
    expect(frameCallbacks.size).toBe(0);
    expect(scene.getObjectByName("spatial-run:turn-live")).toBeUndefined();
    expect(scene.getObjectByName("spatial-provider:pulse:openai-provider")!.visible).toBe(false);

    renderer?.setInteraction({ hoveredPrimaryId: "reply" });
    drainFrames(frameCallbacks);
    const threads = scene.getObjectByName("spatial-provenance:threads") as THREE.LineSegments;
    expect(threads.visible).toBe(true);
    expect(threads.geometry.drawRange.count).toBe(2 * ARC_SEGMENTS * 2);
    expect(Number(prompt.cardElement.style.opacity)).toBeGreaterThan(0.9);

    renderer?.setInteraction({});
    drainFrames(frameCallbacks);
    expect(threads.visible).toBe(false);
    renderer?.dispose();
  });
});
