import * as THREE from "three";
import { afterEach, describe, expect, test, vi } from "vitest";
import { DomAnchorProvider } from "./domAnchorProvider";
import { buildSpatialClusterLayout } from "./spatialClusterLayout";
import {
  SpatialConversation,
  stepCriticalScalar,
  stepCriticalVector,
  type SpatialConversationCallbacks,
} from "./spatialConversation";

describe("critical spatial settling", () => {
  test("converges monotonically without idle oscillation and then stops", () => {
    let value = 0;
    let velocity = 0;
    let moving = true;
    let previous = value;
    let frames = 0;

    while (moving && frames < 300) {
      const next = stepCriticalScalar(value, velocity, 10, 9, 1 / 60);
      value = next.value;
      velocity = next.velocity;
      moving = next.moving;
      expect(value).toBeGreaterThanOrEqual(previous);
      expect(value).toBeLessThanOrEqual(10);
      previous = value;
      frames += 1;
    }

    expect(frames).toBeLessThan(300);
    expect(value).toBe(10);
    expect(velocity).toBe(0);
    expect(stepCriticalScalar(value, velocity, 10, 9, 1 / 60).moving).toBe(false);
  });

  test("uses standard pointer and touch semantics and settles after real camera input", () => {
    const mounted = mountConversation(8, 960, 640);
    const { camera, controlsElement, conversation } = mounted;

    expect(conversation.controls.autoRotate).toBe(false);
    expect(conversation.controls.enableDamping).toBe(true);
    expect(conversation.controls.dampingFactor).toBeGreaterThan(0.1);
    expect(conversation.controls.mouseButtons).toEqual({
      LEFT: THREE.MOUSE.ROTATE,
      MIDDLE: THREE.MOUSE.DOLLY,
      RIGHT: THREE.MOUSE.PAN,
    });
    expect(conversation.controls.touches).toEqual({
      ONE: THREE.TOUCH.ROTATE,
      TWO: THREE.TOUCH.DOLLY_PAN,
    });

    const orbitStart = camera.position.clone();
    const orbitTarget = conversation.controls.target.clone();
    dragPointer(controlsElement, 0, [480, 320], [610, 365]);
    expect(camera.position.distanceTo(orbitStart)).toBeGreaterThan(0.1);
    expect(conversation.controls.target.distanceTo(orbitTarget)).toBeLessThan(1e-8);
    expect(drainConversation(conversation)).toBeLessThan(120);

    const settledOrbit = camera.position.clone();
    for (let frame = 0; frame < 12; frame += 1) {
      expect(conversation.update(1 / 60)).toBe(false);
      expect(camera.position.distanceTo(settledOrbit)).toBeLessThan(1e-10);
    }

    const panStart = conversation.controls.target.clone();
    const distanceBeforePan = camera.position.distanceTo(panStart);
    dragPointer(controlsElement, 2, [480, 320], [550, 270]);
    expect(conversation.controls.target.distanceTo(panStart)).toBeGreaterThan(0.05);
    expect(drainConversation(conversation)).toBeLessThan(120);
    expect(
      camera.position.distanceTo(conversation.controls.target),
    ).toBeCloseTo(distanceBeforePan, 5);

    const distanceBeforeZoom = camera.position.distanceTo(
      conversation.controls.target,
    );
    controlsElement.dispatchEvent(
      new WheelEvent("wheel", {
        bubbles: true,
        cancelable: true,
        clientX: 480,
        clientY: 320,
        deltaY: -120,
      }),
    );
    expect(
      camera.position.distanceTo(conversation.controls.target),
    ).toBeLessThan(distanceBeforeZoom);
    expect(drainConversation(conversation)).toBeLessThan(120);

    conversation.dispose();
  });

  test("starts a gentle idle orbit after ten seconds and pauses it for activity or source focus", () => {
    vi.useFakeTimers();
    try {
      const { controlsElement, conversation } = mountConversation(4, 960, 640);

      expect(conversation.controls.autoRotate).toBe(false);
      expect(conversation.controls.autoRotateSpeed).toBe(0.5);
      vi.advanceTimersByTime(9_999);
      expect(conversation.controls.autoRotate).toBe(false);
      vi.advanceTimersByTime(1);
      expect(conversation.controls.autoRotate).toBe(true);

      controlsElement.dispatchEvent(pointerEvent(
        "pointermove",
        0,
        [520, 330],
      ));
      expect(conversation.controls.autoRotate).toBe(false);
      vi.advanceTimersByTime(9_999);
      expect(conversation.controls.autoRotate).toBe(false);
      vi.advanceTimersByTime(1);
      expect(conversation.controls.autoRotate).toBe(true);

      conversation.setIdleOrbitSuppressed(true);
      expect(conversation.controls.autoRotate).toBe(false);
      vi.advanceTimersByTime(10_000);
      expect(conversation.controls.autoRotate).toBe(false);
      conversation.setIdleOrbitSuppressed(false);
      vi.advanceTimersByTime(10_000);
      expect(conversation.controls.autoRotate).toBe(true);

      conversation.setMode("reader");
      expect(conversation.controls.autoRotate).toBe(false);
      vi.advanceTimersByTime(10_000);
      expect(conversation.controls.autoRotate).toBe(false);
      conversation.dispose();
      vi.advanceTimersByTime(10_000);
      expect(conversation.controls.autoRotate).toBe(false);
    } finally {
      vi.useRealTimers();
    }
  });

  test("keeps DOM-card pointer activation out of OrbitControls", () => {
    const onPrimarySelect = vi.fn();
    const { controlsElement, conversation, items } = mountConversation(
      1,
      960,
      640,
      { onPrimarySelect },
    );
    const card = items[0]!.cardElement;
    controlsElement.append(card);
    const onControlsPointerDown = vi.fn();
    controlsElement.addEventListener("pointerdown", onControlsPointerDown);

    card.dispatchEvent(pointerEvent("pointerdown", 0, [480, 320]));
    expect(onControlsPointerDown).not.toHaveBeenCalled();
    card.dispatchEvent(new MouseEvent("click", {
      bubbles: true,
      cancelable: true,
      detail: 1,
    }));
    card.dispatchEvent(new MouseEvent("click", {
      bubbles: true,
      cancelable: true,
      detail: 0,
    }));
    expect(onPrimarySelect).toHaveBeenNthCalledWith(1, items[0]!.id, undefined);
    expect(onPrimarySelect).toHaveBeenNthCalledWith(2, items[0]!.id, undefined);

    dragPointer(controlsElement, 0, [480, 320], [520, 340]);
    expect(onControlsPointerDown).toHaveBeenCalledOnce();

    conversation.sync([], []);
    controlsElement.append(card);
    dragPointer(card, 0, [480, 320], [520, 340]);
    expect(onControlsPointerDown).toHaveBeenCalledTimes(2);

    conversation.dispose();
  });

  test("returns focus to the host when a focused card leaves the projection", () => {
    const fallback = document.createElement("h3");
    fallback.tabIndex = -1;
    document.body.append(fallback);
    const onFocusedCardRemoved = vi.fn(() => fallback.focus());
    const { conversation, items } = mountConversation(1, 960, 640, {
      onFocusedCardRemoved,
    });
    const card = items[0]!.cardElement;
    document.body.append(card);
    card.tabIndex = 0;
    card.focus();
    expect(document.activeElement).toBe(card);

    conversation.sync([], []);

    expect(onFocusedCardRemoved).toHaveBeenCalledOnce();
    expect(document.activeElement).toBe(fallback);
    conversation.dispose();
  });

  test("fits the active 3D layout and focuses a card from its world-space face", () => {
    const mounted = mountConversation(32, 960, 640);
    const { camera, conversation, items } = mounted;
    const objects = items.map((item) =>
      conversation.scene.getObjectByName(`spatial-primary:${item.id}`) as THREE.Object3D
    );

    expect(camera.position.distanceTo(conversation.controls.target)).toBeGreaterThan(20);
    expectCentersInsideView(objects, camera);
    const homeTarget = conversation.controls.target.clone();
    camera.position.add(new THREE.Vector3(7, 2, -1));
    conversation.update(1 / 60, true);
    const liveApproachDirection = camera.position.clone()
      .sub(objects[0]!.position)
      .normalize();

    expect(conversation.focus(items[0]!.id)).toBe(true);
    expect(drainConversation(conversation)).toBeLessThan(120);
    const focused = objects[0]!;
    expect(conversation.controls.target.distanceTo(focused.position)).toBeLessThan(0.002);
    expect(camera.position.distanceTo(focused.position)).toBeGreaterThanOrEqual(5.49);
    expect(camera.position.distanceTo(focused.position)).toBeLessThanOrEqual(12.01);
    const cardForward = new THREE.Vector3(0, 0, 1)
      .applyQuaternion(focused.quaternion)
      .normalize();
    const cardToCamera = camera.position.clone().sub(focused.position).normalize();
    expect(cardForward.dot(cardToCamera)).toBeGreaterThan(0.999);
    expect(cardToCamera.dot(liveApproachDirection)).toBeGreaterThan(0.999);

    conversation.clearFocus();
    expect(drainConversation(conversation)).toBeLessThan(120);
    expect(conversation.controls.target.distanceTo(homeTarget)).toBeLessThan(0.002);
    expectCentersInsideView(objects, camera);
    const settled = camera.position.clone();
    expect(conversation.update(1 / 60)).toBe(false);
    expect(camera.position.distanceTo(settled)).toBeLessThan(1e-10);

    conversation.dispose();
  });

  test("frames an arbitrary source cluster along its non-Z surface normal", () => {
    const { camera, conversation } = mountConversation(3, 960, 640);
    const points = [
      new THREE.Vector3(-3, -3, -14),
      new THREE.Vector3(9, 4, -13),
      new THREE.Vector3(7, -4, -7),
      new THREE.Vector3(-2, 3, -8),
    ];
    const normal = new THREE.Vector3(1, 0.2, -0.15).normalize();

    expect(conversation.focusPoints(points, normal)).toBe(true);
    expect(drainConversation(conversation)).toBeLessThan(120);

    const sphere = new THREE.Box3().setFromPoints(points).getBoundingSphere(
      new THREE.Sphere(),
    );
    const approach = camera.position.clone().sub(sphere.center).normalize();
    expect(approach.dot(normal)).toBeGreaterThan(0.999);
    camera.updateMatrixWorld();
    for (const point of points) {
      const projected = point.clone().project(camera);
      expect(Math.abs(projected.x)).toBeLessThan(1);
      expect(Math.abs(projected.y)).toBeLessThan(1);
    }

    conversation.dispose();
  });

  test.each([1, 4, 8])(
    "keeps %i real tangent source cards materially visible in the home sphere",
    (count) => {
      const width = 1_000;
      const height = 640;
      const { camera, conversation, items } = mountConversation(
        count,
        width,
        height,
      );
      for (const item of items) {
        Object.defineProperties(item.cardElement, {
          offsetWidth: { configurable: true, value: 220 },
          offsetHeight: { configurable: true, value: 192 },
        });
      }
      const sourceItems = items.map((item) => ({
        ...item,
        spatialScale: 0.9,
      }));
      conversation.sync(sourceItems, []);
      const sourceFootprint = conversation.measureSpatialPixelFootprint(
        220,
        192,
        0.9,
      );
      const objects = sourceItems.map((item, index) => ({
        key: `source:${item.id}`,
        id: item.id,
        kind: "primary" as const,
        sourceId: `conversation:${String(index).padStart(2, "0")}`,
        sourceTitle: `Conversation ${index}`,
        sourceKind: "conversation" as const,
      }));
      const plan = buildSpatialClusterLayout(objects, "sphere", {
        sourceFootprintWidth: sourceFootprint.width,
        sourceFootprintHeight: sourceFootprint.height,
      });
      const sourceById = new Map(plan.sources.map((source) => [
        source.sourceId,
        source,
      ]));
      conversation.setMode("sphere");
      conversation.setSpatialLayout(
        new Map(objects.map((object) => [
          object.id,
          sourceById.get(object.sourceId)!.position,
        ])),
        plan.fitPoints,
        new Map(objects.map((object) => [
          object.id,
          sourceById.get(object.sourceId)!.normal,
        ])),
      );

      // Reader entry begins with camera-facing billboards and springs toward
      // the real tangent frames. The chosen DOM face must follow the live
      // quaternion throughout that transition, not jump to the destination
      // hemisphere before the card itself gets there.
      for (let frame = 0; frame < 12; frame += 1) {
        conversation.update(1 / 60);
        for (const item of sourceItems) {
          const object = conversation.scene.getObjectByName(
            `spatial-primary:${item.id}`,
          )!;
          const renderedNormal = new THREE.Vector3(0, 0, 1)
            .applyQuaternion(object.quaternion);
          expect(item.cardElement.dataset.spatialFace).toBe(
            renderedNormal.dot(camera.position.clone().sub(object.position)) >= 0
              ? "front"
              : "back",
          );
        }
      }

      expect(drainConversation(conversation)).toBeLessThan(120);
      const viewport = rect(0, 0, width, height);
      for (const [index, item] of sourceItems.entries()) {
        const object = conversation.scene.getObjectByName(
          `spatial-primary:${item.id}`,
        )!;
        const source = sourceById.get(
          `conversation:${String(index).padStart(2, "0")}`,
        )!;
        const bounds = projectedCardBounds(
          object,
          220,
          192,
          camera,
          viewport,
        );
        expect(
          Math.min(bounds.width, bounds.height),
          `${item.id} projected to only ${bounds.width} by ${bounds.height}`,
        ).toBeGreaterThan(28);
        const projectedCenter = object.position.clone().project(camera);
        const projectedTop = object.position.clone().add(
          new THREE.Vector3(0, 1, 0).applyQuaternion(object.quaternion),
        ).project(camera);
        expect(
          projectedTop.y,
          `${item.id} local top projected below its center`,
        ).toBeGreaterThan(projectedCenter.y);
        expect(
          new THREE.Vector3(0, 0, 1).applyQuaternion(object.quaternion)
            .normalize().dot(source.normal),
        ).toBeGreaterThan(0.999999);
        expect(item.cardElement.dataset.spatialFace).toBe(
          new THREE.Vector3(0, 0, 1).applyQuaternion(object.quaternion)
              .dot(camera.position.clone().sub(object.position)) >= 0
            ? "front"
            : "back",
        );
      }

      for (const viewOffset of [
        new THREE.Vector3(0, 9, 11),
        new THREE.Vector3(0, -9, 11),
        new THREE.Vector3(11, 0, 9),
        new THREE.Vector3(-11, 0, 9),
        new THREE.Vector3(0, 0, -14),
      ]) {
        conversation.controls.target.copy(plan.sourceShell.center);
        camera.position.copy(plan.sourceShell.center).add(viewOffset);
        camera.lookAt(plan.sourceShell.center);
        camera.updateMatrixWorld();
        conversation.update(1 / 60, true);
        for (const item of sourceItems) {
          const object = conversation.scene.getObjectByName(
            `spatial-primary:${item.id}`,
          )!;
          const projectedCenter = object.position.clone().project(camera);
          const projectedTop = object.position.clone().add(
            new THREE.Vector3(0, 1, 0).applyQuaternion(object.quaternion),
          ).project(camera);
          expect(
            projectedTop.y,
            `${item.id} local top projected below its center from ` +
              `${viewOffset.toArray().join(",")}`,
          ).toBeGreaterThan(projectedCenter.y);
          expect(item.cardElement.dataset.spatialFace).toBe(
            new THREE.Vector3(0, 0, 1).applyQuaternion(object.quaternion)
                .dot(camera.position.clone().sub(object.position)) >= 0
              ? "front"
              : "back",
          );
        }
      }

      conversation.dispose();
    },
  );

  test("frames the maximum central source helix and one selected outer cluster", () => {
    const { camera, conversation } = mountConversation(3, 1_000, 640);
    const plan = buildSpatialClusterLayout(
      Array.from({ length: 64 }, (_, index) => ({
        key: `satellite:${index}`,
        id: `brane-${index}`,
        kind: "satellite" as const,
        sourceId: `conversation:${index}`,
        sourceTitle: `Conversation ${index}`,
        sourceKind: "conversation" as const,
      })),
      "helix",
    );
    const source = plan.sources[0]!;

    expect(conversation.focusPoints(source.focusPoints, source.normal)).toBe(
      true,
    );
    expect(drainConversation(conversation)).toBeLessThan(120);
    expect(camera.zoom).toBeGreaterThan(0.99);
    expect(camera.zoom).toBeLessThanOrEqual(1);
    camera.updateMatrixWorld();
    for (const point of source.focusPoints) {
      const projected = point.clone().project(camera);
      expect(Math.abs(projected.x)).toBeLessThan(1);
      expect(Math.abs(projected.y)).toBeLessThan(1);
    }

    conversation.dispose();
  });

  test.each([
    {
      name: "maximum current-conversation brane cluster",
      objects: Array.from({ length: 64 }, (_, index) => ({
        key: `primary:${index}`,
        id: `current-${index}`,
        kind: "primary" as const,
        sourceId: "conversation:current",
        sourceTitle: "Current conversation",
        sourceKind: "conversation" as const,
        streamOrder: 0,
        rank: index + 1,
      })),
    },
    {
      name: "maximum current and admitted related topology",
      objects: [
        ...Array.from({ length: 64 }, (_, index) => ({
          key: `primary:${index}`,
          id: `current-${index}`,
          kind: "primary" as const,
          sourceId: "conversation:current",
          sourceTitle: "Current conversation",
          sourceKind: "conversation" as const,
          streamOrder: 0,
          rank: index + 1,
        })),
        ...Array.from({ length: 64 }, (_, index) => ({
          key: `satellite:${index}`,
          id: `related-${index}`,
          kind: "satellite" as const,
          sourceId: `conversation:related-${index}`,
          sourceTitle: `Related conversation ${index}`,
          sourceKind: "conversation" as const,
          streamOrder: 1,
          rank: index + 1,
        })),
      ],
    },
  ])("frames the $name in a 375 by 812 portrait viewport", ({ objects }) => {
    const { camera, conversation } = mountConversation(3, 375, 812);
    const plan = buildSpatialClusterLayout(objects, "helix");
    const source = plan.sources.find(
      ({ sourceId }) => sourceId === "conversation:current",
    )!;

    expect(conversation.focusPoints(source.focusPoints, source.normal)).toBe(
      true,
    );
    expect(drainConversation(conversation)).toBeLessThan(120);
    expect(camera.position.distanceTo(conversation.controls.target)).toBeLessThanOrEqual(
      360.001,
    );
    expect(camera.zoom).toBeLessThanOrEqual(1);
    camera.updateMatrixWorld();
    for (const point of source.focusPoints) {
      const projected = point.clone().project(camera);
      expect(Math.abs(projected.x)).toBeLessThan(1);
      expect(Math.abs(projected.y)).toBeLessThan(1);
      expect(projected.z).toBeGreaterThan(-1);
      expect(projected.z).toBeLessThan(1);
    }

    conversation.dispose();
  });

  test("reframes an active source focus after a landscape-to-portrait resize", () => {
    const { camera, conversation } = mountConversation(3, 1_000, 640);
    const plan = buildSpatialClusterLayout(maximumTopologyObjects(), "helix");
    const source = plan.sources.find(
      ({ sourceId }) => sourceId === "conversation:current",
    )!;

    expect(conversation.focusPoints(source.focusPoints, source.normal)).toBe(
      true,
    );
    expect(drainConversation(conversation)).toBeLessThan(120);
    const landscapePosition = camera.position.clone();

    camera.aspect = 375 / 812;
    camera.updateProjectionMatrix();
    conversation.resize(375, 812);
    expect(drainConversation(conversation)).toBeLessThan(120);
    expect(camera.position.distanceTo(landscapePosition)).toBeGreaterThan(0.1);
    expectPointsInsideView(source.focusPoints, camera);

    conversation.dispose();
  });

  test("uses live DOM card bounds to prevent overlap at 1000 by 400", () => {
    const { camera, conversation, items } = mountConversation(18, 1_000, 400);
    const spatialItems = items.map((item) => ({ ...item, spatialScale: 0.58 }));
    conversation.sync(spatialItems, []);
    const objects = spatialItems.map((item, index) => {
      const footprint = conversation.measureSpatialFootprint(item);
      return {
        key: `primary:${item.id}`,
        id: item.id,
        kind: "primary" as const,
        sourceId: "conversation:current",
        sourceTitle: "Current conversation",
        sourceKind: "conversation" as const,
        streamOrder: 0,
        rank: index + 1,
        footprintWidth: footprint.width,
        footprintHeight: footprint.height,
      };
    });
    expect(objects[0]!.footprintWidth).toBeGreaterThan(3.7);
    const plan = buildSpatialClusterLayout(objects, "helix");
    conversation.setSpatialLayout(
      new Map(objects.map((object) => [
        object.id,
        plan.positions.get(object.key)!,
      ])),
      plan.fitPoints,
    );
    const source = plan.sources[0]!;
    conversation.focusPoints(source.focusPoints, source.normal);
    expect(drainConversation(conversation)).toBeLessThan(120);
    const viewport = rect(0, 0, 1_000, 400);
    const bounds = spatialItems.map((item) => {
      const object = conversation.scene.getObjectByName(
        `spatial-primary:${item.id}`,
      )!;
      return projectedCardBounds(
        object,
        item.cardElement.offsetWidth,
        item.cardElement.offsetHeight,
        camera,
        viewport,
      );
    });
    for (let left = 0; left < bounds.length; left += 1) {
      for (let right = left + 1; right < bounds.length; right += 1) {
        expect(
          rectanglesOverlap(bounds[left]!, bounds[right]!),
          `projected cards ${left} and ${right} overlap: ` +
            `${bounds[left]!.left},${bounds[left]!.top},` +
            `${bounds[left]!.right},${bounds[left]!.bottom} / ` +
            `${bounds[right]!.left},${bounds[right]!.top},` +
            `${bounds[right]!.right},${bounds[right]!.bottom}`,
        ).toBe(false);
      }
    }

    conversation.dispose();
  });

  test("keeps a high-latitude spherical child cluster readable after focus", () => {
    const { camera, conversation, items } = mountConversation(18, 1_000, 640);
    const spatialItems = items.map((item) => ({ ...item, spatialScale: 0.58 }));
    conversation.sync(spatialItems, []);
    const focusedObjects = spatialItems.map((item, index) => {
      const footprint = conversation.measureSpatialFootprint(item);
      return {
        key: `primary:${item.id}`,
        id: item.id,
        kind: "primary" as const,
        sourceId: "conversation:00",
        sourceTitle: "Focused conversation",
        sourceKind: "conversation" as const,
        streamOrder: 0,
        rank: index + 1,
        footprintWidth: footprint.width,
        footprintHeight: footprint.height,
      };
    });
    const plan = buildSpatialClusterLayout([
      ...focusedObjects,
      ...Array.from({ length: 63 }, (_, index) => ({
        key: `satellite:${index}`,
        id: `related-${index}`,
        kind: "satellite" as const,
        sourceId: `conversation:${String(index + 1).padStart(2, "0")}`,
        sourceTitle: `Related ${index + 1}`,
        sourceKind: "conversation" as const,
      })),
    ], "sphere");
    const source = plan.sources.find(
      ({ sourceId }) => sourceId === "conversation:00",
    )!;
    expect(source.normal.y).toBeGreaterThan(0.9);
    conversation.setSpatialLayout(
      new Map(focusedObjects.map((object) => [
        object.id,
        plan.positions.get(object.key)!,
      ])),
      plan.fitPoints,
    );
    conversation.focusPoints(source.focusPoints, source.normal);
    expect(drainConversation(conversation)).toBeLessThan(120);
    const focusedDirection = camera.position.clone()
      .sub(conversation.controls.target)
      .normalize();
    expect(focusedDirection.dot(source.normal)).toBeGreaterThan(0.999);
    const expectedUp = source.normal.clone().cross(
      new THREE.Vector3(0, 1, 0).cross(source.normal).normalize(),
    ).normalize();
    const firstObject = conversation.scene.getObjectByName(
      `spatial-primary:${spatialItems[0]!.id}`,
    )!;
    const cardUp = new THREE.Vector3(0, 1, 0)
      .applyQuaternion(firstObject.quaternion)
      .normalize();
    expect(Math.abs(cardUp.dot(expectedUp))).toBeGreaterThan(0.999);
    const viewport = rect(0, 0, 1_000, 640);
    const bounds = spatialItems.map((item) => {
      const object = conversation.scene.getObjectByName(
        `spatial-primary:${item.id}`,
      )!;
      return projectedCardBounds(
        object,
        item.cardElement.offsetWidth,
        item.cardElement.offsetHeight,
        camera,
        viewport,
      );
    });
    for (let left = 0; left < bounds.length; left += 1) {
      for (let right = left + 1; right < bounds.length; right += 1) {
        expect(
          rectanglesOverlap(bounds[left]!, bounds[right]!),
          `projected cards ${left} and ${right} overlap: ` +
            `${bounds[left]!.left},${bounds[left]!.top},` +
            `${bounds[left]!.right},${bounds[left]!.bottom} / ` +
            `${bounds[right]!.left},${bounds[right]!.top},` +
            `${bounds[right]!.right},${bounds[right]!.bottom}`,
        ).toBe(false);
      }
    }

    conversation.dispose();
  });

  test.each(["helix", "sphere"] as const)(
    "fits the maximum admitted %s topology at home in portrait",
    (mode) => {
      const { camera, conversation, items } = mountConversation(64, 375, 812);
      const spatialItems = items.map((item) => ({
        ...item,
        spatialScale: 0.58,
      }));
      conversation.sync(spatialItems, []);
      const primaryObjects = spatialItems.map((item, index) => {
        const footprint = conversation.measureSpatialFootprint(item);
        return {
          key: `primary:${item.id}`,
          id: item.id,
          kind: "primary" as const,
          sourceId: "conversation:current",
          sourceTitle: "Current conversation",
          sourceKind: "conversation" as const,
          streamOrder: 0,
          rank: index + 1,
          footprintWidth: footprint.width,
          footprintHeight: footprint.height,
        };
      });
      const sourceFootprint = conversation.measureSpatialPixelFootprint(
        220,
        192,
        0.9,
      );
      const plan = buildSpatialClusterLayout([
        ...primaryObjects,
        ...maximumTopologyObjects().slice(64),
      ], mode, {
        sourceFootprintWidth: sourceFootprint.width,
        sourceFootprintHeight: sourceFootprint.height,
      });
      conversation.setSpatialLayout(
        new Map(primaryObjects.map((object) => [
          object.id,
          plan.positions.get(object.key)!,
        ])),
        plan.fitPoints,
      );

      expect(drainConversation(conversation)).toBeLessThan(120);
      expect(
        camera.position.distanceTo(conversation.controls.target),
      ).toBeLessThanOrEqual(360.001);
      expectPointsInsideView(plan.fitPoints, camera);
      const sourceCenter = new THREE.Box3()
        .setFromPoints([...plan.fitPoints])
        .getCenter(new THREE.Vector3());
      expect(conversation.controls.target.distanceTo(sourceCenter)).toBeLessThan(
        0.002,
      );

      conversation.dispose();
    },
  );

  test("removes camera inertia when reduced motion is requested", () => {
    vi.useFakeTimers();
    const listeners = new Set<(event: MediaQueryListEvent) => void>();
    const media = {
      matches: true,
      addEventListener: (
        _type: string,
        listener: (event: MediaQueryListEvent) => void,
      ) => listeners.add(listener),
      removeEventListener: (
        _type: string,
        listener: (event: MediaQueryListEvent) => void,
      ) => listeners.delete(listener),
    } as unknown as MediaQueryList;
    vi.stubGlobal("matchMedia", vi.fn(() => media));

    try {
      const mounted = mountConversation(6, 900, 600);
      const { controlsElement, conversation } = mounted;
      expect(conversation.controls.enableDamping).toBe(false);
      vi.advanceTimersByTime(10_000);
      expect(conversation.controls.autoRotate).toBe(false);

      dragPointer(controlsElement, 0, [450, 300], [560, 340]);
      expect(conversation.update(1 / 60, true)).toBe(false);
      expect(conversation.update(1 / 60, true)).toBe(false);

      conversation.dispose();
      expect(listeners.size).toBe(0);
    } finally {
      vi.useRealTimers();
    }
  });

  test("snaps all vector axes for reduced motion", () => {
    const value = new THREE.Vector3(-4, 7, 2);
    const velocity = new THREE.Vector3(2, -3, 1);
    const target = new THREE.Vector3(1, 2, -8);

    const moving = stepCriticalVector(value, velocity, target, 9, 1 / 60, true);

    expect(moving).toBe(false);
    expect(value.toArray()).toEqual(target.toArray());
    expect(velocity.toArray()).toEqual([0, 0, 0]);
  });

  test("gives CSS3D ownership of card transforms and restores the DOM", () => {
    const camera = new THREE.PerspectiveCamera(48, 4 / 3, 0.1, 100);
    camera.position.set(0, 0, 4);
    camera.lookAt(0, 0, -8);
    camera.updateProjectionMatrix();
    camera.updateMatrixWorld();
    const controlsElement = document.createElement("div");
    const host = document.createElement("div");
    const canvas = document.createElement("canvas");
    const originalParent = document.createElement("div");
    const message = document.createElement("article");
    const card = document.createElement("button");
    originalParent.append(card);
    document.body.append(controlsElement, host, canvas, originalParent, message);
    mockRect(controlsElement, rect(0, 0, 800, 600));
    mockRect(host, rect(0, 0, 800, 600));
    mockRect(canvas, rect(0, 0, 800, 600));
    mockRect(message, rect(460, 170, 260, 90));
    mockRect(card, rect(300, 220, 190, 96));
    Object.defineProperty(card, "offsetWidth", { configurable: true, value: 190 });
    const coordinates = new DomAnchorProvider(camera, canvas);
    const conversation = new SpatialConversation(
      host,
      camera,
      controlsElement,
      coordinates,
      { onInvalidate() {} },
    );
    const item = {
      id: "message",
      role: "assistant" as const,
      element: message,
      cardElement: card,
    };

    conversation.sync([item], coordinates.createSeeds([item], controlsElement));
    conversation.resize(800, 600);
    conversation.setMode("helix");
    conversation.update(1 / 60, true);
    conversation.render();

    expect(conversation.controls.enablePan).toBe(true);
    expect(conversation.controls.enableRotate).toBe(true);
    expect(conversation.controls.enableZoom).toBe(true);
    expect(card.style.transform).toContain("matrix3d(");
    expect(card.style.transform).not.toContain("var(");
    expect(card.parentElement).not.toBe(originalParent);

    conversation.dispose();
    expect(card.parentElement).toBe(originalParent);
    document.body.replaceChildren();
  });

  test("uses the latest reader geometry and springs the camera into spatial mode", () => {
    const camera = new THREE.PerspectiveCamera(48, 4 / 3, 0.1, 120);
    camera.position.set(0, 0, 4);
    camera.lookAt(0, 0, -9);
    camera.updateProjectionMatrix();
    camera.updateMatrixWorld();
    const controlsElement = document.createElement("div");
    const host = document.createElement("div");
    const canvas = document.createElement("canvas");
    const reader = document.createElement("main");
    const message = document.createElement("article");
    const card = document.createElement("button");
    reader.append(message);
    document.body.append(controlsElement, host, canvas, reader, card);
    for (const element of [controlsElement, host, canvas]) {
      mockRect(element, rect(0, 0, 800, 600));
    }
    mockRect(reader, rect(0, 0, 400, 600));
    Object.defineProperties(controlsElement, {
      clientWidth: { configurable: true, value: 800 },
      clientHeight: { configurable: true, value: 600 },
    });
    Object.defineProperties(card, {
      offsetWidth: { configurable: true, value: 190 },
      offsetHeight: { configurable: true, value: 100 },
    });
    const coordinates = new DomAnchorProvider(camera, canvas);
    const conversation = new SpatialConversation(
      host,
      camera,
      controlsElement,
      coordinates,
      { onInvalidate() {} },
    );
    const item = {
      id: "stable-message",
      role: "assistant" as const,
      element: message,
      cardElement: card,
    };
    const staleRect = rect(32, 72, 180, 84);
    // The source is deliberately partly below the reader viewport: spatial
    // entry must preserve its actual box instead of clamping it inward.
    const freshRect = rect(116, 540, 236, 108);

    conversation.sync([item], [{
      id: item.id,
      role: item.role,
      rect: staleRect,
      readerRect: reader.getBoundingClientRect(),
      visible: true,
    }]);
    conversation.resize(800, 600);
    conversation.setSpatialLayout(
      new Map([[item.id, new THREE.Vector3(9, 4, -18)]]),
    );
    conversation.setReaderSeeds([{
      id: item.id,
      role: item.role,
      rect: freshRect,
      readerRect: reader.getBoundingClientRect(),
      visible: true,
    }]);
    const expectedEntry = coordinates.screenToWorldAtZ(
      freshRect.left + freshRect.width * 0.5,
      freshRect.top + freshRect.height * 0.5,
      coordinates.worldZ,
    );
    const readerCamera = camera.position.clone();
    const object = conversation.scene.getObjectByName(
      `spatial-primary:${item.id}`,
    ) as THREE.Object3D;
    object.quaternion.setFromEuler(new THREE.Euler(0.35, -0.2, 0.1));

    conversation.setMode("helix");

    expect(object.position.distanceTo(expectedEntry)).toBeLessThan(1e-8);
    expect(object.scale.x).toBeCloseTo(
      coordinates.worldPerPixelAtZ(coordinates.worldZ) *
        freshRect.width / card.offsetWidth,
      8,
    );
    expect(object.scale.y).toBeCloseTo(
      coordinates.worldPerPixelAtZ(coordinates.worldZ) *
        freshRect.height / card.offsetHeight,
      8,
    );
    expect(object.scale.x).not.toBeCloseTo(object.scale.y, 3);
    const projectedEntry = projectedCardBounds(
      object,
      card.offsetWidth,
      card.offsetHeight,
      camera,
      rect(0, 0, 800, 600),
    );
    expect(projectedEntry.left).toBeCloseTo(freshRect.left, 6);
    expect(projectedEntry.top).toBeCloseTo(freshRect.top, 6);
    expect(projectedEntry.width).toBeCloseTo(freshRect.width, 6);
    expect(projectedEntry.height).toBeCloseTo(freshRect.height, 6);
    expect(
      Math.abs(
        object.quaternion.dot(
          camera.getWorldQuaternion(new THREE.Quaternion()),
        ),
      ),
    ).toBeCloseTo(1, 8);
    expect(camera.position.distanceTo(readerCamera)).toBeLessThan(1e-10);

    expect(conversation.update(1 / 60)).toBe(true);
    expect(camera.position.distanceTo(readerCamera)).toBeGreaterThan(0);

    conversation.dispose();
  });

  test("uses meaningful deterministic depth and continuously shares the live camera orientation", () => {
    const camera = new THREE.PerspectiveCamera(48, 4 / 3, 0.1, 100);
    camera.position.set(0, 0, 4);
    camera.lookAt(0, 0, -9);
    camera.updateProjectionMatrix();
    camera.updateMatrixWorld();
    const controlsElement = document.createElement("div");
    const host = document.createElement("div");
    const canvas = document.createElement("canvas");
    const reader = document.createElement("div");
    document.body.append(controlsElement, host, canvas, reader);
    for (const element of [controlsElement, host, canvas, reader]) {
      mockRect(element, rect(0, 0, 960, 640));
    }
    const coordinates = new DomAnchorProvider(camera, canvas);
    const conversation = new SpatialConversation(
      host,
      camera,
      controlsElement,
      coordinates,
      { onInvalidate() {} },
    );
    const items = ["one", "two", "three", "four"].map((id, index) => {
      const element = document.createElement("article");
      const cardElement = document.createElement("button");
      reader.append(element, cardElement);
      mockRect(element, rect(520, 90 + index * 110, 280, 88));
      mockRect(cardElement, rect(360, 220, 190, 96));
      Object.defineProperty(cardElement, "offsetWidth", {
        configurable: true,
        value: 190,
      });
      return {
        id,
        role: index % 2 === 0 ? "user" as const : "assistant" as const,
        element,
        cardElement,
      };
    });

    conversation.sync(items, coordinates.createSeeds(items, reader));
    conversation.resize(960, 640);
    conversation.setMode("helix");
    conversation.update(1 / 60, true);

    const objects = items.map((item) =>
      conversation.scene.getObjectByName(`spatial-primary:${item.id}`) as THREE.Object3D
    );
    const depth = objects.map((object) => object.position.z);
    expect(Math.max(...depth) - Math.min(...depth)).toBeGreaterThan(4);
    const originalQuaternion = objects[0]!.quaternion.clone();

    camera.position.set(10, 3, -1);
    camera.lookAt(0, 0, -9);
    camera.updateMatrixWorld();
    conversation.update(1 / 60, true);

    expect(objects[0]!.quaternion.angleTo(originalQuaternion)).toBeGreaterThan(0.05);
    const objectForward = new THREE.Vector3(0, 0, 1)
      .applyQuaternion(objects[0]!.quaternion)
      .normalize();
    const cameraForward = new THREE.Vector3(0, 0, 1)
      .applyQuaternion(camera.getWorldQuaternion(new THREE.Quaternion()))
      .normalize();
    expect(objectForward.dot(cameraForward)).toBeGreaterThan(0.999);

    conversation.dispose();
    document.body.replaceChildren();
  });

  test("uses external home-fit points and falls back per object ID", () => {
    const mounted = mountConversation(4, 960, 640);
    const { conversation, items } = mounted;
    const positions = new Map([
      [items[0]!.id, new THREE.Vector3(-8, -2, -14)],
      [items[1]!.id, new THREE.Vector3(-5, 2, -12)],
      [items[2]!.id, new THREE.Vector3(5, -1, -10)],
    ]);
    const satelliteFitPoint = new THREE.Vector3(13, 4, -8);

    conversation.setSpatialLayout(positions, [satelliteFitPoint]);
    conversation.update(1 / 60, true);

    for (const [id, expected] of positions) {
      const object = conversation.scene.getObjectByName(
        `spatial-primary:${id}`,
      ) as THREE.Object3D;
      expect(object.position.distanceTo(expected)).toBeLessThan(1e-8);
    }
    const fallback = conversation.scene.getObjectByName(
      `spatial-primary:${items[3]!.id}`,
    ) as THREE.Object3D;
    expect(
      [...positions.values()].some((position) =>
        position.distanceTo(fallback.position) < 1e-8
      ),
    ).toBe(false);
    expect(conversation.controls.target.x).toBeCloseTo(13, 5);

    positions.get(items[0]!.id)!.set(50, 50, 50);
    satelliteFitPoint.set(50, 50, 50);
    conversation.resize(960, 641);
    conversation.update(1 / 60, true);
    const first = conversation.scene.getObjectByName(
      `spatial-primary:${items[0]!.id}`,
    ) as THREE.Object3D;
    expect(first.position.toArray()).toEqual([-8, -2, -14]);

    conversation.dispose();
  });

  test("keeps every resolved primary endpoint prominent during relation focus", () => {
    const mounted = mountConversation(4, 960, 640);
    const { conversation, items } = mounted;
    conversation.setInteraction({
      hoveredPrimaryId: items[1]!.id,
      focusActive: true,
      emphasizedPrimaryIds: new Set([items[1]!.id, items[3]!.id]),
    });
    conversation.update(1 / 60, true);

    expect(items[0]!.cardElement.style.opacity).toBe("0.16");
    expect(items[1]!.cardElement.style.opacity).toBe("1");
    expect(items[2]!.cardElement.style.opacity).toBe("0.16");
    expect(items[3]!.cardElement.style.opacity).toBe("1");
    expect(items[1]!.cardElement.classList.contains("spatial-card--preview")).toBe(true);

    conversation.setInteraction({
      hoveredPrimaryId: items[1]!.id,
      selectedPrimaryId: items[3]!.id,
      focusActive: true,
      emphasizedPrimaryIds: new Set([items[1]!.id, items[3]!.id]),
    });
    conversation.update(1 / 60, true);
    expect(items[1]!.cardElement.classList.contains("spatial-card--preview")).toBe(true);
    expect(items[3]!.cardElement.classList.contains("spatial-card--selected")).toBe(true);

    conversation.setInteraction({});
    conversation.update(1 / 60, true);
    expect(items.every((item) => item.cardElement.style.opacity === "1")).toBe(true);

    conversation.dispose();
  });
});

