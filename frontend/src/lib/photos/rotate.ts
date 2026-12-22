export type Rotation = 0 | 90 | 180 | 270;

// Any multiple of 90 degrees as 0, 90, 180 or 270.
export const normalize = (degrees: number): Rotation => (((degrees % 360) + 360) % 360) as Rotation;

// The scale that fits an image of the rendered `width` x `height`, turned by `turn` degrees, into
// the frame; never above 1.
export function fitScale(
	width: number,
	height: number,
	frameWidth: number,
	frameHeight: number,
	turn: number
): number {
	if (normalize(turn) % 180 === 0 || width <= 0 || height <= 0) return 1;
	return Math.min(1, frameWidth / height, frameHeight / width);
}
