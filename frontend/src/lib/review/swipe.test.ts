import { expect, test } from 'vitest';
import { MIN_DISTANCE, swipeDirection } from './swipe.js';

test('a long mostly horizontal move is a swipe, left is next', () => {
	expect(swipeDirection(-MIN_DISTANCE, 5)).toBe('next');
	expect(swipeDirection(MIN_DISTANCE + 40, -10)).toBe('previous');
});

test('a short or a mostly vertical move is none', () => {
	expect(swipeDirection(MIN_DISTANCE - 1, 0)).toBeNull();
	expect(swipeDirection(-100, 80)).toBeNull();
	expect(swipeDirection(0, 0)).toBeNull();
});
