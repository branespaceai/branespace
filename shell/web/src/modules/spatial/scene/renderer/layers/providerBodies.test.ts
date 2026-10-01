import * as THREE from "three";
import { afterEach, beforeEach, describe, expect, test, vi } from "vitest";
import { buildSpatialClusterLayout } from "../../geometry/spatialClusterLayout";
import { DARK_SPATIAL_PALETTE } from "../../geometry/spatialPalette";
import { fakeCanvasContext } from "../../semantics/fixtures.test.fixture";
import type { SpatialRendererProviderBody } from "../host/contracts";
import {
  SPATIAL_PROVIDER_NAME_PREFIX,
  createSpatialProviderBodies,
  egressTier,
  providerLabel,
  providerModelKey,
  providerPlate,
} from "./providerBodies";

function body(values: Partial<SpatialRendererProviderBody> = {}): SpatialRendererProviderBody {
  return {
    role: "leaf_model",
    providerId: "openai-provider",
    providerPluginId: "ai.branespace.provider.openai",
    modelId: "gpt",
    providerClass: "cloud_api",
    dataEgressClass: "external_provider",
    connectionTypeId: "openai.account",
    grantState: "active",
    ...values,
  };
}

function layout() {
  return buildSpatialClusterLayout([{
    key: "primary:one",
    id: "one",
    kind: "primary",
    sourceId: "conversation:one",
    sourceTitle: "One",
    sourceKind: "conversation",
  }], "sphere");
}

describe("egress classification", () => {
  test("maps Core's data-egress classes onto scene distance tiers", () => {
    expect(egressTier("none")).toBe("local");
    expect(egressTier("local_process")).toBe("local");
    expect(egressTier("local_network")).toBe("owned");
    expect(egressTier("user_owned_remote")).toBe("owned");
    expect(egressTier("external_provider")).toBe("external");
    expect(egressTier("delegated")).toBe("external");
    expect(egressTier("something_new")).toBe("external");
  });

  test("labels providers from their plugin id and states Core's facts verbatim", () => {
    expect(providerLabel("ai.branespace.provider.openai")).toBe("OpenAI");
    expect(providerLabel("com.example.acme")).toBe("Acme");
    const plate = providerPlate(body({ grantState: "missing" }));
    expect(plate.eyebrow).toBe("Model · external provider · authority missing");
    expect(plate.title).toBe("OpenAI");
    expect(plate.detail).toBe("gpt · cloud api");
    // A grant review reports no provider class; the plate states only the model.
    expect(providerPlate(body({ providerClass: null })).detail).toBe("gpt");
  });
});

describe("Spatial provider bodies", () => {
  beforeEach(() => {
    vi.spyOn(HTMLCanvasElement.prototype, "getContext").mockImplementation(
      () => fakeCanvasContext() as unknown as CanvasRenderingContext2D,
    );
  });
  afterEach(() => vi.restoreAllMocks());

  test("places bodies by egress tier and tethers only external providers", () => {
    const scene = new THREE.Scene();
    const bodies = createSpatialProviderBodies(scene);
    bodies.setPalette(DARK_SPATIAL_PALETTE);
    bodies.sync([
      body(),
      body({ role: "memory_embedding", providerId: "ollama-provider", providerPluginId: "ai.branespace.provider.ollama", modelId: "embed", providerClass: "local_runtime", dataEgressClass: "local_process" }),
      body({ role: "web_search", providerId: "lan-provider", modelId: "search", providerClass: "user_owned_remote_runtime", dataEgressClass: "local_network" }),
    ]);
    const plan = layout();
    const center = plan.sourceShell.center;
    const radius = plan.sourceShell.radius;

    bodies.updateLayout(plan, "reader");
    const external = scene.getObjectByName(`${SPATIAL_PROVIDER_NAME_PREFIX}leaf_model:openai-provider`)!;
    expect(external.visible).toBe(false);
    expect(bodies.fitPoints()).toEqual([]);

    bodies.updateLayout(plan, "sphere");
    const local = scene.getObjectByName(`${SPATIAL_PROVIDER_NAME_PREFIX}memory_embedding:ollama-provider`)!;
    const owned = scene.getObjectByName(`${SPATIAL_PROVIDER_NAME_PREFIX}web_search:lan-provider`)!;
    expect(external.visible).toBe(true);
    expect(local.position.distanceTo(center)).toBeCloseTo(1.46 * radius, 6);
    expect(owned.position.distanceTo(center)).toBeCloseTo(2.3 * radius, 6);
    expect(external.position.y).toBeGreaterThan(center.y + 1.5 * radius);
    expect(bodies.fitPoints()).toHaveLength(3);
    expect(scene.getObjectByName(`${SPATIAL_PROVIDER_NAME_PREFIX}tether:openai-provider`)!.visible).toBe(true);
    expect(scene.getObjectByName(`${SPATIAL_PROVIDER_NAME_PREFIX}tether:ollama-provider`)!.visible).toBe(false);
    const label = scene.getObjectByName(`${SPATIAL_PROVIDER_NAME_PREFIX}label:openai-provider`) as THREE.Mesh<THREE.PlaneGeometry, THREE.MeshBasicMaterial>;
    expect(label.material.map).toBeInstanceOf(THREE.CanvasTexture);

    const target = new THREE.Vector3();
    expect(bodies.positionOf("openai-provider", "gpt", target)).toBe(true);
    expect(target.equals(external.position)).toBe(true);
    expect(bodies.positionOf("unknown", "gpt", target)).toBe(false);
    bodies.dispose();
    expect(scene.children).toEqual([]);
  });

  test("lights and pulses only the provider a live turn is bound to", () => {
    const scene = new THREE.Scene();
    const camera = new THREE.PerspectiveCamera(48, 1, 0.1, 100);
    camera.position.set(0, 0, 20);
    camera.updateMatrixWorld();
    const bodies = createSpatialProviderBodies(scene);
    bodies.sync([body(), body({ providerId: "other-provider", modelId: "other" })]);
    const plan = layout();
    bodies.updateLayout(plan, "sphere");
    const pulse = scene.getObjectByName(`${SPATIAL_PROVIDER_NAME_PREFIX}pulse:openai-provider`)!;
    const otherPulse = scene.getObjectByName(`${SPATIAL_PROVIDER_NAME_PREFIX}pulse:other-provider`)!;
    const glow = scene.getObjectByName(`${SPATIAL_PROVIDER_NAME_PREFIX}glow:openai-provider`)!;
    expect(pulse.visible).toBe(false);

    bodies.setActiveProviders(new Set([providerModelKey("openai-provider", "gpt")]));
    expect(pulse.visible).toBe(true);
    expect(otherPulse.visible).toBe(false);
    expect(glow.scale.x).toBeGreaterThan(2);
    bodies.update(0.7, camera, true);
    const bodyPosition = scene.getObjectByName(`${SPATIAL_PROVIDER_NAME_PREFIX}leaf_model:openai-provider`)!.position;
    const travelled = pulse.position.distanceTo(plan.sourceShell.center);
    expect(travelled).toBeGreaterThan(0);
    expect(travelled).toBeLessThan(bodyPosition.distanceTo(plan.sourceShell.center));
    expect(glow.quaternion.angleTo(camera.quaternion)).toBeLessThan(1e-6);

    bodies.setActiveProviders(new Set());
    expect(pulse.visible).toBe(false);
    expect(glow.scale.x).toBeLessThan(2);
    bodies.dispose();
  });
});
