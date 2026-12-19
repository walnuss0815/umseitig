import { beforeEach, expect, test, vi } from 'vitest';

const post = vi.hoisted(() => vi.fn());
vi.mock('#lib/api/client.js', () => ({ api: { POST: post } }));
vi.mock('svelte-sonner', () => ({ toast: { success: vi.fn(), error: vi.fn() } }));

import { Selection } from '#lib/selection.svelte.js';
import { PhotoBulk } from './bulk.svelte.js';
import type { PhotoList } from './list.svelte.js';

const refresh = vi.fn(() => Promise.resolve());
const saved = vi.fn();
const photo = { photo_id: 'p1', version: 3 };

function setup() {
	const selection = new Selection<typeof photo>();
	selection.set([{ id: 'p1', item: photo }], true);
	return { selection, bulk: new PhotoBulk({ refresh } as unknown as PhotoList, selection, saved) };
}

beforeEach(() => {
	post.mockReset();
	refresh.mockClear();
	saved.mockClear();
});

test('the selected photos with their versions go in one request, then the list reloads', async () => {
	post.mockResolvedValue({ data: { items: [photo] }, response: new Response() });
	const { bulk, selection } = setup();
	expect(await bulk.run({ date_text: '1974' })).toBeNull();
	expect(post).toHaveBeenCalledWith('/photos/bulk', {
		body: { items: [photo], set: { date_text: '1974' } }
	});
	expect(selection.count).toBe(0);
	expect(refresh).toHaveBeenCalledOnce();
	expect(saved).toHaveBeenCalledOnce();
	expect(bulk.busy).toBe(false);
});

test('a stale version is a conflict: nothing reloads, the changed photos are named', async () => {
	post.mockResolvedValue({
		error: { detail: 'version_conflict', photo_ids: ['p1'] },
		response: new Response(null, { status: 409 })
	});
	const { bulk, selection } = setup();
	expect(await bulk.run({ trash: true })).toBeNull();
	expect(bulk.conflict).toEqual(['p1']);
	expect(selection.count).toBe(1);
	expect(refresh).not.toHaveBeenCalled();
	await bulk.reload();
	expect(bulk.conflict).toBeNull();
	expect(refresh).toHaveBeenCalledOnce();
});

test('a rejected date comes back as text for the form and keeps the selection', async () => {
	post.mockResolvedValue({
		error: { detail: 'future' },
		response: new Response(null, { status: 422 })
	});
	const { bulk, selection } = setup();
	expect(await bulk.run({ date_text: '2999' })).toMatch(/future/i);
	expect(selection.count).toBe(1);
});

test('a network failure gives the generic text', async () => {
	post.mockRejectedValue(new Error('offline'));
	const { bulk } = setup();
	expect(await bulk.run({ trash: true })).toBeTruthy();
	expect(bulk.busy).toBe(false);
});
