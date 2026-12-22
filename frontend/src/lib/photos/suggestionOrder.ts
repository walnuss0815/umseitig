import type { SuggestionOut } from '#lib/api/client.js';

export type Numbered = { kind: 'date' } | { kind: 'ai'; suggestion: SuggestionOut };

// The suggestion buttons of the editor in the order they stand on the screen, numbered from 1 by
// their place in the list: the rotation of the front, of the back (when shown), the date the field
// offers, then the readings of the model for the date, back text, names, caption and place. Keys
// reach nine of them.
export function numberSuggestions(input: {
	suggestions: SuggestionOut[];
	frontId: string | null;
	backId: string | null;
	backShown: boolean;
	dateOffer: boolean;
}): Numbered[] {
	const ai = (field: string, side?: string | null) =>
		input.suggestions
			.filter((s) => s.field === field && (side === undefined || s.side_id === side))
			.map((suggestion): Numbered => ({ kind: 'ai', suggestion }));
	return [
		...(input.frontId ? ai('rotation', input.frontId) : []),
		...(input.backShown && input.backId ? ai('rotation', input.backId) : []),
		...(input.dateOffer ? [{ kind: 'date' } as const] : []),
		...ai('date'),
		...ai('back_text'),
		...ai('names'),
		...ai('caption'),
		...ai('place')
	].slice(0, 9);
}
