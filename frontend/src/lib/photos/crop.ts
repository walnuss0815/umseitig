import { normalize } from './rotate.js';

export type Point = [number, number];
// Four corners in 0..1 of the upright image, clockwise; the first is the top-left of the result.
export type Corners = Point[];

export const FULL: Corners = [
	[0, 0],
	[1, 0],
	[1, 1],
	[0, 1]
];

// Mirrors validate_quad in the backend (library/sides.py).
const MIN_AREA = 0.01;

export const copy = (corners: Corners): Corners => corners.map(([x, y]) => [x, y]);

const round = (value: number) => Math.round(value * 10_000) / 10_000;
const clamp = (value: number) => Math.min(1, Math.max(0, value));

export function area(corners: Corners): number {
	let sum = 0;
	for (const [i, a] of corners.entries()) {
		const b = corners[(i + 1) % corners.length];
		sum += a[0] * b[1] - b[0] * a[1];
	}
	return Math.abs(sum) / 2;
}

// Convex, clockwise (on a screen, y points down) and not tiny.
export function isValid(corners: Corners): boolean {
	if (corners.length !== 4) return false;
	if (corners.some((c) => c.some((v) => !(v >= 0 && v <= 1)))) return false;
	for (let i = 0; i < 4; i++) {
		const a = corners[i];
		const b = corners[(i + 1) % 4];
		const c = corners[(i + 2) % 4];
		if ((b[0] - a[0]) * (c[1] - b[1]) - (b[1] - a[1]) * (c[0] - b[0]) <= 0) return false;
	}
	return area(corners) > MIN_AREA;
}

// Moves one corner. A move that would break the shape is tried along x and along y alone, so a
// corner slides along an edge it cannot cross; if nothing fits the corners stay as they are.
export function moveCorner(corners: Corners, index: number, to: Point): Corners {
	const target: Point = [round(clamp(to[0])), round(clamp(to[1]))];
	const from = corners[index];
	for (const point of [target, [target[0], from[1]], [from[0], target[1]]] as Point[]) {
		const next = corners.map((c, i) => (i === index ? point : c));
		if (isValid(next)) return next;
	}
	return corners;
}

// A point of the unrotated image as seen when the image is turned clockwise by `rotation`.
export function toView([x, y]: Point, rotation: number): Point {
	switch (normalize(rotation)) {
		case 90:
			return [round(1 - y), x];
		case 180:
			return [round(1 - x), round(1 - y)];
		case 270:
			return [y, round(1 - x)];
		default:
			return [x, y];
	}
}

// The inverse of toView: a point as seen, as a point of the unrotated image.
export function fromView([x, y]: Point, rotation: number): Point {
	switch (normalize(rotation)) {
		case 90:
			return [y, round(1 - x)];
		case 180:
			return [round(1 - x), round(1 - y)];
		case 270:
			return [round(1 - y), x];
		default:
			return [x, y];
	}
}

// The index into the names top left, top right, bottom right, bottom left for stored corner
// `index` as it is seen when the image is turned by `rotation`.
export const cornerName = (index: number, rotation: number): number =>
	(index + normalize(rotation) / 90) % 4;

// Where the loupe sits in a box of the given size (px) for a point of the image as it is seen
// (0..1): vertically centred on the point, beside it towards the middle of the box, and inside the
// box. `shiftX` and `shiftY` move the `zoom` times enlarged image so that the point is in the
// centre of the loupe.
export function loupeAt(
	point: Point,
	box: { width: number; height: number },
	zoom: number,
	diameter: number
): { left: number; top: number; shiftX: number; shiftY: number } {
	const x = point[0] * box.width;
	const y = point[1] * box.height;
	const side = x <= box.width / 2 ? 1 : -1;
	const fit = (value: number, size: number) => Math.max(0, Math.min(value, size - diameter));
	return {
		left: fit(x + side * 0.75 * diameter - diameter / 2, box.width),
		top: fit(y - diameter / 2, box.height),
		shiftX: diameter / 2 - x * zoom,
		shiftY: diameter / 2 - y * zoom
	};
}

// Moves a corner by `dx`, `dy` of the image as it is seen.
export function nudgeInView(
	corners: Corners,
	index: number,
	dx: number,
	dy: number,
	rotation: number
): Corners {
	const [x, y] = toView(corners[index], rotation);
	return moveCorner(corners, index, fromView([x + dx, y + dy], rotation));
}

export function nudgeCorner(corners: Corners, index: number, dx: number, dy: number): Corners {
	const [x, y] = corners[index];
	return moveCorner(corners, index, [x + dx, y + dy]);
}

// A pointer position on screen as a point of the image shown in `rect`.
export function pointAt(clientX: number, clientY: number, rect: DOMRect): Point {
	return [(clientX - rect.left) / rect.width, (clientY - rect.top) / rect.height];
}

export function sameCorners(a: Corners | null, b: Corners | null): boolean {
	if (a === null || b === null) return a === b;
	return a.every((c, i) => c[0] === b[i][0] && c[1] === b[i][1]);
}

// 1 % of the image, ten with shift.
export const STEP = 0.01;
export const BIG_STEP = 0.1;
