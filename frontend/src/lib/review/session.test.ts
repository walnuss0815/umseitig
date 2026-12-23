import { beforeEach, expect, test, vi } from 'vitest';
import type { SuggestionOut } from '#lib/api/client.js';

type Call = {
	params: { path: Record<string, string>; query?: Record<string, string> };
	body: { version: number; value?: unknown };
};
type Answer = { data?: unknown; error?: unknown; response: { ok: boolean; status: number } };
const get = vi.hoisted(() => vi.fn<(path: string, call: Call) => Promise<Answer>>());
const post = vi.hoisted(() => vi.fn<(path: string, call: Call) => Promise<Answer>>());
vi.mock('#lib/api/client.js', () => ({ api: { GET: get, POST: post } }));
vi.mock('svelte-sonner', () => ({ toast: { error: vi.fn(), success: vi.fn() } }));

import { ReviewSession } from './session.svelte.js';

const sug = (id: string, photo: string, field = 'caption', value: unknown = 'A lake') =>
	({
		id,
		photo_id: photo,
		album_id: null,
		side_id: null,
		field,
		value,
		origin: 'model',
		sources: [],
		over_confirmed: false,
		in_accept_all: true,
		created_at: `2026-01-01T00:00:0${id.length}Z`
	}) as unknown as SuggestionOut;

const photo = (id: string, version = 1, caption: string | null = null) => ({
	id,
	version,
	caption,
	albums: [],
	front: { id: `f${id}`, rotation: 0, edit_version: 0 },
	back: null
});

// what the server holds: open suggestions by photo, and the photos
let open: Record<string, SuggestionOut[]>;
let versions: Record<string, number>;

const ok = (data: unknown): Promise<Answer> =>
	Promise.resolve({ data, response: { ok: true, status: 200 } });
const refused = (error: unknown): Promise<Answer> =>
	Promise.resolve({ error, response: { ok: false, status: 409 } });

beforeEach(() => {
	get.mockReset();
	post.mockReset();
	open = { p1: [sug('s1', 'p1')], p2: [sug('s2', 'p2'), sug('s3', 'p2', 'names', 'Anna')] };
	versions = { p1: 1, p2: 1 };
	get.mockImplementation((path, options) => {
		const query = options.params.query ?? {};
		if (path === '/photos') {
			return ok({ items: [{ id: 'p1' }, { id: 'p2' }], next_cursor: null });
		}
		if (path === '/suggestions') {
			const ids = query.photo_id ? [query.photo_id] : Object.keys(open);
			return ok(ids.flatMap((id) => open[id] ?? []));
		}
		if (path === '/photos/{photo_id}') {
			const id = options.params.path.photo_id;
			return ok(photo(id, versions[id]));
		}
		throw new Error(path);
	});
});

const accepted = (id: string, photoId: string) => {
	open[photoId] = open[photoId].filter((s) => s.id !== id);
	versions[photoId] += 1;
};

test('the queue holds the photos with open suggestions and shows the first', async () => {
	const session = new ReviewSession();
	await session.load(null);
	expect(session.entries.map((e) => e.key)).toEqual(['p1', 'p2']);
	expect(session.photo?.id).toBe('p1');
	expect(session.reviewed).toBe(0);
});

test('photos beyond the limit of the suggestion list are fetched when they are shown', async () => {
	open.p1 = Array.from({ length: 1000 }, (_, i) => sug(`x${i}`, 'p1'));
	get.mockImplementation((path, options) => {
		const query = options.params.query ?? {};
		if (path === '/photos') return ok({ items: [{ id: 'p1' }, { id: 'p2' }], next_cursor: null });
		if (path === '/suggestions') {
			const ids = query.photo_id ? [query.photo_id] : Object.keys(open);
			return ok(ids.flatMap((id) => open[id] ?? []).slice(0, query.photo_id ? undefined : 1000));
		}
		if (path === '/photos/{photo_id}') return ok(photo(options.params.path.photo_id, 1));
		throw new Error(path);
	});
	const session = new ReviewSession();
	await session.load(null);
	expect(session.entries.map((e) => e.key)).toEqual(['p1', 'p2']);
	expect(session.entries[1].open).toBeNull();
	expect(session.reviewed).toBe(0);

	await session.next();
	expect(session.entries[1].open?.map((s) => s.id)).toEqual(['s2', 's3']);
});

