import { afterEach, beforeEach, expect, test, vi } from 'vitest';
import type { Candidate } from '#lib/api/client.js';
import { createSearch } from './search.js';

beforeEach(() => vi.useFakeTimers());
afterEach(() => vi.useRealTimers());

const found = (name: string) => [{ name }] as unknown as Candidate[];

test('asks 250 ms after the last key, from 2 characters, and drops stale answers', async () => {
	const answers: Record<string, (c: Candidate[]) => void> = {};
	const find = vi.fn((q: string) => new Promise<Candidate[]>((r) => (answers[q] = r)));
	const show = vi.fn();
	const search = createSearch(find, show);

	search.input('B');
	expect(show).toHaveBeenLastCalledWith([]);
	vi.advanceTimersByTime(1000);
	expect(find).not.toHaveBeenCalled();

	search.input('Br');
	vi.advanceTimersByTime(249);
	search.input('Bre');
	vi.advanceTimersByTime(249);
	expect(find).not.toHaveBeenCalled();
	vi.advanceTimersByTime(1);
	expect(find).toHaveBeenCalledTimes(1);
	expect(find).toHaveBeenCalledWith('Bre');

	search.input('Bres');
	vi.advanceTimersByTime(250);
	expect(find).toHaveBeenCalledWith('Bres');
	answers['Bres'](found('Bres'));
	await vi.advanceTimersByTimeAsync(0);
	answers['Bre'](found('Bre'));
	await vi.advanceTimersByTimeAsync(0);
	expect(show).toHaveBeenLastCalledWith(found('Bres'));
	expect(show).not.toHaveBeenCalledWith(found('Bre'));
});

test('cancel drops a waiting question and a late answer', async () => {
	let answer: (c: Candidate[]) => void = () => {};
	const find = vi.fn(() => new Promise<Candidate[]>((r) => (answer = r)));
	const show = vi.fn();
	const search = createSearch(find, show);
	search.input('Bre');
	vi.advanceTimersByTime(250);
	search.cancel();
	answer(found('x'));
	await vi.advanceTimersByTimeAsync(0);
	expect(show).not.toHaveBeenCalledWith(found('x'));
});
