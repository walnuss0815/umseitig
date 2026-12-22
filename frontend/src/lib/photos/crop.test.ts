import { describe, expect, it } from 'vitest';
import {
	FULL,
	area,
	cornerName,
	fromView,
	isValid,
	loupeAt,
	moveCorner,
	nudgeCorner,
	nudgeInView,
	pointAt,
	sameCorners,
	toView,
	type Corners,
	type Point
} from './crop.js';

describe('crop geometry', () => {
	it('the full image is valid and has area 1', () => {
		expect(isValid(FULL)).toBe(true);
		expect(area(FULL)).toBe(1);
	});

	it('rejects counter-clockwise, concave, tiny and out of range quads', () => {
		const counter: Corners = [...FULL].reverse();
		expect(isValid(counter)).toBe(false);
		const concave: Corners = [
			[0, 0],
			[1, 0],
			[0.2, 0.2],
			[0, 1]
		];
		expect(isValid(concave)).toBe(false);
		const tiny: Corners = [
			[0.5, 0.5],
			[0.55, 0.5],
			[0.55, 0.55],
			[0.5, 0.55]
		];
		expect(isValid(tiny)).toBe(false);
		expect(isValid([[-0.1, 0], ...FULL.slice(1)])).toBe(false);
		expect(isValid(FULL.slice(0, 3))).toBe(false);
	});

	it('accepts a skewed photo whose first corner is not the top-left', () => {
		const turned: Corners = [
			[0.5, 0.1],
			[0.9, 0.5],
			[0.5, 0.9],
			[0.1, 0.5]
		];
		expect(isValid(turned)).toBe(true);
	});

	it('moves a corner and keeps the others', () => {
		const next = moveCorner(FULL, 2, [0.8, 0.9]);
		expect(next[2]).toEqual([0.8, 0.9]);
		expect(next[0]).toEqual([0, 0]);
	});

	it('clamps a corner to the image', () => {
		expect(moveCorner(FULL, 1, [1.4, -0.3])[1]).toEqual([1, 0]);
	});

	it('refuses a move that would fold the shape, but slides along an edge', () => {
		// pulling the bottom-right corner over the top-left one is not allowed
		expect(moveCorner(FULL, 2, [-0.5, -0.5])).toBe(FULL);
		// the top-right corner cannot go to the bottom edge, but its x alone is fine
		expect(moveCorner(FULL, 1, [0.5, 1])[1]).toEqual([0.5, 0]);
	});

	it('nudges by a step and rounds the result', () => {
		const next = nudgeCorner(FULL, 0, 0.1, 0.01);
		expect(next[0]).toEqual([0.1, 0.01]);
		expect(nudgeCorner(next, 0, 0.01, 0)[0]).toEqual([0.11, 0.01]);
	});

	it('does not nudge out of the image', () => {
		expect(nudgeCorner(FULL, 0, -0.1, 0)[0]).toEqual([0, 0]);
	});

	it('turns a pointer position into image coordinates', () => {
		const rect = { left: 100, top: 50, width: 200, height: 100 } as DOMRect;
		expect(pointAt(200, 100, rect)).toEqual([0.5, 0.5]);
	});

	it('compares corners, also with none', () => {
		expect(sameCorners(null, null)).toBe(true);
		expect(sameCorners(FULL, null)).toBe(false);
		expect(sameCorners(FULL, structuredClone(FULL))).toBe(true);
		expect(sameCorners(FULL, moveCorner(FULL, 2, [0.9, 0.9]))).toBe(false);
	});
});

describe('crop on a rotated side', () => {
	it('view and stored points map back and forth for every rotation', () => {
		for (const r of [0, 90, 180, 270]) {
			for (const p of [
				[0, 0],
				[0.2, 0.7],
				[1, 1]
			] as Point[]) {
				expect(fromView(toView(p, r), r)).toEqual(p);
			}
		}
		expect(toView([0, 0], 90)).toEqual([1, 0]); // the stored top-left is seen top-right
		expect(toView([0.25, 0], 270)).toEqual([0, 0.75]);
	});

	it('a corner is named as it is seen', () => {
		expect(cornerName(0, 0)).toBe(0);
		expect(cornerName(3, 90)).toBe(0); // stored bottom-left is the top-left on screen
		expect(cornerName(1, 180)).toBe(3);
	});

	it('arrow keys move a corner the way it is seen', () => {
		// rotation 90: "right" on screen is "up" (towards y = 0) in the stored image
		expect(nudgeInView(FULL, 3, 0.1, 0, 90)[3]).toEqual([0, 0.9]);
		expect(nudgeInView(FULL, 0, 0.1, 0.1, 0)[0]).toEqual([0.1, 0.1]);
	});
});

describe('the loupe', () => {
	it('sits beside the corner, inside the box, centred on the point', () => {
		const box = { width: 400, height: 300 };
		const near = loupeAt([0.1, 0.5], box, 3, 128);
		expect(near.left).toBeGreaterThan(40); // to the right of a left corner
		expect(near.top).toBeCloseTo(150 - 64);
		expect(near.shiftX).toBeCloseTo(64 - 0.1 * 400 * 3);
		const corner = loupeAt([1, 1], box, 3, 128);
		expect(corner.left + 128).toBeLessThanOrEqual(400);
		expect(corner.top + 128).toBeLessThanOrEqual(300);
		expect(corner.left).toBeLessThan(400 - 128); // to the left of a right corner
	});
});
