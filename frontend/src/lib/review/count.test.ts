import { afterEach, beforeEach, expect, test, vi } from 'vitest';

const get = vi.hoisted(() => vi.fn());
vi.mock('#lib/api/client.js', () => ({ api: { GET: get } }));

const load = async () => {
	vi.resetModules();
	return import('./count.svelte.js');
};

beforeEach(() => {
	get.mockReset();
	vi.useFakeTimers();
	vi.setSystemTime(1_000_000);
});
afterEach(() => vi.useRealTimers());

test('the review count asks for the photos with open suggestions', async () => {
	const { reviewCount, refreshReviewCount } = await load();
	get.mockReturnValue(Promise.resolve({ data: { open_count: 12 } }));
	await refreshReviewCount();
	expect(get).toHaveBeenCalledWith('/suggestions/count');
	expect(reviewCount.open).toBe(12);
	get.mockReturnValue(Promise.resolve({ data: { open_count: 3 } }));
	await refreshReviewCount();
	expect(reviewCount.open).toBe(12); // asked a moment ago
});
test('the review and the duplicates count are throttled apart', async () => {
	const review = await load();
	const dup = await import('#lib/duplicates/count.svelte.js');
	get.mockReturnValue(Promise.resolve({ data: { open_count: 4 } }));
	await review.refreshReviewCount();
	await dup.refreshOpenCount();
	expect(get).toHaveBeenCalledTimes(2);
});