// the grid order in two pages: p1 and p2, then p3 once `release` is called; the list of
// suggestions is cut off, so p3 is known only from the order
function twoPages(
	late: () => Promise<Answer> = () => ok({ items: [{ id: 'p3' }], next_cursor: null })
) {
	open.p1 = Array.from({ length: 1000 }, (_, i) => sug(`x${i}`, 'p1'));
	open.p3 = [sug('s4', 'p3')];
	versions.p3 = 1;
	let release!: () => void;
	const gate = new Promise<void>((resolve) => (release = resolve));
	const rest = get.getMockImplementation()!;
	get.mockImplementation((path, options) => {
		if (path === '/suggestions' && !options.params.query?.photo_id) {
			return ok(Object.values(open).flat().slice(0, 1000));
		}
		if (path !== '/photos') return rest(path, options);
		if (!options.params.query?.cursor) {
			return ok({ items: [{ id: 'p1' }, { id: 'p2' }], next_cursor: 'c2' });
		}
		return gate.then(late);
	});
	return release;
}

test('the review starts on the first page and the rest of the queue follows', async () => {
	const release = twoPages();
	const session = new ReviewSession();
	await session.load(null);
	expect(session.entries.map((e) => e.key)).toEqual(['p1', 'p2']);
	expect(session.photo?.id).toBe('p1');
	expect(session.more).toBe(true);

	release();
	await vi.waitFor(() => expect(session.entries.map((e) => e.key)).toEqual(['p1', 'p2', 'p3']));
	expect(session.more).toBe(false);
	expect(session.entry?.key).toBe('p1');
});

test('a photo that comes again on a later page is in the queue once', async () => {
	const release = twoPages(() => ok({ items: [{ id: 'p1' }, { id: 'p3' }], next_cursor: null }));
	const session = new ReviewSession();
	await session.load(null);
	release();
	await vi.waitFor(() => expect(session.more).toBe(false));
	expect(session.entries.map((e) => e.key)).toEqual(['p1', 'p2', 'p3']);
});

const refusedPage = (): Promise<Answer> =>
	Promise.resolve({ response: { ok: false, status: 500 } });

test('a later page that fails keeps the queue and the place, and the review is not finished', async () => {
	const release = twoPages(refusedPage);
	const session = new ReviewSession();
	await session.load(null);
	await session.next();
	session.entries = session.entries.map(({ key }) => ({ key, open: [] }));
	release();
	await vi.waitFor(() => expect(session.missing).toBe(true));
	expect(session.failed).toBe(false);
	expect(session.more).toBe(false);
	expect(session.entries.map((e) => e.key)).toEqual(['p1', 'p2']);
	expect(session.entry?.key).toBe('p2');
	expect(session.finished).toBe(false);
});

test('retrying fetches the missing pages and keeps the place', async () => {
	let tries = 0;
	const release = twoPages(() =>
		tries++ === 0 ? refusedPage() : ok({ items: [{ id: 'p3' }], next_cursor: null })
	);
	const session = new ReviewSession();
	await session.load(null);
	await session.next();
	release();
	await vi.waitFor(() => expect(session.missing).toBe(true));
	await session.retry();
	expect(session.missing).toBe(false);
	expect(session.more).toBe(false);
	expect(session.entries.map((e) => e.key)).toEqual(['p1', 'p2', 'p3']);
	expect(session.entry?.key).toBe('p2');
});

test('a first page that fails is a failed load', async () => {
	get.mockImplementation((path, options) =>
		path === '/photos' ? refusedPage() : ok(options.params.query ? [] : {})
	);
	const session = new ReviewSession();
	await session.load(null);
	expect(session.failed).toBe(true);
	expect(session.finished).toBe(false);
});

