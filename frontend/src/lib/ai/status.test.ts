import { expect, test } from 'vitest';
import { canAutoSave, percent, stateText } from './status.js';

test('progress is shown as whole percent when the server told it', () => {
	expect(percent(0.456)).toBe(46);
	expect(percent(1.4)).toBe(100);
	expect(percent(0)).toBe(0);
	expect(percent(null)).toBeNull();
	expect(percent(undefined)).toBeNull();
});

test('every state of a reader has a text', () => {
	for (const state of [
		'off',
		'unreachable',
		'downloading',
		'loading',
		'ready',
		'failed'
	] as const) {
		expect(stateText(state)).not.toBe('');
	}
});

test('dates are saved on their own only with two readers', () => {
	expect(canAutoSave(0)).toBe(false);
	expect(canAutoSave(1)).toBe(false);
	expect(canAutoSave(2)).toBe(true);
});
