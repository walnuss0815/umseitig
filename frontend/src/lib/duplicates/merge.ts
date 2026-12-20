import type { DuplicateOut, MergeIn, PhotoOut } from '#lib/api/client.js';
import { m } from '#lib/paraglide/messages.js';
import { formatDate } from '#lib/photos/dates.js';

export type Choice = 'keep' | 'other';
// The fields of a merge, as the API names them in `choices` and in `choice_required`.
export type MergeField =
	'date' | 'place' | 'caption' | 'own_description' | 'back_text' | 'back_names' | 'back';
export type Side = 'a' | 'b';

const TEXTS = ['caption', 'own_description', 'back_text', 'back_names'] as const;
const ORDER: MergeField[] = ['date', 'place', ...TEXTS, 'back'];

const label: Record<MergeField, () => string> = {
	date: () => m.photopage_field_date(),
	place: () => m.photopage_field_place(),
	caption: () => m.photopage_field_caption(),
	own_description: () => m.photopage_field_own_description(),
	back_text: () => m.photopage_field_back_text(),
	back_names: () => m.photopage_field_back_names(),
	back: () => m.duplicates_field_back()
};
export const fieldLabel = (field: string) =>
	(label as Record<string, (() => string) | undefined>)[field]?.() ?? field;

// The same comparison as the backend: a field is "empty" without value, and two photos clash only
// where both have something and it differs.
function value(photo: PhotoOut, field: Exclude<MergeField, 'back'>) {
	if (field === 'date') {
		return {
			value: photo.date_value,
			precision: photo.date_precision,
			approximate: photo.date_approximate,
			text: photo.date_text
		};
	}
	if (field === 'place') {
		return { name: photo.place_name, latitude: photo.latitude, longitude: photo.longitude };
	}
	return photo[field];
}

function empty(photo: PhotoOut, field: Exclude<MergeField, 'back'>): boolean {
	if (field === 'date') return photo.date_value === null && photo.date_text === null;
	if (field === 'place') return photo.place_name === null && photo.latitude === null;
	return !photo[field];
}

const same = (a: unknown, b: unknown) => JSON.stringify(a) === JSON.stringify(b);

// The fields the keeper and the other photo both have and that differ: the merge needs a choice
// for each of them. The backs clash whenever both photos have one.
export function conflictFields(keeper: PhotoOut, other: PhotoOut): MergeField[] {
	return ORDER.filter((field) => {
		if (field === 'back') return keeper.back !== null && other.back !== null;
		return (
			!empty(keeper, field) &&
			!empty(other, field) &&
			!same(value(keeper, field), value(other, field))
		);
	});
}

export const coordinates = (photo: Pick<PhotoOut, 'latitude' | 'longitude'>) =>
	photo.latitude !== null && photo.longitude !== null
		? `${photo.latitude}, ${photo.longitude}`
		: '';

export function dateText(photo: PhotoOut): string {
	if (photo.date_value) {
		return formatDate(photo.date_value, photo.date_precision, photo.date_approximate);
	}
	return photo.date_text ?? '';
}

export const placeText = (photo: PhotoOut) =>
	[photo.place_name, coordinates(photo)].filter(Boolean).join(' · ');

// What a photo has in a field, for people; "" for nothing.
export function fieldText(photo: PhotoOut, field: Exclude<MergeField, 'back'>): string {
	if (field === 'date') return dateText(photo);
	if (field === 'place') return placeText(photo);
	return photo[field] ?? '';
}

// The body of the merge: the keeper, the versions seen, and the picks for the clashing fields only.
export function mergeBody(
	pair: Pick<DuplicateOut, 'a' | 'b'>,
	keep: Side,
	picks: Partial<Record<MergeField, Choice>>
): MergeIn {
	const keeper = pair[keep];
	const other = pair[keep === 'a' ? 'b' : 'a'];
	const choices: Record<string, Choice> = {};
	for (const field of conflictFields(keeper, other)) choices[field] = picks[field] ?? 'keep';
	return { keep: keeper.id, versions: { a: pair.a.version, b: pair.b.version }, choices };
}

// The side to keep at first: the suggested one, else the left.
export const suggestedSide = (pair: Pick<DuplicateOut, 'a' | 'b' | 'suggested_keep'>): Side =>
	pair.suggested_keep === pair.b.id ? 'b' : 'a';

export type PairAction = 'a' | 'b' | 'merge' | 'not';

// What a key press means on the duplicates page; null for keys that are not ours. Typing in a
// field is not ours, and Enter on a button or a link belongs to that control; a radio button of
// the choice takes part.
export function pairAction(event: KeyboardEvent): PairAction | null {
	if (event.defaultPrevented || event.repeat || event.shiftKey) return null;
	if (event.ctrlKey || event.altKey || event.metaKey) return null;
	const target = event.target as HTMLElement;
	// only the page itself: not its dialogs and menus, not the header or the navigation
	if (target.closest('[role=menu], [role=dialog], [role=listbox]')) return null;
	if (target.tagName !== 'BODY' && !target.closest('main')) return null;
	if (target.closest('textarea, select, [contenteditable], input:not([type=radio])')) return null;
	const key = event.key.toLowerCase();
	if (key === 'arrowleft') return 'a';
	if (key === 'arrowright') return 'b';
	if (key === 'n') return 'not';
	if (key === 'enter' && !target.closest('button, a, summary')) return 'merge';
	return null;
}

// The photos of the merges that came after, from the `merged_since` refusal of `POST
// /trash/restore`; other refusals name photos too, but for other reasons.
export function blockingIds(error: unknown): string[] {
	const refusal = error as { detail?: unknown; photo_ids?: unknown } | undefined;
	if (refusal?.detail !== 'merged_since' || !Array.isArray(refusal.photo_ids)) return [];
	return refusal.photo_ids.filter((id): id is string => typeof id === 'string');
}

// The refusals of a merge that mean the pair changed under us: the list is loaded again.
export const staleRefusal = (response: Response, error: unknown): boolean =>
	response.status === 404 ||
	response.status === 409 ||
	(response.status === 422 &&
		(error as { detail?: unknown } | undefined)?.detail === 'choice_required');
