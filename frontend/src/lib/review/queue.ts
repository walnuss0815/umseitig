import type { SuggestionOut } from '#lib/api/client.js';

// The review queue: the photos that have open suggestions, in the order of the photo grid, and
// before them the album itself when the envelope gave it suggestions.
export type Entry = {
	// the photo id, or ALBUM for the album's own suggestions
	key: string;
	// null: not loaded yet (the list of suggestions was cut off), which counts as not done
	open: SuggestionOut[] | null;
};

export const ALBUM = 'album';

// `cut` says that `suggestions` is only the first part of the open ones: every photo of the order
// is then in the queue, and the ones without a loaded suggestion are fetched when they are shown.
export function buildQueue(order: string[], suggestions: SuggestionOut[], cut = false): Entry[] {
	const byPhoto = new Map<string, SuggestionOut[]>();
	const album: SuggestionOut[] = [];
	for (const s of suggestions) {
		if (!s.photo_id) {
			album.push(s);
			continue;
		}
		byPhoto.set(s.photo_id, [...(byPhoto.get(s.photo_id) ?? []), s]);
	}
	const entries: Entry[] = [];
	if (album.length > 0) entries.push({ key: ALBUM, open: album });
	// photos the grid order does not know (it was cut off) keep the order of their suggestions
	const known = new Set(order);
	const ids = [
		...order.filter((id) => cut || byPhoto.has(id)),
		...[...byPhoto.keys()].filter((id) => !known.has(id))
	];
	for (const id of ids) entries.push({ key: id, open: byPhoto.get(id) ?? (cut ? null : []) });
	return entries;
}

export const isDone = (entry: Entry) => entry.open?.length === 0;

// "N of M reviewed": the entries that have nothing left to decide.
export const reviewed = (entries: Entry[]) => entries.filter(isDone).length;

// Where to go on from `at` when the entry there is finished: the next entry with something open,
// else the first one before it, else nowhere (-1).
export function advance(entries: Entry[], at: number): number {
	const after = entries.findIndex((entry, i) => i > at && !isDone(entry));
	if (after >= 0) return after;
	return entries.findIndex((entry, i) => i < at && !isDone(entry));
}

// One step along the queue; the ends stay where they are.
export const step = (at: number, delta: 1 | -1, length: number) =>
	Math.min(Math.max(at + delta, 0), Math.max(length - 1, 0));
