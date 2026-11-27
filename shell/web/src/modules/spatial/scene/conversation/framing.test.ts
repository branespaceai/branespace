import * as THREE from "three";
import { afterEach, describe, expect, test, vi } from "vitest";
import { buildSpatialClusterLayout } from "../geometry/spatialClusterLayout";
import {
  mountConversation,
  drainConversation,
  expectCentersInsideView,
  expectPointsInsideView,
  maximumTopologyObjects,
  rectanglesOverlap,
  projectedCardBounds,
  rect,
} from "./fixtures.test.fixture";
import { RELATION_FOCUS_DIMMED_OPACITY, cardTargetOpacity, cardTargetQuaternion, updateTangentFace } from "./motion";

describe("card pose", () => {
  test("dims cards outside a relation focus, fades unselected cards, and faces outward cards along their normal", () => {
    const record = { item: { id: "m1" } };
    expect(cardTargetOpacity(record, {})).toBe(1);
    expect(cardTargetOpacity(record, { selectedPrimaryId: "m2" })).toBe(0.34);
    expect(cardTargetOpacity(record, { focusActive: true, emphasizedPrimaryIds: new Set(["m1"]) })).toBe(1);
    expect(cardTargetOpacity(record, { focusActive: true })).toBe(RELATION_FOCUS_DIMMED_OPACITY);
    expect(cardTargetOpacity({ item: { id: "s", semanticAnchor: false } }, { focusActive: true })).toBe(1);
    const camera = new THREE.PerspectiveCamera(48, 1, 0.1, 100);
    camera.position.set(0, 0, 10);
    camera.lookAt(0, 0, 0);
    camera.updateMatrixWorld();
    const billboard = cardTargetQuaternion("m1", new THREE.Vector3(3, 0, 0), new Map(), camera);
    expect(billboard.angleTo(camera.quaternion)).toBeLessThan(1e-9);
    const outward = cardTargetQuaternion("m1", new THREE.Vector3(3, 0, 0), new Map([["m1", new THREE.Vector3(1, 0, 0)]]), camera);
    expect(outward.angleTo(camera.quaternion)).toBeGreaterThan(0.5);
    // A card facing +X at (3, 0, 0) shows the camera at (0, 0, 10) its back;
    // one facing +Z shows its front; a billboard carries no face at all.
    const cardElement = document.createElement("button");
    const faced = { key: "m1", item: { cardElement }, object: { quaternion: outward } };
    updateTangentFace(faced, new THREE.Vector3(3, 0, 0), new Map([["m1", new THREE.Vector3(1, 0, 0)]]), camera);
    expect(cardElement.dataset.spatialFace).toBe("back");
    const toward = cardTargetQuaternion("m1", new THREE.Vector3(3, 0, 0), new Map([["m1", new THREE.Vector3(0, 0, 1)]]), camera);
    updateTangentFace({ ...faced, object: { quaternion: toward } }, new THREE.Vector3(3, 0, 0), new Map([["m1", new THREE.Vector3(0, 0, 1)]]), camera);
    expect(cardElement.dataset.spatialFace).toBe("front");
    updateTangentFace(faced, new THREE.Vector3(3, 0, 0), new Map(), camera);
    expect(cardElement.dataset.spatialFace).toBeUndefined();
  });
});

describe("spatial conversation table view", () => {
  test("frames the pivot from high above at the home distance, keeping the bearing", () => {
    const { camera, conversation } = mountConversation(3, 1_000, 640);
    conversation.setMode("sphere");
    conversation.update(1 / 60, true);
    const target = conversation.controls.target.clone();
    const before = camera.position.clone().sub(target);
    conversation.frameTable(true);
    conversation.update(1 / 60, true);
    const after = camera.position.clone().sub(target);
    const elevation = THREE.MathUtils.radToDeg(Math.atan2(after.y, Math.hypot(after.x, after.z)));
    expect(elevation).toBeCloseTo(58, 0);
    expect(Math.atan2(after.x, after.z)).toBeCloseTo(Math.atan2(before.x, before.z), 3);
    expect(after.length()).toBeCloseTo(before.length(), 1);
    conversation.dispose();
  });
});