test('leaving the review stops the paging', async () => {
	const release = twoPages();
	const session = new ReviewSession();
	await session.load(null);
	session.destroy();
	release();
	await new Promise((resolve) => setTimeout(resolve, 20));
	expect(session.entries.map((e) => e.key)).toEqual(['p1', 'p2']);
});

test('the queue is not finished while pages are still coming', async () => {
	const release = twoPages();
	const session = new ReviewSession();
	await session.load(null);
	session.entries = session.entries.map(({ key }) => ({ key, open: [] }));
	expect(session.finished).toBe(false);
	release();
	await vi.waitFor(() => expect(session.more).toBe(false));
});

test('a reload stays on a photo beyond the first page', async () => {
	const release = twoPages();
	release();
	const session = new ReviewSession();
	await session.load(null, 'p3');
	expect(session.entry?.key).toBe('p3');
	expect(session.photo?.id).toBe('p3');
});

test('moving along the queue never saves anything', async () => {
	const session = new ReviewSession();
	await session.load(null);
	await session.next();
	await session.next();
	await session.previous();
	await session.previous();
	await session.previous();
	expect(session.index).toBe(0);
	expect(post).not.toHaveBeenCalled();
});

test('accepting sends the photo version and moves on when the photo is done', async () => {
	post.mockImplementation(() => {
		accepted('s1', 'p1');
		return ok({ id: 's1' });
	});
	const session = new ReviewSession();
	await session.load(null);
	await session.accept(session.open[0]);
	expect(post).toHaveBeenCalledWith(
		'/suggestions/{suggestion_id}/accept',
		expect.objectContaining({ body: { version: 1 } })
	);
	expect(session.reviewed).toBe(1);
	expect(session.entry?.key).toBe('p2');
	expect(session.notice).toContain('Saved');
});

test('a photo with suggestions left stays on screen', async () => {
	post.mockImplementation(() => {
		accepted('s2', 'p2');
		return ok({ id: 's2' });
	});
	const session = new ReviewSession();
	await session.load(null);
	await session.go(1);
	await session.accept(session.open[0], 'edited');
	expect(session.entry?.key).toBe('p2');
	expect(session.open.map((s) => s.id)).toEqual(['s3']);
	expect(post.mock.calls[0][1].body).toEqual({ version: 1, value: 'edited' });
});

test('somebody changed another field: the accept is repeated on the new version', async () => {
	let calls = 0;
	post.mockImplementation(() => {
		calls += 1;
		if (calls === 1) {
			return refused({ detail: 'version_conflict', current: photo('p1', 2) });
		}
		accepted('s1', 'p1');
		return ok({ id: 's1' });
	});
	const session = new ReviewSession();
	await session.load(null);
	await session.accept(session.open[0]);
	expect(post.mock.calls.map((c) => c[1].body.version)).toEqual([1, 2]);
	expect(session.conflict).toBeNull();
	expect(session.reviewed).toBe(1);
});

test('somebody changed the same field: both values are shown, keeping mine saves it', async () => {
	let calls = 0;
	post.mockImplementation(() => {
		calls += 1;
		if (calls === 1) {
			return refused({ detail: 'version_conflict', current: photo('p1', 2, 'Their caption') });
		}
		accepted('s1', 'p1');
		return ok({ id: 's1' });
	});
	const session = new ReviewSession();
	await session.load(null);
	await session.accept(session.open[0]);
	expect(session.conflict).toMatchObject({ theirs: 'Their caption' });
	expect(calls).toBe(1);
	await session.resolve(true);
	expect(post.mock.calls[1][1].body.version).toBe(2);
	expect(session.reviewed).toBe(1);
});

