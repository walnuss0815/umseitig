import { expect, test } from 'vitest';
import type { SuggestionOut } from '#lib/api/client.js';
import { ALBUM, advance, buildQueue, isDone, reviewed, step, type Entry } from './queue.js';

const s = (id: string, photo: string | null): SuggestionOut =>
	({ id, photo_id: photo, album_id: photo ? null : 'a1', field: 'date' }) as SuggestionOut;

test('the queue follows the grid order, the album comes first', () => {
	const queue = buildQueue(
		['p1', 'p2', 'p3'],
		[s('s1', 'p3'), s('s2', 'p1'), s('s3', null), s('s4', 'p3')]
	);
	expect(queue.map((entry) => entry.key)).toEqual([ALBUM, 'p1', 'p3']);
	expect(queue[2].open?.map((x) => x.id)).toEqual(['s1', 's4']);
});

test('photos the grid order does not know come last, in the order of their suggestions', () => {
	const queue = buildQueue(['p1'], [s('s1', 'p9'), s('s2', 'p1'), s('s3', 'p8')]);
	expect(queue.map((entry) => entry.key)).toEqual(['p1', 'p9', 'p8']);
});

test('a cut list keeps every photo of the order, the unloaded ones are not done', () => {
	const queue = buildQueue(['p1', 'p2', 'p3'], [s('s1', 'p2')], true);
	expect(queue.map((entry) => entry.key)).toEqual(['p1', 'p2', 'p3']);
	expect(queue.map((entry) => entry.open?.length ?? null)).toEqual([null, 1, null]);
	expect(isDone(queue[0])).toBe(false);
	expect(reviewed(queue)).toBe(0);
	expect(advance(queue, 1)).toBe(2);
});

test('no suggestions give an empty queue', () => {
	expect(buildQueue(['p1'], [])).toEqual([]);
});

const entries = (...open: number[]): Entry[] =>
	open.map((n, i) => ({
		key: `p${i}`,
		open: Array.from({ length: n }, (_, k) => s(`${i}-${k}`, `p${i}`))
	}));

test('progress counts the entries with nothing open', () => {
	const queue = entries(0, 2, 0, 1);
	expect(reviewed(queue)).toBe(2);
	expect(isDone(queue[0])).toBe(true);
	expect(isDone(queue[1])).toBe(false);
});

test('after a photo is finished the next one with something open comes up', () => {
	expect(advance(entries(0, 0, 2, 1), 1)).toBe(2);
	// none after: back to the first one before
	expect(advance(entries(1, 0, 0), 2)).toBe(0);
	// all done: nowhere
	expect(advance(entries(0, 0), 0)).toBe(-1);
});

test('stepping stays inside the queue', () => {
	expect(step(0, -1, 3)).toBe(0);
	expect(step(2, 1, 3)).toBe(2);
	expect(step(1, 1, 3)).toBe(2);
	expect(step(0, 1, 0)).toBe(0);
});
