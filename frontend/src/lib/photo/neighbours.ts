type Page = { items: { id: string }[]; next_cursor: string | null };

export type Neighbours = { prev: string | null; next: string | null };

// The grid links to a photo with its filters in the query; the photo page keeps them for the
// links to the neighbours and for the page requests below.
export const FILTER_KEYS = ['album_id', 'tag_id', 'undated', 'crop_check'] as const;

export function filterParams(params: URLSearchParams): URLSearchParams {
	const kept = new URLSearchParams();
	for (const key of FILTER_KEYS) {
		const value = params.get(key);
		if (value) kept.set(key, value);
	}
	return kept;
}

// shortcut: walks the grid pages from the start until it meets the photo (500 per page, so about
// four requests for 2,000 photos); move this to a backend "neighbours" endpoint if libraries
// grow past `maxPages` pages
export async function findNeighbours(
	page: (cursor: string | null) => Promise<Page | null>,
	id: string,
	{ maxPages = 20, signal }: { maxPages?: number; signal?: AbortSignal } = {}
): Promise<Neighbours | null> {
	let cursor: string | null = null;
	let before: string | null = null;
	for (let n = 0; n < maxPages; n++) {
		if (signal?.aborted) return null;
		const current = await page(cursor);
		if (!current) return null;
		const at = current.items.findIndex((item) => item.id === id);
		if (at >= 0) {
			let next: string | null = current.items[at + 1]?.id ?? null;
			if (next === null && current.next_cursor && !signal?.aborted) {
				next = (await page(current.next_cursor))?.items[0]?.id ?? null;
			}
			return { prev: at > 0 ? current.items[at - 1].id : before, next };
		}
		before = current.items.at(-1)?.id ?? before;
		if (!current.next_cursor) return null;
		cursor = current.next_cursor;
	}
	return null;
}
