import { afterEach, describe, expect, it, vi } from 'vitest';
import { previewReady, waitUntil } from './poll.js';

afterEach(() => vi.unstubAllGlobals());

const answer = (status: number, cache: string) =>
	vi.stubGlobal(
		'fetch',
		vi.fn(() => Promise.resolve(new Response('x', { status, headers: { 'Cache-Control': cache } })))
	);

describe('previewReady', () => {
	it('accepts only the exact version, which is cached as immutable', async () => {
		answer(200, 'private, max-age=31536000, immutable');
		expect(await previewReady('/p')).toBe(true);
	});

	it('does not take an older version served meanwhile', async () => {
		answer(200, 'private, no-cache');
		expect(await previewReady('/p')).toBe(false);
	});

	it('is not ready on 404 or a network error', async () => {
		answer(404, 'no-store');
		expect(await previewReady('/p')).toBe(false);
		vi.stubGlobal('fetch', () => Promise.reject(new Error('offline')));
		expect(await previewReady('/p')).toBe(false);
	});
});

describe('waitUntil', () => {
	const options = { delay: 0, tries: 5 };

	it('asks until the answer is yes', async () => {
		let asked = 0;
		const ok = await waitUntil(
			() => Promise.resolve(++asked === 3),
			new AbortController().signal,
			options
		);
		expect(ok).toBe(true);
		expect(asked).toBe(3);
	});

	it('gives up after the given number of tries', async () => {
		let asked = 0;
		const ok = await waitUntil(
			() => Promise.resolve(++asked < 0),
			new AbortController().signal,
			options
		);
		expect(ok).toBe(false);
		expect(asked).toBe(5);
	});

	it('stops when aborted', async () => {
		const controller = new AbortController();
		let asked = 0;
		const ok = await waitUntil(
			() => {
				asked++;
				controller.abort();
				return Promise.resolve(true);
			},
			controller.signal,
			options
		);
		expect(ok).toBe(false);
		expect(asked).toBe(1);
	});
});