describe("spatial conversation framing", () => {
  test("keeps the source camera still when a new card already fits its frame", () => {
    const { camera, conversation } = mountConversation(2, 1_000, 640);
    const direction = new THREE.Vector3(0, 0, 1);
    const corners = [new THREE.Vector3(-2, -1, -9), new THREE.Vector3(2, 1, -9)];
    conversation.focusPoints(corners, direction);
    drainConversation(conversation);
    const position = camera.position.clone();
    const zoom = camera.zoom;
    const within = new THREE.Vector3(2.1, 0, -9);
    conversation.refreshSourceFrame([...corners, within], direction);
    drainConversation(conversation);
    expect(camera.position.distanceTo(position)).toBeLessThan(0.002);
    expect(camera.zoom).toBeCloseTo(zoom, 4);
    const outside = new THREE.Vector3(30, 0, -9);
    conversation.refreshSourceFrame([...corners, within, outside], direction);
    drainConversation(conversation);
    expect(camera.position.distanceTo(position)).toBeGreaterThan(1);
    expect(Math.abs(outside.clone().project(camera).x)).toBeLessThan(1);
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

  test("frames the selected card in a populated source helix", () => {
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

  test.each([[1000, 640], [375, 812]])(
    "focuses the last file page at a readable scale at %i by %i",
    (width, height) => {
      const { camera, conversation } = mountConversation(1, width, height);
      const objects = Array.from({ length: 31 }, (_, index) => ({
        key: `satellite:${index}`, id: String(index), sourceId: "files",
        sourceTitle: "Files", kind: "satellite" as const, rank: index + 1,
      }));
      const page = objects.slice(24).map((entry) => entry.key);
      const plan = buildSpatialClusterLayout(objects, "sphere", {
        orderedMemberKeys: page, visibleMemberKeys: new Set(page), pageSize: 8,
      });
      const source = plan.sources[0]!;
      conversation.focusPoints(source.focusPoints, source.normal);
      drainConversation(conversation);
      expectPointsInsideView(source.focusPoints, camera);
      const bounds = new THREE.Box3().setFromPoints(source.focusPoints.map((point) => point.clone().project(camera)));
      const extent = bounds.getSize(new THREE.Vector3());
      expect(Math.max(extent.x, extent.y) / 2).toBeGreaterThan(0.75);
      const cameraPosition = camera.position.clone();
      const projected = plan.positions.get("satellite:28")!.clone().project(camera);
      const arrival = { ...objects[0]!, key: "satellite:31", id: "31" };
      const extended = [...page, arrival.key];
      const after = buildSpatialClusterLayout([arrival, ...objects], "sphere", {
        previous: plan, orderedMemberKeys: extended, visibleMemberKeys: new Set(extended), pageSize: 8,
      });
      const updated = after.sources[0]!;
      conversation.refreshSourceFrame(updated.focusPoints, updated.normal);
      drainConversation(conversation);
      const afterProjection = after.positions.get("satellite:28")!.clone().project(camera);
      expect(camera.position.distanceTo(cameraPosition)).toBeLessThan(1e-6);
      expect(Math.abs(afterProjection.x - projected.x) * width / 2).toBeLessThan(0.01);
      expect(Math.abs(afterProjection.y - projected.y) * height / 2).toBeLessThan(0.01);
      conversation.dispose();
    },
  );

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
        // A related source: the read conversation itself never sits at a
        // high latitude, it takes the home-facing slot below the equator.
        kind: "satellite" as const,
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

  test("orbits around the topology center while still framing an off-center console", () => {
    const { camera, conversation, items } = mountConversation(4, 1_000, 640);
    const spatialItems = items.map((item) => ({ ...item, spatialScale: 0.58 }));
    conversation.sync(spatialItems, []);
    conversation.setMode("sphere");
    const center = new THREE.Vector3(0, 0, -9.5);
    const shell = [
      new THREE.Vector3(3.5, 0, -9.5),
      new THREE.Vector3(-3.5, 0, -9.5),
      new THREE.Vector3(0, 3.5, -9.5),
      new THREE.Vector3(0, -3.5, -9.5),
      new THREE.Vector3(0, 0, -6),
      new THREE.Vector3(0, 0, -13),
    ];
    const consoleCorner = new THREE.Vector3(7, -6, 3);
    const positions = new Map(
      spatialItems.map((item, index) => [item.id, new THREE.Vector3(index * 2, -4, 0)]),
    );
    conversation.setSpatialLayout(positions, [...shell, consoleCorner], undefined, center);
    expect(drainConversation(conversation)).toBeLessThan(240);
    expect(conversation.controls.target.distanceTo(center)).toBeLessThan(0.002);
    expectPointsInsideView([...shell, consoleCorner], camera);
    const pivotDistance = camera.position.distanceTo(center);

    // Without a topology center the pivot drifts toward the console.
    conversation.setSpatialLayout(positions, [...shell, consoleCorner]);
    expect(drainConversation(conversation)).toBeLessThan(240);
    expect(conversation.controls.target.distanceTo(center)).toBeGreaterThan(1);
    expect(camera.position.distanceTo(conversation.controls.target)).toBeLessThan(pivotDistance);
    conversation.dispose();
  });
});

afterEach(() => {
  document.body.replaceChildren();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});
