import { beforeEach, expect, test, vi } from 'vitest';
import type { PhotoItem } from '#lib/api/client.js';

const get = vi.hoisted(() => vi.fn());
vi.mock('#lib/api/client.js', () => ({ api: { GET: get } }));

import { PhotoList } from './list.svelte.js';

const photo = (n: number) => ({ id: `p${n}`, version: 1 }) as PhotoItem;
const page = (from: number, to: number, next: string | null) => ({
	data: { items: Array.from({ length: to - from }, (_, i) => photo(from + i)), next_cursor: next }
});
const queryOf = (call: number) =>
	(get.mock.calls[call][1] as { params: { query: Record<string, unknown> } }).params.query;

beforeEach(() => get.mockReset());

test('pages follow the cursor and the filters go to the API', async () => {
	get.mockResolvedValueOnce(page(0, 120, 'c1')).mockResolvedValueOnce(page(120, 130, null));
	const list = new PhotoList();
	await list.reset({ tag_id: 't', undated: true });
	expect(list.items).toHaveLength(120);
	expect(list.more).toBe(true);
	await list.loadMore();
	expect(list.items).toHaveLength(130);
	expect(list.more).toBe(false);
	expect(queryOf(0)).toMatchObject({ tag_id: 't', undated: true, cursor: null, limit: 120 });
	expect(queryOf(1)).toMatchObject({ cursor: 'c1' });
});

test('an answer of an older query is dropped', async () => {
	let late!: (value: unknown) => void;
	get
		.mockImplementationOnce(() => new Promise((resolve) => (late = resolve)))
		.mockResolvedValueOnce(page(100, 101, null));
	const list = new PhotoList();
	const first = list.reset({});
	await list.reset({ album_id: 'a' });
	late(page(0, 5, null));
	await first;
	expect(list.items.map((item) => item.id)).toEqual(['p100']);
});

test('refresh reloads as many photos as were loaded, in pages of at most 500', async () => {
	get.mockResolvedValueOnce(page(0, 120, 'c1'));
	const list = new PhotoList();
	await list.reset({});
	list.items = Array.from({ length: 1200 }, (_, i) => photo(i));
	get.mockResolvedValueOnce(page(0, 500, 'c1')).mockResolvedValueOnce(page(500, 1000, 'c2'));
	get.mockResolvedValueOnce(page(1000, 1200, 'c3'));
	await list.refresh();
	expect(list.items).toHaveLength(1200);
	expect(queryOf(1)).toMatchObject({ cursor: null, limit: 500 });
	expect(queryOf(3)).toMatchObject({ cursor: 'c2', limit: 200 });
	expect(list.more).toBe(true);
});

test('a failed request keeps what is loaded and can be retried', async () => {
	get.mockResolvedValueOnce(page(0, 3, 'c1')).mockRejectedValueOnce(new Error('offline'));
	const list = new PhotoList();
	await list.reset({});
	await list.loadMore();
	expect(list.failed).toBe(true);
	expect(list.items).toHaveLength(3);
	get.mockResolvedValueOnce(page(0, 3, null));
	await list.refresh();
	expect(list.failed).toBe(false);
});

test('retry after a failed scroll-load asks for the next page only', async () => {
	get.mockResolvedValueOnce(page(0, 120, 'c1')).mockRejectedValueOnce(new Error('offline'));
	const list = new PhotoList();
	await list.reset({});
	await list.loadMore();
	expect(list.failed).toBe(true);
	get.mockResolvedValueOnce(page(120, 125, null));
	await list.retry();
	expect(get).toHaveBeenCalledTimes(3);
	expect(queryOf(2)).toMatchObject({ cursor: 'c1', limit: 120 });
	expect(list.items).toHaveLength(125);
	expect(list.failed).toBe(false);
});

test('retry after a failed first page loads the first page', async () => {
	get.mockRejectedValueOnce(new Error('offline')).mockResolvedValueOnce(page(0, 3, null));
	const list = new PhotoList();
	await list.reset({ undated: true });
	expect(list.failed).toBe(true);
	await list.retry();
	expect(list.items).toHaveLength(3);
	expect(queryOf(1)).toMatchObject({ cursor: null, undated: true });
});

test('clear forgets the photos and the query', async () => {
	get.mockResolvedValueOnce(page(0, 3, 'c1'));
	const list = new PhotoList();
	await list.reset({ tag_id: 't' });
	list.clear();
	expect(list.items).toHaveLength(0);
	expect(list.more).toBe(false);
	expect(list.query).toEqual({});
});
