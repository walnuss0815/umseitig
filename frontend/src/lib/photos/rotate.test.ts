import { expect, test } from 'vitest';
import { fitScale, normalize } from './rotate.js';

test('normalize keeps quarter turns in 0..270', () => {
	expect([-90, 0, 360, 450, -270].map(normalize)).toEqual([270, 0, 0, 90, 90]);
});

test('a quarter turn is scaled to fit the frame, never enlarged', () => {
	expect(fitScale(300, 400, 360, 555, 90)).toBeCloseTo(0.9); // turned width 400 > 360
	expect(fitScale(300, 400, 360, 555, 180)).toBe(1);
	expect(fitScale(100, 100, 360, 555, 270)).toBe(1);
	expect(fitScale(600, 100, 360, 300, 90)).toBeCloseTo(0.5); // turned height 600 > 300
});
