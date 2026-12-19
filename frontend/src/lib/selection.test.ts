import { expect, test } from 'vitest';
import { pageKey, Selection, type Selectable } from './selection.svelte.js';

const card = (id: string, version = 1): Selectable<{ id: string; version: number }> => ({
	id,
	item: { id, version }
});
const order = ['a', 'b', 'c', 'd', 'e'].map((id) => card(id));

test('a click toggles one card', () => {
	const selection = new Selection<{ id: string; version: number }>();
	selection.toggle(order[1], order);
	expect(selection.count).toBe(1);
	selection.toggle(order[1], order);
	expect(selection.count).toBe(0);
});

test('shift selects the range from the last toggled card, in either direction', () => {
	const selection = new Selection<{ id: string; version: number }>();
	selection.toggle(order[3], order);
	selection.toggle(order[1], order, true);
	expect(selection.items.map((item) => item.id).sort()).toEqual(['b', 'c', 'd']);
	selection.toggle(order[2], order, true);
	expect(selection.has('b')).toBe(false);
	expect(selection.has('c')).toBe(false);
	expect(selection.has('d')).toBe(true);
});

test('shift without an earlier click selects just that card', () => {
	const selection = new Selection<{ id: string; version: number }>();
	selection.toggle(order[2], order, true);
	expect(selection.count).toBe(1);
});

test('sync forgets vanished cards and takes over new versions', () => {
	const selection = new Selection<{ id: string; version: number }>();
	selection.set(order, true);
	selection.sync([card('a', 2), card('c', 3)]);
	expect(selection.items).toEqual([
		{ id: 'a', version: 2 },
		{ id: 'c', version: 3 }
	]);
	expect(selection.first).toBe('a');
});

test('select all and clear', () => {
	const selection = new Selection<{ id: string; version: number }>();
	selection.set(order, true);
	expect(selection.count).toBe(5);
	selection.clear();
	expect(selection.count).toBe(0);
	expect(selection.first).toBe('');
});

test('page keys skip modifiers and fields', () => {
	const key = (event: object, typing = false) =>
		pageKey({
			key: 'X',
			ctrlKey: false,
			altKey: false,
			metaKey: false,
			target: { closest: () => (typing ? {} : null) },
			...event
		} as unknown as KeyboardEvent);
	expect(key({})).toBe('x');
	expect(key({ ctrlKey: true })).toBeNull();
	expect(key({}, true)).toBeNull();
});
