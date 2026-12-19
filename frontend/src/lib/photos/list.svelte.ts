import { api, type PhotoItem, type PhotoRef } from '#lib/api/client.js';
import type { Selectable } from '#lib/selection.svelte.js';
import type { PhotoQuery } from './query.js';

export const PAGE = 120;
// The most `GET /photos` gives at once.
const MAX_LIMIT = 500;

export const photoCard = (photo: PhotoItem): Selectable<PhotoRef> => ({
	id: photo.id,
	item: { photo_id: photo.id, version: photo.version }
});

// The photos of one query, loaded page by page with the keyset cursor of `GET /photos`.
export class PhotoList {
	// raw: thousands of tiles, replaced as a whole, nothing edits them in place
	items = $state.raw<PhotoItem[]>([]);
	more = $state(false);
	loading = $state(false);
	failed = $state(false);

	#query: PhotoQuery = {};
	#cursor: string | null = null;
	// What the "try again" button repeats: the page that failed, or the whole reload.
	#retry: (() => Promise<void>) | null = null;
	// A response of an older query or of a superseded reload is dropped.
	#generation = 0;

	async #fetch(cursor: string | null, limit: number) {
		try {
			const { data } = await api.GET('/photos', {
				params: { query: { ...this.#query, cursor, limit } }
			});
			return data ?? null;
		} catch {
			return null;
		}
	}

	get query() {
		return this.#query;
	}

	// Forgets everything, e.g. when another user signs in.
	clear() {
		this.#generation++;
		this.#query = {};
		this.#cursor = null;
		this.#retry = null;
		this.items = [];
		this.more = false;
		this.loading = false;
		this.failed = false;
	}

	// Starts over with a new query.
	async reset(query: PhotoQuery) {
		this.#query = query;
		this.items = [];
		this.more = false;
		this.#cursor = null;
		await this.#load(++this.#generation, null);
	}

	loadMore() {
		if (this.loading || !this.more) return;
		return this.#load(this.#generation, this.#cursor);
	}

	async #load(generation: number, cursor: string | null) {
		this.loading = true;
		this.failed = false;
		const page = await this.#fetch(cursor, PAGE);
		if (generation !== this.#generation) return;
		this.loading = false;
		if (!page) {
			this.failed = true;
			this.#retry = () => this.#load(this.#generation, cursor);
			return;
		}
		this.items = cursor === null ? page.items : [...this.items, ...page.items];
		this.#cursor = page.next_cursor;
		this.more = page.next_cursor !== null;
	}

	retry() {
		return this.#retry?.();
	}

	// Loads the same stretch again (after edits: dates, versions and the filters' matches change)
	// without emptying the grid in between.
	async refresh() {
		const generation = ++this.#generation;
		const want = Math.max(this.items.length, PAGE);
		const items: PhotoItem[] = [];
		let cursor: string | null = null;
		this.loading = true;
		this.failed = false;
		do {
			const page = await this.#fetch(cursor, Math.min(MAX_LIMIT, want - items.length));
			if (generation !== this.#generation) return;
			if (!page) {
				this.loading = false;
				this.failed = true;
				this.#retry = () => this.refresh();
				return;
			}
			items.push(...page.items);
			cursor = page.next_cursor;
		} while (cursor && items.length < want);
		this.items = items;
		this.#cursor = cursor;
		this.more = cursor !== null;
		this.loading = false;
	}
}
