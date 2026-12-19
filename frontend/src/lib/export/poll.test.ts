import { afterEach, beforeEach, expect, test, vi } from 'vitest';
import { startPolling } from './poll.js';

beforeEach(() => vi.useFakeTimers());
afterEach(() => vi.useRealTimers());

test('it ticks on the interval until stopped', async () => {
	const tick = vi.fn(() => Promise.resolve());
	const stop = startPolling(tick, 1000, () => false);
	await vi.advanceTimersByTimeAsync(3000);
	expect(tick).toHaveBeenCalledTimes(3);
	stop();
	await vi.advanceTimersByTimeAsync(3000);
	expect(tick).toHaveBeenCalledTimes(3);
});

test('it skips the ticks of a hidden tab and goes on when it is shown', async () => {
	let hidden = true;
	const tick = vi.fn(() => Promise.resolve());
	const stop = startPolling(tick, 1000, () => hidden);
	await vi.advanceTimersByTimeAsync(3000);
	expect(tick).not.toHaveBeenCalled();
	hidden = false;
	await vi.advanceTimersByTimeAsync(1000);
	expect(tick).toHaveBeenCalledTimes(1);
	stop();
});

test('a tick that fails does not end the polling', async () => {
	const tick = vi.fn(() => Promise.reject(new Error('offline')));
	const stop = startPolling(tick, 1000, () => false);
	await vi.advanceTimersByTimeAsync(3000);
	expect(tick).toHaveBeenCalledTimes(3);
	stop();
});