test('taking theirs saves nothing', async () => {
	post.mockReturnValueOnce(
		refused({ detail: 'version_conflict', current: photo('p1', 2, 'Their caption') })
	);
	const session = new ReviewSession();
	await session.load(null);
	await session.accept(session.open[0]);
	await session.resolve(false);
	expect(post).toHaveBeenCalledTimes(1);
	expect(session.conflict).toBeNull();
	expect(session.reviewed).toBe(0);
});

test('a suggestion decided elsewhere is reloaded and said so', async () => {
	post.mockImplementation(() => {
		open.p1 = [];
		return refused({ detail: 'not_open' });
	});
	const session = new ReviewSession();
	await session.load(null);
	await session.accept(session.open[0]);
	expect(session.notice).toMatch(/decided in the meantime/);
	expect(session.reviewed).toBe(1);
});

test('accept all keeps what would replace a confirmed value open', async () => {
	post.mockImplementation(() => {
		open.p2 = [{ ...open.p2[1], over_confirmed: true }];
		versions.p2 += 1;
		return ok(photo('p2', 2));
	});
	const session = new ReviewSession();
	await session.load(null);
	await session.go(1);
	await session.acceptAll();
	expect(post.mock.calls[0][0]).toBe('/photos/{photo_id}/suggestions/accept-all');
	expect(session.entry?.key).toBe('p2');
	expect(session.open).toHaveLength(1);
	expect(session.reviewed).toBe(0);
});

test('ignore all ignores each suggestion of the photo and moves on', async () => {
	post.mockImplementation((_path, options) => {
		const id = options.params.path.suggestion_id;
		for (const photoId of Object.keys(open))
			open[photoId] = open[photoId].filter((s) => s.id !== id);
		return ok({ id });
	});
	const session = new ReviewSession();
	await session.load(null);
	await session.go(1);
	await session.ignoreAll();
	expect(post).toHaveBeenCalledTimes(2);
	expect(session.entry?.key).toBe('p1');
	expect(session.reviewed).toBe(1);
});

test('a library review leaves out the suggestions of albums', async () => {
	const album = { ...sug('a1', 'p1', 'period', { text: 'x' }), photo_id: null, album_id: 'al' };
	open.album = [album];
	const session = new ReviewSession();
	await session.load(null);
	expect(session.entries.map((e) => e.key)).toEqual(['p1', 'p2']);
});

test('ignoring one suggestion takes it off the list and keeps the photo on screen', async () => {
	post.mockImplementation((_path, options) => {
		const id = options.params.path.suggestion_id;
		open.p2 = open.p2.filter((s) => s.id !== id);
		return ok({ id });
	});
	const session = new ReviewSession();
	await session.load(null);
	await session.go(1);
	await session.ignore(session.open[0]);
	expect(session.entry?.key).toBe('p2');
	expect(session.open).toHaveLength(1);
	expect(session.notice).toMatch(/Ignored/);
	await session.ignore(session.open[0]);
	expect(session.reviewed).toBe(1);
	expect(session.entry?.key).toBe('p1');
});

test('accept all in an album review leaves what needs its own accept open', async () => {
	const album = (id: string, in_accept_all: boolean) =>
		({
			...sug(id, 'x', 'place', { name: 'Oma' }),
			photo_id: null,
			album_id: 'al',
			in_accept_all
		}) as SuggestionOut;
	const state = { open: [album('a1', true), album('a2', false)] };
	get.mockImplementation((path) => {
		if (path === '/photos') return ok({ items: [], next_cursor: null });
		if (path === '/suggestions') return ok(state.open);
		if (path === '/albums/{album_id}') return ok({ id: 'al', version: 1 });
		throw new Error(path);
	});
	post.mockImplementation((_path, options) => {
		state.open = state.open.filter((s) => s.id !== options.params.path.suggestion_id);
		return ok({ id: 'x' });
	});
	const session = new ReviewSession();
	await session.load('al');
	await session.acceptAll();
	expect(post.mock.calls.map((c) => c[1].params.path.suggestion_id)).toEqual(['a1']);
	expect(session.open.map((s) => s.id)).toEqual(['a2']);
});
