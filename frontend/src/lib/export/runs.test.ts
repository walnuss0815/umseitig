import { expect, test } from 'vitest';
import { m } from '#lib/paraglide/messages.js';
import { countsText, handled, isOpen, total } from './runs.js';

const counts = { waiting: 1, sent: 1, done: 5, already_there: 1, skipped: 2, failed: 3 };

test('progress counts what needs no more work', () => {
	expect(total(counts)).toBe(13);
	expect(handled(counts)).toBe(11);
	expect(handled({})).toBe(0);
});

test('a run is open until it is done or failed', () => {
	expect(isOpen({ state: 'waiting' })).toBe(true);
	expect(isOpen({ state: 'running' })).toBe(true);
	expect(isOpen({ state: 'done' })).toBe(false);
	expect(isOpen({ state: 'failed' })).toBe(false);
});

test('the counts text leaves out empty states', () => {
	expect(countsText({ done: 2, failed: 0, skipped: 1 })).toBe(
		`${m.export_item_done()}: 2, ${m.export_item_skipped()}: 1`
	);
	expect(countsText({})).toBe('');
});
