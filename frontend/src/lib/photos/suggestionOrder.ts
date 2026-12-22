import type { SuggestionOut } from '#lib/api/client.js';
import { numberOf, type Sides } from '#lib/suggestions/numbers.js';

export type Numbered = { kind: 'date' } | { kind: 'ai'; suggestion: SuggestionOut };

// The "Taken" field offers a date under 1; a photo has no period, so nothing else wants it.
export const DATE_OFFER = 1;

// What a digit key means in the editor: the offer, the suggestion of that type, or nothing.
export function suggestionFor(
	n: number,
	input: { suggestions: SuggestionOut[]; sides: Sides; dateOffer: boolean }
): Numbered | null {
	if (n === DATE_OFFER && input.dateOffer) return { kind: 'date' };
	const suggestion = input.suggestions.find((s) => numberOf(s, input.sides) === n);
	return suggestion ? { kind: 'ai', suggestion } : null;
}
