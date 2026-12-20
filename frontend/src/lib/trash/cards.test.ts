import { expect, test } from 'vitest';
import { m } from '#lib/paraglide/messages.js';
import { daysLeftText, keptTexts, trashRequest } from './cards.js';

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

test('a kept back is explained apart from the kept values', () => {
	expect(keptTexts(['caption'])).toEqual([
		m.trash_kept_changes({ fields: m.photopage_field_caption() })
	]);
	expect(keptTexts(['back'])).toEqual([m.trash_kept_back()]);
	const both = keptTexts(['back', 'caption', 'date']);
	expect(both).toEqual([
		m.trash_kept_changes({
			fields: `${m.photopage_field_caption()}, ${m.photopage_field_date()}`
		}),
		m.trash_kept_back()
	]);
	expect(both[0]).not.toContain(m.duplicates_field_back());
	expect(keptTexts([])).toEqual([]);
});
