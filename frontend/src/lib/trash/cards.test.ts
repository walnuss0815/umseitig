import { expect, test } from 'vitest';
import { daysLeftText, trashRequest } from './cards.js';

test('the request splits photos from discarded images', () => {
	expect(
		trashRequest([
			{ kind: 'photo', id: 'p1' },
			{ kind: 'side', id: 's1' },
			{ kind: 'photo', id: 'p2' }
		])
	).toEqual({ photo_ids: ['p1', 'p2'], side_ids: ['s1'] });
	expect(trashRequest([])).toEqual({ photo_ids: [], side_ids: [] });
});

test('days left read as a count, one day, or the last hours', () => {
	expect(daysLeftText(12)).toContain('12');
	expect(daysLeftText(1)).not.toContain('1 days');
	expect(daysLeftText(0)).not.toMatch(/\d/);
});