afterEach(() => {
  document.body.replaceChildren();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

interface MountedConversation {
  readonly camera: THREE.PerspectiveCamera;
  readonly controlsElement: HTMLDivElement;
  readonly conversation: SpatialConversation;
  readonly items: readonly {
    readonly id: string;
    readonly role: "user" | "assistant";
    readonly element: HTMLElement;
    readonly cardElement: HTMLButtonElement;
  }[];
}

function mountConversation(
  count: number,
  width: number,
  height: number,
  callbacks: Omit<SpatialConversationCallbacks, "onInvalidate"> = {},
): MountedConversation {
  const camera = new THREE.PerspectiveCamera(48, width / height, 0.1, 1_600);
  camera.position.set(0, 0, 4);
  camera.lookAt(0, 0, -9);
  camera.updateProjectionMatrix();
  camera.updateMatrixWorld();
  const controlsElement = document.createElement("div");
  const host = document.createElement("div");
  const canvas = document.createElement("canvas");
  const reader = document.createElement("main");
  document.body.append(controlsElement, host, canvas, reader);
  for (const element of [controlsElement, host, canvas, reader]) {
    mockRect(element, rect(0, 0, width, height));
  }
  Object.defineProperties(controlsElement, {
    clientWidth: { configurable: true, value: width },
    clientHeight: { configurable: true, value: height },
    setPointerCapture: { configurable: true, value: () => undefined },
    releasePointerCapture: { configurable: true, value: () => undefined },
  });
  const coordinates = new DomAnchorProvider(camera, canvas);
  const conversation = new SpatialConversation(
    host,
    camera,
    controlsElement,
    coordinates,
    { onInvalidate() {}, ...callbacks },
  );
  const items = Array.from({ length: count }, (_, index) => {
    const id = `message-${index}`;
    const element = document.createElement("article");
    const cardElement = document.createElement("button");
    reader.append(element, cardElement);
    mockRect(
      element,
      rect(width * 0.52, 48 + index * 104, Math.min(280, width * 0.36), 88),
    );
    mockRect(
      cardElement,
      rect(width * 0.4, height * 0.4, Math.min(270, width * 0.31), 112),
    );
    Object.defineProperties(cardElement, {
      offsetWidth: { configurable: true, value: Math.min(270, width * 0.31) },
      offsetHeight: { configurable: true, value: 112 },
    });
    return {
      id,
      role: index % 2 === 0 ? "user" as const : "assistant" as const,
      element,
      cardElement,
    };
  });
  conversation.sync(items, coordinates.createSeeds(items, reader));
  conversation.resize(width, height);
  conversation.setMode("helix");
  conversation.update(1 / 60, true);
  return { camera, controlsElement, conversation, items };
}

function dragPointer(
  element: HTMLElement,
  button: number,
  from: readonly [number, number],
  to: readonly [number, number],
): void {
  element.dispatchEvent(pointerEvent("pointerdown", button, from));
  document.dispatchEvent(pointerEvent("pointermove", button, to));
  document.dispatchEvent(pointerEvent("pointerup", button, to));
}

function pointerEvent(
  type: string,
  button: number,
  point: readonly [number, number],
): PointerEvent {
  const event = new MouseEvent(type, {
    bubbles: true,
    cancelable: true,
    button,
    buttons: type === "pointerup" ? 0 : 1 << button,
    clientX: point[0],
    clientY: point[1],
  });
  Object.defineProperties(event, {
    pointerId: { value: 1 },
    pointerType: { value: "mouse" },
    pageX: { value: point[0] },
    pageY: { value: point[1] },
  });
  return event as PointerEvent;
}

function drainConversation(conversation: SpatialConversation): number {
  let frames = 0;
  while (conversation.update(1 / 60) && frames < 240) frames += 1;
  return frames;
}

function expectCentersInsideView(
  objects: readonly THREE.Object3D[],
  camera: THREE.PerspectiveCamera,
): void {
  camera.updateMatrixWorld();
  for (const object of objects) {
    const projected = object.position.clone().project(camera);
    expect(Math.abs(projected.x)).toBeLessThan(0.94);
    expect(Math.abs(projected.y)).toBeLessThan(0.94);
    expect(projected.z).toBeGreaterThan(-1);
    expect(projected.z).toBeLessThan(1);
  }
}

function expectPointsInsideView(
  points: readonly THREE.Vector3[],
  camera: THREE.PerspectiveCamera,
): void {
  camera.updateMatrixWorld();
  for (const point of points) {
    const projected = point.clone().project(camera);
    expect(Math.abs(projected.x)).toBeLessThan(1);
    expect(Math.abs(projected.y)).toBeLessThan(1);
    expect(projected.z).toBeGreaterThan(-1);
    expect(projected.z).toBeLessThan(1);
  }
}

function maximumTopologyObjects() {
  return [
    ...Array.from({ length: 64 }, (_, index) => ({
      key: `primary:${index}`,
      id: `message-${index}`,
      kind: "primary" as const,
      sourceId: "conversation:current",
      sourceTitle: "Current conversation",
      sourceKind: "conversation" as const,
      streamOrder: 0,
      rank: index + 1,
    })),
    ...Array.from({ length: 64 }, (_, index) => ({
      key: `satellite:${index}`,
      id: `related-${index}`,
      kind: "satellite" as const,
      sourceId: `conversation:related-${index}`,
      sourceTitle: `Related conversation ${index}`,
      sourceKind: "conversation" as const,
      streamOrder: 1,
      rank: index + 1,
    })),
  ];
}

function rectanglesOverlap(left: DOMRect, right: DOMRect): boolean {
  return Math.min(left.right, right.right) - Math.max(left.left, right.left) > 0.1 &&
    Math.min(left.bottom, right.bottom) - Math.max(left.top, right.top) > 0.1;
}

function projectedCardBounds(
  object: THREE.Object3D,
  width: number,
  height: number,
  camera: THREE.PerspectiveCamera,
  viewport: DOMRect,
): DOMRect {
  object.updateMatrixWorld(true);
  camera.updateMatrixWorld();
  const points = [
    [-width * 0.5, -height * 0.5],
    [width * 0.5, -height * 0.5],
    [-width * 0.5, height * 0.5],
    [width * 0.5, height * 0.5],
  ].map(([x, y]) =>
    new THREE.Vector3(x, y, 0).applyMatrix4(object.matrixWorld).project(camera)
  );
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
