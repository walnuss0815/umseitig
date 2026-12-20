import type { TrashPhoto, TrashSide } from '#lib/api/client.js';
import { fieldLabel } from '#lib/duplicates/merge.js';
import { m } from '#lib/paraglide/messages.js';
import type { Selectable } from '#lib/selection.svelte.js';

// What a selected tile stands for: a trashed photo or a discarded image.
export type TrashRef = { kind: 'photo' | 'side'; id: string };

export const photoCard = (photo: TrashPhoto): Selectable<TrashRef> => ({
	id: `photo:${photo.photo_id}`,
	item: { kind: 'photo', id: photo.photo_id }
});

export const sideCard = (side: TrashSide): Selectable<TrashRef> => ({
	id: `side:${side.side_id}`,
	item: { kind: 'side', id: side.side_id }
});

// The body of `POST /trash/restore` and `/trash/delete`.
export function trashRequest(items: TrashRef[]) {
	return {
		photo_ids: items.filter((item) => item.kind === 'photo').map((item) => item.id),
		side_ids: items.filter((item) => item.kind === 'side').map((item) => item.id)
	};
}

export function daysLeftText(days: number): string {
	if (days <= 0) return m.trash_days_none();
	return days === 1 ? m.trash_days_one() : m.trash_days({ count: days });
}

// What a restore left on the photo a merge went into: the changed values in one sentence, a back
// that was moved again in a sentence of its own.
export function keptTexts(fields: string[]): string[] {
	const values = fields.filter((field) => field !== 'back');
	return [
		...(values.length > 0
			? [m.trash_kept_changes({ fields: values.map(fieldLabel).join(', ') })]
			: []),
		...(fields.includes('back') ? [m.trash_kept_back()] : [])
	];
}
