import { expect, test } from 'vitest';
import { formatDate } from './dates.js';

test('every precision reads the way people say it', () => {
	const day = '1974-06-01T00:00:00';
	expect(formatDate(day, 'day', false, 'en')).toBe('June 1, 1974');
	expect(formatDate(day, 'day', true, 'en')).toBe('June 1, 1974, approximate');
	expect(formatDate(day, 'season', true, 'en')).toBe('Summer 1974, approximate');
	expect(formatDate('1974-12-01T00:00:00', 'season', false, 'en')).toBe('Winter 1974');
	expect(formatDate('1974-06-01T00:00:00', 'month', false, 'en')).toBe('June 1974');
	expect(formatDate('1974-01-01T00:00:00', 'year', false, 'en')).toBe('1974');
	expect(formatDate('1970-01-01T00:00:00', 'decade', false, 'en')).toBe('The 1970s');
	expect(formatDate('1974-06-01T14:30:00', 'minute', false, 'en')).toMatch(/June 1, 1974.*2:30/);
});

test('a calendar day does not move with the time zone', () => {
	expect(formatDate('1974-06-01T00:00:00', 'day', false, 'de')).toBe('1. Juni 1974');
});
