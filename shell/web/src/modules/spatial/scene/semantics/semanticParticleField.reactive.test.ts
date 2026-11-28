import * as THREE from "three";
import { afterEach, beforeEach, describe, expect, test, vi } from "vitest";
import { DomAnchorProvider } from "../geometry/domAnchorProvider";
import { SemanticParticleField } from "./semanticParticleField";
import { EDGE_ARC_SEGMENTS as SEG } from "./semanticRelationEdges";
import {
  cloneAnchor,
  fakeCanvasContext,
  messageAnchor,
  mockRect,
  palette,
  rect,
} from "./fixtures.test.fixture";

function brightness(colors: THREE.BufferAttribute | THREE.InterleavedBufferAttribute, vertex: number): number {
  return colors.getX(vertex) + colors.getY(vertex) + colors.getZ(vertex);
}

/** The vertex at an arc's anchor end (first) or satellite end (last). */
const anchorEnd = (edge: number) => edge * SEG * 2;
const satelliteEnd = (edge: number) => edge * SEG * 2 + SEG * 2 - 1;

function mountField(routeLayer?: THREE.Group) {
  const scene = new THREE.Scene();
  const camera = new THREE.PerspectiveCamera(48, 2, 0.1, 100);
  camera.position.set(0, 0, 4);
  camera.lookAt(0, 0, -5.3);
  camera.updateProjectionMatrix();
  camera.updateMatrixWorld();
  const canvas = document.createElement("canvas");
  mockRect(canvas, rect(0, 0, 1000, 500));
  const coordinates = new DomAnchorProvider(camera, canvas);
  const field = new SemanticParticleField(scene, camera, canvas, coordinates, routeLayer);
  const anchorA = { ...messageAnchor(), id: "message-a" };
  const shift = new THREE.Vector3(4, 0, -1);
  const anchorB = {
    ...cloneAnchor(anchorA),
    id: "message-b",
    world: anchorA.world.clone().add(shift),
    leftWorld: anchorA.leftWorld.clone().add(shift),
    rightWorld: anchorA.rightWorld.clone().add(shift),
    centerWorld: anchorA.centerWorld.clone().add(shift),
  };
  field.sync(
    [
      { id: "shared", type: "Related response", title: "Shared neighbor", summary: "Two messages" },
      { id: "other", type: "Related question", title: "Other neighbor", summary: "Message B only", sourceKind: "module" },
    ],
    [
      { anchorId: "message-a", satelliteId: "shared", similarity: 0.96, rank: 1 },
      { anchorId: "message-b", satelliteId: "shared", similarity: 0.92, rank: 2 },
      { anchorId: "message-b", satelliteId: "other", similarity: 0.84, rank: 3 },
    ],
  );
  field.setMode("sphere");
  field.setAnchors(new Map([[anchorA.id, anchorA], [anchorB.id, anchorB]]));
  field.setInteraction({});
  field.update(1 / 60, true);
  return { scene, field, anchorA, anchorB };
}

