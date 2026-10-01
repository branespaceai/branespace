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
  SemanticParticleField,
} from "./semanticParticleField";
import { DARK_SPATIAL_PALETTE } from "../geometry/spatialPalette";
import { createCardTexture, sameTextureData } from "./semanticCardTexture";
import {
  fakeCanvasContext,
  messageAnchor,
  decodedImage,
  palette,
  mockRect,
  rect,
} from "./fixtures.test.fixture";

describe("semanticCardTexture", () => {

  beforeEach(() => {
    vi.spyOn(HTMLCanvasElement.prototype, "getContext").mockImplementation(
      () => fakeCanvasContext() as unknown as CanvasRenderingContext2D,
    );
  });


  afterEach(() => {
    vi.restoreAllMocks();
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
});

describe("semanticCardTexture glow", () => {
  afterEach(() => {
    vi.restoreAllMocks();
  });

  test("paints the pane glow and brackets, then resets canvas shadow state", () => {
    const shadowBlurs: number[] = [];
    const context = fakeCanvasContext();
    Object.defineProperty(context, "shadowBlur", {
      configurable: true,
      get: () => shadowBlurs.at(-1) ?? 0,
      set: (value: number) => shadowBlurs.push(value),
    });
    vi.spyOn(HTMLCanvasElement.prototype, "getContext").mockImplementation(
      () => context as unknown as CanvasRenderingContext2D,
    );

    const texture = createCardTexture(
      { id: "pane", type: "Related response", title: "Pane", summary: "Glowing" },
      DARK_SPATIAL_PALETTE,
    );

    expect(texture).toBeInstanceOf(THREE.CanvasTexture);
    expect(Math.max(...shadowBlurs)).toBeGreaterThan(0);
    expect(shadowBlurs.at(-1)).toBe(0);
    // Surface, glow edge, crisp edge, four brackets and the eyebrow rule.
    expect(context.stroke).toHaveBeenCalledTimes(7);
    // The surface and a message's point glyph.
    expect(context.fill).toHaveBeenCalledTimes(2);
    texture?.dispose();
  });

  test("marks the kind of brane with a glyph before the eyebrow, and tells kinds apart", () => {
    const context = fakeCanvasContext();
    vi.spyOn(HTMLCanvasElement.prototype, "getContext").mockImplementation(
      () => context as unknown as CanvasRenderingContext2D,
    );
    const record = { id: "r", type: "Account details", title: "OpenAI", summary: "AI partner", sourceKind: "module" as const };
    const texture = createCardTexture(record, DARK_SPATIAL_PALETTE);
    expect(texture).toBeInstanceOf(THREE.CanvasTexture);
    // A record's square is stroked, so the eyebrow text starts past it.
    expect(context.stroke).toHaveBeenCalledTimes(8);
    expect(context.fill).toHaveBeenCalledOnce();
    expect(context.fillText).toHaveBeenCalledWith("ACCOUNT DETAILS", 60, 52, 542);
    expect(sameTextureData(record, { ...record, sourceKind: "conversation" })).toBe(false);
    texture?.dispose();
  });
});
