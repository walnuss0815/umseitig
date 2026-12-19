import { describe, expect, it } from 'vitest';
import { filterParams, findNeighbours } from './neighbours.js';

// ids "0".."n-1" in pages of `size`, cursors are the offset of the next page
function pages(n: number, size: number) {
	const calls: (string | null)[] = [];
	const page = (cursor: string | null) => {
		calls.push(cursor);
		const from = cursor ? Number(cursor) : 0;
		const items = Array.from({ length: Math.min(size, n - from) }, (_, i) => ({
			id: String(from + i)
		}));
		return Promise.resolve({
			items,
			next_cursor: from + size < n ? String(from + size) : null
		});
	};
	return { page, calls };
}

describe('findNeighbours', () => {
	it('finds both neighbours inside a page', async () => {
		const { page } = pages(10, 5);
		expect(await findNeighbours(page, '2')).toEqual({ prev: '1', next: '3' });
	});

	it('has no previous photo at the start and no next one at the end', async () => {
		const { page } = pages(10, 5);
		expect(await findNeighbours(page, '0')).toEqual({ prev: null, next: '1' });
		expect(await findNeighbours(page, '9')).toEqual({ prev: '8', next: null });
	});

	it('crosses page borders in both directions', async () => {
		const { page } = pages(12, 5);
		expect(await findNeighbours(page, '5')).toEqual({ prev: '4', next: '6' });
		expect(await findNeighbours(page, '4')).toEqual({ prev: '3', next: '5' });
		expect(await findNeighbours(page, '10')).toEqual({ prev: '9', next: '11' });
	});

	it('gives up on a photo that is not in the list or too far down', async () => {
		const { page, calls } = pages(100, 5);
		expect(await findNeighbours(page, 'x')).toBeNull();
		expect(calls).toHaveLength(20);
		expect(await findNeighbours(page, '99', { maxPages: 3 })).toBeNull();
	});

	it('stops asking when told to', async () => {
		const { page, calls } = pages(100, 5);
		const controller = new AbortController();
		const seen = (cursor: string | null) => {
			if (calls.length === 1) controller.abort();
			return page(cursor);
		};
		expect(await findNeighbours(seen, '99', { signal: controller.signal })).toBeNull();
		expect(calls).toHaveLength(2);
	});

	it('gives up when a request failed', async () => {
		expect(await findNeighbours(() => Promise.resolve(null), '1')).toBeNull();
	});
});

describe('filterParams', () => {
	it('keeps only the grid filters', () => {
		const kept = filterParams(new URLSearchParams('album_id=a&x=1&undated=true&tag_id='));
		expect(kept.toString()).toBe('album_id=a&undated=true');
	});
});
