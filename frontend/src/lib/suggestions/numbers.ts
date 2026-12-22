import type { PhotoOut, SuggestionOut } from '#lib/api/client.js';

// The number of a suggestion is fixed by its type, the same on the review screen and in the
// editor; a type the photo does not have leaves a gap.
export type Sides = { front: string | null; back: string | null };

export const NUMBERS: Readonly<Record<string, number>> = {
	period: 1,
	date: 2,
	place: 3,
	back_text: 4,
	names: 5,
	caption: 6,
	notes: 7
};
export const FRONT_ROTATION = 8;
export const BACK_ROTATION = 9;

export const sidesOf = (photo: Pick<PhotoOut, 'front' | 'back'> | null): Sides => ({
	front: photo?.front?.id ?? null,
	back: photo?.back?.id ?? null
});

// null: a field without a number, or a rotation of a side the photo does not have
export function numberOf(s: Pick<SuggestionOut, 'field' | 'side_id'>, sides: Sides): number | null {
	if (s.field !== 'rotation') return Object.hasOwn(NUMBERS, s.field) ? NUMBERS[s.field] : null;
	if (s.side_id === null) return null;
	if (s.side_id === sides.front) return FRONT_ROTATION;
	return s.side_id === sides.back ? BACK_ROTATION : null;
}
