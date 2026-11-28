import { EDGE_ARC_SEGMENTS } from "./semanticRelationEdges";
import * as THREE from "three";
import {
  afterEach,
  beforeEach,
  describe,
  expect,
  test,
  vi,
} from "vitest";
import {
  DomAnchorProvider,
} from "../geometry/domAnchorProvider";
import {
  MAX_READER_SEMANTIC_CARDS_PER_CLUSTER,
} from "./semanticRelations";
import {
  MAX_READER_ARTIFACT_OVERLAP_RATIO,
} from "./readerSemanticLayout";
import {
  SemanticParticleField,
} from "./semanticParticleField";
import {
  messageAnchor,
  cloneAnchor,
  projectedAnchor,
  projectedBounds,
  contains,
  intersects,
  overlapRatio,
  edgeColorPeak,
  fakeCanvasContext,
  mockRect,
  rect,
} from "./fixtures.test.fixture";

describe("semanticParticleField", () => {

  beforeEach(() => {
    vi.spyOn(HTMLCanvasElement.prototype, "getContext").mockImplementation(
      () => fakeCanvasContext() as unknown as CanvasRenderingContext2D,
    );
  });


  afterEach(() => {
    vi.restoreAllMocks();
  });

  test("reserves a relation for each focused page member even when another has 192 better-ranked anchors", () => {
    const camera = new THREE.PerspectiveCamera();
    const canvas = document.createElement("canvas");
    const field = new SemanticParticleField(new THREE.Scene(), camera, canvas, new DomAnchorProvider(camera, canvas));
    const satellites = ["many", "one"].map(id => ({ id, type: "Record", title: id, summary: "" }));
    const relations = Array.from({ length: 192 }, (_, index) => ({
      anchorId: `m${index}`, satelliteId: "many", rank: 1, similarity: .9,
    }));
    relations.push({ anchorId: "m0", satelliteId: "one", rank: 2, similarity: .8 });
    expect(field.sync(satellites, relations).renderedSatelliteIds).toEqual(["many"]);
    expect(field.sync(satellites, relations, true).renderedSatelliteIds).toEqual(["many", "one"]);
    field.dispose();
  });


  test("renders only relation-backed semantic sprites and supplied edges", () => {
    const scene = new THREE.Scene();
    const camera = new THREE.PerspectiveCamera(48, 2, 0.1, 100);
    camera.position.set(0, 0, 4);
    camera.lookAt(0, 0, -5.3);
    camera.updateProjectionMatrix();
    camera.updateMatrixWorld();
    const canvas = document.createElement("canvas");
    mockRect(canvas, rect(0, 0, 1000, 500));
    const coordinates = new DomAnchorProvider(camera, canvas);
    const field = new SemanticParticleField(scene, camera, canvas, coordinates);
    field.sync(
      [
        { id: "related", type: "memory", title: "Related", summary: "A supplied neighbor" },
        { id: "orphan", type: "memory", title: "Orphan", summary: "No relation" },
      ],
      [{ anchorId: "message", satelliteId: "related", similarity: 0.92 }],
    );
    const anchor = messageAnchor();
    field.setAnchors(new Map([[anchor.id, anchor]]));

    let moving = true;
    let frames = 0;
    while (moving && frames < 300) {
      moving = field.update(1 / 60);
      frames += 1;
    }

    const cards: THREE.Mesh[] = [];
    const points: THREE.Points[] = [];
    const sprites: THREE.Sprite[] = [];
    scene.traverse((object) => {
      if (object instanceof THREE.Mesh && object.name.startsWith("semantic-satellite:")) {
        cards.push(object);
      }
      if (object instanceof THREE.Points) points.push(object);
      if (object instanceof THREE.Sprite) sprites.push(object);
    });
    const edges = scene.getObjectByName("semantic-relation-edges") as THREE.LineSegments;
    expect(edges.frustumCulled).toBe(false);
    expect(cards.map((card) => card.userData.satelliteId)).toEqual(["related"]);
    expect(points).toHaveLength(0);
    expect(sprites).toHaveLength(0);
    expect(edges.geometry.drawRange.count).toBe(0);
    expect(edges.visible).toBe(false);
    expect(
      (cards[0]?.material as THREE.MeshBasicMaterial).map,
    ).toBeInstanceOf(THREE.CanvasTexture);
    scene.updateMatrixWorld(true);
    const readerBounds = projectedBounds(
      cards[0] as THREE.Mesh<THREE.PlaneGeometry>,
      camera,
      rect(0, 0, 1000, 500),
    );
    expect(readerBounds.width).toBeCloseTo(196, 4);
    expect(intersects(readerBounds, anchor.rect)).toBe(false);
    expect(frames).toBeLessThan(300);
    expect(field.update(1 / 60)).toBe(false);

    const settledPosition = cards[0]?.position.clone();
    field.setAnchors(new Map([[anchor.id, cloneAnchor(anchor)]]));
    expect(field.update(1 / 60)).toBe(false);
    expect(cards[0]?.position.toArray()).toEqual(settledPosition?.toArray());
    field.dispose();
  });


  test("clusters ranked neighbors through real depth with occluding card meshes", () => {
    const scene = new THREE.Scene();
    const camera = new THREE.PerspectiveCamera(48, 2, 0.1, 100);
    camera.position.set(0, 0, 4);
    camera.lookAt(0, 0, -9);
    camera.updateProjectionMatrix();
    camera.updateMatrixWorld();
    const canvas = document.createElement("canvas");
    mockRect(canvas, rect(0, 0, 1000, 500));
    const coordinates = new DomAnchorProvider(camera, canvas);
    const field = new SemanticParticleField(scene, camera, canvas, coordinates);
    field.sync(
      [
        { id: "high", type: "turn", title: "High score", summary: "Closest relation" },
        { id: "low", type: "turn", title: "Low score", summary: "More distant relation" },
      ],
      [
        { anchorId: "message", satelliteId: "low", similarity: 0.21, rank: 2 },
        { anchorId: "message", satelliteId: "high", similarity: 0.94, rank: 1 },
      ],
    );
    const anchor = messageAnchor();
    field.setMode("helix");
    field.setAnchors(new Map([[anchor.id, anchor]]));
    field.update(1 / 60, true);

    const high = scene.getObjectByName("semantic-satellite:high") as
      THREE.Mesh<THREE.PlaneGeometry, THREE.MeshBasicMaterial>;
    const low = scene.getObjectByName("semantic-satellite:low") as
      THREE.Mesh<THREE.PlaneGeometry, THREE.MeshBasicMaterial>;
    const highDistance = high.position.distanceTo(anchor.centerWorld);
    const lowDistance = low.position.distanceTo(anchor.centerWorld);
    expect(highDistance).toBeGreaterThan(1.3);
    expect(lowDistance).toBeGreaterThan(highDistance);
    expect(Math.abs(high.position.z - low.position.z)).toBeGreaterThan(1);
    expect(high.material.depthTest).toBe(true);
    expect(high.material.depthWrite).toBe(true);
    const edgeMaterial = (
      scene.getObjectByName("semantic-relation-edges") as THREE.LineSegments
    ).material as THREE.LineBasicMaterial;
    expect(edgeMaterial.depthTest).toBe(false);

    const highOrientation = high.quaternion.clone();
    camera.position.set(9, 2, 0);
    camera.lookAt(0, 0, -9);
    camera.updateMatrixWorld();
    field.update(1 / 60, true);
    expect(high.quaternion.angleTo(highOrientation)).toBeGreaterThan(0.1);
    expect(high.quaternion.angleTo(camera.quaternion)).toBeLessThan(1e-8);

    const firstPositions = [high.position.toArray(), low.position.toArray()];
    field.sync(
      [
        { id: "low", type: "turn", title: "Low score", summary: "More distant relation" },
        { id: "high", type: "turn", title: "High score", summary: "Closest relation" },
      ],
      [
        { anchorId: "message", satelliteId: "high", similarity: 0.94, rank: 1 },
        { anchorId: "message", satelliteId: "low", similarity: 0.21, rank: 2 },
      ],
    );
    field.setAnchors(new Map([[anchor.id, cloneAnchor(anchor)]]));
    field.update(1 / 60, true);
    expect([high.position.toArray(), low.position.toArray()]).toEqual(firstPositions);
    field.dispose();
  });


  test("uses lane ordinal rank for full-spatial depth and emphasis", () => {
    const scene = new THREE.Scene();
    const camera = new THREE.PerspectiveCamera(48, 2, 0.1, 100);
    camera.position.set(0, 0, 4);
    camera.lookAt(0, 0, -9);
    camera.updateProjectionMatrix();
    camera.updateMatrixWorld();
    const canvas = document.createElement("canvas");
    mockRect(canvas, rect(0, 0, 1000, 500));
    const coordinates = new DomAnchorProvider(camera, canvas);
    const field = new SemanticParticleField(scene, camera, canvas, coordinates);
    field.sync(
      [
        { id: "message-rank-two", type: "turn", title: "Message", summary: "High raw score" },
        { id: "record-rank-one", type: "record", title: "Record", summary: "Low raw score" },
      ],
      [
        {
          anchorId: "message",
          satelliteId: "message-rank-two",
          similarity: 0.99,
          rank: 2,
          streamOrder: 0,
        },
        {
          anchorId: "message",
          satelliteId: "record-rank-one",
          similarity: 0.01,
          rank: 1,
          streamOrder: 1,
        },
      ],
    );
    const anchor = messageAnchor();
    field.setMode("helix");
    field.setAnchors(new Map([[anchor.id, anchor]]));
    field.update(1 / 60, true);

    const message = scene.getObjectByName(
      "semantic-satellite:message-rank-two",
    ) as THREE.Mesh<THREE.PlaneGeometry, THREE.MeshBasicMaterial>;
    const record = scene.getObjectByName(
      "semantic-satellite:record-rank-one",
    ) as THREE.Mesh<THREE.PlaneGeometry, THREE.MeshBasicMaterial>;
    const right = anchor.rightWorld.clone().sub(anchor.leftWorld).normalize();
    const normal = right.clone().cross(new THREE.Vector3(0, 1, 0)).normalize();
    const messageDepth = Math.abs(
      message.position.clone().sub(anchor.centerWorld).dot(normal),
    );
    const recordDepth = Math.abs(
      record.position.clone().sub(anchor.centerWorld).dot(normal),
    );

    expect(recordDepth).toBeLessThan(messageDepth);
    expect(record.scale.x).toBeGreaterThan(message.scale.x);
    expect(record.material.opacity).toBeGreaterThan(message.material.opacity);
    field.dispose();
  });


  test("uses supplied full-spatial positions with anchor-relative fallback and leaves reader placement unchanged", () => {
    const scene = new THREE.Scene();
    const camera = new THREE.PerspectiveCamera(48, 2, 0.1, 100);
    camera.position.set(0, 0, 4);
    camera.lookAt(0, 0, -9);
    camera.updateProjectionMatrix();
    camera.updateMatrixWorld();
    const canvas = document.createElement("canvas");
    mockRect(canvas, rect(0, 0, 1000, 500));
    const coordinates = new DomAnchorProvider(camera, canvas);
    const field = new SemanticParticleField(scene, camera, canvas, coordinates);
    field.sync(
      [
        { id: "custom", type: "turn", title: "Custom", summary: "Cluster layout" },
        { id: "fallback", type: "turn", title: "Fallback", summary: "Anchor layout" },
      ],
      [
        { anchorId: "message", satelliteId: "custom", similarity: 0.94, rank: 1 },
        { anchorId: "message", satelliteId: "fallback", similarity: 0.72, rank: 2 },
      ],
    );
    const anchor = messageAnchor();
    field.setAnchors(new Map([[anchor.id, anchor]]));
    const suppliedPosition = new THREE.Vector3(7, 3, -12);
    field.setSpatialLayout(new Map([["custom", suppliedPosition]]));
    suppliedPosition.set(99, 99, 99);
    field.setMode("helix");
    field.update(1 / 60, true);

    const custom = scene.getObjectByName("semantic-satellite:custom") as THREE.Mesh;
    const fallback = scene.getObjectByName("semantic-satellite:fallback") as THREE.Mesh;
    expect(custom.position.toArray()).toEqual([7, 3, -12]);
    const livePosition = new THREE.Vector3();
    expect(field.copyLivePosition("custom", livePosition)).toBe(true);
    expect(livePosition.toArray()).toEqual([7, 3, -12]);
    expect(field.copyLivePosition("missing", livePosition)).toBe(false);
    expect(fallback.position.distanceTo(anchor.centerWorld)).toBeGreaterThan(1.3);
    const fallbackPosition = fallback.position.clone();

    field.setMode("reader");
    field.update(1 / 60, true);
    expect(custom.position.toArray()).not.toEqual([7, 3, -12]);

    field.setMode("sphere");
    field.update(1 / 60, true);
    expect(custom.position.toArray()).toEqual([7, 3, -12]);
    expect(fallback.position.toArray()).toEqual(fallbackPosition.toArray());

    field.setSpatialLayout(new Map());
    field.update(1 / 60, true);
    expect(custom.position.toArray()).not.toEqual([7, 3, -12]);
    expect(custom.position.distanceTo(anchor.centerWorld)).toBeGreaterThan(1.3);
    field.dispose();
  });


  test("keeps an explicitly positioned full-spatial brane pickable after its DOM anchor leaves view", () => {
    const scene = new THREE.Scene();
    const camera = new THREE.PerspectiveCamera(48, 2, 0.1, 100);
    camera.position.set(0, 0, 4);
    camera.lookAt(0, 0, -9);
    camera.updateProjectionMatrix();
    camera.updateMatrixWorld();
    const canvas = document.createElement("canvas");
    mockRect(canvas, rect(0, 0, 1000, 500));
    const field = new SemanticParticleField(
      scene,
      camera,
      canvas,
      new DomAnchorProvider(camera, canvas),
    );
    field.sync(
      [{
        id: "related",
        type: "Related response",
        title: "Related brane",
        summary: "Its source cluster remains visible after camera focus.",
      }],
      [{
        anchorId: "message",
        satelliteId: "related",
        similarity: 0.92,
        rank: 1,
      }],
    );
    field.setSpatialLayout(new Map([
      ["related", new THREE.Vector3(0, 0, -9)],
    ]));
    field.setMode("sphere");
    field.setAnchors(new Map());
    field.update(1 / 60, true);

    const card = scene.getObjectByName("semantic-satellite:related") as
      THREE.Mesh<THREE.PlaneGeometry, THREE.MeshBasicMaterial>;
    expect(card.visible).toBe(true);
    expect(card.material.opacity).toBeGreaterThan(0.5);
    expect(field.pick(500, 250)).toEqual({
      satelliteId: "related",
      anchorId: "message",
    });
    field.dispose();
  });


  test("morphs an identity-matched reader card while unmatched cards fade at their final targets", () => {
    const scene = new THREE.Scene();
    const camera = new THREE.PerspectiveCamera(48, 2, 0.1, 100);
    camera.position.set(0, 0, 4);
    camera.lookAt(0, 0, -9);
    camera.updateProjectionMatrix();
    camera.updateMatrixWorld();
    const canvas = document.createElement("canvas");
    const viewport = rect(0, 0, 1000, 500);
    mockRect(canvas, viewport);
    const coordinates = new DomAnchorProvider(camera, canvas);
    const field = new SemanticParticleField(scene, camera, canvas, coordinates);
    field.setReaderProjectionEnabled(false);
    field.sync(
      [
        {
          id: "matched",
          type: "Related response",
          title: "Matched card",
          summary: "This stable brane id exists in both projections",
        },
        {
          id: "unmatched",
          type: "Related response",
          title: "Unmatched card",
          summary: "This card has no visible reader source",
        },
      ],
      [
        { anchorId: "message", satelliteId: "matched", similarity: 0.94 },
        { anchorId: "message", satelliteId: "unmatched", similarity: 0.82 },
      ],
    );
    field.setAnchors(new Map([["message", messageAnchor()]]));
    const matchedTarget = new THREE.Vector3(-6, 2, -14);
    const unmatchedTarget = new THREE.Vector3(7, -1, -16);
    field.setSpatialLayout(new Map([
      ["matched", matchedTarget],
      ["unmatched", unmatchedTarget],
    ]));
    const sourceRect = rect(88, 126, 214, 104);
    field.setReaderEntrySeeds([{
      id: "matched",
      role: "neutral",
      rect: sourceRect,
      readerRect: viewport,
      visible: true,
    }]);

    field.setMode("helix");
    field.update(0);

    const matched = scene.getObjectByName("semantic-satellite:matched") as
      THREE.Mesh<THREE.PlaneGeometry, THREE.MeshBasicMaterial>;
    const unmatched = scene.getObjectByName("semantic-satellite:unmatched") as
      THREE.Mesh<THREE.PlaneGeometry, THREE.MeshBasicMaterial>;
    const expectedCenter = coordinates.screenToWorldAtZ(
      sourceRect.left + sourceRect.width * 0.5,
      sourceRect.top + sourceRect.height * 0.5,
      coordinates.worldZ,
    );
    expect(matched.position.distanceTo(expectedCenter)).toBeLessThan(1e-8);
    const sourceBounds = projectedBounds(matched, camera, viewport);
    expect(sourceBounds.width).toBeCloseTo(sourceRect.width, 4);
    expect(sourceBounds.height).toBeCloseTo(sourceRect.height, 4);
    expect(matched.material.opacity).toBeGreaterThan(0.5);
    expect(unmatched.position.distanceTo(unmatchedTarget)).toBeLessThan(1e-8);
    expect(unmatched.material.opacity).toBe(0);

    field.update(1 / 60);
    expect(unmatched.position.distanceTo(unmatchedTarget)).toBeLessThan(1e-8);
    expect(unmatched.material.opacity).toBeGreaterThan(0);
    field.dispose();
  });


  test("keeps the selected satellite's wires through hover and hides wiring at rest", () => {
    const scene = new THREE.Scene();
    const camera = new THREE.PerspectiveCamera(48, 2, 0.1, 100);
    camera.position.set(0, 0, 4);
    camera.lookAt(0, 0, -9);
    camera.updateProjectionMatrix();
    camera.updateMatrixWorld();
    const canvas = document.createElement("canvas");
    mockRect(canvas, rect(0, 0, 1000, 500));
    const coordinates = new DomAnchorProvider(camera, canvas);
    const field = new SemanticParticleField(scene, camera, canvas, coordinates);
    const anchorA = { ...messageAnchor(), id: "message-a" };
    const anchorB = {
      ...cloneAnchor(anchorA),
      id: "message-b",
      world: anchorA.world.clone().add(new THREE.Vector3(4, 0, -1)),
      leftWorld: anchorA.leftWorld.clone().add(new THREE.Vector3(4, 0, -1)),
      rightWorld: anchorA.rightWorld.clone().add(new THREE.Vector3(4, 0, -1)),
      centerWorld: anchorA.centerWorld.clone().add(new THREE.Vector3(4, 0, -1)),
    };
    const relations = [
      {
        anchorId: "message-a",
        satelliteId: "shared",
        similarity: 0.96,
        rank: 1,
      },
      {
        anchorId: "message-b",
        satelliteId: "shared",
        similarity: 0.92,
        rank: 2,
      },
      {
        anchorId: "message-b",
        satelliteId: "other",
        similarity: 0.84,
        rank: 3,
      },
    ];
    field.sync(
      [
        {
          id: "shared",
          type: "Related response",
          title: "Shared neighbor",
          summary: "Connected to two messages",
        },
        {
          id: "other",
          type: "Related question",
          title: "Other neighbor",
          summary: "Connected only to message B",
        },
      ],
      relations,
    );
    field.setMode("helix");
    field.setAnchors(new Map([
      [anchorA.id, anchorA],
      [anchorB.id, anchorB],
    ]));
    field.setInteraction({});
    field.update(1 / 60, true);
    const edges = scene.getObjectByName(
      "semantic-relation-edges",
    ) as THREE.LineSegments;
    expect(edges.visible).toBe(false);
    expect(edges.geometry.drawRange.count).toBe(0);

    field.setInteraction({ selectedSatelliteId: "shared" });
    field.update(1 / 60, true);
    expect(edges.visible).toBe(true);
    expect(edges.geometry.drawRange.count).toBe(2 * EDGE_ARC_SEGMENTS * 2);

    field.setInteraction({ hoveredSatelliteId: "shared" });
    field.update(1 / 60, true);

    const shared = scene.getObjectByName("semantic-satellite:shared") as
      THREE.Mesh<THREE.PlaneGeometry, THREE.MeshBasicMaterial>;
    const other = scene.getObjectByName("semantic-satellite:other") as
      THREE.Mesh<THREE.PlaneGeometry, THREE.MeshBasicMaterial>;
    expect(shared.material.opacity).toBeGreaterThan(0.9);
    expect(other.material.opacity).toBeCloseTo(0.1);

    const colors = edges.geometry.getAttribute("color");
    expect(edges.visible).toBe(true);
    expect(edges.geometry.drawRange.count).toBe(2 * EDGE_ARC_SEGMENTS * 2);
    expect(edgeColorPeak(colors, 0)).toBeGreaterThan(0.5);
    // The second anchor sits deeper than the hovered particle, so its end
    // keeps less light than the first, but it is lit.
    expect(edgeColorPeak(colors, 1)).toBeGreaterThan(0.15);
    expect(edgeColorPeak(colors, 1)).toBeLessThan(edgeColorPeak(colors, 0));

    field.setInteraction({
      hoveredPrimaryId: "message-b",
      selectedSatelliteId: "shared",
    });
    field.update(1 / 60, true);
    expect(shared.material.opacity).toBeGreaterThan(0.9);
    expect(other.material.opacity).toBeGreaterThan(0.9);
    expect(edges.geometry.drawRange.count).toBe(3 * EDGE_ARC_SEGMENTS * 2);
    field.setInteraction({ selectedPrimaryId: "message-b" });
    field.update(1 / 60, true);
    expect(edges.visible).toBe(false);
    expect(edges.geometry.drawRange.count).toBe(0);
    field.dispose();
  });


  test("packs labeled reader artifacts into free screen space without covering DOM", () => {
    const scene = new THREE.Scene();
    const camera = new THREE.PerspectiveCamera(48, 420 / 640, 0.1, 100);
    camera.position.set(0, 0, 4);
    camera.lookAt(0, 0, -5.3);
    camera.updateProjectionMatrix();
    camera.updateMatrixWorld();
    const canvas = document.createElement("canvas");
    const viewport = rect(0, 0, 420, 640);
    mockRect(canvas, viewport);
    const coordinates = new DomAnchorProvider(camera, canvas);
    const field = new SemanticParticleField(scene, camera, canvas, coordinates);
    const message = rect(20, 180, 380, 100);
    const composer = rect(20, 460, 380, 160);
    const action = rect(340, 235, 44, 30);
    const anchor = projectedAnchor(
      coordinates,
      "message",
      "assistant",
      message,
      viewport,
    );
    field.sync(
      [
        {
          id: "related-a",
          type: "Related response",
          title: "Earlier architecture answer",
          summary: "A validated cross-session semantic neighbor",
        },
        {
          id: "related-b",
          type: "Related question",
          title: "Prior camera discussion",
          summary: "Another validated semantic neighbor",
        },
      ],
      [
        { anchorId: "message", satelliteId: "related-a", similarity: 0.94, rank: 1 },
        { anchorId: "message", satelliteId: "related-b", similarity: 0.88, rank: 2 },
      ],
    );
    field.setAnchors(new Map([[anchor.id, anchor]]), [composer, action]);
    field.update(1 / 60);
    scene.updateMatrixWorld(true);

    const cards = ["related-a", "related-b"].map((id) =>
      scene.getObjectByName(`semantic-satellite:${id}`) as
        THREE.Mesh<THREE.PlaneGeometry, THREE.MeshBasicMaterial>
    );
    const cardBounds = cards.map((card) => projectedBounds(card, camera, viewport));
    for (const [index, bounds] of cardBounds.entries()) {
      expect(cards[index]?.visible).toBe(true);
      expect(cards[index]?.material.map).toBeInstanceOf(THREE.CanvasTexture);
      expect(bounds.width).toBeGreaterThanOrEqual(135.5);
      expect(contains(viewport, bounds)).toBe(true);
      expect(intersects(bounds, message)).toBe(false);
      expect(intersects(bounds, composer)).toBe(false);
      expect(intersects(bounds, action)).toBe(false);
    }
    expect(overlapRatio(cardBounds[0]!, cardBounds[1]!)).toBeLessThanOrEqual(
      MAX_READER_ARTIFACT_OVERLAP_RATIO + 1e-6,
    );

    const first = cardBounds[0]!;
    expect(
      field.pick(
        first.left + first.width * 0.5,
        first.top + first.height * 0.5,
      ),
    ).toBeUndefined();
    const edges = scene.getObjectByName("semantic-relation-edges") as
      THREE.LineSegments;
    expect(edges.visible).toBe(false);
    expect(edges.geometry.drawRange.count).toBe(0);
    expect(field.update(1 / 60)).toBe(false);
    field.dispose();
  });


  test("caps one reader cluster while preserving all cards in full spatial mode", () => {
    const scene = new THREE.Scene();
    const camera = new THREE.PerspectiveCamera(48, 1.2, 0.1, 100);
    camera.position.set(0, 0, 4);
    camera.lookAt(0, 0, -5.3);
    camera.updateProjectionMatrix();
    camera.updateMatrixWorld();
    const canvas = document.createElement("canvas");
    const viewport = rect(0, 0, 1200, 1000);
    mockRect(canvas, viewport);
    const coordinates = new DomAnchorProvider(camera, canvas);
    const field = new SemanticParticleField(scene, camera, canvas, coordinates);
    const satellites = Array.from({ length: 8 }, (_, index) => ({
      id: `related-${index + 1}`,
      type: "Related turn",
      title: `Neighbor ${index + 1}`,
      summary: "A validated semantic neighbor",
    }));
    const relations = satellites.map((satellite, index) => ({
      anchorId: "message",
      satelliteId: satellite.id,
      similarity: 0.96 - index * 0.04,
      rank: index + 1,
    }));
    const anchor = projectedAnchor(
      coordinates,
      "message",
      "assistant",
      rect(450, 450, 300, 100),
      viewport,
    );
    field.sync(satellites, relations);
    field.setAnchors(new Map([[anchor.id, anchor]]));
    field.update(1 / 60, true);

    const readerCards = satellites.map((satellite) =>
      scene.getObjectByName(`semantic-satellite:${satellite.id}`) as
        THREE.Mesh<THREE.PlaneGeometry, THREE.MeshBasicMaterial>
    );
    const visibleReaderCards = readerCards.filter((card) => card.visible);
    expect(visibleReaderCards).toHaveLength(MAX_READER_SEMANTIC_CARDS_PER_CLUSTER);
    expect(visibleReaderCards[0]!.material.opacity).toBe(0.98);
    expect(visibleReaderCards[1]!.material.opacity).toBeLessThan(
      visibleReaderCards[0]!.material.opacity,
    );
    expect(
      new Set(visibleReaderCards.map((card) => card.position.z)).size,
    ).toBe(3);
    expect(visibleReaderCards.every((card) => !card.material.depthWrite)).toBe(
      true,
    );

    field.setMode("helix");
    field.update(1 / 60, true);
    expect(readerCards.filter((card) => card.visible)).toHaveLength(8);
    expect(readerCards.every((card) => card.material.depthWrite)).toBe(true);
    field.dispose();
  });


  test("reorders the only safe reader slot when current semantic ranks change", () => {
    const scene = new THREE.Scene();
    const camera = new THREE.PerspectiveCamera(48, 10, 0.1, 100);
    camera.position.set(0, 0, 4);
    camera.lookAt(0, 0, -5.3);
    camera.updateProjectionMatrix();
    camera.updateMatrixWorld();
    const canvas = document.createElement("canvas");
    const viewport = rect(0, 0, 800, 80);
    mockRect(canvas, viewport);
    const coordinates = new DomAnchorProvider(camera, canvas);
    const field = new SemanticParticleField(scene, camera, canvas, coordinates);
    const satellites = [
      { id: "a", type: "turn", title: "A", summary: "First neighbor" },
      { id: "b", type: "turn", title: "B", summary: "Second neighbor" },
    ];
    const anchor = projectedAnchor(
      coordinates,
      "message",
      "assistant",
      rect(350, 20, 150, 40),
      viewport,
    );
    const leftAndCenterExclusion = rect(0, 0, 600, 80);

    field.sync(satellites, [
      { anchorId: "message", satelliteId: "a", similarity: 0.9, rank: 1 },
      { anchorId: "message", satelliteId: "b", similarity: 0.8, rank: 2 },
    ]);
    field.setAnchors(
      new Map([[anchor.id, anchor]]),
      [leftAndCenterExclusion],
    );
    field.update(1 / 60, true);
    const cardA = scene.getObjectByName("semantic-satellite:a") as THREE.Mesh;
    const cardB = scene.getObjectByName("semantic-satellite:b") as THREE.Mesh;
    expect(cardA.visible).toBe(true);
    expect(cardB.visible).toBe(false);

    field.sync(satellites, [
      { anchorId: "message", satelliteId: "b", similarity: 0.95, rank: 1 },
      { anchorId: "message", satelliteId: "a", similarity: 0.7, rank: 2 },
    ]);
    field.update(1 / 60, true);
    expect(cardA.visible).toBe(false);
    expect(cardB.visible).toBe(true);
    field.dispose();
  });


  test("backfills the reader cap when a higher-ranked anchor cannot place a card", () => {
    const scene = new THREE.Scene();
    const camera = new THREE.PerspectiveCamera(48, 1.2, 0.1, 100);
    camera.position.set(0, 0, 4);
    camera.lookAt(0, 0, -5.3);
    camera.updateProjectionMatrix();
    camera.updateMatrixWorld();
    const canvas = document.createElement("canvas");
    const viewport = rect(0, 0, 1200, 1000);
    mockRect(canvas, viewport);
    const coordinates = new DomAnchorProvider(camera, canvas);
    const field = new SemanticParticleField(scene, camera, canvas, coordinates);
    const satellites = Array.from({ length: 7 }, (_, index) => ({
      id: `candidate-${index + 1}`,
      type: "turn",
      title: `Candidate ${index + 1}`,
      summary: "A validated semantic neighbor",
    }));
    const relations = satellites.map((satellite, index) => ({
      anchorId: index === 0 ? "blocked" : "message",
      satelliteId: satellite.id,
      similarity: 0.98 - index * 0.04,
      rank: index + 1,
    }));
    const blockedAnchor = projectedAnchor(
      coordinates,
      "blocked",
      "user",
      rect(20, 80, 60, 40),
      rect(0, 0, 100, 100),
    );
    const usableAnchor = projectedAnchor(
      coordinates,
      "message",
      "assistant",
      rect(450, 450, 300, 100),
      viewport,
    );

    field.sync(satellites, relations);
    field.setAnchors(new Map([
      [blockedAnchor.id, blockedAnchor],
      [usableAnchor.id, usableAnchor],
    ]));
    field.update(1 / 60, true);

    expect(
      (scene.getObjectByName("semantic-satellite:candidate-1") as THREE.Mesh)
        .visible,
    ).toBe(false);
    expect(
      satellites.slice(1).filter((satellite) =>
        (scene.getObjectByName(
          `semantic-satellite:${satellite.id}`,
        ) as THREE.Mesh).visible
      ),
    ).toHaveLength(MAX_READER_SEMANTIC_CARDS_PER_CLUSTER);
    field.dispose();
  });


  test("does not pick a semantic card hidden behind a primary depth proxy", () => {
    const scene = new THREE.Scene();
    const camera = new THREE.PerspectiveCamera(48, 2, 0.1, 100);
    camera.position.set(0, 0, 4);
    camera.lookAt(0, 0, -9);
    camera.updateProjectionMatrix();
    camera.updateMatrixWorld();
    const canvas = document.createElement("canvas");
    mockRect(canvas, rect(0, 0, 1000, 500));
    const coordinates = new DomAnchorProvider(camera, canvas);
    const field = new SemanticParticleField(scene, camera, canvas, coordinates);
    field.sync(
      [{ id: "related", type: "turn", title: "Related", summary: "Neighbor" }],
      [{ anchorId: "message", satelliteId: "related", similarity: 0.9 }],
    );
    const anchor = messageAnchor();
    field.setMode("helix");
    field.setAnchors(new Map([[anchor.id, anchor]]));
    field.update(1 / 60, true);

    const card = scene.getObjectByName("semantic-satellite:related") as THREE.Mesh;
    const projected = card.position.clone().project(camera);
    const clientX = (projected.x + 1) * 500;
    const clientY = (1 - projected.y) * 250;
    expect(field.pick(clientX, clientY)).toEqual({
      satelliteId: "related",
      anchorId: "message",
    });

    const occluder = new THREE.Mesh(
      new THREE.PlaneGeometry(8, 8),
      new THREE.MeshBasicMaterial({ side: THREE.DoubleSide }),
    );
    occluder.position.copy(camera.position).lerp(card.position, 0.5);
    occluder.lookAt(camera.position);
    occluder.updateMatrixWorld(true);
    expect(field.pick(clientX, clientY, [occluder])).toBeUndefined();

    occluder.position.copy(camera.position).lerp(card.position, 1.5);
    occluder.updateMatrixWorld(true);
    expect(field.pick(clientX, clientY, [occluder])).toEqual({
      satelliteId: "related",
      anchorId: "message",
    });

    occluder.geometry.dispose();
    (occluder.material as THREE.Material).dispose();
    field.dispose();
  });
});
