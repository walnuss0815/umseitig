import { expect, test } from 'vitest';
import { numberOf } from './numbers.js';

const sides = { front: 'F', back: 'B' };
const s = (field: string, side_id: string | null = null) => ({ field, side_id });

test('every type has its fixed number', () => {
	expect(
		['period', 'date', 'place', 'back_text', 'names', 'caption', 'notes'].map((f) =>
			numberOf(s(f), sides)
		)
	).toEqual([1, 2, 3, 4, 5, 6, 7]);
	expect(numberOf(s('rotation', 'F'), sides)).toBe(8);
	expect(numberOf(s('rotation', 'B'), sides)).toBe(9);
});

test('a back rotation is 9 even without a front rotation; unknown sides and fields get none', () => {
	expect(numberOf(s('rotation', 'B'), { front: 'F', back: 'B' })).toBe(9);
	expect(numberOf(s('rotation', 'X'), sides)).toBeNull();
	expect(numberOf(s('rotation', 'B'), { front: 'F', back: null })).toBeNull();
	expect(numberOf(s('mood'), sides)).toBeNull();
});
