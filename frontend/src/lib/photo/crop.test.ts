import { describe, expect, it } from 'vitest';
import {
	FULL,
	area,
	isValid,
	moveCorner,
	nudgeCorner,
	pointAt,
	sameCorners,
	type Corners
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
