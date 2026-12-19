import { afterEach, expect, test, vi } from 'vitest';
import { waitForPreview, waitForRaw } from './previewPending.js';

afterEach(() => vi.unstubAllGlobals());

const answer = (status: number, cache = '') =>
	new Response(null, { status, headers: cache ? { 'cache-control': cache } : {} });
const IMMUTABLE = 'private, max-age=31536000, immutable';
const FALLBACK = 'private, no-cache';
const nowait = () => Promise.resolve();

test('asks again until the exact version is served', async () => {
	const fetcher = vi
		.fn()
		.mockResolvedValueOnce(answer(404))
		.mockResolvedValueOnce(answer(200, FALLBACK))
		.mockResolvedValueOnce(answer(200, IMMUTABLE));
	vi.stubGlobal('fetch', fetcher);
	const waits: number[] = [];
	const ok = await waitForPreview('/p?v=2', undefined, [10, 20, 40], (ms) => {
		waits.push(ms);
		return Promise.resolve();
	});
	expect(ok).toBe(true);
	expect(waits).toEqual([10, 20]);
	expect(fetcher).toHaveBeenCalledWith('/p?v=2', expect.objectContaining({ cache: 'no-cache' }));
});

test('gives up after the last delay', async () => {
	const fetcher = vi.fn(() => Promise.resolve(answer(200, FALLBACK)));
	vi.stubGlobal('fetch', fetcher);
	expect(await waitForPreview('/p?v=2', undefined, [1, 2], nowait)).toBe(false);
	expect(fetcher).toHaveBeenCalledTimes(3);
});

test('a network error is one more failed try; an abort stops at once', async () => {
	const controller = new AbortController();
	const fetcher = vi.fn(() => {
		controller.abort();
		return Promise.reject(new Error('aborted'));
	});
	vi.stubGlobal('fetch', fetcher);
	expect(await waitForPreview('/p?v=2', controller.signal, [1, 2], nowait)).toBe(false);
	expect(fetcher).toHaveBeenCalledTimes(1);
});

test('the raw image: waits while it is made, gives up when the render failed', async () => {
	const refuse = (detail: string) => Response.json({ detail }, { status: 404 });
	const fetcher = vi
		.fn()
		.mockResolvedValueOnce(refuse('preview_pending'))
		.mockResolvedValueOnce(new Response('x'));
	vi.stubGlobal('fetch', fetcher);
	expect(await waitForRaw('/r', undefined, [1, 2], nowait)).toBe(true);
	expect(fetcher).toHaveBeenCalledTimes(2);

	const failed = vi.fn(() => Promise.resolve(refuse('preview_failed')));
	vi.stubGlobal('fetch', failed);
	expect(await waitForRaw('/r', undefined, [1, 2], nowait)).toBe(false);
	expect(failed).toHaveBeenCalledTimes(1);
});
