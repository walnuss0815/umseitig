import { afterEach, beforeEach, expect, test, vi } from 'vitest';
import { ImportActions } from './actions.svelte.js';
import { backCard, pairCard } from './selection.svelte.js';

beforeEach(() => vi.stubGlobal('document', { querySelectorAll: () => [] }));
afterEach(() => vi.unstubAllGlobals());

const done = () => Promise.resolve({ response: new Response() });
const pair = (id: string) =>
	pairCard({ photo_id: id, version: 1 } as Parameters<typeof pairCard>[0]);

function press(key: string, extra: Partial<KeyboardEvent> = {}, typing = false) {
	const event = {
		key,
		ctrlKey: false,
		altKey: false,
		metaKey: false,
		target: { closest: () => (typing ? {} : null) },
		preventDefault: vi.fn(),
		...extra
	};
	return event as unknown as KeyboardEvent;
}

test('busy lasts until the reload is done', async () => {
	let finish!: () => void;
	const refresh = vi.fn(() => new Promise<void>((resolve) => (finish = resolve)));
	const actions = new ImportActions(refresh);

	const running = actions.run('a', done);
	await vi.waitFor(() => expect(refresh).toHaveBeenCalled());
	expect(actions.busy).toBe(true);
	finish();
	await running;
	expect(actions.busy).toBe(false);
});

test('busy is released when the reload fails', async () => {
	const actions = new ImportActions(() => Promise.reject(new Error('offline')));
	await expect(actions.run('a', done)).rejects.toThrow('offline');
	expect(actions.busy).toBe(false);
});

test('an action is ignored while another one runs', async () => {
	let finish!: () => void;
	const actions = new ImportActions(() => new Promise<void>((resolve) => (finish = resolve)));
	const call = vi.fn(done);

	const first = actions.run('a', call);
	await actions.run('b', call);
	expect(call).toHaveBeenCalledOnce();
	await vi.waitFor(() => expect(actions.busy).toBe(true));
	finish();
	await first;
});

test('x toggles the card, other keys are handed back', () => {
	const actions = new ImportActions(() => Promise.resolve());
	const card = pair('p1');
	const x = press('X');
	const prevent = vi.spyOn(x, 'preventDefault');

	expect(actions.key(x, card, [card])).toBeNull();
	expect(prevent).toHaveBeenCalled();
	expect(actions.selection.has('p1')).toBe(true);
	expect(actions.key(press('d'), card, [card])).toBe('d');
});

test('keys are ignored with a modifier, while typing and while busy', () => {
	const actions = new ImportActions(() => Promise.resolve());
	const card = pair('p1');

	expect(actions.key(press('x', { ctrlKey: true }), card, [card])).toBeNull();
	expect(actions.key(press('x', {}, true), card, [card])).toBeNull();
	expect(actions.selection.count).toBe(0);

	actions.busy = true;
	expect(actions.key(press('d'), card, [card])).toBeNull();
});

test('discarding the selection asks first and counts photos and backs', () => {
	const actions = new ImportActions(() => Promise.resolve());
	actions.selection.set(
		[pair('p1'), backCard({ id: 's1' } as Parameters<typeof backCard>[0])],
		true
	);

	actions.planSelected();

	expect(actions.plan).toMatchObject({ photos: 1, backs: 1 });
});
