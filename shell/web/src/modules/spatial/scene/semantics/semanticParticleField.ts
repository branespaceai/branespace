import * as THREE from "three";
import {
  type DomAnchorProvider,
  type SpatialMessageAnchor,
  type SpatialPrimarySeed,
} from "../geometry/domAnchorProvider";
import {
  stepCriticalScalar,
  stepCriticalVector,
} from "../conversation/motion";
import {
  DARK_SPATIAL_PALETTE,
  type ResolvedSpatialPalette,
} from "../geometry/spatialPalette";
import {
  compareOpaqueSpatialIds,
} from "../geometry/spatialIdentityOrder";
import {
  type SemanticRelationInput,
  type SemanticFieldInteraction,
  semanticRelationKey,
  resolveSemanticRelationFocus,
  selectReaderSemanticRelations,
  semanticRelationOrdinalSalience,
  compareReaderRelations,
} from "./semanticRelations";
import {
  type SemanticScreenRect,
  type ReaderArtifactLayout,
  type ReaderArtifactPresentation,
  BASE_CARD_ASPECT,
  readerArtifactPresentation,
  placeReaderSemanticArtifact,
  normalizeScreenRect,
  screenRectsSignature,
  anchorSignature,
} from "./readerSemanticLayout";
import {
  createCardTexture,
  sameTextureData,
} from "./semanticCardTexture";
import { HOT_LIGHT } from "../renderer/sceneGeometry";

export type SemanticFieldMode = "reader" | "helix" | "sphere";

export interface SemanticSatelliteInput {
  readonly id: string;
  readonly type: string;
  readonly title: string;
  readonly summary: string;
  readonly role?: "user" | "assistant" | "neutral";
  readonly accent?: string;
  readonly sessionId?: string;
  /** Already-decoded, Shell-custodied image used only by this projection. */
  readonly thumbnail?: HTMLImageElement;
  /** Stable exact-content identity used to invalidate the disposable texture. */
  readonly thumbnailIdentity?: string;
}

export interface SemanticFieldPick {
  readonly satelliteId: string;
  readonly anchorId: string;
}

export interface SemanticFieldProjectionStatus {
  /** Semantic labels that are currently represented by GPU card meshes. */
  readonly renderedSatelliteIds: readonly string[];
  /** Semantic labels withheld because a readable card texture could not be made. */
  readonly omittedSatelliteIds: readonly string[];
}

interface SatelliteRecord {
  data: SemanticSatelliteInput;
  readonly mesh: THREE.Mesh<THREE.PlaneGeometry, THREE.MeshBasicMaterial>;
  readonly material: THREE.MeshBasicMaterial;
  texture?: THREE.CanvasTexture;
  readonly velocity: THREE.Vector3;
  readonly targetPosition: THREE.Vector3;
  readonly targetQuaternion: THREE.Quaternion;
  readonly scaleVelocity: THREE.Vector3;
  readonly targetScale: THREE.Vector3;
  opacity: number;
  opacityVelocity: number;
  targetOpacity: number;
  anchorId?: string;
}

const MAX_RENDERED_SATELLITES = 64;

const MAX_RENDERED_RELATIONS = 192;

const PARTICLE_SPRING_FREQUENCY = 10;

const READER_ENTRY_PARTICLE_SPRING_FREQUENCY = 6.2;

const PARTICLE_ORIENTATION_FREQUENCY = 8;

const BASE_CARD_WIDTH_WORLD = 2.15;

const ORIENTATION_EPSILON = 0.0008;

const FULL_SPATIAL_MIN_DEPTH = 1.35;

const FULL_SPATIAL_SCORE_DEPTH = 3.65;

const GOLDEN_ANGLE = Math.PI * (3 - Math.sqrt(5));

const EDGE_END_DIM = 0.7;

/** Scan pulse: edge lengths per second, and its length as a fraction of the edge. */
const PULSE_SPEED = 0.6;

const PULSE_LENGTH = 0.16;

const PULSE_TAIL_DIM = 0.25;

/** The reticle lands on its particle from slightly outside, then holds. */
const RETICLE_SNAP_SECONDS = 0.18;

const RETICLE_START_SCALE = 1.45;

const RETICLE_MARGIN = 1.16;

const RETICLE_ARM = 0.22;

/**
 * Sparse semantic neighborhood projection. Every card and every edge must be
 * justified by supplied projection data; this class never creates ambient
 * dots, random particles or decorative relations.
 */
