import { expect, test } from 'vitest';
import { shouldAskToStop } from './idle.js';

const last = new Date('2026-12-18T10:00:00Z');
const started = new Date('2026-12-18T09:00:00Z');
const after = (minutes: number) => new Date(last.getTime() + minutes * 60_000);

test('asks once 30 minutes have passed since the last file', () => {
	expect(shouldAskToStop(last, started, after(29.9), false)).toBe(false);
	expect(shouldAskToStop(last, started, after(30), false)).toBe(true);
	expect(shouldAskToStop(last, started, after(90), false)).toBe(true);
});

test('does not ask again in the same idle period', () => {
	expect(shouldAskToStop(last, started, after(45), true)).toBe(false);
});

test('counts from the start when no file arrived', () => {
	const now = (minutes: number) => new Date(started.getTime() + minutes * 60_000);
	expect(shouldAskToStop(null, started, now(29.9), false)).toBe(false);
	expect(shouldAskToStop(null, started, now(30), false)).toBe(true);
	expect(shouldAskToStop(null, started, now(30), true)).toBe(false);
});