describe("semanticParticleField reactive particles", () => {
  beforeEach(() => {
    vi.spyOn(HTMLCanvasElement.prototype, "getContext").mockImplementation(
      () => fakeCanvasContext() as unknown as CanvasRenderingContext2D,
    );
  });

  afterEach(() => vi.restoreAllMocks());

  test("draws active routes on the supplied overlay and removes only its own objects on disposal", () => {
    const layer = new THREE.Group();
    const sibling = new THREE.Group();
    layer.add(sibling);
    const { scene, field } = mountField(layer);
    field.setInteraction({ hoveredSatelliteId: "shared" });
    field.update(1 / 60, false);
    for (const name of ["semantic-relation-edges", "semantic-relation-endpoints", "semantic-relation-pulses", "semantic-satellite-reticle"]) {
      expect(scene.getObjectByName(name)).toBeUndefined();
      expect(layer.getObjectByName(name)?.visible).toBe(true);
    }
    expect(scene.getObjectByName("semantic-satellite:shared")?.visible).toBe(true);
    field.dispose();
    expect(layer.children).toEqual([sibling]);
  });

  test("flickers a particle once when its content is rebuilt, never on a still frame", () => {
    const { scene, field } = mountField();
    const shared = scene.getObjectByName("semantic-satellite:shared") as THREE.Mesh<THREE.PlaneGeometry, THREE.MeshBasicMaterial>;
    const relations = [
      { anchorId: "message-a", satelliteId: "shared", similarity: 0.96, rank: 1 },
      { anchorId: "message-b", satelliteId: "other", similarity: 0.84, rank: 3 },
    ];
    const sync = (title: string) => field.sync(
      [
        { id: "shared", type: "Related response", title, summary: "Two messages" },
        { id: "other", type: "Related question", title: "Other neighbor", summary: "Message B only" },
      ],
      relations,
    );
    sync("Shared neighbor");
    field.update(1 / 60, false);
    expect(shared.material.color.r).toBe(1);
    sync("Shared neighbor, revised");
    field.update(1 / 60, false);
    expect(shared.material.color.r).toBeGreaterThan(1.5);
    field.update(0.5, false);
    expect(shared.material.color.r).toBe(1);
    sync("Shared neighbor, revised again");
    field.update(1 / 60, true);
    expect(shared.material.color.r).toBe(1);
  });

  test("thins the far end of an edge that sits well beyond the hovered end", () => {
    const { scene, field, anchorA, anchorB } = mountField();
    const away = new THREE.Vector3(0, 0, -60);
    field.setAnchors(new Map([
      [anchorA.id, anchorA],
      [anchorB.id, {
        ...cloneAnchor(anchorB),
        world: anchorB.world.clone().add(away),
        leftWorld: anchorB.leftWorld.clone().add(away),
        rightWorld: anchorB.rightWorld.clone().add(away),
        centerWorld: anchorB.centerWorld.clone().add(away),
      }],
    ]));
    field.update(1 / 60, true);
    field.setInteraction({ hoveredSatelliteId: "shared" });
    field.update(1 / 60, true);
    const edges = scene.getObjectByName("semantic-relation-edges") as THREE.LineSegments;
    const colors = edges.geometry.getAttribute("color");
    expect(edges.geometry.drawRange.count).toBe(2 * SEG * 2);
    // Edge order follows the relations: [a→shared], [b→shared]; the anchor
    // ends are vertices 0 and 2, and the deep one carries less light.
    expect(brightness(colors, anchorEnd(1))).toBeLessThan(brightness(colors, anchorEnd(0)) * 0.6);
    expect(brightness(colors, satelliteEnd(1))).toBeCloseTo(brightness(colors, satelliteEnd(0)), 9);
  });

  test("lights edges from the hovered end and scans a pulse toward the other end", () => {
    const { scene, field, anchorA } = mountField();
    const edges = scene.getObjectByName("semantic-relation-edges") as THREE.LineSegments;
    const pulses = scene.getObjectByName("semantic-relation-pulses") as THREE.LineSegments;
    const shared = scene.getObjectByName("semantic-satellite:shared") as THREE.Mesh;
    expect(pulses.visible).toBe(false);

    field.setInteraction({ hoveredSatelliteId: "shared" });
    field.update(1 / 60, false);
    const colors = edges.geometry.getAttribute("color");
    expect(edges.visible).toBe(true);
    expect(edges.geometry.drawRange.count).toBe(2 * SEG * 2);
    // Vertex order is [anchor, satellite]; the hovered satellite is the bright end.
    expect(brightness(colors, satelliteEnd(0))).toBeGreaterThan(brightness(colors, anchorEnd(0)));
    expect(pulses.visible).toBe(true);
    expect(pulses.geometry.drawRange.count).toBe(4);
    const positions = pulses.geometry.getAttribute("position");
    // The pulse leaves the hovered particle and travels toward its anchor.
    const head = new THREE.Vector3(positions.getX(1), positions.getY(1), positions.getZ(1));
    const first = head.distanceTo(shared.position);
    field.update(0.25, false);
    const later = new THREE.Vector3(positions.getX(1), positions.getY(1), positions.getZ(1));
    expect(later.distanceTo(shared.position)).toBeGreaterThan(first);
    expect(later.distanceTo(anchorA.world)).toBeLessThan(head.distanceTo(anchorA.world));
    // Use alpha for the tail so its darkening never paints over a light canvas.
    const pulseColors = pulses.geometry.getAttribute("color");
    expect((pulses.material as THREE.LineBasicMaterial).blending).toBe(THREE.NormalBlending);
    expect(pulseColors.itemSize).toBe(4);
    for (const vertex of [0, 2]) {
      expect(pulseColors.getW(vertex)).toBe(0);
      expect(pulseColors.getW(vertex + 1)).toBe(1);
      expect(brightness(pulseColors, vertex)).toBeCloseTo(brightness(pulseColors, vertex + 1));
    }
    expect(brightness(pulseColors, 1)).toBeGreaterThan(brightness(colors, satelliteEnd(0)) * 2);

    // A still frame keeps the lit edge but shows no moving pulse.
    field.update(1 / 60, true);
    expect(edges.visible).toBe(true);
    expect(pulses.visible).toBe(false);

    // Hovering a message lights its edges from the message end instead.
    field.setInteraction({ hoveredPrimaryId: "message-b" });
    field.update(1 / 60, false);
    expect(edges.geometry.drawRange.count).toBe(2 * SEG * 2);
    expect(brightness(colors, anchorEnd(0))).toBeGreaterThan(brightness(colors, satelliteEnd(0)));
    expect(pulses.visible).toBe(true);

    field.setInteraction({});
    field.update(1 / 60, false);
    expect(edges.visible).toBe(false);
    expect(pulses.visible).toBe(false);
    field.dispose();
    expect(scene.getObjectByName("semantic-relation-pulses")).toBeUndefined();
  });

  test("snaps a bracket reticle onto the hovered, else selected, particle and settles", () => {
    const { scene, field } = mountField();
    const reticle = scene.getObjectByName("semantic-satellite-reticle") as THREE.LineSegments;
    const shared = scene.getObjectByName("semantic-satellite:shared") as THREE.Mesh;
    const other = scene.getObjectByName("semantic-satellite:other") as THREE.Mesh;
    expect(reticle.visible).toBe(false);
    // Four bracket corners, then the tick a record wears.
    expect(reticle.geometry.getAttribute("position").count).toBe(18);

    field.setInteraction({ hoveredSatelliteId: "shared" });
    expect(field.update(1 / 60, false)).toBe(true);
    expect(reticle.visible).toBe(true);
    expect(reticle.position.distanceTo(shared.position)).toBeLessThan(1e-6);
    expect(reticle.quaternion.angleTo(shared.quaternion)).toBeLessThan(1e-6);
    const landing = reticle.scale.x;
    let frames = 0;
    let moving = true;
    while (moving && frames < 120) {
      moving = field.update(1 / 60, false);
      frames += 1;
    }
    // The snap comes from outside and lands with the particle's own hover
    // spring; once settled nothing asks for more frames: the scan pulse rides
    // frames other motion (or the heartbeat) already requested.
    expect(frames).toBeLessThan(120);
    expect(reticle.scale.x).toBeLessThan(landing);
    expect(reticle.scale.x).toBeGreaterThan(shared.scale.x * 2.15);
    expect(field.update(1 / 60, false)).toBe(false);

    // Selection keeps a reticle when nothing is hovered; hover wins over it.
    field.setInteraction({ selectedSatelliteId: "other" });
    field.update(1 / 60, true);
    expect(reticle.visible).toBe(true);
    expect(reticle.position.distanceTo(other.position)).toBeLessThan(1e-6);
    // A module's record opens a dialog, so its bracket wears the tick.
    expect(reticle.geometry.drawRange.count).toBe(18);
    field.setInteraction({ selectedSatelliteId: "other", hoveredSatelliteId: "shared" });
    field.update(1 / 60, true);
    expect(reticle.position.distanceTo(shared.position)).toBeLessThan(1e-6);
    expect(reticle.geometry.drawRange.count).toBe(16);

    field.setInteraction({ selectedSatelliteId: "other", hoveredSatelliteId: "removed" });
    field.update(1 / 60, true);
    expect(reticle.visible).toBe(true);
    expect(reticle.position.distanceTo(other.position)).toBeLessThan(1e-6);
    expect(reticle.geometry.drawRange.count).toBe(18);

    field.setMode("reader");
    field.update(1 / 60, true);
    expect(reticle.visible).toBe(false);
    field.dispose();
  });

  test("draws each exact selected and hovered link once and retires its marks with its endpoints", () => {
    const { scene, field, anchorA, anchorB } = mountField();
    field.setPalette(palette({ selected: "#ff8844", hover: "#3399ff" }));
    const edges = scene.getObjectByName("semantic-relation-edges") as THREE.LineSegments;
    const points = scene.getObjectByName("semantic-relation-endpoints") as THREE.Mesh;
    const pulses = scene.getObjectByName("semantic-relation-pulses") as THREE.LineSegments;
    const pairs = () => edges.geometry.drawRange.count / (2 * SEG);
    const swatch = (edge: number) => new THREE.Vector3().fromBufferAttribute(
      edges.geometry.getAttribute("color"), anchorEnd(edge)).normalize();
    const direction = (color: string) => new THREE.Vector3(...new THREE.Color(color).toArray()).normalize();
    field.setInteraction({ selectedSatelliteId: "shared", hoveredSatelliteId: "other" });
    field.update(1 / 60, false);
    expect(pairs()).toBe(3);
    expect(swatch(0).distanceTo(direction("#ff8844"))).toBeLessThan(1e-6);
    expect(swatch(1).distanceTo(direction("#ff8844"))).toBeLessThan(1e-6);
    expect(swatch(2).distanceTo(direction("#3399ff"))).toBeLessThan(1e-6);
    expect(points.visible).toBe(true);
    expect(pulses.geometry.drawRange.count).toBe(2);

    field.setInteraction({ selectedSatelliteId: "shared", hoveredPrimaryId: anchorB.id });
    field.update(1 / 60, true);
    expect(pairs()).toBe(3);
    expect(swatch(1).distanceTo(direction("#ff8844"))).toBeLessThan(1e-6);
    expect(pulses.visible).toBe(false);
    field.setInteraction({ selectedSatelliteId: "shared", sourceFocusActive: true });
    field.update(1 / 60, true);
    expect([edges.visible, points.visible]).toEqual([false, false]);
    field.setInteraction({ selectedSatelliteId: "shared" });
    field.setAnchors(new Map([[anchorA.id, anchorA]]));
    field.update(1 / 60, true);
    expect(pairs()).toBe(1);
    for (let i = 0; i < 10; i++) field.update(1 / 60, false);
    expect(pulses.visible).toBe(false);
    field.setMode("reader");
    field.setInteraction({ selectedSatelliteId: "shared", hoveredSatelliteId: "other" });
    field.update(1 / 60, false);
    expect([pairs(), edges.visible, points.visible, pulses.visible]).toEqual([0, false, false, false]);
    field.setMode("sphere");
    field.update(1 / 60, true);
    expect(pairs()).toBe(1);
    field.sync([], []);
    field.update(1 / 60, false);
    expect([pairs(), edges.visible, points.visible, pulses.visible]).toEqual([0, false, false, false]);
    field.dispose();
  });
});
