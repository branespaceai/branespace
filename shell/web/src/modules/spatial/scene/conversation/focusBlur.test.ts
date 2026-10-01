import * as THREE from "three";
import { describe, expect, test } from "vitest";
import { createFocusRegion, projectFocusRegion } from "../renderer/optics/sceneFocus";
import { drainConversation, mountConversation } from "./fixtures.test.fixture";

const BLUR = "--spatial-focus-blur";

describe("conversation rack focus blur", () => {
  test("softens cards by screen distance from the focus region and clears when focus ends", () => {
    const { camera, conversation, items } = mountConversation(3, 1_000, 640);
    const spatialItems = items.map((item) => ({ ...item, spatialScale: 0.58 }));
    conversation.sync(spatialItems, []);
    const targets = new Map(
      spatialItems.map((item, index) => [item.id, new THREE.Vector3(index * 6 - 6, 0, 0)]),
    );
    conversation.setSpatialLayout(targets, [...targets.values()], undefined, new THREE.Vector3());
    conversation.setMode("sphere");
    drainConversation(conversation);
    camera.updateMatrixWorld();
    const [first, , last] = spatialItems as [typeof spatialItems[number], unknown, typeof spatialItems[number]];
    const region = createFocusRegion();
    expect(projectFocusRegion(camera, targets.get(first.id)!, { width: 2.2, height: 1 }, region)).toBe(true);

    conversation.applyFocusBlur([region], 1);
    expect(first.cardElement.style.getPropertyValue(BLUR)).toBe("");
    expect(last.cardElement.style.getPropertyValue(BLUR)).toBe("3px");
    // Strength scales the softness while the focus racks in or out.
    conversation.applyFocusBlur([region], 0.5);
    expect(last.cardElement.style.getPropertyValue(BLUR)).toBe("1.5px");
    // A second island keeps the related card sharp as well.
    const lastRegion = createFocusRegion();
    expect(projectFocusRegion(camera, targets.get(last.id)!, { width: 2.2, height: 1 }, lastRegion)).toBe(true);
    conversation.applyFocusBlur([region, lastRegion], 1);
    expect(first.cardElement.style.getPropertyValue(BLUR)).toBe("");
    expect(last.cardElement.style.getPropertyValue(BLUR)).toBe("");
    conversation.applyFocusBlur([], 0);
    expect(last.cardElement.style.getPropertyValue(BLUR)).toBe("");

    // The reader never softens a card.
    conversation.setMode("reader");
    conversation.applyFocusBlur([region], 1);
    expect(last.cardElement.style.getPropertyValue(BLUR)).toBe("");
    conversation.dispose();
  });
});
