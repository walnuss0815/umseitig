import { afterEach, beforeEach, expect, test, vi } from 'vitest';
import type { Candidate } from '#lib/api/client.js';

vi.mock('#lib/api/client.js', () => ({ api: { GET: vi.fn() } }));

import { createLookup } from './lookup.svelte.js';

beforeEach(() => vi.useFakeTimers());
afterEach(() => vi.useRealTimers());

const found = (name: string) => [{ name }] as unknown as Candidate[];

test('a list is offered only for the text it was asked for', async () => {
	const answers: Record<string, (c: Candidate[]) => void> = {};
	const lookup = createLookup((q) => new Promise((r) => (answers[q] = r)));

	lookup.input('Grand');
	await vi.advanceTimersByTimeAsync(250);
	answers['Grand'](found('Grand'));
	await vi.advanceTimersByTimeAsync(0);
	expect(lookup.matchesFor('Grand')).toEqual(found('Grand'));
	expect(lookup.matchesFor(' Grand ')).toEqual(found('Grand'));

	// a newer key: the list of "Grand" must not be picked from while "Grandm" is being searched
	lookup.input('Grandm');
	expect(lookup.matchesFor('Grandm')).toEqual([]);
	expect(lookup.matchesFor('Grand')).toEqual(found('Grand'));
	await vi.advanceTimersByTimeAsync(250);
	expect(lookup.matchesFor('Grandm')).toEqual([]);
	answers['Grandm'](found('Grandm'));
	await vi.advanceTimersByTimeAsync(0);
	expect(lookup.matchesFor('Grandm')).toEqual(found('Grandm'));
});

test('an answer of older text never shows, and clear drops the list', async () => {
	const answers: Record<string, (c: Candidate[]) => void> = {};
	const lookup = createLookup((q) => new Promise((r) => (answers[q] = r)));

	lookup.input('Gra');
	await vi.advanceTimersByTimeAsync(250);
	lookup.input('Gran');
	answers['Gra'](found('Gra'));
	await vi.advanceTimersByTimeAsync(0);
	expect(lookup.matchesFor('Gra')).toEqual([]);
	expect(lookup.matchesFor('Gran')).toEqual([]);

	await vi.advanceTimersByTimeAsync(250);
	answers['Gran'](found('Gran'));
	await vi.advanceTimersByTimeAsync(0);
	expect(lookup.matchesFor('Gran')).toEqual(found('Gran'));
	lookup.clear();
	expect(lookup.matchesFor('Gran')).toEqual([]);
});

test('an answer without matches is still an answer to the text', async () => {
	const lookup = createLookup(() => Promise.resolve([]));
	lookup.input('Opas Garten');
	expect(lookup.answered('Opas Garten')).toBe(false);
	await vi.advanceTimersByTimeAsync(250);
	expect(lookup.answered('Opas Garten')).toBe(true);
	expect(lookup.answered('Opas Gart')).toBe(false);
	expect(lookup.answered('O')).toBe(false);
});
