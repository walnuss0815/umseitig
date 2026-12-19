import type { BulkItem, LoadOut, PairOut, SideOut } from '#lib/api/client.js';
import type { Selectable } from '#lib/selection.svelte.js';

export type BulkAction = 'discard' | 'no_back' | 'looks_right';

// A pair is selected by its photo id, a waiting back by its side id.
export const pairCard = (pair: PairOut): Selectable<BulkItem> => ({
	id: pair.photo_id,
	item: { photo_id: pair.photo_id, version: pair.version }
});
export const backCard = (side: SideOut): Selectable<BulkItem> => ({
	id: side.id,
	item: { side_id: side.id }
});
export const loadCards = (load: LoadOut) => [
	...load.pairs.map(pairCard),
	...load.waiting_backs.map(backCard)
];
