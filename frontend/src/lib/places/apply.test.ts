import { beforeEach, expect, test, vi } from 'vitest';

const post = vi.hoisted(() => vi.fn());
vi.mock('#lib/api/client.js', () => ({ api: { POST: post } }));

import { applyPlace, undoBatches } from './apply.js';

const old = { name: 'Old', latitude: 1, longitude: 2 };
const round = (batch_id: string | null, changed: number, remaining: number) => ({
	data: { batch_id, changed, remaining, albums: [{ id: 'a1', name: 'Album' }] },
	response: { ok: true, status: 200 }
});

const batchOf = (call: unknown[]) =>
	(call[1] as { params: { path: { batch_id: string } } }).params.path.batch_id;

beforeEach(() => post.mockReset());

test('rounds go on until nothing is left; the batches are undone newest first', async () => {
	post.mockResolvedValueOnce(round('b1', 1000, 5)).mockResolvedValueOnce(round('b2', 5, 0));
	const done = await applyPlace('p1', old);
	expect(done).toMatchObject({ batches: ['b1', 'b2'], changed: 1005, left: 0, refused: null });
	expect(done.albums).toEqual([{ id: 'a1', name: 'Album' }]);
	expect(post).toHaveBeenCalledTimes(2);
	expect(post).toHaveBeenCalledWith('/custom-places/{place_id}/apply', {
		params: { path: { place_id: 'p1' } },
		body: { old }
	});

	post.mockReset();
	post.mockResolvedValue({ response: { ok: true } });
	expect(await undoBatches(done.batches)).toBeNull();
	expect(post.mock.calls.map(batchOf)).toEqual(['b2', 'b1']);
});

test('a round that changes nothing ends the loop and says how many are left', async () => {
	post.mockResolvedValue(round(null, 0, 3));
	expect(await applyPlace('p1', old)).toMatchObject({ batches: [], changed: 0, left: 3 });
	expect(post).toHaveBeenCalledTimes(1);
});

test('a refusal stops the rounds and is handed back', async () => {
	post
		.mockResolvedValueOnce(round('b1', 1000, 5))
		.mockResolvedValueOnce({ error: { detail: 'version_conflict' }, response: { ok: false } });
	const done = await applyPlace('p1', old);
	expect(done).toMatchObject({ batches: ['b1'], changed: 1000 });
	expect(done.refused?.error).toEqual({ detail: 'version_conflict' });
});

test('an undo that is refused stops at the first one', async () => {
	post.mockResolvedValue({ error: { detail: 'changed_since' }, response: { ok: false } });
	expect((await undoBatches(['b1', 'b2']))?.error).toEqual({ detail: 'changed_since' });
	expect(post).toHaveBeenCalledTimes(1);
});
