import { expect, test } from 'vitest';
import { shouldAskToStop } from './idle.js';

const last = new Date('2026-12-18T10:00:00Z');
const after = (minutes: number) => new Date(last.getTime() + minutes * 60_000);

test('asks once 30 minutes have passed since the last file', () => {
	expect(shouldAskToStop(last, after(29.9), false)).toBe(false);
	expect(shouldAskToStop(last, after(30), false)).toBe(true);
	expect(shouldAskToStop(last, after(90), false)).toBe(true);
});

test('does not ask again in the same idle period', () => {
	expect(shouldAskToStop(last, after(45), true)).toBe(false);
});

test('does not ask before the first file arrived', () => {
	expect(shouldAskToStop(null, after(45), false)).toBe(false);
});
