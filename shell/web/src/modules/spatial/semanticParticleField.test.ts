import * as THREE from "three";
import { afterEach, beforeEach, describe, expect, test, vi } from "vitest";
import { DomAnchorProvider, type SpatialMessageAnchor } from "./domAnchorProvider";
import {
  MAX_READER_ARTIFACT_OVERLAP_RATIO,
  MAX_READER_SEMANTIC_CARDS_PER_CLUSTER,
  readerArtifactClusterTransform,
  readerArtifactPresentation,
  readerContentColumnExclusion,
  readerMasonryRowSpan,
  rankReaderSemanticRelations,
  resolveSemanticRelationFocus,
  selectReaderSemanticRelations,
  semanticRelationOrdinalSalience,
  semanticRelationKey,
  SemanticParticleField,
} from "./semanticParticleField";
import type { ResolvedSpatialPalette } from "./spatialPalette";

describe("SemanticParticleField", () => {
  beforeEach(() => {
    vi.spyOn(HTMLCanvasElement.prototype, "getContext").mockImplementation(
      () => fakeCanvasContext() as unknown as CanvasRenderingContext2D,
    );
  });

  afterEach(() => {
    vi.restoreAllMocks();
  });

  test("resolves every direct endpoint for a shared hovered satellite", () => {
    const relations = [
      { anchorId: "message-a", satelliteId: "shared", similarity: 0.96 },
      { anchorId: "message-b", satelliteId: "shared", similarity: 0.92 },
      { anchorId: "message-b", satelliteId: "other", similarity: 0.84 },
    ];

    const focus = resolveSemanticRelationFocus(relations, {
      hoveredSatelliteId: "shared",
      selectedPrimaryId: "message-b",
    });

    expect(focus.active).toBe(true);
    expect(focus.source).toBe("hovered-satellite");
    expect([...focus.primaryIds]).toEqual(["message-a", "message-b"]);
    expect([...focus.satelliteIds]).toEqual(["shared"]);
    expect([...focus.relationKeys]).toEqual([
      semanticRelationKey(relations[0]!),
      semanticRelationKey(relations[1]!),
    ]);
    expect(focus.satelliteIds.has("other")).toBe(false);
  });

  test("gives primary hover precedence over selection and stops after one hop", () => {
    const relations = [
      { anchorId: "message-a", satelliteId: "shared", similarity: 0.96 },
      { anchorId: "message-b", satelliteId: "shared", similarity: 0.92 },
      { anchorId: "message-b", satelliteId: "other", similarity: 0.84 },
    ];

    const focus = resolveSemanticRelationFocus(relations, {
      hoveredPrimaryId: "message-b",
      selectedSatelliteId: "shared",
    });

    expect(focus.source).toBe("hovered-primary");
    expect([...focus.primaryIds]).toEqual(["message-b"]);
    expect([...focus.satelliteIds]).toEqual(["shared", "other"]);
    expect(focus.relationKeys.has(semanticRelationKey(relations[0]!))).toBe(
      false,
    );
    expect(focus.relationKeys.has(semanticRelationKey(relations[1]!))).toBe(
      true,
    );
    expect(focus.relationKeys.has(semanticRelationKey(relations[2]!))).toBe(
      true,
    );
  });

  test("does not activate graph focus for an unknown interaction target", () => {
    const focus = resolveSemanticRelationFocus(
      [{ anchorId: "message", satelliteId: "related", similarity: 0.9 }],
      { hoveredSatelliteId: "not-in-the-projection" },
    );

    expect(focus.active).toBe(false);
    expect(focus.primaryIds.size).toBe(0);
    expect(focus.satelliteIds.size).toBe(0);
    expect(focus.relationKeys.size).toBe(0);
  });

  test("reserves the complete reader content column between sparse messages", () => {
    const reader = rect(100, 50, 1000, 700);
    const assistantMessage = rect(340, 180, 520, 120);
    const userMessage = rect(630, 390, 350, 80);
    const composer = rect(280, 610, 700, 120);

    expect(
      readerContentColumnExclusion(
        reader,
        [assistantMessage, userMessage, composer],
      ),
    ).toEqual({
      left: 280,
      top: 50,
      right: 980,
      bottom: 750,
      width: 700,
      height: 700,
    });
  });

  test("selects a bounded deterministic reader neighborhood without shrinking full spatial data", () => {
    const relations = [
      { anchorId: "a", satelliteId: "a-3", similarity: 0.8, rank: 3 },
      { anchorId: "b", satelliteId: "b-1", similarity: 0.91, rank: 1 },
      { anchorId: "a", satelliteId: "a-1", similarity: 0.95, rank: 1 },
      { anchorId: "c", satelliteId: "c-2", similarity: 0.86, rank: 2 },
      { anchorId: "b", satelliteId: "b-2", similarity: 0.88, rank: 2 },
      { anchorId: "a", satelliteId: "a-2", similarity: 0.9, rank: 2 },
      { anchorId: "c", satelliteId: "c-1", similarity: 0.93, rank: 1 },
      { anchorId: "d", satelliteId: "d-1", similarity: 0.7, rank: 4 },
    ];

    const selected = selectReaderSemanticRelations(relations, 6);

    expect(selected).toHaveLength(6);
    expect(selected.map((relation) => relation.satelliteId)).toEqual([
      "a-1",
      "c-1",
      "b-1",
      "a-2",
      "b-2",
      "c-2",
    ]);
    expect(selectReaderSemanticRelations([...relations].reverse(), 6)).toEqual(
      selected,
    );
    expect(selectReaderSemanticRelations(relations)).toHaveLength(8);
    expect(relations).toHaveLength(8);
  });

  test("keeps the complete dedicated-wall pool in deterministic lane-interleaved rank order", () => {
    const relations = [
      { anchorId: "a", satelliteId: "message-2", similarity: 0.02, rank: 2, streamOrder: 0 },
      { anchorId: "a", satelliteId: "record-1", similarity: 0.99, rank: 1, streamOrder: 1 },
      { anchorId: "a", satelliteId: "message-1", similarity: 0.01, rank: 1, streamOrder: 0 },
      { anchorId: "a", satelliteId: "record-2", similarity: 1, rank: 2, streamOrder: 1 },
      { anchorId: "b", satelliteId: "message-1", similarity: 0.98, rank: 3, streamOrder: 0 },
      { anchorId: "a", satelliteId: "message-3", similarity: 0.5, rank: 3, streamOrder: 0 },
      { anchorId: "a", satelliteId: "record-3", similarity: 0.4, rank: 3, streamOrder: 1 },
    ];

    expect(
      rankReaderSemanticRelations(relations).map((item) => item.satelliteId),
    ).toEqual([
      "message-1",
      "record-1",
      "message-2",
      "record-2",
      "message-3",
      "record-3",
    ]);
    expect(rankReaderSemanticRelations([...relations].reverse())).toEqual(
      rankReaderSemanticRelations(relations),
    );
  });

  test("uses locale-independent code-unit tie breaks for opaque relation ids", () => {
    const relations = [
      {
        anchorId: "anchor:\u00e4",
        satelliteId: "satellite:\u00e4",
        similarity: 0.5,
        rank: 1,
        streamOrder: 0,
      },
      {
        anchorId: "anchor:z",
        satelliteId: "satellite:z",
        similarity: 0.5,
        rank: 1,
        streamOrder: 0,
      },
    ];

    expect(
      rankReaderSemanticRelations(relations).map(({ satelliteId }) =>
        satelliteId
      ),
    ).toEqual(["satellite:z", "satellite:\u00e4"]);
    expect(rankReaderSemanticRelations([...relations].reverse())).toEqual(
      rankReaderSemanticRelations(relations),
    );
  });

  test("converts variable measured card heights to non-overlapping masonry rows", () => {
    expect(readerMasonryRowSpan(160, 4, 16)).toBe(9);
    expect(readerMasonryRowSpan(220, 4, 16)).toBe(12);
    expect(readerMasonryRowSpan(Number.NaN, 4, 4)).toBe(1);
  });

  test("derives shared visual salience from ordinal rank rather than raw score", () => {
    expect(semanticRelationOrdinalSalience(1)).toBe(1);
    expect(semanticRelationOrdinalSalience(4)).toBe(0.5);
    expect(semanticRelationOrdinalSalience(undefined, 3)).toBe(0.5);
  });

  test("keeps one legible cluster face with quieter rear layers", () => {
    const presentations = Array.from({ length: 3 }, (_, index) =>
      readerArtifactPresentation(index, 3, 0.9)
    );

    expect(presentations.map((item) => item.band)).toEqual([
      "near",
      "middle",
      "far",
    ]);
    expect(presentations[0]!.opacity).toBe(0.98);
    expect(presentations[1]!.opacity).toBeLessThan(0.5);
    expect(presentations[2]!.opacity).toBeLessThan(presentations[1]!.opacity);
    expect(presentations.map((item) => item.cssDepthPx)).toEqual([0, -24, -48]);
  });

  test("uses deterministic tight stacks and mirrored expanded fans", () => {
    expect(readerArtifactClusterTransform(2, 3, 1, false)).toEqual({
      x: 8,
      y: 6,
      rotationDegrees: 2,
    });
    const right = readerArtifactClusterTransform(1, 3, 1, true);
    const left = readerArtifactClusterTransform(1, 3, -1, true);
    expect(right.x).toBeGreaterThan(70);
    expect(left.x).toBeCloseTo(-right.x);
    expect(left.y).toBeCloseTo(right.y);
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

  test("rebuilds semantic card textures from the active palette without material tint", () => {
    const fillStyles: string[] = [];
    const strokeStyles: string[] = [];
    const context = fakeCanvasContext();
    Object.defineProperties(context, {
      fillStyle: {
        configurable: true,
        get: () => fillStyles.at(-1) ?? "",
        set: (value: string) => fillStyles.push(String(value)),
      },
      strokeStyle: {
        configurable: true,
        get: () => strokeStyles.at(-1) ?? "",
        set: (value: string) => strokeStyles.push(String(value)),
      },
    });
    vi.mocked(HTMLCanvasElement.prototype.getContext).mockImplementation(
      () => context as unknown as CanvasRenderingContext2D,
    );
    const scene = new THREE.Scene();
    const camera = new THREE.PerspectiveCamera(48, 2, 0.1, 100);
    const canvas = document.createElement("canvas");
    mockRect(canvas, rect(0, 0, 1000, 500));
    const field = new SemanticParticleField(
      scene,
      camera,
      canvas,
      new DomAnchorProvider(camera, canvas),
    );
    const light = palette({
      surface: "#f7fbfd",
      text: "#173642",
      muted: "#607b86",
      assistant: "#147c75",
    });
    field.setPalette(light);
    field.sync(
      [{
        id: "related",
        type: "Related response",
        title: "Prior answer",
        summary: "A semantic neighbor",
      }],
      [{ anchorId: "message", satelliteId: "related", similarity: 0.92 }],
    );
    const card = scene.getObjectByName("semantic-satellite:related") as
      THREE.Mesh<THREE.PlaneGeometry, THREE.MeshBasicMaterial>;
    const firstTexture = card.material.map as THREE.CanvasTexture;
    const firstDispose = vi.spyOn(firstTexture, "dispose");

    expect(fillStyles.slice(-4)).toEqual([
      light.surface,
      light.assistant,
      light.text,
      light.muted,
    ]);
    expect(strokeStyles.at(-1)).toBe(light.assistant);
    expect(card.material.color.getHexString()).toBe("ffffff");

    const windows = palette({
      surface: "#c0c0c0",
      text: "#000000",
      muted: "#303030",
      assistant: "#006060",
      emphasis: "#0000ff",
    });
    field.setPalette(windows);
    expect(firstDispose).toHaveBeenCalledOnce();
    expect(card.material.map).not.toBe(firstTexture);
    expect(fillStyles.slice(-4)).toEqual([
      windows.surface,
      windows.assistant,
      windows.text,
      windows.muted,
    ]);
    expect(strokeStyles.at(-1)).toBe(windows.assistant);
    field.setInteraction({ hoveredSatelliteId: "related" });
    expect(card.material.color.getHexString()).toBe("ffffff");
    field.dispose();
  });

  test("draws decoded thumbnails at their complete aspect ratio and keeps text readable", () => {
    const context = fakeCanvasContext();
    const drawImage = vi.fn();
    context.drawImage = drawImage as unknown as CanvasRenderingContext2D["drawImage"];
    vi.mocked(HTMLCanvasElement.prototype.getContext).mockImplementation(
      () => context as unknown as CanvasRenderingContext2D,
    );
    const thumbnail = decodedImage(1600, 900);
    const scene = new THREE.Scene();
    const camera = new THREE.PerspectiveCamera(48, 2, 0.1, 100);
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
        id: "image-response",
        type: "Related response",
        title: "Generated illustration",
        summary: "A message with a locally decoded image",
        thumbnail,
        thumbnailIdentity: "content-version:2",
      }],
      [{ anchorId: "message", satelliteId: "image-response", similarity: 0.92 }],
    );

    expect(drawImage).toHaveBeenCalledOnce();
    const imageCall = drawImage.mock.calls[0]!;
    expect(imageCall[0]).toBe(thumbnail);
    expect(imageCall.slice(1, 5)).toEqual([0, 0, 1600, 900]);
    expect(imageCall[5]).toBeCloseTo(420, 6);
    expect(imageCall[6]).toBeCloseTo(73.25, 6);
    expect(imageCall[7]).toBeCloseTo(184, 6);
    expect(imageCall[8]).toBeCloseTo(103.5, 6);
    expect(context.clip).toHaveBeenCalledOnce();
    expect(context.fillText).toHaveBeenCalledWith(
      "A message with a locally",
      34,
      158,
      350,
    );
    expect(context.fillText).toHaveBeenCalledWith(
      "decoded image",
      34,
      192,
      350,
    );

    drawImage.mockClear();
    const portrait = decodedImage(900, 1600);
    field.sync(
      [{
        id: "image-response",
        type: "Related response",
        title: "Portrait illustration",
        summary: "The complete portrait remains visible",
        thumbnail: portrait,
        thumbnailIdentity: "content-version:3",
      }],
      [{ anchorId: "message", satelliteId: "image-response", similarity: 0.92 }],
    );
    expect(drawImage).toHaveBeenCalledOnce();
    const portraitCall = drawImage.mock.calls[0]!;
    expect(portraitCall[0]).toBe(portrait);
    expect(portraitCall.slice(1, 5)).toEqual([0, 0, 900, 1600]);
    expect(portraitCall[5]).toBeCloseTo(457.4375, 6);
    expect(portraitCall[6]).toBeCloseTo(28, 6);
    expect(portraitCall[7]).toBeCloseTo(109.125, 6);
    expect(portraitCall[8]).toBeCloseTo(194, 6);
    field.dispose();
  });

  test("keeps the complete text layout when an optional thumbnail is not decoded", () => {
    const context = fakeCanvasContext();
    const drawImage = vi.fn();
    context.drawImage = drawImage as unknown as CanvasRenderingContext2D["drawImage"];
    vi.mocked(HTMLCanvasElement.prototype.getContext).mockImplementation(
      () => context as unknown as CanvasRenderingContext2D,
    );
    const scene = new THREE.Scene();
    const camera = new THREE.PerspectiveCamera(48, 2, 0.1, 100);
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
        id: "text-response",
        type: "Related response",
        title: "Readable fallback",
        summary: "No decoded thumbnail is available",
        thumbnail: decodedImage(0, 0),
        thumbnailIdentity: "pending-content",
      }],
      [{ anchorId: "message", satelliteId: "text-response", similarity: 0.92 }],
    );

    expect(drawImage).not.toHaveBeenCalled();
    expect(context.fillText).toHaveBeenCalledWith(
      "No decoded thumbnail is available",
      34,
      158,
      568,
    );
    field.dispose();
  });

  test("rebuilds and disposes a thumbnail texture only when its exact identity changes", () => {
    const scene = new THREE.Scene();
    const camera = new THREE.PerspectiveCamera(48, 2, 0.1, 100);
    const canvas = document.createElement("canvas");
    mockRect(canvas, rect(0, 0, 1000, 500));
    const field = new SemanticParticleField(
      scene,
      camera,
      canvas,
      new DomAnchorProvider(camera, canvas),
    );
    const satellite = {
      id: "image-response",
      type: "Related response",
      title: "Generated illustration",
      summary: "Stable semantic text",
      thumbnail: decodedImage(800, 600),
      thumbnailIdentity: "content-version:1",
    };
    const relations = [
      { anchorId: "message", satelliteId: "image-response", similarity: 0.92 },
    ];

    field.sync([satellite], relations);
    const card = scene.getObjectByName("semantic-satellite:image-response") as
      THREE.Mesh<THREE.PlaneGeometry, THREE.MeshBasicMaterial>;
    const firstTexture = card.material.map as THREE.CanvasTexture;
    const firstDispose = vi.spyOn(firstTexture, "dispose");

    field.sync([{ ...satellite }], relations);
    expect(card.material.map).toBe(firstTexture);
    expect(firstDispose).not.toHaveBeenCalled();

    field.sync([{
      ...satellite,
      thumbnail: decodedImage(900, 900),
      thumbnailIdentity: "content-version:2",
    }], relations);
    expect(firstDispose).toHaveBeenCalledOnce();
    expect(card.material.map).not.toBe(firstTexture);
    field.dispose();
  });

  test.each(["missing", "throwing"] as const)(
    "omits anonymous semantic meshes and their edges for a %s label context",
    (failureMode) => {
      vi.mocked(HTMLCanvasElement.prototype.getContext).mockImplementation(() => {
        if (failureMode === "throwing") {
          throw new Error("2D canvas unavailable");
        }
        return null;
      });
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

      const projectionStatus = field.sync(
        [
          {
            id: "related",
            type: "memory",
            title: "Related",
            summary: "Must never become an anonymous colored rectangle",
          },
        ],
        [{ anchorId: "message", satelliteId: "related", similarity: 0.92 }],
      );
      const anchor = messageAnchor();
      field.setMode("helix");
      field.setAnchors(new Map([[anchor.id, anchor]]));
      field.update(1 / 60, true);

      expect(scene.getObjectByName("semantic-satellite:related")).toBeUndefined();
      const edges = scene.getObjectByName(
        "semantic-relation-edges",
      ) as THREE.LineSegments;
      expect(edges.geometry.drawRange.count).toBe(0);
      expect(edges.visible).toBe(false);
      expect(field.pick(500, 250)).toBeUndefined();
      expect(projectionStatus).toEqual({
        renderedSatelliteIds: [],
        omittedSatelliteIds: ["related"],
      });
      field.dispose();
    },
  );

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

  test("shows only hovered full-spatial relations and hides wiring at rest", () => {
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
    expect(edges.visible).toBe(false);
    expect(edges.geometry.drawRange.count).toBe(0);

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
    expect(edges.geometry.drawRange.count).toBe(4);
    expect(edgeColorPeak(colors, 0)).toBeGreaterThan(0.5);
    expect(edgeColorPeak(colors, 1)).toBeGreaterThan(0.5);

    field.setInteraction({
      hoveredPrimaryId: "message-b",
      selectedSatelliteId: "shared",
    });
    field.update(1 / 60, true);
    expect(shared.material.opacity).toBeGreaterThan(0.9);
    expect(other.material.opacity).toBeGreaterThan(0.9);
    expect(edges.geometry.drawRange.count).toBe(4);
    expect(edgeColorPeak(colors, 0)).toBeGreaterThan(0.5);
    expect(edgeColorPeak(colors, 1)).toBeGreaterThan(0.5);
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

function messageAnchor(): SpatialMessageAnchor {
  const bounds = rect(0, 0, 1000, 500);
  return {
    id: "message",
    role: "assistant",
    side: 1,
    visible: true,
    overscanOnly: false,
    screenX: 700,
    screenY: 220,
    rect: rect(450, 180, 250, 80),
    readerRect: bounds,
    world: new THREE.Vector3(2, 0, -5.3),
    leftWorld: new THREE.Vector3(-1, 0, -5.3),
    rightWorld: new THREE.Vector3(2, 0, -5.3),
    centerWorld: new THREE.Vector3(0.5, 0, -5.3),
  };
}

function cloneAnchor(anchor: SpatialMessageAnchor): SpatialMessageAnchor {
  return {
    ...anchor,
    world: anchor.world.clone(),
    leftWorld: anchor.leftWorld.clone(),
    rightWorld: anchor.rightWorld.clone(),
    centerWorld: anchor.centerWorld.clone(),
  };
}

function projectedAnchor(
  coordinates: DomAnchorProvider,
  id: string,
  role: SpatialMessageAnchor["role"],
  message: DOMRect,
  reader: DOMRect,
): SpatialMessageAnchor {
  const side: -1 | 1 = role === "user" ? -1 : 1;
  const screenY = message.top + message.height * 0.5;
  const leftWorld = coordinates.screenToWorldAtZ(message.left, screenY, -5.3);
  const rightWorld = coordinates.screenToWorldAtZ(message.right, screenY, -5.3);
  return {
    id,
    role,
    side,
    visible: true,
    overscanOnly: false,
    screenX: side < 0 ? message.left : message.right,
    screenY,
    rect: message,
    readerRect: reader,
    world: (side < 0 ? leftWorld : rightWorld).clone(),
    leftWorld,
    rightWorld,
    centerWorld: coordinates.screenToWorldAtZ(
      message.left + message.width * 0.5,
      screenY,
      -5.3,
    ),
  };
}

function projectedBounds(
  mesh: THREE.Mesh<THREE.PlaneGeometry>,
  camera: THREE.PerspectiveCamera,
  viewport: DOMRect,
): DOMRect {
  mesh.updateMatrixWorld(true);
  const positions = mesh.geometry.getAttribute("position");
  const points: THREE.Vector3[] = [];
  for (let index = 0; index < positions.count; index += 1) {
    points.push(
      new THREE.Vector3()
        .fromBufferAttribute(positions, index)
        .applyMatrix4(mesh.matrixWorld)
        .project(camera),
    );
  }
  const left = Math.min(
    ...points.map((point) => viewport.left + (point.x + 1) * viewport.width * 0.5),
  );
  const right = Math.max(
    ...points.map((point) => viewport.left + (point.x + 1) * viewport.width * 0.5),
  );
  const top = Math.min(
    ...points.map((point) => viewport.top + (1 - point.y) * viewport.height * 0.5),
  );
  const bottom = Math.max(
    ...points.map((point) => viewport.top + (1 - point.y) * viewport.height * 0.5),
  );
  return rect(left, top, right - left, bottom - top);
}

function contains(outer: DOMRect, inner: DOMRect): boolean {
  return inner.left >= outer.left - 1e-6 &&
    inner.top >= outer.top - 1e-6 &&
    inner.right <= outer.right + 1e-6 &&
    inner.bottom <= outer.bottom + 1e-6;
}

function intersects(left: DOMRect, right: DOMRect): boolean {
  return left.left < right.right - 1e-6 &&
    left.right > right.left + 1e-6 &&
    left.top < right.bottom - 1e-6 &&
    left.bottom > right.top + 1e-6;
}

function overlapRatio(left: DOMRect, right: DOMRect): number {
  const overlapWidth = Math.max(
    0,
    Math.min(left.right, right.right) - Math.max(left.left, right.left),
  );
  const overlapHeight = Math.max(
    0,
    Math.min(left.bottom, right.bottom) - Math.max(left.top, right.top),
  );
  const smallerArea = Math.min(
    left.width * left.height,
    right.width * right.height,
  );
  return smallerArea <= 0 ? 0 : overlapWidth * overlapHeight / smallerArea;
}

function edgeColorPeak(
  colors: THREE.BufferAttribute | THREE.InterleavedBufferAttribute,
  edgeIndex: number,
): number {
  const vertexIndex = edgeIndex * 2;
  return Math.max(
    colors.getX(vertexIndex),
    colors.getY(vertexIndex),
    colors.getZ(vertexIndex),
  );
}

function fakeCanvasContext(): Partial<CanvasRenderingContext2D> {
  return {
    beginPath: vi.fn(),
    clip: vi.fn(),
    clearRect: vi.fn(),
    closePath: vi.fn(),
    drawImage: vi.fn(),
    fill: vi.fn(),
    fillText: vi.fn(),
    lineTo: vi.fn(),
    measureText: vi.fn((value: string) => ({ width: value.length * 12 }) as TextMetrics),
    moveTo: vi.fn(),
    quadraticCurveTo: vi.fn(),
    restore: vi.fn(),
    save: vi.fn(),
    stroke: vi.fn(),
  };
}

function decodedImage(naturalWidth: number, naturalHeight: number): HTMLImageElement {
  const image = document.createElement("img");
  Object.defineProperties(image, {
    naturalWidth: { configurable: true, value: naturalWidth },
    naturalHeight: { configurable: true, value: naturalHeight },
  });
  return image;
}

function palette(
  overrides: Partial<Omit<ResolvedSpatialPalette, "key">>,
): ResolvedSpatialPalette {
  const values = {
    surface: "#06151c",
    text: "#edf7ff",
    muted: "#9eb3be",
    user: "#78a8ff",
    assistant: "#74dce5",
    neutral: "#a4b5bf",
    emphasis: "#9cf2e7",
    edgeMuted: "#52717b",
    ...overrides,
  };
  return {
    key: JSON.stringify(Object.values(values)),
    ...values,
  };
}

function mockRect(element: Element, value: DOMRect): void {
  element.getBoundingClientRect = () => value;
}

function rect(left: number, top: number, width: number, height: number): DOMRect {
  return {
    x: left,
    y: top,
    left,
    top,
    width,
    height,
    right: left + width,
    bottom: top + height,
    toJSON: () => ({}),
  };
}
