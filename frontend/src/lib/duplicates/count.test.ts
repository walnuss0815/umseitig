import { afterEach, beforeEach, expect, test, vi } from 'vitest';

const get = vi.hoisted(() => vi.fn());
vi.mock('#lib/api/client.js', () => ({ api: { GET: get } }));

const load = async () => {
	vi.resetModules();
	return import('./count.svelte.js');
};
const answer = (open_count: number) => Promise.resolve({ data: { open_count } });

beforeEach(() => {
	get.mockReset();
	vi.useFakeTimers();
	vi.setSystemTime(1_000_000);
});
afterEach(() => vi.useRealTimers());

test('the count is asked for at most once a minute, unless forced', async () => {
	const { duplicates, refreshOpenCount, THROTTLE_MS } = await load();
	get.mockReturnValue(answer(3));
	await refreshOpenCount();
	expect(duplicates.open).toBe(3);

	get.mockReturnValue(answer(4));
	await refreshOpenCount();
	expect(get).toHaveBeenCalledTimes(1);
	expect(duplicates.open).toBe(3);

	await refreshOpenCount(true);
	expect(duplicates.open).toBe(4);

	vi.advanceTimersByTime(THROTTLE_MS);
	get.mockReturnValue(answer(5));
	await refreshOpenCount();
	expect(duplicates.open).toBe(5);
});

test('an answer that arrives after a newer one is dropped', async () => {
	const { duplicates, refreshOpenCount } = await load();
	let slow: (value: unknown) => void = () => {};
	get.mockReturnValueOnce(new Promise((resolve) => (slow = resolve)));
	const first = refreshOpenCount();
	get.mockReturnValueOnce(answer(7));
	await refreshOpenCount(true);
	expect(duplicates.open).toBe(7);

	slow({ data: { open_count: 2 } });
	await first;
	expect(duplicates.open).toBe(7);
});

test('a number the page knows beats an answer on its way', async () => {
	const { duplicates, refreshOpenCount, setOpenCount } = await load();
	let slow: (value: unknown) => void = () => {};
	get.mockReturnValueOnce(new Promise((resolve) => (slow = resolve)));
	const asked = refreshOpenCount();
	setOpenCount(9);
	slow({ data: { open_count: 2 } });
	await asked;
	expect(duplicates.open).toBe(9);
});

test('a failed answer leaves the count unknown', async () => {
	const { duplicates, refreshOpenCount } = await load();
	get.mockRejectedValue(new Error('offline'));
	await refreshOpenCount();
	expect(duplicates.open).toBeNull();
});
