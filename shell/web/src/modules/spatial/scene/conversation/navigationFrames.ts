import type { Vector3 } from "three";
import type { SpatialClusterLayoutPlan, SpatialSourceKind } from "../geometry/spatialClusterLayout";
import type { SpatialConversation } from "./spatialConversation";

/** Two return addresses for the overview → source → item path, kept by one mounted scene. */
export class SpatialNavigationFrames {
  #overview?: () => void;
  #member?: { key: string; kind?: SpatialSourceKind; position?: Vector3; restoreParent: () => void };

  constructor(private readonly conversation: SpatialConversation) {}

  get inspecting(): boolean { return this.#member !== undefined; }
  get memberKey(): string | undefined { return this.#member?.key; }

  enterSource(): void {
    this.#overview ??= this.conversation.captureCameraFrame();
  }

  enterMember(key: string, position: Vector3 | undefined, kind?: SpatialSourceKind): void {
    const restoreParent = this.#member?.restoreParent ?? this.conversation.captureCameraFrame();
    this.#member = { key, kind, position, restoreParent };
  }

  /** Follow a moved item without changing the reader's pan, bearing or zoom. */
  reconcileMember(plan: SpatialClusterLayoutPlan, refreshing: readonly SpatialSourceKind[] = []): "removed" | undefined {
    const member = this.#member;
    if (member === undefined) return;
    const target = plan.positions.get(member.key);
    if (target === undefined) {
      if (member.kind === undefined || !refreshing.includes(member.kind)) return "removed";
    } else {
      if (member.position !== undefined && !target.equals(member.position)) {
        this.conversation.translateFocus(target.clone().sub(member.position));
      }
      member.position = target;
    }
  }

  leaveMember(): boolean {
    const member = this.#member;
    if (member === undefined) return false;
    this.#member = undefined;
    member.restoreParent();
    return true;
  }

  leaveSource(): void {
    const restore = this.#overview;
    this.#overview = undefined;
    if (restore === undefined) this.conversation.clearFocus();
    else restore();
  }

  reset(): void {
    this.#overview = undefined;
    this.#member = undefined;
  }
}
