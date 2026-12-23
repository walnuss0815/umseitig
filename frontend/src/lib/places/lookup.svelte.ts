import { api, type Candidate } from '#lib/api/client.js';
import { createSearch, MIN_CHARS } from './search.js';

export async function findPlaces(q: string): Promise<Candidate[]> {
	const { data } = await api.GET('/places', { params: { query: { q, prefix: true } } });
	return data?.candidates ?? [];
}

// The matches of what is typed. A list belongs to the text it was asked for: while a search for
// newer text is pending `matchesFor` is empty, so nothing stale can be picked.
export function createLookup(
	find: (q: string) => Promise<Candidate[]> = findPlaces,
	delay?: number
) {
	let shown = $state<{ q: string; found: Candidate[] }>({ q: '', found: [] });
	let asked = '';
	const search = createSearch(
		(q) => {
			asked = q;
			return find(q);
		},
		(found) => (shown = { q: asked, found }),
		delay
	);
	return {
		input: (q: string) => search.input(q),
		clear() {
			search.cancel();
			shown = { q: '', found: [] };
		},
		matchesFor: (text: string): Candidate[] => (shown.q === text.trim() ? shown.found : []),
		// the search for the text now in the field is answered, with matches or without
		answered: (text: string): boolean => text.trim().length >= MIN_CHARS && shown.q === text.trim()
	};
}