export class SemanticParticleField {
  readonly #group = new THREE.Group();
  readonly #records = new Map<string, SatelliteRecord>();
  readonly #raycaster = new THREE.Raycaster();
  readonly #pointer = new THREE.Vector2();
  readonly #cardGeometry = new THREE.PlaneGeometry(
    BASE_CARD_WIDTH_WORLD,
    BASE_CARD_WIDTH_WORLD / BASE_CARD_ASPECT,
  );
  readonly #edgeGeometry = new THREE.BufferGeometry();
  readonly #edgeMaterial = new THREE.LineBasicMaterial({
    color: 0xffffff,
    // Relation wiring exists only as a transient hover highlight. Keeping it
    // above card depth prevents the selected connection appearing severed.
    depthTest: false,
    depthWrite: false,
    opacity: 0.72,
    transparent: true,
    vertexColors: true,
    blending: THREE.AdditiveBlending,
  });
  readonly #edges = new THREE.LineSegments(
    this.#edgeGeometry,
    this.#edgeMaterial,
  );
  // A scan pulse travels each lit edge away from the hovered end; it is hot
  // so the bloom pass reads it as light. It only ever rides an existing edge.
  readonly #pulseGeometry = new THREE.BufferGeometry();
  readonly #pulseMaterial = new THREE.LineBasicMaterial({
    color: 0xffffff,
    depthTest: false,
    depthWrite: false,
    opacity: 0.95,
    transparent: true,
    vertexColors: true,
    blending: THREE.AdditiveBlending,
  });
  readonly #pulses = new THREE.LineSegments(this.#pulseGeometry, this.#pulseMaterial);
  #pulsePositions = new Float32Array(0);
  #pulseColors = new Float32Array(0);
  #pulsePhase = 0;
  #pulseFocusKey = "";
  // A bracket reticle snaps onto the hovered, else selected, particle.
  readonly #reticleMaterial = new THREE.LineBasicMaterial({
    color: 0xffffff,
    depthTest: false,
    depthWrite: false,
    opacity: 0.9,
    transparent: true,
    blending: THREE.AdditiveBlending,
  });
  readonly #reticle = new THREE.LineSegments(createBracketGeometry(RETICLE_ARM), this.#reticleMaterial);
  #reticleTargetId: string | undefined;
  #reticleSnapRemaining = 0;
  #relations: readonly SemanticRelationInput[] = [];
  #anchors: ReadonlyMap<string, SpatialMessageAnchor> = new Map();
  #spatialLayout: ReadonlyMap<string, THREE.Vector3> = new Map();
  readonly #readerEntrySeedById = new Map<string, SpatialPrimarySeed>();
  #readerEntryTransition = false;
  #readerExclusions: readonly SemanticScreenRect[] = [];
  #anchorSignature = "";
  #interaction: SemanticFieldInteraction = {};
  #mode: SemanticFieldMode = "reader";
  #readerProjectionEnabled = true;
  #edgePositions = new Float32Array(0);
  #edgeColors = new Float32Array(0);
  #palette = DARK_SPATIAL_PALETTE;
  #dirty = true;

  constructor(
    readonly scene: THREE.Scene,
    readonly camera: THREE.PerspectiveCamera,
    readonly canvas: HTMLCanvasElement,
    readonly coordinates: DomAnchorProvider,
  ) {
    this.#group.name = "semantic-particle-field";
    this.#edges.name = "semantic-relation-edges";
    // Positions are rewritten for each hovered relation subset. Do not let a
    // cached bound from an earlier hover cull the next connection.
    this.#edges.frustumCulled = false;
    this.#pulses.name = "semantic-relation-pulses";
    this.#pulses.frustumCulled = false;
    this.#pulses.renderOrder = 20;
    this.#pulses.visible = false;
    this.#reticle.name = "semantic-satellite-reticle";
    this.#reticle.frustumCulled = false;
    this.#reticle.renderOrder = 21;
    this.#reticle.visible = false;
    this.#group.add(this.#edges, this.#pulses, this.#reticle);
    this.scene.add(this.#group);
  }

  sync(
    satellites: readonly SemanticSatelliteInput[],
    relations: readonly SemanticRelationInput[],
  ): SemanticFieldProjectionStatus {
    const satellitesById = new Map<string, SemanticSatelliteInput>();
    for (const satellite of satellites) {
      if (!satellitesById.has(satellite.id)) satellitesById.set(satellite.id, satellite);
    }
    const relationKeys = new Set<string>();
    const validRelations = relations
      .filter((relation) => satellitesById.has(relation.satelliteId))
      .map((relation) => ({
        ...relation,
        rank: Number.isSafeInteger(relation.rank) && (relation.rank ?? 0) > 0
          ? relation.rank
          : undefined,
        streamOrder:
          Number.isSafeInteger(relation.streamOrder) &&
            (relation.streamOrder ?? -1) >= 0
            ? relation.streamOrder
            : 0,
        similarity: THREE.MathUtils.clamp(relation.similarity, 0, 1),
      }))
      .sort(compareReaderRelations)
      .filter((relation) => {
        const key = semanticRelationKey(relation);
        if (relationKeys.has(key)) return false;
        relationKeys.add(key);
        return true;
      })
      .slice(0, MAX_RENDERED_RELATIONS);
    const connectedIds = new Set<string>();
    for (const relation of validRelations) {
      if (
        connectedIds.size >= MAX_RENDERED_SATELLITES &&
        !connectedIds.has(relation.satelliteId)
      ) {
        continue;
      }
      connectedIds.add(relation.satelliteId);
    }

    for (const [id, record] of this.#records) {
      if (connectedIds.has(id)) continue;
      this.#disposeRecord(record);
      this.#records.delete(id);
    }

    const renderableIds = new Set<string>();
    for (const id of connectedIds) {
      const data = satellitesById.get(id);
      if (data === undefined) continue;
      const existing = this.#records.get(id);
      if (existing !== undefined) {
        if (!sameTextureData(existing.data, data)) {
          const texture = createCardTexture(data, this.#palette);
          if (texture === undefined) {
            this.#disposeRecord(existing);
            this.#records.delete(id);
            continue;
          }
          existing.texture?.dispose();
          existing.texture = texture;
          existing.material.map = texture;
          existing.material.needsUpdate = true;
        }
        existing.data = data;
        renderableIds.add(id);
        continue;
      }

      const texture = createCardTexture(data, this.#palette);
      if (texture === undefined) continue;
      const material = new THREE.MeshBasicMaterial({
        alphaTest: 0.04,
        color: 0xffffff,
        depthTest: true,
        depthWrite: true,
        map: texture,
        opacity: 0,
        side: THREE.DoubleSide,
        transparent: true,
      });
      const mesh = new THREE.Mesh(this.#cardGeometry, material);
      mesh.name = `semantic-satellite:${data.id}`;
      mesh.userData.satelliteId = data.id;
      mesh.visible = false;
      mesh.scale.setScalar(0.01);
      this.#group.add(mesh);
      this.#records.set(id, {
        data,
        mesh,
        material,
        texture,
        velocity: new THREE.Vector3(),
        targetPosition: new THREE.Vector3(),
        targetQuaternion: new THREE.Quaternion(),
        scaleVelocity: new THREE.Vector3(),
        targetScale: new THREE.Vector3(),
        opacity: 0,
        opacityVelocity: 0,
        targetOpacity: 0,
      });
      renderableIds.add(id);
    }

    const omittedSatelliteIds = [...connectedIds].filter(
      (id) => !renderableIds.has(id),
    );
    if (omittedSatelliteIds.length > 0) {
      // A mixed GPU/DOM semantic layer would have two independent placement
      // passes and could make a successful GPU label collide with a DOM
      // fallback label. Fail the semantic layer over as one unit instead: the
      // Shell receives every connected id and presents the exact labels in its
      // measured, pointer-transparent DOM reader fallback.
      for (const record of this.#records.values()) this.#disposeRecord(record);
      this.#records.clear();
      renderableIds.clear();
    }

    this.#relations = validRelations.filter((relation) =>
      renderableIds.has(relation.satelliteId)
    );
    this.#allocateEdges(this.#relations.length);
    this.#resolveTargets();
    this.#dirty = true;
    return {
      renderedSatelliteIds: [...renderableIds],
      omittedSatelliteIds: omittedSatelliteIds.length > 0
        ? [...connectedIds]
        : [],
    };
  }

  setMode(mode: SemanticFieldMode): void {
    if (this.#mode === mode) return;
    const enteringSpatial = this.#mode === "reader" && mode !== "reader";
    this.#mode = mode;
    this.#resolveTargets();
    if (enteringSpatial) {
      this.#readerEntryTransition = true;
      this.#applyReaderEntrySeeds();
    } else if (mode === "reader") {
      this.#readerEntryTransition = false;
      this.#readerEntrySeedById.clear();
    }
    this.#dirty = true;
  }

  /**
   * Captures disposable DOM geometry for the next reader-to-spatial morph.
   * Exact ids are the only bridge between the DOM grid and GPU projection.
   */
  setReaderEntrySeeds(seeds: readonly SpatialPrimarySeed[]): void {
    this.#readerEntrySeedById.clear();
    for (const seed of seeds) this.#readerEntrySeedById.set(seed.id, seed);
  }

  /**
   * Supplies canonical world-space positions for full-spatial satellites.
   * Values are cloned so a layout producer can safely reuse its vectors after
   * handing the projection to this field. An empty map restores the bounded
   * anchor-relative fallback placement.
   */
  setSpatialLayout(layout: ReadonlyMap<string, THREE.Vector3>): void {
    this.#spatialLayout = new Map(
      [...layout].map(
        ([satelliteId, position]): [string, THREE.Vector3] => [
          satelliteId,
          position.clone(),
        ],
      ),
    );
    this.#resolveTargets();
    this.#dirty = true;
  }

  setReaderProjectionEnabled(enabled: boolean): void {
    if (this.#readerProjectionEnabled === enabled) return;
    this.#readerProjectionEnabled = enabled;
    this.#resolveTargets();
    this.#dirty = true;
  }

  setPalette(palette: ResolvedSpatialPalette): void {
    if (this.#palette.key === palette.key) return;
    this.#palette = palette;
    for (const record of this.#records.values()) {
      const texture = createCardTexture(record.data, palette);
      if (texture === undefined) continue;
      record.texture?.dispose();
      record.texture = texture;
      record.material.map = texture;
      // Canvas textures contain their final semantic colors. Any material
      // tint would multiply those colors and make light palettes unreadable.
      record.material.color.set(0xffffff);
      record.material.needsUpdate = true;
    }
    this.#resolveTargets();
    this.#dirty = true;
  }

  setAnchors(
    anchors: ReadonlyMap<string, SpatialMessageAnchor>,
    readerExclusions: readonly SemanticScreenRect[] = [],
  ): void {
    const normalizedExclusions = readerExclusions
      .map(normalizeScreenRect)
      .filter((rect) => rect.width > 0 && rect.height > 0);
    const signature = `${anchorSignature(anchors)}|${screenRectsSignature(normalizedExclusions)}`;
    if (signature === this.#anchorSignature) return;
    this.#anchorSignature = signature;
    this.#anchors = anchors;
    this.#readerExclusions = normalizedExclusions;
    this.#resolveTargets();
    this.#dirty = true;
  }

  setInteraction(interaction: SemanticFieldInteraction): void {
    this.#interaction = interaction;
    this.#resolveTargets();
    this.#dirty = true;
  }

  update(dt: number, immediate = false): boolean {
    // Reader artifacts occupy screen-space safe slots. Teleporting between
    // those slots prevents a spring transition from crossing DOM content.
    // Full spatial mode retains its real-depth motion and camera navigation.
    const settleImmediately = immediate || this.#mode === "reader";
    const springFrequency = this.#readerEntryTransition
      ? READER_ENTRY_PARTICLE_SPRING_FREQUENCY
      : PARTICLE_SPRING_FREQUENCY;
    let moving = false;
    for (const record of this.#records.values()) {
      moving = stepCriticalVector(
        record.mesh.position,
        record.velocity,
        record.targetPosition,
        springFrequency,
        dt,
        settleImmediately,
      ) || moving;
      moving = stepCriticalVector(
        record.mesh.scale,
        record.scaleVelocity,
        record.targetScale,
        springFrequency,
        dt,
        settleImmediately,
      ) || moving;
      const opacity = stepCriticalScalar(
        record.opacity,
        record.opacityVelocity,
        record.targetOpacity,
        springFrequency,
        dt,
        settleImmediately,
        0.002,
      );
      record.opacity = opacity.value;
      record.opacityVelocity = opacity.velocity;
      record.material.opacity = THREE.MathUtils.clamp(record.opacity, 0, 1);
      record.mesh.visible = record.material.opacity > 0.005;
      moving = opacity.moving || moving;
      if (this.#mode !== "reader") {
        // Full-spatial cards are billboards: orbiting the live camera must not
        // leave their text planes facing a stale, fixed gallery viewpoint.
        this.camera.getWorldQuaternion(record.targetQuaternion);
      }
      moving = stepDampedQuaternion(
        record.mesh.quaternion,
        record.targetQuaternion,
        PARTICLE_ORIENTATION_FREQUENCY,
        dt,
        settleImmediately,
      ) || moving;
    }
    this.#updateEdges(dt, immediate);
    moving = this.#updateReticle(dt, immediate) || moving;
    const wasDirty = this.#dirty;
    this.#dirty = false;
    if (
      this.#readerEntryTransition &&
      (immediate || (!moving && !wasDirty))
    ) {
      this.#readerEntryTransition = false;
    }
    return moving || wasDirty;
  }

  pick(
    clientX: number,
    clientY: number,
    occluders: readonly THREE.Object3D[] = [],
  ): SemanticFieldPick | undefined {
    if (this.#mode === "reader") return undefined;
    const rect = this.canvas.getBoundingClientRect();
    if (rect.width <= 0 || rect.height <= 0) return undefined;
    this.#pointer.set(
      ((clientX - rect.left) / rect.width) * 2 - 1,
      -((clientY - rect.top) / rect.height) * 2 + 1,
    );
    this.camera.updateMatrixWorld();
    this.#raycaster.setFromCamera(this.#pointer, this.camera);
    const meshes = [...this.#records.values()]
      .filter((record) => record.mesh.visible)
      .map((record) => record.mesh);
    const hit = this.#raycaster.intersectObjects(meshes, false)[0];
    if (hit === undefined) return undefined;
    const occluder = this.#raycaster.intersectObjects([...occluders], false)[0];
    if (occluder !== undefined && occluder.distance <= hit.distance + 1e-5) {
      return undefined;
    }
    const satelliteId = hit?.object.userData.satelliteId;
    if (typeof satelliteId !== "string") return undefined;
    const record = this.#records.get(satelliteId);
    if (record?.anchorId === undefined) return undefined;
    return { satelliteId, anchorId: record.anchorId };
  }

  focusPosition(satelliteId: string): THREE.Vector3 | undefined {
    return this.#records.get(satelliteId)?.targetPosition.clone();
  }

  /** Copies the current spring position without exposing renderer-owned state. */
  copyLivePosition(satelliteId: string, target: THREE.Vector3): boolean {
    const record = this.#records.get(satelliteId);
    if (record === undefined) return false;
    target.copy(record.mesh.position);
    return true;
  }

  hasSatellite(satelliteId: string): boolean {
    return this.#records.has(satelliteId);
  }

  dispose(): void {
    for (const record of this.#records.values()) this.#disposeRecord(record);
    this.#records.clear();
    this.#cardGeometry.dispose();
    this.#edgeGeometry.dispose();
    this.#edgeMaterial.dispose();
    this.#pulseGeometry.dispose();
    this.#pulseMaterial.dispose();
    this.#reticle.geometry.dispose();
    this.#reticleMaterial.dispose();
    this.#group.removeFromParent();
  }

  #resolveTargets(): void {
    const relationFocus = resolveSemanticRelationFocus(
      this.#relations,
      this.#interaction,
    );
    const bestRelationBySatellite = new Map<string, SemanticRelationInput>();
    for (const relation of this.#relations) {
      const hasAnchor = this.#anchors.has(relation.anchorId);
      const hasFullSpatialTarget = this.#mode !== "reader" &&
        this.#spatialLayout.has(relation.satelliteId);
      if (!hasAnchor && !hasFullSpatialTarget) continue;
      if (!bestRelationBySatellite.has(relation.satelliteId)) {
        bestRelationBySatellite.set(relation.satelliteId, relation);
      }
    }
    const satellitesByAnchor = new Map<string, string[]>();
    for (const [satelliteId, relation] of bestRelationBySatellite) {
      const current = satellitesByAnchor.get(relation.anchorId) ?? [];
      current.push(satelliteId);
      satellitesByAnchor.set(relation.anchorId, current);
    }
    for (const ids of satellitesByAnchor.values()) {
      ids.sort((leftId, rightId) => {
        const left = bestRelationBySatellite.get(leftId);
        const right = bestRelationBySatellite.get(rightId);
        const leftStream = left?.streamOrder ?? 0;
        const rightStream = right?.streamOrder ?? 0;
        return (left?.rank ?? Number.MAX_SAFE_INTEGER) -
            (right?.rank ?? Number.MAX_SAFE_INTEGER) ||
          leftStream - rightStream ||
          (leftStream === rightStream
            ? (right?.similarity ?? 0) - (left?.similarity ?? 0)
            : 0) ||
          compareOpaqueSpatialIds(leftId, rightId);
      });
    }

    const visibleReaderRelations = [...bestRelationBySatellite.values()].filter(
      (relation) => this.#anchors.get(relation.anchorId)?.visible === true,
    );
    const readerCandidatePool = selectReaderSemanticRelations(
      visibleReaderRelations,
      visibleReaderRelations.length,
    );
    const cameraForward = new THREE.Vector3();
    this.camera.getWorldDirection(cameraForward).normalize();

    const readerCanvasRect = this.canvas.getBoundingClientRect();
    const readerViewport = normalizeScreenRect(readerCanvasRect);
    const readerOccupied: SemanticScreenRect[] = [
      ...[...this.#anchors.values()]
        .filter((anchor) => anchor.visible)
        .map((anchor) => normalizeScreenRect(anchor.rect)),
      ...this.#readerExclusions,
    ];
    const readerPlaced: SemanticScreenRect[] = [];
    const readerPlacementBySatellite = new Map<
      string,
      {
        readonly layout: ReaderArtifactLayout;
        readonly presentation: ReaderArtifactPresentation;
      }
    >();
    if (this.#mode === "reader") {
      const successfulPlacements: Array<{
        readonly relation: SemanticRelationInput;
        readonly layout: ReaderArtifactLayout;
      }> = [];
      for (const relation of readerCandidatePool) {
        const anchor = this.#anchors.get(relation.anchorId);
        if (anchor?.visible !== true) continue;
        const layout = placeReaderSemanticArtifact({
          anchor,
          viewport: readerViewport,
          occupied: readerOccupied,
          artifacts: readerPlaced,
        });
        if (layout === undefined) continue;
        readerPlaced.push(layout.rect);
        successfulPlacements.push({ relation, layout });
      }
      for (const [index, placement] of successfulPlacements.entries()) {
        readerPlacementBySatellite.set(placement.relation.satelliteId, {
          layout: placement.layout,
          presentation: readerArtifactPresentation(
            index,
            successfulPlacements.length,
            semanticRelationOrdinalSalience(
              placement.relation.rank,
              index,
            ),
          ),
        });
      }
    }

    for (const [satelliteId, record] of this.#records) {
      const relation = bestRelationBySatellite.get(satelliteId);
      const anchor = relation === undefined
        ? undefined
        : this.#anchors.get(relation.anchorId);
      const spatialTarget = this.#mode === "reader"
        ? undefined
        : this.#spatialLayout.get(satelliteId);
      record.anchorId = relation?.anchorId;
      if (
        relation === undefined ||
        (anchor === undefined && spatialTarget === undefined)
      ) {
        record.targetOpacity = 0;
        record.targetScale.setScalar(0.01);
        continue;
      }

      if (this.#mode === "reader" && !this.#readerProjectionEnabled) {
        record.targetOpacity = 0;
        record.targetScale.setScalar(0.01);
        continue;
      }

      const cluster = satellitesByAnchor.get(relation.anchorId) ?? [satelliteId];
      const index = Math.max(0, cluster.indexOf(satelliteId));
      const visualSalience = semanticRelationOrdinalSalience(
        relation.rank,
        index,
      );
      let readerScale: number | undefined;
      let readerOpacity: number | undefined;
      if (this.#mode === "reader") {
        if (anchor === undefined) {
          record.targetOpacity = 0;
          record.targetScale.setScalar(0.01);
          continue;
        }
        const readerPlacement = readerPlacementBySatellite.get(satelliteId);
        if (readerPlacement === undefined) {
          record.targetOpacity = 0;
          record.targetScale.setScalar(0.01);
          continue;
        }
        const { layout, presentation } = readerPlacement;
        const anchorCameraDepth = anchor.world
          .clone()
          .sub(this.camera.position)
          .dot(cameraForward);
        const targetCameraDepth = Math.max(
          this.camera.near + 0.1,
          anchorCameraDepth + presentation.cameraDepthOffset,
        );
        record.targetPosition.copy(
          this.coordinates.screenToWorldAtCameraDepth(
            layout.centerX,
            layout.centerY,
            targetCameraDepth,
            readerCanvasRect,
          ),
        );
        readerScale = layout.width *
          this.coordinates.worldPerPixelAtCameraDepth(targetCameraDepth) /
          BASE_CARD_WIDTH_WORLD * presentation.scale;
        readerOpacity = presentation.opacity;
        // Camera-parallel orientation and depth-compensated scale preserve the
        // solver's nominal safety envelope while still exposing real Z layers.
        record.targetQuaternion.copy(this.camera.quaternion);
        record.material.depthWrite = false;
        record.mesh.renderOrder = 13;
      } else {
        const target = spatialTarget ??
          (anchor === undefined
            ? undefined
            : fullSpatialSatelliteTarget(
                anchor,
                satelliteId,
                index,
                visualSalience,
              ));
        if (target === undefined) {
          record.targetOpacity = 0;
          record.targetScale.setScalar(0.01);
          continue;
        }
        record.targetPosition.copy(target);
        this.camera.getWorldQuaternion(record.targetQuaternion);
        record.material.depthWrite = true;
        record.mesh.renderOrder = 0;
      }

      const selected = satelliteId === this.#interaction.selectedSatelliteId;
      const hovered = satelliteId === this.#interaction.hoveredSatelliteId ||
        (this.#interaction.hoveredPrimaryId !== undefined &&
          relationFocus.satelliteIds.has(satelliteId));
      const focusActive = this.#interaction.sourceFocusActive === true ||
        relationFocus.active;
      const incident = this.#interaction.sourceFocusActive === true
        ? this.#interaction.emphasizedSatelliteIds?.has(satelliteId) === true
        : !relationFocus.active || relationFocus.satelliteIds.has(satelliteId);
      const muted = focusActive && !incident;
      record.targetScale.setScalar(
        this.#mode === "reader"
          ? readerScale ?? 0.01
          : (0.78 + visualSalience * 0.24) *
            (selected ? 1.18 : hovered ? 1.14 : muted ? 0.82 : 1),
      );
      record.targetOpacity = this.#mode === "reader"
        ? readerOpacity ?? 0
        : hovered || selected
          ? 1
          : muted
            ? 0.1
            : focusActive
              ? 0.82 + visualSalience * 0.16
              : anchor?.overscanOnly === true
                ? 0.26
                : 0.62 + visualSalience * 0.34;
      // Selection is communicated through scale and opacity. Keep the
      // material neutral so it never tints the theme-resolved card texture.
      record.material.color.set(0xffffff);
    }
  }

  #applyReaderEntrySeeds(): void {
    const worldPerPixel = this.coordinates.worldPerPixelAtZ(
      this.coordinates.worldZ,
    );
    for (const [satelliteId, record] of this.#records) {
      const seed = this.#readerEntrySeedById.get(satelliteId);
      const hasVisibleSource = seed?.visible === true &&
        seed.rect.width > 0 && seed.rect.height > 0;
      if (hasVisibleSource && seed !== undefined) {
        record.mesh.position.copy(
          this.coordinates.screenToWorldAtZ(
            seed.rect.left + seed.rect.width * 0.5,
            seed.rect.top + seed.rect.height * 0.5,
            this.coordinates.worldZ,
          ),
        );
        const scaleX = Math.max(
          0.01,
          seed.rect.width * worldPerPixel / BASE_CARD_WIDTH_WORLD,
        );
        const scaleY = Math.max(
          0.01,
          seed.rect.height * worldPerPixel /
            (BASE_CARD_WIDTH_WORLD / BASE_CARD_ASPECT),
        );
        record.mesh.scale.set(
          scaleX,
          scaleY,
          Math.sqrt(scaleX * scaleY),
        );
        record.opacity = 1;
      } else {
        // A spatial object without a visible 2D counterpart must not fly in
        // from an invented origin. It starts at its true target and fades in.
        record.mesh.position.copy(record.targetPosition);
        record.mesh.scale.copy(record.targetScale);
        record.opacity = 0;
      }
      record.velocity.set(0, 0, 0);
      record.scaleVelocity.set(0, 0, 0);
      record.opacityVelocity = 0;
      record.mesh.quaternion.copy(record.targetQuaternion);
      record.material.opacity = record.opacity;
      record.mesh.visible = record.opacity > 0.005;
    }
    this.#readerEntrySeedById.clear();
  }

  #allocateEdges(edgeCount: number): void {
    this.#edgePositions = new Float32Array(edgeCount * 6);
    this.#edgeColors = new Float32Array(edgeCount * 6);
    this.#edgeGeometry.setAttribute(
      "position",
      new THREE.BufferAttribute(this.#edgePositions, 3),
    );
    this.#edgeGeometry.setAttribute(
      "color",
      new THREE.BufferAttribute(this.#edgeColors, 3),
    );
    this.#edgeGeometry.setDrawRange(0, 0);
    this.#pulsePositions = new Float32Array(edgeCount * 6);
    this.#pulseColors = new Float32Array(edgeCount * 6);
    this.#pulseGeometry.setAttribute(
      "position",
      new THREE.BufferAttribute(this.#pulsePositions, 3),
    );
    this.#pulseGeometry.setAttribute(
      "color",
      new THREE.BufferAttribute(this.#pulseColors, 3),
    );
    this.#pulseGeometry.setDrawRange(0, 0);
  }

  #hideEdges(): void {
    this.#edgeGeometry.setDrawRange(0, 0);
    this.#edges.visible = false;
    this.#pulseGeometry.setDrawRange(0, 0);
    this.#pulses.visible = false;
    this.#pulseFocusKey = "";
  }

  #updateEdges(dt: number, immediate: boolean): void {
    if (this.#mode === "reader") {
      this.#hideEdges();
      return;
    }
    const relationFocus = resolveSemanticRelationFocus(
      this.#relations,
      this.#interaction,
    );
    const hoverFocus = relationFocus.source === "hovered-primary" ||
      relationFocus.source === "hovered-satellite";
    if (this.#interaction.sourceFocusActive === true || !hoverFocus) {
      this.#hideEdges();
      return;
    }
    // The pulse leaves the hovered end the moment a new target is hovered.
    const fromSatellite = relationFocus.source === "hovered-satellite";
    const focusKey = `${relationFocus.source}:${fromSatellite
      ? this.#interaction.hoveredSatelliteId
      : this.#interaction.hoveredPrimaryId}`;
    if (focusKey !== this.#pulseFocusKey) {
      this.#pulseFocusKey = focusKey;
      this.#pulsePhase = 0;
    } else if (!immediate) {
      this.#pulsePhase = (this.#pulsePhase + Math.max(0, dt) * PULSE_SPEED) % 1;
    }
    const pulseHead = this.#pulsePhase;
    const pulseTail = Math.max(0, pulseHead - PULSE_LENGTH);
    const color = colorFromCss(this.#palette.hologram);
    let edgeIndex = 0;
    for (const relation of this.#relations) {
      if (!relationFocus.relationKeys.has(semanticRelationKey(relation))) {
        continue;
      }
      const anchor = this.#anchors.get(relation.anchorId);
      const record = this.#records.get(relation.satelliteId);
      if (anchor === undefined || record === undefined || !record.mesh.visible) continue;
      const offset = edgeIndex * 6;
      this.#edgePositions.set(
        [
          anchor.world.x,
          anchor.world.y,
          anchor.world.z,
          record.mesh.position.x,
          record.mesh.position.y,
          record.mesh.position.z,
        ],
        offset,
      );
      // The link is lit from the hovered end and fades toward the other,
      // matching the scene's other hologram links.
      const anchorDim = fromSatellite ? EDGE_END_DIM : 1;
      const satelliteDim = fromSatellite ? 1 : EDGE_END_DIM;
      this.#edgeColors.set(
        [
          color.r * anchorDim,
          color.g * anchorDim,
          color.b * anchorDim,
          color.r * satelliteDim,
          color.g * satelliteDim,
          color.b * satelliteDim,
        ],
        offset,
      );
      const start = fromSatellite ? record.mesh.position : anchor.world;
      const end = fromSatellite ? anchor.world : record.mesh.position;
      this.#pulsePositions.set(
        [
          THREE.MathUtils.lerp(start.x, end.x, pulseTail),
          THREE.MathUtils.lerp(start.y, end.y, pulseTail),
          THREE.MathUtils.lerp(start.z, end.z, pulseTail),
          THREE.MathUtils.lerp(start.x, end.x, pulseHead),
          THREE.MathUtils.lerp(start.y, end.y, pulseHead),
          THREE.MathUtils.lerp(start.z, end.z, pulseHead),
        ],
        offset,
      );
      const hot = HOT_LIGHT;
      this.#pulseColors.set(
        [
          color.r * hot * PULSE_TAIL_DIM,
          color.g * hot * PULSE_TAIL_DIM,
          color.b * hot * PULSE_TAIL_DIM,
          color.r * hot,
          color.g * hot,
          color.b * hot,
        ],
        offset,
      );
      edgeIndex += 1;
    }
    const positions = this.#edgeGeometry.getAttribute("position");
    const colors = this.#edgeGeometry.getAttribute("color");
    positions.needsUpdate = true;
    colors.needsUpdate = true;
    this.#edgeGeometry.setDrawRange(0, edgeIndex * 2);
    this.#edges.visible = edgeIndex > 0;
    this.#pulseGeometry.getAttribute("position").needsUpdate = true;
    this.#pulseGeometry.getAttribute("color").needsUpdate = true;
    // Still frames (reduced motion) show the lit edge without a scan pulse.
    this.#pulseGeometry.setDrawRange(0, immediate ? 0 : edgeIndex * 2);
    this.#pulses.visible = !immediate && edgeIndex > 0;
  }

  /** Snaps the bracket onto the hovered, else selected, visible particle. */
  #updateReticle(dt: number, immediate: boolean): boolean {
    const targetId = this.#mode === "reader"
      ? undefined
      : this.#interaction.hoveredSatelliteId ?? this.#interaction.selectedSatelliteId;
    const record = targetId === undefined ? undefined : this.#records.get(targetId);
    if (record === undefined || !record.mesh.visible) {
      this.#reticle.visible = false;
      this.#reticleTargetId = undefined;
      this.#reticleSnapRemaining = 0;
      return false;
    }
    if (targetId !== this.#reticleTargetId) {
      this.#reticleTargetId = targetId;
      this.#reticleSnapRemaining = immediate ? 0 : RETICLE_SNAP_SECONDS;
    } else if (this.#reticleSnapRemaining > 0) {
      this.#reticleSnapRemaining = immediate
        ? 0
        : Math.max(0, this.#reticleSnapRemaining - Math.max(0, dt));
    }
    const snap = this.#reticleSnapRemaining / RETICLE_SNAP_SECONDS;
    const spread = 1 + (RETICLE_START_SCALE - 1) * snap * snap;
    this.#reticle.position.copy(record.mesh.position);
    this.#reticle.quaternion.copy(record.mesh.quaternion);
    this.#reticle.scale.set(
      record.mesh.scale.x * BASE_CARD_WIDTH_WORLD * RETICLE_MARGIN * spread,
      record.mesh.scale.y * (BASE_CARD_WIDTH_WORLD / BASE_CARD_ASPECT) * RETICLE_MARGIN * spread,
      1,
    );
    this.#reticleMaterial.color.set(colorFromCss(this.#palette.hologram)).multiplyScalar(HOT_LIGHT);
    this.#reticle.visible = true;
    return this.#reticleSnapRemaining > 0;
  }

  #disposeRecord(record: SatelliteRecord): void {
    record.mesh.removeFromParent();
    record.texture?.dispose();
    record.material.dispose();
  }
}

