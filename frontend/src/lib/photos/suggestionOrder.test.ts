import { expect, test } from 'vitest';
import type { SuggestionOut } from '#lib/api/client.js';
import { suggestionFor } from './suggestionOrder.js';

const s = (field: string, side_id: string | null = null) =>
	({ id: field + side_id, field, side_id }) as SuggestionOut;

const all = [s('place'), s('rotation', 'B'), s('caption'), s('date')];
const input = { suggestions: all, sides: { front: 'F', back: 'B' }, dateOffer: true };

test('a number picks its type, the date offer is 1, a gap picks nothing', () => {
	expect(suggestionFor(1, input)).toEqual({ kind: 'date' });
	expect(suggestionFor(3, input)).toEqual({ kind: 'ai', suggestion: all[0] });
	expect(suggestionFor(9, input)).toEqual({ kind: 'ai', suggestion: all[1] });
	expect(suggestionFor(5, input)).toBeNull(); // no names
	expect(suggestionFor(8, input)).toBeNull(); // no front rotation
	expect(suggestionFor(1, { ...input, dateOffer: false })).toBeNull();
});
