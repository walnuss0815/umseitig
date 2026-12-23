import { toast } from 'svelte-sonner';
import {
	api,
	type AlbumDetail,
	type PhotoOut,
	type PhotoPage,
	type SuggestionOut
} from '#lib/api/client.js';
import { errorText } from '#lib/errors.js';
import { sidesOf } from '#lib/suggestions/numbers.js';
import { m } from '#lib/paraglide/messages.js';
import { currentText, fieldLabel, sortSuggestions, valueText } from './format.js';
import { ALBUM, advance, buildQueue, isDone, reviewed, step, type Entry } from './queue.js';

// The most `GET /suggestions` gives at once. The queue holds every photo with an open suggestion
// all the same; the suggestions of the photos beyond the limit are fetched when one is shown.
// The server lists the album's own suggestions first, so the cut never drops them.
const LIMIT = 1000;
const PAGE = 500;

export type Conflict = {
	suggestion: SuggestionOut;
	value: unknown;
	mine: string;
	theirs: string;
};

// A refusal: the code, and for a version conflict what the photo or the album is now.
type Refusal = { current?: unknown; detail?: string };

// One review: the queue of photos with open suggestions, the one shown, and what is done with
// its suggestions. Nothing here saves on its own: every change is one call the person asked for.
export class ReviewSession {
	entries = $state.raw<Entry[]>([]);
	index = $state(0);
	photo = $state.raw<PhotoOut | null>(null);
	album = $state.raw<AlbumDetail | null>(null);
	loading = $state(true);
	failed = $state(false);
	busy = $state(false);
	// more photos of the queue are still being fetched
	more = $state(false);
	// a later page could not be fetched: the queue has a hole until `retry` fills it
	missing = $state(false);
	// what happened last, for the live region
	notice = $state('');
	conflict = $state<Conflict | null>(null);

	#albumId: string | null = null;
	// what the queue is built from, as far as it is fetched
	#ids: string[] = [];
	#wanted: SuggestionOut[] = [];
	#cut = false;
	// where the paging stopped when a page failed
	#cursor: string | null = null;
	// the number of the latest load: the paging of an older one stops
	#loads = 0;
	// a slow answer of an entry the person has left is dropped
	#shown = 0;

	get entry(): Entry | null {
		return this.entries[this.index] ?? null;
	}
	get open(): SuggestionOut[] {
		return sortSuggestions(this.entry?.open ?? [], sidesOf(this.photo));
	}
	get reviewed() {
		return reviewed(this.entries);
	}
	get finished() {
		return (
			!this.more &&
			!this.missing &&
			!this.failed &&
			this.entries.length > 0 &&
			this.reviewed === this.entries.length
		);
	}

