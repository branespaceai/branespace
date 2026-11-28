import type * as THREE from "three";
import type { CalloutViewport } from "../callouts/calloutLayout";
import type { SpatialClusterLayoutPlan } from "../../geometry/spatialClusterLayout";
import type { ResolvedSpatialPalette } from "../../geometry/spatialPalette";
import { createSpatialChronometer } from "./chronometer";
import { createSpatialIndexSweep } from "./indexSweep";
import type { SpatialRendererMode, SpatialRendererProjection } from "../host/contracts";
import { createSpatialHudCallout, type SpatialHudPositionSources } from "../callouts/hudCallout";
import { createSpatialInstrumentTether } from "../callouts/instrumentTether";
import { createSpatialArrivalRipples } from "../echoes/arrivalRipples";
import { createSpatialRelationCallouts } from "../callouts/relationCallouts";
import { createSpatialProvenanceThreads } from "./provenanceThreads";
import { createSpatialProviderBodies, providerModelKey } from "./providerBodies";
import { createSpatialRunGyroscopes, type RunPositionSources } from "./runGyroscope";
import { createSpatialOrbitTicks } from "../topology/orbitTicks";
import { createSpatialTopologyGuides } from "../topology/topologyGuides";

export type SceneLayerPositionSources = SpatialHudPositionSources & RunPositionSources;

/**
 * The data-bearing GPU layers of the full scene share one lifecycle: they
 * take the palette, the projection, the layout plan, the mode and the frame
 * together, so the renderer composes them without repeating the fan-out.
 * Calls specific to one layer's interaction go to that layer directly.
 */
export class SceneLayers {
  readonly topologyGuides;
  readonly orbitTicks;
  readonly providerBodies;
  readonly provenance;
  readonly gyroscopes;
  readonly hud;
  readonly callouts;
  readonly instrumentTether;
  readonly chronometer;
  readonly indexSweep;
  readonly arrivals;

  /**
   * `overlay` is drawn after the optics pass: whatever lives there is never
   * blurred, fogged or bloomed, which is what a conditional HUD needs.
   */
  constructor(scene: THREE.Scene, overlay: THREE.Scene, routeLayer?: THREE.Group) {
    this.topologyGuides = createSpatialTopologyGuides(scene, routeLayer);
    this.orbitTicks = createSpatialOrbitTicks(scene);
    this.providerBodies = createSpatialProviderBodies(scene);
    this.provenance = createSpatialProvenanceThreads(scene);
    this.gyroscopes = createSpatialRunGyroscopes(scene);
    this.hud = createSpatialHudCallout(overlay);
    this.callouts = createSpatialRelationCallouts(overlay);
    this.instrumentTether = createSpatialInstrumentTether(overlay);
    this.chronometer = createSpatialChronometer(scene);
    this.indexSweep = createSpatialIndexSweep(scene);
    this.arrivals = createSpatialArrivalRipples(scene);
  }

  setPalette(palette: ResolvedSpatialPalette): void {
    this.topologyGuides.setPalette(palette);
    this.orbitTicks.setPalette(palette);
    this.providerBodies.setPalette(palette);
    this.provenance.setPalette(palette);
    this.gyroscopes.setPalette(palette);
    this.hud.setPalette(palette);
    this.callouts.setPalette(palette);
    this.instrumentTether.setPalette(palette);
    this.chronometer.setPalette(palette);
    this.indexSweep.setPalette(palette);
    this.arrivals.setPalette(palette);
  }

  /** Feeds every layer the canonical facts of one admitted projection. */
  sync(projection: SpatialRendererProjection): void {
    const turns = projection.turns ?? [];
    const liveProviders = new Set<string>();
    for (const turn of turns) {
      if (
        turn.state === "queued" ||
        turn.state === "running" ||
        turn.state === "cancellation_requested"
      ) {
        liveProviders.add(providerModelKey(turn.modelProviderId, turn.modelId));
      }
    }
    this.providerBodies.sync(projection.bodies ?? []);
    this.providerBodies.setActiveProviders(liveProviders);
    this.gyroscopes.sync(turns, projection.primary);
    const facts = {
      turns,
      primaries: projection.primary,
      satellites: projection.satellites ?? [],
      relations: projection.relations ?? [],
      bodies: projection.bodies ?? [],
    };
    this.hud.sync(facts);
    this.callouts.sync(facts);
    this.indexSweep.setPending(projection.indexing?.pending === true);
    this.arrivals.sync(projection);
    this.chronometer.sync(projection.primary, turns);
    this.provenance.sync(turns, projection.primary);
  }

  updateLayout(plan: SpatialClusterLayoutPlan, mode: SpatialRendererMode): void {
    this.orbitTicks.updateLayout(plan, mode);
    this.providerBodies.updateLayout(plan, mode);
    this.chronometer.updateLayout(plan, mode);
    this.indexSweep.updateLayout(plan, mode);
  }

  /** Points the home frame must keep in view besides the topology itself. */
  fitPoints(): readonly THREE.Vector3[] {
    return this.providerBodies.fitPoints();
  }

  setMode(mode: SpatialRendererMode): void {
    this.gyroscopes.setMode(mode);
    this.hud.setMode(mode);
    this.callouts.setMode(mode);
    this.instrumentTether.setMode(mode);
    this.chronometer.setMode(mode);
    this.indexSweep.setMode(mode);
    this.arrivals.setMode(mode);
    this.provenance.setMode(mode);
  }

  /**
   * Advances every layer for one frame. Ambient motion rides on `animate`;
   * the return value is true only while a live run or a snapping callout
   * still asks for frames of its own.
   */
  update(
    dt: number,
    camera: THREE.Camera,
    animate: boolean,
    sources: SceneLayerPositionSources,
    viewportHeight = Number.POSITIVE_INFINITY,
    viewport?: CalloutViewport,
  ): boolean {
    this.topologyGuides.update(dt, camera, animate);
    this.providerBodies.update(dt, camera, animate);
    const gyroscopesMoving = this.gyroscopes.update(dt, camera, animate, sources);
    this.provenance.update(camera, sources);
    const now = Date.now();
    const hudMoving = this.hud.update(dt, camera, sources, now, viewportHeight, animate, viewport);
    const calloutsMoving = this.callouts.update(dt, camera, animate, sources, viewportHeight, now, viewport, this.hud.bounds());
    const tetherMoving = this.instrumentTether.update(dt, camera, animate, sources);
    this.chronometer.update(camera);
    const sweeping = this.indexSweep.update(dt, animate);
    const rippling = this.arrivals.update(dt, camera, animate, sources);
    return gyroscopesMoving || hudMoving || calloutsMoving || tetherMoving || sweeping || rippling;
  }

  /** One cleanup per layer, so the renderer keeps its first-failure semantics. */
  cleanups(): readonly (() => void)[] {
    return [
      () => this.topologyGuides.dispose(),
      () => this.orbitTicks.dispose(),
      () => this.providerBodies.dispose(),
      () => this.provenance.dispose(),
      () => this.gyroscopes.dispose(),
      () => this.hud.dispose(),
      () => this.callouts.dispose(),
      () => this.instrumentTether.dispose(),
      () => this.chronometer.dispose(),
      () => this.indexSweep.dispose(),
      () => this.arrivals.dispose(),
    ];
  }
}