function colorFromCss(value: string): THREE.Color {
  return new THREE.Color().setStyle(value);
}

/** Four corner brackets of a unit square, scaled to the particle it marks. */
function createBracketGeometry(arm: number): THREE.BufferGeometry {
  const points: number[] = [];
  for (const sx of [-1, 1]) {
    for (const sy of [-1, 1]) {
      const x = sx * 0.5;
      const y = sy * 0.5;
      points.push(x, y, 0, x - sx * arm, y, 0, x, y, 0, x, y - sy * arm, 0);
    }
  }
  const geometry = new THREE.BufferGeometry();
  geometry.setAttribute("position", new THREE.Float32BufferAttribute(points, 3));
  return geometry;
}

function stableSignedUnit(value: string): number {
  let hash = 2166136261;
  for (let index = 0; index < value.length; index += 1) {
    hash ^= value.charCodeAt(index);
    hash = Math.imul(hash, 16777619);
  }
  return ((hash >>> 0) / 0xffffffff) * 2 - 1;
}

function fullSpatialSatelliteTarget(
  anchor: SpatialMessageAnchor,
  satelliteId: string,
  rankIndex: number,
  salience: number,
): THREE.Vector3 {
  const right = anchor.rightWorld.clone().sub(anchor.leftWorld).normalize();
  if (right.lengthSq() < 1e-6) right.set(1, 0, 0);
  const normal = right.clone().cross(new THREE.Vector3(0, 1, 0)).normalize();
  if (normal.lengthSq() < 1e-6) normal.set(0, 0, 1);
  const up = normal.clone().cross(right).normalize();

  const ring = Math.floor(rankIndex / 6);
  const phase = (stableSignedUnit(satelliteId) + 1) * Math.PI +
    rankIndex * GOLDEN_ANGLE;
  const lateralDistance = 0.95 + (1 - salience) * 2.15 + ring * 0.5;
  const depthDistance = FULL_SPATIAL_MIN_DEPTH +
    (1 - salience) * FULL_SPATIAL_SCORE_DEPTH +
    ring * 0.45;
  const depthSign = stableSignedUnit(`${satelliteId}:depth`) < 0 ? -1 : 1;

  return anchor.centerWorld
    .clone()
    .addScaledVector(right, Math.cos(phase) * lateralDistance)
    .addScaledVector(up, Math.sin(phase) * lateralDistance * 0.68)
    .addScaledVector(normal, depthSign * depthDistance);
}

function stepDampedQuaternion(
  value: THREE.Quaternion,
  target: THREE.Quaternion,
  angularFrequency: number,
  dt: number,
  immediate: boolean,
): boolean {
  const angle = value.angleTo(target);
  if (immediate || angle <= ORIENTATION_EPSILON) {
    value.copy(target);
    return false;
  }
  const boundedDt = THREE.MathUtils.clamp(dt, 0, 0.05);
  value.slerp(target, 1 - Math.exp(-angularFrequency * boundedDt));
  return true;
}