	async load(albumId: string | null, keep: string | null = null) {
		this.#albumId = albumId;
		const loaded = ++this.#loads;
		this.loading = true;
		this.failed = false;
		this.more = false;
		this.missing = false;
		let cursor: string | null;
		try {
			const [album, first, suggestions] = await Promise.all([
				albumId ? api.GET('/albums/{album_id}', { params: { path: { album_id: albumId } } }) : null,
				this.#page(albumId, null),
				api.GET('/suggestions', {
					params: {
						query: { state: 'open', limit: LIMIT, ...(albumId ? { album_id: albumId } : {}) }
					}
				})
			]);
			if (!suggestions.data || (album && !album.data) || !first) throw new Error('load');
			this.album = album?.data ?? null;
			// the albums of other photos have their own review
			this.#wanted = albumId ? suggestions.data : suggestions.data.filter((s) => s.photo_id);
			this.#cut = suggestions.data.length >= LIMIT;
			this.#ids = first.items.map((item) => item.id);
			cursor = first.next_cursor;
			this.entries = buildQueue(this.#ids, this.#wanted, this.#cut);
		} catch {
			this.failed = true;
			this.loading = false;
			return;
		}
		// Only the first page is awaited; the person sees the first photo while the rest comes in.
		this.more = cursor !== null;
		const rest = this.#rest(cursor, loaded);
		// a photo beyond the first page is looked for before the queue is shown
		if (keep && !this.entries.some((entry) => entry.key === keep)) await rest;
		if (loaded !== this.#loads) return;
		const at = this.entries.findIndex((entry) => entry.key === keep);
		this.loading = false;
		await this.go(Math.max(at, 0));
	}

	async #page(albumId: string | null, cursor: string | null): Promise<PhotoPage | null> {
		const { data } = await api.GET('/photos', {
			params: {
				query: {
					open_suggestions: true,
					limit: PAGE,
					cursor,
					...(albumId ? { album_id: albumId } : {})
				}
			}
		});
		return data ?? null;
	}

	// The pages after the first one, each added to the queue as it arrives. A newer load ends this.
	async #rest(cursor: string | null, loaded: number) {
		while (cursor !== null) {
			const page = await this.#page(this.#albumId, cursor).catch(() => null);
			if (loaded !== this.#loads) return;
			if (!page) {
				// a queue with a hole must not end as "all reviewed"; the queue itself stays
				this.#cursor = cursor;
				this.missing = true;
				break;
			}
			// a decision can move a photo past the cursor, so a page may repeat one
			const seen = Object.fromEntries(this.#ids.map((id) => [id, true]));
			this.#ids.push(...page.items.map((item) => item.id).filter((id) => !seen[id]));
			cursor = page.next_cursor;
			this.#merge();
		}
		this.more = false;
	}

	// Fetches the pages after the one that failed.
	retry() {
		this.missing = false;
		this.more = true;
		return this.#rest(this.#cursor, this.#loads);
	}

	// Leaving the review: the paging of the queue stops.
	destroy() {
		this.#loads++;
	}

	// The queue with the photos known so far, on the same entry, keeping what was fetched for them.
	#merge() {
		const key = this.entry?.key;
		const known = Object.fromEntries(this.entries.map((entry) => [entry.key, entry]));
		this.entries = buildQueue(this.#ids, this.#wanted, this.#cut).map(
			(entry) => known[entry.key] ?? entry
		);
		this.index = Math.max(
			this.entries.findIndex((entry) => entry.key === key),
			0
		);
	}

	// Shows the entry at `index`, with the photo and the suggestions as they are now.
	async go(index: number) {
		if (this.entries.length === 0) {
			this.photo = null;
			return;
		}
		this.index = Math.min(Math.max(index, 0), this.entries.length - 1);
		this.conflict = null;
		const shown = ++this.#shown;
		await this.#fetch(shown);
	}

	next() {
		return this.go(step(this.index, 1, this.entries.length));
	}

	previous() {
		return this.go(step(this.index, -1, this.entries.length));
	}

	async #fetch(shown: number) {
		const entry = this.entries[this.index];
		if (!entry) return;
		try {
			if (entry.key === ALBUM) {
				const [album, open] = await Promise.all([
					api.GET('/albums/{album_id}', { params: { path: { album_id: this.#albumId ?? '' } } }),
					api.GET('/suggestions', {
						params: { query: { state: 'open', album_id: this.#albumId ?? '', limit: LIMIT } }
					})
				]);
				if (shown !== this.#shown || !album.data || !open.data) return;
				this.photo = null;
				this.album = album.data;
				this.#set(
					entry.key,
					open.data.filter((s) => !s.photo_id)
				);
				return;
			}
			const [photo, open] = await Promise.all([
				api.GET('/photos/{photo_id}', { params: { path: { photo_id: entry.key } } }),
				api.GET('/suggestions', { params: { query: { state: 'open', photo_id: entry.key } } })
			]);
			if (shown !== this.#shown) return;
			if (!photo.data || !open.data) {
				// gone (trashed by someone else): nothing left to review here
				if (photo.response.status === 404) this.#set(entry.key, []);
				else toast.error(m.error_unknown());
				return;
			}
			this.photo = photo.data;
			this.#set(entry.key, open.data);
		} catch {
			toast.error(m.error_unknown());
		}
	}

	#set(key: string, open: SuggestionOut[]) {
		this.entries = this.entries.map((entry) => (entry.key === key ? { key, open } : entry));
	}

	// After a decision: on to the next photo with something open once this one has nothing left.
	async #settle() {
		const entry = this.entry;
		if (!entry || !isDone(entry)) return;
		const to = advance(this.entries, this.index);
		if (to >= 0) await this.go(to);
	}

	async #run(work: () => Promise<void>) {
		if (this.busy) return;
		this.busy = true;
		try {
			await work();
		} catch {
			toast.error(m.error_unknown());
		} finally {
			this.busy = false;
		}
	}

	// Whether it was saved (the alias offer of the place suggestions needs it).
	async accept(s: SuggestionOut, value?: unknown): Promise<boolean> {
		let saved = false;
		await this.#run(async () => {
			saved = await this.#accept(s, value, true);
			await this.#settle();
		});
		return saved;
	}

	// Returns whether it was saved.
	async #accept(s: SuggestionOut, value: unknown, again: boolean): Promise<boolean> {
		const version = s.photo_id ? this.photo?.version : this.album?.version;
		if (version === undefined) return false;
		const { data, error, response } = await api.POST('/suggestions/{suggestion_id}/accept', {
			params: { path: { suggestion_id: s.id } },
			body: { version, ...(value === undefined ? {} : { value }) }
		});
		if (data) {
			this.notice = m.review_saved({ field: fieldLabel(s.field) });
			await this.#fetch(++this.#shown);
			return true;
		}
		const body = error as Refusal | undefined;
		if (response.status === 409 && body?.detail === 'not_open') {
			this.notice = m.review_already_decided();
			await this.#fetch(++this.#shown);
		} else if (response.status === 409 && body?.detail === 'version_conflict' && body.current) {
			const was = currentText(s, this.photo, this.album);
			let now: string | null;
			if (s.photo_id) {
				this.photo = body.current as PhotoOut;
				now = currentText(s, this.photo, null);
			} else {
				this.album = body.current as AlbumDetail;
				now = currentText(s, null, this.album);
			}
			// somebody changed something else: the version moved on, my value still fits
			if (was === now && again) return this.#accept(s, value, false);
			this.conflict = {
				suggestion: s,
				value,
				mine: typeof value === 'string' ? value : valueText(s),
				theirs: now ?? m.photopage_none()
			};
		} else {
			toast.error(errorText(error, response));
		}
		return false;
	}

	// The conflict dialog: write my value on top of the current one, or leave what is there.
	resolve(keepMine: boolean) {
		const conflict = this.conflict;
		this.conflict = null;
		if (!conflict || !keepMine) return;
		return this.#run(async () => {
			await this.#accept(conflict.suggestion, conflict.value, false);
			await this.#settle();
		});
	}

	ignore(s: SuggestionOut) {
		return this.#run(async () => {
			await this.#ignore(s);
			await this.#fetch(++this.#shown);
			await this.#settle();
		});
	}

	async #ignore(s: SuggestionOut) {
		const { data, error, response } = await api.POST('/suggestions/{suggestion_id}/ignore', {
			params: { path: { suggestion_id: s.id } }
		});
		if (data) this.notice = m.review_ignored({ field: fieldLabel(s.field) });
		else if (response.status === 409) this.notice = m.review_already_decided();
		else toast.error(errorText(error, response));
	}

	// Everything the suggestions suggest, except what would replace a value a person set: that
	// stays open for a decision of its own.
	acceptAll() {
		return this.#run(async () => {
			const entry = this.entry;
			if (!entry) return;
			if (entry.key === ALBUM) {
				for (const s of this.open.filter((s) => s.in_accept_all))
					await this.#accept(s, undefined, true);
			} else if (this.photo) {
				const { data, error, response } = await api.POST(
					'/photos/{photo_id}/suggestions/accept-all',
					{ params: { path: { photo_id: entry.key } }, body: { version: this.photo.version } }
				);
				if (data) this.notice = m.review_saved_all();
				else if (response.status === 409) {
					const body = error as Refusal | undefined;
					if (body?.current) this.photo = body.current as PhotoOut;
					toast.error(errorText(error, response));
				} else toast.error(errorText(error, response));
				await this.#fetch(++this.#shown);
			}
			await this.#settle();
		});
	}

	ignoreAll() {
		return this.#run(async () => {
			for (const s of this.open) await this.#ignore(s);
			await this.#fetch(++this.#shown);
			await this.#settle();
		});
	}

	// The queue as it is now, on the same photo when it is still in it.
	reload() {
		return this.load(this.#albumId, this.entry?.key ?? null);
	}
}
