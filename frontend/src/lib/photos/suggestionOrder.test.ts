import { expect, test } from 'vitest';
import type { SuggestionOut } from '#lib/api/client.js';
import { numberSuggestions, type Numbered } from './suggestionOrder.js';

const s = (field: string, side_id: string | null = null) =>
	({ id: field + side_id, field, side_id }) as SuggestionOut;
const ids = (list: Numbered[]) => list.map((x) => (x.kind === 'date' ? 'offer' : x.suggestion.id));

test('suggestions are numbered in screen order, the back only when shown', () => {
	const all = [s('place'), s('rotation', 'B'), s('caption'), s('date'), s('rotation', 'F')];
	expect(
		ids(
			numberSuggestions({
				suggestions: all,
				frontId: 'F',
				backId: 'B',
				backShown: false,
				dateOffer: true
			})
		)
	).toEqual(['rotationF', 'offer', 'datenull', 'captionnull', 'placenull']);
	expect(
		ids(
			numberSuggestions({
				suggestions: all,
				frontId: 'F',
				backId: 'B',
				backShown: true,
				dateOffer: false
			})
		)[1]
	).toBe('rotationB');
	expect(
		numberSuggestions({
			suggestions: Array.from({ length: 12 }, (_, i) => s('caption', String(i))),
			frontId: null,
			backId: null,
			backShown: false,
			dateOffer: false
		})
	).toHaveLength(9);
});
