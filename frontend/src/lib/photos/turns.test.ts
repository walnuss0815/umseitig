import { afterEach, beforeEach, expect, test, vi } from 'vitest';
import { Turns } from './turns.svelte.js';
import type { Rotation } from './rotate.js';

beforeEach(() => vi.useFakeTimers());
afterEach(() => vi.useRealTimers());

// The parent sets the new saved rotation when a send succeeds, as SideCard does.
function setup(start = 0) {
	const state = { saved: start };
	const sent: number[] = [];
	const kept: boolean[] = [];
	const gates: ((ok: boolean) => void)[] = [];
	const turns = new Turns(
		() => state.saved,
		(rotation: Rotation, { keepalive }) => {
			sent.push(rotation);
			kept.push(keepalive);
			return new Promise<boolean>((resolve) =>
				gates.push((ok) => {
					if (ok) state.saved = rotation;
					resolve(ok);
				})
			);
		}
	);
	const answer = async (ok = true) => {
		gates.shift()?.(ok);
		await vi.advanceTimersByTimeAsync(0);
	};
	return { state, sent, kept, turns, answer };
}

test('three turns within a second are one send', async () => {
	const { sent, turns, answer } = setup();
	for (let n = 0; n < 3; n++) {
		turns.turn(90);
		await vi.advanceTimersByTimeAsync(300);
	}
	expect(turns.rotation).toBe(270);
	await vi.advanceTimersByTimeAsync(699);
	expect(sent).toEqual([]);
	await vi.advanceTimersByTimeAsync(1);
	expect(sent).toEqual([270]);
	expect(turns.rotation).toBe(270);
	await answer();
	expect(sent).toEqual([270]);
	expect(turns.rotation).toBe(270);
	expect(turns.pending).toBe(false);
});

test('a turn and its reverse still settle on the saved one', async () => {
	const { sent, turns } = setup(90);
	turns.turn(90);
	turns.turn(-90);
	await vi.advanceTimersByTimeAsync(1000);
	expect(sent).toEqual([]);
	expect(turns.rotation).toBe(90);
	expect(turns.pending).toBe(false);
});

test('a turn during a send is sent after it, never jumping back', async () => {
	const { sent, turns, answer } = setup();
	turns.turn(90);
	await vi.advanceTimersByTimeAsync(1000);
	expect(sent).toEqual([90]);
	turns.turn(90);
	expect(turns.rotation).toBe(180);
	await answer();
	expect(turns.rotation).toBe(180);
	await vi.advanceTimersByTimeAsync(1000);
	expect(sent).toEqual([90, 180]);
	await answer();
	expect(turns.rotation).toBe(180);
	expect(turns.pending).toBe(false);
});

test('a failed send drops the unsaved turns', async () => {
	const { state, turns, answer } = setup(90);
	turns.turn(90);
	await vi.advanceTimersByTimeAsync(1000);
	await answer(false);
	expect(turns.rotation).toBe(state.saved);
	expect(turns.pending).toBe(false);
});

test('flush sends at once', async () => {
	const { sent, turns, answer } = setup();
	turns.turn(-90);
	const done = turns.flush();
	expect(sent).toEqual([270]);
	await answer();
	await done;
	expect(turns.rotation).toBe(270);
});

test('only a flush for a page that goes away asks for keepalive', async () => {
	const { kept, turns, answer } = setup();
	turns.turn(90);
	await vi.advanceTimersByTimeAsync(1000);
	await answer();
	turns.turn(90);
	void turns.flush(true);
	await answer();
	turns.turn(90);
	void turns.flush();
	expect(kept).toEqual([false, true, false]);
});
