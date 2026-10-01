import * as THREE from "three";
import { focusSoftness, type SceneFocusRegion } from "../renderer/optics/sceneFocus";
import type { SpatialConversationRecord } from "./cards";

/** The most a card softens at the far edge of the focus falloff. */
const CARD_FOCUS_BLUR_PX = 3;
const FOCUS_BLUR_PROPERTY = "--spatial-focus-blur";
const point = new THREE.Vector3();

/**
 * Rack focus for the CSS3D cards: the GPU frame softens beyond the focus
 * region, so each card gets the matching blur from its own screen position,
 * through a custom property so card animations keep their own filters.
 */
export class CardFocusBlur {
  #applied = false;

  apply(
    records: Iterable<SpatialConversationRecord>,
    camera: THREE.Camera,
    regions: readonly SceneFocusRegion[],
    strength: number,
    enabled: boolean,
  ): void {
    const active = enabled && regions.length > 0 && strength > 0;
    if (!active && !this.#applied) return;
    this.#applied = active;
    for (const record of records) {
      const card = record.item.cardElement;
      let blur = 0;
      if (active) {
        point.copy(record.object.position).project(camera);
        // A card is as sharp as the nearest island keeps it.
        let softness = 1;
        for (const region of regions) {
          softness = Math.min(
            softness,
            focusSoftness(region, (point.x + 1) * 0.5, (point.y + 1) * 0.5, 1),
          );
        }
        blur = Math.round(softness * strength * CARD_FOCUS_BLUR_PX * 2) / 2;
      }
      const value = blur > 0 ? `${blur}px` : "";
      if (card.style.getPropertyValue(FOCUS_BLUR_PROPERTY) === value) continue;
      if (value === "") card.style.removeProperty(FOCUS_BLUR_PROPERTY);
      else card.style.setProperty(FOCUS_BLUR_PROPERTY, value);
    }
  }
}
